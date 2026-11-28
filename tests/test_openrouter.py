import pytest

from job_agent import llm


class Resp:
    def __init__(self, status, data, headers=None):
        self.status_code, self._data, self.headers, self.text = status, data, headers or {}, str(data)

    def json(self):
        return self._data


def ok(text):
    return Resp(200, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}], "usage": {}})


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setitem(llm._settings, "provider", "openrouter")
    monkeypatch.setitem(llm._settings, "model", "ornith")
    monkeypatch.setitem(llm._settings, "email_model", "spark")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm.ui, "warn", lambda *a: None)
    llm.reset_cloud()
    local = []
    monkeypatch.setattr(llm, "_ask_ollama", lambda system, user, schema, label="", model="":
                        local.append(model) or {"from": "local"})
    answers = []
    monkeypatch.setattr(llm.requests, "post", lambda url, **kw: answers.pop(0))
    yield answers, local
    llm.reset_cloud()


def test_cloud_answer_is_used_and_code_fences_are_stripped(env):
    answers, local = env
    answers.append(ok('```json\n{"score": 80}\n```'))
    assert llm.ask_json("s", "u", {}) == {"score": 80}
    assert local == []


def test_daily_limit_switches_the_rest_of_the_run_to_local(env):
    answers, local = env
    answers.append(Resp(429, {"error": {"code": 429, "message": "Rate limit exceeded: free-models-per-day"}}))
    assert llm.ask_json("s", "u", {}) == {"from": "local"}
    assert llm.ask_json("s", "u", {}) == {"from": "local"}   # no second cloud call: answers is empty
    assert local == ["ornith", "ornith"]
    assert "daily free limit" in llm._cloud_down
    assert llm.max_posting_chars() < 40000                   # sized for the local model now
    llm.reset_cloud()                                        # the next run tries the cloud again
    answers.append(ok('{"a": 1}'))
    assert llm.ask_json("s", "u", {}) == {"a": 1}


def test_a_busy_model_is_retried_before_giving_up(env):
    answers, local = env
    answers += [Resp(429, {"error": {"code": 429, "message": "Provider returned error"}}), ok('{"a": 1}')]
    assert llm.ask_json("s", "u", {}) == {"a": 1}
    assert local == [] and llm._cloud_down is None


def test_no_credit_or_bad_key_falls_back_at_once(env):
    answers, local = env
    answers.append(Resp(402, {"error": {"code": 402, "message": "Insufficient credits"}}))
    assert llm.ask_json("s", "u", {}) == {"from": "local"}
    assert llm._cloud_down.startswith("HTTP 402")


def test_bad_json_redoes_only_that_call_locally(env):
    answers, local = env
    answers += [ok("not json"), ok('{"a": 1}')]
    assert llm.ask_json("s", "u", {}) == {"from": "local"}
    assert llm.ask_json("s", "u", {}) == {"a": 1}            # cloud still in use
    assert llm._cloud_down is None


def test_an_answer_that_ignores_the_schema_is_redone_locally(env):
    answers, local = env
    schema = {"type": "object", "required": ["score", "reasons"]}
    answers += [ok('{"score": 80}'), ok('{"score": 80, "reasons": []}')]
    assert llm.ask_json("s", "u", schema) == {"from": "local"}
    assert llm.ask_json("s", "u", schema) == {"score": 80, "reasons": []}
    assert llm._cloud_down is None


def test_alert_emails_are_read_locally(env):
    answers, local = env
    assert llm.email_model() == "spark"
    assert llm.ask_json("s", "u", {}, model=llm.email_model()) == {"from": "local"}
    assert local == ["spark"]


def test_missing_key_means_local(env, monkeypatch):
    answers, local = env
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert llm.ask_json("s", "u", {}) == {"from": "local"}
