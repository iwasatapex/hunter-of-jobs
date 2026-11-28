from email.message import EmailMessage

import pytest

from job_agent import db
from job_agent.models import Job
from job_agent.sources import indeed_alerts as ia

K1, K2, K3 = "c7c71ea6b9f27059", "3f260e28d06d9b62", "52f32488c7bc604c"


def _card(jk: str, title: str, *lines: str) -> str:
    """One card as Indeed lays it out: title link in an <h2>, then one <p> per line."""
    ps = "".join(f"<tr><td><p>{line}</p></td></tr>" for line in lines)
    return (f'<table><tr><td><h2><a class="strong-text-link" '
            f'href="https://in.indeed.com/rc/clk/dl?jk={jk}&amp;from=ja&amp;qd=x">{title}</a></h2></td></tr>'
            f"{ps}</table>")


ALERT_HTML = (
    "<html><body><p>Posted on 23/11/2026. Job Title: Data Analyst</p>"  # the preheader, before any card
    '<a href="https://in.indeed.com/?co=IN">Find Jobs</a>'
    "<p>17 new data analyst vacancies in Gurugram, Haryana</p>"
    + _card(K1, "Data Analyst 4A", "Genpact India Pvt. Ltd.", "Gurugram, Haryana", "Easily apply", "1 day ago")
    + _card(K2, "BI Analyst", "BONC", "Remote", "₹18,000 - ₹37,000 a month", "Easily apply",
            "Responsive employer", "Just posted")
    + _card(K1, "Data Analyst 4A", "Genpact India Pvt. Ltd.", "Gurugram, Haryana")  # repeated card
    + '<p>View jobs: since yesterday</p><a href="https://subscriptions.indeed.com/alerts/cancel">Manage</a>'
    "</body></html>")


def _alert(msg_id: str, html: str = ALERT_HTML) -> EmailMessage:
    m = EmailMessage()
    m["Message-ID"] = msg_id
    m["Subject"] = "Data Analyst 4A at Genpact India Pvt. Ltd. and 1 more new job"
    m.set_content("plain")
    m.add_alternative(html, subtype="html")
    return m


class FakeCfg:
    values: dict = {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class KeywordCfg(FakeCfg):
    values = {"search.target_titles": ["Data Analyst"], "search.locations": ["Gurugram"]}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.sqlite3")
    looked_up, model_calls = [], []
    monkeypatch.setattr(ia, "find_on_ats", lambda company, title: looked_up.append(company))
    monkeypatch.setattr(ia, "company_has_board", lambda company: True)  # no real network in tests
    monkeypatch.setattr(ia.llm, "ask_json", lambda *a, **kw: model_calls.append(a) or {"jobs": []})
    return looked_up, model_calls


def _emails(monkeypatch, *msgs):
    monkeypatch.setattr(ia, "iter_alert_emails", lambda cfg, conn, log, **kw: ((len(msgs), m) for m in msgs))


def test_parse_cards_reads_company_and_location_and_skips_badges():
    cards = ia.parse_cards(ALERT_HTML)
    assert [(c["jk"], c["title"], c["company"], c["location"]) for c in cards] == [
        (K1, "Data Analyst 4A", "Genpact India Pvt. Ltd.", "Gurugram, Haryana"),
        (K2, "BI Analyst", "BONC", "Remote"),
    ]
    assert cards[0]["url"] == f"https://in.indeed.com/viewjob?jk={K1}"  # opens on the same country site


def test_card_without_company_and_location_is_not_guessed():
    html = _card(K1, "Data Analyst") + _card(K2, "BI Analyst", "BONC", "Remote")
    assert [c["jk"] for c in ia.parse_cards(html)] == [K2]


def test_fetch_saves_jobs_without_the_model(env, monkeypatch):
    looked_up, model_calls = env
    _emails(monkeypatch, _alert("<a@x>"))
    ia.fetch(FakeCfg(), log=lambda *_: None)
    conn = db.connect()
    assert {r["id"] for r in db.all_jobs(conn)} == {f"indeed:{K1}", f"indeed:{K2}"}
    job = db.get(conn, f"indeed:{K2}")
    assert (job["source"], job["company"], job["location"]) == ("indeed", "BONC", "Remote")
    assert db.email_seen(conn, "<a@x>")
    assert model_calls == []
    assert sorted(looked_up) == ["BONC", "Genpact India Pvt. Ltd."]  # both looked up on job boards


def test_keyword_filter_runs_before_the_board_lookup(env, monkeypatch):
    looked_up, _ = env
    _emails(monkeypatch, _alert("<a@x>"))
    ia.fetch(KeywordCfg(), log=lambda *_: None)
    conn = db.connect()
    assert db.get(conn, f"indeed:{K2}")["status"] == "filtered"  # BI Analyst, Remote
    assert looked_up == ["Genpact India Pvt. Ltd."]


def test_found_on_a_board_gets_its_description(env, monkeypatch):
    board = Job(id="greenhouse:genpact:1", source="greenhouse", company="Genpact", title="Data Analyst 4A",
                location="", url="https://boards.greenhouse.io/genpact/jobs/1", description="Full posting")
    monkeypatch.setattr(ia, "find_on_ats", lambda company, title: board if company.startswith("Genpact") else None)
    _emails(monkeypatch, _alert("<a@x>"))
    ia.fetch(FakeCfg(), log=lambda *_: None)
    job = db.get(db.connect(), f"indeed:{K1}")
    assert (job["description"], job["url"]) == ("Full posting", board.url)


def test_email_with_only_known_jobs_is_skipped(env, monkeypatch):
    looked_up, _ = env
    _emails(monkeypatch, _alert("<a@x>"))
    ia.fetch(FakeCfg(), log=lambda *_: None)
    db.update(db.connect(), f"indeed:{K1}", status="manual")
    db.update(db.connect(), f"indeed:{K2}", status="manual")
    _emails(monkeypatch, _alert("<b@x>"))                    # Indeed re-sends the same jobs
    ia.fetch(FakeCfg(), log=lambda *_: None)
    assert len(db.all_jobs(db.connect())) == 2
    assert db.email_seen(db.connect(), "<b@x>")


def test_unfamiliar_layout_asks_the_model_and_rejects_made_up_keys(env, monkeypatch):
    html = f'<div><a href="https://uk.indeed.com/rc/clk?jk={K3}">Data Analyst</a> Acme, London</div>'
    monkeypatch.setattr(ia.llm, "ask_json", lambda system, user, schema, **kw: {"jobs": [
        {"title": "Data Analyst", "company": "Acme", "location": "London", "indeed_job_key": f" jk={K3}"},
        {"title": "Ghost", "company": "Nope", "location": "", "indeed_job_key": "0123456789abcdef"},
    ]} if f"[jk={K3}]" in user else {"jobs": []})
    _emails(monkeypatch, _alert("<c@x>", html))
    ia.fetch(FakeCfg(), log=lambda *_: None)
    jobs = db.all_jobs(db.connect())
    assert [r["id"] for r in jobs] == [f"indeed:{K3}"]
    assert jobs[0]["url"] == f"https://uk.indeed.com/viewjob?jk={K3}"


def test_jobs_survive_interrupt(env, monkeypatch):
    def interrupted(cfg, conn, log, **kw):
        yield 2, _alert("<a@x>")
        raise KeyboardInterrupt
    monkeypatch.setattr(ia, "iter_alert_emails", interrupted)
    with pytest.raises(KeyboardInterrupt):
        ia.fetch(FakeCfg(), log=lambda *_: None)
    assert len(db.all_jobs(db.connect())) == 2
