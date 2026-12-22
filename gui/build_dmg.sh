#!/bin/bash
# 把「音轨工坊」打包成可分发 DMG：app + 精简 Python 运行环境 + 模型，全部内置。
# 装完后离线完整可用，不依赖项目目录。
#
# 用法：./build_dmg.sh [输出目录] [DMG输出路径]
# 默认输出到系统盘 /tmp 下（外置盘空间不足时用它中转）。
set -e

SRC_ROOT="/Volumes/haidragon-F/琴谱/code/audio2score"
GUI="$SRC_ROOT/gui"
APP_NAME="音轨工坊"
STAGE="${1:-/tmp/stem-studio-stage}"
DMG_OUT="${2:-$GUI/音轨工坊.dmg}"
BUNDLE="$STAGE/$APP_NAME.app"
VOLNAME="$APP_NAME"

echo "=== 打包音轨工坊 DMG ==="
echo "Stage: $STAGE"
echo "DMG:   $DMG_OUT"

# 磁盘空间预检（DMG 约 11G，避免半途失败）
AVAIL_KB=$(df -k "$STAGE" | tail -1 | awk '{print $4}')
if [ "$AVAIL_KB" -lt 13000000 ]; then
  echo "⚠️  警告：目标盘可用空间 $((AVAIL_KB/1024/1024))G，打包需约 11G，可能空间不足"
fi

rm -rf "$STAGE"
mkdir -p "$STAGE"

# 1) 复制 app 骨架（二进制、图标、Info.plist）
echo "[1/6] 复制 app 骨架 ..."
cp -a "$GUI/$APP_NAME.app" "$BUNDLE"
find "$BUNDLE" -name '._*' -delete 2>/dev/null || true
RES="$BUNDLE/Contents/Resources"
mkdir -p "$RES/runtime" "$RES/models"

# 1b) 校验 Info.plist / 图标（缺失则报错而非静默打包）
echo "[1b/6] 校验 Info.plist 与图标 ..."
test -f "$BUNDLE/Contents/Info.plist" || { echo "缺少 Info.plist"; exit 1; }
ICON=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIconFile' "$BUNDLE/Contents/Info.plist" 2>/dev/null || echo "$APP_NAME.icns")
test -f "$RES/$ICON" || { echo "缺少图标 $RES/$ICON"; exit 1; }
echo "  Info.plist OK, 图标: $ICON"

# 1c) 用最新 release 二进制覆盖（若存在）
if [ -f "$GUI/target/release/stem-studio" ]; then
  cp -a "$GUI/target/release/stem-studio" "$BUNDLE/Contents/MacOS/stem-studio"
  echo "  已用 target/release/stem-studio 覆盖"
fi

# 2) 同步 scripts/ 源码到 bundle（TODO: 之前手动 cp，现自动同步，避免版本漂移）
echo "[2/6] 同步 scripts/ 源码到 bundle ..."
rm -rf "$RES/scripts"
mkdir -p "$RES/scripts"
cp -a "$SRC_ROOT/scripts/"*.py "$RES/scripts/"
find "$RES/scripts" -name '._*' -delete 2>/dev/null || true
# 同步 vendors/DuET（DuET 完整制谱需要）
if [ -d "$SRC_ROOT/vendors/DuET/src" ]; then
  mkdir -p "$RES/vendors/DuET"
  cp -a "$SRC_ROOT/vendors/DuET/src" "$RES/vendors/DuET/"
  find "$RES/vendors" -name '._*' -delete 2>/dev/null || true
  echo "  已同步 DuET 源码"
fi

# 3) 精简 Python 运行环境：复制音源分离+转录+制谱必需的包
echo "[3/6] 组装精简 Python 运行环境（含 verovio/music21/DuET 依赖）..."
VENV="$SRC_ROOT/.venv"
SP="$VENV/lib/python3.12/site-packages"
RT="$RES/runtime/site-packages"
mkdir -p "$RT"

