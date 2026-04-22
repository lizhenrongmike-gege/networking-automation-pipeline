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


def test_recipient_insight_bundle_accepts_icebreaker_text():
    b = RecipientInsightBundle.model_validate({
        "best_signal": "post_insight",
        "best_signal_quote": "agent-per-workflow",
        "best_signal_source": "post:1",
        "current_focus": "agent workflows",
        "inferred_challenge": "",
        "topical_overlap_keywords": ["agent"],
        "relevant_experience": [],
        "hiring_signal": None,
        "icebreaker_text": "Saw your point on agent-per-workflow systems. That maps to the SE role.",
    })
    assert b.icebreaker_text.startswith("Saw your point")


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


# ─── Layer 1: summarize_recipient fallback path ──────────────────────────────

from unittest.mock import patch
from email_generator import EmailGenerator


def _make_generator():
    # The prompt-building tests only need the instance methods, not file-backed init.
    gen = EmailGenerator.__new__(EmailGenerator)
    gen.user_profile = {"name": "", "linkedin_url": "", "education": {}, "email": "", "phone": ""}
    gen.career_ledger = {}
    gen._ledger_index = None
    return gen


def test_layer1_prompt_requests_icebreaker_text():
    gen = _make_generator()
    prompt = gen._build_layer1_user_prompt(
        {"first_name": "A", "last_name": "B", "persona": "hiring_manager"},
        {"role_title": "Solutions Engineer", "core_skills": [], "domain_keywords": []},
        {},
    )
    assert "icebreaker_text" in prompt


def test_summarize_recipient_fallback_on_double_parse_failure():
    gen = _make_generator()
    contact = {
        "headline": "CEO at Klarity",
        "current_title": "CEO",
        "enriched_company": "Klarity",
        "about": "",
        "post_items": [],
        "experience": [],
        "active_hiring_signal": False,
        "hiring_signal_post": {},
    }
    jd_data = {"role_title": "SE", "strategic_goal": "", "core_skills": [], "domain_keywords": []}

    # Force both LLM attempts to raise — fallback bundle should return.
    with patch("email_generator._call_layer1_llm", side_effect=Exception("parse fail")):
        bundle = gen.summarize_recipient(contact, jd_data, research_brief={})

    assert isinstance(bundle, RecipientInsightBundle)
    assert bundle.best_signal == "role_and_company"
    assert "CEO" in bundle.best_signal_quote and "Klarity" in bundle.best_signal_quote
    assert bundle.best_signal_source == "fallback"
    assert bundle.hiring_signal is None


def test_summarize_recipient_fills_empty_icebreaker_text():
    gen = _make_generator()
    contact = {
        "headline": "CEO at Klarity",
        "current_title": "CEO",
        "enriched_company": "Klarity",
        "about": "",
        "post_items": [],
        "experience": [],
        "active_hiring_signal": False,
        "hiring_signal_post": {},
    }
    jd_data = {"role_title": "SE", "strategic_goal": "", "core_skills": [], "domain_keywords": []}
    llm_bundle = RecipientInsightBundle.model_validate({
        "best_signal": "post_insight",
        "best_signal_quote": "agent-per-workflow",
        "best_signal_source": "post:1",
        "current_focus": "agent workflows",
        "inferred_challenge": "",
        "topical_overlap_keywords": ["agent"],
        "relevant_experience": [],
        "hiring_signal": None,
    })

    with patch("email_generator._call_layer1_llm", return_value=llm_bundle):
        bundle = gen.summarize_recipient(contact, jd_data, research_brief={})

    assert bundle.icebreaker_text.strip()
    assert "agent-per-workflow" in bundle.icebreaker_text or "agent workflows" in bundle.icebreaker_text


def test_summarize_recipient_fallback_preserves_hiring_signal():
    gen = _make_generator()
    contact = {
        "headline": "CEO at Klarity",
        "current_title": "CEO",
        "enriched_company": "Klarity",
        "about": "",
        "post_items": [],
        "experience": [],
        "active_hiring_signal": True,
        "hiring_signal_post": {
            "post_id": "123",
            "post_title_excerpt": "We're hiring a Founding SE",
            "post_ts_iso": "2026-04-01T00:00:00+00:00",
            "source": "post",
        },
    }
    jd_data = {"role_title": "SE", "strategic_goal": "", "core_skills": [], "domain_keywords": []}

    with patch("email_generator._call_layer1_llm", side_effect=Exception("parse fail")):
        bundle = gen.summarize_recipient(contact, jd_data, research_brief={})

    # Even in fallback, hiring_signal must be populated if the flag is set.
    assert bundle.hiring_signal is not None
    assert bundle.hiring_signal.post_id == "123"


