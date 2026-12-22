#!/usr/bin/env python3
"""出版级五线谱渲染：MusicXML -> 分页 SVG（verovio）。

verovio 4.x 只有 renderToSVG，没有 PNG；但 Slint 侧已通过
`i-slint-core` 的 `svg` feature 直接支持 SVG 图片，所以这里直接产出 SVG，
不再需要 cairosvg/resvg 转 PNG（那两条路在本机都走不通）。

对外 API：
    render_score(musicxml, out_dir, ...) -> {
        "ok": bool, "pages": [绝对路径, ...], "page_beats": [[start, end], ...],
        "total_beats": float, "bpm": float|None, "error": str|None
    }

命令行（自测）：
    python scripts/render_score.py output/headache_10s.musicxml .tmp/render_test
"""
import os
import sys
import json
from pathlib import Path

ROOT = Path(os.environ.get("A2S_ROOT", Path(__file__).resolve().parent.parent))

# verovio 渲染参数：pixel per unit 的 scale，页面宽度用默认 2100 单位
DEFAULT_OPTIONS = {
    "scale": 45,               # 45% -> 约 945px 宽，谱面清晰且不过大
    "pageWidth": 2100,
    "pageHeight": 2970,
    "adjustPageHeight": True,  # 末页不留大片空白
    "header": "none",          # 不重复曲头信息占空间
    "footer": "none",
    "breaks": "auto",          # 自动换行
}


def _safe_options(tk, options):
    """逐项 setOptions，忽略当前版本不认识的键（不同 verovio 版本选项名有差异）。"""
    applied = {}
    for k, v in options.items():
        try:
            tk.setOptions({k: v})
            applied[k] = v
        except Exception:
            pass
    return applied


