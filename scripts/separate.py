#!/usr/bin/env python3
"""音源分离：把一首混音拆成独立乐器/人声音轨。

基于 Demucs v4 (HTDemucs) + 本地权重，全程离线，不依赖 ffmpeg / MuseScore。
音频解码用 soundfile（libsndfile）；wav/flac 用 soundfile 写、mp3 用 lameenc 写。
加 --midi 可把每个音轨用 MuScriptor 转录成对应的 .mid（音符数据，可拖进打谱软件）。

用法:
    python scripts/separate.py <audio> <outdir> [--model 4s|6s] [--format wav|mp3|flac]
                               [--device mps|cpu] [--stems drums,bass] [--shifts N] [--midi]

模型:
    4s  htdemucs     4 轨: drums / bass / other / vocals   (默认, torch, 质量最好)
    6s  htdemucs_6s  6 轨: + guitar / piano               (MLX, 钢琴质量一般)
"""
import argparse
import json
import os
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

ROOT = Path(os.environ.get("A2S_ROOT", Path(__file__).resolve().parent.parent))
MODELS = ROOT / "models" / "demucs"

# 模型 -> (权重文件, 配置文件, 后端)
MODEL_FILES = {
    "4s": ("htdemucs_4s.safetensors", "htdemucs_4s_config.json", "torch"),
    "6s": ("htdemucs_6s.safetensors", "htdemucs_6s_config.json", "mlx"),
}


def load_config(model_key: str) -> dict:
    _, config_file, _ = MODEL_FILES[model_key]
    cpath = MODELS / config_file
    if not cpath.exists():
        sys.exit(f"[错误] 缺少配置文件: {cpath}")
    return json.loads(cpath.read_text())


def parse_segment(cfg: dict):
    """config 里 segment 是 '39/5' 字符串，转成 float。"""
    seg = cfg["kwargs"].get("segment", 7.8)
    if isinstance(seg, str) and "/" in seg:
        return float(Fraction(seg))
    return float(seg)


def load_audio(path: str, samplerate: int) -> np.ndarray:
    """读取音频 -> [C, T] float32 numpy，必要时重采样。单声道转立体声。
    支持 M4A/AAC（macOS 自带 afconvert 解码，见 audio_io.py）。"""
    from audio_io import read_audio as _read_audio
    data, sr = _read_audio(path, dtype="float32", always_2d=True)
    wav = torch.tensor(data.T).unsqueeze(0)  # [1, C, T]
    if wav.shape[1] == 1:
        wav = wav.repeat(1, 2, 1)
    if sr != samplerate:
        import torchaudio.functional as AF
        wav = AF.resample(wav, sr, samplerate)
    return wav.squeeze(0).numpy()  # [C, T]


def separate_torch(wav_np: np.ndarray, cfg: dict, device: str, shifts: int):
    """4s 模型：用 torch 版 HTDemucs + MPS/CPU。"""
    import inspect
    from safetensors import safe_open
    from demucs.htdemucs import HTDemucs
    from demucs.apply import apply_model

    weight_file, _, _ = MODEL_FILES["4s"]
    wpath = MODELS / weight_file
    if not wpath.exists():
        sys.exit(f"[错误] 缺少权重: {wpath}")

    kw = dict(cfg["kwargs"])
    kw["segment"] = parse_segment(cfg)
    sig = inspect.signature(HTDemucs.__init__).parameters
    kw = {k: v for k, v in kw.items() if k in sig}
    model = HTDemucs(**kw)
    with safe_open(str(wpath), framework="pt") as f:
        state = {k: f.get_tensor(k).float() for k in f.keys()}
    state = {
        (k[len("model_0."):] if k.startswith("model_0.") else k): v
        for k, v in state.items()
    }
    model.load_state_dict(state, strict=False)
    model.eval()
    sources = list(model.sources)
    sr = int(model.samplerate)

    wav = torch.tensor(wav_np).unsqueeze(0).to(device)  # [1, C, T]
    # 固定随机种子：demucs 的 shifts>0 用 random.randint 做时间位移，
    # 不固定则每次分离结果不同，导致脚本/GUI 两条路径产物无法一一对应。
    import random
    random.seed(42)
    with torch.no_grad():
        out = apply_model(
            model.to(device), wav, device=device,
            shifts=shifts, split=True, overlap=0.25, progress=False,
        )
    return out[0].cpu().numpy(), sources, sr  # [S, C, T]


