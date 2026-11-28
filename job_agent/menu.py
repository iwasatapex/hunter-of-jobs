"""Interactive menu — what `hunt` opens with no arguments.

Every screen is a numbered list: type the number (or letter) and press Enter.
Ctrl+C during a run stops it and comes back here; nothing already finished is lost.
"""

import hashlib
import os
import shutil
import subprocess
import webbrowser
from datetime import date, datetime
from pathlib import Path

import requests
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from . import apply, db, llm, mailer, pipeline, resume, settings, ui
from .config import OUTPUT_DIR, ROOT, load_config
from .models import Job
from .sources.linkedin_alerts import job_link

console = Console(highlight=False)

# status, label, colour — in the order the Review screen lists them
GROUPS = [
    ("ready", "Ready to email", "green"),
    ("manual", "Apply yourself (resume tailored, no email address)", "cyan"),
    ("needs_description", "Need the job description (LinkedIn/Indeed)", "yellow"),
    ("new", "Waiting to be scored", "magenta"),
    ("error", "Errors", "red"),
    ("low_match", "Skipped: poor fit", "white"),
    ("sent", "Sent", "blue"),
    ("applied", "You applied", "blue"),
    ("skipped_by_user", "Skipped by you", "white"),
]
LABEL = {s: label for s, label, _ in GROUPS}
STYLE = {s: style for s, _, style in GROUPS}


# ------------------------------------------------------------------ small input helpers

def _ask(prompt: str, choices: list[str], default: str | None = None, show_default: bool = True) -> str:
    hint = f" [dim]({default})[/]" if default and show_default else ""
    while True:
        try:
            raw = console.input(f"[bold]{prompt}[/]{hint}: ").strip().lower()
        except EOFError:  # Ctrl+D or end of piped input: leave this screen
            return next((c for c in ("q", "b", "n") if c in choices), choices[-1])
        if not raw and default:
            return default
        if raw in choices:
            return raw
        console.print(f"[red]Type one of: {escape(', '.join(choices))}[/]")


def _text(prompt: str, default: str = "", required: bool = False) -> str:
    hint = f" [dim]({escape(default)})[/]" if default else ""
    while True:
        try:
            raw = console.input(f"[bold]{prompt}[/]{hint}: ").strip()
        except EOFError:
            raw = ""
        if raw or not required:
            return raw or default
        console.print("[red]This one is required.[/]")


def _number(prompt: str, default: int, lo: int, hi: int) -> int:
    while True:
        raw = _text(prompt, str(default))
        if raw.isdigit() and lo <= int(raw) <= hi:
            return int(raw)
        console.print(f"[red]Enter a whole number from {lo} to {hi}.[/]")


def _confirm(prompt: str, default: bool = False) -> bool:
    return _ask(f"{prompt} ({'Y/n' if default else 'y/N'})", ["y", "n", "yes", "no"],
                "y" if default else "n", show_default=False) in ("y", "yes")


def _read_multiline(prompt: str) -> str:
    console.print(f"[bold]{prompt}[/]")
    console.print("[dim]Paste it, then type END on a new line and press Enter.[/]")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if line.strip().upper() == "END":
            break
        lines.append(line)
    return "\n".join(lines).strip()


def _menu(items) -> None:
    grid = Table.grid(padding=(0, 2))
    grid.add_column(justify="right", style="bold cyan")
    grid.add_column()
    grid.add_column(style="dim")
    for key, label, hint in items:
        grid.add_row(f" {key}", label, escape(hint))
    console.print(grid)


def _open(target: str) -> None:
    opener = shutil.which("xdg-open") or shutil.which("open")
    try:
        if opener:  # own session, so Ctrl+C here doesn't close the viewer
            subprocess.Popen([opener, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        else:
            webbrowser.open(target)
        console.print(f"[dim]Opened {escape(target)}[/]")
    except OSError as e:
        console.print(f"[red]Couldn't open it ({escape(str(e))}). Path: {escape(target)}[/]")


def _reveal(path: str) -> None:
    """Open the file manager with this file selected, so it can be dragged into an upload box."""
    try:
        subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                        "--object-path", "/org/freedesktop/FileManager1",
                        "--method", "org.freedesktop.FileManager1.ShowItems", f"['{Path(path).as_uri()}']", ""],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True)
        console.print(f"[dim]Showing {escape(Path(path).name)} in the file manager[/]")
    except (OSError, subprocess.SubprocessError):
        _open(str(Path(path).parent))


