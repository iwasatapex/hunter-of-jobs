import argparse
import hashlib
import sys
from pathlib import Path

from . import db, llm, pipeline, render, resume, ui
from .config import BASE_RESUME, OUTPUT_DIR, load_config
from .models import Job


def cmd_init_resume(args, cfg):
    data = resume.import_pdf(Path(args.pdf))
    preview = render.render(data, OUTPUT_DIR / "base_resume_preview.pdf", cfg.get("applying.page_format", "A4"),
                            cfg.get("resume.section_order"))
    print(f"Saved {BASE_RESUME}\nPreview: {preview}\n")
    print(f"  {len(data['experience'])} roles, {len(data['projects'])} projects, "
          f"{sum(len(s['items']) for s in data['skills'])} skills")
    print("\nIMPORTANT: open base_resume.json and check it. Every tailored resume is built from it, "
          "so fix anything the import got wrong.")


def cmd_run(args, cfg):
    ui.LIVE = args.live
    send = args.send or (not args.dry_run and not cfg.get("applying.dry_run", True))
    print(f"Model: {llm.describe()}")
    try:
        counts = pipeline.run(cfg, resume.load_base(), send=send, fetch=not args.no_fetch, limit=args.limit)
    finally:
        llm.release()  # the daily timer shouldn't leave 21 GB of model in RAM for 30 minutes
    print("\nSummary: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))


def cmd_send(args, cfg):
    n = pipeline.send_ready(db.connect(), cfg)
    print(f"Sent {n} application(s).")


def cmd_add(args, cfg):
    text = Path(args.description_file).read_text(encoding="utf-8") if args.description_file else sys.stdin.read()
    jid = "manual:" + hashlib.sha1(f"{args.company}|{args.title}|{args.url}".encode()).hexdigest()[:12]
    conn = db.connect()
    job = Job(id=jid, source="manual", company=args.company, title=args.title,
              location=args.location or "", url=args.url or "", description=text.strip())
    if not db.insert_job(conn, job):
        db.update(conn, jid, description=job.description, status="new")
    print(f"Added {jid}. It will be processed on the next `run` (or `run --no-fetch` now).")


def cmd_list(args, cfg):
    conn = db.connect()
    rows = db.by_status(conn, *args.status) if args.status else db.all_jobs(conn)
    if not rows:
        print("No jobs.")
        return
    for r in rows:
        score = f"{r['score']:>3}" if r["score"] is not None else "  -"
        print(f"[{r['status']:<17}] {score}  {r['company']} — {r['title']}  ({r['location'] or 'n/a'})")
        print(f"      id: {r['id']}")
        if r["apply_email"]:
            print(f"      email: {r['apply_email']}")
        print(f"      url: {r['url']}")
        if r["resume_pdf"]:
            print(f"      resume: {r['resume_pdf']}")
        if args.verbose and r["match_notes"]:
            print(f"      notes: {r['match_notes']}")
        if args.verbose and r["email_body"]:
            print(f"      subject: {r['email_subject']}\n      ---\n      "
                  + r["email_body"].replace("\n", "\n      ") + "\n      ---")
        if r["error"]:
            print(f"      error: {r['error']}")


def cmd_skip(args, cfg):
    conn = db.connect()
    for jid in args.ids:
        if db.get(conn, jid):
            db.update(conn, jid, status="skipped_by_user")
            print(f"Skipped {jid}")
        else:
            print(f"No job {jid}")


def cmd_check_email(args, cfg):
    from .mailer import check_gmail
    check_gmail(cfg)


def cmd_menu(args, cfg):
    from .menu import main_menu
    main_menu()


def main():
    p = argparse.ArgumentParser(prog="jobagent",
                                description="Find jobs, tailor your resume, apply. Run with no arguments for the menu.")
    sub = p.add_subparsers(dest="cmd")
    p.set_defaults(fn=cmd_menu)

    s = sub.add_parser("menu", help="interactive menu (the default)")
    s.set_defaults(fn=cmd_menu)

    s = sub.add_parser("check-email", help="test Gmail login and count LinkedIn alerts (sends nothing)")
    s.set_defaults(fn=cmd_check_email)

    s = sub.add_parser("init-resume", help="import your PDF resume as the base resume")
    s.add_argument("pdf")
    s.set_defaults(fn=cmd_init_resume)

    s = sub.add_parser("run", help="fetch, score, tailor, and (unless dry run) send")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--send", action="store_true", help="send even if config says dry_run")
    g.add_argument("--dry-run", action="store_true", help="don't send even if config allows it")
    s.add_argument("--no-fetch", action="store_true", help="only process jobs already in the database")
    s.add_argument("--limit", type=int, help="process at most N new jobs (useful for a first test)")
    s.add_argument("--live", action="store_true", help="stream the model's output to the terminal as it writes")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("send", help="send applications in 'ready' status (respects daily cap)")
    s.set_defaults(fn=cmd_send)

    s = sub.add_parser("add", help="add a job by hand (description from file or stdin)")
    s.add_argument("--company", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--url", default="")
    s.add_argument("--location", default="")
    s.add_argument("--description-file")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("list", help="show jobs")
    s.add_argument("--status", nargs="*", help="e.g. ready manual sent low_match error")
    s.add_argument("-v", "--verbose", action="store_true", help="show match notes and email text")
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("skip", help="don't send these job ids")
    s.add_argument("ids", nargs="+")
    s.set_defaults(fn=cmd_skip)

    args = p.parse_args()
    cfg = load_config()
    llm.configure(cfg)
    try:
        args.fn(args, cfg)
    except KeyboardInterrupt:
        print("\n⏹  Stopped. Everything finished so far is saved; the next run picks up where this left off.")
        raise SystemExit(130)
