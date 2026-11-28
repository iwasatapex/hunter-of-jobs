import copy
from pathlib import Path

from job_agent import render
from job_agent.matcher import validated_apply_email
from job_agent.sources.ats import _slug_candidates
from job_agent.tailor import merge, numbers_not_in_base, scrub_email

BASE = {
    "name": "Asha Rao", "headline": "Data Analyst",
    "contact": {"email": "asha@example.com", "phone": "+91 90000 00000", "location": "Bengaluru",
                "links": ["github.com/asha"]},
    "summary": "Analyst with SQL and Python.",
    "experience": [
        {"company": "Acme", "title": "Data Analyst", "location": "Bengaluru", "start": "2022", "end": "Present",
         "bullets": ["Cut report time by 40% using SQL views", "Built Tableau dashboards for 12 teams"]},
        {"company": "Beta", "title": "Intern", "location": "", "start": "2021", "end": "2022",
         "bullets": ["Cleaned survey data in pandas"]},
    ],
    "projects": [{"name": "SQL Tutor", "link": "", "bullets": ["Interactive SQL sandbox"]},
                 {"name": "Other", "link": "", "bullets": ["Something else"]}],
    "education": [{"school": "XYZ University", "degree": "B.Tech", "start": "2017", "end": "2021", "details": []}],
    "skills": [{"category": "Tools", "items": ["SQL", "Python", "Tableau", "pandas"]}],
    "certifications": [], "other_sections": [],
}


def test_email_must_appear_in_posting():
    desc = "Send your CV to careers@acme.com with the subject line Data Analyst."
    assert validated_apply_email("careers@acme.com", "Send your CV to careers@acme.com", desc) == "careers@acme.com"
    assert validated_apply_email("jobs@acme.com", "", desc) == ""          # hallucinated
    assert validated_apply_email("not-an-email", "", desc) == ""


def test_email_must_be_the_whole_address_in_the_posting():
    desc = "Apply: send your CV to careers@acme.co.uk or hr.jobs@acme.com."
    assert validated_apply_email("careers@acme.co", "", desc) == ""        # another domain
    assert validated_apply_email("jobs@acme.com", "", desc) == ""          # part of hr.jobs@
    assert validated_apply_email("careers@acme.co.uk", "", desc) == "careers@acme.co.uk"
    assert validated_apply_email("hr.jobs@acme.com", "", desc) == "hr.jobs@acme.com"  # sentence full stop is fine


def test_email_rejects_non_hiring_inboxes():
    desc = "Questions about privacy? privacy@acme.com. Accommodations: accommodations@acme.com"
    assert validated_apply_email("privacy@acme.com", "", desc) == ""
    assert validated_apply_email("accommodations@acme.com", "", desc) == ""


def test_merge_locks_structure_and_filters_skills():
    t = {
        "headline": "SQL Data Analyst", "summary": "x",
        "experience": [{"index": 0, "bullets": ["Built Tableau dashboards for 12 teams"]},
                       {"index": 5, "bullets": ["bogus role"]}],
        "projects": [{"index": 0, "bullets": []}, {"index": 0, "bullets": ["dup"]}],
        "skills": [{"category": "Core", "items": ["SQL", "Kubernetes", "tableau"]}],
        "email_subject": "", "email_body": "",
    }
    out = merge(BASE, t)
    assert [r["company"] for r in out["experience"]] == ["Acme", "Beta"]   # all roles kept, order kept
    assert out["experience"][0]["title"] == "Data Analyst"
    assert out["experience"][1]["bullets"] == ["Cleaned survey data in pandas"]  # untouched
    assert len(out["projects"]) == 1 and out["projects"][0]["bullets"] == ["Interactive SQL sandbox"]
    assert out["skills"] == [{"category": "Core", "items": ["SQL", "tableau"]}]  # Kubernetes dropped
    assert out["education"] == BASE["education"]


def test_numbers_must_exist_in_base():
    out = merge(BASE, {"headline": "", "summary": "",
                       "experience": [{"index": 0, "bullets": ["Cut report time by 60% using SQL views"]}],
                       "projects": [], "skills": [], "email_subject": "", "email_body": ""})
    assert numbers_not_in_base(BASE, out) == ["60"]


def test_scrub_email_removes_only_flagged_sentence():
    body = ("Dear Hiring Team,\n\nI am applying for the Data Analyst role. "
            "I am well-equipped to support your sales planning objectives. "
            "I tracked KPIs and NPS at Acme Support.\n\nBest regards,\nAsha")
    out, leftover = scrub_email(body, ["I am well-equipped to support your sales planning objectives."])
    assert leftover == []
    assert "sales planning" not in out
    assert "I tracked KPIs and NPS at Acme Support." in out and out.startswith("Dear Hiring Team,")


def test_scrub_email_tolerates_loose_quoting():
    body = ("Hello,\n\nI'm comfortable working with Product, Engineering and Business stakeholders, "
            "and I thrive in fast-paced, high-ownership environments. I built CleanCSV in Python.\n\nAsha")
    claim = "I’m comfortable working with Product, Engineering & Business stakeholders and thrive in fast-paced environments"
    out, leftover = scrub_email(body, [claim])
    assert leftover == [] and "stakeholders" not in out and "CleanCSV" in out


def test_scrub_email_reports_claims_not_in_email():
    out, leftover = scrub_email("Hello there. Thanks.", ["Led a team of 40 analysts"])
    assert leftover == ["Led a team of 40 analysts"] and out == "Hello there. Thanks."


def test_slug_candidates():
    assert "acme" in _slug_candidates("Acme Technologies Pvt Ltd")
    assert "acme-labs" in _slug_candidates("Acme Labs")


