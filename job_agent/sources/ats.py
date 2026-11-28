"""Public job-board APIs (Greenhouse, Lever). Both are documented, unauthenticated
read endpoints intended for exactly this kind of use."""

import html
import re
from difflib import SequenceMatcher
from functools import lru_cache

import requests
from bs4 import BeautifulSoup

from ..models import Job

HEADERS = {"User-Agent": "hunter-of-jobs/0.1 (personal job search)"}
TIMEOUT = 30


def html_to_text(fragment: str) -> str:
    soup = BeautifulSoup(fragment or "", "html.parser")
    for li in soup.find_all("li"):
        li.insert_before("• ")
    text = soup.get_text("\n")
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def greenhouse_jobs(board: str) -> list[Job]:
    r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
                     params={"content": "true"}, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    jobs = []
    for j in r.json().get("jobs", []):
        jobs.append(Job(
            id=f"greenhouse:{board}:{j['id']}",
            source="greenhouse",
            company=j.get("company_name") or board,
            title=j.get("title", "").strip(),
            location=(j.get("location") or {}).get("name", ""),
            url=j.get("absolute_url", ""),
            # Greenhouse returns HTML-escaped HTML.
            description=html_to_text(html.unescape(j.get("content", ""))),
        ))
    return jobs


def lever_jobs(site: str) -> list[Job]:
    r = requests.get(f"https://api.lever.co/v0/postings/{site}", params={"mode": "json"},
                     headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    jobs = []
    for p in r.json():
        parts = [p.get("descriptionPlain", "")]
        for section in p.get("lists", []):
            parts.append(f"{section.get('text', '')}\n{html_to_text(section.get('content', ''))}")
        parts.append(p.get("additionalPlain", ""))
        jobs.append(Job(
            id=f"lever:{site}:{p['id']}",
            source="lever",
            company=site,
            title=p.get("text", "").strip(),
            location=(p.get("categories") or {}).get("location", "") or "",
            url=p.get("hostedUrl", ""),
            description="\n\n".join(x for x in parts if x).strip(),
        ))
    return jobs


# ---------- finding a LinkedIn job's full posting on the company's own board ----------

_SUFFIXES = re.compile(r"\b(inc|llc|ltd|limited|corp|corporation|co|gmbh|plc|pvt|private|technologies|"
                       r"technology|labs|software|group|holdings|india)\b\.?", re.I)


def _slug_candidates(company: str) -> list[str]:
    base = company.lower().replace("&", "and")
    trimmed = _SUFFIXES.sub(" ", base)
    out = []
    for name in (base, trimmed):
        words = re.findall(r"[a-z0-9]+", name)
        if words:
            out += ["".join(words), "-".join(words)]
    return list(dict.fromkeys(out))  # dedupe, keep order


_unsure: set[tuple[str, str]] = set()  # boards that failed for a reason other than "not found"


@lru_cache(maxsize=1024)
def _board(kind: str, slug: str) -> tuple[Job, ...]:
    try:
        return tuple(greenhouse_jobs(slug) if kind == "greenhouse" else lever_jobs(slug))
    except requests.HTTPError as e:
        if e.response is None or e.response.status_code != 404:
            _unsure.add((kind, slug))
        return ()
    except (requests.RequestException, ValueError):
        _unsure.add((kind, slug))
        return ()


def company_has_board(company: str) -> bool:
    """Whether any guessed Greenhouse/Lever board for this company exists (uses the cache, so after
    find_on_ats it costs no requests). A board that failed to load for any reason but "not found"
    counts as existing, so a network hiccup never marks a company as having no board."""
    pairs = [(kind, slug) for slug in _slug_candidates(company) for kind in ("greenhouse", "lever")]
    return any(_board(*pair) for pair in pairs) or any(pair in _unsure for pair in pairs)


def _norm(title: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", title.lower()))


# Words that make two otherwise identical titles different jobs ("Business Analyst" vs "Business
# Analyst II" is 91% similar, but it is another posting at another level).
_LEVEL_WORDS = {"i", "ii", "iii", "iv", "v", "1", "2", "3", "4", "5", "jr", "junior", "sr", "senior", "lead",
                "principal", "staff", "head", "chief", "intern", "internship", "trainee", "associate",
                "manager", "director", "vp", "assistant", "apprentice", "graduate", "fresher", "entry"}


def _same_level(a: str, b: str) -> bool:
    return not (set(a.split()) ^ set(b.split())) & _LEVEL_WORDS


def find_on_ats(company: str, title: str) -> Job | None:
    """Best-effort: guess the company's Greenhouse/Lever board and find the same title there."""
    want = _norm(title)
    best, best_ratio = None, 0.0
    for slug in _slug_candidates(company):
        for kind in ("greenhouse", "lever"):
            for job in _board(kind, slug):
                if not _same_level(want, _norm(job.title)):
                    continue
                ratio = SequenceMatcher(None, want, _norm(job.title)).ratio()
                if ratio > best_ratio:
                    best, best_ratio = job, ratio
        if best_ratio >= 0.97:
            break
    return best if best_ratio >= 0.88 else None