def separate_mlx(wav_np: np.ndarray, cfg: dict, shifts: int):
    """6s 模型：用 MLX 版 HTDemucs（权重是 MLX 命名）。"""
    import mlx.core as mx
    from mlx.utils import tree_unflatten
    from demucs_mlx.mlx_htdemucs import HTDemucsMLX
    from demucs_mlx.apply_mlx import apply_model

    weight_file, _, _ = MODEL_FILES["6s"]
    wpath = MODELS / weight_file
    if not wpath.exists():
        sys.exit(f"[错误] 缺少权重: {wpath}")

    kw = dict(cfg["kwargs"])
    kw["segment"] = parse_segment(cfg)
    model = HTDemucsMLX(**kw)
    model.eval()
    w = mx.load(str(wpath))
    flat = [
        (k[len("model_0."):] if k.startswith("model_0.") else k, v)
        for k, v in w.items()
    ]
    model.update(tree_unflatten(flat))
    sources = list(model.sources)
    sr = int(model.samplerate)

    mix = mx.array(wav_np[None])  # [1, C, T]
    # 固定 seed：MLX apply_model 的 shifts 位移用随机偏移，固定后完全可复现。
    out = apply_model(
        model, mix, shifts=shifts, split=True, overlap=0.25,
        progress=False, batch_size=4, seed=42,
    )
    mx.eval(out)
    return np.array(out[0]), sources, sr  # [S, C, T]


def save_audio(arr: np.ndarray, path: Path, fmt: str, samplerate: int):
    """把一个 [C, T] float32 音轨写出为 wav / flac / mp3。"""
    data = np.clip(arr.T, -1.0, 1.0)  # [T, C]
    if fmt == "wav":
        sf.write(str(path), data, samplerate, format="WAV")
        return
    if fmt == "flac":
        sf.write(str(path), data, samplerate, format="FLAC")
        return
    # mp3: 用 lameenc（libsndfile 写 MP3 会产生坏帧）
    import lameenc
    enc = lameenc.Encoder()
    enc.set_bit_rate(192)
    enc.set_in_sample_rate(samplerate)
    enc.set_channels(data.shape[1])
    enc.set_quality(2)
    pcm = (data * 32767.0).astype("<i2")
    chunks = []
    block = 1152 * 8
    for i in range(0, len(pcm), block):
        part = enc.encode(pcm[i:i + block].tobytes())
        if part:
            chunks.append(part)
    tail = enc.flush()
    if tail:
        chunks.append(tail)
    path.write_bytes(b"".join(chunks))


def clean_midi(midi_path: Path):
    """转录后清理：只保留骨架轨 + 音符最多的主乐器轨。

    MuScriptor 转录单轨音频时会"幻觉"出别的乐器轨（每轨只有零星几个音符，
    散在整首歌里几乎全是休止符），这里把这些杂轨删掉，只留真正的主轨。
    返回被删掉的轨 [(原索引, 音符数), ...]。
    """
    try:
        import mido
    except ImportError:
        return []
    mid = mido.MidiFile(str(midi_path))
    if len(mid.tracks) <= 2:
        return []
    counts = [
        sum(1 for m in tr if m.type == "note_on" and m.velocity > 0)
        for tr in mid.tracks
    ]
    main_idx = max(range(len(mid.tracks)), key=lambda i: counts[i])
    keep = {0, main_idx}  # track 0 是 tempo/拍号骨架轨
    removed = [(i, counts[i]) for i in range(len(mid.tracks)) if i not in keep]
    if not removed:
        return []
    mid.tracks = [tr for i, tr in enumerate(mid.tracks) if i in keep]
    mid.save(str(midi_path))
    return removed


