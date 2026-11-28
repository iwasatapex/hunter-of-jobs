import pytest

from job_agent import db
from job_agent.models import Job
from job_agent.sources import linkedin_page as lp

PAGE = """<section>
  <h2 class="top-card-layout__title">AI Operations Associate</h2>
  <a class="topcard__org-name-link" href="#">  TravClan </a>
  <span class="topcard__flavor topcard__flavor--bullet">New Delhi, Delhi, India</span>
  <div class="show-more-less-html__markup"><p>We build travel tech.</p><ul><li>SQL</li><li>Excel</li></ul></div>
</section>"""


class Cfg:
    def __init__(self, **values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


class Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text


def test_parse_reads_card_and_description():
    p = lp.parse(PAGE)
    assert p["title"] == "AI Operations Associate"
    assert p["company"] == "TravClan"
    assert p["location"] == "New Delhi, Delhi, India"
    assert "We build travel tech." in p["description"] and "SQL" in p["description"]


@pytest.mark.parametrize("status", [429, 999, 302])
def test_refusals_raise_blocked(status):
    session = type("S", (), {"get": lambda self, *a, **k: Resp(status)})()
    with pytest.raises(lp.Blocked):
        lp.fetch_posting("123456", session=session)


def test_page_without_description_is_blocked_and_404_is_gone():
    login_wall = type("S", (), {"get": lambda self, *a, **k: Resp(200, "<html>Sign in</html>")})()
    with pytest.raises(lp.Blocked):
        lp.fetch_posting("123456", session=login_wall)
    gone = type("S", (), {"get": lambda self, *a, **k: Resp(404)})()
    assert lp.fetch_posting("123456", session=gone) is None


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.sqlite3")
    c = db.connect()
    for jid, status in (("111111", "needs_description"), ("222222", "new"), ("333333", "new")):
        db.insert_job(c, Job(id=f"linkedin:{jid}", source="linkedin", company="Wrong Co",
                             title="Junior Business Analyst", location="India (Remote)", url="", description=""))
        db.update(c, f"linkedin:{jid}", status=status)
    return c


def _run(conn, cfg, fetch):
    quiet = lambda *_: None
    return lp.fill_descriptions(conn, cfg, quiet, quiet, quiet, sleep=quiet, fetch=fetch)


def test_off_by_default(conn):
    assert _run(conn, Cfg(), fetch=lambda jid: pytest.fail("must not fetch")) == 0


def test_fills_corrects_title_and_stops_when_blocked(conn):
    asked = []

    def fetch(jid):
        asked.append(jid)
        if len(asked) == 2:
            return None                     # second job's page is gone
        if len(asked) == 3:
            raise lp.Blocked("HTTP 429")
        return lp.parse(PAGE)

    db.insert_job(conn, Job(id="linkedin:444444", source="linkedin", company="X", title="Y",
                            location="", url="", description=""))
    assert _run(conn, Cfg(**{"sources.linkedin_alerts.fetch_pages": True}), fetch) == 1
    assert len(asked) == 3                  # stopped at the block, fourth job not asked
    filled = [r for r in db.all_jobs(conn) if r["description"]]
    assert len(filled) == 1
    assert filled[0]["status"] == "new" and filled[0]["title"] == "AI Operations Associate"
    assert filled[0]["company"] == "TravClan"
    assert filled[0]["location"] == "India (Remote)"   # the email's location, with "(Remote)", is kept
    gone = [r for r in db.all_jobs(conn) if r["match_notes"] == lp.GONE_NOTE]
    assert len(gone) == 1

    # Next run: the gone job and the filled one are not asked again.
    asked.clear()
    _run(conn, Cfg(**{"sources.linkedin_alerts.fetch_pages": True}), lambda jid: asked.append(jid))
    assert len(asked) == 2
