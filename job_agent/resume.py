"""Turn your PDF resume into data/base_resume.json — the single source of truth every
tailored resume is built from. Review and edit that file by hand after importing."""

import json
from pathlib import Path

from pypdf import PdfReader

from . import llm, schemas
from .config import BASE_RESUME

STRUCTURE_SYSTEM = """You convert resume text into structured JSON.
Copy content faithfully: keep the candidate's wording, numbers, dates, names and spelling.
Do not invent, embellish, summarize away, or fix facts. If the resume has no summary or
headline, leave those as empty strings. Use empty strings/lists for anything missing.
Put sections that don't fit the schema (languages, awards, publications, volunteering…)
in other_sections. Bullets should be complete statements without the bullet character."""


def extract_pdf_text(path: Path) -> str:
    reader = PdfReader(str(path))
    text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
    if len(text) < 200:
        raise SystemExit(f"Could only read {len(text)} characters from {path}. Is it a scanned image? "
                         "Export a text-based PDF from Word/Google Docs and try again.")
    return text


def import_pdf(path: Path) -> dict:
    text = extract_pdf_text(path)
    data = llm.ask_json(STRUCTURE_SYSTEM, f"<resume_text>\n{text}\n</resume_text>",
                        schemas.RESUME, effort="medium")
    BASE_RESUME.parent.mkdir(exist_ok=True)
    BASE_RESUME.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def load_base() -> dict:
    if not BASE_RESUME.exists():
        raise SystemExit("No base resume yet. Run:  python -m job_agent init-resume path/to/resume.pdf")
    return json.loads(BASE_RESUME.read_text(encoding="utf-8"))
