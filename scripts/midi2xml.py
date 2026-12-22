#!/usr/bin/env python3
"""MIDI -> MusicXML (pure Python, no MuseScore involved).

music21 解析 MIDI 时，会把「起始时间相近、但时值不同」的音符自动拆进
不同的 Voice（music21/midi/translate.py 的 voicesRequired -> makeVoices
逻辑），导出的 MusicXML 因此带上 <backup> 和多个 <voice>：谱面渲染成
同一行谱表叠多层声部，观感就是"单轨文件打开却像一堆轨道"。

单轨转录产物（人声 stem 等）本该是一条旋律线，所以导出前用
monoize_score() 把每个 Part 内部的 Voice 展平：
  1) 同一拍上的音符并成一个和弦；
  2) 旋律线串行化——前一个音的时值截断到后一个音开始处（最短 32 分音符），
     不再出现时间交叠，music21 就不会再拆 voice、不再写 <backup>。
"""
import sys
from pathlib import Path

from music21 import chord as m21chord
from music21 import clef as m21clef
from music21 import converter
from music21 import stream

ROOT = Path(__file__).resolve().parent.parent
CFG = ROOT / ".cache" / "music21"
CFG.mkdir(parents=True, exist_ok=True)

# music21 reads/writes its .music21rc under HOME; pin it inside the project.
import os
os.environ["HOME"] = str(CFG)

_MIN_QL = 0.125  # 截断保护：最短保留 32 分音符

# 4/4 记谱里能写成单个音符的全部时值（quarter）：三连音体系 + 附点体系
STD_DURS = [
    1/12, 1/6, 1/4, 1/3, 3/8, 1/2, 2/3, 3/4, 1.0,
    4/3, 1.5, 2.0, 8/3, 3.0, 4.0, 6.0, 8.0,
]


def _std_dur(x, cap=None):
    """把时值吸附到最近的标准音值；若超出 cap 则取 ≤cap 的最大标准值。

    只对齐 1/12 拍网格会产生 7/12、5/12 这类无法记谱的时值，
    makeNotation 只能用 12:7 之类的杂 tuplet 去凑；对齐到标准音值后
    每个音符都能干净写出（三连音保留为规整的 3:2 标记）。"""
    best = min(STD_DURS, key=lambda v: abs(v - x))
    if cap is not None and best > cap + 1e-6:
        smaller = [v for v in STD_DURS if v <= cap + 1e-6]
        best = max(smaller) if smaller else min(STD_DURS)
    return best


def detect_real_bpm(offs, qls, bpm_claimed):
    """检测转录 BPM 是否被放大（常见 3 倍错位），返回 (真实BPM, 缩放比 k)。


    转录模型常把真实 BPM 的 12 分音符网格（8 分+三连音混用）错位成 3 倍速
    的整拍网格：主导 onset 间隔 ≈ 一整拍、BPM 声称值 > 180。实测
    Apologize（真实 87 BPM）被写成 260.9，主导间隔 0.23s 正好是一整拍。

    判据：主导间隔 ≈ 60/BPM_claimed 且 BPM_claimed > 180 且真实 BPM ≥ 60。"""
    from collections import Counter
    deltas = sorted(
        (b - a) * 60.0 / bpm_claimed
        for a, b in zip(offs, offs[1:])
        if b > a
    )
    if not deltas:
        return bpm_claimed, 1
    dom, _cnt = Counter(round(d, 2) for d in deltas).most_common(1)[0]
    beat_claimed = 60.0 / bpm_claimed
    real = bpm_claimed / 3.0
    if (
        bpm_claimed > 180
        and real >= 60
        and abs(dom - beat_claimed) <= 0.02 * beat_claimed
    ):
        return real, 3
    return bpm_claimed, 1