def test_compose_email_fallback_standard_hm():
    gen = _make_generator()
    bundle = RecipientInsightBundle(
        best_signal="about_claim",
        best_signal_quote="We just shipped a new agent framework for finance teams.",
        best_signal_source="about",
        current_focus="scaling Klarity's agent framework across enterprise accounts",
        inferred_challenge="keeping agent eval cost low at scale",
        topical_overlap_keywords=["agent", "b2b saas"],
        relevant_experience=[],
        hiring_signal=None,
    )
    jd_data = {"role_title": "Founding Solutions Engineer", "strategic_goal": "own post-sales delivery"}
    achievement = "At Acme, I built a LangGraph agent that cut post-sales TTV from 21d to 6d."
    recipient = {"first_name": "Andrew", "enriched_company": "Klarity"}

    with patch("email_generator._call_layer2_llm", side_effect=Exception("parse fail")):
        draft = gen.compose_email(
            bundle=bundle,
            persona="hiring_manager",
            flavor="standard",
            jd_data=jd_data,
            achievement_text=achievement,
            recipient=recipient,
        )

    assert isinstance(draft, EmailDraft)
    # Fallback icebreaker should quote the bundle's best_signal_quote.
    assert "agent framework" in draft.icebreaker
    assert draft.proof_line == achievement
    assert "15 minutes" in draft.ask or "15-minute" in draft.ask


def test_compose_email_fallback_active_hiring():
    gen = _make_generator()
    hs = HiringSignal(
        role_mentioned="Founding SE",
        post_title_excerpt="We're hiring a Founding Solutions Engineer",
        post_id="123",
        post_ts_iso="2026-04-01T00:00:00+00:00",
    )
    bundle = RecipientInsightBundle(
        best_signal="hiring_post",
        best_signal_quote="We're hiring a Founding Solutions Engineer",
        best_signal_source="post:123",
        current_focus="hiring a Founding SE for post-sales",
        inferred_challenge="post-sales delivery at scale",
        topical_overlap_keywords=["post-sales"],
        relevant_experience=[],
        hiring_signal=hs,
    )
    recipient = {"first_name": "Andrew", "enriched_company": "Klarity"}
    jd = {"role_title": "Founding SE", "strategic_goal": "own post-sales"}

    with patch("email_generator._call_layer2_llm", side_effect=Exception("parse fail")):
        draft = gen.compose_email(
            bundle=bundle,
            persona="hiring_manager",
            flavor="active_hiring",
            jd_data=jd,
            achievement_text="At Acme, I cut TTV 21d to 6d.",
            recipient=recipient,
        )

    assert "before i apply" in draft.ask.lower()


def test_compose_email_llm_source_uses_verbatim_prompt(monkeypatch):
    gen = _make_generator()
    bundle = _fake_bundle(quote="agent workflows", focus="workflow design")
    captured = {}

    def fake_layer2(system_prompt, user_prompt):
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        return EmailDraft(subject="s", icebreaker="ice.", proof_line="proof.", ask="ask?")

    monkeypatch.setattr("email_generator._call_layer2_llm", fake_layer2)
    gen.compose_email(
        bundle=bundle,
        persona="hiring_manager",
        flavor="standard",
        jd_data={"role_title": "SE", "strategic_goal": ""},
        achievement_text="I shipped a LangGraph workflow.",
        recipient={"first_name": "A", "enriched_company": "Klarity"},
        proof_source="llm",
    )

    assert "Place it in the body verbatim" in captured["system"]
    assert "Never paraphrase" in captured["system"]
    assert "Drawing on X" in captured["system"]
    assert "leveraging" in captured["system"]


def test_compose_email_fallback_source_keeps_legacy_paraphrase_prompt(monkeypatch):
    gen = _make_generator()
    bundle = _fake_bundle(quote="agent workflows", focus="workflow design")
    captured = {}

    def fake_layer2(system_prompt, user_prompt):
        captured["system"] = system_prompt
        return EmailDraft(subject="s", icebreaker="ice.", proof_line="proof.", ask="ask?")

    monkeypatch.setattr("email_generator._call_layer2_llm", fake_layer2)
    gen.compose_email(
        bundle=bundle,
        persona="hiring_manager",
        flavor="standard",
        jd_data={"role_title": "SE", "strategic_goal": ""},
        achievement_text="At LegacyCo, I shipped X.",
        recipient={"first_name": "A", "enriched_company": "Klarity"},
        proof_source="fallback",
    )

    assert "Paraphrase achievement_text" in captured["system"]
    assert "Place it in the body verbatim" not in captured["system"]
    assert "leveraging" in captured["system"]


def test_select_proof_point_uses_bundle_keywords(monkeypatch):
    gen = _make_generator()
    # Stub career ledger so the assertion is deterministic.
    gen.career_ledger = {
        "work_experience": [
            {"role": "SE", "company": "Acme",
             "achievements": [
                 {"action": "I built a LangGraph agent that cut post-sales TTV 21d to 6d.",
                  "keywords_natural": ["langgraph", "agent", "b2b saas"]},
                 {"action": "I wrote a marketing email.",
                  "keywords_natural": ["copywriting"]},
             ]},
        ],
        "independent_projects": [],
    }
    jd = {"role_title": "SE", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []}
    # Without keyword hint: no JD keywords match either achievement, falls back to first.
    # With bundle keywords ["agent"], the first achievement should rank highest.
    result = gen._select_proof_point(jd, extra_keywords=["agent"])
    assert "LangGraph" in result


# ─── Layer 3: _render_email_from_slots deterministic assembly ──────────────────