def transcribe_to_midi(arr: np.ndarray, dest: Path, sr: int):
    """用 MuScriptor 把一个音轨转录成 MIDI。

    转录用临时 wav（libsndfile 读不了 lameenc 写的 mp3），并带 TORCH_HOME
    指向本地 beat-this 权重，全程离线。
    """
    model = ROOT / "models" / "muscriptor-large" / "model.safetensors"
    if not model.exists():
        sys.exit(f"[错误] 缺少转录模型: {model}")
    tmp = ROOT / ".tmp" / f"_trans_{dest.stem}_{os.getpid()}.wav"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    # soundfile 0.14 + numpy 2.5 一次性写大数组会报 UNSUPPORTED_ENCODING
    # （小数据/分块写正常，实测 1M 帧以上必炸），改用 SoundFile 分块写
    _w = np.clip(arr.T, -1.0, 1.0)  # [T, C]
    with sf.SoundFile(str(tmp), "w", sr, _w.shape[1], format="WAV") as _f:
        for _i in range(0, _w.shape[0], 1_000_000):
            _f.write(_w[_i:_i + 1_000_000])
    env = os.environ.copy()
    env["TORCH_HOME"] = str(ROOT / ".torch")
    env["HF_HUB_OFFLINE"] = "1"
    env["TMPDIR"] = str(ROOT / ".tmp")
    cmd = [
        str(ROOT / ".venv" / "bin" / "muscriptor"), "transcribe", str(tmp),
        "--model", str(model), "--device", "mps",
        "--format", "midi", "--output", str(dest),
    ]
    if not torch.backends.mps.is_available():
        cmd[cmd.index("mps")] = "cpu"
    try:
        subprocess.run(cmd, env=env, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as e:
        err = e.stderr.decode("utf-8", "ignore")[-500:] if e.stderr else ""
        print(f"       [警告] {dest.name} 转录失败: {err}")
    finally:
        tmp.unlink(missing_ok=True)
    if dest.exists():
        removed = clean_midi(dest)
        if removed:
            print(f"       [清理] {dest.name} 去掉杂轨: {removed}")
        # 统一时间轴：从音频检测的真实速度（align_midi_time 缓存），不写死。
        # 让所有轨按同一真实速度排 tick，合并后播放时长=原曲、不会忽快忽慢。
        try:
            from align_midi_time import align, read_cached_bpm
            import mido
            bpm = read_cached_bpm()
            if bpm is None:
                print(f"       [跳过] {dest.name} 未检测到速度（先跑 align_midi_time.py --audio 或 --bpm）")
            else:
                mid = mido.MidiFile(str(dest))
                aligned = align(mid, bpm)
                tmp_m = dest.with_suffix(".mid.tmp")
                aligned.save(str(tmp_m))
                tmp_m.replace(dest)
        except Exception as e:
            print(f"       [警告] {dest.name} 时间轴对齐失败: {e}")


def main():
    ap = argparse.ArgumentParser(description="Demucs 音源分离（离线）")
    ap.add_argument("audio", help="输入音频文件")
    ap.add_argument("outdir", help="输出目录")
    ap.add_argument("--model", default="4s", choices=["4s", "6s"], help="模型")
    ap.add_argument("--format", default="wav", choices=["wav", "mp3", "flac"], help="音频格式")
    ap.add_argument("--device", default="mps", choices=["mps", "cpu"], help="4s 推理设备")
    ap.add_argument("--stems", default="", help="只输出指定轨, 逗号分隔; 留空=全部")
    ap.add_argument("--shifts", type=int, default=1, help="推理位移次数(越大越慢越准)")
    ap.add_argument("--midi", action="store_true", help="同时把每个音轨转录成 .mid")
    args = ap.parse_args()

    t0 = time.time()
    cfg = load_config(args.model)
    backend = MODEL_FILES[args.model][2]

    print(f"[1/3] 加载模型 {args.model}（后端 {backend}）...")
    # 先从任意加权文件读 sample rate 以准备音频：用 config 的固定值 44100
    sr_in = 44100
    wav = load_audio(args.audio, sr_in)

    print(f"[2/3] 读取音频 {args.audio} ... 时长 {wav.shape[1] / sr_in:.1f}s")
    if backend == "torch":
        device = args.device
        if device == "mps" and not torch.backends.mps.is_available():
            print("      MPS 不可用，回退到 CPU")
            device = "cpu"
        out, sources, sr = separate_torch(wav, cfg, device, args.shifts)
    else:
        out, sources, sr = separate_mlx(wav, cfg, args.shifts)
    print(f"      模型轨: {sources}  sample rate={sr}")

    print(f"[3/3] 分离完成，写出音轨 ...")
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    want = [s.strip() for s in args.stems.split(",") if s.strip()] or sources
    unknown = [s for s in want if s not in sources]
    if unknown:
        sys.exit(f"[错误] 未知音轨 {unknown}; 可选: {sources}")

    for i, name in enumerate(sources):
        if name not in want:
            continue
        dest = outdir / f"{name}.{args.format}"
        save_audio(out[i], dest, args.format, sr)
        line = f"       {name:<10} -> {dest.name}"
        if args.midi:
            midi_dest = outdir / f"{name}.mid"
            transcribe_to_midi(out[i], midi_dest, sr)
            if midi_dest.exists():
                line += f"  +  {midi_dest.name}"
        print(line)

    print(f"[完成] 总耗时 {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