def _apply_log(msg: str) -> None:
    console.print(f"[dim]{escape(msg)}[/]")


def _ask_applied() -> str:
    return _ask("In the browser: finish anything left, solve any captcha, click Submit.   "
                "y = I applied   s = skip   n = later   q = stop", ["y", "s", "n", "q"], "n")


def _copy(text: str) -> bool:
    """Put text on the clipboard, for sites that only offer a paste box."""
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text, text=True, timeout=5, check=True)
                return True
            except (OSError, subprocess.SubprocessError):
                continue
    return False


def _start_applying_manual(r) -> str:
    """Fallback: open the job page and show the tailored resume, ready to drag in."""
    console.print("[bold]Opening the job page and your tailored resume…[/]")
    if r["url"]:
        _open(job_link(r["url"]))
    if r["resume_pdf"] and Path(r["resume_pdf"]).exists():
        _reveal(r["resume_pdf"])
        console.print(f"[dim]Upload this file when the site asks for a resume: {escape(r['resume_pdf'])}[/]")
    if r["email_body"]:
        if _copy(r["email_body"]):
            console.print("[dim]The cover-letter text is on your clipboard; paste it where the site asks.[/]")
        else:
            console.print("[dim]If there's a cover-letter box, the email text above fits it.[/]")
    return _ask_applied()


def _start_applying(cfg, r, session=None) -> str:
    """Prefill the application form in a visible browser, then ask what happened.

    The captcha and the Submit click stay with you: Greenhouse and Lever both run
    bot checks, and a scripted submit would be blocked or thrown out. Returns
    y (applied), s (skip), n (later) or q (stop)."""
    if not apply.prefillable(r):
        return _start_applying_manual(r)

    if session is not None:
        try:
            report = session.fill(r, resume.load_base())
        except Exception as e:  # a closed window, a dead page, a site change: fall back, never crash
            console.print(f"[yellow]Autofill failed: {escape(str(e))}[/]")
            return _start_applying_manual(r)
        console.print(escape(apply.describe(report)))
        return _ask_applied()

    if apply.available(cfg):
        try:
            with apply.Session(cfg, log=_apply_log) as own:
                return _start_applying(cfg, r, own)
        except apply.ApplyError as e:
            console.print(f"[yellow]{escape(str(e))}[/]")
            console.print("[dim]Opening the page and the PDF instead.[/]")
    else:
        console.print("[dim]Autofill is off (or Playwright isn't installed), so opening the page and PDF.[/]")
    return _start_applying_manual(r)


def _mark_applied(conn, job_id: str) -> None:
    db.update(conn, job_id, status="applied", sent_at=datetime.now().isoformat(timespec="seconds"))
    console.print("[green]Marked as applied. Good luck![/]")


def _apply_loop(conn, cfg, rows, session) -> int:
    done = 0
    for i, r in enumerate(rows, 1):
        console.print(f"\n[bold cyan]Job {i} of {len(rows)}[/]")
        _print_job(r)
        c = _start_applying(cfg, r, session)
        if c == "y":
            _mark_applied(conn, r["id"])
            done += 1
        elif c == "s":
            db.update(conn, r["id"], status="skipped_by_user")
            console.print("[dim]Skipped.[/]")
        elif c == "q":
            break
    return done


def _apply_queue(cfg) -> None:
    """Go through every tailored job you still have to apply to yourself, best score first."""
    conn = db.connect()
    rows = sorted(db.by_status(conn, "manual"), key=lambda r: -(r["score"] or 0))
    if not rows:
        console.print("[yellow]No tailored jobs are waiting for you to apply. Choose 1 to find more.[/]")
        return
    if apply.available(cfg) and any(apply.prefillable(r) for r in rows):
        try:
            with apply.Session(cfg, log=_apply_log) as session:
                done = _apply_loop(conn, cfg, rows, session)
            console.print(f"\n[bold]{done} marked as applied this time.[/]")
            return
        except apply.ApplyError as e:
            console.print(f"[yellow]{escape(str(e))}[/]")
            console.print("[dim]Opening pages by hand instead.[/]")
    done = _apply_loop(conn, cfg, rows, None)
    console.print(f"\n[bold]{done} marked as applied this time.[/]")