def test_render_email_from_slots_basic():
    gen = _make_generator()
    draft = EmailDraft(
        subject="narrow agents at Klarity",
        icebreaker="Saw your post on agent-per-workflow vs monolithic LLMs.",
        proof_line="At Acme I built a LangGraph agent that cut TTV 21d to 6d.",
        ask="Would 15 minutes on narrow-agent eval be useful?",
    )
    recipient = {"first_name": "Andrew"}
    out = gen._render_email_from_slots(draft, recipient)
    assert out["subject"] == "narrow agents at Klarity"
    assert out["body"].startswith("Hi Andrew,")
    # Slot order: icebreaker, proof_line, ask, signature.
    ice_at = out["body"].index(draft.icebreaker)
    proof_at = out["body"].index(draft.proof_line)
    ask_at = out["body"].index(draft.ask)
    assert ice_at < proof_at < ask_at


def test_render_email_invalid_first_name_falls_back_to_there():
    gen = _make_generator()
    draft = EmailDraft(
        subject="x y",
        icebreaker="a b c d e f g h i j k l m n o p q r s t.",
        proof_line="a b c d e f g h i j k l m n o p q r s t.",
        ask="a b c d e f g h i j k l m n o.",
    )
    out = gen._render_email_from_slots(draft, {"first_name": "Recruiter"})
    assert out["body"].startswith("Hi There,")


# ─── Layer 3: _enforce_slot_lengths deterministic length trim ────────────────

def test_enforce_slot_lengths_trims_proof_first():
    gen = _make_generator()
    long_text = " ".join(["word"] * 71)  # 71 words each
    draft = EmailDraft(
        subject="x y",
        icebreaker=long_text,
        proof_line=long_text,
        ask="Would 15 minutes on this be useful?",
    )
    out = gen._enforce_slot_lengths(draft)
    assert len(out.proof_line.split()) <= 25
    assert out.ask == draft.ask


def test_enforce_slot_lengths_trims_icebreaker_if_still_over():
    gen = _make_generator()
    long_text = " ".join(["word"] * 200)
    draft = EmailDraft(
        subject="x y",
        icebreaker=long_text,
        proof_line=long_text,
        ask="Would 15 minutes on this be useful?",
    )
    out = gen._enforce_slot_lengths(draft)
    assert len(out.proof_line.split()) <= 25
    assert len(out.icebreaker.split()) <= 20
    assert out.ask == draft.ask


def test_enforce_slot_lengths_under_budget_unchanged():
    gen = _make_generator()
    draft = EmailDraft(
        subject="x y",
        icebreaker="a b c d e f g h i j k l m n o p q r s t u v w x y.",  # 26 words -> under 35
        proof_line="a b c d e f g h i j k l m n o p q r s t.",  # 20 words
        ask="Would 15 minutes on this be useful?",
    )
    out = gen._enforce_slot_lengths(draft)
    assert out.icebreaker == draft.icebreaker
    assert out.proof_line == draft.proof_line


# ─── Layer 3: _scan_banned_phrases post-check for slots ──────────────────────

def test_scan_banned_phrases_strips_offending_sentence():
    gen = _make_generator()
    draft = EmailDraft(
        subject="quick note",
        icebreaker="Hope this email finds you well. Saw your post on agent eval — sharp take.",
        proof_line="At Acme I cut TTV 21d to 6d.",
        ask="Would 15 minutes be useful?",
    )
    out = gen._scan_banned_phrases(draft)
    assert "hope this email finds you well" not in out.icebreaker.lower()
    assert "agent eval" in out.icebreaker


def test_scan_banned_phrases_empty_slot_gets_fallback():
    gen = _make_generator()
    draft = EmailDraft(
        subject="x y",
        icebreaker="Hope this email finds you well.",  # whole slot is a banned phrase
        proof_line="At Acme I cut TTV.",
        ask="Would 15 minutes on this be useful?",
    )
    out = gen._scan_banned_phrases(draft)
    # Stripping the only sentence empties the slot → pipeline supplies a minimal fallback icebreaker.
    assert len(out.icebreaker.strip()) > 0


def test_enforce_slot_lengths_preserves_proof_line_when_requested():
    gen = _make_generator()
    proof_line = " ".join(["proof"] * 25)
    long_icebreaker = " ".join(["ice"] * 200)
    draft = EmailDraft(
        subject="x y",
        icebreaker=long_icebreaker,
        proof_line=proof_line,
        ask="Would 15 minutes on this be useful?",
    )

    out = gen._enforce_slot_lengths(draft, preserve_proof_line=True)

    assert out.proof_line == proof_line
    assert len(out.icebreaker.split()) <= 20


def test_enforce_slot_lengths_default_still_trims_proof_first():
    gen = _make_generator()
    proof_line = " ".join(["proof"] * 40)
    long_icebreaker = " ".join(["ice"] * 200)
    draft = EmailDraft(
        subject="x y",
        icebreaker=long_icebreaker,
        proof_line=proof_line,
        ask="Would 15 minutes on this be useful?",
    )

    out = gen._enforce_slot_lengths(draft)

    assert out.proof_line != proof_line
    assert len(out.proof_line.split()) <= 25


