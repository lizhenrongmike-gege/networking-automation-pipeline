# Two-Layer Email Drafter — Design Spec

**Date:** 2026-04-17
**Status:** approved for planning

## 1. Goal

Replace today's single-LLM icebreaker path (`EmailGenerator.generate_icebreaker` + `_build_recipient_context`) with a two-layer drafter that (a) makes signal selection an explicit, inspectable first-class step and (b) writes sharper, shorter, more specific emails for `hiring_manager` and `recruiter` personas.

Targets the reply-rate delta the research surfaces: "personalized, specific" HM outreach hits 25–50% vs. 5–25% for "generic accomplishments" templates — roughly 5× upside.

## 2. Scope

**In scope (this spec):**
- New `summarize_recipient` (Layer 1) and `compose_email` (Layer 2) functions.
- New Pydantic schemas: `RecipientInsightBundle`, `RelevantExperience`, `HiringSignal`, `EmailDraft`.
- New `detect_active_hiring_signal` pure function in `enrichment_gates.py`.
- Two email flavors for `hiring_manager`: `standard` and `active_hiring`.
- One email flavor for `recruiter`: `standard`.
- Deterministic assembly (`_assemble_email`), length enforcement, banned-phrase post-check.
- Granular per-persona × per-flavor prompt constants inside `email_generator.py`.

**Out of scope:**
- Redesigning templates for `senior_ic`, `bridge_contact`, `bc_alumni` — they stay on today's single-layer path.
- Subject-line-only sub-call (subject is generated inside Layer 2).
- Bundle caching / reuse across runs.
- Multi-threaded Layer 1 / Layer 2 parallelism beyond what `ThreadPoolExecutor` already gives us in `EnrichmentRouter.enrich_contacts`.
- Follow-up email generation (stays on existing path).

## 3. Architecture

```
contact (already enriched + gated)
        │
        ▼
┌─────────────────────────────────┐
│ Layer 1: summarize_recipient()  │   median model
│   in  → full about, post_items, │
│         experience, web research│
│         JD signals, active      │
│         hiring signal flag      │
│   out → RecipientInsightBundle  │
└─────────────────────────────────┘
        │
        ▼
┌─────────────────────────────────┐
│ Route:                          │
│   if persona == hiring_manager  │
│      and active_hiring_signal   │
│      and not _demoted_from      │
│          → flavor = active_hiring
│   else                          │
│          → flavor = standard    │
└─────────────────────────────────┘
        │
        ▼
┌─────────────────────────────────┐
│ Layer 2: compose_email()        │   median model
│   in  → bundle + JD + scored    │
│         achievement + flavor    │
│         + sender + recipient    │
│   out → EmailDraft (slots)      │
└─────────────────────────────────┘
        │
        ▼
  _assemble_email() → greeting + slots + signature
        │
        ▼
  _enforce_length() → trim proof_line, then icebreaker
        │
        ▼
  banned-phrase post-check → final {subject, body}
```

Active-hiring signal is detected during the enrichment phase (before the drafter runs) by `detect_active_hiring_signal` in `enrichment_gates.py`; the drafter just reads `contact["active_hiring_signal"]`.

## 4. Layer 1: the summarizer

### 4.1 Purpose

