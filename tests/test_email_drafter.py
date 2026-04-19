from email_generator import (
    HiringSignal,
    RelevantExperience,
    RecipientInsightBundle,
    EmailDraft,
)


def test_hiring_signal_roundtrip_from_post():
    h = HiringSignal.model_validate({
        "role_mentioned": "Founding SE",
        "post_title_excerpt": "We're hiring a Founding Solutions Engineer...",
        "post_id": "7312345678901234567",
        "post_ts_iso": "2026-04-02T14:31:12+00:00",
    })
    assert h.role_mentioned == "Founding SE"


def test_hiring_signal_headline_source_allows_empties():
    h = HiringSignal.model_validate({
        "role_mentioned": "",
        "post_title_excerpt": "CEO — hiring engineers",
        "post_id": "",
        "post_ts_iso": "",
    })
    assert h.role_mentioned == ""
    assert h.post_id == ""


def test_recipient_insight_bundle_minimal():
    b = RecipientInsightBundle.model_validate({
        "best_signal": "role_and_company",
        "best_signal_quote": "works as CEO at Klarity",
        "best_signal_source": "fallback",
        "current_focus": "running Klarity",
        "inferred_challenge": "",
        "topical_overlap_keywords": [],
        "relevant_experience": [],
        "hiring_signal": None,
    })
    assert b.best_signal == "role_and_company"
    assert b.hiring_signal is None


def test_recipient_insight_bundle_rejects_unknown_signal():
    import pytest
    with pytest.raises(Exception):
        RecipientInsightBundle.model_validate({
            "best_signal": "made_up_signal",
            "best_signal_quote": "x",
            "best_signal_source": "x",
            "current_focus": "x",
            "inferred_challenge": "",
            "topical_overlap_keywords": [],
            "relevant_experience": [],
            "hiring_signal": None,
        })


def test_email_draft_roundtrip():
    d = EmailDraft.model_validate({
        "subject": "narrow agents at Klarity",
        "icebreaker": "Saw your post on agent-per-workflow vs monolithic LLMs.",
        "proof_line": "At Acme I built a LangGraph agent that cut TTV 21d to 6d.",
        "ask": "Would 15 minutes on narrow-agent eval be useful?",
    })
    assert d.subject.startswith("narrow")


# ─── Layer 2 / Email Drafter: _pick_flavor routing ──────────────────────────

from email_generator import _pick_flavor


def test_pick_flavor_hm_active_hiring():
    contact = {"persona": "hiring_manager", "active_hiring_signal": True}
    assert _pick_flavor(contact) == "active_hiring"


def test_pick_flavor_hm_no_signal():
    contact = {"persona": "hiring_manager", "active_hiring_signal": False}
    assert _pick_flavor(contact) == "standard"


def test_pick_flavor_hm_demoted_with_signal_still_standard():
    contact = {"persona": "hiring_manager", "active_hiring_signal": True,
               "_demoted_from": "hiring_manager"}
    assert _pick_flavor(contact) == "standard"


def test_pick_flavor_recruiter_ignores_signal():
    contact = {"persona": "recruiter", "active_hiring_signal": True}
    assert _pick_flavor(contact) == "standard"


def test_pick_flavor_missing_fields_default_standard():
    assert _pick_flavor({"persona": "hiring_manager"}) == "standard"
    assert _pick_flavor({}) == "standard"
