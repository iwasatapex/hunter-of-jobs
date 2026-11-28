"""Prefill a real application form in your own browser, then hand it back to you.

Why this does not click Submit: Greenhouse and Lever both put a bot check on
their public application forms (invisible reCAPTCHA on Greenhouse, hCaptcha on
Lever). A script that got around that would be defeating the employer's spam
protection, and applications submitted that way get discarded. So this fills
every field it can prove from your resume, opens the page in a visible browser,
and leaves the captcha and the final Submit click to you. That turns a
ten-minute form into a ten-second review.

Nothing is ever guessed: an answer that is not in your resume or in
`applying.profile` is left blank and reported, so you can fill it truthfully.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

GREENHOUSE_RE = re.compile(r"https?://(?:job-boards(?:\.eu)?|boards)\.greenhouse\.io/([^/]+)/jobs/(\d+)")
LEVER_RE = re.compile(r"https?://jobs(?:\.eu)?\.lever\.co/([^/]+)/([0-9a-fA-F-]{8,})")

# Answers the assistant knows how to place. Everything else is left for you.
PROFILE_KEYS = (
    "first_name", "last_name", "full_name", "email", "phone", "location",
    "linkedin", "github", "portfolio", "current_company", "years_experience",
    "work_authorized", "requires_sponsorship", "notice_period",
    "salary_expectation", "how_did_you_hear", "pronouns",
)

# The `name` attribute is the most reliable hint, so check it before the label.
_NAME_ATTR = {
    "first_name": "first_name", "firstname": "first_name", "fname": "first_name",
    "given_name": "first_name",
    "last_name": "last_name", "lastname": "last_name", "lname": "last_name",
    "surname": "last_name", "family_name": "last_name",
    "name": "full_name", "full_name": "full_name", "fullname": "full_name",
    "email": "email", "e-mail": "email", "phone": "phone", "mobile": "phone", "tel": "phone",
    "location": "location", "city": "location",
    "org": "current_company", "company": "current_company",
    "urls[linkedin]": "linkedin", "urls[github]": "github",
    "urls[portfolio]": "portfolio",
}

# Longest, most specific phrases first: "first name" must win over "name".
_ALIASES = (
    ("first_name", ("first name", "firstname", "given name")),
    ("last_name", ("last name", "lastname", "surname", "family name")),
    ("email", ("e-mail", "email")),
    ("phone", ("phone", "mobile", "telephone", "contact number")),
    ("linkedin", ("linkedin",)),
    ("github", ("github",)),
    ("portfolio", ("portfolio", "personal website", "personal site", "website", "blog")),
    ("current_company", ("current company", "current employer", "company name", "employer",
                         "current organisation", "current organization", "organisation",
                         "organization")),
    ("location", ("current location", "location", "city", "based in")),
    ("years_experience", ("years of experience", "years experience", "total experience",
                          "experience in years")),
    ("work_authorized", ("authorized to work", "authorised to work", "work authorization",
                         "work authorisation", "legally authorized", "legally authorised",
                         "right to work")),
    ("requires_sponsorship", ("require sponsorship", "require visa", "need sponsorship",
                              "visa sponsorship", "sponsorship")),
    ("notice_period", ("notice period", "available to start")),  # not "start date": job-history rows have one
    ("salary_expectation", ("expected salary", "salary expectation", "expected ctc",
                            "compensation expectation", "salary")),
    ("how_did_you_hear", ("how did you hear", "hear about")),
    ("pronouns", ("pronoun",)),
    ("full_name", ("full name",)),
)


class ApplyError(RuntimeError):
    """The browser or the page could not be started; fall back to opening it by hand."""


@dataclass
class Report:
    url: str
    filled: list[tuple[str, str]] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)
    captcha: bool = False

    @property
    def worked(self) -> bool:
        return bool(self.filled or self.files)


# ------------------------------------------------------------------ pure helpers

def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _clean_link(raw: str) -> str:
    """'Portfolio: example.com' -> 'example.com'; leaves a bare URL alone."""
    _, sep, rest = str(raw).partition(":")
    return (rest.strip() if sep and rest.strip() else str(raw)).strip()


def _split_name(name: str) -> tuple[str, str]:
    words = str(name or "").split()
    if not words:
        return "", ""
    if len(words) == 1:
        return words[0], ""
    return " ".join(words[:-1]), words[-1]


def _link(links: list[str], needle: str) -> str:
    for raw in links:
        if needle in raw.lower():
            return _clean_link(raw)
    return ""


def profile_from(base: dict, cfg) -> dict[str, str]:
    """Your real details, from the base resume, overridden by `applying.profile`.

    Only non-empty values are returned: an empty answer means "leave it blank",
    never "guess something plausible".
    """
    contact = base.get("contact") or {}
    name = str(cfg.get("candidate.name") or base.get("name") or "").strip()
    first, last = _split_name(name)
    links = [str(x) for x in (contact.get("links") or [])]

    profile = {
        "first_name": first,
        "last_name": last,
        "full_name": name,
        "email": contact.get("email") or "",
        "phone": contact.get("phone") or "",
        "location": contact.get("location") or "",
        "linkedin": _link(links, "linkedin"),
        "github": _link(links, "github"),
        "portfolio": _link(links, "portfolio") or _link(links, "website"),
    }
    if not profile["portfolio"]:
        for raw in links:
            if not any(k in raw.lower() for k in ("linkedin", "github")):
                profile["portfolio"] = _clean_link(raw)
                break

    overrides = cfg.get("applying.profile", {}) or {}
    for key in PROFILE_KEYS:
        value = overrides.get(key)
        if value is not None and str(value).strip():
            profile[key] = str(value).strip()

    return {k: _text(v) for k, v in profile.items() if _text(v)}


def _has_phrase(hint: str, phrase: str) -> bool:
    # Whole words only: "capacity" must not count as "city".
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])", hint) is not None


# Questions that contain one of our phrases but ask something else. Answering them from the
# profile would put a wrong fact on the form, so they are left for you.
_NOT_THIS = {
    # your expected salary is not your current one
    "salary_expectation": re.compile(r"\b(current|present|existing|last|previous)\s+(ctc|salary|compensation|pay|package)\b"),
    # total years is not years with one skill ("years of experience with SQL")
    "years_experience": re.compile(r"\bexperience\s+(with|in|using|on|doing)\s+(?!years?\b)\w"),
    # where you live is not where you'd work ("willing to relocate?", "preferred office location")
    "location": re.compile(r"\b(relocat\w*|willing|prefer\w*|office|onsite|on-site|commut\w*|hybrid)\b"),
}

# Fields about someone else: your email in "Referrer's email" is a wrong answer.
_SOMEONE_ELSE = re.compile(r"\b(referr\w*|referee|referred|reference|emergency|recruiter|"
                           r"manager'?s|supervisor'?s)\b")


def answer_for(name_attr: str, hint: str) -> str | None:
    """Which profile key a form field is asking for, or None if it is not one we know."""
    low = " ".join((hint or "").lower().split())
    if _SOMEONE_ELSE.search(low):
        return None
    key = _NAME_ATTR.get((name_attr or "").strip().lower())
    if key:
        return key
    for key, phrases in _ALIASES:
        if any(_has_phrase(low, p) for p in phrases):
            return None if key in _NOT_THIS and _NOT_THIS[key].search(low) else key
    return None


def apply_url(job) -> str:
    """The ATS-hosted form for this job, even when the stored URL is a company careers page."""
    url = (job["url"] or "").strip()
    jid = job["id"] or ""

    if LEVER_RE.match(url):
        base = url.split("?")[0].rstrip("/")
        return base if base.endswith("/apply") else base + "/apply"
    if jid.startswith("lever:"):
        _, site, posting = jid.split(":", 2)
        return f"https://jobs.lever.co/{site}/{posting}/apply"
    if GREENHOUSE_RE.match(url):
        return url.split("?")[0]
    if jid.startswith("greenhouse:"):
        _, board, posting = jid.split(":", 2)
        return f"https://job-boards.greenhouse.io/{board}/jobs/{posting}"
    return url


def prefillable(job) -> bool:
    """True only for the ATS forms this knows how to fill (Greenhouse, Lever)."""
    url = apply_url(job)
    return bool(GREENHOUSE_RE.match(url) or LEVER_RE.match(url))


def cover_letter_for(job, cfg) -> str:
    if not cfg.get("applying.use_email_as_cover_letter", True):
        return ""
    return (job["email_body"] or "").strip()


def plan(job, base: dict, cfg) -> dict:
    """What would be typed into the form, for `--dry-run` and for tests."""
    return {
        "url": apply_url(job),
        "resume": job["resume_pdf"] or "",
        "cover_letter": cover_letter_for(job, cfg),
        "answers": profile_from(base, cfg),
    }


def describe(report: Report) -> str:
    lines = [f"Opened {report.url}"]
    if report.filled:
        lines.append("Filled " + ", ".join(label for label, _ in report.filled) + ".")
    if report.files:
        lines.append("Attached " + ", ".join(report.files) + ".")
    if not report.worked:
        lines.append("Couldn't recognise this form, so nothing was filled; it is open for you.")
    if report.left:
        lines.append("Still needs you: " + ", ".join(report.left) + ".")
    if report.captcha:
        lines.append("A captcha may appear; solve it in the browser.")
    lines.append("Check every answer, then click Submit in the browser.")
    return "\n".join(lines)


def available(cfg) -> bool:
    """Whether the assistant is switched on and Playwright can be imported."""
    if not cfg.get("applying.autofill", True):
        return False
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    return True


# ------------------------------------------------------------------ the browser

_HINT_JS = """el => {
  const clean = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  const name = el.getAttribute('name') || '';
  const id = el.id || '';
  const placeholder = el.getAttribute('placeholder') || '';
  const aria = el.getAttribute('aria-label') || '';
  let label = '';
  if (el.id) {
    const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
    if (l) label = l.innerText;
  }
  if (!label) { const wrap = el.closest('label'); if (wrap) label = wrap.innerText; }
  if (!label) {
    const box = el.closest('div, li, fieldset, section');
    if (box) { const l = box.querySelector('label, legend'); if (l) label = l.innerText; }
  }
  label = clean(label);
  return {name, id, placeholder: clean(placeholder), aria: clean(aria), label,
          hint: clean([name, id, placeholder, aria, label].join(' '))};
}"""

_SKIP_TYPES = {"hidden", "submit", "button", "reset", "image", "checkbox", "radio", "search", "file"}


def _browsers() -> list[str]:
    return [p for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
            if (p := shutil.which(name))]


class Session:
    """One visible browser window, reused across a queue of jobs."""

    def __init__(self, cfg, log=None, headless: bool = False):
        self.cfg = cfg
        self.log = log or (lambda _m: None)
        self.headless = headless
        self._pw = None
        self.browser = None
        self.page = None

    def __enter__(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise ApplyError("Playwright isn't installed. Run: pip install playwright") from e

        self._pw = sync_playwright().start()
        errors = []
        for path in _browsers():
            try:
                self.browser = self._pw.chromium.launch(headless=self.headless, executable_path=path,
                                                        args=["--no-sandbox"])
                break
            except Exception as e:  # try the next installed browser
                errors.append(f"{path}: {e}")
        if self.browser is None:
            try:  # Playwright's own Chromium, if `playwright install chromium` was run
                self.browser = self._pw.chromium.launch(headless=self.headless)
            except Exception as e:
                errors.append(str(e))
        if self.browser is None:
            self._pw.stop()
            raise ApplyError("Couldn't start a browser. Install Chromium (or run "
                             "`playwright install chromium`).\n" + "\n".join(errors[:2]))
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 900})
        return self

    def fill(self, job, base: dict) -> Report:
        url = apply_url(job)
        if not url:
            raise ApplyError("This job has no application URL.")
        self.log(f"Opening {url}")
        try:
            self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
            self.page.wait_for_timeout(1200)
        except Exception as e:
            raise ApplyError(f"Couldn't open {url}: {e}") from e

        profile = profile_from(base, self.cfg)
        report = Report(url=url)

        for i in range(self.page.locator("input, textarea").count()):
            el = self.page.locator("input, textarea").nth(i)
            try:
                if not el.is_visible():
                    continue
                kind = (el.get_attribute("type") or "text").lower()
                if kind in _SKIP_TYPES:
                    continue
                info = el.evaluate(_HINT_JS)
                key = answer_for(info["name"], info["hint"])
                if not key:
                    continue
                value = profile.get(key)
                if not value or el.input_value().strip():
                    continue
                combo = ((el.get_attribute("role") or "").lower() == "combobox"
                         or (el.get_attribute("aria-autocomplete") or "").lower() == "list")
                if combo and not _pick_option(self.page, el, value):
                    continue  # a picker we couldn't drive: the report asks you to choose
                if not combo:
                    el.fill(value)
                try:  # React pickers keep their search box empty; remember it was filled
                    el.evaluate("e => e.setAttribute('data-jobagent-filled', '1')")
                except Exception:
                    pass
                report.filled.append((_label(info, key), value))
            except Exception:
                continue

        resume_pdf = job["resume_pdf"] or ""
        if resume_pdf and Path(resume_pdf).exists():
            for i in range(self.page.locator('input[type="file"]').count()):
                el = self.page.locator('input[type="file"]').nth(i)
                try:
                    info = el.evaluate(_HINT_JS)
                    if "cover" in info["hint"]:
                        continue
                    if "resume" in info["hint"] or "cv" in info["hint"] or "file" in info["hint"] or i == 0:
                        el.set_input_files(resume_pdf)
                        report.files.append(Path(resume_pdf).name)
                        break
                except Exception:
                    continue

        letter = cover_letter_for(job, self.cfg)
        if letter:
            for i in range(self.page.locator("textarea").count()):
                el = self.page.locator("textarea").nth(i)
                try:
                    if not el.is_visible() or el.input_value().strip():
                        continue
                    info = el.evaluate(_HINT_JS)
                    if any(w in info["hint"] for w in ("cover", "additional", "comments")):
                        el.fill(letter)
                        report.filled.append(("cover letter", "your tailored email text"))
                        break
                except Exception:
                    continue

        report.captcha = _has_captcha(self.page)
        report.left = _still_empty(self.page)
        return report

    def close(self) -> None:
        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass  # the window may already be closed by you
        finally:
            try:
                if self._pw:
                    self._pw.stop()
            except Exception:
                pass
        self.browser = self.page = self._pw = None

    def __exit__(self, *exc):
        self.close()


def _pick_option(page, el, value: str) -> bool:
    """Drive a type-ahead picker (Greenhouse/Lever location): type, then choose the match."""
    try:
        el.click()
        el.fill("")
        el.press_sequentially(value[:40], delay=60)
        page.wait_for_timeout(900)
        options = page.locator('[role="option"]:visible')
        count = options.count()
        if not count:
            el.press("Enter")
            page.wait_for_timeout(250)
            return bool(el.input_value().strip())
        for i in range(min(count, 20)):
            text = options.nth(i).inner_text().strip()
            if text.lower() == value.lower() or value.lower() in text.lower():
                options.nth(i).click()
                page.wait_for_timeout(300)
                return True
        el.press("Escape")  # no confident match: leave it for you rather than pick the wrong city
        return False
    except Exception:
        return False


def _label(info: dict, key: str) -> str:
    text = info.get("label") or info.get("aria") or info.get("placeholder") or info.get("name") or ""
    text = re.sub(r"question_\d+", " ", text)
    text = re.sub(r"[*✱]+", " ", text)
    return " ".join(text.split())[:70] or key.replace("_", " ")


def _has_captcha(page) -> bool:
    try:
        html = page.content().lower()
    except Exception:
        return False
    return any(k in html for k in ("hcaptcha", "recaptcha", "captcha"))


def _still_empty(page) -> list[str]:
    left = []
    for selector in ('[required]', '[aria-required="true"]'):
        for i in range(page.locator(selector).count()):
            el = page.locator(selector).nth(i)
            try:
                if not el.is_visible():
                    continue
                if (el.get_attribute("type") or "").lower() == "file":
                    continue  # the attachment is reported separately
                if el.get_attribute("data-jobagent-filled"):
                    continue
                if (el.input_value() or "").strip():
                    continue
                info = el.evaluate(_HINT_JS)
                if info["hint"]:
                    left.append(_label(info, "a required answer"))
            except Exception:
                continue
    return list(dict.fromkeys(left))[:8]
