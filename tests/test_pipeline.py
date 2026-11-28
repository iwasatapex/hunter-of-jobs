from pathlib import Path

import pytest

from job_agent import db, matcher, pipeline, render
from job_agent.models import Job

CFG = {
    "search": {"target_titles": ["Data Analyst"], "exclude_title_words": [], "locations": [],
               "exclude_companies": []},
    "matching": {"min_score": 65},
    "candidate": {"name": "Asha Rao"},
}
BASE = {"name": "Asha Rao"}


class FakeCfg:
    def get(self, dotted, default=None):
        node = CFG
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.sqlite3")
    scored = []

    def fake_score(job, base, cfg):
        scored.append(job["id"])
        score = 40 if "Weak" in job["company"] else 80
        return {"score": score, "should_apply": score >= 65, "reasons": ["r"], "missing_requirements": [],
                "apply_email": "", "apply_email_quote": ""}

    monkeypatch.setattr(matcher, "score", fake_score)
    monkeypatch.setattr(pipeline, "tailor", lambda job, base, name: ({"name": name}, "Subject", "Body"))
    monkeypatch.setattr(render, "render", lambda resume, path, *a, **k: Path("/tmp/fake.pdf"))
    return scored


def _add(conn, jid, title="Data Analyst", company="Acme", description="A real description."):
    db.insert_job(conn, Job(id=jid, source="test", company=company, title=title, location="",
                            url="https://example.com", description=description))


def test_limit_counts_only_jobs_that_reach_the_model(env):
    conn = db.connect()
    _add(conn, "a", description="")          # LinkedIn job without a posting: free check
    _add(conn, "b", description="")
    _add(conn, "c", title="Chef")            # keyword filter: free check
    _add(conn, "d")                          # real candidate
    counts = pipeline.run(FakeCfg(), BASE, send=False, fetch=False, limit=1, log=lambda *_: None)
    assert env == ["d"]
    assert counts == {"needs_description": 2, "filtered": 1, "manual": 1}


def test_low_score_is_skipped_unless_forced(env):
    conn = db.connect()
    _add(conn, "w", company="Weak Co")
    assert pipeline.process_job(conn, FakeCfg(), db.get(conn, "w"), BASE, log=lambda *_: None) == "low_match"
    assert pipeline.process_job(conn, FakeCfg(), db.get(conn, "w"), BASE, log=lambda *_: None,
                                force=True) == "manual"
    assert db.get(conn, "w")["resume_pdf"] == "/tmp/fake.pdf"


def test_skip_prefilter_for_jobs_you_added(env):
    conn = db.connect()
    _add(conn, "m", title="Growth Associate")  # not in target_titles
    assert pipeline.process_job(conn, FakeCfg(), db.get(conn, "m"), BASE, log=lambda *_: None) == "filtered"
    db.update(conn, "m", status="new")
    assert pipeline.process_job(conn, FakeCfg(), db.get(conn, "m"), BASE, log=lambda *_: None,
                                skip_prefilter=True) == "manual"


def test_status_counts(env):
    conn = db.connect()
    _add(conn, "x")
    _add(conn, "y")
    db.update(conn, "y", status="ready")
    assert db.status_counts(conn) == {"new": 1, "ready": 1}


def test_only_a_real_404_counts_as_no_board(monkeypatch):
    import requests
    from job_agent.sources import ats

    class Resp:
        def __init__(self, code):
            self.status_code = code

    def fake_board(code):
        def get(slug):
            raise requests.HTTPError(response=Resp(code))
        return get

    ats._board.cache_clear(); ats._unsure.clear()
    monkeypatch.setattr(ats, "greenhouse_jobs", fake_board(404))
    monkeypatch.setattr(ats, "lever_jobs", fake_board(404))
    assert ats.company_has_board("Nowhere Ltd") is False
    ats._board.cache_clear()
    monkeypatch.setattr(ats, "lever_jobs", fake_board(503))   # Lever had a hiccup
    assert ats.company_has_board("Nowhere Ltd") is True       # so don't conclude anything
    ats._board.cache_clear(); ats._unsure.clear()


def test_an_unexpected_error_fails_one_job_not_the_run(env, monkeypatch):
    conn = db.connect()
    _add(conn, "x")
    _add(conn, "y", company="Other")

    def broken_render(resume, path, *a, **k):
        if "acme" in str(path).lower():
            raise OSError("disk full")
        return Path("/tmp/fake.pdf")
    monkeypatch.setattr(render, "render", broken_render)
    counts = pipeline.run(FakeCfg(), BASE, send=False, fetch=False, log=lambda *_: None)
    assert counts == {"error": 1, "manual": 1}
    assert "disk full" in db.get(conn, "x")["error"]


def test_an_inbox_already_emailed_is_never_emailed_again(env, monkeypatch):
    from job_agent import mailer
    conn = db.connect()
    for jid in ("manual:a", "manual:b"):
        db.insert_job(conn, Job(jid, "manual", "Acme", f"Data Analyst {jid}", "", "", "desc"))
    db.update(conn, "manual:a", status="sent", apply_email="jobs@acme.com", sent_at="2026-01-01T10:00:00")
    # e.g. "undo skip" put this one back to ready after the other was sent
    db.update(conn, "manual:b", status="ready", apply_email="jobs@acme.com", resume_pdf="/tmp/fake.pdf",
              email_subject="S", email_body="B")
    sent = []
    monkeypatch.setattr(mailer, "send_application", lambda *a: sent.append(a))
    monkeypatch.setattr(mailer, "attachments_for", lambda cfg, pdf: [pdf])
    assert pipeline.send_ready(conn, FakeCfg(), log=lambda m: None) == 0
    assert sent == []
    row = db.get(conn, "manual:b")
    assert row["status"] == "manual" and row["apply_email"] is None
