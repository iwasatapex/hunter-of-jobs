import pytest
import yaml

from job_agent import settings

SAMPLE = """candidate:
  name: "X"   # your name

applying:
  dry_run: true          # flip later
  max_per_day: 10
  attach: both

sources:
  linkedin_alerts:
    enabled: true        # nested, must never be touched
"""


@pytest.fixture
def cfg_file(tmp_path):
    p = tmp_path / "config.yaml"
    p.write_text(SAMPLE)
    return p


def test_changes_value_and_keeps_comment(cfg_file):
    settings.set_value("applying", "dry_run", False, cfg_file)
    text = cfg_file.read_text()
    assert "  dry_run: false          # flip later\n" in text
    assert text.replace("false", "true", 1) == SAMPLE  # nothing else moved


def test_inserts_missing_key_and_section(cfg_file):
    settings.set_value("applying", "bcc_yourself", True, cfg_file)
    settings.set_value("run", "limit", 5, cfg_file)
    data = yaml.safe_load(cfg_file.read_text())
    assert data["applying"]["bcc_yourself"] is True and data["applying"]["max_per_day"] == 10
    assert data["run"] == {"limit": 5}


def test_quotes_strings_with_colons(cfg_file):
    settings.set_value("llm", "model", "ornith:35b", cfg_file)
    assert yaml.safe_load(cfg_file.read_text())["llm"]["model"] == "ornith:35b"


def test_nested_keys_untouched(cfg_file):
    settings.set_value("sources", "enabled", False, cfg_file)  # a 2-space key, not the nested one
    data = yaml.safe_load(cfg_file.read_text())
    assert data["sources"]["linkedin_alerts"]["enabled"] is True


def test_restores_file_if_result_is_broken(cfg_file, monkeypatch):
    monkeypatch.setattr(settings.yaml, "safe_load", lambda _: (_ for _ in ()).throw(ValueError("boom")))
    with pytest.raises(ValueError):
        settings.set_value("applying", "dry_run", False, cfg_file)
    assert cfg_file.read_text() == SAMPLE
