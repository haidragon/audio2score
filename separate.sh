#!/bin/zsh
# audio2score / 音轨分离（source separation）
# MP3/WAV -> 独立音轨（人声 / 鼓 / 贝斯 / 其他，6s 模型另含 吉他 / 钢琴）
#
# Usage:
#   ./separate.sh <音频文件> [输出名] [模型] [格式] [midi]
#     模型: 4s (默认, 4轨) 或 6s (6轨, 含吉他/钢琴)
#     格式: wav (默认) / mp3 / flac
#     midi: 传 1 表示同时把每个音轨转录成 .mid（默认 0）
#   例：
#     ./separate.sh samples/headache_10s.mp3
#     ./separate.sh "/path/歌.mp3" demo 4s mp3
#     ./separate.sh "/path/歌.mp3" demo 6s wav 1     # 6轨 + 每轨 MIDI
#
# 全部离线，模型与产物锁在本目录内；不使用 ffmpeg / MuseScore。
set -e

ROOT="${0:A:h}"
cd "$ROOT"
export TMPDIR="$ROOT/.tmp"
export HF_HUB_OFFLINE=1
export TORCH_HOME="$ROOT/.torch"
export PIP_CACHE_DIR="$ROOT/.cache/pip"
export MPLCONFIGDIR="$ROOT/.cache/matplotlib"

AUDIO="$1"
if [[ -z "$AUDIO" ]]; then
  echo "usage: ./separate.sh <audio-file> [output-name] [model:4s|6s] [format:wav|mp3|flac] [midi:0|1]"
  exit 2
fi
[[ "$AUDIO" != /* ]] && AUDIO="$ROOT/$AUDIO"

NAME="${2:-${AUDIO:t:r}}"
MODEL="${3:-4s}"
FMT="${4:-wav}"
MIDI="${5:-0}"
mkdir -p "$ROOT/output/stems/$NAME" "$ROOT/.tmp"

EXTRA=()
[[ "$MIDI" == "1" ]] && EXTRA+=(--midi)

echo "[separate] audio=$AUDIO  name=$NAME  model=$MODEL  format=$FMT  midi=$MIDI"
"$ROOT/.venv/bin/python" "$ROOT/scripts/separate.py" \
  "$AUDIO" "$ROOT/output/stems/$NAME" \
  --model "$MODEL" --format "$FMT" "${EXTRA[@]}"

echo "[done] 音轨目录: $ROOT/output/stems/$NAME"
