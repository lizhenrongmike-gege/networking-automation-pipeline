import os
import pytest


@pytest.fixture(autouse=True)
def _point_career_ledger_path(monkeypatch):
    """Force CAREER_LEDGER_PATH to the in-repo ledger for all tests.

    The module default points to an external path that may not exist in
    every dev environment; tests that read it need a stable local target.
    """
    import email_generator as eg
    repo_ledger = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "career_ledger.yaml",
    )
    if os.path.exists(repo_ledger):
        monkeypatch.setattr(eg, "CAREER_LEDGER_PATH", repo_ledger)
        repo_index = os.path.join(os.path.dirname(repo_ledger), "career_ledger.index.json")
        monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", repo_index)


@pytest.fixture(autouse=True)
def _point_experience_bullets_path(monkeypatch):
    try:
        import experience_selector as selector
    except ModuleNotFoundError:
        return

    fixture_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "fixtures",
        "experience_bullets.test.json",
    )
    monkeypatch.setattr(selector, "EXPERIENCE_BULLETS_PATH", fixture_path)
    if hasattr(selector, "_POOL_CACHE"):
        selector._POOL_CACHE.clear()
