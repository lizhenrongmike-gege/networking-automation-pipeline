import hashlib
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
