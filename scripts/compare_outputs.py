#!/usr/bin/env python3
"""严格对比两个产物目录是否一一对应、完全一致。

用法: python compare_outputs.py <目录A> <目录B>
对比：
  - 音轨文件集合（wav/flac/mp3 名一一对应）
  - wav 音频逐样本（采样率/长度/峰值/逐样本最大差）
  - MIDI 轨数、音符数、每个音符 (pitch, start, end, velocity) 逐一比对
"""
import sys
from pathlib import Path
import numpy as np
import soundfile as sf
import mido


def midi_notes(path):
    """返回 (轨信息列表, 音符列表)。音符用绝对秒，排除骨架轨。"""
    m = mido.MidiFile(str(path))
    tpq = m.ticks_per_beat
    # 合并事件，构建 tempo map
    events = []
    for tr in m.tracks:
        t = 0
        for msg in tr:
            t += msg.time
            events.append((t, msg))
    events.sort(key=lambda x: x[0])
    tempo = 500000
    tmap = [(0, tempo)]
    for t, msg in events:
        if msg.type == "set_tempo":
            tmap.append((t, msg.tempo))
    tmap.sort()

    def tick2sec(tick):
        idx = 0
        sec = 0.0
        last_tick = 0
        cur = tmap[0][1]
        for tk, tp in tmap:
            if tk <= tick:
                sec += (tk - last_tick) / tpq * (cur / 1e6)
                last_tick = tk
                cur = tp
                idx += 1
            else:
                break
        sec += (tick - last_tick) / tpq * (cur / 1e6)
        return sec

    tracks = []
    notes = []
    for tr in m.tracks:
        names = [x.name for x in tr if x.type == "track_name"]
        progs = [(x.channel, x.program) for x in tr if x.type == "program_change"]
        np_ = sum(1 for x in tr if x.type == "note_on" and x.velocity > 0)
        if np_ > 0:
            tracks.append({"name": names[0] if names else "?", "notes": np_, "programs": progs})
        t = 0
        active = {}
        for msg in tr:
            t += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                active.setdefault((msg.channel, msg.note), []).append((tick2sec(t), msg.velocity))
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                lst = active.get((msg.channel, msg.note))
                if lst:
                    st, vel = lst.pop(0)
                    notes.append((round(st, 4), round(tick2sec(t), 4), msg.note, vel))
    notes.sort()
    return tracks, notes


def compare(a, b):
    print(f"目录A: {a}")
    print(f"目录B: {b}")
    print("=" * 70)
    all_ok = True

    # 音轨名集合
    def stems(d):
        out = {}
        for f in d.iterdir():
            if f.name.startswith("._") or f.is_dir():
                continue
            stem = f.stem
            out.setdefault(stem, set()).add(f.suffix.lower().lstrip("."))
        return out

    sa, sb = stems(a), stems(b)
    if set(sa) != set(sb):
        print(f"[音轨名不一致] A={sorted(sa)} B={sorted(sb)}")
        all_ok = False
    else:
        print(f"[音轨名] {len(sa)} 条，一一对应 ✓")

    # wav 逐样本对比
    for name in sorted(set(sa) & set(sb)):
        if "wav" in sa[name] and "wav" in sb[name]:
            x, sx = sf.read(str(a / f"{name}.wav"))
            y, sy = sf.read(str(b / f"{name}.wav"))
            if sx != sy or x.shape != y.shape:
                print(f"  {name}.wav 采样率/长度不同: A={sx}/{x.shape} B={sy}/{y.shape}")
                all_ok = False
                continue
            diff = float(np.abs(x - y).max())
            tag = "完全一致" if diff == 0 else f"最大差={diff:.2e}"
            print(f"  {name}.wav  时长={len(x)/sx:.1f}s  {tag}")
            if diff > 1e-6:
                all_ok = False

    # MIDI 对比
    for name in sorted(set(sa) & set(sb)):
        if "mid" in sa[name] and "mid" in sb[name]:
            ta, na = midi_notes(a / f"{name}.mid")
            tb, nb = midi_notes(b / f"{name}.mid")
            tmatch = ta == tb
            nmatch = na == nb
            print(f"  {name}.mid  轨A={len(ta)}/{ta} 轨B={len(tb)}/{tb}")
            print(f"           音符A={len(na)} 音符B={len(nb)}  轨一致={tmatch} 音符一致={nmatch}")
            if not tmatch or not nmatch:
                all_ok = False
                # 找前几个差异
                for i, (x, y) in enumerate(zip(na, nb)):
                    if x != y:
                        print(f"           首个音符差异 idx={i}: A={x} B={y}")
                        break

    print("=" * 70)
    print("结论:", "完全一致 ✓✓✓" if all_ok else "存在差异 ✗")
    return all_ok


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("用法: compare_outputs.py <目录A> <目录B>")
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
