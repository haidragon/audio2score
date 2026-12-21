#!/usr/bin/env python3
"""把多个已对齐到同一 tempo 的 MIDI 合并成一个多轨 MIDI。

用法:
    python scripts/merge_midi.py <输出.mid> <输入1.mid> <输入2.mid> ...

要求输入 MIDI 都已在统一 tempo 时间轴（本项目为 170BPM/tpq480）。
每条输入取"有音符的主轨"，作为输出的一条独立音轨；自动分配不冲突的
channel，保留各自的 program 与轨名。
注意：鼓轨故意不用 channel 9（GM 鼓标准通道），否则打谱软件会把鼓轨
按每个鼓件 pitch 自动拆成十几行谱表（Maracas/Hi-Hat/Snare…），
看起来像"轨道爆炸"。用普通 melodic channel 则显示为单一谱表。
输出顺序：骨架轨之后，人声（voice/vocal/人声）自动排最上面，其余保持输入顺序。
"""
import sys
from pathlib import Path

import mido

CHANNELS = [0, 1, 2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 15]  # 跳过 9（GM 鼓通道，会触发鼓件拆分）


def is_drum(name: str) -> bool:
    return "drum" in name.lower() or "鼓" in name


def is_vocal(name: str) -> bool:
    n = name.lower()
    return any(k in n for k in ("voice", "vocal", "sing", "人声", "唱"))


def main():
    args = sys.argv[1:]
    if len(args) < 3:
        sys.exit("用法: merge_midi.py <输出.mid> <输入1.mid> <输入2.mid> ...")
    out_path = Path(args[0])
    in_paths = [Path(a) for a in args[1:]]

    merged = mido.MidiFile(type=1)
    merged.ticks_per_beat = 480

    # 合并前校验：所有输入必须是同一 tempo（对齐脚本统一到 85BPM）
    tempos = []
    for p in in_paths:
        src = mido.MidiFile(str(p))
        for tr in src.tracks:
            for m in tr:
                if m.type == "set_tempo":
                    tempos.append(round(mido.tempo2bpm(m.tempo), 2))
                    break
            if tempos and tempos[-1] is not None:
                break
    uniq = sorted(set(tempos))
    if len(uniq) != 1:
        sys.exit(f"[错误] 输入轨 tempo 不一致 {uniq}，请先运行 align_midi_time.py 统一")
    print(f"[校验] 全部输入 tempo={uniq[0]} BPM，一致 ✓")

    # 骨架轨：沿用输入轨的统一 tempo
    # 关键：给骨架轨命名，且 tempo 写进每个乐器轨开头。
    # 有些打谱软件会忽略无名轨、或只读第一个有名字的轨的 tempo，
    # 读不到就默认 120（表现为"文件标 171 却显示 120"）。
    tempo_val = mido.bpm2tempo(uniq[0])
    meta = mido.MidiTrack()
    meta.append(mido.MetaMessage("track_name", name="Tempo", time=0))
    meta.append(mido.MetaMessage("set_tempo", tempo=tempo_val, time=0))
    merged.tracks.append(meta)

    used_channels = set()

    for p in in_paths:
        src = mido.MidiFile(str(p))
        # 找有音符的主轨
        main_tr = None
        for tr in src.tracks:
            if any(m.type == "note_on" and m.velocity > 0 for m in tr):
                main_tr = tr
                break
        if main_tr is None:
            print(f"[跳过] {p.name} 无音符")
            continue

        names = [m.name for m in main_tr if m.type == "track_name"]
        tname = names[0] if names else p.stem
        n_notes = sum(1 for m in main_tr if m.type == "note_on" and m.velocity > 0)

        # 分配普通 channel（鼓轨也用 melodic channel，避免被拆成鼓件谱表）
        ch = next((c for c in CHANNELS if c not in used_channels), 0)
        used_channels.add(ch)

        # program：保留原值；鼓轨在 melodic channel 下用 0（钢琴）避免奇怪音色
        prog = 0
        for m in main_tr:
            if m.type == "program_change":
                prog = m.program
                break

        new_tr = mido.MidiTrack()
        new_tr.append(mido.MetaMessage("track_name", name=tname, time=0))
        # tempo 冗余到每个乐器轨开头，确保任何软件都能读到正确速度
        new_tr.append(mido.MetaMessage("set_tempo", tempo=tempo_val, time=0))
        new_tr.append(mido.Message("program_change", channel=ch, program=prog, time=0))

        # 搬运音符（delta time 原样保留，因为 tempo/tpq 一致）
        abs_t = 0
        prev = 0
        events = []  # (abs_tick, msg)
        for m in main_tr:
            abs_t += m.time
            if m.type in ("note_on", "note_off"):
                nm = m.copy(channel=ch)
                nm.time = 0
                events.append((abs_t, nm))
        events.sort(key=lambda x: x[0])
        for abs_tick, nm in events:
            nm.time = abs_tick - prev
            new_tr.append(nm)
            prev = abs_tick

        merged.tracks.append(new_tr)
        print(f"[加入] {p.name:<14} -> 轨名'{tname}' ch={ch} prog={prog} {n_notes}音符")

    # 人声置顶：骨架轨之后，把人声轨提到最上面，其余保持输入顺序（稳定排序）
    def _track_is_vocal(tr):
        for m in tr:
            if m.type == "track_name":
                return is_vocal(m.name)
        return False

    merged.tracks = merged.tracks[:1] + sorted(
        merged.tracks[1:], key=lambda tr: 0 if _track_is_vocal(tr) else 1
    )

    print("[顺序] " + " -> ".join(
        next((m.name for m in tr if m.type == "track_name"), "骨架")
        for tr in merged.tracks
    ))
    merged.save(str(out_path))
    print(f"[完成] {out_path}  {len(merged.tracks)}轨(含骨架)")


if __name__ == "__main__":
    main()
