#!/usr/bin/env python3
"""
从 MuScriptor 输出的多轨 MIDI 中抽出单一乐器轨，保留原始 performance timing。
DuET / M2ST 这类 MIDI->Score 模型需要未经量化的演奏 MIDI 作为输入。

用法:
    python scripts/extract_track.py input.mid output.mid [track_index_or_name]
不指定轨道时自动列出所有轨道。
"""
import sys
import mido


def list_tracks(mid: mido.MidiFile):
    print("可用轨道:")
    for i, tr in enumerate(mid.tracks):
        notes = sum(1 for m in tr if m.type == "note_on" and m.velocity > 0)
        name = next((m.name for m in tr if m.type == "track_name"), "(无名)")
        print(f"  [{i}] {name:<32} note_on={notes}")


def extract(src: str, dst: str, selector: str):
    mid = mido.MidiFile(src)
    if selector is None:
        list_tracks(mid)
        return

    try:
        idx = int(selector)
    except ValueError:
        idx = None
        for i, tr in enumerate(mid.tracks):
            name = next((m.name for m in tr if m.type == "track_name"), "")
            if selector.lower() in name.lower():
                idx = i
                break
        if idx is None:
            raise SystemExit(f"找不到名字包含 '{selector}' 的轨道")

    if idx >= len(mid.tracks):
        raise SystemExit(f"轨道序号 {idx} 越界，共 {len(mid.tracks)} 轨")

    src_track = mid.tracks[idx]
    name = next((m.name for m in src_track if m.type == "track_name"), f"track{idx}")

    out = mido.MidiFile(ticks_per_beat=mid.ticks_per_beat, type=0)
    nt = mido.MidiTrack()
    out.tracks.append(nt)

    # 保留 meta 与所有音符/控制器事件，丢弃其它轨道的内容
    for msg in src_track:
        if msg.is_meta and msg.type in (
            "track_name", "set_tempo", "time_signature", "key_signature",
            "midi_port", "end_of_track",
        ):
            nt.append(msg.copy())
        elif not msg.is_meta:
            nt.append(msg.copy())

    # 确保有 end_of_track
    if not any(m.type == "end_of_track" for m in nt):
        nt.append(mido.MetaMessage("end_of_track", time=0))

    out.save(dst)
    n = sum(1 for m in nt if m.type == "note_on" and m.velocity > 0)
    print(f"[ok] 提取轨 {idx} ({name}) -> {dst}  音符={n}  tpq={mid.ticks_per_beat}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        if len(sys.argv) == 2:
            extract(sys.argv[1], "", None)
        sys.exit(0)
    extract(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
