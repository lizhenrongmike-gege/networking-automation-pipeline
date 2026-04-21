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
