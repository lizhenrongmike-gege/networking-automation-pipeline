# Email Template Redesign — Hybrid Icebreaker System

**Date:** 2026-04-14
**Status:** Approved
**Scope:** `email_generator.py`, `main.py` (field passthrough), `enrichment_router.py` (already updated)

## Problem

The current `email_generator.py` sends the entire email generation task to GPT-4o, which produces:
- Repetitive emails (same hook, same proof point, same CTA across all recipients at a company)
- Subject lines that read like sales pitches ("Enhancing Client Onboarding at Ncontracts")
- Identical tone/structure across 5 different personas
- Wasted enrichment data (headline, about, recent_activity, schools, city never reach the prompt)

## Solution

Split email generation into two phases:

1. **Icebreaker Generation (LLM)** — AI writes only the personalized opener (1-2 sentences) and fills flexible template variables
2. **Template Assembly (Python)** — fixed persona templates with AI-generated fills, no LLM involved

This follows Suvam's hybrid approach: AI handles personalization, humans control persuasion architecture.

## Design Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Proof point inclusion | Recruiter + HM only | They evaluate credentials; Peer/Senior/Alumni want conversation |
| Wrong-person redirect | Recruiter + HM only | Peer/Senior/Alumni are chosen for who they are, not their function |
| CTA style | Persona-specific | Different relationships require different ask sizes |
| Sign-off | 3 tiers (full/medium/light), always include LinkedIn | LinkedIn lets any recipient verify you're real |
| AI scope | Icebreaker + flexible fills only | Prevents tone drift, repetition, and template collapse |

## Architecture

### Step 1: Icebreaker Generation (LLM Call)

**Input to LLM:**

```
RECIPIENT CONTEXT:
  Name: {first_name} {last_name}
  Title: {enriched_title}
  Headline: {headline}
  About: {about}  (first 200 chars)
  Recent Activity: {recent_activity}  (first 200 chars)
  Career: {experience_summary}
  Schools: {schools}
  Location: {city}
  Web Research: {recipient_detail}
  Company News: {company_news}

SENDER CONTEXT:
  University: {university}
  Role Applied For: {role_title}

PERSONA: {persona}
```

**Output from LLM (structured, Pydantic):**

```python
class IcebreakerOutput(BaseModel):
    icebreaker: str       # 1-2 sentences, 15-30 words, the personalized opener
    company_short: str    # Casual shortened company name (e.g., "NetBrain" not "NetBrain Technologies Inc.")
    role_short: str       # Casual role reference (e.g., "the GRC role" not "GRC Implementation Specialist")
    their_challenge: str  # One phrase: problem their team likely faces (for HM proof point anchoring)
    subject_hook: str     # 2-5 word phrase for subject line slot (persona-dependent)
```

**Icebreaker source priority per persona:**

| Persona | 1st choice | 2nd choice | 3rd choice | Fallback |
|---|---|---|---|---|
| Recruiter | `company_news` | `recipient_detail` | role-anchored | generic role reference |
| Hiring Manager | `recent_activity` | `recipient_detail` | `company_news` | hiring signal |
| Peer | `about` | `headline` | `recent_activity` | `recipient_detail` |
| Senior IC | `recent_activity` | `about` | `experience_summary` | `headline` |
| Alumni | `schools` (shared) | `about` | `experience_summary` | career trajectory |

**LLM prompt rules:**
- Write in a Spartan, conversational tone
- Shorten company names naturally (never "Inc.", "Technologies", "Corporation")
- The icebreaker must reference one specific, verifiable detail about the RECIPIENT — not generic company info
- For Recruiter/HM: `their_challenge` should connect the JD's `strategic_goal` to the recipient's domain
- For Peer/Senior/Alumni: `their_challenge` can be empty
- `subject_hook` should pass the "would someone on their team say this?" test — no topic-summary headlines

### Step 2: Proof Point Selection (Python, no LLM)

Only for Recruiter and HM personas. Reuses existing `_select_top_achievements()` logic to pick the best career_ledger achievement matching the JD.

**Output:** One formatted sentence, e.g.:
> "At Ant Group, I built a KYC triage workflow that cut alert resolution time by 50%."

The proof point is pre-formatted in Python using the achievement's `action` + `metric` fields and respecting `reframe_ceiling`. No LLM paraphrasing needed — the career_ledger already has human-written achievement text.

### Step 3: Template Assembly (Python String Formatting)

Each persona has a fixed template. The fills from Steps 1 and 2 slot in.

---

## Persona Templates

### 1. Recruiter

```
Subject: {role_short} — {subject_hook}

Hi {first_name},

{icebreaker}

{proof_point}

Would a quick 10-minute call make sense to check fit? If I'm reaching out to the wrong person, happy to be pointed in the right direction.

Best,
{full_name}
{email}
{phone}
{linkedin}
```

**Properties:**
- Length target: 50-80 words
- Includes proof point (credential persona)
- Includes wrong-person redirect
- Sign-off: full block
- Subject format: role-anchored + hook (e.g., "the GRC role — SQL + risk ops background")

