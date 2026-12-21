#!/usr/bin/env python3
"""批量转录：模型只加载一次，循环把多个音轨 WAV 转成 MIDI。

相比逐轨调用 muscriptor CLI（每轨都重新加载 5.1G 模型），这里一次加载、
多次转录，内存和耗时都大幅下降——这是 GUI 导出 MIDI 不卡的關鍵。

用法（stdin 读 JSON）：
    {"wavs": {"vocals": "/abs/vocals.wav", "piano": "/abs/piano.wav"},
     "outs": {"vocals": "/abs/vocals.mid", "piano": "/abs/piano.mid"},
     "bpm": 171.4, "device": "mps"}
stdout 输出一行 JSON：{"ok": true, "done": {"vocals": {...}, ...}}
stderr 输出进度行 {"log": "...", "pct": N}（与 backend.log 一致）。
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def log(msg, pct=None):
    sys.stderr.write(json.dumps({"log": msg, "pct": pct}, ensure_ascii=False) + "\n")
    sys.stderr.flush()


def out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    try:
        a = json.loads(sys.stdin.read().strip())
    except Exception as e:
        out({"ok": False, "error": f"JSON 解析失败: {e}"})
        return

    wavs = a.get("wavs", {})
    outs = a.get("outs", {})
    bpm = a.get("bpm")
    device = a.get("device", "mps")
    if not wavs:
        out({"ok": False, "error": "没有待转录的音轨"})
        return

    model_path = ROOT / "models" / "muscriptor-large" / "model.safetensors"
    if not model_path.exists():
        out({"ok": False, "error": f"缺少转录模型: {model_path}"})
        return

    os.environ["TORCH_HOME"] = str(ROOT / ".torch")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TMPDIR"] = str(ROOT / ".tmp")

    # ★ 关键：模型只加载一次
    log("加载转录模型（一次，供所有音轨复用）…", 5)
    try:
        import torch
        from muscriptor.transcription_model import TranscriptionModel
        from muscriptor.utils.midi import ExportOptions
        dev = device if device != "mps" or torch.backends.mps.is_available() else "cpu"
        model = TranscriptionModel.load_model(weights_path=str(model_path), device=dev)
    except Exception as e:
        out({"ok": False, "error": f"模型加载失败: {type(e).__name__}: {e}"})
        return

    # 若未传 bpm，从缓存读
    from align_midi_time import read_cached_bpm
    if bpm is None:
        try:
            bpm = read_cached_bpm()
        except Exception:
            bpm = None

    # 关键：ExportOptions 不传 bpm，让 muscriptor 自己测（与逐轨 transcribe_to_midi 完全一致）。
    # bpm 只在转录完成后用于 align() 统一时间轴。若写入时也传 bpm，会导致音符时间基准
    # 与逐轨路径差一个比例（实测 1.84x），合并时错位。
    export_opts = ExportOptions()
    total = len(wavs)
    done = {}
    for i, (name, wav_path) in enumerate(wavs.items()):
        dest = Path(outs.get(name, ""))
        pct = 10 + int(85 * i / total)
        log(f"转录 {name}（{i+1}/{total}）…", pct)
        try:
            midi_bytes, _grid = model.transcribe_and_postprocess(
                wav_path, detect_tempo="best-effort", export=export_opts
            )
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(midi_bytes)
            # 清理杂轨 + 统一时间轴
            try:
                import mido
                from separate import clean_midi
                from align_midi_time import align
                removed = clean_midi(dest)
                # 与逐轨 transcribe_to_midi 完全同源：align 只用 read_cached_bpm()。
                # 不用外部传入的 bpm，确保两条路径时间轴一致。
                align_bpm = read_cached_bpm()
                if align_bpm:
                    mid = mido.MidiFile(str(dest))
                    aligned = align(mid, float(align_bpm))
                    tmp = dest.with_suffix(".mid.tmp")
                    aligned.save(str(tmp))
                    tmp.replace(dest)
                done[name] = {"mid": str(dest), "removed": removed}
            except Exception as e:
                done[name] = {"mid": str(dest), "postprocess_warn": str(e)}
        except Exception as e:
            done[name] = {"error": f"{type(e).__name__}: {e}"}

    log("全部转录完成", 100)
    out({"ok": True, "done": done})


if __name__ == "__main__":
    main()
