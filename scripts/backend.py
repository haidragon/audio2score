#!/usr/bin/env python3
"""audio2score Studio 的后端接口（供 GUI 调用）。

设计：每个子命令从 stdin 读一个 JSON 对象，处理后向 stdout 打一行 JSON 结果。
进度/日志走 stderr（带进度百分比），结果走 stdout，互不干扰。

子命令：
  probe          探测音频（时长/采样率）
  detect_bpm     从音频检测真实 BPM（不写死）
  list_models    列出可用模型/格式
  list_stems     列出某产物目录里的音轨及各格式文件
  separate       分离音轨 + 可选转录 MIDI
  merge          合并选中的 MIDI 轨
  waveform       生成音频波形峰值（供 GUI 画波形）
  midi_notes     读取 MIDI 的音符（供 GUI 画钢琴卷帘）

所有路径/产物锁在项目目录内，全程离线。
"""
import json
import sys
import os
import subprocess
import shutil
from pathlib import Path

# A2S_ROOT 由打包后的 App 注入，指向 bundle 内 Resources；源码运行时回退到脚本上级目录
ROOT = Path(os.environ.get("A2S_ROOT", Path(__file__).resolve().parent.parent))
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

# 锁死离线与本地缓存
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TORCH_HOME", str(ROOT / ".torch"))
os.environ.setdefault("TMPDIR", str(ROOT / ".tmp"))

STEMS_4S = ["drums", "bass", "other", "vocals"]
STEMS_6S = ["drums", "bass", "other", "vocals", "guitar", "piano"]

# 中文显示名
STEM_CN = {
    "drums": "鼓", "bass": "贝斯", "other": "其他",
    "vocals": "人声", "guitar": "吉他", "piano": "钢琴",
}


_REAL_STDOUT = sys.stdout  # 保存真正的结果通道

def out(obj):
    _REAL_STDOUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    _REAL_STDOUT.flush()