### 2. Hiring Manager

```
Subject: {subject_hook} — quick question

Hi {first_name},

{icebreaker}

{proof_point}

Would you mind if I shared a quick note on how I'd approach {their_challenge}? Happy to keep it to email, or 15 min if easier.

If I'm reaching out to the wrong person, could you point me to who owns this area?

Best,
{full_name}
{linkedin}
```

**Properties:**
- Length target: 60-80 words
- Includes proof point tied to their challenge (credential persona)
- Includes wrong-person redirect
- Sign-off: medium (name + LinkedIn, no phone)
- Subject format: signal-anchored + "quick question" (e.g., "your team's data initiative — quick question")

### 3. Peer (Bridge Contact)

```
Subject: {subject_hook}

Hi {first_name},

{icebreaker}

{curiosity_question}

Could I send you a couple questions over email? No pressure at all.

{first_name_sender}
{linkedin}
```

**Properties:**
- Length target: 60-80 words
- NO proof point
- NO wrong-person redirect
- Sign-off: light (first name + LinkedIn)
- Subject format: casual, team/work-anchored (e.g., "quick question about the implementation team")

**`curiosity_question`:** This is a second LLM-generated fill — one open-ended question about their experience, team culture, or career path. Added to the IcebreakerOutput model:

```python
curiosity_question: str  # One open-ended question about their experience (for Peer/Senior/Alumni)
```

### 4. Senior IC / Leader

```
Subject: your {subject_hook} — quick question

Hi {first_name},

{icebreaker}

{curiosity_question}

Would you have 10 minutes to share your perspective? Totally happy to keep it to email if that's easier.

{first_name_sender}
{linkedin}
```

**Properties:**
- Length target: 60-80 words
- NO proof point
- NO wrong-person redirect
- Sign-off: light (first name + LinkedIn)
- Subject format: their-work-anchored (e.g., "your risk management work — quick question")

### 5. Alumni

```
Subject: {university_short} alum — {subject_hook}

Hi {first_name},

{icebreaker}

{curiosity_question}

Would you have 15 minutes for a quick call? Completely flexible on timing — even a quick reply over email would be great.

{first_name_sender}
{linkedin}
```

**Properties:**
- Length target: 50-75 words
- NO proof point
- NO wrong-person redirect
- Sign-off: light (first name + LinkedIn)
- Subject format: university-anchored + casual topic (e.g., "BC alum — odd question about your path at Ncontracts")

---

## Updated IcebreakerOutput Model

```python
class IcebreakerOutput(BaseModel):
    icebreaker: str         # 1-2 sentences, 15-30 words
    company_short: str      # Casual shortened company name
    role_short: str         # Casual role reference
    their_challenge: str    # Problem their team faces (Recruiter/HM only, empty for others)
    subject_hook: str       # 2-5 word phrase for subject line
    curiosity_question: str # Open-ended question about their experience (Peer/Senior/Alumni, empty for Recruiter/HM)
```

## Data Flow Changes

### main.py — Field Passthrough

Currently `main.py:437-448` promotes `enriched_title` → `title` and `enriched_company` → `company`, but drops all other enrichment fields. Add passthrough for:

```python
# After enrichment promotion (existing)
if target.get("_enriched"):
    if target.get("enriched_title"):
        target["title"] = target["enriched_title"]
    if target.get("enriched_company"):
        target["company"] = target["enriched_company"]

# NEW: promote enrichment fields for email generation
target["headline"] = target.get("headline", "")
target["about"] = target.get("about", "")
target["recent_activity"] = target.get("recent_activity", "")
target["experience_summary"] = target.get("enrichment_text", "")
```

