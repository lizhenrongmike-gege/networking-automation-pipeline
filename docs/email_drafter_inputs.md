# Data Available at the Email-Drafting Stage

Everything listed here is already in memory by the time `EmailGenerator.generate_email(...)` is called for a single contact. No additional fetches needed.

Source files: `main.py` (orchestrator), `jd_parser.py`, `enrichment_router.py`, `apify_enricher.py`, `brightdata_enricher.py`, `pre_email_research.py`, `user_profile.json`, `career_ledger.yaml`.

---

## 1. Recipient (per-contact, post-enrichment)

Produced by the split-enrichment pipeline: Apify harvestapi profile + BrightData posts + validation gates.

### 1a. Identity
| Field | Source | Notes |
|---|---|---|
| `name` / `first_name` / `last_name` | Apify | overwrites discovery snippet |
| `linkedin_url` | discovery | canonical `linkedin.com/in/<slug>` |
| `city` | Apify `location` | free text |
| `persona` | discovery + gate C | one of `recruiter`, `hiring_manager`, `bridge_contact`, `senior_ic`, `bc_alumni` |
| `_demoted_from` | gate C | `"hiring_manager"` if demoted to `senior_ic` |

### 1b. Current role / company
| Field | Source | Notes |
|---|---|---|
| `enriched_title` | Apify `currentPosition[0].position` | |
| `enriched_company` | Apify `currentPosition[0].companyName` | |
| `current_company_slug` | Apify `companyUniversalName` | lowercase LinkedIn slug |
| `seniority_signals` | gate C | list of hits, e.g. `["director"]`, `["vice president/vp"]` |

### 1c. Profile narrative (strings)
| Field | Typical length | Notes |
|---|---|---|
| `headline` | 20-120 chars | one-liner tagline |
| `about` | 200-2000 chars | full "About" section (harvestapi returns untruncated) |
| `enrichment_text` (= `experience_summary`) | ~150 chars | first 3 experience entries joined as `"Title at Company"` |

### 1d. Experience (structured list)
`contact["experience"]` — exists on the raw Apify result, *not* currently promoted onto the contact dict. Each entry:
```json
{
  "company": "Klarity",
  "company_slug": "klarityai",
  "title": "Founding GTM Engineer",
  "duration": "Jun 2024 – Present · 1 yr 11 mos",
  "end_date": null,
  "description": "Built outbound systems..."
}
```

### 1e. Education (structured list)
`contact["education"]` — raw Apify entries, not promoted to contact dict today. Plus:
- `schools` — list of school name strings
- `is_boston_college_alum` — bool

### 1f. Recent posts (BrightData, optional)
| Field | Shape |
|---|---|
| `recent_activity` | `"title1 \|\| title2 \|\| title3"` — joined titles |
| `post_items` | list of `{id, title, link, interaction, ts_iso}`, up to 8 items, ≤30 days old, own content only (likes/comments filtered out) |

`post_items[i].title` is capped at 500 chars.

### 1g. Pipeline flags
- `_enriched: bool`
- `_enriched_by: str` — `"split"` or `"apify_only_filtered"`
- `_filtered_out: bool` — filtered contacts are skipped before email generation

---

## 2. Web research brief (per-contact, optional)

Produced by `PreEmailResearcher` via Tavily + LLM distillation. Keys:
| Field | Description |
|---|---|
| `recipient_detail` | ONE person-specific fact (article, talk, project, promotion). May be empty. |
| `company_news` | ONE recent company event (funding, launch, partnership, 2024-2026). May be empty. |
| `team_context` | Reserved; currently usually empty. |

---

## 3. Job description (shared per-run)

Produced by `jd_parser.parse_job_description` → `ParsedJD` Pydantic model. Key fields used downstream:
| Field | Example |
|---|---|
| `role_title` | `"Senior Solutions Engineer"` |
| `strategic_goal` | `"designing end-to-end AI solutions"` |
| `core_skills` | `["SQL", "Python", "dbt"]` |
| `domain_keywords` | `["B2B SaaS", "RevOps"]` |
| `niche_tech_stack` | `["Snowflake", "Hightouch"]` |
| `team_keyword` | `"GTM"` |
| `team_keyword_2` | `"Go-to-Market"` |
| `has_abbreviation` | `true` |
| `role_inferred_team` | `"Revenue Operations"` |
| `pain_points` (if present) | list |

---

## 4. Target company (shared per-run)

Passed through from `main.py`:
- `target_company` — e.g. `"Klarity"`
- `target_slug` — e.g. `"klarityai"` (extracted from company URL)
- `company_url` — original URL string

---

## 5. Sender context (static, loaded once)

**`user_profile.json`**:
- `name`, `email`, `phone`, `linkedin_url`
- `education.university` → shortened via `_university_short`
- `education.degree`

**`career_ledger.yaml`**:
- `work_experience[]`: each with `role`, `company`, `achievements[]`
- `independent_projects[]`: each with `project_name`, `achievements[]`
- Each `achievement`: `action` (prose), `keywords_natural[]`, optional `metric`