def monoize_score(score) -> int:
    """展平 Score 中每个 Part 内部的 Voice；返回被处理的 Part 数。"""
    from music21 import instrument as m21inst
    from music21 import key as m21key
    from music21 import meter as m21meter
    from music21 import tempo as m21tempo

    changed = 0
    for part in list(score.parts):
        if not len(part.recurse().getElementsByClass(stream.Voice)):
            continue

        inst = next(iter(part.recurse().getElementsByClass(m21inst.Instrument)), None)
        ts = next(iter(part.recurse().getElementsByClass(m21meter.TimeSignature)), None)
        ks = next(iter(part.recurse().getElementsByClass(m21key.KeySignature)), None)
        mm = next(iter(part.recurse().getElementsByClass(m21tempo.MetronomeMark)), None)
        cl = next(iter(part.recurse().getElementsByClass(m21clef.Clef)), None)

        # 收集音符（含和弦），按绝对 offset 排序
        # 注意：n.offset 是相对直接容器（Voice/Measure）的，每个小节都从头计
        # 数，必须用 getOffsetInHierarchy 取绝对位置；先算好存下来，避免对
        # 新建对象重复查层级
        raw = [(n, float(n.getOffsetInHierarchy(part))) for n in part.recurse().notes]
        raw.sort(key=lambda t: t[1])

        # 0) 网格归一：转录 3 倍 BPM 错位时，把秒域 onset 重新对齐到真实
        #    BPM 的 1/12 拍网格（16 分 + 三连音的最小公格），再按真实 BPM
        #    记谱；音乐时刻/音高/总时长完全不变
        bpm_claimed = float(mm.getQuarterBPM()) if mm is not None else 120.0
        bpm_real, k = detect_real_bpm(
            [off for _, off in raw],
            [float(n.quarterLength) for n, _ in raw],
            bpm_claimed,
        )
        if bpm_real != bpm_claimed:
            spq = 60.0 / bpm_claimed            # 声称域 quarter 的秒长
            grid = (60.0 / bpm_real) / 12.0     # 真实域 1/12 拍的秒长
            s2q = bpm_real / 60.0               # 秒 -> 真实域 quarter

            def _snap(q):
                return round((q * spq) / grid) * grid * s2q

            # onset 对齐网格；时值直接吸附到标准音值，消掉杂 tuplet
            raw = [
                (n, _snap(off), _std_dur(_snap(float(n.quarterLength))))
                for n, off in raw
            ]
            for n, _, _ in raw:
                if n.duration.tuplets:
                    n.duration.tuplets = ()
        else:
            raw = [(n, off, float(n.quarterLength)) for n, off in raw]

        # 1) 同一拍上的音符并成一个和弦（原来被拆进不同 voice 的「同起始不同时值」音）
        grouped = []
        for n, off, _ql in raw:
            if grouped and abs(grouped[-1][0][1] - off) < 1e-6:
                grouped[-1].append((n, off, _ql))
            else:
                grouped.append([(n, off, _ql)])
        seq = []
        for grp in grouped:
            if len(grp) == 1:
                seq.append(grp[0])
                continue
            c = m21chord.Chord([p for n, _, _ in grp for p in n.pitches])
            c.offset = grp[0][1]
            c.quarterLength = max(q for _, _, q in grp)
            seq.append((c, grp[0][1], c.quarterLength))

        # 2) 串行截断：前一个音不再压到后一个音的时间轴上；截断后时值
        #    仍吸附到标准音值（不超下一音 onset），避免杂 tuplet 复活
        for (a, off_a, _qa), (b, off_b, _qb) in zip(seq, seq[1:]):
            end = off_a + a.quarterLength
            if end > off_b + 1e-6:
                a.quarterLength = _std_dur(off_b - off_a, cap=off_b - off_a)

        # 3) 重建单层 Part（保留乐器/拍号/调号等元信息；速度按归一比例重建）
        new_part = stream.Part(id=part.id)
        if getattr(part, "partName", None):
            new_part.partName = part.partName
        if getattr(part, "partAbbreviation", None):
            new_part.partAbbreviation = part.partAbbreviation
        for e in (inst, ts, ks):
            if e is not None:
                new_part.insert(0, e)
        if mm is not None:
            new_part.insert(0, m21tempo.MetronomeMark(number=mm.getQuarterBPM() / k))
        for n, off, _q in seq:
            new_part.insert(off, n)
        new_part.makeMeasures(inPlace=True)
        new_part.makeTies(inPlace=True)
        measures = list(new_part.getElementsByClass(stream.Measure))
        if cl is not None and measures:
            measures[0].insert(cl)

        score.replace(part, new_part)
        changed += 1
    return changed


def simplify_lead(part, min_ql=1/6):
    """人声主旋律简化：转录模型会把颤音/滑音拆成大量超短碎音和纵向
    叠音（单轨人声不该有和弦），谱面因此密不透气。处理：
      1) 多音和弦 → 取最高音（旋律主音）；
      2) 时值 ≤ min_ql 的碎音 → 并入前音（延长覆盖），丢掉颤音细节；
      3) 返回新 Part（原 part 不动）。"""
    from music21 import chord as m21chord
    from music21 import note as m21note

    events = sorted(
        ((n, float(n.getOffsetInHierarchy(part))) for n in part.recurse().notes),
        key=lambda t: t[1],
    )

    # 1) 和弦 → 单音
    singles = []
    for n, off in events:
        if isinstance(n, m21chord.Chord):
            top = max(n.pitches, key=lambda pp: pp.ps)
            nn = m21note.Note(top)
            nn.quarterLength = float(n.quarterLength)
            singles.append((nn, off))
        else:
            singles.append((n, off))

    # 2) 碎音并入前音
    out = []
    for i, (n, off) in enumerate(singles):
        ql = float(n.quarterLength)
        if ql <= min_ql + 1e-3 and out:
            pn, poff = out[-1]
            next_off = singles[i + 1][1] if i + 1 < len(singles) else off + ql

            cap = next_off - poff
            new_end = max(poff + float(pn.quarterLength), off + ql)
            pn.quarterLength = min(new_end - poff, cap)
            continue
        out.append((n, off))

    # 3) 重建
    from music21 import instrument as m21inst
    from music21 import meter as m21meter
    from music21 import key as m21key
    from music21 import tempo as m21tempo

    new_part = stream.Part(id=part.id)
    if getattr(part, "partName", None):
        new_part.partName = part.partName
    if getattr(part, "partAbbreviation", None):
        new_part.partAbbreviation = part.partAbbreviation
    for cls in (m21inst.Instrument, m21meter.TimeSignature, m21key.KeySignature, m21tempo.MetronomeMark):
        e = next(iter(part.recurse().getElementsByClass(cls)), None)
        if e is not None:
            new_part.insert(0, e)
    for n, off in out:
        new_part.insert(off, n)
    new_part.makeMeasures(inPlace=True)
    new_part.makeTies(inPlace=True)
    return new_part


def convert(src: Path, dst: Path, simplify: bool = False) -> None:
    score = converter.parse(str(src))
    monoize_score(score)
    if simplify:
        for i, p in enumerate(list(score.parts)):
            score.replace(p, simplify_lead(p))
    score.write("musicxml", fp=str(dst))
    parts = len(score.parts)
    notes = sum(len(list(part.recurse().notes)) for part in score.parts)
    print(f"[ok] {src.name} -> {dst.name}  parts={parts} notes={notes}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("usage: midi2xml.py input.mid output.musicxml")
        sys.exit(2)
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
