#!/usr/bin/env python3
"""统一多个 MIDI 的时间基准：把每个音符的绝对秒数还原出来，
再按【歌曲真实速度】重排到同一时间轴，保证多轨合并时不错位。

真实速度不写死，而是从原始音频用 beat-this 自动检测（--audio 指定）。
检测到的速度是音乐的拍速（如 85.7），记谱默认用双倍（×2≈171），
让音符落在八分网格上、谱面宽松好读；可用 --bpm 手动指定、--no-double 关双倍。

原理：MuScriptor 逐轨独立转录，各轨记谱倍率不同（鼓/钢琴按 85、人声按 170），
必须先按各自 tempo 把 tick 还原成绝对秒，再统一到歌曲真实速度。
tick 排布基准必须等于歌曲真实速度，否则合并后按真实速度播放会忽快忽慢。

用法:
    python align_midi_time.py <目录|mid文件...> --audio <原始音频> [--dry]
    python align_midi_time.py <目录|mid文件...> --bpm 171 [--dry]
    python align_midi_time.py <目录|mid文件...> --bpm 85.7 --no-double
"""
import argparse
import os
import sys
from pathlib import Path

import mido

ROOT = Path(os.environ.get("A2S_ROOT", Path(__file__).resolve().parent.parent))
TPQ = 480

# 检测到的真实速度缓存（秒、检测值、记谱值），供 separate.py 复用。
# A2S_BPM_CACHE 由 GUI 显式传入，保证 App bundle 内也读写项目 .tmp 的同一份缓存。
_CACHE = Path(os.environ.get("A2S_BPM_CACHE", ROOT / ".tmp" / "detected_bpm.txt"))


def detect_bpm(audio: Path) -> float:
    """用 beat-this 从音频检测音乐拍速（BPM）。"""
    import numpy as np
    from beat_this.inference import File2Beats

    ckpt = ROOT / ".torch" / "hub" / "checkpoints" / "beat_this-final0.ckpt"
    device = "mps" if __import__("torch").backends.mps.is_available() else "cpu"
    f2b = File2Beats(device=device, checkpoint_path=str(ckpt))
    beats, _ = f2b(str(audio))
    beats = np.asarray(beats, dtype=float)
    gaps = np.diff(beats)
    gaps = gaps[(gaps > 0.2) & (gaps < 1.5)]  # 滤掉异常间隔
    if len(gaps) == 0:
        raise RuntimeError("节拍检测失败：没有有效的拍点间隔")
    return float(60.0 / np.median(gaps))


def resolve_bpm(audio=None, bpm=None, double=True) -> float:
    """确定记谱速度：优先手动 --bpm；否则从音频检测；默认 ×2 记谱。"""
    if bpm is not None:
        base = float(bpm)  # 手动值即最终记谱速度，不再 ×2
        source = f"手动指定 {base:.1f}"
    elif audio is not None:
        base = detect_bpm(Path(audio))
        final = base * 2 if double else base
        source = f"音频检测 {base:.1f} ×{2 if double else 1} = {final:.1f}"
        _CACHE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE.write_text(f"{final:.4f}\n")
        print(f"[检测] {source} BPM  (音频: {audio})")
        return final
    else:
        # 兜底：读缓存 -> 报错
        if _CACHE.exists():
            final = float(_CACHE.read_text().strip())
            print(f"[读取缓存] 记谱速度 {final:.1f} BPM（来自 {_CACHE}）")
            return final
        sys.exit("请用 --audio 指定原始音频（自动检测真实速度），或用 --bpm 手动指定")
    print(f"[记谱速度] {source} BPM")
    return base


def read_cached_bpm() -> float | None:
    """供 separate.py 调用：读取最近一次检测到的记谱速度。"""
    return float(_CACHE.read_text().strip()) if _CACHE.exists() else None


def collect_events(mid: mido.MidiFile):
    events = []
    for tr in mid.tracks:
        t = 0
        for msg in tr:
            t += msg.time
            events.append((t, msg))
    events.sort(key=lambda x: x[0])
    return events


def build_tempo_map(events, default_tempo=500000):
    tempo = default_tempo
    tmap = [(0, tempo)]
    for tick, msg in events:
        if msg.type == "set_tempo":
            if tmap and tmap[-1][0] == tick:
                tmap[-1] = (tick, msg.tempo)
            else:
                tmap.append((tick, msg.tempo))
            tempo = msg.tempo
    tmap.sort(key=lambda x: x[0])
    return tmap


def tick_to_sec(tick: int, tmap, tpq: int) -> float:
    sec, prev_tick, cur = 0.0, 0, 500000
    for tt, tp in tmap:
        if tt > tick:
            break
        sec += (tt - prev_tick) / tpq * cur / 1e6
        prev_tick, cur = tt, tp
    sec += (tick - prev_tick) / tpq * cur / 1e6
    return sec


