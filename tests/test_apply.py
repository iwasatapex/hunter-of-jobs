from job_agent import apply

BASE = {
    "name": "Asha Rao",
    "contact": {
        "email": "asha@example.com",
        "phone": "+91 90000 00000",
        "location": "Delhi, India",
        "links": ["linkedin.com/in/asha", "github.com/asha", "Portfolio: asha.example.com"],
    },
}


class FakeCfg:
    def __init__(self, raw=None):
        self.raw = raw or {}

    def get(self, dotted, default=None):
        node = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


def test_profile_comes_from_the_resume_without_guessing():
    p = apply.profile_from(BASE, FakeCfg())
    assert p["first_name"] == "Asha"
    assert p["last_name"] == "Rao"
    assert p["full_name"] == "Asha Rao"
    assert p["email"] == "asha@example.com"
    assert p["phone"] == "+91 90000 00000"
    assert p["location"] == "Delhi, India"
    assert p["linkedin"] == "linkedin.com/in/asha"
    assert p["github"] == "github.com/asha"
    assert p["portfolio"] == "asha.example.com"
    # Nothing that is not on the resume or in config:
    assert "current_company" not in p
    assert "salary_expectation" not in p


def test_missing_contact_values_are_not_the_word_none():
    base = {"name": "Asha Rao", "contact": {"email": None, "phone": None, "location": None, "links": []}}
    p = apply.profile_from(base, FakeCfg())
    assert "email" not in p and "phone" not in p and "location" not in p


def test_profile_overrides_and_blank_overrides_do_not_erase():
    cfg = FakeCfg({"applying": {"profile": {
        "phone": "+91 11111 11111",
        "work_authorized": "Yes, authorized to work in India",
        "salary_expectation": "",
    }}})
    p = apply.profile_from(BASE, cfg)
    assert p["phone"] == "+91 11111 11111"
    assert p["work_authorized"] == "Yes, authorized to work in India"
    assert "salary_expectation" not in p


def test_answer_for_prefers_the_name_attribute_and_specific_labels():
    assert apply.answer_for("first_name", "") == "first_name"
    assert apply.answer_for("urls[LinkedIn]", "") == "linkedin"
    assert apply.answer_for("name", "") == "full_name"
    assert apply.answer_for("question_1", "first name") == "first_name"
    assert apply.answer_for("question_1", "company name") == "current_company"
    assert apply.answer_for("question_1", "will you now or later require sponsorship?") == "requires_sponsorship"
    assert apply.answer_for("question_1", "linkedin profile") == "linkedin"
    assert apply.answer_for("question_1", "favourite colour") is None
    # Whole words only: "capacity" is not "city", and "employment" is not "employer".
    assert apply.answer_for("question_1", "employed in any capacity?") is None
    assert apply.answer_for("question_1", "what is your notice period?") == "notice_period"


def test_answer_for_leaves_questions_about_someone_else_or_another_place_blank():
    assert apply.answer_for("question_1", "referrer's email") is None
    assert apply.answer_for("question_1", "who referred you? name and email") is None
    assert apply.answer_for("question_1", "reference phone number") is None
    assert apply.answer_for("email", "email referral email") is None  # even with a matching name attribute
    assert apply.answer_for("question_1", "are you willing to relocate to our location?") is None
    assert apply.answer_for("question_1", "preferred office location") is None
    assert apply.answer_for("question_1", "which city are you based in?") == "location"
    assert apply.answer_for("question_1", "current location") == "location"


def test_apply_url_uses_the_canonical_ats_form():
    gh = {"id": "greenhouse:acme:123", "url": "https://job-boards.greenhouse.io/acme/jobs/123"}
    assert apply.apply_url(gh) == "https://job-boards.greenhouse.io/acme/jobs/123"

    # A LinkedIn job whose URL was replaced with the company board posting:
    from_linkedin = {"id": "linkedin:4499", "url": "https://job-boards.greenhouse.io/acme/jobs/123"}
    assert apply.apply_url(from_linkedin) == "https://job-boards.greenhouse.io/acme/jobs/123"

    # Company-branded careers URL: rebuild the ATS form from the job id.
    branded = {"id": "greenhouse:acme:123", "url": "https://acme.com/careers?gh_jid=123"}
    assert apply.apply_url(branded) == "https://job-boards.greenhouse.io/acme/jobs/123"

    lever = {"id": "lever:acme:abc-123", "url": "https://jobs.lever.co/acme/abc-123"}
    assert apply.apply_url(lever) == "https://jobs.lever.co/acme/abc-123/apply"

    other = {"id": "manual:1", "url": "https://example.com/apply"}
    assert apply.apply_url(other) == "https://example.com/apply"


def test_prefillable_only_for_greenhouse_and_lever_forms():
    assert apply.prefillable({"id": "greenhouse:acme:1",
                              "url": "https://job-boards.greenhouse.io/acme/jobs/1"})
    # A LinkedIn job whose URL was replaced with the company's board posting:
    assert apply.prefillable({"id": "linkedin:1",
                              "url": "https://job-boards.greenhouse.io/acme/jobs/1"})
    assert not apply.prefillable({"id": "linkedin:1",
                                  "url": "https://www.linkedin.com/jobs/view/1"})
    # An ATS URL hidden inside another URL must not get your details typed into it.
    assert not apply.prefillable({"id": "manual:1",
                                  "url": "https://evil.example/?u=https://boards.greenhouse.io/acme/jobs/1"})


def test_plan_includes_resume_and_cover_letter_only_when_asked():
    job = {"id": "greenhouse:acme:1", "url": "https://job-boards.greenhouse.io/acme/jobs/1",
           "resume_pdf": "/tmp/Asha_Rao_Resume_Acme.pdf", "email_body": "Dear team, ..."}
    p = apply.plan(job, BASE, FakeCfg())
    assert p["resume"].endswith(".pdf")
    assert p["cover_letter"] == "Dear team, ..."
    assert p["answers"]["email"] == "asha@example.com"

    off = apply.plan(job, BASE, FakeCfg({"applying": {"use_email_as_cover_letter": False}}))
    assert off["cover_letter"] == ""


def test_answer_for_leaves_lookalike_questions_alone():
    assert apply.answer_for("question_1", "expected ctc") == "salary_expectation"
    assert apply.answer_for("question_1", "current ctc") is None
    assert apply.answer_for("question_1", "what is your current salary?") is None
    assert apply.answer_for("question_1", "start date") is None           # job-history rows have one
    assert apply.answer_for("question_1", "total years of experience") == "years_experience"
    assert apply.answer_for("question_1", "years of experience in years") == "years_experience"
    assert apply.answer_for("question_1", "years of experience with sql?") is None