def _reload():
    cfg = load_config()
    llm.configure(cfg)
    return cfg


def _guarded(fn, *args) -> None:
    """Run one menu action; Ctrl+C or a fatal error returns to the menu instead of quitting."""
    try:
        fn(*args)
    except KeyboardInterrupt:
        console.print("\n[yellow]⏹ Stopped. Everything finished so far is saved.[/]")
    except SystemExit as e:
        if e.code not in (None, 0):
            console.print(f"[red]{escape(str(e.code))}[/]")
    except Exception as e:  # a bug or a network failure shouldn't close the app
        console.print(f"[red]Something went wrong: {escape(type(e).__name__)}: {escape(str(e))}[/]\n"
                      "[dim]Finished work is saved. Run `hunt` from a terminal to see the full error.[/]")


# ------------------------------------------------------------------ main screen

def _header(cfg) -> dict:
    conn = db.connect()
    counts = db.status_counts(conn)
    dry = bool(cfg.get("applying.dry_run", True))
    mode = ("[bold yellow]DRY RUN[/] [dim]— finds and tailors, never sends on its own[/]" if dry
            else "[bold red]AUTO-SEND[/] [dim]— emails applications that give an apply address[/]")
    gmail = "[green]connected[/]" if cfg.gmail_address and cfg.gmail_app_password else "[red]not set up[/]"
    shown = [(s, n) for s in ("ready", "manual", "needs_description", "new", "error") if (n := counts.get(s))]
    stats = ("   ".join(f"[{STYLE[s]}]{n} {LABEL[s].split(' (')[0].lower()}[/]" for s, n in shown)
             or "[dim]nothing waiting for you[/]")
    cap = cfg.get("applying.max_per_day", 10)

    if counts.get("ready"):
        tip = "→ [bold]3[/] review the emails, then [bold]4[/] send them"
    elif counts.get("manual"):
        tip = "→ [bold]a[/] apply now: prefills Greenhouse/Lever forms, opens the rest with your resume ready"
    elif counts.get("needs_description"):
        tip = "→ [bold]3[/] review: paste descriptions for LinkedIn/Indeed jobs to tailor them"
    elif counts.get("new"):
        tip = "→ [bold]2[/] score the jobs that are waiting"
    else:
        tip = "→ [bold]1[/] find jobs"

    body = (f"[bold]{escape(str(cfg.get('candidate.name', '')))}[/]   model [cyan]{escape(llm.describe())}[/]"
            f"   Gmail {gmail}\nMode: {mode}\n{stats}   [dim]· sent today {db.sent_today(conn)}/{cap}[/]\n{tip}")
    console.print(Panel(body, title="[bold]Hunter of Jobs[/]", border_style="cyan", expand=False))
    return counts


def main_menu() -> None:
    while True:
        cfg = _reload()
        console.print()
        counts = _header(cfg)
        limit = int(cfg.get("run.limit", 3) or 0)
        items = [
            ("1", "Find new jobs and tailor resumes",
             f"LinkedIn/Indeed alerts + job boards, then score {limit or 'all'}"),
            ("2", "Score jobs already found", f"{counts.get('new', 0)} waiting, no fetching"),
            ("3", "Review results", "open resumes and links, apply, skip, paste descriptions"),
            ("4", "Send ready applications", f"{counts.get('ready', 0)} ready"),
            ("5", "Add a job by hand", "paste any job description"),
            ("6", "Check Gmail connection", ""),
            ("7", "Settings", ""),
            ("8", "Open resumes folder", ""),
            ("9", "Find, tailor and send", f"option 1, then email every ready job (limit {cfg.get('applying.max_per_day', 10)}/day)"),
            ("a", "Apply now", f"{counts.get('manual', 0)} tailored: prefilled on Greenhouse/Lever, opened elsewhere"),
            ("m", "Switch model", f"now {llm.describe()}"),
            ("q", "Quit", ""),
        ]
        _menu(items)
        try:
            choice = _ask("Choose", [k for k, *_ in items])
        except KeyboardInterrupt:
            choice = "q"
        if choice == "q":
            console.print("\n[dim]Bye. Type [bold]hunt[/] any time to come back.[/]")
            return
        _guarded(ACTIONS[choice], cfg)


