# Handoff — Email Template Granularization Iteration

**Date:** 2026-04-15
**Previous session:** Implemented the hybrid icebreaker + Python template redesign
**Status:** First implementation landed and committed on `main`. User not yet satisfied with output quality. Next iteration in planning.

---

## 1. Where We Are

### Most recent design spec (read this first)
📄 `docs/superpowers/specs/2026-04-14-email-template-redesign-design.md`

That spec was implemented and committed to `main` in commit `1d93b5b`:
> *"Redesign email generation into hybrid icebreaker + template system"*

Files touched in that commit:
- `email_generator.py` — full rewrite: `IcebreakerOutput` Pydantic model + single LLM call + Python template assembly for 5 personas
- `main.py` — enrichment field passthrough (`headline`, `about`, `recent_activity`, `experience_summary`) + email-level dedupe
- `enrichment_router.py`, `brightdata_enricher.py` — previously modified, carried into this commit
- `docs/superpowers/specs/2026-04-14-email-template-redesign-design.md` — design doc

### What the current system does
One LLM call per recipient returns an `IcebreakerOutput` with **6 slots** (all used in Python-assembled persona templates):

| Slot | Used in | Purpose |
|---|---|---|
| `icebreaker` | all 5 personas | 1–2 declarative sentences (15–30 words) |
| `company_short` | subject fallback | shortened company name |
| `role_short` | Recruiter subject | applied-for role ("the finance analyst role") |
| `their_challenge` | HM CTA | one-phrase problem from JD context |
| `subject_hook` | all 5 subjects | 2–5 word fragment |
| `curiosity_question` | Peer/Senior/Alumni body | open-ended question |

Python-generated (no LLM): `proof_point` (keyword-match against career_ledger), `university_short` (initials), contact fields.

---

## 2. The Issue Being Worked On

User reviewed the generated emails and flagged two structural problems:

1. **Slots are too short.** Icebreaker 15–30 words and subject_hook 2–5 words produce thin, under-specified prose.
2. **Proof point doesn't address the icebreaker's theme.** The icebreaker LLM picks a recipient-specific topic. The proof point is picked *separately* in Python by keyword-matching the **JD** (not the icebreaker). Result: icebreaker says "ad platform expansion" and proof point says "KYC sanctions triage" — no narrative bridge.

### Example output (the problem in action)

Test inputs: JD = Strategic Finance Analyst at Instacart, strategic_goal = Optimizing Ads Revenue. Research brief mentioned Instacart's IPO + ad platform expansion.

**RECRUITER** — icebreaker and proof point live in separate universes:
```
Subject: the finance analyst role — expanding ad platform

Hi Sarah,

Instacart's recent IPO and expansion of its ad platform must be an
exciting time for your recruitment team.

At Ant Group, I led daily KYC onboarding triage and sanctions alert
clearance, adjudicating ~50 cases/day by approving, rejecting, or
returning accounts.

Would a quick 10-minute call make sense to check fit? ...
```
The icebreaker is about ad platform growth. The proof point is about KYC — a risk-ops achievement with no visible bridge to ads/finance. Both were correct picks in isolation, but no one in Python knew the icebreaker's theme.

**HIRING MANAGER** — same disconnect, but narrower icebreaker:
```
Subject: ads analytics team expansion — quick question

Hi Jane,

I saw your post about expanding the ads analytics team at Instacart.
It's exciting to tackle marketplace economics post-IPO.

At Ant Group, I led daily KYC onboarding triage and sanctions alert
clearance, adjudicating ~50 cases/day by approving, rejecting, or
returning accounts.
...
```

**BRIDGE CONTACT (Peer)** — icebreaker a single thin sentence:
```
Subject: marketplace unit economics

Hi Mike,

It's impressive how you've transitioned from McKinsey to focusing on
marketplace unit economics at Instacart.

What was the biggest challenge you faced moving from consulting to
revenue ops at Instacart?
...
```

**SENIOR IC** — reasonable but still short, no substantive bridge to sender's experience:
```
Subject: your shift to marketplace economics — quick question

Hi David,

I saw you shared insights on the shift to marketplace economics.
It's fascinating how Instacart is evolving post-IPO.

How did your experience with Series D transformations influence your
approach at Instacart?
...
```

**BC ALUMNI** — pleasant but generic:
```
Subject: BC alum — marketplace analytics insights

Hi Elena,

As a fellow BC Carroll grad, I admire your work in turning messy data
into clean decisions at Instacart.

How has the recent IPO impacted your team's approach to marketplace
analytics?
...
```

Across all 5: icebreaker is a one-liner observation; the body doesn't earn the CTA because nothing in the middle proves sender fit *in a way that ties to what the icebreaker just said*.

---

## 3. Direction Discussed

### Option A (initially proposed, user said "try A")
Add a 7th slot `relevant_experience` to `IcebreakerOutput`. LLM receives top-N pre-filtered achievements from `career_ledger.yaml` and picks the one that **bridges the icebreaker's theme**. Single LLM call. Loosen icebreaker to 25–40 words, allow proof point 1–2 sentences.

