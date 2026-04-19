"""Opt-in smoke test for the two-layer drafter.

Usage:
    RUN_LLM_SMOKE=1 PYTHONPATH=. python tests/manual/smoke_two_layer.py

Requires: OPENAI_API_KEY in .env. Spends real tokens.
"""
import json
import os
import sys
from pathlib import Path

if os.getenv("RUN_LLM_SMOKE") != "1":
    print("Set RUN_LLM_SMOKE=1 to run this smoke test. Exiting.")
    sys.exit(0)

from email_generator import EmailGenerator  # noqa: E402

FIXTURES = Path(__file__).parent.parent / "fixtures"

jd_data = {
    "role_title": "Founding Solutions Engineer",
    "strategic_goal": "own post-sales delivery for Klarity's largest AI-agent customers",
    "core_skills": ["SQL", "Python", "API integration", "post-sales"],
    "domain_keywords": ["B2B SaaS", "AI agents", "finance automation"],
    "niche_tech_stack": ["Snowflake", "LangGraph"],
    "team_keyword": "SE",
    "team_keyword_2": "Solutions Engineering",
    "has_abbreviation": True,
    "role_inferred_team": "Solutions Engineering",
}

research_brief = {
    "recipient_detail": "Andrew spoke at SaaStr 2026 about agent-per-workflow vs. monolithic LLMs in finance automation.",
    "company_news": "Klarity closed a $70M Series B led by Tiger in March 2026.",
    "team_context": "",
}


def main():
    gen = EmailGenerator()
    for fname in ["contact_hm_active_hiring.json", "contact_hm_standard.json", "contact_recruiter.json"]:
        path = FIXTURES / fname
        contact = json.loads(path.read_text())
        print(f"\n{'='*70}")
        print(f"FIXTURE: {fname}   persona={contact['persona']}   active_hiring={contact.get('active_hiring_signal')}")
        print('='*70)

        bundle = gen.summarize_recipient(contact, jd_data, research_brief)
        print("\n--- RecipientInsightBundle ---")
        print(bundle.model_dump_json(indent=2))

        email = gen.generate_email(contact["persona"], jd_data, contact, research_brief=research_brief)
        print("\n--- EMAIL ---")
        print(f"Subject: {email['subject']}")
        print()
        print(email["body"])


if __name__ == "__main__":
    main()
