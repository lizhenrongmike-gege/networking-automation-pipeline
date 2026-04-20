import hashlib
import json
import os
import tempfile


def test_compose_summary_includes_all_surfaces():
    from scripts.build_ledger_index import compose_summary
    ach = {
        "action": "Shipped an agent framework.",
        "outcome": "Cut review time 50%.",
        "method": ["LangGraph", "Python"],
        "keywords_natural": ["agent", "LLM"],
    }
    text = compose_summary(ach, role="GTM Eng", company="Acme")
    assert "GTM Eng at Acme" in text
    assert "Shipped an agent framework" in text
    assert "Cut review time 50%" in text
    assert "LangGraph, Python" in text
    assert "agent, LLM" in text


def test_compose_summary_handles_missing_fields():
    from scripts.build_ledger_index import compose_summary
    ach = {"action": "Did a thing.", "outcome": "", "method": [], "keywords_natural": []}
    text = compose_summary(ach, role="R", company="C")
    assert "R at C" in text
    assert "Did a thing" in text


def test_sha256_of_file_is_stable():
    from scripts.build_ledger_index import sha256_of_file
    with tempfile.NamedTemporaryFile(delete=False, suffix=".yaml") as f:
        f.write(b"hello world")
        path = f.name
    try:
        h = sha256_of_file(path)
        assert h == hashlib.sha256(b"hello world").hexdigest()
    finally:
        os.unlink(path)


def test_iter_achievements_covers_work_and_projects(tmp_path):
    from scripts.build_ledger_index import iter_achievements
    ledger = {
        "work_experience": [
            {"role": "R1", "company": "C1", "achievements": [
                {"id": "w1", "action": "a", "keywords_natural": ["k"]},
            ]},
        ],
        "independent_projects": [
            {"project_name": "P1", "achievements": [
                {"id": "p1", "action": "b", "keywords_natural": []},
            ]},
        ],
    }
    entries = list(iter_achievements(ledger))
    assert len(entries) == 2
    roles = [e[0] for e in entries]
    companies = [e[1] for e in entries]
    ids = [e[2]["id"] for e in entries]
    assert "R1" in roles and "P1" in roles
    assert "C1" in companies and "Independent" in companies
    assert {"w1", "p1"} == set(ids)


def test_build_sidecar_dry_run_writes_no_api(tmp_path, monkeypatch):
    from scripts.build_ledger_index import build_sidecar

    ledger_path = tmp_path / "ledger.yaml"
    ledger_path.write_text(
        "work_experience:\n"
        "- role: R1\n"
        "  company: C1\n"
        "  achievements:\n"
        "  - id: w1\n"
        "    action: Did a thing.\n"
        "    outcome: It worked.\n"
        "    method: [Python]\n"
        "    keywords_natural: [thing]\n"
        "independent_projects: []\n"
    )
    index_path = tmp_path / "ledger.index.json"

    build_sidecar(
        ledger_path=str(ledger_path),
        index_path=str(index_path),
        embed_fn=None,
        rebuild=False,
    )

    assert index_path.exists()
    data = json.loads(index_path.read_text())
    assert data["schema_version"] == 1
    assert data["embedding_model"] == "text-embedding-3-small"
    assert data["embedding_dim"] == 1536
    assert len(data["achievements"]) == 1
    entry = data["achievements"][0]
    assert entry["id"] == "w1"
    assert entry["company"] == "C1"
    assert entry["role"] == "R1"
    assert "Did a thing" in entry["summary_text"]
    assert entry["embedding"] == [0.0] * 1536


def test_build_sidecar_skips_when_hash_matches(tmp_path):
    from scripts.build_ledger_index import build_sidecar
    ledger_path = tmp_path / "ledger.yaml"
    ledger_path.write_text(
        "work_experience:\n"
        "- role: R\n"
        "  company: C\n"
        "  achievements:\n"
        "  - id: w1\n"
        "    action: Did.\n"
        "    keywords_natural: []\n"
        "independent_projects: []\n"
    )
    index_path = tmp_path / "idx.json"

    calls = {"n": 0}
    def counting_embed(_text):
        calls["n"] += 1
        return [0.1] * 1536

    build_sidecar(str(ledger_path), str(index_path), counting_embed, rebuild=False)
    assert calls["n"] == 1
    build_sidecar(str(ledger_path), str(index_path), counting_embed, rebuild=False)
    assert calls["n"] == 1  # second call skipped


def test_build_sidecar_rebuilds_on_model_mismatch(tmp_path):
    import json
    from scripts.build_ledger_index import build_sidecar, sha256_of_file
    ledger_path = tmp_path / "ledger.yaml"
    ledger_path.write_text(
        "work_experience:\n"
        "- role: R\n"
        "  company: C\n"
        "  achievements:\n"
        "  - id: w1\n"
        "    action: Did.\n"
        "    keywords_natural: []\n"
        "independent_projects: []\n"
    )
    index_path = tmp_path / "idx.json"
    # Pre-populate with wrong model but correct hash.
    index_path.write_text(json.dumps({
        "schema_version": 1,
        "ledger_sha256": sha256_of_file(str(ledger_path)),
        "embedding_model": "text-embedding-3-large",
        "embedding_dim": 1536,
        "built_at": "2026-04-19T00:00:00+00:00",
        "achievements": [],
    }))
    build_sidecar(str(ledger_path), str(index_path), embed_fn=None, rebuild=False)
    data = json.loads(index_path.read_text())
    assert data["embedding_model"] == "text-embedding-3-small"