(`headline`, `about`, `recent_activity` are already set on the contact dict by `enrichment_router.py` as of today's update. `enrichment_text` maps to `experience_summary` in the enricher output.)

### email_generator.py — Full Rewrite

Replace the current single-LLM-call architecture with:

1. `generate_icebreaker(persona, recipient, jd_data, research_brief)` → LLM call → `IcebreakerOutput`
2. `_select_proof_point(jd_data)` → Python → formatted achievement sentence (existing logic, refactored)
3. `assemble_email(persona, icebreaker_output, proof_point, recipient, user_profile)` → Python string formatting → `{"subject": ..., "body": ...}`
4. `generate_email(persona, jd_data, recipient, research_brief)` → orchestrates steps 1-3

### Pre-Email Research — Conditional Skip

If `about` or `recent_activity` is populated from enrichment, Phase 3 research is less critical. However, `company_news` and `recipient_detail` still add value. Keep Phase 3 but make it non-blocking: if enrichment already provided strong signals, the icebreaker prompt can deprioritize weak research results.

No code change needed for this — the icebreaker prompt's source priority handles it naturally.

## LLM Prompt for Icebreaker Generation

```
You generate personalized icebreakers for cold networking emails. You do NOT write the full email — only the opener and template fills.

RULES:
- Icebreaker: 1-2 sentences, 15-30 words. Reference one specific, verifiable detail about the RECIPIENT.
- Write in a Spartan, conversational tone. No corporate filler. No "I hope this finds you well."
- Shorten company names naturally (drop "Inc.", "Technologies", "Corporation", "Group")
- subject_hook must pass this test: "Would someone on their team say this to them?"
  BAD: "Enhancing Client Onboarding" / "Insights on GRC Implementation"
  GOOD: "quick question about the implementation team" / "your risk management work"
- For Recruiter/HM: fill their_challenge with a one-phrase problem from the JD context. Leave curiosity_question empty.
- For Peer/Senior/Alumni: fill curiosity_question with one genuine open-ended question about their experience. Leave their_challenge empty.
- curiosity_question should NOT ask about the company generally — ask about THEIR specific experience, a decision they made, or something from their About/activity.
- Never fabricate details. If no specific intel is available, write a role-anchored icebreaker referencing their title and team.

SOURCE PRIORITY for icebreaker content:
{persona_specific_priority}

RECIPIENT CONTEXT:
{recipient_context_block}

SENDER CONTEXT:
  University: {university}
  Role Applied For: {role_title}
  Strategic Goal of Role: {strategic_goal}

PERSONA: {persona}
```

## Banned Phrases

Carried over from current system. Applied as a post-generation check on the icebreaker output:

```python
BANNED_PHRASES = [
    "I hope this finds you well",
    "I hope this message finds you well",
    "I am reaching out to express",
    "Your work inspires",
    "I admire your impressive career",
    "I would greatly appreciate",
    "I couldn't resist reaching out",
    "express my admiration",
    "I was thrilled",
    "I am excited to",
    "I am deeply impressed",
]
```

## Quality Controls

1. **Banned phrase check** — post-generation scan on icebreaker text
2. **Length enforcement** — if assembled email exceeds persona word limit, truncate proof point first, then icebreaker
3. **Empty field handling** — if icebreaker LLM returns empty `subject_hook`, fall back to `"{role_short} at {company_short}"`
4. **Duplicate recipient check** — before email generation, dedupe `email_targets` by email address (fixes the Michael Berman double-email bug)

## Email-Level Deduplication

Add to `main.py` before Phase A (pre-email research):

```python
seen_emails = set()
deduped_targets = []
for target in email_targets:
    addr = target.get("email", "").lower()
    if addr and addr not in seen_emails:
        deduped_targets.append(target)
        seen_emails.add(addr)
    elif addr:
        print(f"   [Dedupe] Skipping duplicate email for {target.get('name')} ({target.get('persona')})")
email_targets = deduped_targets
```

## Expected Impact

| Metric | Before | After |
|---|---|---|
| Subject line quality | Generic topic-summary | Persona-matched, cliffhanger/internal-voice style |
| Icebreaker personalization | Company news only | Recipient-specific (about, activity, headline) |
| Cross-recipient repetition | Same hook + proof + CTA for all | Unique icebreaker per person, varied fills |
| Proof point placement | All 5 personas, same metric | Recruiter + HM only, JD-matched |
| CTA relevance | "15-min chat?" everywhere | Persona-matched ask size |
| Tone consistency | Corporate-neutral drift | Template-locked per persona |
| Duplicate emails | Possible (Michael Berman bug) | Deduped by email address |
| Enrichment data utilization | ~30% of fields used | ~90% of fields used |

## Files Changed

| File | Change |
|---|---|
| `email_generator.py` | Full rewrite: split into icebreaker LLM + template assembly |
| `main.py` | Add email-level dedupe + field passthrough (minor) |
| `enrichment_router.py` | Already updated (headline, about, recent_activity) |
| `brightdata_enricher.py` | Already updated (position, about, activity parsing) |

## Sources

- [Cold Email Benchmark Report 2026](https://instantly.ai/cold-email-benchmark-report-2026) — reply rate benchmarks
- [Cold Email Icebreakers: 7 Types That Get Replies](https://prospeo.io/s/cold-email-icebreakers) — icebreaker structure (15-30 words, trigger-event targeting = 2.3x reply rate)
- [Personalized Cold Emails: 7 Proven Strategies](https://leadsmonky.com/personalized-cold-emails/) — signal-based personalization > firmographic
- [How to Cold Email Hiring Managers (2026 Guide)](https://jobply.ai/guides/cold-email-hiring-managers) — P.I.P.E. formula, 15-25% reply rate
- [Cold Email for Job: Templates That Get 40%+ Response Rates](https://www.turnandturn.com/cold-email-for-job-templates-that-get-40-response-rates-2025/) — length benchmarks
- [Cold Contacting an Alum — Stanford Alumni](https://alumni.stanford.edu/career-connections/cold-contacting-an-alum-here-s-what-you-should-do/) — alumni outreach best practices
- [Lavender: Email Framework for Job Seekers](https://www.lavender.ai/blog/job-application-email-framework) — P.I.P.E. formula reference
- Video 1 (Suvam): Hybrid AI template, cliffhanger subjects, humility pattern-disrupt
- Video 2: "Find the person who owns the problem," start with their world, wrong-person redirect, small ask CTA
