#!/bin/bash
# 把「音轨工坊」打包成可分发 DMG：app + 精简 Python 运行环境 + 模型，全部内置。
# 装完后离线完整可用，不依赖项目目录。
#
# 用法：./build_dmg.sh [输出目录]
# 默认输出到系统盘 /tmp 下（外置盘空间不足时用它中转）。
set -e

SRC_ROOT="/Volumes/haidragon-F/琴谱/code/audio2score"
GUI="$SRC_ROOT/gui"
APP_NAME="音轨工坊"
STAGE="${1:-/tmp/stem-studio-stage}"
DMG_OUT="${2:-$GUI/音轨工坊.dmg}"
BUNDLE="$STAGE/$APP_NAME.app"

echo "=== 打包音轨工坊 DMG ==="
echo "Stage: $STAGE"
echo "DMG:   $DMG_OUT"

rm -rf "$STAGE"
mkdir -p "$STAGE"

# 1) 复制 app 骨架（二进制、图标、Info.plist、脚本）
echo "[1/5] 复制 app 骨架 ..."
cp -a "$GUI/$APP_NAME.app" "$BUNDLE"
find "$BUNDLE" -name '._*' -delete 2>/dev/null || true
RES="$BUNDLE/Contents/Resources"
mkdir -p "$RES/runtime" "$RES/models"

# 2) 精简 Python 运行环境：只复制音源分离+转录必需的包
echo "[2/5] 组装精简 Python 运行环境（跳过 music21/pandas/scipy 等转谱依赖）..."
VENV="$SRC_ROOT/.venv"
SP="$VENV/lib/python3.12/site-packages"
RT="$RES/runtime/site-packages"
mkdir -p "$RT"

# 必需的顶层包/模块（白名单）
KEEP=(
  numpy torch demucs mlx mlx_metal mlx_audio_io mlx_spectro soundfile
  safetensors mido lameenc einops julius sphn diffq huggingface_hub
  torchaudio muscriptor beat_this
  tokenizers tqdm yaml regex requests packaging filelock typing_extensions
  sympy networkx fsspec aiohttp attrs certifi charset_normalizer idna urllib3
  julius.* more_itertools jinja2.markupsafe
)
# 用 rsync 选择性复制（保留 .so/.dylib），排除转谱重型包
rsync -a --info=progress2 \
  --exclude='music21*' --exclude='pandas*' --exclude='scipy*' \
  --exclude='matplotlib*' --exclude='networkx*' --exclude='PIL*' \
  --exclude='*.dist-info' --exclude='*.egg-info' \
  "$SP/" "$RT/" 2>/dev/null || {
    echo "rsync 不可用，改用 cp（较慢）"
    for p in "${KEEP[@]}"; do cp -a "$SP/$p" "$RT/" 2>/dev/null || true; done
  }

# 复制 Python 解释器与标准库
echo "[2b] 复制 Python 解释器 ..."
PYBIN="$RES/runtime/bin"
mkdir -p "$PYBIN"
cp -a "$VENV/bin/python3" "$PYBIN/python" 2>/dev/null || cp -a "$VENV/bin/python" "$PYBIN/python"
cp -a "$VENV/bin/python3.12" "$PYBIN/" 2>/dev/null || true
# 动态库依赖（Python 框架）
FRAMEWORK="/opt/homebrew/Cellar/python@3.12"
if [ -d "$FRAMEWORK" ]; then
  cp -a "$FRAMEWORK" "$RES/runtime/python_framework" 2>/dev/null || true
fi

# 3) 复制模型
echo "[3/5] 复制模型（5.7G）..."
for m in muscriptor-large demucs beat-this; do
  cp -a "$SRC_ROOT/models/$m" "$RES/models/"
done
find "$RES/models" -name '._*' -delete 2>/dev/null || true

# 4) 改脚本路径：让 backend.py 从 bundle 内找 runtime/models
echo "[4/5] 改写脚本路径指向 bundle 内部 ..."
python3 - "$RES" <<'PY'
import sys, pathlib
res = pathlib.Path(sys.argv[1])
# 在 backend.py / batch_transcribe.py / separate.py 顶部注入 bundle 根路径
for name in ["backend.py", "batch_transcribe.py", "separate.py"]:
    p = res / "scripts" / name
    if not p.exists():
        continue
    s = p.read_text()
    marker = "# BUNDLE_ROOT injected by build_dmg.sh"
    if marker in s:
        continue
    inject = (
        f"{marker}\n"
        "import os as _os, pathlib as _pl\n"
        "_BUNDLE = _pl.Path(__file__).resolve().parents[1]  # Contents/Resources\n"
        "_ROOT = str(_BUNDLE)\n"
        "if 'ROOT' not in globals():\n"
        "    ROOT = _BUNDLE\n"
    )
    p.write_text(inject + s)
PY

# 5) 生成 DMG
echo "[5/5] 生成 DMG ..."
rm -f "$DMG_OUT"
hdiutil create -volname "$APP_NAME" -srcfolder "$BUNDLE" -ov -format UDZO "$DMG_OUT"

echo "=== 完成 ==="
ls -lah "$DMG_OUT"
echo "Bundle 体积: $(du -sh "$BUNDLE" | cut -f1)"
