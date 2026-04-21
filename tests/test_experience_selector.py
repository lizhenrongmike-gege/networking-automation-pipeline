import json

import pytest


@pytest.fixture(autouse=True)
def _isolate_selector_log_path(tmp_path, monkeypatch):
    import experience_selector as selector

    monkeypatch.setattr(selector, "ENRICHMENT_FILL_LOG_PATH", str(tmp_path / "selector.jsonl"))


def test_load_experience_pool_reads_fixture():
    import experience_selector as selector

    pool = selector.load_experience_pool()

    assert [item["id"] for item in pool] == [
        "bullet_agent",
        "bullet_kyc",
        "bullet_outbound",
    ]
    assert pool[0]["proof_line"].startswith("I shipped a LangGraph")


def test_load_experience_pool_missing_file_raises(tmp_path, monkeypatch):
    import experience_selector as selector

    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(tmp_path / "missing.json"))
    selector._POOL_CACHE.clear()

    with pytest.raises(RuntimeError, match="experience_bullets"):
        selector.load_experience_pool()


def test_load_experience_pool_rejects_duplicate_ids(tmp_path, monkeypatch):
    import experience_selector as selector

    path = tmp_path / "dupes.json"
    path.write_text(json.dumps({
        "experiences": [
            {"id": "same", "tags": ["a"], "proof_line": "one", "source_ledger_id": "x"},
            {"id": "same", "tags": ["b"], "proof_line": "two", "source_ledger_id": "y"},
        ]
    }))
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(path))
    selector._POOL_CACHE.clear()

    with pytest.raises(RuntimeError, match="duplicate"):
        selector.load_experience_pool()


def test_load_experience_pool_rejects_non_dict_root(tmp_path, monkeypatch):
    import experience_selector as selector

    path = tmp_path / "list_root.json"
    path.write_text(json.dumps(["not", "a", "dict"]))
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(path))
    selector._POOL_CACHE.clear()

    with pytest.raises(RuntimeError, match="must be a JSON object"):
        selector.load_experience_pool()


def test_load_experience_pool_rejects_non_string_fields(tmp_path, monkeypatch):
    import experience_selector as selector

    path = tmp_path / "bad_types.json"
    path.write_text(json.dumps({
        "experiences": [
            {
                "id": "ok",
                "tags": ["ok"],
                "proof_line": 1,
                "source_ledger_id": "x",
            }
        ]
    }))
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(path))
    selector._POOL_CACHE.clear()

    with pytest.raises(RuntimeError, match="non-empty string"):
        selector.load_experience_pool()


def test_load_experience_pool_rejects_non_string_tags(tmp_path, monkeypatch):
    import experience_selector as selector

    path = tmp_path / "bad_tags.json"
    path.write_text(json.dumps({
        "experiences": [
            {
                "id": "ok",
                "tags": ["ok", 3],
                "proof_line": "one",
                "source_ledger_id": "x",
            }
        ]
    }))
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(path))
    selector._POOL_CACHE.clear()

    with pytest.raises(RuntimeError, match="tags must be non-empty strings"):
        selector.load_experience_pool()


def test_load_experience_pool_rejects_invalid_json(tmp_path, monkeypatch):
    import experience_selector as selector

    path = tmp_path / "invalid.json"
    path.write_text("{")
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(path))
    selector._POOL_CACHE.clear()

    with pytest.raises(RuntimeError, match="invalid JSON"):
        selector.load_experience_pool()


def test_load_experience_pool_returns_defensive_copy():
    import experience_selector as selector

    selector._POOL_CACHE.clear()
    first = selector.load_experience_pool()
    first[0]["tags"].append("mutated")
    first.append({"id": "new"})

    second = selector.load_experience_pool()

    assert [item["id"] for item in second] == [
        "bullet_agent",
        "bullet_kyc",
        "bullet_outbound",
    ]
    assert "mutated" not in second[0]["tags"]


def test_load_experience_pool_reads_production_pool_path(monkeypatch):
    import experience_selector as selector
    from pathlib import Path

    repo_root = Path(selector.__file__).resolve().parent
    prod_path = repo_root / "data" / "experience_bullets.json"
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(prod_path))
    selector._POOL_CACHE.clear()

    pool = selector.load_experience_pool()

    assert pool[0]["id"] == "bullet_conversion_lifecycle"
    assert pool[1]["id"] == "bullet_analytics_instrumentation"
    assert len(pool) >= 3


def test_call_selector_llm_returns_parsed_id(monkeypatch):
    import experience_selector as selector

    captured = {}

    class _Parsed:
        chosen_experience_id = "bullet_agent"

    class _Message:
        parsed = _Parsed()

    class _Choice:
        message = _Message()

    class _Response:
        choices = [_Choice()]

    class _Completions:
        def parse(self, **kwargs):
            captured.update(kwargs)
            return _Response()

    class _Chat:
        completions = _Completions()

    class _Beta:
        chat = _Chat()

    class _Client:
        beta = _Beta()

    monkeypatch.setattr(selector, "client", _Client())
    pool = selector.load_experience_pool()

    chosen = selector._call_selector_llm(
        icebreaker_text="Saw your post on agent-per-workflow systems.",
        experiences=pool,
        recipient_ctx={"recipient_role": "Head of Solutions", "jd_title": "Solutions Engineer"},
    )

    assert chosen == "bullet_agent"
    assert captured["model"] == selector._SELECTOR_MODEL
    assert captured["temperature"] == 0.2
    assert "Return only the id" in captured["messages"][0]["content"]
    assert "bullet_agent" in captured["messages"][1]["content"]