# ------------------------------------------------------------------ 1 / 2: runs

def _summary(counts: dict) -> None:
    order = ["ready", "manual", "needs_description", "low_match", "error", "sent", "duplicate", "filtered"]
    names = {**{s: LABEL[s].split(" (")[0].lower() for s in LABEL}, "duplicate": "duplicates",
             "filtered": "filtered by keywords"}
    parts = [f"[{STYLE.get(s, 'white')}]{counts[s]} {names[s]}[/]" for s in order if counts.get(s)]
    console.print(Panel("   ".join(parts) or "nothing new", title="This run", border_style="cyan", expand=False))


def _run(cfg, fetch: bool) -> None:
    if not fetch and not db.status_counts(db.connect()).get("new"):
        console.print("[yellow]No jobs are waiting. Choose 1 to fetch new ones.[/]")
        return
    dry = bool(cfg.get("applying.dry_run", True))
    if not dry and not _confirm("Auto-send is ON: matching jobs with an apply address will be emailed. "
                                "Continue?", False):
        return
    ui.LIVE = bool(cfg.get("run.live", True))
    console.print("[dim]Ctrl+C stops at any point and comes back here; finished work is kept.[/]\n")
    counts = pipeline.run(cfg, resume.load_base(), send=not dry, fetch=fetch,
                          limit=int(cfg.get("run.limit", 3) or 0))
    console.print()
    _summary(counts)
    if (counts.get("ready") or counts.get("manual")) and _confirm("Review the new results now?", True):
        _review(cfg)


def _run_and_send(cfg) -> None:
    """Fetch, score, tailor, then email every ready job in one go, even in dry-run mode."""
    if not (cfg.gmail_address and cfg.gmail_app_password):
        console.print("[red]Gmail isn't set up, so nothing can be sent. Add it to .env first.[/]")
        return
    conn = db.connect()
    cap = int(cfg.get("applying.max_per_day", 10))
    left = max(0, cap - db.sent_today(conn))
    waiting = len(db.by_status(conn, "ready"))
    console.print(f"[yellow]This finds and tailors new jobs, then emails every job that ends up ready "
                  f"from {escape(cfg.gmail_address)}, up to {left} more today."
                  + (f" That includes {waiting} already ready from earlier runs." if waiting else "")
                  + " You won't get to review the emails first.[/]")
    if not _confirm("Start?", False):
        return
    ui.LIVE = bool(cfg.get("run.live", True))
    console.print("[dim]Ctrl+C stops at any point and comes back here; finished work is kept.[/]\n")
    counts = pipeline.run(cfg, resume.load_base(), send=True, fetch=True,
                          limit=int(cfg.get("run.limit", 3) or 0))
    console.print()
    _summary(counts)


def _process(cfg, job_id: str, **kw) -> None:
    conn = db.connect()
    ui.LIVE = bool(cfg.get("run.live", True))
    console.print("[dim]Ctrl+C stops and comes back here.[/]")
    try:
        status = pipeline.process_safely(conn, cfg, db.get(conn, job_id), resume.load_base(), **kw)
    except KeyboardInterrupt:
        console.print("\n[yellow]⏹ Stopped.[/]")
        return
    console.print(f"\nResult: [{STYLE.get(status, 'white')}]{LABEL.get(status, status)}[/]")


# ------------------------------------------------------------------ 3: review

