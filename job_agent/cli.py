import argparse
import hashlib
import sys
from datetime import datetime
from pathlib import Path

from . import apply as apply_mod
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
    existing = db.get(conn, jid)
    if existing and existing["status"] in db.DONE:
        raise SystemExit(f"You already applied to this job ({existing['status']} "
                         f"{(existing['sent_at'] or '')[:10]}), so it wasn't added again: {jid}")
    job = Job(id=jid, source="manual", company=args.company, title=args.title,
              location=args.location or "", url=args.url or "", description=text.strip())
    if not db.insert_job(conn, job):
        db.update(conn, jid, description=job.description, status="new", error=None)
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


def cmd_apply(args, cfg):
    conn = db.connect()
    if args.job:
        row = db.get(conn, args.job)
        if row is None:
            raise SystemExit(f"No job {args.job}")
        rows = [row]
    else:
        rows = sorted(db.by_status(conn, "manual"), key=lambda r: -(r["score"] or 0))
    if not rows:
        print("Nothing to apply to: no tailored jobs are waiting in 'manual' status.")
        return

    base = resume.load_base()
    if args.dry_run:
        for r in rows:
            p = apply_mod.plan(r, base, cfg)
            print(f"\n{r['company']} — {r['title']}\n  url: {p['url']}")
            if not apply_mod.prefillable(r):
                print("  not a Greenhouse/Lever form; the assistant will open it for you by hand")
                continue
            for key, value in p["answers"].items():
                print(f"  {key.replace('_', ' '):<20} {value}")
            if p["resume"]:
                print(f"  {'resume':<20} {p['resume']}")
            if p["cover_letter"]:
                print(f"  {'cover letter':<20} yes, from your tailored email")
        return

    rows = [r for r in rows if apply_mod.prefillable(r)]
    if not rows:
        print("None of these jobs are on Greenhouse or Lever, so there is no form to prefill.")
        print("Use the menu's 'Apply now' to open them one by one.")
        return
    if not sys.stdin.isatty():
        raise SystemExit("`hunt apply` is interactive; run it in a terminal, or use --dry-run.")

    try:
        with apply_mod.Session(cfg, log=print) as session:
            for r in rows:
                print(f"\n{r['company']} — {r['title']}")
                try:
                    report = session.fill(r, base)
                except Exception as e:  # closed window, dead page, site change
                    print(f"Couldn't prefill this one: {e}")
                    continue
                print(apply_mod.describe(report))
                answer = input("y = I applied   s = skip   n = later   q = stop: ").strip().lower()
                if answer == "y":
                    db.update(conn, r["id"], status="applied",
                              sent_at=datetime.now().isoformat(timespec="seconds"))
                    print("Marked as applied.")
                elif answer == "s":
                    db.update(conn, r["id"], status="skipped_by_user")
                    print("Skipped.")
                elif answer == "q":
                    break
    except apply_mod.ApplyError as e:
        raise SystemExit(f"Couldn't start the browser: {e}")


def cmd_check_email(args, cfg):
    from .mailer import check_gmail
    check_gmail(cfg)


def cmd_menu(args, cfg):
    from .menu import main_menu
    main_menu()


def main():
    p = argparse.ArgumentParser(prog="hunt",
                                description="Find jobs, tailor your resume, apply. Run with no arguments for the menu.")
    sub = p.add_subparsers(dest="cmd")
    p.set_defaults(fn=cmd_menu)

    s = sub.add_parser("menu", help="interactive menu (the default)")
    s.set_defaults(fn=cmd_menu)

    s = sub.add_parser("check-email", help="test Gmail login and count LinkedIn/Indeed alerts (sends nothing)")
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

    s = sub.add_parser("apply", help="prefill an application form in your browser (you click Submit)")
    s.add_argument("job", nargs="?", help="job id; default: every tailored job waiting for you")
    s.add_argument("--dry-run", action="store_true", help="show what would be filled, open nothing")
    s.set_defaults(fn=cmd_apply)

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