def test_render_produces_pdf(tmp_path: Path):
    pdf = render.render(BASE, tmp_path / "r.pdf")
    assert pdf.read_bytes()[:4] == b"%PDF"


def test_render_survives_a_link_wider_than_the_page(tmp_path: Path):
    r = copy.deepcopy(BASE)
    r["projects"][0]["link"] = "https://github.com/" + "very-long-repository-name-" * 8
    assert render.render(r, tmp_path / "r.pdf").read_bytes()[:4] == b"%PDF"


def test_subject_is_written_in_code():
    from job_agent.tailor import subject_for
    assert subject_for({"title": " Data  Analyst "}, "Asha Rao") == "Application: Data Analyst — Asha Rao"


def test_boilerplate_sentences_never_count_as_claims():
    from job_agent.tailor import is_boilerplate
    assert is_boilerplate("I am writing to apply for the Business Analyst role at Acme.")
    assert is_boilerplate("My resume is attached for your review.")
    assert is_boilerplate("Thank you for considering my application.")
    # anything that could carry a claim stays checkable
    assert not is_boilerplate("I am applying for the Data Analyst role with 5 years of finance experience.")
    assert not is_boilerplate("I excel at communicating findings to senior stakeholders.")


def test_only_counting_kinds_become_problems(monkeypatch):
    from job_agent import tailor
    flagged = {"claims": [
        {"text": "I am writing to apply for the Analyst role at Acme.", "reason": "", "kind": "new_responsibility_outcome_employer_title_or_date"},
        {"text": "Tracked KPIs daily.", "reason": "", "kind": "fair_rephrasing_or_relevance"},
        {"text": "6+ years in analytics", "reason": "base says teaching", "kind": "years_moved_to_another_activity"},
    ]}
    monkeypatch.setattr(tailor.llm, "ask_json", lambda *a, **k: flagged)
    problems, claims = tailor._verify(BASE, BASE, "", {"title": "Analyst", "company": "Acme"})
    assert claims == ["6+ years in analytics"]    # boilerplate and fair rephrasing don't count


def test_email_numbers_must_exist_in_base_or_the_job_title():
    from job_agent.tailor import email_number_sentences
    job = {"title": "Business Analyst 4A", "company": "Genpact"}
    body = ("I cut report time by 40% using SQL views. I led 7 analysts at Acme.\n"
            "I'd like to join as Business Analyst 4A.\nAsha Rao, +91-9000000000")
    assert email_number_sentences(BASE, body, job) == [("7", "I led 7 analysts at Acme.")]


def test_email_number_becomes_a_scrubbable_claim(monkeypatch):
    from job_agent import tailor
    monkeypatch.setattr(tailor.llm, "ask_json", lambda *a, **k: {"claims": []})
    problems, claims = tailor._verify(BASE, BASE, "I have 5 years of SQL experience.",
                                      {"title": "Analyst", "company": "Acme"})
    assert claims == ["I have 5 years of SQL experience."]
    assert sum("Number '5' in the email" in p for p in problems) == 1


def test_render_skips_unknown_section_names(tmp_path: Path):
    pdf = render.render(BASE, tmp_path / "r.pdf", section_order=["summary", "skils", "Experience"])
    assert pdf.read_bytes()[:4] == b"%PDF"


def test_board_lookup_never_matches_another_level(monkeypatch):
    from job_agent.models import Job
    from job_agent.sources import ats

    def board(slug):
        return [Job(id=f"greenhouse:{slug}:{i}", source="greenhouse", company="Acme", title=t, location="",
                    url="", description="") for i, t in enumerate(["Business Analyst II", "Senior Data Analyst"])]
    ats._board.cache_clear()
    monkeypatch.setattr(ats, "greenhouse_jobs", board)
    monkeypatch.setattr(ats, "lever_jobs", lambda slug: [])
    assert ats.find_on_ats("Acme", "Business Analyst") is None    # 91% similar, but another posting
    assert ats.find_on_ats("Acme", "Business Analyst II").title == "Business Analyst II"
    ats._board.cache_clear()


def test_email_must_be_a_real_signed_letter():
    from job_agent.tailor import email_shape_problems
    letter = ("I am writing to apply for the Data Analyst role at Acme. " * 6) + "\nBest regards,\nAsha Rao"
    assert email_shape_problems(letter, "Asha Rao") == []
    assert email_shape_problems("PLACEHOLDER", "Asha Rao")                       # what a cloud model returned
    assert any("placeholder" in p for p in email_shape_problems(letter.replace("Acme", "[Company]"), "Asha Rao"))
    assert any("signed" in p for p in email_shape_problems(letter.replace("Asha Rao", "Me"), "Asha Rao"))


def test_claim_also_in_the_resume_is_never_scrubbed_from_the_email_only(monkeypatch):
    from job_agent import tailor as t
    claim = "Built lending risk models for the credit team"
    answer = {"headline": "Data Analyst", "summary": claim + ".",
              "experience": [], "projects": [], "skills": [], "email_subject": "",
              "email_body": claim + ". " + " ".join(["word"] * 60) + " Asha Rao"}
    monkeypatch.setattr(t.llm, "ask_json", lambda system, user, schema, **kw:
                        {"claims": [{"text": claim, "reason": "not in base", "kind": "new_skill_tool_or_domain"}]}
                        if schema is t.schemas.VERIFY else answer)
    monkeypatch.setattr(t.ui, "step", lambda *a: None)
    monkeypatch.setattr(t.ui, "warn", lambda *a: None)
    import pytest
    with pytest.raises(t.TailorError):
        t.tailor({"title": "Data Analyst", "company": "Acme", "location": "", "description": "d"},
                 BASE, "Asha Rao")
