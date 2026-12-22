#!/usr/bin/env python3
"""统一音频读取：soundfile 优先，M4A/AAC 走 macOS 自带 afconvert 解码。

libsndfile 不支持 M4A/AAC（实测 LibsndfileError: bad data offset）。
macOS 自带 afconvert 可无损解码成 WAV，零第三方依赖：
    afconvert input.m4a output.wav -f WAVE -d LEI16

仅 macOS 可用；其他平台需 ffmpeg（缺失时给出明确错误）。
"""
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(os.environ.get("A2S_ROOT", Path(__file__).resolve().parent.parent))

M4A_EXT = {".m4a", ".aac", ".mp4", ".m4b"}


def needs_convert(path):
    """判断是否需要 afconvert 解码（扩展名命中，或 soundfile 打不开）。"""
    p = Path(path)
    if p.suffix.lower() in M4A_EXT:
        return True
    try:
        import soundfile as sf
        sf.info(str(p))
        return False
    except Exception:
        # 未知格式：尝试 afconvert（若系统有）
        return True


def _afconvert_to_wav(src, dst):
    """用 afconvert 把任意 Apple 支持格式解码成 16bit WAV。"""
    cmd = ["afconvert", str(src), str(dst), "-f", "WAVE", "-d", "LEI16"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not Path(dst).exists():
        raise RuntimeError(f"afconvert 解码失败: {(r.stderr or r.stdout)[-300:]}")


def read_audio(path, dtype="float32", always_2d=True):
    """读音频 -> (data, samplerate)。M4A/AAC 先经 afconvert 转临时 WAV。"""
    import soundfile as sf
    src = Path(path)
    if not needs_convert(src):
        return sf.read(str(src), dtype=dtype, always_2d=always_2d)
    if not hasattr(os, "uname") or os.uname().sysname != "Darwin":
        raise RuntimeError("M4A/AAC 解码仅 macOS 支持（需 afconvert）；其他平台请安装 ffmpeg 转 WAV")

    tmpdir = ROOT / ".tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    tmp = tmpdir / f"_m4a_{os.getpid()}_{abs(hash(str(src))) % 100000}.wav"
    try:
        _afconvert_to_wav(src, tmp)
        return sf.read(str(tmp), dtype=dtype, always_2d=always_2d)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def probe_audio(path):
    """探测音频 -> (samplerate, channels, frames)。M4A/AAC 走 afconvert。"""
    import soundfile as sf
    src = Path(path)
    if not needs_convert(src):
        info = sf.info(str(src))
        return info.samplerate, info.channels, info.frames
    if not hasattr(os, "uname") or os.uname().sysname != "Darwin":
        raise RuntimeError("M4A/AAC 解码仅 macOS 支持（需 afconvert）")
    data, sr = read_audio(str(src), dtype="float32", always_2d=True)
    return sr, data.shape[1], data.shape[0]


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        sr, ch, frames = probe_audio(p)
        print(f"{p}: sr={sr} ch={ch} frames={frames} dur={frames/sr:.2f}s")