Collapse high-volume recipient content (full `about`, up to 8 `post_items`, recipient's `experience`, web research brief) into a compact, ranked bundle. One LLM call per contact.

### 4.2 Output schema

```python
class HiringSignal(BaseModel):
    role_mentioned: str = ""   # e.g. "Founding Solutions Engineer"; "" when match came from headline
    post_title_excerpt: str    # verbatim, max 200 chars
    post_id: str               # "" when source == "headline"
    post_ts_iso: str           # "" when source == "headline"

class RelevantExperience(BaseModel):
    company: str
    title: str
    duration: str              # "Jun 2024 – Present · 1 yr 11 mos"
    overlap_reason: str        # max 15 words — why this entry matches the JD

class RecipientInsightBundle(BaseModel):
    best_signal: Literal[
        "hiring_post", "post_insight", "company_news",
        "recipient_detail", "about_claim", "experience_overlap",
        "role_and_company",
    ]
    best_signal_quote: str                # verbatim, max 200 chars
    best_signal_source: str               # e.g. "post:<id>", "about", "headline",
                                          # "web:recipient_detail", "web:company_news",
                                          # "experience:<idx>", "fallback"
    current_focus: str                    # max 25 words
    inferred_challenge: str               # max 20 words, may be ""
    topical_overlap_keywords: list[str]   # 1–3 terms shared between recipient content and JD
    relevant_experience: list[RelevantExperience]  # 0–2 entries, ranked
    hiring_signal: Optional[HiringSignal] = None   # populated if contact["active_hiring_signal"]
```

### 4.3 Signal ranking cascade

Summarizer must pick `best_signal` using this priority (highest → lowest). `"none"` is not an option — the fallback `role_and_company` is always available.

1. `hiring_post` — iff `contact["active_hiring_signal"]` is True and we're writing for a hiring_manager persona.
2. `post_insight` — a non-hiring `post_item` with substantive content.
3. `company_news` — recent 2024–2026 company event from research brief.
4. `recipient_detail` — person-specific fact from research brief.
5. `about_claim` — specific claim from `about` (not headline).
6. `experience_overlap` — overlap between recipient's past role and JD.
7. `role_and_company` — last resort: "works as {title} at {company}".

### 4.4 Inputs

- `contact` dict (post-enrichment, post-gates)
- `jd_data` dict: uses `role_title`, `strategic_goal`, `core_skills`, `domain_keywords`, `team_keyword`
- `research_brief` dict: `recipient_detail`, `company_news`
- `active_hiring_signal_post`: dict or None (passed explicitly to force the summarizer to prefer `hiring_post`)

### 4.5 Model

Median tier. Pencil value: `claude-sonnet-4-6`. Swappable via env var.

### 4.6 Prompt location

Single module-level constant in `email_generator.py`:

```python
_LAYER1_SYSTEM_PROMPT = """..."""
```

Prompt content:
- Ranking cascade rules from §4.3.
- Word limits from schema.
- "Never output best_signal='none'."
- "Prefer hiring_post if the flag is set."
- `best_signal_quote` must be verbatim from source, no paraphrasing.

### 4.7 Fallback behavior

On structured-output parse failure:
1. Retry once with the same model.
2. On second failure: build a minimal bundle deterministically:
   - `best_signal = "role_and_company"`
   - `best_signal_quote = f"works as {current_title} at {current_company}"`
   - `best_signal_source = "fallback"`
   - `current_focus = headline` (trimmed to 25 words)
   - `inferred_challenge = ""`
   - `topical_overlap_keywords = []`
   - `relevant_experience = []`
   - `hiring_signal = None`

Pipeline never skips a contact due to Layer 1 failure.

## 5. Active-hiring signal detection (enrichment phase)

### 5.1 Location

New pure function in `enrichment_gates.py`, alongside `gate_company_match`, `gate_hm_seniority`.

### 5.2 Signature

```python
def detect_active_hiring_signal(contact: Dict) -> Optional[Dict]:
    """Scan post_items + headline for explicit hiring language.
    Returns {
        "post_id": str,
        "post_title_excerpt": str,  # max 200 chars
        "post_ts_iso": str,         # "" if source == "headline"
        "source": Literal["post", "headline"],
    } or None.
    """
```

### 5.3 Detection rule

Regex (case-insensitive) over `post_items[i].title` and `headline`:

```
\b(
    hiring
  | we're\s+hiring
  | now\s+hiring
  | join\s+(?:our|my|the)\s+team
  | open\s+role
  | apply\s+(?:here|now)
  | looking\s+for\s+(?:a|an)
  | seeking\s+(?:a|an)
  | come\s+work\s+with
  | DM\s+me\s+if
)\b
```

- Post matches take priority over headline matches.
- Among post matches, newest by `post_ts_iso` wins.
- Source `"headline"` is used only when no post matches.

### 5.4 Integration in `enrichment_router._enrich_split`

After posts are fetched (today: `merged["post_items"] = posts.get("post_items", [])`), before returning `merged`:

```python
signal = detect_active_hiring_signal(merged)
merged["active_hiring_signal"] = signal is not None
merged["hiring_signal_post"] = signal or {}
```

In `enrich_contacts`, promote both fields onto the contact dict.

## 6. Layer 2: the email writer

### 6.1 Purpose

Take the bundle + JD + scored achievement + flavor, produce four email slots: subject, icebreaker, proof_line, ask.

### 6.2 Output schema

```python
class EmailDraft(BaseModel):
    subject:    str = Field(description="2–6 words, specific, no hype words")
    icebreaker: str = Field(description="1–2 sentences, 20–35 words, references bundle.best_signal_quote")
    proof_line: str = Field(description="1 sentence, 20–35 words, uses achievement text + one topical tie-in")
    ask:        str = Field(description="1–2 sentences, 15–25 words, asks for conversation on a topic — never 'any roles that fit'")
```

### 6.3 Routing rule

```python
def _pick_flavor(contact: Dict) -> str:
    persona = contact.get("persona")
    if (
        persona == "hiring_manager"
        and contact.get("active_hiring_signal")
        and not contact.get("_demoted_from")
    ):
        return "active_hiring"
    return "standard"
```

A demoted HM with a hiring signal routes to `standard` — if they failed seniority they're probably not the decision-maker, so the "before I apply cold" framing doesn't fit.

### 6.4 Templates (slot semantics)

**Flavor `standard` (hiring_manager OR recruiter):**

```
Subject: {EmailDraft.subject}

Hi {recipient.first_name},

{EmailDraft.icebreaker}

{EmailDraft.proof_line}

{EmailDraft.ask}

{sender.signature}
```

Example rendered (hiring_manager, standard):

```
Subject: narrow agents at Klarity?

Hi Andrew,

Your post on agent-per-workflow vs. monolithic LLMs — especially the
point about narrow agents being cheaper to evaluate — landed.

At Acme, I built a LangGraph agent that cut post-sales TTV from 21d
to 6d across 12 enterprise accounts.

Would 15 minutes on how you're evaluating narrow-vs-monolithic agents
be useful? Happy to come with notes, not a pitch.

Best,
Mike Li
https://linkedin.com/in/mike-li
```

**Flavor `active_hiring` (hiring_manager only):**

Same layout; the Layer 2 prompt directs the slots toward the "saw your post about hiring → here's exact problem → one question before applying" shape.

Example rendered:

```
Subject: Founding SE — one question before applying

Hi Andrew,

Saw your post about hiring a Founding Solutions Engineer — the line
about owning post-sales for your largest accounts is exactly the
problem I spent the last 14 months on at Acme.

I built a LangGraph agent that cut post-sales TTV from 21d to 6d
across 12 enterprise accounts in B2B SaaS.

Before I apply cold, would 15 minutes be useful? I can come with
specific questions on your narrow-agent framework, or happy to keep
it to email.

Best,
Mike Li
https://linkedin.com/in/mike-li
```

### 6.5 Prompt organization (granular)

All prompts are module-level constants in `email_generator.py`:

```python
_SLOT_BUDGETS = {
    "subject":    (2, 6),     # (min_words, max_words)
    "icebreaker": (20, 35),
    "proof_line": (20, 35),
    "ask":        (15, 25),
}

_BANNED_PHRASES = [
    "hope this email finds you well",
    "hope you're doing well",
    "I came across your profile",
    "I'd love to be considered",
    "any roles that fit my background",
    # ... extended in implementation
]

# Shared voice/style rules appended to every Layer 2 system prompt.
# The goal is to fix the tone across all personas/flavors so the LLM
# does not drift into "machine-feel" prose. Designed to be edited by
# the operator without touching code or per-persona prompts.
_VOICE_RULES = """
Voice:
- Spartan and laconic. Short sentences. Cut adverbs. No padding clauses.
- Use company short-forms: "Klarity" not "Klarity AI Inc"; "Stripe" not "Stripe Inc".
- Use location short-forms: "San Fran" not "San Francisco Bay Area"; "NYC" not "New York, NY".
- Reference small, non-obvious specifics from their post/about — a particular
  phrase, framing, or decision they made. Never "love what you're building"
  or "love your take on X".
- Hedging is fine: "or at least I'm guessing that's why..." beats false certainty.
- Do not use any of these openers: "I came across your profile",
  "Hope this email finds you well", "I'd love to be considered for any roles".
"""

_LAYER1_SYSTEM_PROMPT = """..."""

_LAYER2_SYSTEM_PROMPTS = {
    "hiring_manager": {
        "standard":      """...""",
        "active_hiring": """...""",
    },
    "recruiter": {
        "standard":      """...""",
    },
}
```

Dispatch in `compose_email` concatenates the per-persona prompt with the shared voice rules:

```python
system = _LAYER2_SYSTEM_PROMPTS[persona][flavor] + "\n\n" + _VOICE_RULES
```

Each prompt is independently editable without touching code. `_VOICE_RULES` is the single knob for cross-persona tone changes.

### 6.6 Inputs

- `bundle: RecipientInsightBundle`
- `flavor: Literal["standard", "active_hiring"]`
- `persona: Literal["hiring_manager", "recruiter"]`
- `jd_data` dict: uses `role_title`, `strategic_goal`
- `achievement_text: str` — one sentence, already prose-ready, from `_select_proof_point`
- `recipient` dict: uses `first_name`, `enriched_company` (= target company)
- `sender` dict (from `user_profile.json`): `first_name`, signature block

### 6.7 Model

Median tier. Pencil value: `claude-sonnet-4-6`. Swappable via env var.

### 6.8 Proof-point selection

`_select_proof_point(jd_data, topical_overlap_keywords)` — union the bundle's `topical_overlap_keywords` with the existing JD-derived keyword set before scoring. Rest of scorer logic unchanged.

### 6.9 Fallback behavior

On Layer 2 parse failure:
1. Retry once.
2. On second failure: build slots deterministically:
   - `subject`: first 4 words of `bundle.best_signal_quote` truncated
   - `icebreaker`: `f'Saw "{bundle.best_signal_quote[:120]}" — resonated with what I\'ve been working on.'`
   - `proof_line`: `achievement_text`
   - `ask`: persona default (`"Would a 15-minute conversation be useful?"`)

## 7. Deterministic post-LLM steps

### 7.1 `_assemble_email(draft, recipient, sender, persona, flavor) -> {subject, body}`

```python
body = (
    f"Hi {recipient.first_name},\n\n"
    f"{draft.icebreaker}\n\n"
    f"{draft.proof_line}\n\n"
    f"{draft.ask}\n\n"
    f"{sender.signature}"
)
return {"subject": draft.subject, "body": body}
```

No persona branching in `_assemble_email` — the per-persona variance lives in the Layer 2 prompts.

### 7.2 `_enforce_length(draft) -> EmailDraft`

Count body words (greeting + slots, excluding signature).
- If > 150: trim `proof_line` to 25 words, then re-count. Still over → trim `icebreaker` to 20 words.
- Never trim `ask` (it carries the persona-specific CTA).
- If < 70: log warning `"weak_signal_email"`, no trimming.

### 7.3 Banned-phrase post-check

Scan all four slots for any phrase in `_BANNED_PHRASES`. If found:
1. Remove the sentence containing the phrase.
2. If that empties a slot, retry Layer 2 once with appended instruction: `f'Do not use the phrase "{phrase}".'`
3. If still bad, accept the deterministic fallback from §6.9.

## 8. Files changed

| File | Change |
|---|---|
| `enrichment_gates.py` | Add `_HIRING_SIGNAL_PATTERN`, `detect_active_hiring_signal` |
| `enrichment_router.py` | In `_enrich_split`: call detector; in `enrich_contacts`: promote `active_hiring_signal` + `hiring_signal_post` onto contact |
| `email_generator.py` | Remove `_build_recipient_context`, old `generate_icebreaker`, old `IcebreakerOutput`. Add schemas, `summarize_recipient`, `compose_email`, prompt constants. Modify `_select_proof_point`, `_assemble_email`, `_enforce_length`. Modify `generate_email` to route HM/recruiter through two-layer path |
| `tests/test_enrichment_gates.py` | Add cases for `detect_active_hiring_signal` |
| `tests/test_email_drafter.py` (new) | Unit tests for assembly, length, routing, proof-point scoring with bundle keywords |
| `tests/manual/smoke_two_layer.py` (new) | Gated smoke test for 2–3 fixture contacts |
| `tests/fixtures/` (new) | Sanitized Apify + BrightData outputs |

## 9. Error handling + edge cases

| Case | Behavior |
|---|---|
| Layer 1 parse failure | Retry once, then deterministic fallback bundle (§4.7). Pipeline continues. |
| Layer 2 parse failure | Retry once, then deterministic fallback slots (§6.9). Pipeline continues. |
| No `post_items`, no `about`, no research brief | Layer 1 falls to `experience_overlap` or `role_and_company`. Template 6a standard. |
| Active-hiring signal on demoted HM | Route to `standard`, not `active_hiring`. |
| Active-hiring signal on recruiter persona | Route to `standard` (no active-hiring flavor for recruiter). |
| Empty `post_items` for HM still in HM bucket | Normal. `best_signal` falls to about/experience/role-and-company. |
| Scored achievement returns no matches | Current fallback: first achievement in first work_experience entry. Unchanged. |
| Banned phrase in output | Strip sentence; retry once with explicit negative instruction; else fallback slot. |
| Contact skipped at enrichment (filtered out) | No email generated — existing behavior. |

## 10. Testing

### Unit (no LLM)
- `detect_active_hiring_signal`: post match, headline fallback, newest-wins, "congrats to team on hiring" negative case, no-match returns None.
- `_assemble_email`: correct stitching for both flavors, no persona branching.
- `_enforce_length`: trims `proof_line` first, then `icebreaker`, never `ask`.
- `_select_proof_point`: ranks correctly with `topical_overlap_keywords` unioned into JD set.
- `_pick_flavor`: all 4 combinations of `(persona, active_hiring_signal, _demoted_from)`.
- Pydantic schemas: round-trip fixture JSON; enum + max_length constraints enforced.

### Manual smoke (opt-in via `RUN_LLM_SMOKE=1`)
- `tests/manual/smoke_two_layer.py` — runs full Layer 1 + Layer 2 on 3 fixture contacts:
  1. Active-hiring HM (post contains "hiring a Founding SE").
  2. Standard HM (non-hiring post).
  3. Recruiter (no posts, only headline + about).
- Prints `RecipientInsightBundle` + `EmailDraft` + assembled body for eyeball review.

### Regression
- Whenever a Layer 1 or Layer 2 prompt constant changes, re-run smoke on same fixtures, diff output, review before merge.

## 11. Open items (out of scope but noted)

- Subject-line-only sub-call: revisit only if reply rates underperform and logs show subject is the failure mode.
- Bundle caching across runs: revisit when follow-ups land.
- Extending two-layer path to `senior_ic` / `bridge_contact` / `bc_alumni`: revisit after HM + recruiter numbers are in.
- Model swap mechanism: env-var-driven today; consider per-layer config in `route_config.py` if we start mixing tiers.
- **Skeleton-fill upgrade for the icebreaker slot.** Today's design has the
  LLM writing the icebreaker (20–35 words) within `_VOICE_RULES`. A tighter
  guarantee is a per-flavor sentence skeleton with inline named variables,
  e.g. `"Saw your post about hiring {role_short} — the line about {specific_detail} lines up with {duration} I just spent at {my_company} on {topic_overlap}."`
  — LLM outputs only the variable values, assembly is deterministic. Fixes
  cadence drift across emails and makes the voice editable as a single string.
  Revisit once we have a batch of real Layer 2 outputs to diff for drift.
