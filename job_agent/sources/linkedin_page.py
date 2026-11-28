"""Fetch a LinkedIn job's public, logged-out page to get its full description.

Turned on with `sources.linkedin_alerts.fetch_pages` in config.yaml. It never logs in or
uses your account: it reads the same page anyone sees without signing in, one job at a
time, a few seconds apart. LinkedIn's terms don't allow automated access, and it often
blocks these requests; when it does, the rest of the run's jobs wait for the next run or
for you to paste their descriptions from the menu.
"""

import time

import requests
from bs4 import BeautifulSoup

from .ats import html_to_text

GUEST_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{id}"
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
           "Accept-Language": "en-US,en;q=0.8"}
DELAY = 4.0          # seconds between requests
GONE_NOTE = "LinkedIn no longer has this job's page (probably closed)."


class Blocked(Exception):
    """LinkedIn refused or changed the page; stop asking for the rest of this run."""


def _text(soup, selector: str) -> str:
    el = soup.select_one(selector)
    return " ".join(el.get_text(" ", strip=True).split()) if el else ""


def parse(html: str) -> dict | None:
    soup = BeautifulSoup(html, "html.parser")
    desc = soup.select_one("div.show-more-less-html__markup") or soup.select_one("div.description__text")
    if not desc:
        return None
    return {
        "title": _text(soup, "h2.top-card-layout__title") or _text(soup, "h1"),
        "company": _text(soup, "a.topcard__org-name-link") or _text(soup, "span.topcard__flavor"),
        "location": _text(soup, "span.topcard__flavor--bullet"),
        "description": html_to_text(desc.decode_contents()),
    }


def fetch_posting(job_id: str, session=requests) -> dict | None:
    """The job's title, company, location and description; None if the page is gone."""
    try:
        r = session.get(GUEST_URL.format(id=job_id), headers=HEADERS, timeout=20, allow_redirects=False)
    except requests.RequestException as e:
        raise Blocked(f"couldn't reach LinkedIn ({e})") from e
    if r.status_code in (404, 410):
        return None
    if r.status_code != 200:  # 429 / 999 = rate-limited, 3xx = sent to a login wall
        raise Blocked(f"LinkedIn answered HTTP {r.status_code}")
    posting = parse(r.text)
    if posting is None:
        raise Blocked("the page had no job description (LinkedIn may want a login, or changed its layout)")
    return posting


def fill_descriptions(conn, cfg, log, warn, ok, sleep=time.sleep, fetch=fetch_posting) -> int:
    """Fetch pages for LinkedIn jobs that still have no description. Returns how many were filled."""
    if not cfg.get("sources.linkedin_alerts.fetch_pages", False):
        return 0
    cap = int(cfg.get("sources.linkedin_alerts.max_pages_per_run", 40) or 0)
    rows = conn.execute(
        "SELECT * FROM jobs WHERE source = 'linkedin' AND status IN ('new', 'needs_description') "
        "AND (description IS NULL OR description = '') AND COALESCE(match_notes, '') != ? "
        "ORDER BY found_at DESC", (GONE_NOTE,)).fetchall()
    if not rows:
        return 0
    todo = rows[:cap] if cap else rows
    log(f"  🌐 reading {len(todo)} of {len(rows)} LinkedIn job pages (logged out, {DELAY:.0f}s apart)…")
    filled = 0
    for i, row in enumerate(todo):
        if i:
            sleep(DELAY)
        jid = row["id"].removeprefix("linkedin:")
        try:
            posting = fetch(jid)
        except Blocked as e:
            warn(f"    LinkedIn stopped answering: {e}. {len(todo) - i} jobs left for the next run "
                 f"or to paste from the menu.")
            break
        if posting is None:
            conn.execute("UPDATE jobs SET match_notes = ? WHERE id = ?", (GONE_NOTE, row["id"]))
            conn.commit()
            log(f"    ✗ gone: {row['title']} — {row['company']}")
            continue
        # The page's title and company also correct ones misread from the alert email. The
        # email's location stays: it says "(Remote)" / "(Hybrid)", the page's doesn't.
        conn.execute(
            "UPDATE jobs SET description = ?, title = ?, company = ?, location = ?, status = 'new', "
            "match_notes = NULL WHERE id = ?",
            (posting["description"], posting["title"] or row["title"], posting["company"] or row["company"],
             row["location"] or posting["location"], row["id"]))
        conn.commit()
        filled += 1
        renamed = f"  (was '{row['title']}')" if posting["title"] and posting["title"] != row["title"] else ""
        ok(f"    ✓ {posting['title'] or row['title']} — {posting['company'] or row['company']}{renamed}")
    log(f"  {filled} LinkedIn descriptions fetched")
    return filled
