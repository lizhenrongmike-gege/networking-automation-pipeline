import os
import json
import yaml
from openai import OpenAI
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

CAREER_LEDGER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "career_ledger.yaml")

# First names that are clearly not real names — last-line-of-defense before email greeting
_INVALID_FIRST_NAMES = frozenset({
    'vice', 'business', 'operations', 'director', 'senior', 'manager',
    'president', 'coordinator', 'ashby', 'jobs', 'hiring', 'talent',
    'recruiter', 'head', 'chief', 'associate', 'engineer', 'analyst',
    'specialist', 'consultant', 'lead', 'founder', 'intern', 'staff',
})


class GeneratedEmail(BaseModel):
    subject: str = Field(description="The subject line of the email. Keep it short and engaging — no generic filler.")
    body: str = Field(description="The body of the networking email. Clean paragraph breaks. Under 120 words. Must reference at least one specific fact from the PERSONALIZATION INTEL section if available.")


# ─── Banned Phrases ─────────────────────────────────────────────────────────
BANNED_PHRASES = [
    "I hope this finds you well",
    "I hope this message finds you well",
    "I am reaching out to express",
    "reaching out to express my",
    "Your work inspires",
    "your work truly inspires",
    "I admire your impressive career",
    "I would greatly appreciate",
    "truly inspires those of us who are passionate about",
    "I couldn't resist reaching out",
    "express my admiration",
    "incredibly appealing",
    "I was thrilled",
    "I am excited to",
    "I am deeply impressed",
]