These feed `_select_proof_point` — picks the achievement whose `keywords_natural` overlaps most with the JD's skills/keywords.

---

## 6. Example — one contact ready for drafting

A realistic example using the fields populated after today's pipeline runs:

```json
{
  "name": "Andrew Antos",
  "first_name": "Andrew",
  "last_name": "Antos",
  "linkedin_url": "https://www.linkedin.com/in/andrewantos",
  "city": "San Francisco Bay Area",
  "persona": "hiring_manager",
  "seniority_signals": ["chief", "co-founder"],

  "enriched_title": "Co-Founder & CEO",
  "enriched_company": "Klarity",
  "current_company_slug": "klarityai",

  "headline": "CEO at Klarity — AI for accounting and audit",
  "about": "Klarity builds AI agents that read contracts and invoices so finance teams can stop copy-pasting from PDFs. We just shipped a new agent framework that lets customers spin up a dedicated agent per document type in under an hour...",
  "enrichment_text": "Co-Founder & CEO at Klarity | Investor at South Park Commons | Associate at Sullivan & Cromwell",

  "recent_activity": "Why the next wave of finance AI is agent-per-workflow, not one monolith || We just closed our Series B — here is what we learned pitching to 40 VCs || Hiring a Founding Solutions Engineer to own post-sales for our biggest accounts",
  "post_items": [
    {
      "id": "7312345678901234567",
      "title": "Why the next wave of finance AI is agent-per-workflow, not one monolith. After two years of shipping AI into accounting teams, the lesson is: narrow agents win...",
      "link": "https://www.linkedin.com/posts/andrewantos_...",
      "interaction": "posted",
      "ts_iso": "2026-04-02T14:31:12+00:00"
    },
    {
      "id": "7309876543210987654",
      "title": "We just closed our Series B — here is what we learned pitching to 40 VCs...",
      "link": "https://www.linkedin.com/posts/andrewantos_...",
      "interaction": "posted",
      "ts_iso": "2026-03-18T09:10:00+00:00"
    },
    {
      "id": "7307654321098765432",
      "title": "Hiring a Founding Solutions Engineer to own post-sales for our biggest accounts. DM me if you have shipped AI in a B2B SaaS context.",
      "link": "https://www.linkedin.com/posts/andrewantos_...",
      "interaction": "posted",
      "ts_iso": "2026-03-10T16:02:45+00:00"
    }
  ],

  "schools": ["Harvard Law School", "University of Vilnius"],
  "is_boston_college_alum": false,

  "_enriched": true,
  "_enriched_by": "split"
}
```

**Research brief for this contact:**
```json
{
  "recipient_detail": "Andrew spoke at SaaStr 2026 about agent-per-workflow vs. monolithic LLMs in finance automation.",
  "company_news": "Klarity closed a $70M Series B led by Tiger in March 2026 to expand its AI agent framework for accounting.",
  "team_context": ""
}
```

**Shared JD context for this run:**
```json
{
  "role_title": "Founding Solutions Engineer",
  "strategic_goal": "own post-sales delivery for Klarity's largest AI-agent customers",
  "core_skills": ["SQL", "Python", "API integration", "post-sales"],
  "domain_keywords": ["B2B SaaS", "AI agents", "finance automation"],
  "niche_tech_stack": ["Snowflake", "LangGraph"],
  "team_keyword": "SE",
  "team_keyword_2": "Solutions Engineering",
  "has_abbreviation": true,
  "role_inferred_team": "Solutions Engineering"
}
```

**Target company for the run:**
```json
{
  "target_company": "Klarity",
  "target_slug": "klarityai",
  "company_url": "https://klarity.ai/careers"
}
```

**Sender (static):**
```json
{
  "user_profile": {
    "name": "Mike Li",
    "email": "lizhenrongmike@gmail.com",
    "phone": "+1-617-...",
    "linkedin_url": "https://www.linkedin.com/in/mike-li-...",
    "education": {"university": "Boston College", "degree": "MS, Business Analytics"}
  },
  "top_matched_achievement": {
    "company": "Acme Corp",
    "action": "Built a LangGraph-based agent that automated 80% of post-sales onboarding tickets, cutting TTV from 21 days to 6.",
    "keywords_natural": ["LangGraph", "agent", "post-sales", "B2B SaaS"]
  }
}
```

---

## 7. Notes for the two-layer drafter design

- **Currently surfaced to the LLM** (via `_build_recipient_context`): only trimmed `headline`, `about` (200 chars!), `recent_activity` joined string (200 chars!), `enrichment_text`, `schools`, `city`, `recipient_detail`, `company_news`. All heavily truncated.
- **Not yet surfaced, but available**: full `about`, individual `post_items` entries with `title`+`ts_iso`+`interaction`, structured `experience` list, structured `education` list, `seniority_signals`, `team_keyword*`, `strategic_goal`.
- The 200-char trims on `about` and `recent_activity` are the biggest information losses — both were designed for BrightData's truncated output and are now overly conservative against harvestapi's full text.
