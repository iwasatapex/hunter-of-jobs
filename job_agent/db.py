import sqlite3
from datetime import date, datetime

from .config import DB_PATH
from .models import Job

# Status lifecycle:
#   new -> filtered | needs_description | low_match | duplicate | error
#       -> manual (tailored PDF ready, no apply-by-email address: apply yourself)
#       -> ready  (email prepared, waiting: dry run or daily cap reached)
#       -> sent
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id            TEXT PRIMARY KEY,
  source        TEXT NOT NULL,
  company       TEXT NOT NULL,
  title         TEXT NOT NULL,
  location      TEXT,
  url           TEXT,
  description   TEXT,
  found_at      TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'new',
  score         INTEGER,
  match_notes   TEXT,
  apply_email   TEXT,
  resume_pdf    TEXT,
  email_subject TEXT,
  email_body    TEXT,
  sent_at       TEXT,
  error         TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS no_board (
  company    TEXT PRIMARY KEY,   -- lower-cased; no Greenhouse/Lever board found for it
  checked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen_emails (
  message_id TEXT PRIMARY KEY,
  seen_at    TEXT NOT NULL
);
"""


NO_BOARD_DAYS = 30  # look again after this long, in case the company starts using one


def no_board_recently(conn, company: str) -> bool:
    return conn.execute("SELECT 1 FROM no_board WHERE company = ? AND checked_at > datetime('now', ?)",
                        (company.strip().lower(), f"-{NO_BOARD_DAYS} days")).fetchone() is not None


def mark_no_board(conn, company: str) -> None:
    conn.execute("INSERT OR REPLACE INTO no_board (company, checked_at) VALUES (?, datetime('now'))",
                 (company.strip().lower(),))
    conn.commit()


def email_seen(conn, message_id: str) -> bool:
    return conn.execute("SELECT 1 FROM seen_emails WHERE message_id = ?", (message_id,)).fetchone() is not None


def mark_email_seen(conn, message_id: str) -> None:
    conn.execute("INSERT OR IGNORE INTO seen_emails VALUES (?, ?)",
                 (message_id, datetime.now().isoformat(timespec="seconds")))
    conn.commit()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def insert_job(conn, job: Job) -> bool:
    """Insert if unseen. Returns True when the job is new."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO jobs (id, source, company, title, location, url, description, found_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (job.id, job.source, job.company, job.title, job.location, job.url, job.description,
         datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    return cur.rowcount == 1


def update(conn, job_id: str, **fields) -> None:
    cols = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))
    conn.commit()


def by_status(conn, *statuses: str) -> list[sqlite3.Row]:
    marks = ",".join("?" * len(statuses))
    return conn.execute(
        f"SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY found_at", statuses
    ).fetchall()


def get(conn, job_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def all_jobs(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM jobs ORDER BY found_at DESC").fetchall()


def sent_today(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE status = 'sent' AND sent_at >= ?",
        (date.today().isoformat(),),
    ).fetchone()[0]


def already_handled(conn, company: str, title: str, exclude_id: str) -> bool:
    """Same company + title already tailored/sent from another source (e.g. LinkedIn and Greenhouse)."""
    return conn.execute(
        "SELECT 1 FROM jobs WHERE id != ? AND lower(company) = lower(?) AND lower(title) = lower(?)"
        " AND status IN ('sent', 'ready', 'manual', 'applied')",
        (exclude_id, company, title),
    ).fetchone() is not None


def email_already_used(conn, address: str, exclude_id: str, statuses: tuple[str, ...] = ("sent", "ready")) -> bool:
    marks = ",".join("?" * len(statuses))
    return conn.execute(
        f"SELECT 1 FROM jobs WHERE id != ? AND lower(apply_email) = lower(?) AND status IN ({marks})",
        (exclude_id, address, *statuses),
    ).fetchone() is not None


DONE = ("sent", "applied")  # you already applied; re-adding the job must not start it over


def status_counts(conn) -> dict[str, int]:
    return {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status")}