class EmailGenerator:
    def __init__(self, user_profile_path: str = "user_profile.json"):
        with open(user_profile_path, 'r') as f:
            self.user_profile = json.load(f)

        # Load career_ledger.yaml as structured data
        try:
            with open(CAREER_LEDGER_PATH, 'r', encoding='utf-8') as f:
                self.career_ledger = yaml.safe_load(f)
        except Exception as e:
            print(f"Warning: Could not load career_ledger.yaml: {e}")
            self.career_ledger = {}

    def _select_top_achievements(self, jd_data: dict, n: int = 5) -> str:
        """
        Pre-filter career ledger to the top N most relevant achievements
        by matching keywords_natural against JD skills/keywords/tech.
        Returns a formatted string for prompt injection.
        """
        # Build the JD keyword set for matching
        jd_keywords = set()
        for field in ['core_skills', 'domain_keywords', 'niche_tech_stack']:
            for kw in jd_data.get(field, []):
                jd_keywords.add(kw.lower().strip())

        # Also add the role_title words for broader matching
        for word in jd_data.get('role_title', '').lower().split():
            if word not in ('senior', 'junior', 'lead', 'the', 'a', 'an', 'of', 'at', 'for', 'and', 'in'):
                jd_keywords.add(word)

        scored_achievements = []

        # Score work_experience achievements
        for role_entry in self.career_ledger.get('work_experience', []):
            role_title = role_entry.get('role', 'Unknown Role')
            company = role_entry.get('company', 'Unknown')
            for ach in role_entry.get('achievements', []):
                keywords = [kw.lower() for kw in ach.get('keywords_natural', [])]
                score = len(jd_keywords & set(keywords))
                if score > 0:
                    scored_achievements.append((score, role_title, company, ach))

        # Score independent_projects achievements
        for proj in self.career_ledger.get('independent_projects', []):
            proj_name = proj.get('project_name', 'Unknown Project')
            for ach in proj.get('achievements', []):
                keywords = [kw.lower() for kw in ach.get('keywords_natural', [])]
                score = len(jd_keywords & set(keywords))
                if score > 0:
                    scored_achievements.append((score, proj_name, 'Independent', ach))

        # Sort by score descending, take top N
        scored_achievements.sort(key=lambda x: x[0], reverse=True)
        top = scored_achievements[:n]

        if not top:
            # Fallback: return the first 3 work_experience achievements
            fallback = []
            for role_entry in self.career_ledger.get('work_experience', [])[:2]:
                for ach in role_entry.get('achievements', [])[:2]:
                    fallback.append({
                        "role": role_entry.get('role'),
                        "company": role_entry.get('company'),
                        "action": ach.get('action', ''),
                        "metric": ach.get('metric', ''),
                        "reframe_ceiling": ach.get('reframe_ceiling', ''),
                    })
            return json.dumps(fallback, indent=2)

        # Format for prompt
        formatted = []
        for score, role, company, ach in top:
            formatted.append({
                "role": role,
                "company": company,
                "action": ach.get('action', ''),
                "metric": ach.get('metric', 'none'),
                "outcome": ach.get('outcome', ''),
                "reframe_ceiling": ach.get('reframe_ceiling', ''),
            })
        return json.dumps(formatted, indent=2)

    def _build_personalization_section(self, research_brief: dict) -> str:
        """Build the PERSONALIZATION INTEL prompt section from research_brief."""
        if not research_brief:
            return ""

        parts = []
        if research_brief.get("recipient_detail"):
            parts.append(f"- About this person: {research_brief['recipient_detail']}")
        if research_brief.get("company_news"):
            parts.append(f"- Recent company news: {research_brief['company_news']}")
        if research_brief.get("team_context"):
            parts.append(f"- Team/department detail: {research_brief['team_context']}")

        if not parts:
            return ""

        return "\n\nPERSONALIZATION INTEL (you MUST reference at least one of these facts naturally in the email):\n" + "\n".join(parts)

    def _get_strategy_prompt(self, persona: str, jd_data: dict, recipient: dict, research_brief: dict = None) -> str:
        # JD Data
        role_title = jd_data.get('role_title', 'this role')
        strategic_goal = jd_data.get('strategic_goal', '')
        niche_tech = ', '.join(jd_data.get('niche_tech_stack', []))
        experience_summary = recipient.get('experience_summary', '')

        # User profile fields
        user_name = self.user_profile.get('name')
        university = self.user_profile.get('education', {}).get('university')
        linkedin_url = self.user_profile.get('linkedin_url', 'linkedin.com/in/your-handle')
        user_email = self.user_profile.get('email', 'you@example.com')
        user_phone = self.user_profile.get('phone', '')

        # Sanitize first_name: reject title words that slipped through earlier filters
        first_name = recipient.get('first_name', 'There')
        if first_name.lower() in _INVALID_FIRST_NAMES:
            first_name = 'There'
            recipient = {**recipient, 'first_name': first_name}

        # Top achievements filtered for this JD
        top_achievements = self._select_top_achievements(jd_data)

        # Research intel
        personalization_section = self._build_personalization_section(research_brief)

        # Banned phrases string
        banned_str = "\n".join(f'  - "{phrase}"' for phrase in BANNED_PHRASES)

        base_prompt = f"""You are writing a first-touch cold networking email. Your goal is to sound like a real human who did their homework — NOT like a template.

SENDER:
  Name: {user_name}
  University: {university}

RECIPIENT:
  Name: {recipient.get('name', 'There')} (First name: {recipient.get('first_name', 'There')})
  Title: {recipient.get('title')}
  Company: {recipient.get('company')}
  Background: {experience_summary if experience_summary else 'Not available'}

JOB CONTEXT:
  Role: {role_title}
  Strategic Goal: {strategic_goal}
  Tech Stack: {niche_tech}

TOP RELEVANT ACHIEVEMENTS (pick the ONE best fit — respect reframe_ceiling):
{top_achievements}
{personalization_section}

BANNED PHRASES — NEVER use any of these (instant disqualification):
{banned_str}
"""

        # ─── Persona-specific strategy ───────────────────────────────────
        if persona == "recruiter":
            strategy = f"""
PERSONA: Recruiter
GOAL: Make their job easy. Show you're a qualified match for {role_title} in 3 sentences.
TONE: Professional-warm. Direct. Helpful. You're solving their sourcing problem.

STRUCTURE GUIDANCE (flexible, not numbered steps):
- Open with the specific role you're interested in. No generic greetings.
- ONE quantifiable achievement that proves fit (from TOP RELEVANT ACHIEVEMENTS above).
- End with a quick ask: 10-minute chat or "happy to share more context."
- Include LinkedIn link in sign-off.
- 50-125 words total.

EXAMPLE (for tone/length reference only — do NOT copy this):
---
Subject: {role_title} — SQL + risk ops background

Hi {{first_name}},

I saw the {role_title} listing and wanted to reach out — my background lines up closely with what the team is looking for.

At Ant Group, I ran daily KYC triage on the Zyla payments platform, using SQL to consolidate sanctions data and resolving roughly half of daily alerts. Before that, I built ETL pipelines processing 60K+ records at Boston College.

Would a quick 10-minute call make sense to see if there's a fit?

{user_name}
---
"""
        elif persona == "hiring_manager":
            strategy = f"""
PERSONA: Hiring Manager
GOAL: Show you understand their problem and can help solve it. Lead with value, not credentials.
TONE: Strategic, peer-level. You're a problem-solver reaching out, not an applicant begging.

STRUCTURE GUIDANCE (flexible, not numbered steps):
- Open with a value-driven hook. If you have company news from PERSONALIZATION INTEL, reference it. Otherwise, reference the hiring signal itself.
- ONE metric-backed proof point from TOP RELEVANT ACHIEVEMENTS.
- Low-friction CTA: 15 minutes or "happy to share more over email."
- Under 100 words total. No filler.

EXAMPLE (for tone/length reference only — do NOT copy this):
---
Subject: {recipient.get('company')} + operational analytics

Hi {{first_name}},

I noticed your team is hiring a {role_title} — at Ant Group, I worked on a similar problem: I ran root-cause analysis that cut application rework from 50% to 30% and reduced weekly escalations by a third.

If that kind of operational work is relevant to what your team is building, I'd love a quick 15-minute chat.

{user_name}
---
"""
        elif persona in ["bridge_contact", "bc_alumni"]:
            is_alumni = persona == "bc_alumni"
            shared_hook = "fellow BC grad" if is_alumni else "someone working in a similar space"
            strategy = f"""
PERSONA: {'BC Alumni' if is_alumni else 'Bridge Contact / Peer'}
GOAL: Build a genuine connection. Seek advice, NOT a job referral. {'Lead with the shared Boston College connection.' if is_alumni else 'Lead with a specific detail about them or their work.'}
TONE: Warm, genuine, curious. You're a real person asking for insight — not networking on autopilot.

STRUCTURE GUIDANCE (flexible, not numbered steps):
- {'Open with the shared BC connection.' if is_alumni else 'Open by referencing something specific about them (from PERSONALIZATION INTEL or their title/role).'} 
- Ask for advice or perspective on their experience — team culture, career path, or a specific challenge in their domain.
- Do NOT mention your achievements. This is about THEM.
- Offer a strict 15-minute time limit.
- 75-100 words total.

EXAMPLE (for tone/length reference only — do NOT copy this):
---
Subject: {'Fellow BC alum — quick question' if is_alumni else f'Your work at {recipient.get("company")}'}

Hi {{first_name}},

{'I noticed we both went to BC — ' if is_alumni else ''}I came across your profile and was curious about your experience {'at ' + recipient.get('company', '') if recipient.get('company') else 'in the field'}. I'm currently exploring roles in {role_title.lower().split()[0] if role_title else 'analytics'} and would love to hear your perspective on what the team culture is like and what's been most rewarding about your work there.

Would you have 15 minutes for a quick call? Completely flexible on timing.

{user_name}
---
"""
        elif persona == "senior_ic":
            strategy = f"""
PERSONA: Senior IC / Leader
GOAL: Earn a response by being ultra-concise and asking a smart question. Show you've done your homework.
TONE: Respectful of their time. Strategic. No fluff whatsoever.

STRUCTURE GUIDANCE (single approach, not multiple options):
- Reference their specific work or role (from PERSONALIZATION INTEL if available, otherwise use their title and company).
- Ask ONE specific, strategic question about their domain.
- Ultra-low friction CTA: 10 minutes, or "happy to ask over email instead."
- Under 100 words total. Every word must earn its place.

EXAMPLE (for tone/length reference only — do NOT copy this):
---
Subject: Quick question on {recipient.get('company')} + {role_title.split()[-1] if role_title else 'analytics'}

Hi {{first_name}},

I've been following {recipient.get('company')}'s growth and noticed the team is expanding the {role_title.lower() if role_title else 'analytics'} function. As someone building out my career in this space, I'm curious — what's the biggest operational challenge your team is navigating right now?

Would 10 minutes work, or happy to keep it to email?

{user_name}
---
"""
        else:
            strategy = "Write a highly personalized cold networking email referencing their work and the open role. DO NOT mention a resume."

        formatting_rules = f"""
MANDATORY RULES:
1. UNDER 120 words. Mobile-friendly. No walls of text.
2. NO bracketed placeholders like [Your_Name] or [Company]. Use actual data.
3. NO resume, CV, or attachment mentions.
4. Replace {{first_name}} with {recipient.get('first_name', 'There')} in your output.
5. If PERSONALIZATION INTEL has data, you MUST weave at least one specific fact into the email naturally.
6. Sign-off MUST be exactly:

Sincerely,
{user_name}
{user_email}
{user_phone}
{linkedin_url}
"""
        return base_prompt + strategy + formatting_rules

    def generate_email(self, persona: str, jd_data: dict, recipient: dict, research_brief: dict = None) -> dict:
        prompt = self._get_strategy_prompt(persona, jd_data, recipient, research_brief)

        response = client.beta.chat.completions.parse(
            model="gpt-4o",
            messages=[
                {"role": "system", "content": "You write cold outreach emails that sound like a real human wrote them. No corporate filler, no template feel. Every email must reference specific facts — never generic praise. Output strictly the ready-to-send email."},
                {"role": "user", "content": prompt}
            ],
            response_format=GeneratedEmail,
            temperature=0.5
        )

        result = response.choices[0].message.parsed
        body = result.body

        # Post-generation check: warn if banned phrases slipped through
        for phrase in BANNED_PHRASES:
            if phrase.lower() in body.lower():
                print(f"   [Email QC] WARNING: Banned phrase detected: \"{phrase}\"")

        return {"subject": result.subject, "body": body}