### User's next thought (the real pivot)
After seeing the output, user is questioning whether even Option A goes far enough. They want to explore a **Suvam-style hyper-granular micro-slot template** (see screenshot reference in user's prompt):

```
"Hey {name}. Love {thing}—also doing/like/a fan of {otherThing}.
Wanted to run something by you.\n\nI hope you'll forgive me, but
I creeped you/your site quite a bit, and know that {anotherThing}
is important to you guys (or at least I'm assuming this given the
focus on {fourthThing}). I put something together a few months ago
that I think could help. To make a long story short, it's an
outreach system that uses AI to find people hiring website devs...
...in line with {someImpliedBeliefTheyHave}"
```

Template = ~90% scripted human language. Slots = tiny (one noun/phrase each). LLM's job shrinks from "write a natural opener" to "fill 5–6 noun-level blanks."

**Open questions to answer before redesign:**
1. **Is current enrichment sufficient for micro-slot filling?** We need `{thing}` (something they love), `{anotherThing}` (what's important to them), `{someImpliedBeliefTheyHave}` (a belief you can infer). These require richer signals than the 3–4 enrichment fields we currently pull.
2. **How populated are `about`, `experience_summary`, `recent_activity` in real runs?** The previous session updated the enrichers to expose these, but we have not measured real-world fill rates on a fresh batch.
3. **Where in the pipeline is the LinkedIn URL first captured?** The user referenced an Apify scraper that takes LinkedIn public identifiers / profile URLs / profile IDs as input. If we already have URLs early in discovery, we can point Apify at them for a richer second-pass enrichment.

---

## 4. What's Known About the Pipeline (partial — confirm before recommending)

### LinkedIn URL capture points (from `discovery_api.py` grep)
The URL is set in `linkedin_url` at four places:
- Line 462 — from Tavily result `item.get("url")` in a discovery phase
- Line 548 — from `link` variable in another discovery block
- Line 665 — same pattern in another block
- Line 845 — `item.get("url")` in `find_all_employees_broad` (Phase 2 fallback)

**Implication:** LinkedIn URLs are captured at **discovery time**, before enrichment. They live on the contact dict going into `enrichment_router.py`, which extracts the public identifier via `_extract_linkedin_username()` (regex `linkedin\.com/in/([^/?#]+)`).

**Answer to user's Apify question:** Yes — by the time `enrich_contacts()` runs, every contact already has a `linkedin_url`. An Apify scraper that accepts URLs or public identifiers could slot in as a new `EnrichmentRoute` in `enrichment_router.py` alongside `BrightDataEnrichmentRoute`. The router pattern expects each route to implement `enrich_one(contact)` and `is_available()`.

### Current enrichment fields (set by `enrichment_router.py` lines 391–405)
On success, contact gets: `name`, `first_name`, `last_name`, `enriched_title`, `enriched_company`, `headline`, `about`, `city`, `schools`, `is_boston_college_alum`, `enrichment_text` (→ `experience_summary`), `recent_activity`.

### What we do NOT have (but Suvam-style slots would want)
- Posts they've written (vs. just reposted)
- Comments they've left
- Specific projects mentioned in About
- Inferrable beliefs ("they care about X because they keep posting about Y")
- Company-level positioning content (site copy, product pages)

These would need a richer enrichment route or a second LLM inference pass over existing enrichment text.

---

## 5. Next Steps (suggested to next Claude instance)

1. **Before redesigning templates: measure enrichment fill rates.** Run `main.py` on a small fresh batch. Capture for each enriched contact: which of `{headline, about, recent_activity, experience_summary, schools}` are non-empty. This answers the "is current enrichment sufficient?" question with data instead of guesses.
2. **Decide granularity based on fill rates.** If `about` and `recent_activity` are well-populated (>60%), Suvam-style micro-slots are viable. If sparse, Option A (single LLM call with bigger `relevant_experience` slot) is the safer choice.
3. **Confirm Apify integration shape.** User mentioned an Apify scraper. Clarify: is this a replacement for BrightData, a supplement, or a new route? What fields does it return that BrightData doesn't? Expected cost per profile?
4. **If pursuing Option A:** implement the `relevant_experience` slot as originally scoped. Pre-filter top 5–8 career_ledger achievements in Python, pass to the LLM, let it pick and phrase the one that bridges the icebreaker theme. Loosen icebreaker cap to 25–40 words.
5. **If pursuing micro-slot Suvam-style:** design the template skeletons per persona first (as literal strings with `{slot}` placeholders), then derive the slot schema from what the skeletons actually need, then map slot → enrichment source, then write the LLM prompt.

---

## 6. User's Prompt (the exact context the next instance should pick up from)

> Yes, try A. I'm even wondering whether it's a good idea to further granularize the slots, like Ice breaker, similar to the first video and second video, where I kind of scripted the majority of language I use, and then the slots are really granular, just like this: `/var/folders/3x/8njc7frj2fb9q3b32k0v17kw0000gn/T/TemporaryItems/NSIRD_screencaptureui_Mpjss0/Screenshot 2026-04-15 at 07.44.06.png` Do you think the current data enrichment we get from each prospect is sufficient enough for the LLM to generate such message? And also, We updated on the about and experience summary section as well as recent activity section too, how populated are those fields? Do you need an new test run on a new batch to see what's going on? I actually want to first confirm that during which stage is we able to scrape out the profile link of each candidate? This is one example of an apify scraper that is able to produce constant scraping output, but this is the input that it needs:
>
> **How It Works**
> Simply provide one of the following:
> - List of LinkedIn public identifiers (e.g., `williamhgates` from `https://www.linkedin.com/in/williamhgates`)
> - List of LinkedIn profile URLs
> - List if LinkedIn profile IDs (e.g. `ACoAAA8BYqEBCGLg_vT_ca6mMEqkpp9nVffJ3hc`)
