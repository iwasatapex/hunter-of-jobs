from email.message import EmailMessage

import pytest

from job_agent import db
from job_agent.sources import linkedin_alerts as la


def _alert(msg_id: str, ids: list[str]) -> EmailMessage:
    m = EmailMessage()
    m["Message-ID"] = msg_id
    m["Subject"] = "Data Analyst jobs"
    links = "".join(f'<a href="https://www.linkedin.com/comm/jobs/view/{i}/?trk=x">Job {i}</a><br>' for i in ids)
    m.set_content("plain")
    m.add_alternative(f"<html><body>{links}</body></html>", subtype="html")
    return m


class FakeCfg:
    def get(self, key, default=None):
        return default


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.sqlite3")
    monkeypatch.setattr(la, "find_on_ats", lambda company, title: None)
    monkeypatch.setattr(la, "company_has_board", lambda company: True)  # no real network in tests
    calls = []

    def fake_llm(system, user, schema, **kw):
        calls.append(user)
        # The model's habit: junk around ids, plus one id that isn't in the email at all.
        return {"jobs": [
            {"title": "Data Analyst", "company": "Acme", "location": "Noida", "linkedin_job_id": "d4494323304"},
            {"title": "BI Analyst", "company": "Beta", "location": "Remote", "linkedin_job_id": " 4492369971"},
            {"title": "Ghost", "company": "Nope", "location": "", "linkedin_job_id": "9999999999"},
        ]}

    monkeypatch.setattr(la.llm, "ask_json", fake_llm)
    return calls


def test_saves_jobs_cleans_ids_and_rejects_hallucinated(env, monkeypatch):
    msgs = [_alert("<a@x>", ["4494323304", "4492369971"])]
    monkeypatch.setattr(la, "_iter_unread_alerts", lambda cfg, conn, log: ((1, m) for m in msgs))
    la.fetch(FakeCfg(), log=lambda *_: None)
    conn = db.connect()
    ids = {r["id"] for r in db.all_jobs(conn)}
    assert ids == {"linkedin:4494323304", "linkedin:4492369971"}
    assert db.email_seen(conn, "<a@x>")


def test_skips_model_when_all_jobs_known(env, monkeypatch):
    first = [_alert("<a@x>", ["4494323304", "4492369971"])]
    monkeypatch.setattr(la, "_iter_unread_alerts", lambda cfg, conn, log: ((1, m) for m in first))
    la.fetch(FakeCfg(), log=lambda *_: None)
    repeat = [_alert("<b@x>", ["4494323304"])]  # LinkedIn re-sends a job we already have
    monkeypatch.setattr(la, "_iter_unread_alerts", lambda cfg, conn, log: ((1, m) for m in repeat))
    la.fetch(FakeCfg(), log=lambda *_: None)
    assert len(env) == 1                       # model called only for the first email
    assert db.email_seen(db.connect(), "<b@x>")


def test_jobs_survive_interrupt(env, monkeypatch):
    def interrupted(cfg, conn, log):
        yield 2, _alert("<a@x>", ["4494323304", "4492369971"])
        raise KeyboardInterrupt
    monkeypatch.setattr(la, "_iter_unread_alerts", interrupted)
    with pytest.raises(KeyboardInterrupt):
        la.fetch(FakeCfg(), log=lambda *_: None)
    assert len(db.all_jobs(db.connect())) == 2  # first email's jobs were already saved


def test_parse_fetch_and_clean_id():
    raw = b"Message-ID: <z@x>\r\nSubject: hi\r\n\r\n"
    parsed = la._parse_fetch([(b"7 (BODY[HEADER.FIELDS (MESSAGE-ID)] {30}", raw), b")"])
    assert parsed[0][0] == b"7" and parsed[0][1]["Message-ID"] == "<z@x>"
    assert la._clean_id(":4494323304") == "4494323304"
    assert la._clean_id("abc") == ""


# ---------------------------------------------------------------- reading cards without a model

ALERT_TEXT = """Your job alert for
Functional Business Analyst
[/jobs/view/4492789728]
Business Analyst-COO Office
[/jobs/view/4492789728]
V-Guard · Gurugram (On-site)
6 school alumni
Easy Apply
[/jobs/view/4492789728]
[/jobs/view/4491393733]
Global Strategic Operations Support
[/jobs/view/4491393733]
EY · Gurugram
[/jobs/view/4491393733]
See all jobs"""