# 顶层包/模块白名单（含五线谱渲染 verovio + music21 + DuET 依赖 pandas）
KEEP=(
  numpy torch demucs mlx mlx_metal mlx_audio_io mlx_spectro soundfile
  safetensors mido lameenc einops julius sphn diffq huggingface_hub
  torchaudio muscriptor beat_this
  tokenizers tqdm yaml regex requests packaging filelock typing_extensions
  sympy networkx fsspec aiohttp attrs certifi charset_normalizer idna urllib3
  more_itertools jinja2 markupsafe
  verovio music21 pandas dateutil pytz
)
# 用 rsync 选择性复制（保留 .so/.dylib）
rsync -a --info=progress2 \
  --exclude='*.dist-info' --exclude='*.egg-info' --exclude='__pycache__' \
  "$SP/" "$RT/" 2>/dev/null || {
    echo "rsync 不可用，改用 cp（白名单模式）"
    for p in "${KEEP[@]}"; do cp -a "$SP/$p" "$RT/" 2>/dev/null || true; done
  }
# audio_io/afconvert 依赖系统命令，无需额外 Python 包

# 复制 Python 解释器与标准库
echo "[3b/6] 复制 Python 解释器 ..."
PYBIN="$RES/runtime/bin"
mkdir -p "$PYBIN"
cp -a "$VENV/bin/python3" "$PYBIN/python" 2>/dev/null || cp -a "$VENV/bin/python" "$PYBIN/python"
cp -a "$VENV/bin/python3.12" "$PYBIN/" 2>/dev/null || true
# muscriptor CLI（转录用）
cp -a "$VENV/bin/muscriptor" "$PYBIN/" 2>/dev/null || true
# 动态库依赖（Python 框架）
FRAMEWORK="/opt/homebrew/Cellar/python@3.12"
if [ -d "$FRAMEWORK" ]; then
  cp -a "$FRAMEWORK" "$RES/runtime/python_framework" 2>/dev/null || true
fi

# 4) 复制模型
echo "[4/6] 复制模型（5.7G）..."
for m in muscriptor-large demucs beat-this duet; do
  if [ -d "$SRC_ROOT/models/$m" ]; then
    cp -a "$SRC_ROOT/models/$m" "$RES/models/"
  fi
done
find "$RES/models" -name '._*' -delete 2>/dev/null || true

# 5) 改脚本路径：让 backend.py 从 bundle 内找 runtime/models
echo "[5/6] 改写脚本路径指向 bundle 内部 ..."
python3 - "$RES" <<'PY'
import sys, pathlib
res = pathlib.Path(sys.argv[1])
marker = "# BUNDLE_ROOT injected by build_dmg.sh"
inject = (
    f"{marker}\n"
    "import os as _os, sys as _sys, pathlib as _pl\n"
    "_BUNDLE = _pl.Path(__file__).resolve().parents[1]  # Contents/Resources\n"
    "_os.environ.setdefault('A2S_ROOT', str(_BUNDLE))\n"
    "_RT = _BUNDLE / 'runtime'\n"
    "if (_RT / 'site-packages').exists():\n"
    "    _sys.path.insert(0, str(_RT / 'site-packages'))\n"
    "PYBIN = _RT / 'bin'\n"
    "if str(PYBIN) not in _os.environ.get('PATH',''):\n"
    "    _os.environ['PATH'] = str(PYBIN) + ':' + _os.environ.get('PATH','')\n"
)
for name in ["backend.py", "batch_transcribe.py", "separate.py", "duet_engrave.py"]:
    p = res / "scripts" / name
    if not p.exists():
        continue
    s = p.read_text()
    if marker in s:
        continue
    # 在 shebang 之后、其他 import 之前注入
    lines = s.split('\n')
    insert_at = 1 if lines and lines[0].startswith('#!') else 0
    lines.insert(insert_at, inject)
    p.write_text('\n'.join(lines))
PY

# 5b) codesign ad-hoc（避免 Gatekeeper 拦截；无开发者证书时用 --sign -）
echo "[5b/6] codesign ad-hoc ..."
codesign --force --deep --sign - "$BUNDLE" 2>/dev/null || echo "  codesign 跳过（非致命）"

# 6) 生成 DMG
echo "[6/6] 生成 DMG（卷名: $VOLNAME）..."
rm -f "$DMG_OUT"
hdiutil create -volname "$VOLNAME" -srcfolder "$BUNDLE" -ov -format UDZO "$DMG_OUT"

echo "=== 完成 ==="
ls -lah "$DMG_OUT"
echo "Bundle 体积: $(du -sh "$BUNDLE" | cut -f1)"
