import re
from datetime import date, datetime
from pathlib import Path

from . import db, llm, mailer, matcher, render, ui
from .config import OUTPUT_DIR, Config
from .llm import LLMError
from .sources import fetch_all
from .tailor import TailorError, tailor


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50]


def _pdf_path(job, candidate_name: str) -> Path:
    # Recruiters see this filename, so keep it clean: Asha_Rao_Resume_Paytm.pdf
    name = "_".join(re.findall(r"[A-Za-z0-9]+", candidate_name)) or "Resume"
    company = "".join(w.capitalize() for w in re.findall(r"[A-Za-z0-9]+", job["company"]))[:30]
    folder = OUTPUT_DIR / date.today().isoformat() / f"{_slug(job['company'])}__{_slug(job['title'])}"
    return folder / f"{name}_Resume_{company}.pdf"


def send_ready(conn, cfg: Config, log=None) -> int:
    """Send prepared applications, respecting the daily cap."""
    log = log or ui.step
    cap = int(cfg.get("applying.max_per_day", 10))
    sent = 0
    for job in db.by_status(conn, "ready"):
        if db.sent_today(conn) >= cap:
            log(f"  daily cap of {cap} reached; remaining applications stay 'ready'")
            break
        # Checked again here, not only when tailoring: "undo skip" can put back a job whose
        # address another application has emailed since.
        if db.email_already_used(conn, job["apply_email"], job["id"], statuses=("sent",)):
            db.update(conn, job["id"], status="manual", apply_email=None,
                      match_notes=(job["match_notes"] or "") + " | apply address already used for another application")
            log(f"  NOT SENT  {job['company']} — {job['title']}: {job['apply_email']} was already emailed; "
                "apply to this one yourself")
            continue
        try:
            mailer.send_application(cfg, job["apply_email"], job["email_subject"], job["email_body"],
                                    mailer.attachments_for(cfg, Path(job["resume_pdf"])))
        except Exception as e:
            db.update(conn, job["id"], error=f"send failed: {e}")
            log(f"  SEND FAILED  {job['company']} — {job['title']}: {e}")
            continue
        db.update(conn, job["id"], status="sent", sent_at=datetime.now().isoformat(timespec="seconds"), error=None)
        log(f"  SENT  {job['company']} — {job['title']}  ->  {job['apply_email']}")
        sent += 1
    return sent


NO_DESCRIPTION_NOTE = ("No public posting found for this job. Open the link, copy the description, "
                       "and paste it from the menu (Review → Need the job description).")


def free_checks(conn, cfg: Config, job, *, skip_prefilter: bool = False) -> str | None:
    """Checks that cost nothing (no model). Returns the status set, or None if the job should be scored."""
    if not skip_prefilter:
        reason = matcher.passes_prefilter(job, cfg)
        if reason:
            db.update(conn, job["id"], status="filtered", match_notes=reason)
            return "filtered"
    if not (job["description"] or "").strip():
        db.update(conn, job["id"], status="needs_description", match_notes=NO_DESCRIPTION_NOTE)
        return "needs_description"
    if db.already_handled(conn, job["company"], job["title"], job["id"]):
        db.update(conn, job["id"], status="duplicate")
        return "duplicate"
    return None