def _review(cfg) -> None:
    while True:
        counts = db.status_counts(db.connect())
        groups = [(s, label, style) for s, label, style in GROUPS if counts.get(s)]
        if not groups:
            console.print("[yellow]Nothing to review yet. Choose 1 to find jobs.[/]")
            return
        console.print("\n[bold]Review[/]")
        items = [(str(i), f"[{style}]{label}[/]", str(counts[s])) for i, (s, label, style) in enumerate(groups, 1)]
        _menu(items + [("b", "Back", "")])
        choice = _ask("Choose", [k for k, *_ in items] + ["b"])
        if choice == "b":
            return
        _review_group(cfg, groups[int(choice) - 1][0])


def _next_step(r) -> str:
    return {
        "ready": f"email → {r['apply_email']}",
        "manual": "apply on the website",
        "needs_description": "paste description",
        "new": "score it",
        "error": "retry",
        "low_match": "tailor anyway?",
        "sent": f"sent {(r['sent_at'] or '')[:10]}",
        "applied": f"applied {(r['sent_at'] or '')[:10]}",
        "skipped_by_user": "undo skip?",
    }.get(r["status"], "")


def _review_group(cfg, status: str) -> None:
    while True:
        rows = db.by_status(db.connect(), status)
        if not rows:
            return
        rows = sorted(rows, key=lambda r: (r["score"] is None, -(r["score"] or 0)))
        table = Table(title=LABEL[status], title_style=f"bold {STYLE[status]}", expand=False)
        for col, justify in (("#", "right"), ("Score", "right"), ("Company", "left"), ("Title", "left"),
                             ("Location", "left"), ("Next step", "left")):
            table.add_column(col, justify=justify, style="bold cyan" if col == "#" else None)
        for i, r in enumerate(rows, 1):
            table.add_row(str(i), "" if r["score"] is None else str(r["score"]), escape(r["company"]),
                          escape(r["title"]), escape(r["location"] or ""), escape(_next_step(r)))
        console.print(table)
        choice = _ask("Job number to open (b = back)", [str(i) for i in range(1, len(rows) + 1)] + ["b"])
        if choice == "b":
            return
        _job_detail(cfg, rows[int(choice) - 1]["id"])


def _print_job(r) -> None:
    s = r["status"]
    lines = [f"[bold]{escape(r['title'])}[/] — {escape(r['company'])}  [dim]({escape(r['location'] or 'n/a')})[/]",
             f"Status: [{STYLE.get(s, 'white')}]{LABEL.get(s, s)}[/]"
             + (f"   Score: [bold]{r['score']}[/]/100" if r["score"] is not None else "")]
    if r["url"]:
        lines.append(f"Link: {escape(job_link(r['url']))}")
    if r["apply_email"]:
        lines.append(f"Apply email: [green]{escape(r['apply_email'])}[/]")
    if r["resume_pdf"]:
        lines.append(f"Resume: {escape(r['resume_pdf'])}")
    if r["match_notes"]:
        why, _, missing = r["match_notes"].partition(" | missing: ")
        lines.append(f"\n[bold]Why:[/] {escape(why)}")
        if missing:
            lines.append(f"[bold]Missing:[/] {escape(missing)}")
    if r["error"]:
        lines.append(f"\n[red]Error:[/] {escape(r['error'][:600])}")
    console.print(Panel("\n".join(lines), border_style=STYLE.get(s, "white"), expand=False))
    if r["email_body"]:
        console.print(Panel(escape(r["email_body"]), title=escape(r["email_subject"] or "Email"),
                            border_style="dim", expand=False))


def _actions_for(r) -> list[tuple[str, str]]:
    s, acts = r["status"], []
    if r["resume_pdf"] and Path(r["resume_pdf"]).exists():
        acts.append(("o", "open resume"))
    if r["url"]:
        acts.append(("l", "open job link"))
    if s == "needs_description":
        acts.append(("p", "paste description & tailor"))
    if s in ("error", "new") and r["description"]:
        acts.append(("r", "score & tailor now"))
    if s in ("low_match", "skipped_by_user") and r["description"]:
        acts.append(("t", "tailor anyway"))
    if s == "manual":
        acts.append(("n", "apply now (prefilled)"))
        acts.append(("a", "I applied"))
    if s in ("ready", "manual", "needs_description", "new", "error"):
        acts.append(("s", "skip"))
    if s == "skipped_by_user":
        acts.append(("u", "undo skip"))
    return acts + [("b", "back")]


