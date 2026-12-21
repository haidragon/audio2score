#!/usr/bin/env python3
"""下载本项目所需的模型权重到 models/ 目录。

用法：
    python scripts/download_models.py            # 列出所有模型及下载说明
    python scripts/download_models.py demucs     # 下载 Demucs 分离模型
    python scripts/download_models.py beat-this  # 下载 beat-this 测速模型
    python scripts/download_models.py muscriptor # 下载 MuScriptor 转录模型（需 HF 登录）
    python scripts/download_models.py duet       # 下载 DuET 制谱模型（可选）
    python scripts/download_models.py all        # 全部（按许可逐个确认）

优先用 huggingface_hub 下载；国内可设 HF_ENDPOINT=https://hf-mirror.com。
模型来源与许可详见 MODELS.md。注意：MuScriptor/DuET 权重为 CC BY-NC（非商用）。
"""
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"

# 模型清单：(本地目录, HF repo, [文件列表], 许可说明)
SPECS = {
    "demucs": (
        "demucs", "AEmotionStudio/htdemucs-models",
        ["htdemucs.safetensors", "htdemucs_config.json",
         "htdemucs_6s.safetensors", "htdemucs_6s_config.json"],
        "MIT 代码 / Meta 权重条款",
    ),
    "beat-this": (
        "beat-this", "oulianov/beat_this",
        ["final0.ckpt"],
        "MIT",
    ),
    "muscriptor": (
        "muscriptor-large", "muscriptor/muscriptor-large",
        ["model.safetensors", "config.json"],
        "CC BY-NC 4.0（非商用，需 HF 登录接受许可）",
    ),
    "duet": (
        "duet", "Wayne42/DuET",
        ["model.safetensors", "config.json"],
        "CC BY-NC 4.0（非商用）",
    ),
}


def download(key):
    local_dir, repo, files, license_note = SPECS[key]
    dest = MODELS / local_dir
    dest.mkdir(parents=True, exist_ok=True)
    print(f"\n[{key}] {repo}  ->  {dest}")
    print(f"  许可: {license_note}")
    try:
        from huggingface_hub import hf_hub_download
    except ImportError:
        print("  [跳过] 未装 huggingface_hub，请先: pip install -U huggingface_hub")
        return
    for f in files:
        if (dest / f).exists():
            print(f"  已存在: {f}")
            continue
        try:
            p = hf_hub_download(repo_id=repo, filename=f, local_dir=str(dest))
            print(f"  下载完成: {p}")
        except Exception as e:
            print(f"  下载失败: {f}  ({e})")
            if key in ("muscriptor", "duet"):
                print("  提示: 需先 huggingface-cli login 并接受模型许可；国内可设 HF_ENDPOINT=https://hf-mirror.com")


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print("用法: python scripts/download_models.py <demucs|beat-this|muscriptor|duet|all>")
        print("\n可用模型:")
        for k, (d, repo, files, lic) in SPECS.items():
            print(f"  {k:12} {repo:35} {lic}")
        print("\n模型来源与许可详见 MODELS.md。国内镜像: export HF_ENDPOINT=https://hf-mirror.com")
        return
    target = args[0]
    if target == "all":
        for k in SPECS:
            download(k)
    elif target in SPECS:
        download(target)
    else:
        print(f"未知模型: {target}")


if __name__ == "__main__":
    main()
