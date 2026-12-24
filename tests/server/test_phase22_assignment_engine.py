"""Phase 22 regression and end-to-end deliverable verification tests."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


@pytest.mark.skipif(
    importlib.util.find_spec("PIL") is None
    or importlib.util.find_spec("docx") is None
    or importlib.util.find_spec("pymupdf") is None,
    reason="requires optional packages: PIL, docx, pymupdf",
)
def test_phase22_theory_and_diagram_assignments_docx_and_pdf(
    tmp_path: Path, monkeypatch
) -> None:
    """Theory + block diagram + flowchart + automatic-door arrow upgrade work cleanly in DOCX & PDF."""
    import pymupdf as fitz
    from docx import Document

    from ultron.server import assistant_tools, study_tools, task_context

    docs_dir = tmp_path / "Documents"
    docs_dir.mkdir()
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    monkeypatch.setattr(assistant_tools, "_roots", lambda *_a: [docs_dir])
    monkeypatch.setattr(
        study_tools.assistant_tools, "execute", lambda *_a, **_kw: "Opened."
    )

    src_questions = (
        "VI. Assignment\n"
        "i. Differentiate between Automation, IoT and Robotics using one example for each.\n"
        "ii. Draw a simple block diagram to show how a sensor, controller and motor work together in an automatic door.\n"
        "iii. Explain whether a robot can work without internet connectivity."
    )

    # Content containing an old-style [Block Diagram Description] + arrow line MUST auto-upgrade to a real embedded PNG diagram
    content = (
        "# Robotics and Programming Assignment Answers\n\n"
        "i. Differentiate between Automation, IoT and Robotics using one example for each.\n"
        "**Automation** uses pre-programmed rules to repeat tasks without human help (Example: assembly line conveyor). "
        "**IoT** connects physical devices over a network to exchange telemetry (Example: smart thermostat). "
        "**Robotics** combines sensors, computation, and actuators for physical tasks (Example: warehouse picking robot).\n\n"
        "ii. Draw a simple block diagram to show how a sensor, controller and motor work together in an automatic door.\n"
        "[Block Diagram Description]\n"
        "Sensor (Detects person) -> Controller (Processes signal) -> Motor (Drives actuator) -> Door Movement (Opens door)\n"
        "Explanation: When the motion sensor detects a person approaching, it signals the controller, which powers the motor to open the door.\n\n"
        "iii. Explain whether a robot can work without internet connectivity.\n"
        "Yes, an industrial welding robot executes local control loops using onboard sensors and firmware without internet access."
    )

    res_docx = study_tools.run(
        "study_create_document",
        {
            "conv_id": "p22-diag",
            "format": "docx",
            "name": "door_assignment.docx",
            "title": "Assignment 1 - Automation, IoT and Robotics",
            "content": content,
            "source_instructions": src_questions,
            "references": [
                "Course Lecture Notes: Automation, IoT & Robotics (Pages 1-5)"
            ],
        },
        "Prepare a Word document with a block diagram",
    )
    assert "Created and verified" in res_docx and "QC passed" in res_docx
    out_docx = docs_dir / "door_assignment.docx"
    assert out_docx.is_file()

    doc = Document(str(out_docx))
    full_txt = "\n".join(p.text for p in doc.paragraphs)
    assert "[Block Diagram Description]" not in full_txt
    assert (
        "**Automation**" not in full_txt
    )  # bold markdown rendered cleanly as native Word runs
    assert "Automation uses pre-programmed rules" in full_txt
    assert len(doc.inline_shapes) >= 1
    assert task_context.get_context("p22-diag").get("last_doc_verified") is True

    # PDF with explicit flowchart spec (diamond decision node + branches) + rendered page verification
    res_pdf = study_tools.run(
        "study_create_document",
        {
            "conv_id": "p22-pdf",
            "format": "pdf",
            "name": "door_flowchart.pdf",
            "title": "Control Flowchart Assignment",
            "content": "i. Flowchart showing automatic door decision logic and motor actuation.\nThe sensor checks whether a person is present; if yes, the controller activates the motor.",
            "diagrams": [
                {
                    "kind": "flowchart",
                    "title": "Automatic Door Control Flowchart",
                    "nodes": [
                        {"id": "n1", "label": "Start", "shape": "pill"},
                        {"id": "n2", "label": "Person Detected?", "shape": "diamond"},
                        {
                            "id": "n3",
                            "label": "Open Door Motor",
                            "sublabel": "Controller triggers drive",
                        },
                        {
                            "id": "n4",
                            "label": "Keep Door Closed",
                            "sublabel": "Idle standby",
                        },
                    ],
                    "edges": [
                        {"from": "n1", "to": "n2"},
                        {"from": "n2", "to": "n3", "label": "Yes"},
                        {"from": "n2", "to": "n4", "label": "No"},
                    ],
                }
            ],
        },
        "Create a PDF with a flowchart",
    )
    assert "Created and verified" in res_pdf and "QC passed" in res_pdf
    out_pdf = docs_dir / "door_flowchart.pdf"
    with fitz.open(str(out_pdf)) as pdf:
        assert len(pdf) >= 1
        assert len(pdf[0].get_images(full=True)) >= 1
        assert "Page 1" in pdf[0].get_text("text")


@pytest.mark.skipif(
    importlib.util.find_spec("PIL") is None
    or importlib.util.find_spec("pptx") is None
    or importlib.util.find_spec("openpyxl") is None,
    reason="requires optional packages: PIL, pptx, openpyxl",
)
def test_phase22_math_programming_pptx_and_xlsx_assignments(
    tmp_path: Path, monkeypatch
) -> None:
    """Math calculations+chart, runnable Python program+doc, PPTX presentation, and XLSX with formulas+chart pass inspection."""
    from openpyxl import load_workbook
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    from ultron.server import assistant_tools, study_tools

    docs_dir = tmp_path / "Documents"
    docs_dir.mkdir()
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    monkeypatch.setattr(assistant_tools, "_roots", lambda *_a: [docs_dir])
    monkeypatch.setattr(
        study_tools.assistant_tools, "execute", lambda *_a, **_kw: "Opened."
    )

    # 1. Mathematics assignment with step-by-step calculation table & bar chart (PDF)
    res_math = study_tools.run(
        "study_create_document",
        {
            "conv_id": "p22-math",
            "format": "pdf",
            "name": "math_kinematics.pdf",
            "title": "Mathematics Assignment - Velocity & Distance Calculations",
            "sections": [
                {
                    "heading": "1. Calculate total distance traveled for constant acceleration a = 2 m/s^2 from rest (t = 1..4s).",
                    "body": "Using s = 0.5 * a * t^2:\nAt t = 1s: s = 1 m\nAt t = 2s: s = 4 m\nAt t = 3s: s = 9 m\nAt t = 4s: s = 16 m",
                    "rows": [
                        ["Time t (s)", "Velocity v (m/s)", "Distance s (m)"],
                        ["1", "2", "1"],
                        ["2", "4", "4"],
                        ["3", "6", "9"],
                        ["4", "8", "16"],
                    ],
                    "chart": {
                        "type": "line",
                        "title": "Distance vs Time",
                        "labels": ["1s", "2s", "3s", "4s"],
                        "values": [1, 4, 9, 16],
                    },
                }
            ],
        },
        "Create a math PDF with chart",
    )
    assert (
        "Created and verified" in res_math
        and "1 images" in res_math
        and "1 tables" in res_math
    )

    # 2. Programming assignment: executable Python file + formatted DOCX report with code block
    res_code = study_tools.run(
        "study_code_project",
        {
            "conv_id": "p22-code",
            "name": "factorial_calc.py",
            "code": "def fact(n: int) -> int:\n    return 1 if n <= 1 else n * fact(n - 1)\n\nprint('fact(5)=', fact(5))\n",
            "run_program": True,
        },
        "Write and run a Python program for factorial",
    )
    assert "Program ran cleanly (exit 0)" in res_code and "fact(5)= 120" in res_code

    res_code_doc = study_tools.run(
        "study_create_document",
        {
            "conv_id": "p22-code",
            "format": "docx",
            "name": "programming_assignment.docx",
            "title": "Programming Assignment - Recursive Factorial",
            "content": "1. Write a Python function to compute factorial of 5.\n```python\ndef fact(n: int) -> int:\n    return 1 if n <= 1 else n * fact(n - 1)\nprint(fact(5))\n```\nVerified output: 120 (exit code 0).",
        },
    )
    assert "Created and verified" in res_code_doc

    # 3. Presentation assignment (PPTX with embedded network diagram)
    res_pptx = study_tools.run(
        "study_create_document",
        {
            "conv_id": "p22-pptx",
            "format": "pptx",
            "name": "iot_architecture.pptx",
            "title": "IoT Smart Campus Architecture",
            "sections": [
                {
                    "heading": "System Overview",
                    "bullets": [
                        "Edge sensors collect temperature and motion data",
                        "MQTT broker routes messages to analytics backend",
                    ],
                },
                {
                    "heading": "Network Topology",
                    "bullets": [
                        "Sensors connect to local gateway over Wi-Fi/BLE",
                        "Gateway pushes telemetry over HTTPS",
                    ],
                    "diagram": {
                        "kind": "network",
                        "title": "Campus IoT Network",
                        "nodes": ["Sensors", "Gateway", "Cloud API", "Dashboard"],
                    },
                },
            ],
        },
        "Create a presentation with a network diagram",
    )
    assert "Created and verified" in res_pptx and "QC passed" in res_pptx
    prs = Presentation(str(docs_dir / "iot_architecture.pptx"))
    assert len(prs.slides) == 3
    assert any(
        sh.shape_type == MSO_SHAPE_TYPE.PICTURE for s in prs.slides for sh in s.shapes
    )

    # 4. Spreadsheet assignment (XLSX with formulas + native BarChart)
    res_xlsx = study_tools.run(
        "study_create_document",
        {
            "conv_id": "p22-xlsx",
            "format": "xlsx",
            "name": "lab_marks.xlsx",
            "title": "Student Lab Scores",
            "sections": [
                {
                    "rows": [
                        ["Student", "Lab 1", "Lab 2", "Total"],
                        ["Alice", 45, 48, "=SUM(B3:C3)"],
                        ["Bob", 40, 44, "=SUM(B4:C4)"],
                        [
                            "Average",
                            "=AVERAGE(B3:B4)",
                            "=AVERAGE(C3:C4)",
                            "=AVERAGE(D3:D4)",
                        ],
                    ]
                }
            ],
        },
        "Create an Excel spreadsheet for lab scores",
    )
    assert "Created and verified" in res_xlsx and "1 charts" in res_xlsx
    wb = load_workbook(str(docs_dir / "lab_marks.xlsx"), data_only=False)
    ws = wb.active
    assert ws["D3"].value == "=SUM(B3:C3)"
    assert len(ws._charts) == 1
    wb.close()


@pytest.mark.skipif(
    importlib.util.find_spec("PIL") is None or importlib.util.find_spec("docx") is None,
    reason="requires optional packages: PIL, docx",
)
def test_phase22_qc_gate_rejects_placeholders_missing_questions_and_unverified_upload(
    tmp_path: Path, monkeypatch
) -> None:
    """QC rejects unresolved placeholders or missing source questions and blocks unverified upload/submit."""
    from ultron.server import assistant_tools, study_tools, task_context, ultron_brain

    docs_dir = tmp_path / "Documents"
    docs_dir.mkdir()
    monkeypatch.setattr(assistant_tools, "_HOME", tmp_path)
    monkeypatch.setattr(assistant_tools, "_roots", lambda *_a: [docs_dir])
    monkeypatch.setattr(
        study_tools.assistant_tools, "execute", lambda *_a, **_kw: "Opened."
    )

    conv = "p22-qc-fail"
    task_context.clear_context(conv)

    # Unresolved placeholder [Insert diagram here] with no flow/diagram spec MUST fail QC
    bad_placeholder = study_tools.run(
        "study_create_document",
        {
            "conv_id": conv,
            "format": "docx",
            "name": "bad_doc.docx",
            "title": "Incomplete Doc",
            "content": "i. Draw a diagram of the door.\n[Insert diagram here]",
            "source_instructions": "i. Draw a diagram of the door.",
        },
        "Draw a diagram",
    )
    assert bad_placeholder.startswith("QC_FAILED:")
    assert not (docs_dir / "bad_doc.docx").exists()
    assert task_context.get_context(conv).get("last_doc_verified") is False

    # Missing source question (ii. omitted) MUST fail QC
    missing_q = study_tools.run(
        "study_create_document",
        {
            "conv_id": conv,
            "format": "docx",
            "name": "partial_doc.docx",
            "title": "Partial Doc",
            "content": "i. Explain automation.\nAutomation uses pre-programmed control systems.",
            "source_instructions": "i. Explain automation.\nii. Explain quantum entanglement communication protocol.",
        },
    )
    assert missing_q.startswith("QC_FAILED:") and "ii." in missing_q

    # Upload/Submit blocked when last_doc_verified is False
    task_context.update_context(
        conv,
        active_browser="chrome",
        current_url="classroom.google.com/c/1/a/2/details",
        last_file=str(docs_dir / "partial_doc.docx"),
        last_doc_verified=False,
    )
    blk = ultron_brain._run_tool_raw(
        conv, "native_browser_action", {"action": "upload_file"}, "upload assignment"
    )
    assert "BLOCKED" in blk and "Quality Control" in blk
    task_context.clear_context(conv)