def _job_detail(cfg, job_id: str) -> None:
    while True:
        conn = db.connect()
        r = db.get(conn, job_id)
        if r is None:
            return
        console.print()
        _print_job(r)
        actions = _actions_for(r)
        console.print("  ".join(f"[bold cyan]{k}[/] {label}" for k, label in actions))
        choice = _ask("Action", [k for k, _ in actions])
        if choice == "b":
            return
        if choice == "o":
            _open(r["resume_pdf"])
        elif choice == "l":
            _open(job_link(r["url"]))
        elif choice == "p":
            text = _read_multiline("Job description:")
            if not text:
                console.print("[yellow]Nothing pasted.[/]")
                continue
            if len(text) < 150 and not _confirm(f"Only {len(text)} characters. Is that the whole description?"):
                continue
            db.update(conn, job_id, description=text, status="new", error=None)
            _process(cfg, job_id, skip_prefilter=True)
        elif choice == "r":
            _process(cfg, job_id, skip_prefilter=True)
        elif choice == "t":
            _process(cfg, job_id, force=True)
        elif choice == "n":
            c = _start_applying(cfg, r)
            if c == "y":
                _mark_applied(conn, job_id)
                return
            if c == "s":
                db.update(conn, job_id, status="skipped_by_user")
                console.print("[dim]Skipped.[/]")
                return
        elif choice == "a":
            _mark_applied(conn, job_id)
            return
        elif choice == "s":
            db.update(conn, job_id, status="skipped_by_user")
            console.print("[dim]Skipped. It won't be sent or shown as to-do.[/]")
            return
        elif choice == "u":
            if r["resume_pdf"]:
                status = "ready" if r["apply_email"] else "manual"
            else:
                status = "new" if (r["description"] or "").strip() else "needs_description"
            db.update(conn, job_id, status=status)
            console.print(f"[green]Restored to: {LABEL.get(status, status)}[/]")


# ------------------------------------------------------------------ 4: send

def _send(cfg) -> None:
    conn = db.connect()
    rows = db.by_status(conn, "ready")
    if not rows:
        console.print("[yellow]Nothing is ready to email. Jobs land here when the posting gives an "
                      "apply-by-email address.[/]")
        return
    cap = int(cfg.get("applying.max_per_day", 10))
    left = max(0, cap - db.sent_today(conn))
    table = Table(title="Ready to email", title_style="bold green", expand=False)
    for col in ("#", "Company", "Title", "To", "Attachments"):
        table.add_column(col)
    for i, r in enumerate(rows, 1):
        try:
            files = ", ".join(p.name for p in mailer.attachments_for(cfg, Path(r["resume_pdf"])))
        except RuntimeError as e:
            files = f"problem: {e}"
        table.add_row(str(i), escape(r["company"]), escape(r["title"]), escape(r["apply_email"]), escape(files))
    console.print(table)
    if left == 0:
        console.print(f"[yellow]Today's limit of {cap} emails is reached. Try again tomorrow, "
                      f"or raise it in Settings.[/]")
        return
    n = min(left, len(rows))
    if _confirm(f"Send {n} application email(s) from {cfg.gmail_address} now?", False):
        sent = pipeline.send_ready(conn, cfg)
        console.print(f"[green]Sent {sent}.[/] Copies are in your Gmail Sent folder.")


# ------------------------------------------------------------------ 5: add by hand

def _add_job(cfg) -> None:
    console.print("\n[bold]Add a job[/] [dim](from LinkedIn, Indeed, Naukri, a company site, anywhere)[/]")
    company = _text("Company", required=True)
    title = _text("Job title", required=True)
    location = _text("Location (optional)")
    url = _text("Link to the posting (optional)")
    text = _read_multiline("Job description:")
    if not text:
        console.print("[yellow]No description pasted, so nothing was added.[/]")
        return
    job_id = "manual:" + hashlib.sha1(f"{company}|{title}|{url}".encode()).hexdigest()[:12]
    conn = db.connect()
    existing = db.get(conn, job_id)
    if existing and existing["status"] in db.DONE:
        console.print(f"[yellow]You already applied to this job ({LABEL[existing['status']].lower()} "
                      f"{(existing['sent_at'] or '')[:10]}), so it wasn't added again.[/]")
        return
    job = Job(id=job_id, source="manual", company=company, title=title, location=location, url=url,
              description=text)
    if not db.insert_job(conn, job):
        db.update(conn, job_id, description=text, status="new", error=None)
    console.print("[green]Added.[/]")
    if _confirm("Score and tailor it now?", True):
        _process(cfg, job_id, skip_prefilter=True)


