"""Render the sample worksheets in worksheets/samples/*.json into real PDF files (offline, fpdf2 core fonts).

  .venv/bin/python scripts/make_sample_pdfs.py
"""
from __future__ import annotations

import json
from pathlib import Path

from fpdf import FPDF

SAMPLES = Path(__file__).resolve().parent.parent / "worksheets" / "samples"


def render(meta: dict, out: Path) -> None:
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.multi_cell(0, 9, meta["title"], new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(0, 6, f"Grade {meta['grade']} - {meta['subject']}    Name: ____________________    Date: __________", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "I", 8)
    pdf.multi_cell(0, 5, meta.get("notice", ""), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    for task in meta["tasks"]:
        pdf.set_font("Helvetica", "B", 12)
        pdf.multi_cell(0, 7, f"Task {task['number']}: {task['text']}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
        pdf.set_font("Helvetica", "", 10)
        pdf.multi_cell(0, 6, "Your work:", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(22)
    pdf.output(str(out))


if __name__ == "__main__":
    for path in sorted(SAMPLES.glob("*.json")):
        meta = json.loads(path.read_text(encoding="utf-8"))
        out = path.with_suffix(".pdf")
        render(meta, out)
        print(f"wrote {out.name} ({out.stat().st_size} bytes)")
