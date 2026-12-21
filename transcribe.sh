#!/bin/zsh
# audio2score: MP3 -> MIDI -> MusicXML. All files stay under this directory.
# Usage: ./transcribe.sh <audio-file> [output-name]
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
  echo "usage: ./transcribe.sh <audio-file> [output-name]"
  exit 2
fi
[[ "$AUDIO" != /* ]] && AUDIO="$ROOT/$AUDIO"

NAME="${2:-${AUDIO:t:r}}"
MIDI="$ROOT/output/$NAME.mid"
XML="$ROOT/output/$NAME.musicxml"
mkdir -p "$ROOT/output"

echo "[1/2] transcribing with MuScriptor large (MPS) ..."
"$ROOT/.venv/bin/muscriptor" transcribe "$AUDIO" \
  --model "$ROOT/models/muscriptor-large/model.safetensors" \
  --device mps \
  --format midi \
  --output "$MIDI" \
  --quantize

echo "[2/2] converting MIDI -> MusicXML (music21, no MuseScore) ..."
"$ROOT/.venv/bin/python" "$ROOT/scripts/midi2xml.py" "$MIDI" "$XML"

echo "[done] $XML"
