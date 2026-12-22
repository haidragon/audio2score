#!/usr/bin/env python3
"""DuET 可读制谱：performance MIDI -> 带调号/分手/连音线的 MusicXML。

封装 transcribe_duet.sh 的第 [3/3] 步（DuET engraving），供 GUI 后端调用。
输入 .mid 是 MuScriptor 未量化的 performance MIDI（extract_track.py 抽出的单轨）。

注意：DuET 模型许可 CC BY-NC（非商用），GUI 需用户知情。
"""
import os
import sys
import subprocess
from pathlib import Path

ROOT = Path(os.environ.get("A2S_ROOT", Path(__file__).resolve().parent.parent))
DUET_SRC = ROOT / "vendors" / "DuET" / "src"
DUET_MODEL = ROOT / "models" / "duet"


def engrave_midi(midi, out_xml, log=None, device="cpu", threads=6):
    """用 DuET 把单轨 performance MIDI 转成可读 MusicXML。返回 (ok, err)。"""
    midi = Path(midi)
    out_xml = Path(out_xml)
    if not midi.exists():
        return False, f"MIDI 不存在: {midi}"
    if not (DUET_MODEL / "model.safetensors").exists():
        return False, "DuET 模型未下载 (models/duet/model.safetensors)"

    # DuET CLI 要求 output 目录不存在（它自己 mkdir），只确保父目录存在
    tmpdir = ROOT / ".tmp" / f"duet_gui_{os.getpid()}_{int(__import__('time').time() * 1000)}"
    (ROOT / ".tmp").mkdir(parents=True, exist_ok=True)
    if tmpdir.exists():
        import shutil
        shutil.rmtree(tmpdir)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(DUET_SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env["HF_HUB_OFFLINE"] = "1"
    env["TORCH_HOME"] = str(ROOT / ".torch")
    env["TMPDIR"] = str(ROOT / ".tmp")

    cmd = [
        sys.executable, "-m", "duet", str(midi),
        "--model", str(DUET_MODEL),
        "--offline", "--device", device, "--threads", str(threads),
        "--output", str(tmpdir),
    ]
    if log:
        log("DuET 制谱运行中（首次约 10-30 秒）…", 50)
    try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout)[-500:]
        produced = tmpdir / "score.musicxml"
        if not produced.exists():
            # 有些版本输出名不同，找任意 musicxml
            cands = list(tmpdir.glob("*.musicxml"))
            if not cands:
                return False, f"DuET 未产出 MusicXML: {proc.stdout[-300:]}"
            produced = cands[0]
        out_xml.parent.mkdir(parents=True, exist_ok=True)
        import shutil
        shutil.copy2(produced, out_xml)
        return True, ""
    except subprocess.TimeoutExpired:
        return False, "DuET 制谱超时 (>600s)"
    except Exception as e:
        return False, str(e)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("usage: duet_engrave.py <input.mid> <out.musicxml>")
        sys.exit(2)
    ok, err = engrave_midi(sys.argv[1], sys.argv[2])
    print("OK" if ok else f"FAIL: {err}")
    sys.exit(0 if ok else 1)
