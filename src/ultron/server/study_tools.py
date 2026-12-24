"""Homework, PDF/diagram reading, document generation, exam prep, and VS Code programming tools."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from ultron.core.paths import get_config_dir
from ultron.server import assistant_tools, task_context

logger = logging.getLogger(__name__)

_PROGRESS_FILE = get_config_dir() / "study_progress.json"
_ALLOWED_CODE_EXTS = {
    ".py",
    ".txt",
    ".md",
    ".json",
    ".csv",
    ".html",
    ".css",
    ".js",
    ".ts",
}
_SAFE_DOC_EXTS = {".docx", ".pdf", ".pptx", ".xlsx"}

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "study_read_pdf",
            "description": (
                "Read a local PDF (by name, path, or latest PDF in Downloads), extract page-numbered text and tables, "
                "and analyze embedded diagrams/images locally when needed."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "PDF filename, path, or 'latest'",
                    },
                    "folder": {
                        "type": "string",
                        "description": "Optional folder such as Downloads or Documents",
                    },
                    "max_pages": {
                        "type": "integer",
                        "description": "Maximum pages to extract (default 8)",
                    },
                    "analyze_diagrams": {
                        "type": "boolean",
                        "description": "Set true to inspect diagrams/images visually",
                    },
                    "question": {
                        "type": "string",
                        "description": "Optional specific question to check against the PDF",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "study_create_document",
            "description": (
                "Create a formatted Word (.docx), PDF (.pdf), PowerPoint (.pptx), or Excel (.xlsx) study/assignment document "
                "inside Documents, Desktop, or Downloads and verify it on disk."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "format": {
                        "type": "string",
                        "enum": ["docx", "pdf", "pptx", "xlsx"],
                    },
                    "name": {"type": "string", "description": "Output filename"},
                    "title": {"type": "string", "description": "Document title"},
                    "content": {
                        "type": "string",
                        "description": "Markdown/plain text body (headings, bullets, paragraphs)",
                    },
                    "sections": {
                        "type": "array",
                        "description": "Optional structured sections [{heading, body, bullets, rows, code, diagram, chart}]",
                        "items": {"type": "object"},
                    },
                    "diagrams": {
                        "type": "array",
                        "description": "Optional visual diagrams [{kind: 'block_diagram'|'flowchart'|'network'|'architecture', title, nodes, edges, caption}]",
                        "items": {"type": "object"},
                    },
                    "charts": {
                        "type": "array",
                        "description": "Optional data charts [{type: 'bar'|'line'|'pie', title, labels, values}]",
                        "items": {"type": "object"},
                    },
                    "student_details": {
                        "type": "object",
                        "description": "Optional student metadata (only when provided/requested)",
                    },
                    "references": {
                        "type": "array",
                        "description": "Optional reference citations",
                        "items": {"type": "string"},
                    },
                    "folder": {
                        "type": "string",
                        "description": "Documents (default), Desktop, or Downloads",
                    },
                    "open_after": {"type": "boolean"},
                },
                "required": ["name", "title", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "study_code_project",
            "description": (
                "Create, update, or RUN an existing Python/code file inside Documents/UltronProjects (or user folders), "
                "optionally open it in VS Code, execute Python cleanly with run_program=true (omit 'code' to run an existing script), "
                "and capture stdout/stderr output and tracebacks."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Code filename such as student_marks.py",
                    },
                    "code": {"type": "string", "description": "Source code to write"},
                    "folder": {
                        "type": "string",
                        "description": "Folder inside Documents/Desktop/Downloads (default UltronProjects)",
                    },
                    "open_vscode": {"type": "boolean"},
                    "run_program": {"type": "boolean"},
                    "stdin_input": {
                        "type": "string",
                        "description": "Optional stdin lines when running the script",
                    },
                },
                "required": ["name", "title", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "study_exam_prep",
            "description": "Log or retrieve study topic progress and exam-prep status locally.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "update"]},
                    "topic": {"type": "string"},
                    "status": {
                        "type": "string",
                        "description": "e.g. studying, revised, mastered",
                    },
                    "notes": {"type": "string"},
                    "score_pct": {"type": "integer"},
                },
            },
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}


def _safe_roots() -> list[Path]:
    roots = list(assistant_tools._roots(""))
    repo_root = Path(__file__).resolve().parents[3]
    if repo_root.is_dir() and repo_root not in roots:
        roots.append(repo_root)
    return roots


def _is_safe_path(path: Path) -> bool:
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        return False
    if assistant_tools._SECRET_FILE.search(resolved.name):
        return False
    return any(
        resolved.is_relative_to(r.resolve()) or resolved == r.resolve()
        for r in _safe_roots()
    )


def _resolve_pdf(target: str, folder: str, conv_id: str) -> Path | None:
    raw = (target or "").strip().strip('"')
    if raw and raw.lower() not in {"latest", "newest", "recent", "this pdf", "this"}:
        cand = Path(raw).expanduser()
        if cand.is_file() and cand.suffix.lower() == ".pdf" and _is_safe_path(cand):
            return cand.resolve()
        hits = assistant_tools.find_files(
            name=raw.removesuffix(".pdf"), kind="pdf", folder=folder
        )
        if hits:
            return hits[0]
        return None

    # Check Downloads / user folders for latest PDF, then active context
    hits = assistant_tools.find_files(name="", kind="pdf", folder=folder or "Downloads")
    if not hits and not folder:
        hits = assistant_tools.find_files(name="", kind="pdf", folder="")
    if hits:
        return hits[0]
    ctx_pdf = str(task_context.get_context(conv_id).get("last_pdf") or "").strip()
    if ctx_pdf and Path(ctx_pdf).is_file() and _is_safe_path(Path(ctx_pdf)):
        return Path(ctx_pdf).resolve()
    return None


def _read_pdf_structured(
    pdf_path: Path,
    *,
    max_pages: int = 8,
    analyze_diagrams: bool = False,
    question: str = "",
) -> dict[str, Any]:
    """Extract page-numbered text, tables, and optional visual diagram analysis from a local PDF."""
    import pymupdf as fitz

    pages_out: list[dict[str, Any]] = []
    diagram_notes: list[dict[str, Any]] = []
    with fitz.open(str(pdf_path)) as doc:
        total_pages = len(doc)
        limit = max(1, min(int(max_pages or 8), 20))
        for idx in range(min(total_pages, limit)):
            page = doc[idx]
            page_num = idx + 1
            text = (page.get_text("text") or "").strip()
            if assistant_tools.looks_secret(text):
                return {
                    "file": pdf_path.name,
                    "error": f"{pdf_path.name} appears to contain sensitive secrets.",
                }

            tables_md: list[str] = []
            try:
                tf = page.find_tables()
                for tbl in getattr(tf, "tables", [])[:3]:
                    rows = tbl.extract() or []
                    if rows:
                        lines = [
                            " | ".join(
                                str(c or "").replace("\n", " ").strip() for c in row
                            )
                            for row in rows[:12]
                        ]
                        tables_md.append("\n".join(lines))
            except Exception:
                pass

            has_images = bool(page.get_images(full=False))
            need_vision = analyze_diagrams or (
                len(text) < 40 and (has_images or len(page.get_drawings()) > 3)
            )
            if need_vision and len(diagram_notes) < 2:
                try:
                    from ultron.server import vision_control

                    if vision_control.is_vision_enabled():
                        with tempfile.TemporaryDirectory(prefix="ultron_pdfimg_") as td:
                            png = Path(td) / f"page_{page_num}.png"
                            pix = page.get_pixmap(dpi=140)
                            pix.save(str(png))
                            q = (
                                question
                                or f"Explain any diagram, chart, figure, or key information shown on page {page_num}."
                            )
                            vis = vision_control.describe_image_file(png, q)
                            if vis:
                                diagram_notes.append(
                                    {"page": page_num, "visual_summary": vis[:700]}
                                )
                except Exception as exc:
                    logger.debug(
                        "PDF page %d visual inspection skipped: %s", page_num, exc
                    )

            pages_out.append(
                {
                    "page": page_num,
                    "has_images": has_images,
                    "text": text[:1600],
                    **({"tables": tables_md} if tables_md else {}),
                }
            )
    return {
        "file": pdf_path.name,
        "path": str(pdf_path),
        "total_pages": total_pages,
        "pages_read": len(pages_out),
        "pages": pages_out,
        **({"diagram_analysis": diagram_notes} if diagram_notes else {}),
    }


def _output_path(
    name: str, ext: str, folder: str, *, code_subdir: bool = False
) -> tuple[Path | None, str | None]:
    clean_name = re.sub(r'[<>:"/\\|?*]', "", Path(str(name or "").strip()).name)
    if not clean_name:
        return None, "Please provide a valid filename."
    if assistant_tools._SECRET_FILE.search(clean_name):
        return None, f"Blocked: cannot write protected/secret filename '{clean_name}'."
    if not Path(clean_name).suffix:
        clean_name = f"{clean_name}{ext}"
    raw_folder = str(folder or "").strip().replace("\\", "/").strip("/")
    sub_rel = ""
    if "/" in raw_folder:
        top, sub_rel = raw_folder.split("/", 1)
    else:
        top = raw_folder
    roots = assistant_tools._roots(top or "Documents")
    if not roots:
        return None, "Could not find a valid Documents/Desktop/Downloads folder."
    if sub_rel and not re.search(r"(^|/)\.\.(/|$)", sub_rel):
        base = (roots[0] / sub_rel).resolve()
        if not base.is_relative_to(roots[0].resolve()):
            return None, "Blocked: invalid folder path."
    elif code_subdir and not top:
        base = roots[0] / "UltronProjects"
    else:
        base = roots[0]
    base.mkdir(parents=True, exist_ok=True)
    dest = (base / clean_name).resolve()
    if not dest.is_relative_to(base.resolve()):
        return None, "Blocked: invalid destination path."
    return dest, None


def _add_inline_runs(para: Any, text: str) -> None:
    """Render **bold**, *italic*, and `code` spans cleanly into native Word runs without raw markdown."""
    from docx.shared import Pt, RGBColor

    tokens = re.split(r"(\*\*[^*]+\*\*|\*[^*\n]+\*|`[^`]+`)", text or "")
    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            run = para.add_run(tok[2:-2])
            run.bold = True
        elif tok.startswith("*") and tok.endswith("*") and len(tok) > 2:
            run = para.add_run(tok[1:-1])
            run.italic = True
        elif tok.startswith("`") and tok.endswith("`") and len(tok) > 2:
            run = para.add_run(tok[1:-1])
            run.font.name = "Consolas"
            run.font.size = Pt(9.5)
            run.font.color.rgb = RGBColor(30, 41, 59)
        else:
            para.add_run(tok)


def _set_cell_shading(cell: Any, fill_hex: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill_hex)
    tcPr.append(shd)


def _add_page_number_footer(section: Any) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r1 = p.add_run("Page ")
    r1.font.size = Pt(9)
    r1.font.color.rgb = RGBColor(100, 116, 139)
    fld1 = OxmlElement("w:fldSimple")
    fld1.set(qn("w:instr"), "PAGE")
    p._p.append(fld1)
    r2 = p.add_run(" of ")
    r2.font.size = Pt(9)
    r2.font.color.rgb = RGBColor(100, 116, 139)
    fld2 = OxmlElement("w:fldSimple")
    fld2.set(qn("w:instr"), "NUMPAGES")
    p._p.append(fld2)


def _write_docx(
    dest: Path,
    title: str,
    content: str,
    sections: list[dict[str, Any]],
    *,
    parsed: dict[str, Any] | None = None,
    student_details: dict[str, Any] | None = None,
    references: list[str] | None = None,
) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt, RGBColor

    from ultron.server import assignment_engine

    doc = Document()
    for sec_page in doc.sections:
        sec_page.top_margin = Inches(0.8)
        sec_page.bottom_margin = Inches(0.8)
        sec_page.left_margin = Inches(0.85)
        sec_page.right_margin = Inches(0.85)
        _add_page_number_footer(sec_page)

    normal_st = doc.styles["Normal"]
    normal_st.font.name = "Segoe UI"
    normal_st.font.size = Pt(10.5)
    normal_st.font.color.rgb = RGBColor(30, 41, 59)
    normal_st.paragraph_format.line_spacing = 1.15
    normal_st.paragraph_format.space_after = Pt(5)

    if title:
        p_t = doc.add_paragraph()
        p_t.paragraph_format.space_after = Pt(6)
        p_t.paragraph_format.keep_with_next = True
        r_t = p_t.add_run(title)
        r_t.bold = True
        r_t.font.name = "Segoe UI"
        r_t.font.size = Pt(20)
        r_t.font.color.rgb = RGBColor(30, 58, 138)

    if isinstance(student_details, dict) and any(
        str(v or "").strip() for v in student_details.values()
    ):
        meta_tbl = doc.add_table(rows=0, cols=2)
        meta_tbl.style = "Table Grid"
        for k, v in student_details.items():
            if str(v or "").strip():
                row_c = meta_tbl.add_row().cells
                row_c[0].text = str(k).replace("_", " ").title()
                row_c[1].text = str(v).strip()
                _set_cell_shading(row_c[0], "F1F5F9")
        doc.add_paragraph()

    with tempfile.TemporaryDirectory(prefix="ultron_docx_vis_") as tmp_dir:
        spec = parsed or assignment_engine.parse_assignment_blocks(
            title, content, sections
        )
        assignment_engine.materialize_visuals(spec, Path(tmp_dir))
        for blk in spec.get("blocks") or []:
            btype = blk.get("type")
            if btype == "heading":
                lvl = max(1, min(3, int(blk.get("level") or 1)))
                h = doc.add_heading("", level=lvl)
                h.paragraph_format.keep_with_next = True
                h.paragraph_format.space_before = Pt(10 if lvl == 1 else 7)
                h.paragraph_format.space_after = Pt(4)
                rh = h.add_run(str(blk.get("text") or ""))
                rh.font.name = "Segoe UI"
                rh.bold = True
                rh.font.size = Pt(14 if lvl == 1 else (12 if lvl == 2 else 11))
                rh.font.color.rgb = (
                    RGBColor(30, 58, 138) if lvl == 1 else RGBColor(15, 23, 42)
                )
            elif btype == "question":
                pq = doc.add_paragraph()
                pq.paragraph_format.space_before = Pt(9)
                pq.paragraph_format.space_after = Pt(3)
                pq.paragraph_format.keep_with_next = True
                rq = pq.add_run(str(blk.get("text") or ""))
                rq.bold = True
                rq.font.name = "Segoe UI"
                rq.font.size = Pt(11)
                rq.font.color.rgb = RGBColor(15, 23, 42)
            elif btype == "bullet":
                pb = doc.add_paragraph(style="List Bullet")
                pb.paragraph_format.space_after = Pt(3)
                _add_inline_runs(pb, str(blk.get("text") or ""))
            elif btype == "code":
                ctbl = doc.add_table(rows=1, cols=1)
                ctbl.style = "Table Grid"
                cell = ctbl.cell(0, 0)
                _set_cell_shading(cell, "F1F5F9")
                cp = cell.paragraphs[0]
                cp.paragraph_format.space_after = Pt(2)
                cr = cp.add_run(str(blk.get("text") or ""))
                cr.font.name = "Consolas"
                cr.font.size = Pt(9.2)
                cr.font.color.rgb = RGBColor(15, 23, 42)
                doc.add_paragraph()
            elif btype == "table":
                rows = blk.get("rows") or []
                if rows and isinstance(rows[0], list):
                    ncols = max(len(r) for r in rows)
                    tbl = doc.add_table(rows=len(rows), cols=ncols)
                    tbl.style = "Table Grid"
                    for r_i, row in enumerate(rows):
                        for c_i in range(ncols):
                            cell = tbl.cell(r_i, c_i)
                            val = str(row[c_i]) if c_i < len(row) else ""
                            cell.text = ""
                            cp = cell.paragraphs[0]
                            cp.paragraph_format.space_after = Pt(2)
                            run_c = cp.add_run(val)
                            run_c.font.name = "Segoe UI"
                            run_c.font.size = Pt(9.5)
                            if r_i == 0:
                                run_c.bold = True
                                run_c.font.color.rgb = RGBColor(255, 255, 255)
                                _set_cell_shading(cell, "1E3A8A")
                            elif r_i % 2 == 1:
                                _set_cell_shading(cell, "F8FAFC")
                    doc.add_paragraph()
            elif (
                btype in {"diagram", "chart"}
                and blk.get("image_path")
                and Path(blk["image_path"]).is_file()
            ):
                p_img = doc.add_paragraph()
                p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_img.paragraph_format.space_before = Pt(6)
                p_img.paragraph_format.space_after = Pt(2)
                p_img.paragraph_format.keep_with_next = True
                p_img.add_run().add_picture(str(blk["image_path"]), width=Inches(6.2))
                cap_txt = str(blk.get("caption") or "").strip()
                if cap_txt:
                    p_cap = doc.add_paragraph()
                    p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    p_cap.paragraph_format.space_after = Pt(8)
                    rc = p_cap.add_run(cap_txt)
                    rc.italic = True
                    rc.font.size = Pt(9.5)
                    rc.font.color.rgb = RGBColor(71, 85, 105)
            else:
                pp = doc.add_paragraph()
                pp.paragraph_format.space_after = Pt(5)
                _add_inline_runs(pp, str(blk.get("text") or ""))

        if references:
            h_ref = doc.add_heading("References", level=1)
            h_ref.paragraph_format.keep_with_next = True
            for ref in references:
                if str(ref or "").strip():
                    doc.add_paragraph(str(ref).strip(), style="List Bullet")

    doc.save(str(dest))


def _pdf_inline_markup(text: str) -> str:
    from html import escape

    tokens = re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text or "")
    out: list[str] = []
    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            out.append(f"<b>{escape(tok[2:-2])}</b>")
        elif tok.startswith("`") and tok.endswith("`") and len(tok) > 2:
            out.append(f"<font name='Courier'>{escape(tok[1:-1])}</font>")
        else:
            out.append(escape(tok))
    return "".join(out)


def _write_pdf(
    dest: Path,
    title: str,
    content: str,
    sections: list[dict[str, Any]],
    *,
    parsed: dict[str, Any] | None = None,
    student_details: dict[str, Any] | None = None,
    references: list[str] | None = None,
) -> None:
    from html import escape

    from PIL import Image as PILImage
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import Image as RLImage
    from reportlab.platypus import (
        Paragraph,
        Preformatted,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    from ultron.server import assignment_engine

    styles = getSampleStyleSheet()
    st_title = ParagraphStyle(
        "U_Title",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=19,
        leading=24,
        textColor=colors.HexColor("#1E3A8A"),
        spaceAfter=10,
        alignment=0,
    )
    st_h1 = ParagraphStyle(
        "U_H1",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=13.5,
        leading=18,
        textColor=colors.HexColor("#1E3A8A"),
        spaceBefore=10,
        spaceAfter=4,
        keepWithNext=True,
    )
    st_h2 = ParagraphStyle(
        "U_H2",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11.5,
        leading=15,
        textColor=colors.HexColor("#0F172A"),
        spaceBefore=8,
        spaceAfter=3,
        keepWithNext=True,
    )
    st_q = ParagraphStyle(
        "U_Q",
        parent=styles["BodyText"],
        fontName="Helvetica-Bold",
        fontSize=10.5,
        leading=14.5,
        textColor=colors.HexColor("#0F172A"),
        spaceBefore=8,
        spaceAfter=3,
        keepWithNext=True,
    )
    st_body = ParagraphStyle(
        "U_Body",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=10,
        leading=14.5,
        textColor=colors.HexColor("#1E293B"),
        spaceAfter=5,
    )
    st_cap = ParagraphStyle(
        "U_Cap",
        parent=styles["BodyText"],
        fontName="Helvetica-Oblique",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#475569"),
        alignment=1,
        spaceAfter=8,
    )
    st_code = ParagraphStyle(
        "U_Code",
        parent=styles["Code"],
        fontName="Courier",
        fontSize=8.6,
        leading=11.5,
        textColor=colors.HexColor("#0F172A"),
        backColor=colors.HexColor("#F1F5F9"),
        leftIndent=6,
        rightIndent=6,
        spaceBefore=4,
        spaceAfter=6,
    )

    story: list[Any] = []
    if title:
        story.append(Paragraph(escape(title), st_title))
    if isinstance(student_details, dict) and any(
        str(v or "").strip() for v in student_details.values()
    ):
        m_rows = [
            [str(k).replace("_", " ").title(), str(v).strip()]
            for k, v in student_details.items()
            if str(v or "").strip()
        ]
        mt = Table(m_rows, colWidths=[1.8 * inch, 4.9 * inch])
        mt.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F1F5F9")),
                    ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 9.5),
                    ("PADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.extend([mt, Spacer(1, 8)])

    with tempfile.TemporaryDirectory(prefix="ultron_pdf_vis_") as tmp_dir:
        spec = parsed or assignment_engine.parse_assignment_blocks(
            title, content, sections
        )
        assignment_engine.materialize_visuals(spec, Path(tmp_dir))
        for blk in spec.get("blocks") or []:
            btype = blk.get("type")
            if btype == "heading":
                story.append(
                    Paragraph(
                        escape(str(blk.get("text") or "")),
                        st_h1 if int(blk.get("level") or 1) == 1 else st_h2,
                    )
                )
            elif btype == "question":
                story.append(Paragraph(escape(str(blk.get("text") or "")), st_q))
            elif btype == "bullet":
                story.append(
                    Paragraph(
                        f"&bull; {_pdf_inline_markup(str(blk.get('text') or ''))}",
                        st_body,
                    )
                )
            elif btype == "code":
                story.append(Preformatted(str(blk.get("text") or ""), st_code))
            elif btype == "table":
                rows = blk.get("rows") or []
                if rows and isinstance(rows[0], list):
                    ncols = max(len(r) for r in rows)
                    norm_rows = [
                        [
                            Paragraph(escape(str(r[c]) if c < len(r) else ""), st_body)
                            for c in range(ncols)
                        ]
                        for r in rows
                    ]
                    col_w = (6.7 * inch) / max(ncols, 1)
                    tbl = Table(norm_rows, colWidths=[col_w] * ncols, repeatRows=1)
                    tbl.setStyle(
                        TableStyle(
                            [
                                (
                                    "GRID",
                                    (0, 0),
                                    (-1, -1),
                                    0.5,
                                    colors.HexColor("#CBD5E1"),
                                ),
                                (
                                    "BACKGROUND",
                                    (0, 0),
                                    (-1, 0),
                                    colors.HexColor("#1E3A8A"),
                                ),
                                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                                (
                                    "ROWBACKGROUNDS",
                                    (0, 1),
                                    (-1, -1),
                                    [colors.white, colors.HexColor("#F8FAFC")],
                                ),
                                ("PADDING", (0, 0), (-1, -1), 5),
                            ]
                        )
                    )
                    story.extend([tbl, Spacer(1, 8)])
            elif (
                btype in {"diagram", "chart"}
                and blk.get("image_path")
                and Path(blk["image_path"]).is_file()
            ):
                with PILImage.open(blk["image_path"]) as im_sz:
                    iw, ih = im_sz.size
                draw_w = 6.3 * inch
                draw_h = draw_w * (ih / max(iw, 1))
                if draw_h > 4.2 * inch:
                    draw_h = 4.2 * inch
                    draw_w = draw_h * (iw / max(ih, 1))
                rl_img = RLImage(str(blk["image_path"]), width=draw_w, height=draw_h)
                rl_img.hAlign = "CENTER"
                story.append(Spacer(1, 4))
                story.append(rl_img)
                cap_txt = str(blk.get("caption") or "").strip()
                if cap_txt:
                    story.append(Paragraph(escape(cap_txt), st_cap))
            else:
                story.append(
                    Paragraph(_pdf_inline_markup(str(blk.get("text") or "")), st_body)
                )

        if references:
            story.append(Paragraph("References", st_h1))
            for ref in references:
                if str(ref or "").strip():
                    story.append(
                        Paragraph(f"&bull; {escape(str(ref).strip())}", st_body)
                    )

        if not story:
            story.append(Paragraph(escape(title or "Document"), st_body))

        def _draw_page_num(canvas: Any, doc_obj: Any) -> None:
            canvas.saveState()
            canvas.setFont("Helvetica", 8.5)
            canvas.setFillColor(colors.HexColor("#64748B"))
            canvas.drawRightString(
                letter[0] - 0.75 * inch, 0.45 * inch, f"Page {doc_obj.page}"
            )
            canvas.restoreState()

        SimpleDocTemplate(
            str(dest),
            pagesize=letter,
            leftMargin=0.75 * inch,
            rightMargin=0.75 * inch,
            topMargin=0.75 * inch,
            bottomMargin=0.75 * inch,
        ).build(story, onFirstPage=_draw_page_num, onLaterPages=_draw_page_num)


def _parse_pptx_sections(title: str, content: str) -> list[dict[str, Any]]:
    """Split markdown/plain slide text cleanly into multi-slide sections when *sections* is omitted."""
    blocks: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for raw_line in (content or "").splitlines():
        s = raw_line.strip()
        if not s:
            continue
        m_hdr = re.match(r"^(?:#{1,3}\s+|slide\s+\d+\s*[:.-]\s*)(.+)$", s, re.I)
        if m_hdr:
            if cur is not None:
                blocks.append(cur)
            cur = {"heading": m_hdr.group(1).strip(), "bullets": []}
        else:
            if cur is None:
                cur = {"heading": title or "Overview", "bullets": []}
            clean = re.sub(r"^[-*•]\s*", "", s)
            clean = re.sub(r"\*\*(.+?)\*\*", r"\1", clean)
            cur["bullets"].append(clean)
    if cur is not None:
        blocks.append(cur)
    filtered = [
        b
        for b in blocks
        if b.get("bullets") or b["heading"].lower() != (title or "").lower()
    ]
    return (
        filtered
        or blocks
        or [{"heading": title or "Overview", "bullets": ["Key points overview."]}]
    )


def _write_pptx(
    dest: Path,
    title: str,
    content: str,
    sections: list[dict[str, Any]],
    *,
    parsed: dict[str, Any] | None = None,
) -> None:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    from ultron.server import assignment_engine

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    # Styled Title Slide
    s0 = prs.slides.add_slide(prs.slide_layouts[6])
    bg0 = s0.background.fill
    bg0.solid()
    bg0.fore_color.rgb = RGBColor(15, 23, 42)
    bar = s0.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(2.4), Inches(1.4), Inches(0.1)
    )
    bar.fill.solid()
    bar.fill.fore_color.rgb = RGBColor(56, 189, 248)
    bar.line.fill.background()
    tb0 = s0.shapes.add_textbox(Inches(0.8), Inches(2.7), Inches(11.6), Inches(2.2))
    p0 = tb0.text_frame.paragraphs[0]
    p0.text = title or "Presentation"
    p0.font.size = Pt(40)
    p0.font.bold = True
    p0.font.color.rgb = RGBColor(255, 255, 255)

    items = sections or _parse_pptx_sections(title, content)
    with tempfile.TemporaryDirectory(prefix="ultron_pptx_vis_") as tmp_dir:
        tmp = Path(tmp_dir)
        for sec in items:
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            top_bar = slide.shapes.add_shape(
                MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(13.333), Inches(1.05)
            )
            top_bar.fill.solid()
            top_bar.fill.fore_color.rgb = RGBColor(30, 58, 138)
            top_bar.line.fill.background()
            tb_h = slide.shapes.add_textbox(
                Inches(0.65), Inches(0.22), Inches(12.0), Inches(0.65)
            )
            ph = tb_h.text_frame.paragraphs[0]
            ph.text = str(sec.get("heading") or title or "Slide")
            ph.font.size = Pt(26)
            ph.font.bold = True
            ph.font.color.rgb = RGBColor(255, 255, 255)

            has_vis = isinstance(sec.get("diagram"), dict) or isinstance(
                sec.get("chart"), dict
            )
            body_w = Inches(6.2) if has_vis else Inches(11.8)
            tb_b = slide.shapes.add_textbox(
                Inches(0.75), Inches(1.35), body_w, Inches(5.6)
            )
            tf = tb_b.text_frame
            tf.word_wrap = True
            lines = [
                re.sub(r"\*\*(.+?)\*\*", r"\1", str(x))
                for x in (sec.get("bullets") or [])
            ]
            if sec.get("body"):
                lines.insert(0, re.sub(r"\*\*(.+?)\*\*", r"\1", str(sec["body"])))
            for idx_l, line in enumerate(lines[:10]):
                p = tf.paragraphs[0] if idx_l == 0 else tf.add_paragraph()
                p.text = f"• {line}" if not line.startswith("•") else line
                p.font.size = Pt(17)
                p.font.color.rgb = RGBColor(30, 41, 59)
                p.space_after = Pt(8)

            if isinstance(sec.get("diagram"), dict):
                dpng = assignment_engine.render_diagram_png(
                    sec["diagram"], tmp / f"slide_d_{len(prs.slides)}.png"
                )
                slide.shapes.add_picture(
                    str(dpng), Inches(7.1), Inches(1.5), width=Inches(5.7)
                )
            elif isinstance(sec.get("chart"), dict):
                cpng = assignment_engine.render_chart_png(
                    sec["chart"], tmp / f"slide_c_{len(prs.slides)}.png"
                )
                slide.shapes.add_picture(
                    str(cpng), Inches(7.1), Inches(1.5), width=Inches(5.7)
                )

        # Also add visual slides for any inline diagrams/charts detected from raw content (when sections weren't explicit)
        if parsed and not items:
            pass
        elif parsed and not sections:
            vis_blocks = [
                b
                for b in (parsed.get("blocks") or [])
                if b.get("type") in {"diagram", "chart"}
            ]
            for v_i, vb in enumerate(vis_blocks, 1):
                spec_v = vb.get("spec")
                if not isinstance(spec_v, dict):
                    continue
                vpng = (
                    assignment_engine.render_diagram_png(
                        spec_v, tmp / f"extra_d_{v_i}.png"
                    )
                    if vb["type"] == "diagram"
                    else assignment_engine.render_chart_png(
                        spec_v, tmp / f"extra_c_{v_i}.png"
                    )
                )
                vslide = prs.slides.add_slide(prs.slide_layouts[6])
                top_bar = vslide.shapes.add_shape(
                    MSO_SHAPE.RECTANGLE,
                    Inches(0),
                    Inches(0),
                    Inches(13.333),
                    Inches(1.05),
                )
                top_bar.fill.solid()
                top_bar.fill.fore_color.rgb = RGBColor(30, 58, 138)
                top_bar.line.fill.background()
                tbh = vslide.shapes.add_textbox(
                    Inches(0.65), Inches(0.22), Inches(12.0), Inches(0.65)
                )
                ph2 = tbh.text_frame.paragraphs[0]
                ph2.text = str(vb.get("caption") or "Visual Diagram")
                ph2.font.size = Pt(24)
                ph2.font.bold = True
                ph2.font.color.rgb = RGBColor(255, 255, 255)
                vslide.shapes.add_picture(
                    str(vpng), Inches(1.1), Inches(1.45), width=Inches(11.1)
                )

    prs.save(str(dest))


def _verify_generated_document(dest: Path, ext: str) -> tuple[bool, str]:
    """Read back generated document on disk to confirm real non-empty structure."""
    if not dest.is_file() or dest.stat().st_size == 0:
        return False, "file missing or empty"
    try:
        if ext == ".pptx":
            from pptx import Presentation

            prs = Presentation(str(dest))
            n_slides = len(prs.slides)
            if n_slides < 1:
                return False, "0 slides written"
            texts = [
                sh.text.strip()
                for s in prs.slides
                for sh in s.shapes
                if getattr(sh, "has_text_frame", False) and sh.text.strip()
            ]
            return bool(texts), f"{n_slides} slides"
        if ext == ".docx":
            from docx import Document

            doc = Document(str(dest))
            non_empty = sum(1 for p in doc.paragraphs if p.text.strip())
            if non_empty == 0 and not doc.tables:
                return False, "no paragraphs or tables written"
            return True, f"{non_empty} paragraphs"
        if ext == ".xlsx":
            from openpyxl import load_workbook

            wb = load_workbook(str(dest), read_only=True)
            ws = wb.active
            n_rows = sum(1 for _ in ws.iter_rows(values_only=True))
            wb.close()
            if n_rows < 1:
                return False, "0 worksheet rows"
            return True, f"{n_rows} rows"
        if ext == ".pdf":
            import pymupdf as fitz

            with fitz.open(str(dest)) as doc:
                if len(doc) < 1:
                    return False, "0 pages written"
                return True, f"{len(doc)} pages"
    except Exception as exc:
        return False, str(exc)
    return True, "verified"


def _coerce_excel_cell(val: Any) -> Any:
    if isinstance(val, (int, float)):
        return val
    s = str(val if val is not None else "").strip()
    if s.startswith("="):
        return s
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return re.sub(r"\*\*(.+?)\*\*", r"\1", s)


def _write_xlsx(
    dest: Path,
    title: str,
    content: str,
    sections: list[dict[str, Any]],
    *,
    charts: list[dict[str, Any]] | None = None,
) -> None:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[:\\/?*\[\]]", "", (title or "Sheet1"))[:30] or "Sheet1"

    raw_rows: list[list[Any]] = []
    for sec in sections:
        for row in sec.get("rows") or []:
            raw_rows.append(list(row) if isinstance(row, (list, tuple)) else [str(row)])
    if not raw_rows:
        raw_lines = content.replace("\\r\\n", "\n").replace("\\n", "\n").splitlines()
        for ln in raw_lines:
            s = ln.strip()
            if not s or re.fullmatch(r"[\|\s:-]+", s):
                continue
            parts = (
                [c.strip() for c in s.strip("|").split("|")]
                if "|" in s
                else [c.strip() for c in s.split(",")]
            )
            if any(parts):
                raw_rows.append(parts)
    if not raw_rows:
        raw_rows.append([title or "Data"])

    max_cols = max(len(r) for r in raw_rows)
    start_row = 1
    if title and max_cols >= 1:
        ws.append([title] + [""] * (max_cols - 1))
        if max_cols > 1:
            ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max_cols)
        tcell = ws.cell(row=1, column=1)
        tcell.font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
        tcell.fill = PatternFill("solid", fgColor="1E3A8A")
        tcell.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[1].height = 26
        start_row = 2

    thin = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )
    for idx_r, row in enumerate(raw_rows):
        coerced = [_coerce_excel_cell(v) for v in row]
        ws.append(coerced)
        r_num = start_row + idx_r
        is_hdr = idx_r == 0 and len(raw_rows) > 1
        for c_i in range(1, len(coerced) + 1):
            cell = ws.cell(row=r_num, column=c_i)
            cell.border = thin
            if is_hdr:
                cell.font = Font(name="Calibri", size=11, bold=True, color="0F172A")
                cell.fill = PatternFill("solid", fgColor="DBEAFE")
            else:
                cell.font = Font(name="Calibri", size=10.5, color="1E293B")

    # Auto-fit columns cleanly
    for col_idx in range(1, max_cols + 1):
        col_ltr = get_column_letter(col_idx)
        max_len = max(
            (
                len(str(ws.cell(row=r, column=col_idx).value or ""))
                for r in range(1, ws.max_row + 1)
            ),
            default=10,
        )
        ws.column_dimensions[col_ltr].width = min(42, max(12, max_len + 4))

    # Add native Excel chart when numeric columns exist & multiple data rows exist
    data_start = start_row + 1
    data_end = ws.max_row
    numeric_cols = [
        c_i
        for c_i in range(2, max_cols + 1)
        if data_end >= data_start + 1
        and any(
            isinstance(ws.cell(row=r, column=c_i).value, (int, float))
            or str(ws.cell(row=r, column=c_i).value or "").startswith("=")
            for r in range(data_start, data_end + 1)
        )
    ]
    if numeric_cols or charts:
        use_line = bool(charts and str(charts[0].get("type") or "").lower() == "line")
        ch = LineChart() if use_line else BarChart()
        ch.title = str((charts[0].get("title") if charts else "") or title or "Chart")
        ch.style = 10
        cats = Reference(ws, min_col=1, min_row=data_start, max_row=data_end)
        for nc in numeric_cols[:4] or [2]:
            vals = Reference(ws, min_col=nc, min_row=start_row, max_row=data_end)
            ch.add_data(vals, titles_from_data=True)
        ch.set_categories(cats)
        ws.add_chart(ch, f"{get_column_letter(max_cols + 2)}{start_row}")

    wb.save(str(dest))


def _load_progress() -> dict[str, Any]:
    if not _PROGRESS_FILE.is_file():
        return {"topics": {}}
    try:
        return json.loads(_PROGRESS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"topics": {}}


def _save_progress(data: dict[str, Any]) -> None:
    _PROGRESS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _PROGRESS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def run(name: str, args: dict[str, Any], said: str = "") -> Any:
    conv_id = str(args.get("conv_id") or "voice")

    if name == "study_read_pdf":
        target = str(args.get("target") or "").strip()
        folder = str(args.get("folder") or "").strip()
        pdf_path = _resolve_pdf(target, folder, conv_id)
        if pdf_path is None:
            return f"I couldn't find a matching PDF in {folder or 'Downloads/Documents/Desktop'}."
        data = _read_pdf_structured(
            pdf_path,
            max_pages=int(args.get("max_pages") or 8),
            analyze_diagrams=bool(
                args.get("analyze_diagrams")
                or re.search(
                    r"\b(diagram|image|figure|chart|picture|graph)\b", said, re.I
                )
            ),
            question=str(args.get("question") or said or "").strip(),
        )
        task_context.record_open_file(conv_id, str(pdf_path))
        task_context.update_context(
            conv_id,
            last_pdf=str(pdf_path),
            last_file=str(pdf_path),
            current_task=f"Studying {pdf_path.name}",
        )
        if data.get("error"):
            return str(data["error"])
        return {"untrusted": f"pdf {pdf_path.name}", "data": data}

    if name == "study_create_document":
        raw_fmt = str(args.get("format") or args.get("file_type") or "").lower().strip()
        if not raw_fmt and said:
            if re.search(
                r"\b(powerpoint|presentation|slide\s*deck|slides?)\b|\.pptx\b",
                said,
                re.I,
            ):
                raw_fmt = "pptx"
            elif re.search(
                r"\b(excel|spreadsheet|workbook|excel sheet)\b|\.xlsx\b", said, re.I
            ):
                raw_fmt = "xlsx"
            elif re.search(r"\bword(\s+document)?\b|\.docx\b", said, re.I):
                raw_fmt = "docx"
        raw_name = str(
            args.get("name")
            or args.get("filename")
            or args.get("file_name")
            or args.get("output_name")
            or ""
        ).strip()
        if not raw_name and said:
            m_named = re.search(
                r"\bnamed\s+([a-z0-9_.-]{3,60}\.(?:docx|pdf|pptx|xlsx))\b", said, re.I
            )
            if m_named:
                raw_name = m_named.group(1)
        fmt = Path(raw_name).suffix.lstrip(".") or raw_fmt or "docx"
        ext = f".{fmt.lstrip('.')}"
        if ext not in _SAFE_DOC_EXTS:
            return f"Unsupported document format '{fmt}'. Supported: docx, pdf, pptx, xlsx."
        dest, err = _output_path(
            raw_name or "study_notes", ext, str(args.get("folder") or "Documents")
        )
        if err or dest is None:
            return err or "Invalid document path."
        title = str(args.get("title") or dest.stem.replace("_", " ").title()).strip()
        content = str(
            args.get("content")
            or args.get("body")
            or args.get("text")
            or args.get("answers")
            or args.get("description")
            or ""
        ).strip()
        sections = (
            args.get("sections") if isinstance(args.get("sections"), list) else []
        )
        diagrams = (
            args.get("diagrams") if isinstance(args.get("diagrams"), list) else []
        )
        charts = args.get("charts") if isinstance(args.get("charts"), list) else []
        student_details = (
            args.get("student_details")
            if isinstance(args.get("student_details"), dict)
            else None
        )
        references = (
            [str(r) for r in args.get("references")]
            if isinstance(args.get("references"), list)
            else None
        )

        from ultron.server import assignment_engine

        ctx_cur = task_context.get_context(conv_id)
        src_instructions = str(
            args.get("source_instructions") or ctx_cur.get("last_pdf_tail") or ""
        ).strip()
        parsed = assignment_engine.parse_assignment_blocks(
            title,
            content,
            sections,
            diagrams=diagrams,
            charts=charts,
            source_instructions=src_instructions,
        )

        def _render_file() -> None:
            if ext == ".docx":
                _write_docx(
                    dest,
                    title,
                    content,
                    sections,
                    parsed=parsed,
                    student_details=student_details,
                    references=references,
                )
            elif ext == ".pdf":
                _write_pdf(
                    dest,
                    title,
                    content,
                    sections,
                    parsed=parsed,
                    student_details=student_details,
                    references=references,
                )
            elif ext == ".pptx":
                _write_pptx(dest, title, content, sections, parsed=parsed)
            elif ext == ".xlsx":
                _write_xlsx(
                    dest,
                    str(args.get("title") or "").strip(),
                    content,
                    sections,
                    charts=charts,
                )

        _render_file()
        ok_doc, verify_note = _verify_generated_document(dest, ext)
        if not ok_doc:
            task_context.update_context(conv_id, last_doc_verified=False)
            return f"Document creation could not be verified at {dest} ({verify_note})."

        qc = assignment_engine.audit_assignment_document(
            dest,
            ext,
            source_instructions=src_instructions,
            prompt=said,
            parsed_spec=parsed,
        )
        if not qc["passed"]:
            task_context.update_context(conv_id, last_doc_verified=False)
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
            return (
                "QC_FAILED: Generated document failed automatic verification: "
                + "; ".join(qc["issues"])
                + ". Repair every missing question, answer, or visual diagram/chart (pass structured 'diagrams'/'charts' or 'A -> B -> C' flows, never placeholders) and regenerate."
            )

        size = dest.stat().st_size
        task_context.record_open_file(conv_id, str(dest))
        task_context.update_context(
            conv_id,
            last_file=str(dest),
            last_doc_verified=True,
            last_upload_verified=False,
            current_task=f"Created {dest.name}",
        )
        should_open = bool(args.get("open_after")) or bool(
            re.search(
                r"\b(and\s+open(?:\s+it)?|open\s+after|open\s+the\s+(?:presentation|document|sheet))\b",
                said,
                re.I,
            )
        )
        opened_note = ""
        if should_open:
            try:
                from ultron.server import desktop_bridge

                ok_br, res_br = desktop_bridge.maybe_forward(
                    "assistant_tools",
                    "open_file",
                    {"path": str(dest)},
                    said,
                    op="execute",
                )
                if ok_br and res_br:
                    opened_note = f" {str(res_br).strip()}"
                else:
                    res_open = assistant_tools.execute("open_file", {"path": str(dest)})
                    opened_note = (
                        f" {str(res_open).strip()}" if res_open else " Opened."
                    )
            except Exception:
                if os.name == "nt":
                    try:
                        os.startfile(str(dest))  # noqa: S606
                        opened_note = " Opened."
                    except OSError:
                        pass
        return f"Created and verified {dest.name} ({size} bytes, {verify_note}, QC passed: {qc['summary']}) at {dest}.{opened_note}"

    if name == "study_code_project":
        raw_name = str(
            args.get("name")
            or args.get("file")
            or args.get("path")
            or args.get("file_path")
            or ""
        ).strip()
        raw_code = args.get("code")
        code_str = str(raw_code or "")
        # Guard against small local models putting a file path into 'code' when action="run"
        is_path_in_code = bool(
            code_str
            and len(code_str.splitlines()) == 1
            and re.match(
                r"^(?:[A-Za-z]:[\\/]|[\\/]|[\w.-]+)\S*\.py$", code_str.strip(), re.I
            )
        )
        if is_path_in_code:
            if not raw_name:
                raw_name = code_str.strip()
            code_str = ""
        if not raw_name:
            raw_name = "program.py"
        ext = Path(raw_name).suffix.lower() or ".py"
        if ext not in _ALLOWED_CODE_EXTS:
            return f"Blocked: unsupported source extension '{ext}'."
        has_code = raw_code is not None and code_str != ""
        code = code_str
        folder_arg = str(args.get("folder") or "").strip()
        if Path(raw_name).is_file() and _is_safe_path(Path(raw_name)):
            dest = Path(raw_name).resolve()
        else:
            dest, err = _output_path(raw_name, ext, folder_arg, code_subdir=True)
            if err or dest is None:
                return err or "Invalid script path."
        if has_code:
            dest.write_text(code, encoding="utf-8")
        elif not dest.is_file():
            hits = assistant_tools.find_files(
                name=Path(raw_name).name, folder=folder_arg
            )
            if hits and hits[0].suffix.lower() in _ALLOWED_CODE_EXTS:
                dest = hits[0]
            else:
                return f"I couldn't find existing file '{raw_name}' to run or open."
        if not dest.is_file():
            return f"Failed to verify file {dest}."
        task_context.record_open_file(conv_id, str(dest))
        task_context.update_context(
            conv_id, last_file=str(dest), current_task=f"Code {dest.name}"
        )

        vscode_msg = ""
        if args.get("open_vscode"):
            from ultron.server import pc_control

            vscode_msg = " " + pc_control.run(
                "open_app", {"name": "VS Code", "path": str(dest)}, said
            )

        run_msg = ""
        if args.get("run_program") and dest.suffix.lower() == ".py":
            try:
                proc = subprocess.run(
                    [sys.executable, str(dest)],
                    cwd=str(dest.parent),
                    input=str(args.get("stdin_input") or "") or None,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=12,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                stdout = (proc.stdout or "").strip()[:1500]
                stderr = (proc.stderr or "").strip()[:1000]
                if proc.returncode == 0:
                    run_msg = f" Program ran cleanly (exit 0). Output:\n{stdout or '(no output)'}"
                else:
                    run_msg = f" Program exited with code {proc.returncode}. Error:\n{stderr or stdout}"
            except subprocess.TimeoutExpired:
                run_msg = " Program timed out after 12 seconds."
            except Exception as exc:
                run_msg = f" Failed to execute program: {exc}"

        return f"Created {dest.name} at {dest}.{vscode_msg}{run_msg}".strip()

    if name == "study_exam_prep":
        act = str(args.get("action") or "status").lower().strip()
        topic = str(args.get("topic") or "").strip()
        data = _load_progress()
        if act == "update" and topic:
            topics = data.setdefault("topics", {})
            entry = topics.get(topic, {})
            if args.get("status"):
                entry["status"] = str(args["status"]).strip()
            if args.get("notes"):
                entry["notes"] = str(args["notes"]).strip()[:400]
            if args.get("score_pct") is not None:
                entry["score_pct"] = int(args["score_pct"])
            entry["updated_at"] = time.strftime("%Y-%m-%d %H:%M")
            topics[topic] = entry
            _save_progress(data)
            return f"Saved study progress for '{topic}': {entry}."
        if topic and topic in data.get("topics", {}):
            return json.dumps({topic: data["topics"][topic]})
        return json.dumps(data)

    return f"Unknown study tool: {name}"