# ------------------------------------------------------------------ 6 / 8: small things

def _check_gmail(cfg) -> None:
    console.print("[dim]Logging in to Gmail (reads only, sends nothing)…[/]")
    mailer.check_gmail(cfg, out=lambda line: console.print(escape(line)))


def _open_folder(cfg) -> None:
    today = OUTPUT_DIR / date.today().isoformat()
    _open(str(today if today.exists() else OUTPUT_DIR))


# ------------------------------------------------------------------ 7: settings

def _settings_menu(cfg) -> None:
    while True:
        cfg = _reload()
        dry = bool(cfg.get("applying.dry_run", True))
        limit = int(cfg.get("run.limit", 3) or 0)
        live = bool(cfg.get("run.live", True))
        min_score = int(cfg.get("matching.min_score", 70))
        per_day = int(cfg.get("applying.max_per_day", 10))
        attach = str(cfg.get("applying.attach", "tailored"))
        items = [
            ("1", "Sending mode", "DRY RUN (never sends on its own)" if dry else "AUTO-SEND"),
            ("2", "Jobs to score + tailor per run", str(limit) if limit else "all"),
            ("3", "Watch the model write live", "on" if live else "off"),
            ("4", "Minimum match score", str(min_score)),
            ("5", "Max emails per day", str(per_day)),
            ("6", "Resume attached to emails", attach),
            ("7", "Models", llm.describe()),
            ("8", "Edit everything else in config.yaml", "titles, locations, job boards…"),
            ("b", "Back", ""),
        ]
        console.print("\n[bold]Settings[/] [dim](saved to config.yaml right away)[/]")
        _menu(items)
        c = _ask("Choose", [k for k, *_ in items])
        if c == "b":
            return
        if c == "1":
            if dry:
                console.print(f"[yellow]Auto-send emails applications by itself whenever a posting gives an "
                              f"apply address, up to {per_day} a day. The local model's fact-check can miss "
                              f"things, so review a few dry runs first.[/]")
                if _confirm("Turn on auto-send?", False):
                    settings.set_value("applying", "dry_run", False)
            else:
                settings.set_value("applying", "dry_run", True)
        elif c == "2":
            settings.set_value("run", "limit", _number("Jobs per run (0 = all)", limit, 0, 100))
        elif c == "3":
            settings.set_value("run", "live", not live)
        elif c == "4":
            settings.set_value("matching", "min_score", _number("Minimum score (0-100)", min_score, 0, 100))
        elif c == "5":
            settings.set_value("applying", "max_per_day", _number("Max emails per day", per_day, 1, 50))
        elif c == "6":
            current = {"tailored": "t", "original": "o", "both": "a"}.get(attach, "t")
            pick = _ask("t = tailored only, o = your original PDF only, a = attach both", ["t", "o", "a"], current)
            settings.set_value("applying", "attach", {"t": "tailored", "o": "original", "a": "both"}[pick])
        elif c == "7":
            _choose_model(cfg)
        elif c == "8":
            path = ROOT / "config.yaml"
            if shutil.which("code"):
                subprocess.Popen(["code", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                console.print("[dim]Opened config.yaml in VS Code. Save it there; changes apply right away.[/]")
            else:
                _open(str(path))


def _ollama_names(cfg) -> list[str]:
    base = str(cfg.get("llm.ollama_url", "http://localhost:11434")).rstrip("/")
    try:
        return [m["name"] for m in requests.get(f"{base}/api/tags", timeout=5).json().get("models", [])
                if "embed" not in m["name"]]
    except (requests.RequestException, ValueError):
        console.print("[yellow]Ollama isn't reachable, so its models can't be listed.[/]")
        return []


def _choose_model(cfg) -> None:
    while True:
        cfg = _reload()
        provider = cfg.get("llm.provider", "ollama")
        claude = provider == "claude"
        main = (llm.CLAUDE_MODEL if claude else
                f"{cfg.get('llm.openrouter_model', '')} via OpenRouter, then {cfg.get('llm.model', '')} locally"
                if provider == "openrouter" else str(cfg.get("llm.model", "")))
        items = [("1", "Main model", f"{main}  (scores jobs, tailors resumes, fact-checks)")]
        if not claude:
            em = str(cfg.get("llm.email_model", "") or "")
            items.append(("2", "Email-reading model", f"{em or 'same as main'}  (backup: reads alert emails in an unfamiliar layout)"))
        console.print("\n[bold]Models[/] [dim](saved to config.yaml right away)[/]")
        _menu(items + [("b", "Back", "")])
        c = _ask("Choose", [k for k, *_ in items] + ["b"])
        if c == "b":
            return
        if c == "1":
            _pick_main_model(cfg)
        else:
            _pick_email_model(cfg)


def _pick_main_model(cfg) -> None:
    names = _ollama_names(cfg)
    provider, current = cfg.get("llm.provider", "ollama"), cfg.get("llm.model", "")
    items = [(str(i), escape(n), "local, free" + ("  ← in use" if provider == "ollama" and n == current else ""))
             for i, n in enumerate(names, 1)]
    items.append((str(len(names) + 1), f"Claude ({llm.CLAUDE_MODEL})",
                  "API, needs ANTHROPIC_API_KEY in .env" + ("  ← in use" if provider == "claude" else "")))
    cloud = str(cfg.get("llm.openrouter_model", "") or llm._settings["openrouter_model"])
    items.append((str(len(names) + 2), f"OpenRouter ({escape(cloud)})",
                  f"cloud, then {cfg.get('llm.model', '')} locally when it stops"
                  + ("  ← in use" if provider == "openrouter" else "")))
    console.print("\n[bold]Main model[/] [dim](scores jobs, tailors resumes and fact-checks them; also "
                  "reads alert emails unless an email-reading model is set)[/]")
    _menu(items + [("b", "Back", "")])
    c = _ask("Choose", [k for k, *_ in items] + ["b"])
    if c == "b":
        return
    if int(c) <= len(names):
        settings.set_value("llm", "provider", "ollama")
        settings.set_value("llm", "model", names[int(c) - 1])
    elif int(c) == len(names) + 2:
        if not os.environ.get("OPENROUTER_API_KEY"):
            console.print("[yellow]There's no OPENROUTER_API_KEY in .env yet; add it before the next run.[/]")
        model = _text("OpenRouter model id", cloud)
        settings.set_value("llm", "provider", "openrouter")
        settings.set_value("llm", "openrouter_model", model)
    else:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            console.print("[yellow]There's no ANTHROPIC_API_KEY in .env yet; add it before the next run.[/]")
        settings.set_value("llm", "provider", "claude")


def _pick_email_model(cfg) -> None:
    names = _ollama_names(cfg)
    current = str(cfg.get("llm.email_model", "") or "")
    items = [(str(i), escape(n), "← in use" if n == current else "") for i, n in enumerate(names, 1)]
    items.append(("s", "Same as main model", "← in use" if not current else ""))
    console.print("\n[bold]Email-reading model[/] [dim](backup only: reads a LinkedIn or Indeed alert "
                  "email whose layout the built-in reader doesn't know. A small, fast model fits here.)[/]")
    _menu(items + [("b", "Back", "")])
    c = _ask("Choose", [k for k, *_ in items] + ["b"])
    if c == "b":
        return
    settings.set_value("llm", "email_model", "" if c == "s" else names[int(c) - 1])


ACTIONS = {
    "1": lambda cfg: _run(cfg, fetch=True),
    "2": lambda cfg: _run(cfg, fetch=False),
    "3": _review,
    "4": _send,
    "5": _add_job,
    "6": _check_gmail,
    "7": _settings_menu,
    "8": _open_folder,
    "9": _run_and_send,
    "a": _apply_queue,
    "m": _choose_model,
}