def test_scan_banned_phrases_can_preserve_proof_line_verbatim():
    gen = _make_generator()
    proof_line = "Hope this email finds you well. I shipped work."
    draft = EmailDraft(
        subject="Hope this email finds you well. quick note.",
        icebreaker="Hope this email finds you well. Saw your post.",
        proof_line=proof_line,
        ask="Hope this email finds you well. Would 15 minutes be useful?",
    )

    out = gen._scan_banned_phrases(draft, preserve_proof_line=True)

    assert out.proof_line == proof_line
    assert "hope this email finds you well" not in out.subject.lower()
    assert "hope this email finds you well" not in out.icebreaker.lower()
    assert "hope this email finds you well" not in out.ask.lower()


# ─── Task 11: _generate_email_two_layer orchestrator + generate_email dispatcher ─

def test_generate_email_two_layer_routes_hm_through_new_path():
    gen = _make_generator()

    fake_bundle = RecipientInsightBundle(
        best_signal="post_insight",
        best_signal_quote="Agent-per-workflow beats monolithic LLMs for finance automation.",
        best_signal_source="post:7312",
        current_focus="scaling narrow agents for accounting teams",
        inferred_challenge="keeping eval cost low at scale",
        topical_overlap_keywords=["agent", "b2b saas"],
        relevant_experience=[],
        hiring_signal=None,
    )
    fake_draft = EmailDraft(
        subject="narrow agents at Klarity",
        icebreaker="Saw your post on agent-per-workflow vs monolithic LLMs — the narrow-wins point landed.",
        proof_line="At Acme I built a LangGraph agent that cut post-sales TTV from 21d to 6d.",
        ask="Would 15 minutes on narrow-agent eval be useful? Happy to keep it to email.",
    )

    contact = {
        "persona": "hiring_manager",
        "active_hiring_signal": False,
        "first_name": "Andrew", "last_name": "Antos",
        "enriched_company": "Klarity",
    }
    jd = {"role_title": "Founding SE", "strategic_goal": "own post-sales",
          "core_skills": [], "domain_keywords": [], "niche_tech_stack": []}

    with patch("email_generator._call_layer1_llm", return_value=fake_bundle), \
         patch("email_generator._call_layer2_llm", return_value=fake_draft):
        out = gen.generate_email("hiring_manager", jd, contact, research_brief={})

    assert out["subject"] == "narrow agents at Klarity"
    assert out["body"].startswith("Hi Andrew,")
    assert "LangGraph" in out["body"]


def test_generate_email_non_hm_persona_stays_on_single_layer(monkeypatch):
    gen = _make_generator()
    # Sentinel: if two-layer path is invoked, these raise.
    monkeypatch.setattr("email_generator._call_layer1_llm",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("layer1 should not run")))
    monkeypatch.setattr("email_generator._call_layer2_llm",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("layer2 should not run")))
    # The old generate_icebreaker path hits gpt-4o; stub it too.
    from email_generator import IcebreakerOutput

    def _fake_old(*args, **kwargs):
        return IcebreakerOutput(
            icebreaker="Short opener.",
            company_short="Acme",
            role_short="the SE role",
            their_challenge="",
            subject_hook="quick hello",
            curiosity_question="What's your favorite problem lately?",
        )
    monkeypatch.setattr(EmailGenerator, "generate_icebreaker", _fake_old)

    contact = {"persona": "senior_ic", "first_name": "Dana", "company": "Acme"}
    jd = {"role_title": "Analyst", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []}
    out = gen.generate_email("senior_ic", jd, contact, research_brief={})
    assert "subject" in out and "body" in out


def test_two_layer_path_uses_llm_experience_selector(monkeypatch):
    gen = _make_generator()
    fake_bundle = RecipientInsightBundle(
        best_signal="post_insight",
        best_signal_quote="Narrow agents beat monolithic LLMs.",
        best_signal_source="post:1",
        current_focus="scaling narrow agents",
        inferred_challenge="eval cost at scale",
        topical_overlap_keywords=["agent"],
        relevant_experience=[],
        hiring_signal=None,
        icebreaker_text="Saw your point on narrow agents beating monoliths.",
    )
    fake_draft = EmailDraft(
        subject="narrow agents",
        icebreaker="Saw your point on narrow agents.",
        proof_line="I shipped a LangGraph workflow that cut post-sales handoff time from 21 days to 6 days.",
        ask="Would 15 minutes on eval design be useful?",
    )

    calls = []

    def fake_select(**kwargs):
        calls.append(kwargs)
        return {
            "proof_line": "I shipped a LangGraph workflow that cut post-sales handoff time from 21 days to 6 days.",
            "source": "llm",
            "experience_id": "bullet_agent",
        }

    captured = {}

    def fake_compose(self, **kwargs):
        captured.update(kwargs)
        return fake_draft

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "true")
    monkeypatch.setattr("email_generator.select_experience", fake_select)
    monkeypatch.setattr("email_generator._call_layer1_llm", lambda *a, **k: fake_bundle)
    monkeypatch.setattr(EmailGenerator, "compose_email", fake_compose)

    out = gen.generate_email(
        "hiring_manager",
        {"role_title": "SE", "strategic_goal": "", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []},
        {"persona": "hiring_manager", "first_name": "A", "enriched_company": "Klarity"},
        research_brief={},
    )

    assert len(calls) == 1
    assert calls[0]["icebreaker_text"] == fake_bundle.icebreaker_text
    assert captured["achievement_text"].startswith("I shipped a LangGraph")
    assert captured["proof_source"] == "llm"
    assert "I shipped a LangGraph workflow" in out["body"]