def render_score(musicxml, out_dir, options=None):
    """把 MusicXML 渲染成逐页 SVG，并给出每页的拍范围（用于跟随播放/自动翻页）。"""
    try:
        import verovio
    except ImportError as e:
        return {"ok": False, "error": f"verovio 未安装: {e}"}

    src = Path(musicxml)
    if not src.exists():
        return {"ok": False, "error": f"MusicXML 不存在: {src}"}
    dst_dir = Path(out_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)

    tk = verovio.toolkit()
    _safe_options(tk, options or DEFAULT_OPTIONS)
    if not tk.loadFile(str(src)):
        return {"ok": False, "error": f"verovio 无法载入: {src}"}

    n_pages = int(tk.getPageCount())
    if n_pages < 1:
        return {"ok": False, "error": "verovio 未渲染出任何页"}

    # timemap: 每个 on 事件带 qstamp（四分音符=拍），用 getPageWithElement 定位到页
    page_beats = [[] for _ in range(n_pages + 1)]  # 1-based
    bpm = None
    try:
        tm = tk.renderToTimemap()
        if isinstance(tm, str):
            tm = json.loads(tm)
        for ev in tm:
            if isinstance(ev, dict) and ev.get("tempo") and bpm is None:
                try:
                    bpm = float(ev["tempo"])
                except (TypeError, ValueError):
                    pass
            for nid in ev.get("on", []) or []:
                try:
                    p = int(tk.getPageWithElement(nid))
                except Exception:
                    continue
                if 1 <= p <= n_pages:
                    q = float(ev.get("qstamp", 0.0) or 0.0)
                    page_beats[p].append(q)
    except Exception:
        pass

    # 每页取 [min, max] 拍；空页用相邻页边界估计
    ranges = []
    for p in range(1, n_pages + 1):
        vals = page_beats[p]
        if vals:
            ranges.append([round(min(vals), 3), round(max(vals), 3)])
        else:
            prev = ranges[-1][1] if ranges else 0.0
            ranges.append([round(prev, 3), round(prev, 3)])
    # 修正相邻页的重叠（换行处同一 qstamp 常被两页共享）：以页序单调为准
    for i in range(1, len(ranges)):
        if ranges[i][0] < ranges[i - 1][1]:
            ranges[i][0] = ranges[i - 1][1]
        if ranges[i][1] < ranges[i][0]:
            ranges[i][1] = ranges[i][0]

    # note id -> qstamp(拍)：用同一 toolkit 实例的 timemap（id 与 SVG 一致）
    id2q = {}
    try:
        for ev in tm:
            if not isinstance(ev, dict):
                continue
            q = float(ev.get("qstamp", 0.0) or 0.0)
            for nid in ev.get("on", []) or []:
                if nid not in id2q:
                    id2q[nid] = q
    except Exception:
        pass

    import re as _re
    pages = []
    ratios = []  # 高/宽，供 GUI 按比例显示
    # 每页: [[beat, x比例, 行高比例(top), 行高比例(height)], ...] 供 GUI 播放红线定位到当前行
    playheads = []
    for p in range(1, n_pages + 1):
        svg = tk.renderToSVG(p)
        path = dst_dir / f"score_p{p}.svg"
        path.write_text(svg, encoding="utf-8")
        pages.append(str(path))
        m = _re.search(r'width="([\d.]+)px"\s+height="([\d.]+)px"', svg[:500])
        if m and float(m.group(1)) > 0:
            ratios.append(round(float(m.group(2)) / float(m.group(1)), 4))
        else:
            ratios.append(1.4)

        # 内部坐标系：内层 <svg class="definition-scale" viewBox="0 0 21000 28770">，
        # pageWidth(2100)×10。x/宽、y/高 得相对整页的比例。
        vm = _re.search(r'class="definition-scale"[^>]*viewBox="0 0 ([\d.]+) ([\d.]+)', svg)
        x_max = float(vm.group(1)) if vm else 21000.0
        y_max = float(vm.group(2)) if vm else 28770.0

        # 按 system（行）切分，得到每行的 y 范围（含钢琴双谱表）
        sys_blocks = _re.split(r'(?=<g id="[^"]+" class="system">)', svg)
        rows = []  # [(y_top, y_bottom), ...]
        row_of_note = {}  # note id -> 行索引
        for blk in sys_blocks:
            if 'class="system"' not in blk[:200]:
                continue
            ys = [int(y) for x, y in _re.findall(r'M(\d+)\s+(\d+)', blk)]
            if not ys:
                continue
            ri = len(rows)
            top, bot = min(ys), max(ys)
            rows.append((top, bot))
            # 这行内所有 note 归到 ri
            for nm in _re.finditer(r'<g id="(n[^"]+)" class="note">', blk):
                row_of_note[nm.group(1)] = ri

        # 每个 note 的 x（notehead 内 <use x>）+ 所在行，配 timemap 的 beat
        anchors = {}
        for nm in _re.finditer(r'<g id="(n[^"]+)" class="note">(.*?)</g>', svg, _re.S):
            nid, body = nm.group(1), nm.group(2)
            xu = _re.search(r'<use[^>]*x="([\d.]+)"', body)
            if xu and nid in id2q and nid in row_of_note:
                q = id2q[nid]
                xp = round(float(xu.group(1)) / x_max, 5)
                # 同一拍多个音符（和弦）取最左 x；行取该音符所属行
                if q not in anchors or xp < anchors[q][0]:
                    anchors[q] = (xp, row_of_note[nid])

        out = []
        for q, (xp, ri) in sorted(anchors.items()):
            top, bot = rows[ri]
            # 行上下各留一点余量（半行间距），红线覆盖整行谱表
            pad = max(200.0, (bot - top) * 0.12)
            y_top = round(max(0.0, (top - pad)) / y_max, 5)
            y_h = round(min(1.0, (bot + pad) / y_max) - y_top, 5)
            out.append([round(q, 3), xp, y_top, y_h])
        playheads.append(out)

    if ranges:
        ranges[0][0] = 0.0  # 首页从 0 拍起（timemap 首个事件常无 note id）
    total_beats = max((r[1] for r in ranges), default=0.0)
    return {
        "ok": True,
        "pages": pages,
        "page_beats": ranges,
        "total_beats": round(total_beats, 2),
        "bpm": round(bpm, 2) if bpm else None,
        "count": n_pages,
        "ratios": ratios,  # 每页 height/width
        "playheads": playheads,  # 每页 [[beat, x_proportion], ...] 播放红线定位锚点
    }


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "output/headache_10s.musicxml"
    dst = sys.argv[2] if len(sys.argv) > 2 else ".tmp/render_test"
    r = render_score(src, dst)
    print(json.dumps(r, ensure_ascii=False, indent=2)[:2000])
