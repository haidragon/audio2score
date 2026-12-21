#!/usr/bin/env python3
"""MIDI -> MusicXML (pure Python, no MuseScore involved)."""
import sys
from pathlib import Path
from music21 import converter

ROOT = Path(__file__).resolve().parent.parent
CFG = ROOT / ".cache" / "music21"
CFG.mkdir(parents=True, exist_ok=True)

# music21 reads/writes its .music21rc under HOME; pin it inside the project.
import os
os.environ["HOME"] = str(CFG)


def convert(src: Path, dst: Path) -> None:
    score = converter.parse(str(src))
    score.write("musicxml", fp=str(dst))
    parts = len(score.parts)
    notes = sum(len(list(part.recurse().notes)) for part in score.parts)
    print(f"[ok] {src.name} -> {dst.name}  parts={parts} notes={notes}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("usage: midi2xml.py input.mid output.musicxml")
        sys.exit(2)
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