def test_two_layer_selector_flag_false_uses_semantic(monkeypatch):
    gen = _make_generator()
    fake_bundle = _fake_bundle(quote="agent workflows", focus="workflow design")
    fake_bundle = fake_bundle.model_copy(update={"icebreaker_text": "agent opener"})

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "false")
    monkeypatch.setattr("email_generator._call_layer1_llm", lambda *a, **k: fake_bundle)
    monkeypatch.setattr("email_generator.select_experience", lambda *a, **k: (_ for _ in ()).throw(AssertionError("selector should not run")))
    monkeypatch.setattr(EmailGenerator, "_select_proof_point_semantic", lambda self, jd, bundle: "At LegacyCo, I shipped semantic proof")
    monkeypatch.setattr(EmailGenerator, "compose_email", lambda self, **kwargs: EmailDraft(
        subject="s", icebreaker="ice.", proof_line=kwargs["achievement_text"], ask="ask?"
    ))

    out = gen.generate_email(
        "hiring_manager",
        {"role_title": "SE", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []},
        {"persona": "hiring_manager", "first_name": "A", "enriched_company": "Klarity"},
        research_brief={},
    )

    assert "At LegacyCo, I shipped semantic proof" in out["body"]


def test_two_layer_path_falls_back_if_selector_raises(monkeypatch):
    gen = _make_generator()
    fake_bundle = _fake_bundle(quote="agent workflows", focus="workflow design")
    fake_bundle = fake_bundle.model_copy(update={"icebreaker_text": "agent opener"})

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "true")
    monkeypatch.setattr("email_generator._call_layer1_llm", lambda *a, **k: fake_bundle)
    monkeypatch.setattr("email_generator.select_experience", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("bad selector")))
    monkeypatch.setattr(EmailGenerator, "_select_proof_point_semantic", lambda self, jd, bundle: "At LegacyCo, I shipped semantic proof")
    monkeypatch.setattr(EmailGenerator, "compose_email", lambda self, **kwargs: EmailDraft(
        subject="s", icebreaker="ice.", proof_line=kwargs["achievement_text"], ask="ask?"
    ))

    out = gen.generate_email(
        "hiring_manager",
        {"role_title": "SE", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []},
        {"persona": "hiring_manager", "first_name": "A", "enriched_company": "Klarity"},
        research_brief={},
    )

    assert "At LegacyCo, I shipped semantic proof" in out["body"]


def test_two_layer_llm_proof_line_survives_post_processing(monkeypatch):
    gen = _make_generator()
    fake_bundle = RecipientInsightBundle(
        best_signal="post_insight",
        best_signal_quote="Narrow agents beat monolithic LLMs.",
        best_signal_source="post:1",
        current_focus="scaling narrow agents",
        inferred_challenge="eval cost at scale",
        topical_overlap_keywords=["agent"],
        relevant_experience=[],
        hiring_signal=None,
        icebreaker_text="Saw your point on narrow agents beating monoliths.",
    )
    proof_line = (
        "I shipped a LangGraph workflow that cut post-sales handoff time from 21 days to 6 days "
        "while keeping every escalation path auditable for the finance team."
    )
    long_icebreaker = " ".join(["icebreaker"] * 120)
    fake_draft = EmailDraft(
        subject="narrow agents",
        icebreaker=long_icebreaker,
        proof_line=proof_line,
        ask="Would 15 minutes on eval design be useful?",
    )

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "true")
    monkeypatch.setattr("email_generator.select_experience", lambda **kwargs: {"proof_line": proof_line, "source": "llm", "experience_id": "bullet_agent"})
    monkeypatch.setattr("email_generator._call_layer1_llm", lambda *a, **k: fake_bundle)
    monkeypatch.setattr(EmailGenerator, "compose_email", lambda self, **kwargs: fake_draft)

    out = gen.generate_email(
        "hiring_manager",
        {"role_title": "SE", "strategic_goal": "", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []},
        {"persona": "hiring_manager", "first_name": "A", "enriched_company": "Klarity"},
        research_brief={},
    )

    assert proof_line in out["body"]


def test_two_layer_llm_proof_line_replaces_quoted_prefix_before_post_processing(monkeypatch):
    gen = _make_generator()
    fake_bundle = RecipientInsightBundle(
        best_signal="post_insight",
        best_signal_quote="Narrow agents beat monolithic LLMs.",
        best_signal_source="post:1",
        current_focus="scaling narrow agents",
        inferred_challenge="eval cost at scale",
        topical_overlap_keywords=["agent"],
        relevant_experience=[],
        hiring_signal=None,
        icebreaker_text="Saw your point on narrow agents beating monoliths.",
    )
    selected_line = (
        "I shipped a LangGraph workflow that cut post-sales handoff time from 21 days to 6 days "
        "while keeping every escalation path auditable for the finance team."
    )
    prefixed_line = f'Drawing on "{selected_line}", I built a workflow that kept the process auditable.'
    fake_draft = EmailDraft(
        subject="narrow agents",
        icebreaker=" ".join(["icebreaker"] * 120),
        proof_line=prefixed_line,
        ask="Would 15 minutes on eval design be useful?",
    )

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "true")
    monkeypatch.setattr("email_generator.select_experience", lambda **kwargs: {"proof_line": selected_line, "source": "llm", "experience_id": "bullet_agent"})
    monkeypatch.setattr("email_generator._call_layer1_llm", lambda *a, **k: fake_bundle)
    monkeypatch.setattr(EmailGenerator, "compose_email", lambda self, **kwargs: fake_draft)

    out = gen.generate_email(
        "hiring_manager",
        {"role_title": "SE", "strategic_goal": "", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []},
        {"persona": "hiring_manager", "first_name": "A", "enriched_company": "Klarity"},
        research_brief={},
    )

    assert f"\n\n{selected_line}\n\n" in out["body"]
    assert "Drawing on" not in out["body"]