def process_job(conn, cfg: Config, job, base: dict, log=None, *,
                skip_prefilter: bool = False, force: bool = False) -> str:
    """Score, tailor and file one job. `force` tailors even below min_score (you asked for it);
    `skip_prefilter` bypasses the title/location keywords (for jobs you added yourself)."""
    log = log or ui.step
    status = free_checks(conn, cfg, job, skip_prefilter=skip_prefilter or force)
    if status:
        return status

    m = matcher.score(job, base, cfg)
    notes = "; ".join(m["reasons"])
    if m["missing_requirements"]:
        notes += " | missing: " + ", ".join(m["missing_requirements"])
    below = m["score"] < int(cfg.get("matching.min_score", 70)) or not m["should_apply"]
    if below and not force:
        db.update(conn, job["id"], status="low_match", score=m["score"], match_notes=notes)
        ui.warn(f"  ✗ poor fit (score {m['score']}): {m['reasons'][0] if m['reasons'] else ''}"[:200])
        return "low_match"
    if below:
        ui.warn(f"  score {m['score']} is below your minimum, tailoring anyway as you asked")

    name = cfg.get("candidate.name", "") or base["name"]
    tailored, subject, body = tailor(job, base, name)
    pdf = render.render(tailored, _pdf_path(job, name), cfg.get("applying.page_format", "A4"),
                        cfg.get("resume.section_order"))

    email = m["apply_email"]
    if email and db.email_already_used(conn, email, job["id"]):
        email = ""  # never email the same inbox twice; apply to this one by hand
        notes += " | apply address already used for another application"
    status = "ready" if email else "manual"
    db.update(conn, job["id"], status=status, score=m["score"], match_notes=notes, apply_email=email or None,
              resume_pdf=str(pdf), email_subject=subject, email_body=body, error=None)
    if email:
        ui.ok(f"  ✓ ready to email (score {m['score']}) → {email}")
    else:
        ui.ok(f"  ✓ tailored (score {m['score']}); no apply email, apply yourself at {job['url']}")
    ui.step(f"  📄 {pdf}")
    return status


def process_safely(conn, cfg: Config, job, base: dict, log=None, *, label: str = "", **kw) -> str:
    """process_job plus a header line and error capture, so one bad job never stops a run."""
    log = log or ui.step
    log("")
    log(f"▶ {label + ' ' if label else ''}{job['company']} — {job['title']}  ({job['location'] or 'n/a'})")
    if job["url"]:
        log(f"  {job['url']}")
    try:
        return process_job(conn, cfg, job, base, log=log, **kw)
    except (LLMError, TailorError) as e:
        db.update(conn, job["id"], status="error", error=str(e))
        ui.warn(f"  ✗ error: {e}"[:300])
        return "error"
    except Exception as e:  # e.g. the PDF couldn't be written; Ctrl+C and SystemExit still stop the run
        db.update(conn, job["id"], status="error", error=f"{type(e).__name__}: {e}")
        ui.warn(f"  ✗ unexpected error: {type(e).__name__}: {e}"[:300])
        return "error"


def run(cfg: Config, base: dict, *, send: bool, fetch: bool = True, limit: int | None = None, log=None) -> dict:
    log = log or ui.step
    conn = db.connect()
    counts: dict[str, int] = {}
    llm.reset_cloud()  # every run tries OpenRouter again, even after it stopped in an earlier one

    if fetch:
        log("Fetching jobs…")
        new = sum(db.insert_job(conn, j) for j in fetch_all(cfg, log=log))
        log(f"  {new} new jobs from company job boards\n")

    # Free checks run on everything; `limit` caps only jobs that actually reach the model.
    todo = []
    for job in db.by_status(conn, "new"):
        status = free_checks(conn, cfg, job)
        if status:
            counts[status] = counts.get(status, 0) + 1
        else:
            todo.append(job)
    waiting = len(todo)
    if limit:
        todo = todo[:limit]
    log(f"{counts.get('filtered', 0)} filtered by keywords, {counts.get('needs_description', 0)} need a "
        f"description, {counts.get('duplicate', 0)} duplicates; scoring {len(todo)} of {waiting} jobs…")
    for i, job in enumerate(todo, 1):
        status = process_safely(conn, cfg, job, base, log=log, label=f"[{i}/{len(todo)}]")
        counts[status] = counts.get(status, 0) + 1
    if waiting > len(todo):
        log(f"\n{waiting - len(todo)} more jobs are waiting; run again to score them.")

    if send:
        log("\nSending…")
        counts["sent"] = send_ready(conn, cfg, log=log)
    else:
        log("\nDry run: nothing sent. Review the results, then send the ones you approve.")
    return counts