def test_selector_module_import_is_lazy_for_openai_client(monkeypatch):
    import importlib.util
    import sys
    import types
    from pathlib import Path

    import experience_selector as selector

    class _RaisingOpenAI:
        def __init__(self, *args, **kwargs):
            raise AssertionError("OpenAI should not be constructed during import")

    fake_openai = types.ModuleType("openai")
    fake_openai.OpenAI = _RaisingOpenAI
    monkeypatch.setitem(sys.modules, "openai", fake_openai)

    module_name = "experience_selector_lazy_import_check"
    monkeypatch.delitem(sys.modules, module_name, raising=False)
    spec = importlib.util.spec_from_file_location(module_name, Path(selector.__file__))
    module = importlib.util.module_from_spec(spec)

    spec.loader.exec_module(module)

    pool = module.load_experience_pool()
    assert pool
    assert all("id" in item for item in pool)

    with pytest.raises(AssertionError, match="OpenAI should not be constructed during import"):
        module._call_selector_llm(
            icebreaker_text="Saw your post on agent-per-workflow systems.",
            experiences=pool,
            recipient_ctx={"recipient_role": "Head of Solutions", "jd_title": "Solutions Engineer"},
        )


def test_select_experience_happy_path(monkeypatch):
    import experience_selector as selector

    monkeypatch.setattr(selector, "_call_selector_llm", lambda **kwargs: "bullet_agent")

    out = selector.select_experience(
        icebreaker_text="Their post was about agent workflow boundaries.",
        recipient_ctx={"recipient_role": "Head of Solutions", "jd_title": "Solutions Engineer"},
        fallback_fn=lambda: "fallback should not run",
    )

    assert out == {
        "proof_line": "I shipped a LangGraph workflow that cut post-sales handoff time from 21 days to 6 days.",
        "source": "llm",
        "experience_id": "bullet_agent",
    }


def test_select_experience_unknown_id_falls_back(monkeypatch):
    import experience_selector as selector

    monkeypatch.setattr(selector, "_call_selector_llm", lambda **kwargs: "missing")

    out = selector.select_experience(
        icebreaker_text="Their post was about agent workflow boundaries.",
        recipient_ctx={},
        fallback_fn=lambda: "At LegacyCo, I shipped a fallback proof line",
    )

    assert out["source"] == "fallback"
    assert out["experience_id"] is None
    assert out["proof_line"] == "At LegacyCo, I shipped a fallback proof line"


def test_select_experience_empty_icebreaker_falls_back_without_llm(monkeypatch):
    import experience_selector as selector

    def fail(**kwargs):
        raise AssertionError("LLM should not be called")

    monkeypatch.setattr(selector, "_call_selector_llm", fail)

    out = selector.select_experience(
        icebreaker_text="",
        recipient_ctx={},
        fallback_fn=lambda: "semantic fallback",
    )

    assert out == {"proof_line": "semantic fallback", "source": "fallback", "experience_id": None}


def test_select_experience_api_error_falls_back(monkeypatch):
    import experience_selector as selector

    def boom(**kwargs):
        raise TimeoutError("slow")

    monkeypatch.setattr(selector, "_call_selector_llm", boom)

    out = selector.select_experience(
        icebreaker_text="agent workflow post",
        recipient_ctx={},
        fallback_fn=lambda: "semantic fallback",
    )

    assert out["source"] == "fallback"
    assert out["proof_line"] == "semantic fallback"


def test_select_experience_logs_fallback(tmp_path, monkeypatch):
    import json
    import experience_selector as selector

    log_path = tmp_path / "selector.jsonl"
    monkeypatch.setattr(selector, "ENRICHMENT_FILL_LOG_PATH", str(log_path))
    monkeypatch.setattr(selector, "_call_selector_llm", lambda **kwargs: "missing")

    selector.select_experience(
        icebreaker_text="agent workflow post",
        recipient_ctx={"recipient_role": "Director"},
        fallback_fn=lambda: "semantic fallback",
    )

    rows = [json.loads(line) for line in log_path.read_text().splitlines()]
    assert rows[-1]["event"] == "experience_selector"
    assert rows[-1]["timestamp"]
    assert rows[-1]["source"] == "fallback"
    assert rows[-1]["reason"] == "unknown_id"


def test_select_experience_empty_pool_falls_back(tmp_path, monkeypatch):
    import json
    import experience_selector as selector

    path = tmp_path / "empty_pool.json"
    path.write_text(json.dumps({"experiences": []}))
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", str(path))
    monkeypatch.setattr(selector, "_call_selector_llm", lambda **kwargs: "missing")
    selector._POOL_CACHE.clear()

    out = selector.select_experience(
        icebreaker_text="agent workflow post",
        recipient_ctx={},
        fallback_fn=lambda: "semantic fallback",
    )

    assert out == {"proof_line": "semantic fallback", "source": "fallback", "experience_id": None}


def test_select_experience_logs_plain_filename(tmp_path, monkeypatch):
    import experience_selector as selector

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(selector, "ENRICHMENT_FILL_LOG_PATH", "selector.jsonl")
    monkeypatch.setattr(selector, "_call_selector_llm", lambda **kwargs: "missing")

    selector.select_experience(
        icebreaker_text="agent workflow post",
        recipient_ctx={"recipient_role": "Director"},
        fallback_fn=lambda: "semantic fallback",
    )

    log_path = tmp_path / "selector.jsonl"
    rows = [json.loads(line) for line in log_path.read_text().splitlines()]
    assert rows[-1]["event"] == "experience_selector"
    assert rows[-1]["timestamp"]
    assert rows[-1]["source"] == "fallback"