# ─── Task 1: Module constants and _LedgerIndex dataclass ─────────────────────


def test_module_constants_exported():
    import email_generator as eg
    assert eg._EMBEDDING_MODEL == "text-embedding-3-small"
    assert eg._EMBEDDING_DIM == 1536
    assert eg._ALPHA == 0.7
    assert eg._BETA == 0.3
    assert eg._INDEX_SCHEMA_VERSION == 1
    assert eg.CAREER_LEDGER_INDEX_PATH.endswith("career_ledger.index.json")


def test_ledger_index_dataclass_shape():
    from email_generator import _LedgerIndex
    idx = _LedgerIndex(
        ids=["a"], companies=["X"], achievements=[{}],
        keywords=[{"k"}], vectors=[[0.0] * 4],
    )
    assert idx.ids == ["a"]
    assert idx.vectors[0][0] == 0.0


# ─── Task 5: Lazy sidecar loader with hash validation ──────────────────────

import json as _json
import hashlib as _hashlib
from pathlib import Path as _Path


def _write_fake_sidecar(path, ledger_path, *, model="text-embedding-3-small",
                       dim=1536, schema=1, bogus_hash=False):
    ledger_bytes = open(ledger_path, "rb").read()
    ledger_hash = _hashlib.sha256(ledger_bytes).hexdigest()
    if bogus_hash:
        ledger_hash = "0" * 64
    payload = {
        "schema_version": schema,
        "ledger_sha256": ledger_hash,
        "embedding_model": model,
        "embedding_dim": dim,
        "built_at": "2026-04-19T00:00:00+00:00",
        "achievements": [{
            "id": "dummy_1", "role": "R", "company": "C",
            "summary_text": "s", "keywords_natural": ["k"],
            "embedding": [0.0] * dim,
        }],
    }
    _Path(path).write_text(_json.dumps(payload))


def test_get_ledger_index_raises_when_missing(tmp_path, monkeypatch):
    import email_generator as eg
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(tmp_path / "nope.json"))
    gen = _make_generator()
    import pytest
    with pytest.raises(RuntimeError, match="build_ledger_index"):
        gen._get_ledger_index()


def test_get_ledger_index_raises_on_hash_mismatch(tmp_path, monkeypatch):
    from email_generator import CAREER_LEDGER_PATH
    import email_generator as eg
    sidecar = tmp_path / "idx.json"
    _write_fake_sidecar(sidecar, CAREER_LEDGER_PATH, bogus_hash=True)
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(sidecar))
    gen = _make_generator()
    import pytest
    with pytest.raises(RuntimeError, match="stale"):
        gen._get_ledger_index()


def test_get_ledger_index_raises_on_model_mismatch(tmp_path, monkeypatch):
    from email_generator import CAREER_LEDGER_PATH
    import email_generator as eg
    sidecar = tmp_path / "idx.json"
    _write_fake_sidecar(sidecar, CAREER_LEDGER_PATH, model="text-embedding-3-large")
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(sidecar))
    gen = _make_generator()
    import pytest
    with pytest.raises(RuntimeError, match="stale|model"):
        gen._get_ledger_index()


def test_get_ledger_index_loads_and_memoizes(tmp_path, monkeypatch):
    from email_generator import CAREER_LEDGER_PATH
    import email_generator as eg
    sidecar = tmp_path / "idx.json"
    _write_fake_sidecar(sidecar, CAREER_LEDGER_PATH)
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(sidecar))
    gen = _make_generator()
    idx1 = gen._get_ledger_index()
    idx2 = gen._get_ledger_index()
    assert idx1 is idx2
    assert idx1.ids == ["dummy_1"]
    assert idx1.companies == ["C"]
    assert len(idx1.vectors[0]) == 1536


# ─── _format_proof_line tests ───────────────────────────────────────────────

def test_format_proof_line_strips_leading_I_and_prefixes():
    gen = _make_generator()
    ach = {"action": "I led a migration; it went well."}
    out = gen._format_proof_line(ach, company="Acme")
    assert out == "At Acme, I led a migration"


def test_format_proof_line_lowercases_first_letter():
    gen = _make_generator()
    ach = {"action": "Led a migration."}
    out = gen._format_proof_line(ach, company="Acme")
    assert out == "At Acme, I led a migration"