def log(msg, pct=None):
    sys.stderr.write(json.dumps({"log": msg, "pct": pct}, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def resolve(path):
    """相对路径按项目根目录解析。"""
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def cmd_probe(a):
    from audio_io import probe_audio
    p = resolve(a["audio"])
    sr, channels, frames = probe_audio(str(p))
    out({"ok": True, "audio": str(p), "duration": round(frames / sr, 2),
         "samplerate": sr, "channels": channels})


def cmd_detect_bpm(a):
    from align_midi_time import resolve_bpm
    audio = resolve(a["audio"]) if a.get("audio") else None
    bpm = resolve_bpm(audio=audio, bpm=a.get("bpm"), double=a.get("double", True))
    out({"ok": True, "bpm": round(bpm, 2), "notation_bpm": round(bpm, 2)})


def cmd_list_models(a):
    out({"ok": True, "models": [
        {"key": "4s", "name": "4 轨（推荐，质量最好）", "stems": STEMS_4S},
        {"key": "6s", "name": "6 轨（含吉他/钢琴）", "stems": STEMS_6S},
    ], "formats": ["wav", "flac", "mp3"]})


def cmd_list_stems(a):
    """列出产物目录里的音轨：每轨有哪些格式文件、音符数、时长。"""
    import mido
    import soundfile as sf
    d = resolve(a["dir"])
    if not d.exists():
        out({"ok": True, "dir": str(d), "stems": []})
        return
    stems = []
    audio_ext = ("wav", "flac", "mp3")
    # 只列标准音轨名，排除合并产物（如 三轨合奏_*.mid）
    known = set(STEMS_6S)
    seen = set()
    for f in sorted(d.iterdir()):
        if f.name.startswith("._") or f.is_dir():
            continue
        stem = f.stem
        if stem in known:
            seen.add(stem)
    # 按标准音轨顺序 + 中文名匹配
    order = {s: i for i, s in enumerate(STEMS_6S)}
    for stem in sorted(seen, key=lambda s: order.get(s, 99)):
        files = {}
        for ext in audio_ext:
            p = d / f"{stem}.{ext}"
            if p.exists():
                files[ext] = str(p)
        mid = d / f"{stem}.mid"
        notes = 0
        if mid.exists():
            try:
                m = mido.MidiFile(str(mid))
                notes = sum(1 for t in m.tracks for x in t if x.type == "note_on" and x.velocity > 0)
            except Exception:
                pass
        dur = 0
        first_audio = next((files[e] for e in audio_ext if e in files), None)
        if first_audio:
            try:
                info = sf.info(first_audio)
                dur = round(info.frames / info.samplerate, 2)
            except Exception:
                pass
        stems.append({"name": stem, "cn": STEM_CN.get(stem, stem),
                      "files": files, "mid": str(mid) if mid.exists() else None,
                      "notes": notes, "duration": dur})
    out({"ok": True, "dir": str(d), "stems": stems})


def cmd_separate(a):
    """分离音轨（+可选批量转录）。全程走现有脚本逻辑。

    性能优化：导出 MIDI 时用 batch_transcribe.py，模型只加载一次，
    循环转录所有音轨；不再逐轨重启进程重复加载 5.1G 模型。
    """
    import numpy as np
    import soundfile as sf
    from separate import (load_config, load_audio, separate_torch, separate_mlx,
                          save_audio)

    audio = resolve(a["audio"])
    outdir = resolve(a["outdir"])
    outdir.mkdir(parents=True, exist_ok=True)
    model = a.get("model", "4s")
    fmt = a.get("format", "flac")
    device = a.get("device", "mps")
    shifts = int(a.get("shifts", 1))
    do_midi = bool(a.get("midi", False))
    stems_sel = a.get("stems") or None  # list 或 None

    log(f"加载模型 {model} ...", 5)
    cfg = load_config(model)
    sr = 44100
    log(f"读取音频 {audio.name} ...", 10)
    wav = load_audio(str(audio), sr)
    duration = wav.shape[-1] / sr
    log(f"分离中（时长 {duration:.1f}s）...", 20)

    backend = "mlx" if model == "6s" else "torch"
    if backend == "mlx":
        sources, names, _ = separate_mlx(wav, cfg, shifts)
    else:
        sources, names, _ = separate_torch(wav, cfg, device, shifts)

    # 先写出所有音轨音频（临时 wav 供转录用）
    total = len(names)
    results = []
    selected = []
    for i, name in enumerate(names):
        if stems_sel and name not in stems_sel:
            continue
        arr = sources[i]
        log(f"写出 {name} ...", 20 + int(45 * (i + 1) / total))
        save_audio(arr, outdir / f"{name}.{fmt}", fmt, sr)
        selected.append((name, arr))
        results.append({"name": name, "cn": STEM_CN.get(name, name),
                        "audio": str(outdir / f"{name}.{fmt}"),
                        "mid": None})

    # BPM 检测（供 GUI 显示 + 转录对齐）
    bpm = None
    try:
        from align_midi_time import resolve_bpm
        bpm = round(resolve_bpm(audio=audio), 2)
    except Exception as e:
        log(f"BPM 检测跳过: {e}")

    # ★ 批量转录：模型只加载一次，循环转录所有选中音轨
    if do_midi and selected:
        log(f"批量转录 {len(selected)} 条音轨（模型只加载一次）...", 66)
        tmp_dir = ROOT / ".tmp" / f"batch_{os.getpid()}"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        wavs, outs = {}, {}
        for name, arr in selected:
            wavs[name] = str(tmp_dir / f"{name}.wav")
            outs[name] = str(outdir / f"{name}.mid")
            sf.write(wavs[name], np.clip(arr.T, -1.0, 1.0), sr, format="WAV")
        payload = {"wavs": wavs, "outs": outs, "bpm": bpm, "device": device}
        try:
            bt = subprocess.run(
                [str(ROOT / ".venv" / "bin" / "python"),
                 str(ROOT / "scripts" / "batch_transcribe.py")],
                input=json.dumps(payload), text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env={**os.environ, "TORCH_HOME": str(ROOT / ".torch"),
                     "HF_HUB_OFFLINE": "1", "TMPDIR": str(ROOT / ".tmp")},
            )
            # 转发批量转录的进度行
            for ln in bt.stderr.splitlines():
                try:
                    v = json.loads(ln)
                    if "pct" in v:
                        log(v.get("log", ""), v["pct"])
                except Exception:
                    pass
            bres = json.loads(bt.stdout.strip().splitlines()[-1]) if bt.stdout.strip() else {}
            for r in results:
                dn = bres.get("done", {}).get(r["name"], {})
                if dn.get("mid") and Path(dn["mid"]).exists():
                    r["mid"] = dn["mid"]
        except Exception as e:
            log(f"批量转录失败: {e}")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    log("完成", 100)
    out({"ok": True, "outdir": str(outdir), "duration": round(duration, 2),
         "bpm": bpm, "stems": results})


def cmd_merge(a):
    """合并选中的 MIDI 轨（人声置顶、避 ch9、tempo 一致校验）。"""
    import mido
    d = resolve(a["dir"])
    outpath = resolve(a["out"])
    names = a["stems"]  # 有序列表
    inpaths = [d / f"{n}.mid" for n in names]
    missing = [str(p) for p in inpaths if not p.exists()]
    if missing:
        out({"ok": False, "error": "缺少 MIDI: " + ", ".join(missing)})
        return
    # 校验 tempo 一致
    tempos = set()
    for p in inpaths:
        m = mido.MidiFile(str(p))
        for t in m.tracks:
            for x in t:
                if x.type == "set_tempo":
                    tempos.add(round(mido.tempo2bpm(x.tempo), 1))
    if len(tempos) > 1:
        out({"ok": False, "error": f"输入轨 tempo 不一致 {sorted(tempos)}，请先对齐"})
        return
    # 调用 merge_midi 的核心（作为子进程或内联）——这里内联重实现关键逻辑
    CHANNELS = [0, 1, 2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 15]
    merged = mido.MidiFile(type=1)
    merged.ticks_per_beat = 480
    tempo_val = mido.bpm2tempo(next(iter(tempos)) if tempos else 120.0)
    meta = mido.MidiTrack()
    meta.append(mido.MetaMessage("track_name", name="Tempo", time=0))
    meta.append(mido.MetaMessage("set_tempo", tempo=tempo_val, time=0))
    # 人声置顶
    def is_vocal(n):
        return any(k in n.lower() for k in ("voice", "vocal", "sing")) or "人声" in n or "唱" in n
    def is_drum(n):
        return "drum" in n.lower() or "鼓" in n
    inpaths_sorted = sorted(inpaths, key=lambda p: (0 if is_vocal(p.stem) else 1))
    # 收集每轨主轨
    loaded = []
    for p in inpaths_sorted:
        src = mido.MidiFile(str(p))
        main_tr = next((t for t in src.tracks if any(m.type == "note_on" and m.velocity > 0 for m in t)), None)
        if main_tr:
            loaded.append((p, src, main_tr))
    used = set()
    for p, src, main_tr in loaded:
        nm = next((m.name for m in main_tr if m.type == "track_name"), p.stem)
        ch = next((c for c in CHANNELS if c not in used), 0)
        used.add(ch)
        newtr = mido.MidiTrack()
        newtr.append(mido.MetaMessage("track_name", name=nm, time=0))
        newtr.append(mido.MetaMessage("set_tempo", tempo=tempo_val, time=0))
        for m in main_tr:
            if m.type in ("track_name", "set_tempo"):
                continue
            mm = m.copy()
            if m.type in ("note_on", "note_off"):
                mm.channel = ch
            if m.type == "program_change":
                mm.channel = ch
            newtr.append(mm)
        merged.tracks.append(newtr)
    merged.tracks.insert(0, meta)
    outpath.parent.mkdir(parents=True, exist_ok=True)
    merged.save(str(outpath))
    out({"ok": True, "out": str(outpath), "stems": [p.stem for p, _, _ in loaded],
         "tempo": round(next(iter(tempos)), 2) if tempos else 120.0})


def cmd_waveform(a):
    """生成波形峰值数组（降采样，供 GUI 画波形）。"""
    import soundfile as sf
    import numpy as np
    p = resolve(a["audio"])
    points = int(a.get("points", 200))
    info = sf.info(str(p))
    data, sr = sf.read(str(p), dtype="float32", always_2d=True)
    mono = data.mean(axis=1)
    n = len(mono)
    block = max(1, n // points)
    peaks = []
    for i in range(0, n, block):
        seg = mono[i:i + block]
        peaks.append(round(float(np.abs(seg).max()), 4))
    out({"ok": True, "peaks": peaks, "duration": round(n / sr, 2)})


def cmd_waveforms(a):
    """一次生成所有音轨的波形峰值（供 GUI 多轨视图画波形）。

    输入: {"dir": 产物目录, "names": [轨名...], "points": 每轨采样点数}
    输出: {"ok":true, "tracks":[{"name":..,"peaks":[..],"duration":..}], "duration": 全局最长时长}
    """
    import soundfile as sf
    import numpy as np
    d = resolve(a["dir"])
    names = a.get("names") or []
    points = int(a.get("points", 200))
    tracks = []
    gmax = 0.0
    for name in names:
        f = None
        for ext in ("flac", "wav", "mp3"):
            p = d / f"{name}.{ext}"
            if p.exists():
                f = p
                break
        if f is None:
            tracks.append({"name": name, "peaks": [], "duration": 0.0})
            continue
        info = sf.info(str(f))
        data, sr = sf.read(str(f), dtype="float32", always_2d=True)
        mono = data.mean(axis=1)
        n = len(mono)
        dur = n / sr
        gmax = max(gmax, dur)
        block = max(1, n // points)
        peaks = [round(float(np.abs(mono[i:i + block]).max()), 4)
                 for i in range(0, n, block)]
        tracks.append({"name": name, "peaks": peaks, "duration": round(dur, 2)})
    out({"ok": True, "tracks": tracks, "duration": round(gmax, 2)})


def cmd_midi_notes(a):
    """读取 MIDI 音符（供 GUI 画钢琴卷帘）。"""
    import mido
    p = resolve(a["midi"])
    m = mido.MidiFile(str(p))
    # 用 tempo map 把 tick 精确换算成秒（支持变速）
    from align_midi_time import collect_events, build_tempo_map, tick_to_sec
    all_events = collect_events(m)
    tmap = build_tempo_map(all_events, default_tempo=500000)
    tpq = m.ticks_per_beat
    notes = []
    for ti, tr in enumerate(m.tracks):
        t = 0
        active = {}
        for msg in tr:
            t += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                active[(msg.channel, msg.note)] = (t, msg.velocity)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                key = (msg.channel, msg.note)
                if key in active:
                    st, vel = active.pop(key)
                    notes.append({"track": ti, "pitch": msg.note,
                                  "start": round(tick_to_sec(st, tmap, tpq), 3),
                                  "end": round(tick_to_sec(t, tmap, tpq), 3), "vel": vel})
    out({"ok": True, "notes": notes, "count": len(notes),
         "range": [min((n["pitch"] for n in notes), default=0),
                   max((n["pitch"] for n in notes), default=0)]})


def _notes_from(m):
    """从 MidiFile 提取音符（供 cmd_view_midi 复用）。"""
    from align_midi_time import collect_events, build_tempo_map, tick_to_sec
    tmap = build_tempo_map(collect_events(m), default_tempo=500000)
    tpq = m.ticks_per_beat
    notes = []
    for ti, tr in enumerate(m.tracks):
        t = 0
        active = {}
        for msg in tr:
            t += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                active[(msg.channel, msg.note)] = (t, msg.velocity)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                key = (msg.channel, msg.note)
                if key in active:
                    st, vel = active.pop(key)
                    notes.append({"track": ti, "pitch": msg.note,
                                  "start": round(tick_to_sec(st, tmap, tpq), 3),
                                  "end": round(tick_to_sec(t, tmap, tpq), 3), "vel": vel})
    return notes


# 转录锁：MuScriptor 加载 5.1G 模型，绝不能并发（会把内存/CPU 干死）。
# 用跨进程文件锁（fcntl.flock）——因为 GUI 每个转录请求是独立的 backend.py 进程，
# 进程内 threading.Lock 无效，必须用文件锁才能串行化。
import fcntl as _fcntl
_TRANSCRIBE_LOCK_FILE = ROOT / ".tmp" / "transcribe.lock"

def cmd_view_midi(a):
    """查看音符：若 .mid 不存在则用该轨音频现场转录，再返回音符。
    转录全局串行（一次只加载一个模型）；进度通过 stderr log(pct) 输出。
    """
    import mido
    import soundfile as sf
    mid = resolve(a["midi"])
    audio = resolve(a.get("audio", ""))
    cached = mid.exists() and mid.stat().st_size > 0
    if cached:
        # 进度必须单调递增：不要先报 100% 再回落 95%（用户会以为"卡在 95 回到解放前"）
        log("读取缓存的 MIDI…", 40)
    else:
        if not audio or not audio.exists():
            out({"ok": False, "error": "缺少 MIDI 且无对应音轨音频"})
            return
        import shutil
        free = shutil.disk_usage(str(mid.parent) if mid.parent.exists() else str(ROOT)).free
        if free < 50 * 1024 * 1024:
            out({"ok": False, "error": f"磁盘空间不足（剩余 {free/1024/1024:.0f} MB），无法生成 MIDI，请先清理空间"})
            return
        log("等待转录队列…", 5)
        _TRANSCRIBE_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        _lf = open(_TRANSCRIBE_LOCK_FILE, "w")
        _fcntl.flock(_lf, _fcntl.LOCK_EX)   # 跨进程排他锁：一次只转一个，避免多份模型吃爆内存
        try:
            log("读取音频…", 12)
            from separate import transcribe_to_midi
            data, sr = sf.read(str(audio), dtype="float32", always_2d=True)
            log("加载转录模型（首次较慢）…", 20)
            mid.parent.mkdir(parents=True, exist_ok=True)
            transcribe_to_midi(data.T, mid, sr)
            # 盘满时可能留下 0 字节残留文件，必须清掉否则以后一直被当成缓存
            if mid.exists() and mid.stat().st_size == 0:
                mid.unlink()
            log("转录完成", 90)
        finally:
            _fcntl.flock(_lf, _fcntl.LOCK_UN)
            _lf.close()
    if not mid.exists() or mid.stat().st_size == 0:
        out({"ok": False, "error": "转录未生成有效 MIDI（可能是磁盘空间不足）"})
        return
    log("解析音符…", 95)
    notes = _notes_from(mido.MidiFile(str(mid)))
    log("音符就绪", 100)
    out({"ok": True, "notes": notes, "count": len(notes), "cached": cached,
         "range": [min((n["pitch"] for n in notes), default=0),
                   max((n["pitch"] for n in notes), default=0)]})

def cmd_score_notes(a):
    """生成五线谱音符数据（供 GUI Canvas 画五线谱）。

    从已有 .mid 用 music21 解析出每个音符的五线谱信息：
    step/octave/alter(升降号)/diatonic(纵向位置)/start_sec/dur_sec/时值。
    不加载任何大模型。若 .mid 不存在则返回 need_midi 让 GUI 提示先转录。
    """
    import os
    from music21 import converter
    mid = resolve(a["midi"])
    if not mid.exists():
        # 现场转录该轨（复用全局文件锁，绝不并发加载多份 5.1G 模型）
        audio = resolve(a.get("audio", ""))
        if not audio or not audio.exists():
            out({"ok": False, "need_midi": True, "error": "缺少 MIDI 且无对应音轨音频"})
            return
        log("乐谱：等待转录队列…", 5)
        import fcntl as _f
        lk = ROOT / ".tmp" / "transcribe.lock"
        lk.parent.mkdir(parents=True, exist_ok=True)
        with open(lk, "w") as lf:
            _f.flock(lf, _f.LOCK_EX)
            if not mid.exists():
                log("乐谱：加载模型转录…", 20)
                try:
                    import soundfile as sf
                    from separate import transcribe_to_midi
                    data, sr = sf.read(str(audio), dtype="float32", always_2d=True)
                    mid.parent.mkdir(parents=True, exist_ok=True)
                    transcribe_to_midi(data.T, mid, sr)
                except Exception as e:
                    out({"ok": False, "error": f"转录失败: {e}"})
                    return
            _f.flock(lf, _f.LOCK_UN)
        log("乐谱：转录完成", 40)
    cfg = ROOT / ".cache" / "music21"
    cfg.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(cfg)
    try:
        score = converter.parse(str(mid))
    except Exception as e:
        out({"ok": False, "error": f"解析 MIDI 失败: {e}"})
        return
    # tempo -> 每拍秒数
    bpm = 120.0
    for m in score.recurse().getElementsByClass('MetronomeMark'):
        bpm = m.number
        break
    sec_per_beat = 60.0 / max(1.0, bpm)
    notes = []
    # 取音符最多的轨（主乐器轨）；用累积拍位置，避免 measure 相对 offset 导致时间塌缩
    part = max(score.parts, key=lambda p: len(list(p.recurse().notes))) if score.parts else None
    beat = 0.0
    if part:
        for x in part.recurse().notesAndRests:
            ql = float(x.duration.quarterLength)
            if x.isNote:
                p_ = x.pitch
                diatonic = (p_.octave * 7 + "CDEFGAB".index(p_.step))
                notes.append({"step": p_.step, "oct": p_.octave, "alter": int(p_.alter or 0),
                              "diatonic": diatonic, "beat": round(beat, 3),
                              "start": round(beat * sec_per_beat, 3),
                              "dur": round(ql * sec_per_beat, 3),
                              "beats": round(ql, 3), "type": x.duration.type})
            beat += ql
    out({"ok": True, "notes": notes, "count": len(notes), "bpm": round(bpm, 1),
         "beats": round(float(beat), 2),
         "duration": round(max((n["start"]+n["dur"] for n in notes), default=0), 2)})


def cmd_full_score(a):
    """出版级五线谱：mid -> MusicXML -> verovio SVG（逐页），返回 SVG 文件路径与每页拍范围。

    mode:
      - fast (默认)：music21 从已有 .mid 转 MusicXML，零大模型。
      - duet：DuET 可读制谱（调号/分手/连音线），较慢且 CC BY-NC 非商用许可。
        duet 会调用 transcribe_duet.sh 流水线，需原始音频；同样走全局文件锁串行。
    缺 .mid 时现场转录（复用 .tmp/transcribe.lock 文件锁）。
    进度 log(pct)：转录 0-40 / 制谱 40-65 / 渲染 65-95 / 完成 100。
    """
    import fcntl as _f
    import time as _time

    mode = a.get("mode", "fast")
    mid = resolve(a["midi"])
    audio = resolve(a.get("audio", "")) if a.get("audio") else None
    name = a.get("name") or mid.stem or "score"
    # 每首曲的渲染缓存：.tmp/score_cache/<name>/
    cache = ROOT / ".tmp" / "score_cache" / name
    cache.mkdir(parents=True, exist_ok=True)

    # ---- 1) 确保 .mid 存在（缺则现场转录，走全局锁串行）----
    if not mid.exists():
        if not audio or not audio.exists():
            out({"ok": False, "need_midi": True, "error": "缺少 MIDI 且无对应音轨音频"})
            return
        log("乐谱：等待转录队列…", 5)
        lk = ROOT / ".tmp" / "transcribe.lock"
        lk.parent.mkdir(parents=True, exist_ok=True)
        with open(lk, "w") as lf:
            _f.flock(lf, _f.LOCK_EX)
            try:
                if not mid.exists():
                    log("乐谱：加载模型转录…", 20)
                    import soundfile as sf
                    from separate import transcribe_to_midi, load_audio
                    wav = load_audio(str(audio), 48000)
                    mid.parent.mkdir(parents=True, exist_ok=True)
                    transcribe_to_midi(wav, mid, 48000)
            except Exception as e:
                out({"ok": False, "error": f"转录失败: {e}"})
                return
            finally:
                _f.flock(lf, _f.LOCK_UN)
        log("乐谱：转录完成", 40)
    else:
        log("乐谱：已有 MIDI", 10)

    # ---- 2) 制谱：mid -> MusicXML ----
    xml = cache / "score.musicxml"
    if mode == "duet":
        # DuET 可读制谱（CC BY-NC：非商用许可，GUI 已标注）
        log("DuET 可读制谱（较慢）…", 45)
        try:
            from duet_engrave import engrave_midi
            ok, err = engrave_midi(mid, xml, log=log)
        except Exception as e:
            ok, err = False, str(e)
        if not ok:
            log(f"DuET 制谱失败，回退 music21: {err}", 55)
            mode_used = "fast-fallback"
            ok = _midi_to_xml(mid, xml)
        else:
            mode_used = "duet"
    else:
        log("music21 快速制谱…", 55)
        ok = _midi_to_xml(mid, xml)
        mode_used = "fast"
    if not ok or not xml.exists():
        out({"ok": False, "error": "MusicXML 生成失败"})
        return

    # ---- 3) verovio 渲染分页 SVG ----
    log("verovio 渲染谱面…", 70)
    try:
        from render_score import render_score as _render
        # verovio 渲染很快，每次重渲染避免缓存不一致
        r = _render(str(xml), str(cache))
    except Exception as e:
        out({"ok": False, "error": f"渲染失败: {e}"})
        return
    if not r.get("ok"):
        out({"ok": False, "error": r.get("error", "渲染失败")})
        return

    # 谱面 tempo（记谱拍速）通常只有音乐真实速度的一半（记谱按八分网格双倍密度）。
    # 红线必须用【音频检测的真实记谱速度】换算，才能与实际播放严格对齐。
    real_bpm = _stable_bpm()           # 全局速度基准，提取时锁定，不被后续检测覆盖
    if not real_bpm:
        try:
            from align_midi_time import read_cached_bpm
            real_bpm = read_cached_bpm()   # 转录时已检测并缓存（如 315.79）
        except Exception:
            pass
    if not real_bpm and audio:
        try:
            from align_midi_time import detect_bpm
            real_bpm = detect_bpm(audio)
        except Exception:
            pass
    if not real_bpm:
        real_bpm = (r.get("bpm") or 120.0) * 2.0  # 兜底：谱面 bpm 的双倍

    log("谱面完成", 100)
    out({"ok": True, "mode": mode_used,
         "pages": r["pages"], "page_beats": r["page_beats"],
         "total_beats": r["total_beats"], "bpm": r["bpm"],
         "real_bpm": round(float(real_bpm), 2),
         "ratios": r.get("ratios", []), "playheads": r.get("playheads", []),
         "count": r["count"], "xml": str(xml), "name": name})


def cmd_render_midi(a):
    """把 MIDI 用简易合成（衰减正弦+泛音，模拟钢琴）渲染成 wav 供试听。零外部依赖。"""
    import mido
    import numpy as np
    import soundfile as sf
    p = resolve(a["midi"])
    outpath = resolve(a.get("out", str(p.with_suffix(".preview.wav"))))
    m = mido.MidiFile(str(p))
    sr = 22050
    tpq = m.ticks_per_beat
    tempo = 500000
    ev = collect_events_safe(m)
    for _, msg in ev:
        if msg.type == "set_tempo":
            tempo = msg.tempo
            break
    sec_per_tick = (tempo / 1e6) / tpq
    # 收集所有音符 (start_sec, dur_sec, pitch, vel)
    notes = []
    for tr in m.tracks:
        t = 0
        active = {}
        for msg in tr:
            t += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                active.setdefault((msg.channel, msg.note), []).append((t, msg.velocity))
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                key = (msg.channel, msg.note)
                if key in active and active[key]:
                    st, vel = active[key].pop(0)
                    dur = max(0.05, (t - st) * sec_per_tick)
                    notes.append((st * sec_per_tick, dur, msg.note, vel))
    if not notes:
        out({"ok": False, "error": "MIDI 无音符"})
        return
    total = max(st + dur for st, dur, _, _ in notes) + 0.5
    buf = np.zeros(int(total * sr), dtype=np.float32)
    for st, dur, pitch, vel in notes:
        freq = 440.0 * (2.0 ** ((pitch - 69) / 12.0))
        start = int(st * sr)
        n = int(dur * sr)
        if start >= len(buf) or n <= 0:
            continue
        n = min(n, len(buf) - start)
        t = np.arange(n) / sr
        # 基频 + 2/3 次泛音，指数衰减包络，模拟钢琴
        env = np.exp(-3.0 * t / max(dur, 0.1)) * np.minimum(1.0, t * 200)
        wave = (np.sin(2 * np.pi * freq * t)
                + 0.4 * np.sin(2 * np.pi * freq * 2 * t)
                + 0.2 * np.sin(2 * np.pi * freq * 3 * t))
        buf[start:start + n] += (wave * env * (vel / 127.0) * 0.25).astype(np.float32)
    buf = np.clip(buf, -1, 1)
    outpath.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(outpath), buf, sr)
    out({"ok": True, "out": str(outpath), "duration": round(total, 2), "notes": len(notes)})


def collect_events_safe(m):
    ev = []
    for tr in m.tracks:
        t = 0
        for msg in tr:
            t += msg.time
            ev.append((t, msg))
    ev.sort(key=lambda x: x[0])
    return ev


def _merge_midi(d, names, outpath):
    """合并多个 MIDI（人声置顶、避 ch9、tempo 一致），返回 (ok, msg)。"""
    import mido
    inpaths = [d / f"{n}.mid" for n in names]
    missing = [str(p) for p in inpaths if not p.exists()]
    if missing:
        return False, "缺少 MIDI: " + ", ".join(missing)
    tempos = set()
    for p in inpaths:
        m = mido.MidiFile(str(p))
        for t in m.tracks:
            for x in t:
                if x.type == "set_tempo":
                    tempos.add(round(mido.tempo2bpm(x.tempo), 1))
    CHANNELS = [0, 1, 2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 15]
    merged = mido.MidiFile(type=1); merged.ticks_per_beat = 480
    tempo_val = mido.bpm2tempo(next(iter(tempos)) if tempos else 120.0)
    meta = mido.MidiTrack()
    meta.append(mido.MetaMessage("track_name", name="Tempo", time=0))
    meta.append(mido.MetaMessage("set_tempo", tempo=tempo_val, time=0))
    def is_vocal(n):
        return any(k in n.lower() for k in ("voice", "vocal", "sing")) or "人声" in n or "唱" in n
    inpaths_sorted = sorted(inpaths, key=lambda p: (0 if is_vocal(p.stem) else 1))
    used = set()
    for p in inpaths_sorted:
        src = mido.MidiFile(str(p))
        main_tr = next((t for t in src.tracks if any(m.type == "note_on" and m.velocity > 0 for m in t)), None)
        if not main_tr:
            continue
        nm = next((m.name for m in main_tr if m.type == "track_name"), p.stem)
        ch = next((c for c in CHANNELS if c not in used), 0); used.add(ch)
        newtr = mido.MidiTrack()
        newtr.append(mido.MetaMessage("track_name", name=nm, time=0))
        newtr.append(mido.MetaMessage("set_tempo", tempo=tempo_val, time=0))
        for m in main_tr:
            if m.type in ("track_name", "set_tempo"):
                continue
            mm = m.copy()
            if m.type in ("note_on", "note_off", "program_change"):
                mm.channel = ch
            newtr.append(mm)
        merged.tracks.append(newtr)
    merged.tracks.insert(0, meta)
    outpath.parent.mkdir(parents=True, exist_ok=True)
    merged.save(str(outpath))
    return True, "ok"


def _mix_audio(d, names, outpath, fmt):
    """把多个音轨音频混音成一个（对齐到最短长度，归一化防削波），写出指定格式。"""
    import soundfile as sf
    import numpy as np
    arrs = []
    for n in names:
        src = d / f"{n}.wav"
        if not src.exists():
            continue
        data, sr = sf.read(str(src), dtype="float32", always_2d=True)
        arrs.append(data)
    if not arrs:
        return False, "没有可混音的音频"
    n = min(len(a) for a in arrs)
    ch = max(a.shape[1] for a in arrs)
    mix = np.zeros((n, ch), dtype="float32")
    for a in arrs:
        seg = a[:n]
        if seg.shape[1] < ch:
            seg = np.concatenate([seg, np.zeros((n, ch - seg.shape[1]), dtype="float32")], axis=1)
        mix += seg
    mix /= len(arrs)
    peak = float(np.abs(mix).max())
    if peak > 1.0:
        mix = mix / peak
    from separate import save_audio
    outpath.parent.mkdir(parents=True, exist_ok=True)
    save_audio(mix.T, outpath, fmt, sr)
    return True, "ok"


def _midi_to_xml(src, dst):
    """用 music21 把 MIDI 转 MusicXML（纯本地，零大模型加载）。返回是否成功。"""
    try:
        import os
        from music21 import converter
        cfg = ROOT / ".cache" / "music21"
        cfg.mkdir(parents=True, exist_ok=True)
        os.environ["HOME"] = str(cfg)
        score = converter.parse(str(src))
        try:
            # 单轨转录常被 music21 自动拆成多 voice（<backup> 多层声部叠加），
            # 导出前展平成单旋律线；展平失败不阻塞导出，只记日志。
            from midi2xml import monoize_score
            monoize_score(score)
        except Exception as e:
            log(f"voice 展平跳过 {src.name}: {e}", 95)
        score.write("musicxml", fp=str(dst))
        return dst.exists()
    except Exception as e:
        log(f"MusicXML 转换失败 {src.name}: {e}", 95)
        return False


def cmd_export(a):
    """按弹框选择导出：每轨勾选格式 + 可选合并轨。

    资源策略（防止把电脑打死）：
    - 本命令不加载任何大模型。wav/flac/mp3/midi 直接复制已有产物；
      musicxml 用 music21 从已有 .mid 转换（零模型）。
    - 若缺 .mid，跳过该格式并在结果 missing 里标注，提示用户先用「音符/乐谱」按钮生成。
    - 进度逐项递增 log(pct)，GUI 进度条从左到右显示。
    """
    d = resolve(a["dir"])
    outdir = resolve(a.get("outdir", str(d / "导出")))
    outdir.mkdir(parents=True, exist_ok=True)
    rows = a.get("rows", [])       # [{name, sel, wav, flac, mp3, midi, xml}]
    merge = a.get("merge", {})     # {on, wav, flac, mp3, midi, xml}
    # GUI 传的 key 是 xml；后端内部统一用 musicxml，这里归一化一次
    for _r in rows:
        if "xml" in _r:
            _r["musicxml"] = _r.pop("xml")
    if "xml" in merge:
        merge["musicxml"] = merge.pop("xml")
    fmts = ("wav", "flac", "mp3", "midi", "musicxml")
    files, missing = [], []

    # 总步数（进度分母）
    total = 0
    for row in rows:
        if not row.get("sel", True):
            continue
        total += sum(1 for f in fmts if row.get(f))
    if merge.get("on"):
        total += sum(1 for f in fmts if merge.get(f))
    total = max(1, total)
    step = [0]

    def tick(label):
        step[0] += 1
        log(label, int(95 * step[0] / total))

    # 1) 每条选中轨的勾选格式
    for row in rows:
        if not row.get("sel", True):
            continue
        name = row.get("name", "")
        for fmt in fmts:
            if not row.get(fmt):
                continue
            src = d / f"{name}.mid" if fmt in ("midi", "musicxml") else d / f"{name}.{fmt}"
            ext = "mid" if fmt == "midi" else ("musicxml" if fmt == "musicxml" else fmt)
            dst = outdir / f"{name}.{ext}"
            if not src.exists():
                missing.append(f"{name}.{ext}")
                tick(f"跳过 {name}.{ext}（缺源）")
                continue
            if fmt == "musicxml":
                if not _midi_to_xml(src, dst):
                    missing.append(f"{name}.musicxml")
                    tick(f"转换失败 {name}.musicxml")
                    continue
            else:
                shutil.copy2(src, dst)
            files.append(dst.name)
            tick(f"导出 {dst.name}")

    # 2) 合并轨
    merged_names = [r.get("name", "") for r in rows
                    if r.get("sel", True) and any(r.get(f) for f in fmts)]
    mfiles = []
    if merge.get("on") and merged_names:
        need_mid = merge.get("midi") or merge.get("musicxml")
        merged_mid = outdir / "合并.mid"
        if need_mid:
            ok, msg = _merge_midi(d, merged_names, merged_mid)
            if ok:
                if merge.get("midi"):
                    mfiles.append("合并.mid")
                tick("合并 MIDI")
                if merge.get("musicxml"):
                    if _midi_to_xml(merged_mid, outdir / "合并.musicxml"):
                        mfiles.append("合并.musicxml")
                    else:
                        missing.append("合并.musicxml")
                    tick("合并 MusicXML")
            else:
                missing.append("合并.mid")
                log(f"合并MIDI失败: {msg}", 95)
        for fmt in ("wav", "flac", "mp3"):
            if merge.get(fmt):
                ok, msg = _mix_audio(d, merged_names, outdir / f"合并.{fmt}", fmt)
                if ok:
                    mfiles.append(f"合并.{fmt}")
                else:
                    missing.append(f"合并.{fmt}")
                tick(f"合并 {fmt.upper()}")

    log("导出完成", 100)
    out({"ok": True, "outdir": str(outdir), "files": files + mfiles,
         "count": len(files) + len(mfiles), "missing": missing,
         "hint": "若缺 MIDI/MusicXML，请先点该轨「音符/乐谱」按钮生成 MIDI（已串行，不会加载多份模型）" if missing else ""})


def _stable_bpm():
    """全局速度基准：优先用提取时锁定的值，避免后续检测覆盖。"""
    import os
    p = os.environ.get("A2S_BASE_BPM_CACHE")
    if p:
        try:
            v = float(Path(p).read_text().strip())
            if v > 0:
                return v
        except Exception:
            pass
    return None


def cmd_music_meta(a):
    """读取产物目录的真实音乐参数：音频检测 BPM（记谱值）+ MIDI 拍号。

    这两个值是界面「拍号 / 速度」的默认显示值，均由项目自身解析得到，不写死。
    """
    import mido
    d = resolve(a["dir"]) if a.get("dir") else None
    real_bpm = a.get("real_bpm")
    try:
        real_bpm = float(real_bpm) if real_bpm else None
    except (TypeError, ValueError):
        real_bpm = None
    if not real_bpm:
        real_bpm = _stable_bpm()
    if not real_bpm:
        try:
            from align_midi_time import read_cached_bpm
            real_bpm = read_cached_bpm()
        except Exception:
            pass
    if not real_bpm and a.get("audio"):
        try:
            from align_midi_time import detect_bpm
            real_bpm = detect_bpm(resolve(a["audio"])) * 2.0
        except Exception:
            pass
    notation_bpm = None
    sig = "4/4"
    sig_found = False
    if d and d.exists():
        for p in sorted(d.glob("*.mid")):
            if p.name.startswith("._") or "合并" in p.name:
                continue
            try:
                m = mido.MidiFile(str(p))
            except Exception:
                continue
            for tr in m.tracks:
                for msg in tr:
                    if msg.type == "set_tempo" and notation_bpm is None:
                        notation_bpm = mido.tempo2bpm(msg.tempo)
                    if msg.type == "time_signature" and not sig_found:
                        sig = f"{msg.numerator}/{msg.denominator}"
                        sig_found = True
    out({"ok": True, "real_bpm": round(float(real_bpm), 2) if real_bpm else None,
         "notation_bpm": round(notation_bpm, 2) if notation_bpm else None,
         "time_signature": sig, "time_signature_found": sig_found})


def cmd_set_tempo(a):
    """全局参数：修改产物目录内所有 MIDI 的 tempo / 拍号标记。

    音符 tick 保持不动 → 所有分轨的 MIDI 播放速度随 tempo 一起变化。
    音频分轨的实际变速由 GUI 通过 rodio 的 sink.set_speed 同步执行。
    bpm 可省略（只改拍号）；timesig 可省略（只改速度）。
    """
    import mido
    d = resolve(a["dir"])
    bpm = float(a["bpm"]) if a.get("bpm") else None
    timesig = str(a.get("timesig") or "").strip()
    if bpm is None and not timesig:
        out({"ok": False, "error": "缺少 bpm 或 timesig"})
        return
    num = den = None
    if timesig:
        try:
            num, den = (int(x) for x in timesig.split("/"))
            if not (1 <= num <= 32 and den in (2, 4, 8, 16)):
                raise ValueError
        except Exception:
            out({"ok": False, "error": f"无效拍号: {timesig}"})
            return
    new_tempo = mido.bpm2tempo(bpm) if bpm else None
    changed = []
    for p in sorted(d.glob("*.mid")):
        if p.name.startswith("._") or "合并" in p.name:
            continue
        m = mido.MidiFile(str(p))
        for tr in m.tracks:
            for msg in tr:
                if new_tempo and msg.type == "set_tempo":
                    msg.tempo = new_tempo
                if num and msg.type == "time_signature":
                    msg.numerator, msg.denominator = num, den
        # 骨架轨缺少标记时补一个，确保全局参数对所有轨生效
        if m.tracks:
            head = m.tracks[0]
            if new_tempo and not any(x.type == "set_tempo" for x in head):
                head.insert(0, mido.MetaMessage("set_tempo", tempo=new_tempo, time=0))
            if num and not any(x.type == "time_signature" for x in head):
                head.insert(0, mido.MetaMessage("time_signature", numerator=num,
                                                denominator=den, clocks_per_click=24,
                                                notated_32nd_notes_per_beat=8, time=0))
        m.save(str(p))
        changed.append(p.name)
    log(f"全局参数已更新: BPM={bpm or '-'} 拍号={timesig or '-'}", 100)
    out({"ok": True, "bpm": bpm, "timesig": timesig or None, "changed": changed})


def main():
    if len(sys.argv) < 2:
        out({"ok": False, "error": "需要子命令"})
        return
    cmd = sys.argv[1]
    try:
        line = sys.stdin.read().strip()
        a = json.loads(line) if line else {}
    except Exception as e:
        out({"ok": False, "error": f"JSON 解析失败: {e}"})
        return
    handlers = {
        "probe": cmd_probe, "detect_bpm": cmd_detect_bpm, "list_models": cmd_list_models,
        "list_stems": cmd_list_stems, "separate": cmd_separate, "merge": cmd_merge,
        "waveform": cmd_waveform, "waveforms": cmd_waveforms, "midi_notes": cmd_midi_notes,
        "render_midi": cmd_render_midi, "export": cmd_export, "set_tempo": cmd_set_tempo,
        "music_meta": cmd_music_meta,
        "view_midi": cmd_view_midi, "score_notes": cmd_score_notes,
        "full_score": cmd_full_score,
    }
    fn = handlers.get(cmd)
    if not fn:
        out({"ok": False, "error": f"未知子命令: {cmd}"})
        return
    import contextlib
    try:
        with contextlib.redirect_stdout(sys.stderr):
            fn(a)
    except Exception as e:
        import traceback
        log(traceback.format_exc())
        out({"ok": False, "error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    main()
