from enrichment_gates import _normalize_slug, gate_company_match


def test_normalize_slug_basic():
    assert _normalize_slug("Klarity") == "klarity"
    assert _normalize_slug("klarityai/") == "klarityai"
    assert _normalize_slug("the-acme-co") == "acme-co"
    assert _normalize_slug("abbott-") == "abbott"
    assert _normalize_slug("") == ""
    assert _normalize_slug(None) == ""


def test_gate_company_match_exact_slug_passes():
    contact = {"current_company_slug": "klarityai", "current_company": "Klarity"}
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is True
    assert result["reason"] == "slug_exact"


def test_gate_company_match_slug_mismatch_fuzzy_passes():
    contact = {"current_company_slug": "", "current_company": "Klarity Inc."}
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is True
    assert result["reason"] == "fuzzy"


def test_gate_company_match_concurrent_role_match():
    contact = {
        "current_company_slug": "other-co",
        "current_company": "Other Co",
        "experience": [
            {"company_slug": "other-co", "title": "CEO", "company": "Other Co", "end_date": None},
            {"company_slug": "klarityai", "title": "Advisor", "company": "Klarity", "end_date": ""},
        ],
    }
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is True
    assert result["reason"] == "concurrent"
    assert result["enriched_company"] == "Klarity"
    assert result["enriched_title"] == "Advisor"


def test_gate_company_match_past_role_does_not_match():
    contact = {
        "current_company_slug": "other-co",
        "current_company": "Other Co",
        "experience": [
            {"company_slug": "klarityai", "title": "Intern", "company": "Klarity", "end_date": "2024-01"},
        ],
    }
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is False


def test_gate_company_match_all_fail_drops():
    contact = {"current_company_slug": "other-co", "current_company": "Acme Different Corp"}
    result = gate_company_match(contact, target_company="Klarity", target_slug="klarityai", company_url="")
    assert result["passed"] is False
    assert "company_mismatch" in result["reason"]


from enrichment_gates import gate_bc_alumni, gate_hm_seniority


def test_gate_bc_alumni_pass():
    contact = {"education": [{"schoolName": "Boston College"}]}
    assert gate_bc_alumni(contact)["passed"] is True


def test_gate_bc_alumni_high_school_excluded():
    contact = {"education": [{"schoolName": "Boston College High School"}]}
    assert gate_bc_alumni(contact)["passed"] is False


def test_gate_bc_alumni_no_education():
    contact = {"education": []}
    assert gate_bc_alumni(contact)["passed"] is False


def test_gate_hm_seniority_director_passes():
    contact = {"headline": "Director of GTM Ops", "about": "", "experience": [{"title": "Director of GTM"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is True
    assert "director" in r["signals"]


def test_gate_hm_seniority_vp_passes():
    contact = {"headline": "VP, Revenue", "about": "", "experience": [{"title": "VP Revenue"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is True
    assert "vice president/vp" in r["signals"]


def test_gate_hm_seniority_vice_president_canonicalizes():
    contact = {"headline": "Vice President of Engineering", "about": "", "experience": []}
    r = gate_hm_seniority(contact)
    assert r["passed"] is True
    assert r["signals"] == ["vice president/vp"]


def test_gate_hm_seniority_senior_alone_demotes():
    contact = {"headline": "Senior Software Engineer", "about": "", "experience": [{"title": "Senior Software Engineer"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is False
    assert r["demote_to"] == "senior_ic"


def test_gate_hm_seniority_gtm_engineer_demotes():
    contact = {"headline": "GTM Engineer", "about": "I build things", "experience": [{"title": "GTM Engineer"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is False


def test_gate_hm_seniority_senior_director_passes():
    contact = {"headline": "Senior Director, Product", "about": "", "experience": [{"title": "Sr Director"}]}
    r = gate_hm_seniority(contact)
    assert r["passed"] is True
    assert "senior director" in r["signals"]


from enrichment_gates import detect_active_hiring_signal


def test_detect_hiring_signal_from_post_title():
    contact = {
        "post_items": [
            {"id": "7312345678901234567",
             "title": "We're hiring a Founding Solutions Engineer — DM me if you've shipped AI in B2B SaaS.",
             "ts_iso": "2026-04-02T14:31:12+00:00"},
        ],
        "headline": "CEO at Klarity",
    }
    result = detect_active_hiring_signal(contact)
    assert result is not None
    assert result["post_id"] == "7312345678901234567"
    assert result["source"] == "post"


def test_detect_hiring_signal_newest_post_wins():
    contact = {
        "post_items": [
            {"id": "1", "title": "now hiring a Staff MLE", "ts_iso": "2026-03-15T00:00:00+00:00"},
            {"id": "2", "title": "looking for an SE", "ts_iso": "2026-04-10T00:00:00+00:00"},
        ],
        "headline": "CEO",
    }
    result = detect_active_hiring_signal(contact)
    assert result["post_id"] == "2"


def test_detect_hiring_signal_headline_fallback():
    contact = {
        "post_items": [{"id": "1", "title": "Reflections on our Q1", "ts_iso": "2026-03-15T00:00:00+00:00"}],
        "headline": "CEO — we're hiring across GTM",
    }
    result = detect_active_hiring_signal(contact)
    assert result["source"] == "headline"
    assert result["post_id"] == ""
    assert result["post_ts_iso"] == ""


def test_detect_hiring_signal_false_positive_rejected():
    # "congrats to team on hiring" is hiring-adjacent but not first-person.
    contact = {
        "post_items": [{"id": "1", "title": "Big congrats to the team on hiring 10 new engineers this quarter!",
                        "ts_iso": "2026-04-01T00:00:00+00:00"}],
        "headline": "CEO at Klarity",
    }
    result = detect_active_hiring_signal(contact)
    assert result is None


def test_detect_hiring_signal_no_match_returns_none():
    contact = {
        "post_items": [{"id": "1", "title": "Shipped a new agent framework today", "ts_iso": "2026-04-01T00:00:00+00:00"}],
        "headline": "CEO at Klarity",
    }
    assert detect_active_hiring_signal(contact) is None


def test_detect_hiring_signal_empty_contact():
    assert detect_active_hiring_signal({}) is None
    assert detect_active_hiring_signal({"post_items": [], "headline": ""}) is None
