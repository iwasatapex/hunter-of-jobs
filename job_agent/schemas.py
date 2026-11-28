"""JSON schemas for structured outputs. Every property is required and objects are closed,
as structured outputs require; "optional" fields use empty strings / lists."""


def obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def arr(items: dict) -> dict:
    return {"type": "array", "items": items}


STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}
STRS = arr(STR)

RESUME = obj({
    "name": STR,
    "headline": STR,
    "contact": obj({"email": STR, "phone": STR, "location": STR, "links": STRS}),
    "summary": STR,
    "experience": arr(obj({
        "company": STR, "title": STR, "location": STR, "start": STR, "end": STR, "bullets": STRS,
    })),
    "projects": arr(obj({"name": STR, "link": STR, "bullets": STRS})),
    "education": arr(obj({"school": STR, "degree": STR, "start": STR, "end": STR, "details": STRS})),
    "skills": arr(obj({"category": STR, "items": STRS})),
    "certifications": STRS,
    "other_sections": arr(obj({"heading": STR, "items": STRS})),
})

MATCH = obj({
    "score": INT,
    "should_apply": BOOL,
    "reasons": STRS,
    "missing_requirements": STRS,
    "apply_email": STR,
    "apply_email_quote": STR,
})

TAILOR = obj({
    "headline": STR,
    "summary": STR,
    "experience": arr(obj({"index": INT, "bullets": STRS})),
    "projects": arr(obj({"index": INT, "bullets": STRS})),
    "skills": arr(obj({"category": STR, "items": STRS})),
    "email_subject": STR,
    "email_body": STR,
})

VERIFY = obj({"claims": arr(obj({
    "text": STR, "reason": STR, "verdict": {"type": "string", "enum": ["unsupported", "acceptable"]},
}))})

LINKEDIN_ALERT = obj({"jobs": arr(obj({
    "title": STR, "company": STR, "location": STR, "linkedin_job_id": STR,
}))})
