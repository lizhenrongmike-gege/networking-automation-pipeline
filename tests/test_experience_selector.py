import json

import pytest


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
