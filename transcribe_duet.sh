#!/bin/zsh
# audio2score / 高可读度路线
# MP3 -> MuScriptor large (未量化 performance MIDI) -> 抽单轨 -> DuET -> 可读钢琴谱 MusicXML
#
# Usage: ./transcribe_duet.sh <audio-file> [output-name] [track]
#   track 默认为 piano（按轨道名模糊匹配；也可传数字序号，如 1）
#
# 与 transcribe.sh 的区别：
#   transcribe.sh  = music21 直转，保留全部 6 轨（含人声/鼓），无调号、无双谱表，谱面拥挤
#   transcribe_duet.sh = DuET 制谱，只出所选乐器，带调号/分手/连音线/装饰音/速度力度
#
# 全程离线，所有缓存与产物锁在本目录内，不使用 MuseScore。
set -e

ROOT="${0:A:h}"
cd "$ROOT"

export TMPDIR="$ROOT/.tmp"
export TORCH_HOME="$ROOT/.torch"
export HF_HUB_OFFLINE=1
export PIP_CACHE_DIR="$ROOT/.cache/pip"
export MPLCONFIGDIR="$ROOT/.cache/matplotlib"
export PYTHONPATH="$ROOT/vendors/DuET/src"

AUDIO="$1"
if [[ -z "$AUDIO" ]]; then
  echo "usage: ./transcribe_duet.sh <audio-file> [output-name] [track]"
  exit 2
fi
[[ "$AUDIO" != /* ]] && AUDIO="$ROOT/$AUDIO"

NAME="${2:-${AUDIO:t:r}}"
TRACK="${3:-piano}"
MIDI="$ROOT/output/$NAME.mid"
TRACKMIDI="$ROOT/output/${NAME}_${TRACK}.mid"
DUETDIR="$ROOT/output/duet_${NAME}_$(date +%s)"
FINAL="$ROOT/output/${NAME}_score.musicxml"

mkdir -p "$ROOT/output" "$ROOT/.tmp"

# [1/3] 关键：--no-quantize 保留演奏原始 timing，DuET 需要它推断节奏与拍位
echo "[1/3] MuScriptor large -> performance MIDI (no quantize) ..."
"$ROOT/.venv/bin/muscriptor" transcribe "$AUDIO" \
  --model "$ROOT/models/muscriptor-large/model.safetensors" \
  --device mps \
  --format midi \
  --output "$MIDI" \
  --no-quantize

# [2/3] 只保留一种乐器。人声/鼓铺进五线谱是谱面难读的主因
echo "[2/3] extracting track '$TRACK' ..."
"$ROOT/.venv/bin/python" "$ROOT/scripts/extract_track.py" "$MIDI" "$TRACKMIDI" "$TRACK"

# [3/3] DuET: performance MIDI -> readable engraved score
echo "[3/3] DuET engraving (CPU, offline) ..."
"$ROOT/.venv/bin/python" -m duet "$TRACKMIDI" \
  --model "$ROOT/models/duet" \
  --offline \
  --device cpu \
  --threads 6 \
  --output "$DUETDIR"

cp "$DUETDIR/score.musicxml" "$FINAL"
echo "[done] $FINAL"
echo "       完整 DuET 产物: $DUETDIR (score.mid / notes.json / review.json / report.json)"
