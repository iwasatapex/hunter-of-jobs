from job_agent import llm


class PS:
    def __init__(self, names):
        self.names = names

    def json(self):
        return {"models": [{"name": n} for n in self.names]}


def _setup(monkeypatch, loaded_by_ollama):
    posts = []
    monkeypatch.setattr(llm.requests, "post", lambda url, json, **kw: posts.append(json["model"]))
    monkeypatch.setattr(llm.requests, "get", lambda url, **kw: PS(loaded_by_ollama))
    monkeypatch.setattr(llm, "_loaded", None)
    monkeypatch.setitem(llm._settings, "provider", "ollama")
    monkeypatch.setitem(llm._settings, "model", "ornith")
    monkeypatch.setitem(llm._settings, "email_model", "spark")
    return posts


def test_switching_models_unloads_the_previous_one(monkeypatch):
    posts = _setup(monkeypatch, [])
    llm._unload_previous("spark")
    llm._unload_previous("spark")            # same model again: nothing to unload
    assert posts == []
    llm._unload_previous("ornith")
    assert posts == ["spark"]


def test_first_call_unloads_our_model_left_by_an_earlier_run_but_not_others(monkeypatch):
    posts = _setup(monkeypatch, ["spark", "qwen2.5-coder:3b-base"])  # qwen belongs to another app
    llm._unload_previous("ornith")
    assert posts == ["spark"]


def test_release_frees_the_loaded_model(monkeypatch):
    posts = _setup(monkeypatch, [])
    llm._unload_previous("ornith")
    llm.release()
    assert posts == ["ornith"] and llm._loaded is None


def test_email_model_only_when_different(monkeypatch):
    monkeypatch.setitem(llm._settings, "provider", "ollama")
    monkeypatch.setitem(llm._settings, "model", "ornith:35b")
    monkeypatch.setitem(llm._settings, "email_model", "spark")
    assert llm.email_model() == "spark"
    assert "emails read by spark" in llm.describe()
    monkeypatch.setitem(llm._settings, "email_model", "ornith:35b")
    assert llm.email_model() is None
    monkeypatch.setitem(llm._settings, "provider", "claude")
    monkeypatch.setitem(llm._settings, "email_model", "spark")
    assert llm.email_model() is None