def test_format_proof_line_empty_action_returns_empty():
    gen = _make_generator()
    assert gen._format_proof_line({"action": ""}, company="Acme") == ""
    assert gen._format_proof_line({}, company="Acme") == ""


# ─── Task 7: _jd_keyword_scores over loaded index ──────────────────────────

def test_jd_keyword_scores_intersection_counts(tmp_path, monkeypatch):
    from email_generator import CAREER_LEDGER_PATH
    import email_generator as eg

    sidecar = tmp_path / "idx.json"
    import hashlib as _h, json as _j
    ledger_hash = _h.sha256(open(CAREER_LEDGER_PATH, "rb").read()).hexdigest()
    _j.dump({
        "schema_version": 1,
        "ledger_sha256": ledger_hash,
        "embedding_model": "text-embedding-3-small",
        "embedding_dim": 1536,
        "built_at": "2026-04-19T00:00:00+00:00",
        "achievements": [
            {"id": "a1", "role": "R", "company": "C",
             "summary_text": "", "keywords_natural": ["python", "api"],
             "embedding": [0.0] * 1536},
            {"id": "a2", "role": "R", "company": "C",
             "summary_text": "", "keywords_natural": ["marketing"],
             "embedding": [0.0] * 1536},
        ],
    }, open(sidecar, "w"))
    monkeypatch.setattr(eg, "CAREER_LEDGER_INDEX_PATH", str(sidecar))
    gen = _make_generator()

    jd = {"core_skills": ["Python", "API"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    scores = gen._jd_keyword_scores(jd)
    assert scores == {"a1": 2, "a2": 0}


# ─── Task 8: Cosine similarity helper and _embed_text ───────────────────────

def test_cosine_sim_orthogonal_vectors():
    from email_generator import _cosine_sim
    assert _cosine_sim([1.0, 0.0], [0.0, 1.0]) == 0.0


def test_cosine_sim_identical_unit_vectors():
    from email_generator import _cosine_sim
    import math
    v = [1.0 / math.sqrt(2), 1.0 / math.sqrt(2)]
    assert abs(_cosine_sim(v, v) - 1.0) < 1e-9


def test_cosine_sim_handles_zero_vector():
    from email_generator import _cosine_sim
    assert _cosine_sim([0.0, 0.0], [1.0, 0.0]) == 0.0


def test_embed_text_calls_openai_with_expected_args(monkeypatch):
    import email_generator as eg
    captured = {}

    class _FakeResp:
        class _Item:
            embedding = [0.1] * 1536
        data = [_Item()]

    class _FakeEmbeddings:
        def create(self, **kwargs):
            captured.update(kwargs)
            return _FakeResp()

    class _FakeClient:
        embeddings = _FakeEmbeddings()

    monkeypatch.setattr(eg, "client", _FakeClient())
    gen = _make_generator()
    vec = gen._embed_text("hello world")
    assert vec == [0.1] * 1536
    assert captured["model"] == "text-embedding-3-small"
    assert captured["input"] == "hello world"


def _fake_bundle(quote="", focus="", challenge=""):
    from email_generator import RecipientInsightBundle
    return RecipientInsightBundle.model_validate({
        "best_signal": "role_and_company",  # literal requires a valid enum
        "best_signal_quote": quote,
        "best_signal_source": "fixture",
        "current_focus": focus,
        "inferred_challenge": challenge,
        "topical_overlap_keywords": [],
        "relevant_experience": [],
        "hiring_signal": None,
    })


def _install_fixture_index(gen, entries):
    """entries: list of (id, company, action, keywords, vector)."""
    from email_generator import _LedgerIndex
    gen._ledger_index = _LedgerIndex(
        ids=[e[0] for e in entries],
        companies=[e[1] for e in entries],
        achievements=[{"id": e[0], "role": "R", "company": e[1],
                       "summary_text": "", "keywords_natural": list(e[3]),
                       "action": e[2], "embedding": e[4]}
                      for e in entries],
        keywords=[{k.lower() for k in e[3]} for e in entries],
        vectors=[e[4] for e in entries],
    )


def test_semantic_selector_picks_semantically_closest(monkeypatch):
    gen = _make_generator()
    _install_fixture_index(gen, entries=[
        ("a1", "AgentCo", "Shipped an agent framework.",
         {"agent", "python"}, [1.0, 0.0, 0.0]),
        ("a2", "RiskCo", "Adjudicated KYC cases.",
         {"kyc", "python"}, [0.0, 1.0, 0.0]),
    ])
    monkeypatch.setattr(gen, "_embed_text", lambda text: [1.0, 0.0, 0.0])
    jd = {"core_skills": ["Python"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    bundle = _fake_bundle(quote="agent framework for document workflows")
    out = gen._select_proof_point_semantic(jd, bundle)
    assert "AgentCo" in out and "agent framework" in out


def test_semantic_selector_empty_passage_falls_back_to_jd(monkeypatch):
    gen = _make_generator()
    _install_fixture_index(gen, entries=[
        ("a1", "AgentCo", "Shipped an agent framework.",
         {"agent"}, [1.0, 0.0, 0.0]),
    ])
    def boom(_): raise AssertionError("embed should not be called on empty passage")
    monkeypatch.setattr(gen, "_embed_text", boom)

    bundle = _fake_bundle()
    jd = {"core_skills": ["python"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    gen.career_ledger = {"work_experience": [{
        "role": "R", "company": "AgentCo",
        "achievements": [{"action": "Shipped an agent framework.",
                          "keywords_natural": ["agent", "python"]}],
    }], "independent_projects": []}
    out = gen._select_proof_point_semantic(jd, bundle)
    assert "AgentCo" in out


def test_semantic_selector_embed_failure_falls_back(monkeypatch):
    gen = _make_generator()
    _install_fixture_index(gen, entries=[
        ("a1", "AgentCo", "Shipped an agent framework.",
         {"agent", "python"}, [1.0, 0.0, 0.0]),
    ])
    def boom(_text): raise OSError("embedding API down")
    monkeypatch.setattr(gen, "_embed_text", boom)
    gen.career_ledger = {"work_experience": [{
        "role": "R", "company": "AgentCo",
        "achievements": [{"action": "Shipped an agent framework.",
                          "keywords_natural": ["python"]}],
    }], "independent_projects": []}
    jd = {"core_skills": ["python"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    bundle = _fake_bundle(quote="some passage")
    out = gen._select_proof_point_semantic(jd, bundle)
    assert "AgentCo" in out


def test_semantic_selector_blend_weights_applied(monkeypatch):
    gen = _make_generator()
    _install_fixture_index(gen, entries=[
        ("a1", "SemCo", "Aligned with passage.",
         set(), [1.0, 0.0, 0.0]),
        ("a2", "JdCo", "Aligned with JD.",
         {"python"}, [0.0, 1.0, 0.0]),
    ])
    monkeypatch.setattr(gen, "_embed_text", lambda text: [1.0, 0.0, 0.0])
    jd = {"core_skills": ["python"], "domain_keywords": [],
          "niche_tech_stack": [], "role_title": "Engineer"}
    bundle = _fake_bundle(quote="passage")
    out = gen._select_proof_point_semantic(jd, bundle)
    assert "SemCo" in out


# ─── Task 10: two-layer path invokes semantic selector ───────────────────────

def test_two_layer_path_uses_semantic_selector(monkeypatch):
    gen = _make_generator()

    fake_bundle = RecipientInsightBundle(
        best_signal="post_insight",
        best_signal_quote="Narrow agents beat monolithic LLMs.",
        best_signal_source="post:1",
        current_focus="scaling narrow agents",
        inferred_challenge="eval cost at scale",
        topical_overlap_keywords=["agent"],
        relevant_experience=[],
        hiring_signal=None,
    )
    fake_draft = EmailDraft(
        subject="s", icebreaker="ice.", proof_line="At Acme, I shipped X.", ask="ask?",
    )
    contact = {
        "persona": "hiring_manager", "active_hiring_signal": False,
        "first_name": "A", "last_name": "B", "enriched_company": "Klarity",
    }
    jd = {"role_title": "SE", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []}

    sem_calls = []
    kw_calls = []

    def _fake_semantic(self, jd_data, bundle):
        sem_calls.append((jd_data, bundle))
        return "At Acme, I shipped X"

    def _fake_keyword(self, jd_data, extra_keywords=None):
        kw_calls.append((jd_data, extra_keywords))
        return "SHOULD-NOT-BE-USED"

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "false")
    with patch.object(EmailGenerator, "_select_proof_point_semantic", _fake_semantic), \
         patch.object(EmailGenerator, "_select_proof_point", _fake_keyword), \
         patch("email_generator._call_layer1_llm", return_value=fake_bundle), \
         patch("email_generator._call_layer2_llm", return_value=fake_draft):
        gen.generate_email("hiring_manager", jd, contact, research_brief={})

    assert len(sem_calls) == 1, "semantic selector must be called exactly once on two-layer path"
    assert sem_calls[0][1] is fake_bundle
    assert kw_calls == [], "keyword selector must not be called on two-layer path"


def test_two_layer_path_falls_back_if_selector_raises(monkeypatch):
    gen = _make_generator()
    fake_bundle = _fake_bundle(quote="agent workflows", focus="workflow design")
    fake_bundle = fake_bundle.model_copy(update={"icebreaker_text": "agent opener"})

    monkeypatch.setenv("USE_LLM_EXPERIENCE_SELECTOR", "true")
    monkeypatch.setattr("email_generator._call_layer1_llm", lambda *a, **k: fake_bundle)
    monkeypatch.setattr("email_generator.select_experience", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("bad selector")))
    monkeypatch.setattr(EmailGenerator, "_select_proof_point_semantic", lambda self, jd, bundle: "At LegacyCo, I shipped semantic proof")
    monkeypatch.setattr(EmailGenerator, "compose_email", lambda self, **kwargs: EmailDraft(
        subject="s", icebreaker="ice.", proof_line=kwargs["achievement_text"], ask="ask?"
    ))

    out = gen.generate_email(
        "hiring_manager",
        {"role_title": "SE", "core_skills": [], "domain_keywords": [], "niche_tech_stack": []},
        {"persona": "hiring_manager", "first_name": "A", "enriched_company": "Klarity"},
        research_brief={},
    )

    assert "At LegacyCo, I shipped semantic proof" in out["body"]
