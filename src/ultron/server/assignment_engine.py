"""Structured assignment parser, high-DPI diagram/chart renderer, and Quality-Control engine.

Ensures generated DOCX, PDF, PPTX, and XLSX deliverables use professional typography,
real rendered visual diagrams/charts (zero placeholders or ASCII arrow stubs),
complete question coverage, and verified rendered-page/disk integrity.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

_FORBIDDEN_PLACEHOLDER_RE = re.compile(
    r"(\[\s*(?:block\s+diagram(?:\s*[-:]|\s+description)?[^\]]{0,60}|insert\s+diagram(?:\s+here)?|"
    r"add\s+(?:a\s+)?chart|insert\s+(?:an?\s+)?image|diagram\s+here|chart\s+here|"
    r"placeholder|todo|tbd)\s*\])",
    re.I,
)
_DIAGRAM_REQUEST_RE = re.compile(
    r"\b(?:draw|sketch|illustrate|create|include|show)\b[^\n.]{0,60}"
    r"\b(block\s+diagram|flowchart|flow\s*chart|network\s+diagram|"
    r"architecture\s+diagram|diagram|chart|graph|bar\s+chart|line\s+chart|pie\s+chart)\b",
    re.I,
)
_QUESTION_LINE_RE = re.compile(
    r"^(?:(q\d+|question\s+\d+|[ivx]{1,5}\.|[0-9]{1,2}\.|\([a-z0-9]{1,3}\)|[a-z]\))\s+|"
    r"(think\s+and\s+discuss\s*:))(.+)$",
    re.I,
)
_BOX_ART_RE = re.compile(r"[┌┐└┘│─├┤┬┴┼▲▼◀▶╔╗╚╝║═]")
_ARROW_FLOW_RE = re.compile(r"\s*(?:->|-->|=>|==>|\u2192|\u27f6|\u21d2)\s*")


def _load_font(
    size: int, *, bold: bool = False, mono: bool = False
) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    candidates: list[str] = []
    if mono:
        candidates = [
            r"C:\Windows\Fonts\consola.ttf",
            r"C:\Windows\Fonts\lucon.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        ]
    elif bold:
        candidates = [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    else:
        candidates = [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_text(
    draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int
) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        bbox = draw.textbbox((0, 0), cand, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def _draw_arrow(
    draw: ImageDraw.ImageDraw,
    p1: tuple[int, int],
    p2: tuple[int, int],
    *,
    color: tuple[int, int, int] = (44, 62, 80),
    width: int = 5,
    head_len: int = 18,
    label: str = "",
    font: Any = None,
) -> None:
    draw.line([p1, p2], fill=color, width=width)
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    ang = math.atan2(dy, dx)
    a1 = ang + math.pi * 0.82
    a2 = ang - math.pi * 0.82
    h1 = (int(p2[0] + head_len * math.cos(a1)), int(p2[1] + head_len * math.sin(a1)))
    h2 = (int(p2[0] + head_len * math.cos(a2)), int(p2[1] + head_len * math.sin(a2)))
    draw.polygon([p2, h1, h2], fill=color)
    if label and font is not None:
        mx = (p1[0] + p2[0]) // 2
        my = (p1[1] + p2[1]) // 2 - 26
        tb = draw.textbbox((0, 0), label, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        draw.rounded_rectangle(
            [mx - tw // 2 - 8, my - 4, mx + tw // 2 + 8, my + th + 6],
            radius=6,
            fill=(255, 255, 255),
            outline=(203, 213, 225),
            width=2,
        )
        draw.text((mx - tw // 2, my), label, fill=(51, 65, 85), font=font)


def render_diagram_png(spec: dict[str, Any], out_path: Path) -> Path:
    """Render a crisp high-DPI block/flowchart/network/architecture diagram PNG using Pillow."""
    kind = str(spec.get("kind") or "block_diagram").lower()
    title = str(spec.get("title") or "System Diagram").strip()
    raw_nodes = list(spec.get("nodes") or [])
    nodes: list[dict[str, str]] = []
    for idx, n in enumerate(raw_nodes, 1):
        if isinstance(n, dict):
            nodes.append(
                {
                    "id": str(n.get("id") or f"n{idx}"),
                    "label": str(
                        n.get("label") or n.get("name") or f"Step {idx}"
                    ).strip(),
                    "sublabel": str(n.get("sublabel") or n.get("detail") or "").strip(),
                    "shape": str(
                        n.get("shape")
                        or ("diamond" if "?" in str(n.get("label") or "") else "box")
                    ).lower(),
                }
            )
        else:
            lbl = str(n).strip()
            m_sub = re.match(r"^(.+?)\s*\(([^()]{2,60})\)\s*$", lbl)
            nodes.append(
                {
                    "id": f"n{idx}",
                    "label": m_sub.group(1).strip() if m_sub else lbl,
                    "sublabel": m_sub.group(2).strip() if m_sub else "",
                    "shape": "diamond"
                    if (kind == "flowchart" and "?" in lbl)
                    else "box",
                }
            )
    if not nodes:
        nodes = [
            {"id": "n1", "label": title or "Process", "sublabel": "", "shape": "box"}
        ]

    edges = list(spec.get("edges") or [])
    if not edges and len(nodes) >= 2:
        edges = [
            {"from": nodes[i]["id"], "to": nodes[i + 1]["id"], "label": ""}
            for i in range(len(nodes) - 1)
        ]

    palette = [
        ((239, 246, 255), (37, 99, 235), (30, 58, 138)),  # blue
        ((240, 253, 250), (13, 148, 136), (19, 78, 74)),  # teal
        ((254, 243, 199), (217, 119, 6), (120, 53, 15)),  # amber
        ((243, 232, 255), (124, 58, 237), (76, 29, 149)),  # violet
        ((236, 253, 245), (5, 150, 105), (6, 78, 59)),  # emerald
    ]

    W = 1600
    cols = min(len(nodes), 4) if len(nodes) <= 4 else 3
    rows = math.ceil(len(nodes) / cols)
    H = max(500, 180 + rows * 250)
    img = Image.new("RGB", (W, H), (248, 250, 252))
    draw = ImageDraw.Draw(img)

    f_title = _load_font(34, bold=True)
    f_node = _load_font(26, bold=True)
    f_sub = _load_font(20, bold=False)
    f_edge = _load_font(19, bold=True)

    # Outer card border & header
    draw.rounded_rectangle(
        [24, 24, W - 24, H - 24],
        radius=22,
        fill=(255, 255, 255),
        outline=(203, 213, 225),
        width=3,
    )
    tb = draw.textbbox((0, 0), title, font=f_title)
    draw.text(((W - (tb[2] - tb[0])) // 2, 48), title, fill=(15, 23, 42), font=f_title)
    draw.line([(80, 106), (W - 80, 106)], fill=(226, 232, 240), width=3)

    margin_x = 80
    usable_w = W - 2 * margin_x
    gap_x = 85 if cols > 1 else 0
    box_w = min(330, max(210, (usable_w - gap_x * (cols - 1)) // cols))
    box_h = 148
    total_row_w = cols * box_w + gap_x * (cols - 1)
    start_x = (W - total_row_w) // 2

    centers: dict[str, tuple[int, int, int, int]] = {}  # id -> (cx, cy, half_w, half_h)
    for i, nd in enumerate(nodes):
        r = i // cols
        c_raw = i % cols
        # Serpentine layout for multi-row flow readability
        c = c_raw if r % 2 == 0 else (cols - 1 - c_raw)
        x0 = start_x + c * (box_w + gap_x)
        y0 = 155 + r * 245
        cx = x0 + box_w // 2
        cy = y0 + box_h // 2
        centers[nd["id"]] = (cx, cy, box_w // 2, box_h // 2)

        fill_rgb, border_rgb, txt_rgb = palette[i % len(palette)]
        # Shadow
        if nd["shape"] == "diamond":
            pts_sh = [
                (cx + 4, y0 + 6),
                (x0 + box_w + 4, cy + 6),
                (cx + 4, y0 + box_h + 6),
                (x0 + 4, cy + 6),
            ]
            draw.polygon(pts_sh, fill=(226, 232, 240))
            pts = [(cx, y0), (x0 + box_w, cy), (cx, y0 + box_h), (x0, cy)]
            draw.polygon(pts, fill=fill_rgb, outline=border_rgb)
            draw.line([*pts, pts[0]], fill=border_rgb, width=4)
        elif nd["shape"] in {"oval", "pill"}:
            draw.rounded_rectangle(
                [x0 + 4, y0 + 6, x0 + box_w + 4, y0 + box_h + 6],
                radius=70,
                fill=(226, 232, 240),
            )
            draw.rounded_rectangle(
                [x0, y0, x0 + box_w, y0 + box_h],
                radius=70,
                fill=fill_rgb,
                outline=border_rgb,
                width=4,
            )
        else:
            draw.rounded_rectangle(
                [x0 + 5, y0 + 7, x0 + box_w + 5, y0 + box_h + 7],
                radius=18,
                fill=(226, 232, 240),
            )
            draw.rounded_rectangle(
                [x0, y0, x0 + box_w, y0 + box_h],
                radius=18,
                fill=fill_rgb,
                outline=border_rgb,
                width=4,
            )
            # Top accent bar
            draw.rounded_rectangle(
                [x0, y0, x0 + box_w, y0 + 14], radius=10, fill=border_rgb
            )

        lbl_lines = _wrap_text(draw, nd["label"], f_node, box_w - 28)[:2]
        sub_lines = (
            _wrap_text(draw, nd["sublabel"], f_sub, box_w - 28)[:2]
            if nd["sublabel"]
            else []
        )
        total_txt_h = len(lbl_lines) * 32 + (
            len(sub_lines) * 26 + (8 if sub_lines else 0)
        )
        ty = cy - total_txt_h // 2 + 4
        for line in lbl_lines:
            bb = draw.textbbox((0, 0), line, font=f_node)
            draw.text((cx - (bb[2] - bb[0]) // 2, ty), line, fill=txt_rgb, font=f_node)
            ty += 32
        if sub_lines:
            ty += 6
            for line in sub_lines:
                bb = draw.textbbox((0, 0), line, font=f_sub)
                draw.text(
                    (cx - (bb[2] - bb[0]) // 2, ty),
                    line,
                    fill=(71, 85, 105),
                    font=f_sub,
                )
                ty += 25

    # Draw connectors
    for ed in edges:
        src = centers.get(str(ed.get("from") or ""))
        dst = centers.get(str(ed.get("to") or ""))
        if not src or not dst or src == dst:
            continue
        sx, sy, sw, sh = src
        dx, dy, dw, dh = dst
        elbl = str(ed.get("label") or "").strip()
        if abs(sy - dy) <= 20:
            if dx > sx:
                p1, p2 = (sx + sw + 4, sy), (dx - dw - 6, dy)
            else:
                p1, p2 = (sx - sw - 4, sy), (dx + dw + 6, dy)
        elif abs(sx - dx) <= 20:
            if dy > sy:
                p1, p2 = (sx, sy + sh + 4), (dx, dy - dh - 6)
            else:
                p1, p2 = (sx, sy - sh - 4), (dx, dy + dh + 6)
        else:
            p1 = (sx, sy + sh + 4) if dy > sy else (sx + sw + 4, sy)
            p2 = (dx, dy - dh - 6) if dy > sy else (dx - dw - 6, dy)
        _draw_arrow(draw, p1, p2, label=elbl, font=f_edge)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_path), format="PNG")
    return out_path


def render_chart_png(spec: dict[str, Any], out_path: Path) -> Path:
    """Render a clean labeled bar, line, or pie chart PNG using Pillow."""
    ctype = str(spec.get("type") or "bar").lower()
    title = str(spec.get("title") or "Chart").strip()
    labels = [str(x) for x in (spec.get("labels") or [])]
    values = [float(x) for x in (spec.get("values") or [])]
    if not labels or not values or len(labels) != len(values):
        n = min(len(labels), len(values))
        labels, values = labels[:n], values[:n]
    if not labels:
        labels, values = ["Series A"], [1.0]

    W, H = 1400, 760
    img = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    f_title = _load_font(32, bold=True)
    f_lbl = _load_font(20, bold=False)
    f_val = _load_font(20, bold=True)

    tb = draw.textbbox((0, 0), title, font=f_title)
    draw.text(((W - (tb[2] - tb[0])) // 2, 32), title, fill=(15, 23, 42), font=f_title)
    colors = [
        (37, 99, 235),
        (13, 148, 136),
        (217, 119, 6),
        (124, 58, 237),
        (220, 38, 38),
        (5, 150, 105),
    ]

    if ctype == "pie" and sum(max(0.0, v) for v in values) > 0:
        total = sum(max(0.0, v) for v in values)
        cx, cy, rad = 430, 420, 240
        start = -90.0
        for i, (lbl, val) in enumerate(zip(labels, values)):
            v = max(0.0, val)
            sweep = (v / total) * 360.0
            draw.pieslice(
                [cx - rad, cy - rad, cx + rad, cy + rad],
                start=start,
                end=start + sweep,
                fill=colors[i % len(colors)],
                outline=(255, 255, 255),
                width=3,
            )
            start += sweep
            ly = 190 + i * 52
            draw.rectangle([780, ly, 812, ly + 32], fill=colors[i % len(colors)])
            pct = (v / total) * 100.0
            draw.text(
                (830, ly + 4),
                f"{lbl}: {val:g} ({pct:.1f}%)",
                fill=(30, 41, 59),
                font=f_lbl,
            )
    else:
        left, top, right, bottom = 130, 120, W - 90, H - 130
        vmax = max(max(values), 1.0) * 1.15
        for g in range(5):
            gy = int(bottom - (g / 4) * (bottom - top))
            draw.line([(left, gy), (right, gy)], fill=(226, 232, 240), width=2)
            tick = f"{(vmax * g / 4):.1f}".rstrip("0").rstrip(".")
            draw.text((40, gy - 12), tick, fill=(100, 116, 139), font=f_lbl)
        draw.line(
            [(left, top), (left, bottom), (right, bottom)], fill=(51, 65, 85), width=3
        )

        slot = (right - left) / max(len(labels), 1)
        pts: list[tuple[int, int]] = []
        for i, (lbl, val) in enumerate(zip(labels, values)):
            cx = int(left + slot * (i + 0.5))
            bh = int((max(0.0, val) / vmax) * (bottom - top))
            by = bottom - bh
            if ctype == "line":
                pts.append((cx, by))
            else:
                bw = min(110, max(36, int(slot * 0.58)))
                draw.rounded_rectangle(
                    [cx - bw // 2, by, cx + bw // 2, bottom],
                    radius=8,
                    fill=colors[i % len(colors)],
                )
            vtxt = f"{val:g}"
            vb = draw.textbbox((0, 0), vtxt, font=f_val)
            draw.text(
                (cx - (vb[2] - vb[0]) // 2, by - 32),
                vtxt,
                fill=(15, 23, 42),
                font=f_val,
            )
            short_lbl = lbl[:18]
            lb = draw.textbbox((0, 0), short_lbl, font=f_lbl)
            draw.text(
                (cx - (lb[2] - lb[0]) // 2, bottom + 18),
                short_lbl,
                fill=(51, 65, 85),
                font=f_lbl,
            )
        if ctype == "line" and len(pts) >= 2:
            draw.line(pts, fill=(37, 99, 235), width=5)
            for px, py in pts:
                draw.ellipse(
                    [px - 9, py - 9, px + 9, py + 9],
                    fill=(255, 255, 255),
                    outline=(37, 99, 235),
                    width=4,
                )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_path), format="PNG")
    return out_path


def _clean_inline(text: str) -> str:
    out = re.sub(r"\*\*(.+?)\*\*", r"\1", text or "")
    out = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", out)
    return out.strip()


def _parse_flow_nodes(line: str, sub_line: str = "") -> list[dict[str, str]]:
    parts = [p.strip() for p in _ARROW_FLOW_RE.split(line.strip()) if p.strip()]
    if len(parts) < 2 or len(parts) > 7:
        return []
    subs: list[str] = []
    if sub_line and "(" in sub_line and ")" in sub_line:
        subs = [s.strip() for s in re.findall(r"\(([^()]{2,65})\)", sub_line)]
    out: list[dict[str, str]] = []
    for idx, p in enumerate(parts, 1):
        m = re.match(r"^(.+?)\s*\(([^()]{2,60})\)\s*$", p)
        lbl = m.group(1).strip() if m else p
        sub = (
            m.group(2).strip() if m else (subs[idx - 1] if idx - 1 < len(subs) else "")
        )
        out.append({"id": f"n{idx}", "label": lbl[:45], "sublabel": sub[:55]})
    return out


def parse_assignment_blocks(
    title: str,
    content: str,
    sections: list[dict[str, Any]] | None = None,
    *,
    diagrams: list[dict[str, Any]] | None = None,
    charts: list[dict[str, Any]] | None = None,
    source_instructions: str = "",
) -> dict[str, Any]:
    """Parse raw text/sections into styled blocks, converting ASCII/flow descriptions into real diagram specs."""
    blocks: list[dict[str, Any]] = []
    diagram_specs = list(diagrams or [])
    chart_specs = list(charts or [])
    unresolved_placeholders: list[str] = []

    if sections:
        for sec in sections:
            h = _clean_inline(str(sec.get("heading") or ""))
            if h:
                lvl = (
                    1
                    if _QUESTION_LINE_RE.match(h) or sec.get("level") == 1
                    else int(sec.get("level") or 2)
                )
                blocks.append(
                    {
                        "type": "question" if _QUESTION_LINE_RE.match(h) else "heading",
                        "level": lvl,
                        "text": h,
                    }
                )
            body = str(sec.get("body") or "").strip()
            if body:
                sub = parse_assignment_blocks("", body)
                blocks.extend(sub["blocks"])
                unresolved_placeholders.extend(sub["unresolved_placeholders"])
            if sec.get("code"):
                blocks.append(
                    {
                        "type": "code",
                        "lang": str(sec.get("lang") or "python"),
                        "text": str(sec["code"]).strip(),
                    }
                )
            for b in sec.get("bullets") or []:
                blocks.append({"type": "bullet", "text": str(b).strip()})
            rows = sec.get("rows") or []
            if rows and isinstance(rows, list) and isinstance(rows[0], list):
                blocks.append(
                    {"type": "table", "rows": [[str(c) for c in r] for r in rows]}
                )
            if isinstance(sec.get("diagram"), dict):
                d_spec = dict(sec["diagram"])
                blocks.append(
                    {
                        "type": "diagram",
                        "spec": d_spec,
                        "caption": str(
                            d_spec.get("caption")
                            or d_spec.get("title")
                            or "System Diagram"
                        ),
                    }
                )
            if isinstance(sec.get("chart"), dict):
                c_spec = dict(sec["chart"])
                blocks.append(
                    {
                        "type": "chart",
                        "spec": c_spec,
                        "caption": str(
                            c_spec.get("caption") or c_spec.get("title") or "Data Chart"
                        ),
                    }
                )
    elif content:
        lines = content.replace("\r\n", "\n").splitlines()
        i = 0
        pending_caption = ""
        in_code = False
        code_lang = ""
        code_buf: list[str] = []
        table_buf: list[list[str]] = []
        ascii_buf: list[str] = []

        def _flush_table() -> None:
            if table_buf:
                blocks.append({"type": "table", "rows": list(table_buf)})
                table_buf.clear()

        def _flush_ascii() -> None:
            nonlocal pending_caption
            if not ascii_buf:
                return
            joined_nl = "\n".join(ascii_buf)
            joined = " ".join(ascii_buf)
            norm_flow = re.sub(r"[┌┐└┘│─├┤┬┴┼═║╔╗╚╝]+", " ", joined)
            norm_flow = re.sub(r"\s*[▼↓]\s*", " -> ", norm_flow)
            flow_nodes = _parse_flow_nodes(norm_flow)
            if len(flow_nodes) >= 2:
                blocks.append(
                    {
                        "type": "diagram",
                        "spec": {
                            "kind": "block_diagram",
                            "title": pending_caption or "Block Diagram",
                            "nodes": flow_nodes,
                        },
                        "caption": pending_caption or "Block Diagram",
                    }
                )
                pending_caption = ""
            else:
                # Extract box labels inside ASCII boxes (│ Label │ or | Label | or [Label])
                cand_labels = [
                    lbl.strip()
                    for pair in re.findall(
                        r"[│|]\s*([A-Za-z0-9 ()/_-]{2,40}?)\s*[│|]|\[([A-Za-z0-9 ()/_-]{2,40}?)\]",
                        joined_nl,
                    )
                    for lbl in pair
                    if lbl.strip() and not re.fullmatch(r"[-─═\s]+", lbl.strip())
                ]
                if len(cand_labels) >= 2:
                    nodes = [
                        {"id": f"n{k + 1}", "label": lbl}
                        for k, lbl in enumerate(cand_labels[:6])
                    ]
                    blocks.append(
                        {
                            "type": "diagram",
                            "spec": {
                                "kind": "block_diagram",
                                "title": pending_caption or "Block Diagram",
                                "nodes": nodes,
                            },
                            "caption": pending_caption or "Block Diagram",
                        }
                    )
                    pending_caption = ""
                else:
                    unresolved_placeholders.append("[Unconverted ASCII diagram]")
            ascii_buf.clear()

        while i < len(lines):
            raw = lines[i]
            s = raw.strip()
            if s.startswith("```"):
                _flush_table()
                _flush_ascii()
                if not in_code:
                    in_code = True
                    code_lang = s[3:].strip().lower() or "python"
                    code_buf = []
                else:
                    in_code = False
                    joined_code = "\n".join(code_buf)
                    if _BOX_ART_RE.search(joined_code) or (
                        code_lang
                        in {"text", "ascii", "diagram", "plaintext", "txt", ""}
                        and _ARROW_FLOW_RE.search(joined_code)
                    ):
                        ascii_buf.extend([ln.strip() for ln in code_buf if ln.strip()])
                        _flush_ascii()
                    else:
                        blocks.append(
                            {"type": "code", "lang": code_lang, "text": joined_code}
                        )
                    code_buf = []
                i += 1
                continue
            if in_code:
                code_buf.append(raw.rstrip())
                i += 1
                continue

            if not s:
                _flush_table()
                _flush_ascii()
                i += 1
                continue

            if _BOX_ART_RE.search(s):
                _flush_table()
                ascii_buf.append(s)
                i += 1
                continue
            if ascii_buf:
                # Consume descriptive parenthetical lines directly below ASCII boxes
                if (
                    s.startswith("(")
                    or re.match(r"^[A-Za-z]+\s+[A-Za-z]+", s)
                    and len(s) < 60
                ):
                    if not _QUESTION_LINE_RE.match(s):
                        ascii_buf.append(s)
                        i += 1
                        continue
                _flush_ascii()

            if s.startswith("|") and "|" in s[1:]:
                if not re.fullmatch(r"[\|\s:-]+", s):
                    table_buf.append(
                        [_clean_inline(c.strip()) for c in s.strip("|").split("|")]
                    )
                i += 1
                continue
            _flush_table()

            # Skip horizontal rule dividers cleanly (and flush pending inline diagram before next section)
            if re.fullmatch(r"[-*_─═]{3,}", s):
                if pending_caption and diagram_specs:
                    d_spec = diagram_specs.pop(0)
                    blocks.append(
                        {
                            "type": "diagram",
                            "spec": d_spec,
                            "caption": str(d_spec.get("title") or pending_caption),
                        }
                    )
                    pending_caption = ""
                i += 1
                continue

            # Check placeholder lines like [Block Diagram Description] or Answer: [Block Diagram - ...]
            s_no_ans = re.sub(
                r"^(?:\*\*)?answer\s*:\s*(?:\*\*)?", "", s, flags=re.I
            ).strip()
            if _FORBIDDEN_PLACEHOLDER_RE.fullmatch(s_no_ans):
                next_s = lines[i + 1].strip() if i + 1 < len(lines) else ""
                sub_s = (
                    lines[i + 2].strip()
                    if i + 2 < len(lines) and lines[i + 2].strip().startswith("(")
                    else ""
                )
                flow_nodes = _parse_flow_nodes(next_s, sub_s) if next_s else []
                if len(flow_nodes) >= 2:
                    blocks.append(
                        {
                            "type": "diagram",
                            "spec": {
                                "kind": "block_diagram",
                                "title": pending_caption or "Block Diagram",
                                "nodes": flow_nodes,
                            },
                            "caption": f"Block Diagram: {' -> '.join(n['label'] for n in flow_nodes)}",
                        }
                    )
                    pending_caption = ""
                    i += 3 if sub_s else 2
                    continue
                if diagram_specs:
                    d_spec = diagram_specs.pop(0)
                    blocks.append(
                        {
                            "type": "diagram",
                            "spec": d_spec,
                            "caption": str(d_spec.get("title") or "Diagram"),
                        }
                    )
                    pending_caption = ""
                    i += 1
                    continue
                unresolved_placeholders.append(s_no_ans)
                i += 1
                continue

            # Arrow flow lines (e.g. Sensor (Motion) -> Controller -> Motor -> Door movement)
            if (
                _ARROW_FLOW_RE.search(s)
                and len(_ARROW_FLOW_RE.split(s)) >= 3
                and not _QUESTION_LINE_RE.match(s)
            ):
                sub_s = (
                    lines[i + 1].strip()
                    if i + 1 < len(lines) and lines[i + 1].strip().startswith("(")
                    else ""
                )
                flow_nodes = _parse_flow_nodes(s, sub_s)
                if len(flow_nodes) >= 2:
                    blocks.append(
                        {
                            "type": "diagram",
                            "spec": {
                                "kind": "block_diagram",
                                "title": pending_caption or "System Block Diagram",
                                "nodes": flow_nodes,
                            },
                            "caption": pending_caption
                            or f"{' -> '.join(n['label'] for n in flow_nodes)}",
                        }
                    )
                    pending_caption = ""
                    i += 2 if sub_s else 1
                    continue

            if _QUESTION_LINE_RE.match(s) or re.match(r"^#{1,3}\s+question\b", s, re.I):
                if pending_caption and diagram_specs:
                    d_spec = diagram_specs.pop(0)
                    blocks.append(
                        {
                            "type": "diagram",
                            "spec": d_spec,
                            "caption": str(d_spec.get("title") or pending_caption),
                        }
                    )
                    pending_caption = ""
                q_clean = _clean_inline(re.sub(r"^#{1,3}\s+", "", s))
                blocks.append({"type": "question", "level": 2, "text": q_clean})
                if re.search(r"\b(block\s+diagram|diagram|flowchart)\b", q_clean, re.I):
                    pending_caption = re.sub(
                        r"^(?:[ivx]+\.|[0-9]+\.|question\s+[ivx0-9]+[:.]?|q\d+[:.]?)\s*",
                        "",
                        q_clean,
                        flags=re.I,
                    )[:70]
            elif s.startswith("### "):
                blocks.append(
                    {"type": "heading", "level": 3, "text": _clean_inline(s[4:])}
                )
            elif s.startswith("## "):
                blocks.append(
                    {"type": "heading", "level": 2, "text": _clean_inline(s[3:])}
                )
            elif s.startswith("# "):
                blocks.append(
                    {"type": "heading", "level": 1, "text": _clean_inline(s[2:])}
                )
            elif s.startswith(("- ", "* ", "• ")):
                blocks.append({"type": "bullet", "text": s[2:].strip()})
            else:
                if _FORBIDDEN_PLACEHOLDER_RE.search(s):
                    unresolved_placeholders.extend(_FORBIDDEN_PLACEHOLDER_RE.findall(s))
                blocks.append({"type": "paragraph", "text": s})
            i += 1

        _flush_table()
        _flush_ascii()
        if in_code and code_buf:
            blocks.append(
                {"type": "code", "lang": code_lang, "text": "\n".join(code_buf)}
            )

    # Append any remaining explicit diagram/chart specs that were not placed inline
    for d_spec in diagram_specs:
        blocks.append(
            {
                "type": "diagram",
                "spec": d_spec,
                "caption": str(d_spec.get("title") or "Diagram"),
            }
        )
    for c_spec in chart_specs:
        blocks.append(
            {
                "type": "chart",
                "spec": c_spec,
                "caption": str(c_spec.get("title") or "Chart"),
            }
        )

    # Avoid duplicating the main title as the first heading if identical
    if (
        title
        and blocks
        and blocks[0].get("type") == "heading"
        and blocks[0]["text"].lower() == title.lower()
    ):
        blocks.pop(0)

    return {
        "title": title,
        "blocks": blocks,
        "unresolved_placeholders": unresolved_placeholders,
        "needs_diagram": bool(
            _DIAGRAM_REQUEST_RE.search(f"{source_instructions}\n{content}")
        ),
    }


def materialize_visuals(parsed: dict[str, Any], asset_dir: Path) -> dict[str, Any]:
    """Render every diagram and chart block inside *parsed* into verified PNG files under *asset_dir*."""
    blocks = list(parsed.get("blocks") or [])
    rendered_paths: list[Path] = []
    for idx, blk in enumerate(blocks, 1):
        btype = blk.get("type")
        if btype == "diagram" and isinstance(blk.get("spec"), dict):
            png = asset_dir / f"diagram_{idx}.png"
            render_diagram_png(blk["spec"], png)
            blk["image_path"] = str(png)
            rendered_paths.append(png)
        elif btype == "chart" and isinstance(blk.get("spec"), dict):
            png = asset_dir / f"chart_{idx}.png"
            render_chart_png(blk["spec"], png)
            blk["image_path"] = str(png)
            rendered_paths.append(png)
    parsed["rendered_visuals"] = [str(p) for p in rendered_paths]
    return parsed


def extract_source_questions(source_text: str) -> list[dict[str, str]]:
    """Extract numbered/labelled questions & sub-questions from assignment instructions."""
    questions: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    lines = [ln.strip() for ln in (source_text or "").splitlines() if ln.strip()]
    for idx, ln in enumerate(lines):
        m = _QUESTION_LINE_RE.match(ln)
        if not m:
            continue
        q_tok = (m.group(1) or m.group(2) or "").strip()
        # Uppercase Roman numerals like "I. Automation" or "VI. Assignment" are section headings, not questions,
        # unless the line itself asks an explicit question ending with '?'.
        if re.fullmatch(r"[IVX]{1,5}\.", q_tok) and "?" not in ln:
            continue
        q_norm = re.sub(r"[^a-z0-9]", "", q_tok.lower())
        if not q_norm or q_norm in seen_ids:
            continue
        # Join continuation line when wrapped across PDF lines
        full_q = ln
        if (
            idx + 1 < len(lines)
            and not _QUESTION_LINE_RE.match(lines[idx + 1])
            and not ln.endswith((".", "?", ":"))
        ):
            full_q = f"{ln} {lines[idx + 1]}"
        seen_ids.add(q_norm)
        questions.append({"token": q_tok, "norm": q_norm, "text": full_q})
    return questions


def inspect_generated_file(dest: Path, ext: str) -> dict[str, Any]:
    """Re-open *dest*, extract real structure/text/images/tables/charts, and inspect rendered PDF pixels."""
    info: dict[str, Any] = {
        "exists": dest.is_file() and dest.stat().st_size > 0,
        "text": "",
        "paragraphs": 0,
        "tables": 0,
        "images": 0,
        "charts": 0,
        "slides": 0,
        "pages": 0,
        "rendered_pages_ok": True,
        "issues": [],
    }
    if not info["exists"]:
        info["issues"].append("Generated file is missing or 0 bytes.")
        return info

    try:
        if ext == ".docx":
            from docx import Document

            doc = Document(str(dest))
            para_texts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            tbl_texts: list[str] = []
            for tbl in doc.tables:
                for row in tbl.rows:
                    tbl_texts.append(" | ".join(c.text.strip() for c in row.cells))
            info["paragraphs"] = len(para_texts)
            info["tables"] = len(doc.tables)
            info["images"] = len(doc.inline_shapes)
            for shp in doc.inline_shapes:
                try:
                    if int(shp.width) <= 0 or int(shp.height) <= 0:
                        info["issues"].append(
                            "Embedded DOCX diagram has zero dimensions."
                        )
                except Exception:
                    pass
            info["text"] = "\n".join([*para_texts, *tbl_texts])
            if info["paragraphs"] == 0 and info["tables"] == 0:
                info["issues"].append("DOCX has 0 paragraphs and 0 tables.")

        elif ext == ".pdf":
            import pymupdf as fitz

            with fitz.open(str(dest)) as pdf:
                info["pages"] = len(pdf)
                if len(pdf) < 1:
                    info["issues"].append("PDF has 0 pages.")
                    return info
                texts: list[str] = []
                img_count = 0
                tbl_count = 0
                for p_idx, page in enumerate(pdf, 1):
                    ptxt = (page.get_text("text") or "").strip()
                    texts.append(ptxt)
                    img_count += len(page.get_images(full=True))
                    try:
                        tbl_count += len(page.find_tables().tables)
                    except Exception:
                        pass
                    pix = page.get_pixmap(dpi=100)
                    im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    extrema = im.convert("L").getextrema()
                    if not ptxt and extrema[0] == extrema[1]:
                        info["rendered_pages_ok"] = False
                        info["issues"].append(
                            f"Rendered PDF page {p_idx} is completely blank."
                        )
                info["images"] = img_count
                info["tables"] = tbl_count
                info["text"] = "\n".join(texts)

        elif ext == ".pptx":
            from pptx import Presentation
            from pptx.enum.shapes import MSO_SHAPE_TYPE

            prs = Presentation(str(dest))
            info["slides"] = len(prs.slides)
            texts = []
            pics = 0
            tbls = 0
            for slide in prs.slides:
                for sh in slide.shapes:
                    if getattr(sh, "has_text_frame", False) and sh.text.strip():
                        texts.append(sh.text.strip())
                    if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
                        pics += 1
                    if getattr(sh, "has_table", False):
                        tbls += 1
                        for row in sh.table.rows:
                            texts.append(" | ".join(c.text.strip() for c in row.cells))
            info["images"] = pics
            info["tables"] = tbls
            info["text"] = "\n".join(texts)
            if info["slides"] < 1 or not texts:
                info["issues"].append("PPTX has 0 slides or no visible text.")

        elif ext == ".xlsx":
            from openpyxl import load_workbook

            wb = load_workbook(str(dest), data_only=False)
            ws = wb.active
            rows_txt: list[str] = []
            non_empty = 0
            formulas = 0
            for row in ws.iter_rows(values_only=True):
                vals = [str(v) if v is not None else "" for v in row]
                if any(v.strip() for v in vals):
                    non_empty += 1
                    rows_txt.append(" | ".join(vals))
                for v in row:
                    if isinstance(v, str) and v.startswith("="):
                        formulas += 1
            info["charts"] = sum(len(getattr(s, "_charts", [])) for s in wb.worksheets)
            info["tables"] = non_empty
            info["formulas"] = formulas
            info["text"] = "\n".join(rows_txt)
            wb.close()
            if non_empty < 1:
                info["issues"].append("XLSX has 0 non-empty rows.")
    except Exception as exc:
        info["issues"].append(f"Inspection error reading generated file: {exc}")
    return info


def audit_assignment_document(
    dest: Path,
    ext: str,
    *,
    source_instructions: str = "",
    prompt: str = "",
    parsed_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the Quality-Control gate on *dest*: checks placeholders, diagrams, question coverage, and rendered validity."""
    inspected = inspect_generated_file(dest, ext)
    issues = list(inspected.get("issues") or [])
    text = str(inspected.get("text") or "")
    low = text.lower()

    # 1. Check unresolved parser placeholders or leaked placeholders in saved file
    if parsed_spec and parsed_spec.get("unresolved_placeholders"):
        issues.append(
            f"Unresolved diagram/chart placeholders found: {', '.join(parsed_spec['unresolved_placeholders'][:4])}"
        )
    for m in _FORBIDDEN_PLACEHOLDER_RE.findall(text):
        issues.append(f"Forbidden placeholder left in saved document: {m}")
    if _BOX_ART_RE.search(text):
        issues.append(
            "Raw ASCII box-drawing characters found instead of a rendered diagram."
        )
    if re.search(r"\*\*[^*\n]{2,60}\*\*", text):
        issues.append(
            "Raw Markdown '**bold**' markers leaked into formatted document text."
        )

    # 2. Check diagram/chart requirements from prompt or source instructions
    combined_req = f"{source_instructions}\n{prompt}".strip()
    if ext in {".docx", ".pdf", ".pptx"} and _DIAGRAM_REQUEST_RE.search(combined_req):
        if int(inspected.get("images") or 0) < 1:
            issues.append(
                "Assignment requested a diagram/chart/flowchart, but 0 rendered images were embedded in the file."
            )

    # 3. Check question coverage against source instructions
    _roman_to_arabic = {
        "i.": "1",
        "ii.": "2",
        "iii.": "3",
        "iv.": "4",
        "v.": "5",
        "vi.": "6",
        "vii.": "7",
        "viii.": "8",
        "ix.": "9",
        "x.": "10",
    }
    src_questions = extract_source_questions(source_instructions)
    answered_tokens: list[str] = []
    missing_tokens: list[str] = []
    for q in src_questions:
        tok = q["token"]
        tok_low = tok.lower()
        # Verify question marker (Roman or equivalent Question N / QN) OR distinctive question keywords appear in the output
        q_words = [
            w
            for w in re.findall(r"[a-z]{4,}", q["text"].lower())
            if w
            not in {
                "about",
                "using",
                "which",
                "explain",
                "answer",
                "simple",
                "example",
                "between",
                "following",
                "words",
                "your",
                "with",
                "what",
                "when",
                "give",
            }
        ]
        alt_num = _roman_to_arabic.get(tok_low)
        has_tok = bool(
            tok_low
            and (
                re.search(rf"(?:^|\bquestion\s+|\bq|\s){re.escape(tok_low)}", low)
                or (
                    alt_num
                    and re.search(
                        rf"(?:^|\n|#+\s*)(?:question\s+|q)?{re.escape(alt_num)}[.):]\s",
                        low,
                    )
                )
            )
        )
        has_topic = (
            sum(1 for w in q_words if w in low) >= min(2, len(q_words))
            if q_words
            else True
        )
        if has_tok or has_topic:
            answered_tokens.append(tok)
        else:
            missing_tokens.append(tok)
    if missing_tokens:
        issues.append(
            f"Missing answers for source question(s): {', '.join(missing_tokens)}"
        )

    # 4. Check unfinished trailing line
    last_line = next(
        (ln.strip() for ln in reversed(text.splitlines()) if ln.strip()), ""
    )
    if last_line.endswith(":") and len(last_line) < 80:
        issues.append(
            f"Incomplete trailing heading/prompt without answer: '{last_line}'"
        )

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "questions_found": [q["token"] for q in src_questions],
        "questions_answered": answered_tokens,
        "images_count": int(inspected.get("images") or 0),
        "tables_count": int(inspected.get("tables") or 0),
        "charts_count": int(inspected.get("charts") or 0),
        "rendered_pages_ok": bool(inspected.get("rendered_pages_ok", True)),
        "summary": f"{inspected.get('paragraphs', 0)} paragraphs, {inspected.get('images', 0)} images, {inspected.get('tables', 0)} tables, {inspected.get('charts', 0)} charts",
    }
