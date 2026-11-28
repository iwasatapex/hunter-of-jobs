"""Render resume JSON to a clean, ATS-friendly single-column PDF."""

from pathlib import Path

from fpdf import FPDF

FONT_DIRS = ["/usr/share/fonts/liberation", "/usr/share/fonts/truetype/liberation",
             "/usr/share/fonts/TTF", "/Library/Fonts", "C:/Windows/Fonts"]
ACCENT = (31, 78, 121)
MUTED = (90, 90, 90)


def _find_fonts():
    for d in FONT_DIRS:
        reg, bold, ital = (Path(d) / f"LiberationSans-{s}.ttf" for s in ("Regular", "Bold", "Italic"))
        if reg.exists() and bold.exists():
            return reg, bold, ital if ital.exists() else reg
    return None


class _PDF(FPDF):
    def __init__(self, page_format: str):
        super().__init__(format=page_format)
        self.set_margins(15, 13, 15)
        self.set_auto_page_break(True, 13)
        fonts = _find_fonts()
        if fonts:
            for style, path in zip(("", "B", "I"), fonts):
                self.add_font("Body", style, str(path))
            self.fam, self.unicode_ok = "Body", True
        else:
            self.fam, self.unicode_ok = "Helvetica", False

    def t(self, s: str) -> str:
        s = s or ""
        if self.unicode_ok:
            return s
        for a, b in {"•": "-", "–": "-", "—": "-", "’": "'", "‘": "'", "“": '"', "”": '"', "…": "..."}.items():
            s = s.replace(a, b)
        return s.encode("latin-1", "replace").decode("latin-1")

    def font(self, style="", size=10, color=(0, 0, 0)):
        self.set_font(self.fam, style, size)
        self.set_text_color(*color)

    def section(self, title: str):
        self.ln(2)
        self.font("B", 11, ACCENT)
        self.cell(0, 6, self.t(title.upper()), new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*ACCENT)
        self.line(self.l_margin, self.get_y(), self.w - self.r_margin, self.get_y())
        self.ln(1.5)

    def row(self, left: str, right: str, style="B"):
        # Right-aligned dates first, then the left text wraps in the remaining width so they never collide.
        if self.will_page_break(10):
            self.add_page()
        y = self.get_y()
        self.font("", 9.5, MUTED)
        # Capped at half the line: a long project link would otherwise leave the title no width,
        # and fpdf stops with "not enough horizontal space".
        right_w = min(self.get_string_width(self.t(right)) + 4, self.epw / 2) if right else 0
        right_end = y
        if right:  # wraps onto a second line only when it had to be capped
            self.set_xy(self.w - self.r_margin - right_w, y)
            self.multi_cell(right_w, 5, self.t(right), align="R", new_x="LMARGIN", new_y="NEXT")
            right_end = self.get_y()
        self.set_xy(self.l_margin, y)
        self.font(style, 10)
        self.multi_cell(self.epw - right_w, 5, self.t(left), align="L", new_x="LMARGIN", new_y="NEXT")
        self.set_y(max(self.get_y(), right_end))

    def bullets(self, items: list[str]):
        self.font("", 9.8)
        for item in items:
            self.set_x(self.l_margin + 2)
            self.cell(4, 4.8, self.t("•"))
            self.multi_cell(self.epw - 6, 4.8, self.t(item), new_x="LMARGIN", new_y="NEXT")


def _dates(start: str, end: str) -> str:
    return " – ".join(x for x in (start, end) if x)


def _join(*parts: str) -> str:
    return " — ".join(p for p in parts if p)


def _summary(pdf, r):
    if r.get("summary"):
        pdf.section("Summary")
        pdf.font("", 9.8)
        pdf.multi_cell(0, 4.8, pdf.t(r["summary"]), new_x="LMARGIN", new_y="NEXT")


def _experience(pdf, r):
    if not r["experience"]:
        return
    pdf.section("Experience")
    for role in r["experience"]:
        pdf.row(_join(role["title"], role["company"]), _dates(role["start"], role["end"]))
        if role["location"]:
            pdf.font("I", 9, MUTED)
            pdf.cell(0, 4.5, pdf.t(role["location"]), new_x="LMARGIN", new_y="NEXT")
        pdf.bullets(role["bullets"])
        pdf.ln(1.5)


def _projects(pdf, r):
    if not r["projects"]:
        return
    pdf.section("Projects")
    for p in r["projects"]:
        pdf.row(p["name"], p["link"])
        pdf.bullets(p["bullets"])
        pdf.ln(1.5)


def _skills(pdf, r):
    if not r["skills"]:
        return
    pdf.section("Skills")
    for group in r["skills"]:
        label = f"{group['category']}: " if group["category"] else ""
        pdf.font("B", 9.8)
        pdf.write(4.8, pdf.t(label))
        pdf.font("", 9.8)
        pdf.write(4.8, pdf.t(", ".join(group["items"])))
        pdf.ln(5.2)


def _education(pdf, r):
    if not r["education"]:
        return
    pdf.section("Education")
    for e in r["education"]:
        pdf.row(_join(e["degree"], e["school"]), _dates(e["start"], e["end"]))
        pdf.bullets(e["details"])
        pdf.ln(1)


def _certifications(pdf, r):
    if r["certifications"]:
        pdf.section("Certifications")
        pdf.bullets(r["certifications"])


def _other(pdf, r):
    for sec in r["other_sections"]:
        if not sec["items"]:
            continue
        pdf.section(sec["heading"])
        if len(sec["items"]) == 1:
            pdf.font("", 9.8)
            pdf.multi_cell(0, 4.8, pdf.t(sec["items"][0]), new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.bullets(sec["items"])


SECTIONS = {"summary": _summary, "experience": _experience, "projects": _projects, "skills": _skills,
            "education": _education, "certifications": _certifications, "other": _other}
DEFAULT_ORDER = ["summary", "experience", "projects", "skills", "education", "certifications", "other"]


def render(resume: dict, path: Path, page_format: str = "A4",
           section_order: list[str] | None = None) -> Path:
    pdf = _PDF(page_format)
    pdf.add_page()

    pdf.font("B", 18)
    pdf.cell(0, 9, pdf.t(resume["name"]), new_x="LMARGIN", new_y="NEXT")
    if resume.get("headline"):
        pdf.font("", 11, ACCENT)
        pdf.cell(0, 6, pdf.t(resume["headline"]), new_x="LMARGIN", new_y="NEXT")
    c = resume["contact"]
    contact = " | ".join(x for x in [c["email"], c["phone"], c["location"], *c["links"]] if x)
    pdf.font("", 9.5, MUTED)
    pdf.multi_cell(0, 4.8, pdf.t(contact), new_x="LMARGIN", new_y="NEXT")

    for name in section_order or DEFAULT_ORDER:
        section = SECTIONS.get(str(name).strip().lower())
        if section is None:  # a typo in resume.section_order must not stop the run
            continue
        section(pdf, resume)

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path