if __name__ == "__main__":
    print("Testing Email Generation — 4 Persona Strategies\n")
    gen = EmailGenerator()
    test_jd_data = {
        "role_title": "Strategic Finance Analyst",
        "strategic_goal": "Optimizing Ads Revenue",
        "implicit_challenge": "scaling ad monetization workflows without regulatory risk",
        "niche_tech_stack": ["SQL", "Looker"],
        "cross_functional_teams": ["Product", "Engineering"],
        "core_skills": ["SQL", "financial modeling", "data analysis"],
        "domain_keywords": ["ads revenue", "monetization"],
    }
    base_recipient = {"company": "Instacart", "city": "San Francisco", "state": "CA"}

    # Simulated research brief
    test_research = {
        "recipient_detail": "",
        "company_news": "Instacart went public in September 2023 and has been expanding its advertising platform.",
        "team_context": "",
    }

    personas = [
        ("recruiter", {**base_recipient, "first_name": "Sarah", "name": "Sarah Chen", "title": "Technical Recruiter"}),
        ("hiring_manager", {**base_recipient, "first_name": "Jane", "name": "Jane Park", "title": "Director of Finance"}),
        ("bc_alumni", {**base_recipient, "first_name": "Mike", "name": "Mike Rivera", "title": "Senior Analyst", "experience_summary": "3 years in revenue ops, transitioned from consulting"}),
        ("senior_ic", {**base_recipient, "first_name": "David", "name": "David Nguyen", "title": "VP of Finance", "experience_summary": "Led finance transformation at two Series D companies"}),
    ]

    for persona, recipient in personas:
        email = gen.generate_email(persona, test_jd_data, recipient, research_brief=test_research)
        print(f"\n{'='*50}")
        print(f"--- {persona.upper()} ---")
        print(f"Subject: {email['subject']}\n\n{email['body']}")