RECOMMENDATIONS_TEXT = """Recommendations based on your activity.
Remote jobs
Senior Business Analyst
Kaya AI · India (Remote)
Easy Apply
[/jobs/view/4484120560]
Product Analyst
Precision AQ · India (Remote)
[/jobs/view/4471378930]
View all jobs"""


def test_parse_cards_job_alert_layout_ignores_the_search_name():
    cards = la.parse_cards(ALERT_TEXT)
    assert [(c["linkedin_job_id"], c["title"], c["company"], c["location"]) for c in cards] == [
        ("4492789728", "Business Analyst-COO Office", "V-Guard", "Gurugram (On-site)"),
        ("4491393733", "Global Strategic Operations Support", "EY", "Gurugram"),
    ]


def test_parse_cards_recommendations_layout_skips_badges():
    cards = la.parse_cards(RECOMMENDATIONS_TEXT)
    assert [(c["title"], c["company"], c["location"]) for c in cards] == [
        ("Senior Business Analyst", "Kaya AI", "India (Remote)"),
        ("Product Analyst", "Precision AQ", "India (Remote)"),
    ]


def _card_email(msg_id: str) -> EmailMessage:
    m = EmailMessage()
    m["Message-ID"] = msg_id
    m["Subject"] = "V-Guard Business Analyst"
    m.set_content("plain")
    m.add_alternative(
        '<html><body><p>Functional Business Analyst</p>'
        '<a href="https://www.linkedin.com/comm/jobs/view/4492789728/?trk=a"></a>'
        '<p>Business Analyst-COO Office</p>'
        '<a href="https://www.linkedin.com/comm/jobs/view/4492789728/?trk=b"></a>'
        '<p>V-Guard · Gurugram (On-site)</p></body></html>', subtype="html")
    return m


def test_known_layout_never_calls_the_model(env, monkeypatch):
    monkeypatch.setattr(la, "_iter_unread_alerts", lambda cfg, conn, log: ((1, m) for m in [_card_email("<c@x>")]))
    la.fetch(FakeCfg(), log=lambda *_: None)
    assert env == []                                   # no model call
    job = db.get(db.connect(), "linkedin:4492789728")
    assert (job["title"], job["company"], job["location"]) == ("Business Analyst-COO Office", "V-Guard",
                                                               "Gurugram (On-site)")


# ---------------------------------------------------------------- remembering companies with no board

def test_company_with_no_board_is_not_looked_up_again(env, monkeypatch):
    looked_up = []
    monkeypatch.setattr(la, "find_on_ats", lambda company, title: looked_up.append(company))
    monkeypatch.setattr(la, "company_has_board", lambda company: False)
    monkeypatch.setattr(la, "_iter_unread_alerts", lambda cfg, conn, log: ((1, m) for m in [_card_email("<c@x>")]))
    la.fetch(FakeCfg(), log=lambda *_: None)
    assert looked_up == ["V-Guard"]
    assert db.no_board_recently(db.connect(), "v-guard ")
    monkeypatch.setattr(la, "_iter_unread_alerts", lambda cfg, conn, log: iter(()))
    la.fetch(FakeCfg(), log=lambda *_: None)          # next run: job still has no description
    assert looked_up == ["V-Guard"]                    # but its company isn't checked again


class KeywordCfg(FakeCfg):
    def get(self, key, default=None):
        return {"search.target_titles": ["Data Analyst"], "search.locations": ["Delhi", "Remote"]}.get(key, default)


def test_new_jobs_are_keyword_filtered_before_any_lookup(env, monkeypatch):
    looked_up = []
    monkeypatch.setattr(la, "find_on_ats", lambda company, title: looked_up.append(company))
    monkeypatch.setattr(la, "_iter_unread_alerts", lambda cfg, conn, log: ((1, m) for m in [_card_email("<c@x>")]))
    la.fetch(KeywordCfg(), log=lambda *_: None)      # the card is a Business Analyst job in Gurugram
    job = db.get(db.connect(), "linkedin:4492789728")
    assert job["status"] == "filtered" and looked_up == []


def test_job_link_uses_the_working_search_page_format():
    assert la.job_link("https://www.linkedin.com/jobs/view/4493815993/") == \
        "https://www.linkedin.com/jobs/search-results/?currentJobId=4493815993"
    assert la.job_link("https://boards.greenhouse.io/acme/jobs/123") == "https://boards.greenhouse.io/acme/jobs/123"
    assert la.job_link("") == ""