def align(mid: mido.MidiFile, bpm: float) -> mido.MidiFile:
    """把 MIDI 重排到指定速度的统一时间轴。"""
    fixed_tempo = mido.bpm2tempo(bpm)

    def sec_to_tick(sec: float) -> int:
        return int(round(sec / (60.0 / bpm) * TPQ))

    events = collect_events(mid)
    tmap = build_tempo_map(events, mid.ticks_per_beat)
    old_tpq = mid.ticks_per_beat

    out = mido.MidiFile(type=1)
    out.ticks_per_beat = TPQ

    meta_track = mido.MidiTrack()
    meta_track.append(mido.MetaMessage("set_tempo", tempo=fixed_tempo, time=0))
    for tick, msg in events:
        if msg.type in ("time_signature", "key_signature"):
            meta_track.append(msg.copy(time=sec_to_tick(tick_to_sec(tick, tmap, old_tpq))))
    meta_track.sort(key=lambda m: m.time)
    prev = 0
    for m in meta_track:
        d = m.time - prev
        m.time = d
        prev += d
    out.tracks.append(meta_track)

    for tr in mid.tracks:
        if not any(m.type in ("note_on", "note_off") for m in tr):
            continue
        abs_t = 0
        notes = []
        active = {}
        for msg in tr:
            abs_t += msg.time
            if msg.type not in ("note_on", "note_off"):
                continue
            sec = tick_to_sec(abs_t, tmap, old_tpq)
            key = (msg.channel, msg.note)
            if msg.type == "note_on" and msg.velocity > 0:
                active.setdefault(key, []).append((sec, msg.velocity))
            elif active.get(key):
                sec_on, vel = active[key].pop(0)
                notes.append((sec_on, sec, msg.note, msg.channel, vel))
        for key, lst in active.items():
            for sec_on, vel in lst:
                notes.append((sec_on, sec_on + 0.1, key[1], key[0], vel))

        new_tr = mido.MidiTrack()
        for msg in tr:
            if msg.type == "track_name":
                new_tr.append(msg.copy(time=0))
        for msg in tr:
            if msg.type == "program_change":
                new_tr.append(msg.copy(channel=msg.channel, time=0))
                break
        notes.sort(key=lambda n: n[0])
        prev_tick = 0
        pending = []
        for sec_on, sec_off, pitch, ch, vel in notes:
            ton = sec_to_tick(sec_on)
            toff = max(sec_to_tick(sec_off), ton + 1)
            pending.append((ton, "on", pitch, ch, vel))
            pending.append((toff, "off", pitch, ch, vel))
        pending.sort(key=lambda x: (x[0], 0 if x[1] == "off" else 1))
        for tk, kind, pitch, ch, vel in pending:
            if kind == "on":
                m = mido.Message("note_on", channel=ch, note=pitch, velocity=vel, time=tk - prev_tick)
            else:
                m = mido.Message("note_off", channel=ch, note=pitch, velocity=0, time=tk - prev_tick)
            new_tr.append(m)
            prev_tick = tk
        out.tracks.append(new_tr)
    return out


def report(path: Path):
    mid = mido.MidiFile(str(path))
    events = collect_events(mid)
    tmap = build_tempo_map(events, mid.ticks_per_beat)
    bpms = [round(mido.tempo2bpm(tp), 1) for _, tp in tmap[:6]]
    secs = []
    for tr in mid.tracks:
        t = 0
        for msg in tr:
            t += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                secs.append(tick_to_sec(t, tmap, mid.ticks_per_beat))
    secs.sort()
    return f"{path.name:<14} tempo={bpms} 首音符={secs[0]:.1f}s 末音符={secs[-1]:.1f}s 共{len(secs)}音符"


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--audio", help="原始音频，用 beat-this 自动检测真实速度")
    ap.add_argument("--bpm", type=float, help="手动指定记谱速度（优先级高于 --audio）")
    ap.add_argument("--no-double", action="store_true", help="检测到的速度不 ×2")
    ap.add_argument("--dry", action="store_true")
    ns = ap.parse_args()

    bpm = resolve_bpm(audio=ns.audio, bpm=ns.bpm, double=not ns.no_double)

    paths = []
    for a in ns.inputs:
        p = Path(a)
        if p.is_dir():
            paths += [f for f in sorted(p.glob("*.mid")) if not f.name.startswith("._")]
        else:
            paths.append(p)

    print("=== 对齐前 ===")
    for p in paths:
        print("  " + report(p))

    if ns.dry:
        print("[dry] 不改写。")
        return

    print(f"=== 重写到统一时间轴 ({bpm:.1f}BPM) ===")
    for p in paths:
        mid = mido.MidiFile(str(p))
        aligned = align(mid, bpm)
        tmp = p.with_suffix(".mid.tmp")
        aligned.save(str(tmp))
        tmp.replace(p)

    print("=== 对齐后 ===")
    for p in paths:
        print("  " + report(p))


if __name__ == "__main__":
    main()
