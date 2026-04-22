import os
import json
import yaml
import math
from dataclasses import dataclass
from typing import Callable, List, Literal, Optional
from openai import OpenAI, OpenAIError
from pydantic import BaseModel, Field
from dotenv import load_dotenv
from experience_selector import select_experience

load_dotenv()

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

CAREER_LEDGER_PATH = os.getenv(
    "CAREER_LEDGER_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "career_ledger.yaml"),
)

CAREER_LEDGER_INDEX_PATH = os.getenv(
    "CAREER_LEDGER_INDEX_PATH",
    os.path.join(os.path.dirname(CAREER_LEDGER_PATH), "career_ledger.index.json"),
)

_EMBEDDING_MODEL = "text-embedding-3-small"
_EMBEDDING_DIM = 1536
_ALPHA = 0.7
_BETA = 0.3
_INDEX_SCHEMA_VERSION = 1


@dataclass
class _LedgerIndex:
    ids: list[str]
    companies: list[str]
    achievements: list[dict]
    keywords: list[set]
    vectors: list[list[float]]


def _cosine_sim(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / math.sqrt(na * nb)


# First names that are clearly not real names — last-line-of-defense before email greeting
_INVALID_FIRST_NAMES = frozenset({
    'vice', 'business', 'operations', 'director', 'senior', 'manager',
    'president', 'coordinator', 'ashby', 'jobs', 'hiring', 'talent',
    'recruiter', 'head', 'chief', 'associate', 'engineer', 'analyst',
    'specialist', 'consultant', 'lead', 'founder', 'intern', 'staff',
})

# Persona length budgets (words) for the full assembled email body
_PERSONA_WORD_BUDGET = {
    "recruiter": (50, 80),
    "hiring_manager": (60, 80),
    "bridge_contact": (60, 80),
    "senior_ic": (60, 80),
    "bc_alumni": (50, 75),
}


class IcebreakerOutput(BaseModel):
    icebreaker: str = Field(description="1-2 sentences, 15-30 words. Must be declarative statements, NOT questions. Reference one specific, verifiable detail about the recipient.")
    company_short: str = Field(description="Casual shortened version of the RECIPIENT's company name (e.g., 'NetBrain' not 'NetBrain Technologies Inc.').")
    role_short: str = Field(description="Casual reference to the role the SENDER is applying for — from 'Role Applied For' in sender context (e.g., 'the GRC role', 'the analyst role'). NOT the recipient's job title.")
    their_challenge: str = Field(description="One short phrase naming a problem their team likely faces (Recruiter/HM only; empty string for Peer/Senior/Alumni).")
    subject_hook: str = Field(description="2-5 word phrase for subject line slot. Must pass the 'would someone on their team say this?' test. Do NOT start with 'your' — the template already adds that word where needed.")
    curiosity_question: str = Field(description="One open-ended question about their experience (Peer/Senior/Alumni only; empty string for Recruiter/HM). Must be DIFFERENT from anything asked in the icebreaker.")


BANNED_PHRASES = [
    "I hope this finds you well",
    "I hope this message finds you well",
    "Hope this email finds you well",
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


_SOURCE_PRIORITY = {
    "recruiter": "1. company_news  2. recipient_detail  3. role-anchored reference  4. generic role mention",
    "hiring_manager": "1. recent_activity  2. recipient_detail  3. company_news  4. the hiring signal itself",
    "bridge_contact": "1. about  2. headline  3. recent_activity  4. recipient_detail",
    "senior_ic": "1. recent_activity  2. about  3. experience_summary  4. headline",
    "bc_alumni": "1. shared schools  2. about  3. experience_summary  4. career trajectory",
}


# ─── Layer 1 / Layer 2 schemas (two-layer path: hiring_manager + recruiter) ──

class HiringSignal(BaseModel):
    role_mentioned: str = Field(default="", description='Role named in the hiring post, e.g. "Founding SE". Empty when source is headline.')
    post_title_excerpt: str = Field(description="Verbatim excerpt from the source, max 200 chars.", max_length=200)
    post_id: str = Field(default="", description='LinkedIn post id. "" when source is headline.')
    post_ts_iso: str = Field(default="", description='ISO timestamp of the post. "" when source is headline.')


class RelevantExperience(BaseModel):
    company: str
    title: str
    duration: str
    overlap_reason: str = Field(description="Why this entry overlaps with the JD, max 15 words.")


class RecipientInsightBundle(BaseModel):
    best_signal: Literal[
        "hiring_post",
        "post_insight",
        "company_news",
        "recipient_detail",
        "about_claim",
        "experience_overlap",
        "role_and_company",
    ]
    best_signal_quote: str = Field(description="Verbatim quote from the source, max 200 chars.", max_length=200)
    best_signal_source: str = Field(description='Provenance: "post:<id>" | "about" | "headline" | "web:recipient_detail" | "web:company_news" | "experience:<idx>" | "fallback".')
    current_focus: str = Field(description="What they care about now, max 25 words.")
    icebreaker_text: str = Field(default="", description="Short Layer-1-generated icebreaker text for the two-layer path.")
    inferred_challenge: str = Field(default="", description='Specific problem they likely face, max 20 words. "" if nothing clear.')
    topical_overlap_keywords: List[str] = Field(default_factory=list, description="1-3 terms in both recipient content and JD. Lowercase.")
    relevant_experience: List[RelevantExperience] = Field(default_factory=list, description="0-2 entries from recipient.experience ranked by JD overlap.")
    hiring_signal: Optional[HiringSignal] = None
    icebreaker_text: str = Field(
        default="",
        description="Finished 1-2 sentence opener Layer 2 can use or refine; max 35 words.",
    )


class EmailDraft(BaseModel):
    subject: str = Field(description="2-6 words, specific, no hype words.")
    icebreaker: str = Field(description="1-2 sentences, 20-35 words.")
    proof_line: str = Field(description="1 sentence, 20-35 words.")
    ask: str = Field(description="1-2 sentences, 15-25 words.")


# ─── Two-layer prompt configuration ─────────────────────────────────────────

# (min_words, max_words) per slot. Used by deterministic length enforcement.
_SLOT_BUDGETS = {
    "subject": (2, 6),
    "icebreaker": (20, 35),
    "proof_line": (20, 35),
    "ask": (15, 25),
}

# Additional banned phrases for the two-layer path (union with BANNED_PHRASES above).
_TWO_LAYER_BANNED_PHRASES = [
    "I came across your profile",
    "I'd love to be considered",
    "any roles that fit my background",
    "quick question",  # too generic on its own — flagged in combination checks only
]

# Shared voice/style rules appended to every Layer 2 system prompt.
_PROOF_LINE_VERBATIM_CONTRACT = """
The `proof_line` below is a pre-written sentence about your experience.
Place it in the body verbatim. You may adjust only tense or a pronoun.
Never paraphrase, rewrite, summarize, or wrap it in quotation marks.
Introduce it plainly - do not open with "Drawing on X", "That's why X",
"With that in mind X", or "Building on X". Let the sentence before it
set context, then drop the proof_line on its own line or its own sentence.
""".strip()

_VOICE_RULES = """
Voice:
- Spartan and laconic. Short sentences. Concrete verbs.
- No "leveraging", "unifying", "empowering", "synergistic", "holistic".
- Break thoughts into sentences instead of stacked em-dash clauses.
- No cookie-cutter praise. No "Love your website", "Impressive work",
  "Amazing portfolio". If you compliment, it must be one specific
  non-obvious detail that proves you actually read the source.
- Close with a concrete ask. Not "I'd love to connect" or
  "Open to chatting?" - name what you want (15 minutes, a pointer to
  the right person, a quick opinion on X).
""".strip()


def _pick_flavor(contact: dict) -> str:
    """Route to 'standard' or 'active_hiring' per spec §6.3.

    active_hiring is reserved for non-demoted hiring_manager contacts
    with a detected hiring post. Recruiters always get 'standard'.
    """
    persona = contact.get("persona")
    if (
        persona == "hiring_manager"
        and bool(contact.get("active_hiring_signal"))
        and not contact.get("_demoted_from")
    ):
        return "active_hiring"
    return "standard"


_LAYER1_SYSTEM_PROMPT = """You are a signal-ranker for cold networking emails. Read a recipient's LinkedIn profile + posts + web research brief and output a RecipientInsightBundle (strict JSON matching the schema).

Ranking cascade — pick `best_signal` using strict priority (highest → lowest):
1. "hiring_post" — ONLY if active_hiring_signal is True AND persona is hiring_manager. Quote from the flagged post.
2. "post_insight" — a non-hiring post with substantive content (idea, claim, framing, decision, take).
3. "company_news" — a recent 2024-2026 company event from the research brief.
4. "recipient_detail" — a person-specific fact from the research brief (article, talk, project they led).
5. "about_claim" — a specific claim from the recipient's `about` (NOT the headline).
6. "experience_overlap" — a past role of theirs that overlaps with the JD.
7. "role_and_company" — LAST RESORT. Always available.

Rules:
- Never output best_signal="none". One of the 7 above is always picked.
- `best_signal_quote` MUST be a verbatim substring of the source, max 200 chars.
- `best_signal_source` encodes provenance: "post:<id>", "about", "headline", "web:recipient_detail", "web:company_news", "experience:<idx>", or "fallback".
- `current_focus`: max 25 words, what they care about now.
- `inferred_challenge`: max 20 words. "" if nothing clear.
- `topical_overlap_keywords`: 1-3 lowercase terms present in BOTH recipient content AND JD.
- `relevant_experience`: 0-2 entries from recipient.experience. `overlap_reason` max 15 words.
- `hiring_signal`: populate when the flag is set; extract `role_mentioned` from post title.
- `icebreaker_text`: write the finished 1-2 sentence opener using the selected best_signal_quote. This is the actual opener another model will read for experience matching. Keep it concrete, max 35 words.

Never fabricate. Never paraphrase in `best_signal_quote`."""


_LAYER1_MODEL = os.getenv("LAYER1_MODEL", "gpt-4.1")


def _supports_temperature(model: str) -> bool:
    # GPT-5 and o-series reasoning models reject non-default temperature.
    m = model.lower()
    return not (m.startswith("gpt-5") or m.startswith("o1") or m.startswith("o3"))


def _use_llm_experience_selector() -> bool:
    return os.getenv("USE_LLM_EXPERIENCE_SELECTOR", "true").strip().lower() not in ("0", "false", "no", "off")


def _call_layer1_llm(system_prompt: str, user_prompt: str) -> RecipientInsightBundle:
    """Thin wrapper so tests can monkeypatch."""
    kwargs = dict(
        model=_LAYER1_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format=RecipientInsightBundle,
    )
    if _supports_temperature(_LAYER1_MODEL):
        kwargs["temperature"] = 0.3
    response = client.beta.chat.completions.parse(**kwargs)
    return response.choices[0].message.parsed


_LAYER2_SYSTEM_PROMPTS = {
    "hiring_manager": {
        "standard": """You write cold networking emails from a candidate to a hiring manager at a target company. You are NOT writing a cover letter. One operator writing to another.

Hiring managers own the work, not the sourcing funnel. They respond to proof that the sender can do their work — not polished pitches. Treat them as a peer.

Output JSON with EXACTLY four slots:
- subject: 2-6 words. Specific. No hype/urgency words.
- icebreaker: 1-2 sentences, 20-35 words. MUST quote or closely paraphrase `bundle.best_signal_quote`. Anchor on the specific detail.
- proof_line: 1 sentence, 20-35 words. Paraphrase achievement_text into natural prose — do NOT wrap it in quotation marks or parentheses. Preserve all facts, numbers, and the company name. Tie it to one topical_overlap_keyword.
- ask: 1-2 sentences, 15-25 words. Ask for a short conversation on a topic from current_focus or inferred_challenge. NEVER "any roles that fit my background" or "be considered for the role". Offer an email-only alternative.

Constraints:
- If best_signal is "role_and_company" (fallback), lean on their company + role specifics — do not invent detail.
- Do not restate the JD. Do not mention or attach a resume.
- No "just reaching out" / "hope you don't mind" / "quick question" stock openers.""",

        "active_hiring": """You write cold networking emails from a candidate to a hiring manager who has publicly posted about hiring a specific role. The recipient has given you a legitimate signal to reference — use it.

Output JSON with EXACTLY four slots:
- subject: 2-6 words. MUST reference the role being hired (from bundle.hiring_signal.role_mentioned). Reframe as a question or pre-application note. Examples: "Founding SE — one question before applying", "Staff MLE role — quick context".
- icebreaker: 1-2 sentences, 20-35 words. Must OPEN with a reference to the hiring post (e.g. "Saw your post about hiring..."), quote or paraphrase a specific line from bundle.hiring_signal.post_title_excerpt or bundle.best_signal_quote, and tie it to sender experience.
- proof_line: 1 sentence, 20-35 words. Paraphrase achievement_text into natural prose — do NOT wrap it in quotation marks or parentheses. Preserve all facts, numbers, and the company name. The achievement should read as directly relevant to the role they posted about.
- ask: 1-2 sentences, 15-25 words. MUST include the phrase "before I apply cold" or a close variant. Offer email-only alternative.

Constraints:
- Slightly more direct than standard flavor. They know you saw the post.
- Do not say "I would love to apply" or "I'd be a great fit". Show don't tell.
- One proof point, one metric.""",
    },

    "recruiter": {
        "standard": """You write cold networking emails from a candidate to an in-house recruiter at a target company. Recruiters run the sourcing funnel; they care about whether a candidate is (a) worth the hiring manager's time, (b) responsive, (c) clearly aligned with a live role.

Output JSON with EXACTLY four slots:
- subject: 2-6 words. Specific to role family + company. No vague "Opportunity" or "Interested in roles".
- icebreaker: 1-2 sentences, 20-35 words. Reference something specific about their work or a recent company signal (bundle.best_signal_quote). Keep it brief — recruiters skim.
- proof_line: 1 sentence, 20-35 words. Paraphrase achievement_text into natural prose — do NOT wrap it in quotation marks or parentheses. Preserve all facts, numbers, and the company name. Map it to the JD's role_title and use one topical_overlap_keyword.
- ask: 1-2 sentences, 15-25 words. Ask whether the role family is open / growing / a fit. Asking "is this role still open?" is acceptable to a recruiter.

Constraints:
- More transactional voice than HM standard. Still concise.
- Do not try to bypass the recruiter (no "can you intro me to the HM?").
- Do not ask for resume review. Offer materials on request.""",
    },
}


_LAYER2_MODEL = os.getenv("LAYER2_MODEL", "gpt-5")


def _call_layer2_llm(system_prompt: str, user_prompt: str) -> EmailDraft:
    """Thin wrapper so tests can monkeypatch."""
    kwargs = dict(
        model=_LAYER2_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format=EmailDraft,
    )
    if _supports_temperature(_LAYER2_MODEL):
        kwargs["temperature"] = 0.6
    response = client.beta.chat.completions.parse(**kwargs)
    return response.choices[0].message.parsed


def _rewrite_layer2_proof_line_instruction(system_prompt: str) -> str:
    lines = []
    for line in system_prompt.splitlines():
        if "proof_line:" in line and "Paraphrase achievement_text" in line:
            lines.append("- proof_line: use the provided proof_line according to the verbatim contract below.")
        else:
            lines.append(line)
    return "\n".join(lines)


def _university_short(university: str) -> str:
    """Turn 'Boston College' -> 'BC'. Single-word universities stay intact."""
    if not university:
        return ""
    words = [w for w in university.split() if w and w[0].isupper()]
    if len(words) >= 2:
        return "".join(w[0] for w in words)
    return university


def _trim(text: str, max_chars: int) -> str:
    if not text:
        return ""
    text = text.strip()
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rstrip() + "…"


def _split_sentences(text: str) -> list:
    """Split on '.', '!', '?'; keep the terminator on each sentence."""
    import re as _re
    parts = _re.split(r'(?<=[.!?])\s+', text or "")
    return [p for p in parts if p]


class EmailGenerator:
    def __init__(self, user_profile_path: str = "user_profile.json"):
        with open(user_profile_path, 'r') as f:
            self.user_profile = json.load(f)

        try:
            with open(CAREER_LEDGER_PATH, 'r', encoding='utf-8') as f:
                self.career_ledger = yaml.safe_load(f)
        except Exception as e:
            print(f"Warning: Could not load career_ledger.yaml: {e}")
            self.career_ledger = {}

        self._ledger_index: _LedgerIndex | None = None

    # ─── Ledger index (lazy) ────────────────────────────────────────────────
    def _get_ledger_index(self) -> _LedgerIndex:
        if self._ledger_index is not None:
            return self._ledger_index

        reason = None
        payload = None
        if not os.path.exists(CAREER_LEDGER_INDEX_PATH):
            reason = f"sidecar not found at {CAREER_LEDGER_INDEX_PATH}"
        else:
            try:
                with open(CAREER_LEDGER_INDEX_PATH, "r", encoding="utf-8") as f:
                    payload = json.load(f)
            except Exception as e:
                reason = f"sidecar unreadable: {e}"

            if reason is None:
                import hashlib
                try:
                    with open(CAREER_LEDGER_PATH, "rb") as f:
                        ledger_hash = hashlib.sha256(f.read()).hexdigest()
                except Exception as e:
                    reason = f"ledger unreadable: {e}"
                    ledger_hash = None
            if reason is None:
                if payload.get("schema_version") != _INDEX_SCHEMA_VERSION:
                    reason = "schema version mismatch"
                elif payload.get("embedding_model") != _EMBEDDING_MODEL:
                    reason = f"model mismatch (expected {_EMBEDDING_MODEL}, got {payload.get('embedding_model')})"
                elif payload.get("embedding_dim") != _EMBEDDING_DIM:
                    reason = f"dim mismatch (expected {_EMBEDDING_DIM}, got {payload.get('embedding_dim')})"
                elif payload.get("ledger_sha256") != ledger_hash:
                    reason = "stale sidecar (ledger hash mismatch)"

        if reason is not None:
            raise RuntimeError(
                f"Ledger index stale or missing: {reason}. "
                f"Run: python scripts/build_ledger_index.py"
            )

        ids, companies, achs, kws, vecs = [], [], [], [], []
        for entry in payload["achievements"]:
            ids.append(entry["id"])
            companies.append(entry["company"])
            achs.append(entry)
            kws.append({k.lower() for k in entry.get("keywords_natural", [])})
            vecs.append(entry["embedding"])
        self._ledger_index = _LedgerIndex(
            ids=ids, companies=companies, achievements=achs,
            keywords=kws, vectors=vecs,
        )
        return self._ledger_index

    def _embed_text(self, text: str) -> list[float]:
        """Embed text using OpenAI's text-embedding-3-small model."""
        resp = client.embeddings.create(model=_EMBEDDING_MODEL, input=text)
        return list(resp.data[0].embedding)

    # ─── Achievement selection ──────────────────────────────────────────────

    def _jd_keyword_scores(self, jd_data: dict) -> dict[str, int]:
        """Score achievements by JD keyword intersection over loaded index.

        Returns a dict mapping achievement ID to intersection count.
        """
        jd_keywords = set()
        for field in ('core_skills', 'domain_keywords', 'niche_tech_stack'):
            for kw in jd_data.get(field, []) or []:
                jd_keywords.add(kw.lower().strip())
        for word in (jd_data.get('role_title', '') or '').lower().split():
            if word not in ('senior', 'junior', 'lead', 'the', 'a', 'an',
                            'of', 'at', 'for', 'and', 'in'):
                jd_keywords.add(word)

        idx = self._get_ledger_index()
        return {
            aid: len(jd_keywords & kws)
            for aid, kws in zip(idx.ids, idx.keywords)
        }

    def _scored_achievements(self, jd_data: dict, extra_keywords=None):
        jd_keywords = set()
        for field in ['core_skills', 'domain_keywords', 'niche_tech_stack']:
            for kw in jd_data.get(field, []):
                jd_keywords.add(kw.lower().strip())
        for word in jd_data.get('role_title', '').lower().split():
            if word not in ('senior', 'junior', 'lead', 'the', 'a', 'an', 'of', 'at', 'for', 'and', 'in'):
                jd_keywords.add(word)
        for kw in (extra_keywords or []):
            if kw:
                jd_keywords.add(kw.lower().strip())

        scored = []
        for role_entry in self.career_ledger.get('work_experience', []):
            for ach in role_entry.get('achievements', []):
                keywords = [kw.lower() for kw in ach.get('keywords_natural', [])]
                score = len(jd_keywords & set(keywords))
                if score > 0:
                    scored.append((score, role_entry.get('role', ''), role_entry.get('company', ''), ach))
        for proj in self.career_ledger.get('independent_projects', []):
            for ach in proj.get('achievements', []):
                keywords = [kw.lower() for kw in ach.get('keywords_natural', [])]
                score = len(jd_keywords & set(keywords))
                if score > 0:
                    scored.append((score, proj.get('project_name', ''), 'Independent', ach))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored

    def _format_proof_line(self, ach: dict, company: str) -> str:
        """Format a single achievement into a proof sentence.

        Takes the action text, extracts the first independent clause, and
        formats it as 'At {company}, I {sentence}'.
        """
        action = (ach.get('action') or '').strip()
        if not action:
            return ""

        # Take first independent clause (up to first period or semicolon)
        stop_idx = len(action)
        for sep in ('. ', '; '):
            idx = action.find(sep)
            if idx != -1 and idx < stop_idx:
                stop_idx = idx
        sentence = action[:stop_idx].rstrip('.; ').strip()

        # Drop leading "I " if present so we can prepend uniformly
        low = sentence.lower()
        if low.startswith('i '):
            sentence = sentence[2:]
        # Lowercase first letter so "At X, Led..." reads as "At X, I led..."
        if sentence and sentence[0].isupper():
            sentence = sentence[0].lower() + sentence[1:]

        return f"At {company}, I {sentence}"

    def _select_proof_point(self, jd_data: dict, extra_keywords=None) -> str:
        """Pick the best JD-matched achievement and format one proof sentence.

        Uses the achievement's action + metric; no LLM paraphrasing.
        """
        scored = self._scored_achievements(jd_data, extra_keywords=extra_keywords)
        if scored:
            _, _, company, ach = scored[0]
        else:
            # Fallback: first achievement in first role
            work = self.career_ledger.get('work_experience', [])
            if not work or not work[0].get('achievements'):
                return ""
            company = work[0].get('company', '')
            ach = work[0]['achievements'][0]

        return self._format_proof_line(ach, company)

    def _select_proof_point_semantic(self, jd_data: dict, bundle) -> str:
        """Blend semantic similarity (icebreaker ↔ achievement) with JD-keyword score.

        On empty passage or embedding error, falls through to _select_proof_point.
        """
        passage = " ".join(p for p in (
            getattr(bundle, "best_signal_quote", "") or "",
            getattr(bundle, "current_focus", "") or "",
            getattr(bundle, "inferred_challenge", "") or "",
        ) if p).strip()

        if not passage:
            return self._select_proof_point(jd_data)

        try:
            ice_vec = self._embed_text(passage)
        except (OSError, ValueError, TypeError, OpenAIError) as e:
            print(f"   [SemanticProof] embedding failed, falling back: {e}")
            return self._select_proof_point(jd_data)

        idx = self._get_ledger_index()
        sem_raw = {aid: max(0.0, _cosine_sim(ice_vec, vec))
                   for aid, vec in zip(idx.ids, idx.vectors)}
        sem_max = max(sem_raw.values(), default=0.0)
        sem_norm = {k: (v / sem_max if sem_max > 0 else 0.0)
                    for k, v in sem_raw.items()}

        jd_raw = self._jd_keyword_scores(jd_data)
        jd_max = max(jd_raw.values(), default=0)
        jd_norm = {k: (v / jd_max if jd_max > 0 else 0.0)
                   for k, v in jd_raw.items()}

        final = {aid: _ALPHA * sem_norm.get(aid, 0.0)
                      + _BETA * jd_norm.get(aid, 0.0)
                 for aid in idx.ids}
        if not final:
            return self._select_proof_point(jd_data)

        top_id = max(final, key=final.get)
        pos = idx.ids.index(top_id)
        ach = idx.achievements[pos]
        company = idx.companies[pos]

        # Lookup action from ledger by id (sidecar stores summary_text, not action).
        found = self._find_achievement_by_id(top_id)
        if found is not None:
            company, action = found
        else:
            print(f"[SemanticProof] id {top_id!r} missing from career_ledger; using sidecar fallback")
            action = {"action": ach.get("action") or ach.get("summary_text", "")}

        return self._format_proof_line(action, company)

    def _find_achievement_by_id(self, ach_id: str) -> tuple[str, dict] | None:
        for role in self.career_ledger.get("work_experience", []):
            for ach in role.get("achievements", []):
                if ach.get("id") == ach_id:
                    return role.get("company", ""), ach
        for proj in self.career_ledger.get("independent_projects", []):
            for ach in proj.get("achievements", []):
                if ach.get("id") == ach_id:
                    return proj.get("project_name", proj.get("name", proj.get("company", ""))), ach
        return None

    # ─── Layer 1 (two-layer path) ───────────────────────────────────────────
    def summarize_recipient(self, contact: dict, jd_data: dict, research_brief: dict) -> RecipientInsightBundle:
        """Emit a RecipientInsightBundle for a contact.

        Retries once on LLM/parse failure. On second failure, returns a
        deterministic fallback bundle so the pipeline never drops the contact.
        """
        user_prompt = self._build_layer1_user_prompt(contact, jd_data, research_brief)

        for attempt in (1, 2):
            try:
                bundle = _call_layer1_llm(_LAYER1_SYSTEM_PROMPT, user_prompt)
                if not (bundle.icebreaker_text or "").strip():
                    bundle.icebreaker_text = self._fallback_icebreaker_text(bundle)
                return bundle
            except Exception as e:
                if attempt == 2:
                    print(f"   [Layer1] giving up after retry: {e}")
                    break
                print(f"   [Layer1] retry after: {e}")

        return self._fallback_bundle(contact)

    def _build_layer1_user_prompt(self, contact: dict, jd_data: dict, research_brief: dict) -> str:
        lines = [
            f"Recipient: {contact.get('first_name','')} {contact.get('last_name','')}".rstrip(),
            f"Current title: {contact.get('enriched_title') or contact.get('current_title','')}",
            f"Current company: {contact.get('enriched_company') or contact.get('current_company','')}",
            f"Headline: {contact.get('headline','')}",
            "",
            "About:",
            contact.get("about") or "(none)",
            "",
            "Experience (up to 3 most recent):",
        ]
        for i, e in enumerate((contact.get("experience") or [])[:3]):
            lines.append(f"  [{i}] {e.get('title','')} at {e.get('company','')} — {e.get('duration','')}")
            if e.get("description"):
                lines.append(f"      {e['description'][:200]}")
        lines += [
            "",
            "Recent posts (title | ts_iso | interaction):",
        ]
        for p in contact.get("post_items") or []:
            lines.append(f"  - id={p.get('id','')}  ts={p.get('ts_iso','')}  interaction={p.get('interaction','')}")
            lines.append(f"    {(p.get('title') or '')[:400]}")
        lines += [
            "",
            f"Web research — recipient_detail: {research_brief.get('recipient_detail','') or '(none)'}",
            f"Web research — company_news: {research_brief.get('company_news','') or '(none)'}",
            "",
            f"Target role (JD): {jd_data.get('role_title','')}",
            f"Strategic goal: {jd_data.get('strategic_goal','')}",
            f"Core skills: {', '.join(jd_data.get('core_skills') or [])}",
            f"Domain keywords: {', '.join(jd_data.get('domain_keywords') or [])}",
            f"Team keyword: {jd_data.get('team_keyword','')}",
            "",
            f"active_hiring_signal: {bool(contact.get('active_hiring_signal'))}",
            f"hiring_signal_post: {json.dumps(contact.get('hiring_signal_post') or {}, ensure_ascii=False)}",
            f"Persona: {contact.get('persona','')}",
            "Return `icebreaker_text` as finished opener prose, not notes.",
        ]
        return "\n".join(lines)

    def _fallback_icebreaker_text(self, bundle: RecipientInsightBundle) -> str:
        quote = " ".join((bundle.best_signal_quote or "").split())
        focus = " ".join((bundle.current_focus or "").split())
        if quote:
            return f"Saw your point on {quote}. That maps to the role."
        if focus:
            return f"I noticed your focus on {focus}. That maps to the role."
        return "I saw your work and thought it maps to the role."

    def _fallback_bundle(self, contact: dict) -> RecipientInsightBundle:
        title = contact.get("enriched_title") or contact.get("current_title") or "a role"
        company = contact.get("enriched_company") or contact.get("current_company") or "their company"
        focus = contact.get("headline") or f"{title} at {company}"

        hiring_signal = None
        hp = contact.get("hiring_signal_post") or {}
        if contact.get("active_hiring_signal") and hp:
            hiring_signal = HiringSignal(
                role_mentioned="",
                post_title_excerpt=(hp.get("post_title_excerpt") or "")[:200],
                post_id=hp.get("post_id") or "",
                post_ts_iso=hp.get("post_ts_iso") or "",
            )

        return RecipientInsightBundle(
            best_signal="role_and_company",
            best_signal_quote=f"works as {title} at {company}"[:200],
            best_signal_source="fallback",
            current_focus=" ".join(focus.split()[:25]),
            inferred_challenge="",
            topical_overlap_keywords=[],
            relevant_experience=[],
            hiring_signal=hiring_signal,
            icebreaker_text=f"I saw your work as {title} at {company}.",
        )

    # ─── Layer 2 (two-layer path) ───────────────────────────────────────────
    def compose_email(
        self,
        *,
        bundle: RecipientInsightBundle,
        persona: str,
        flavor: str,
        jd_data: dict,
        achievement_text: str,
        recipient: dict,
        proof_source: str = "fallback",
    ) -> EmailDraft:
        """Produce a 4-slot EmailDraft. Retries once on LLM failure, then
        falls back to a deterministic slot set so the pipeline never drops
        the contact."""
        system_prompt = self._build_layer2_system_prompt(persona, flavor, proof_source)
        user_prompt = self._build_layer2_user_prompt(
            bundle,
            persona,
            flavor,
            jd_data,
            achievement_text,
            recipient,
            proof_source=proof_source,
        )

        for attempt in (1, 2):
            try:
                return _call_layer2_llm(system_prompt, user_prompt)
            except Exception as e:
                if attempt == 2:
                    print(f"   [Layer2] giving up after retry: {e}")
                    break
                print(f"   [Layer2] retry after: {e}")

        return self._fallback_draft(bundle, flavor, achievement_text)

    def _build_layer2_system_prompt(self, persona: str, flavor: str, proof_source: str) -> str:
        base_prompt = _LAYER2_SYSTEM_PROMPTS[persona][flavor].strip()
        if proof_source == "llm":
            base_prompt = _rewrite_layer2_proof_line_instruction(base_prompt)
            return (
                base_prompt
                + "\n\n"
                + _PROOF_LINE_VERBATIM_CONTRACT
                + "\n\n"
                + _VOICE_RULES
            )
        return base_prompt + "\n\n" + _VOICE_RULES

    def _build_layer2_user_prompt(
        self,
        bundle: RecipientInsightBundle,
        persona: str,
        flavor: str,
        jd_data: dict,
        achievement_text: str,
        recipient: dict,
        proof_source: str = "fallback",
    ) -> str:
        label = (
            "Curated proof_line to place verbatim:"
            if proof_source == "llm"
            else "Achievement to reference verbatim in proof_line:"
        )
        return "\n".join([
            f"Persona: {persona}",
            f"Flavor: {flavor}",
            f"Recipient first name: {recipient.get('first_name','')}",
            f"Target company: {recipient.get('enriched_company','')}",
            "",
            "Bundle (Layer 1 output):",
            bundle.model_dump_json(indent=2),
            "",
            f"JD role title: {jd_data.get('role_title','')}",
            f"JD strategic goal: {jd_data.get('strategic_goal','')}",
            "",
            label,
            achievement_text,
        ])

    def _fallback_draft(self, bundle: RecipientInsightBundle, flavor: str, achievement_text: str) -> EmailDraft:
        quote = bundle.best_signal_quote[:120]
        subject_words = " ".join(quote.split()[:4]) or "quick question"
        ask = (
            "Before I apply cold, would 15 minutes be useful? Happy to keep it to email."
            if flavor == "active_hiring"
            else "Would 15 minutes on this be useful? Happy to come with notes, not a pitch."
        )
        return EmailDraft(
            subject=subject_words[:60],
            icebreaker=f'Saw "{quote}" — resonated with what I\'ve been working on.',
            proof_line=achievement_text or "At a recent role I shipped work directly relevant here.",
            ask=ask,
        )

    def _render_email_from_slots(self, draft: EmailDraft, recipient: dict) -> dict:
        """Stitch {greeting, slots, signature}. No persona branching — all
        per-persona variance lives in the Layer 2 prompts."""
        user_name = self.user_profile.get('name', '')
        linkedin = self.user_profile.get('linkedin_url', '')

        first_name = recipient.get('first_name', 'There') or 'There'
        if first_name.lower() in _INVALID_FIRST_NAMES:
            first_name = 'There'

        signature = f"Best,\n{user_name}\n{linkedin}".rstrip()

        body = (
            f"Hi {first_name},\n\n"
            f"{draft.icebreaker}\n\n"
            f"{draft.proof_line}\n\n"
            f"{draft.ask}\n\n"
            f"{signature}"
        )
        return {"subject": draft.subject, "body": body}

    def _enforce_slot_lengths(self, draft: EmailDraft, preserve_proof_line: bool = False) -> EmailDraft:
        """Target 75-150 words for ice + proof + ask. Trim proof_line to 25
        words first; if still over, trim icebreaker to 20. Never trim ask."""
        total = lambda d: len(d.icebreaker.split()) + len(d.proof_line.split()) + len(d.ask.split())
        ceiling = 150 - 2  # subtract "Hi {first},"

        if total(draft) <= ceiling:
            if total(draft) < 70:
                print(f"   [Layer2 QC] warning: weak_signal_email (body {total(draft)} words)")
            return draft

        def _trim_words(text: str, max_words: int) -> str:
            words = text.split()
            if len(words) <= max_words:
                return text
            cut = " ".join(words[:max_words]).rstrip(",;:")
            if not cut.endswith("."):
                cut += "."
            return cut

        if preserve_proof_line:
            draft = draft.model_copy(update={"icebreaker": _trim_words(draft.icebreaker, 20)})
            return draft

        draft = draft.model_copy(update={"proof_line": _trim_words(draft.proof_line, 25)})
        if total(draft) <= ceiling:
            return draft

        draft = draft.model_copy(update={"icebreaker": _trim_words(draft.icebreaker, 20)})
        return draft

    _ALL_BANNED_PHRASES = [p.lower() for p in BANNED_PHRASES] + [p.lower() for p in _TWO_LAYER_BANNED_PHRASES]

    def _scan_banned_phrases(self, draft: EmailDraft, preserve_proof_line: bool = False) -> EmailDraft:
        """Split each slot into sentences; drop any sentence containing a
        banned phrase. If a slot ends up empty, substitute a minimal fallback."""
        def _clean_slot(text: str, fallback: str) -> str:
            sentences = [s.strip() for s in _split_sentences(text) if s.strip()]
            kept = []
            for s in sentences:
                low = s.lower()
                if any(p in low for p in self._ALL_BANNED_PHRASES):
                    continue
                kept.append(s)
            out = " ".join(kept).strip()
            return out if out else fallback

        update = {
            "subject": _clean_slot(draft.subject, draft.subject or "quick note"),
            "icebreaker": _clean_slot(draft.icebreaker, "I caught something in your recent activity — resonated."),
            "ask": _clean_slot(draft.ask, "Would 15 minutes on this be useful?"),
        }
        if preserve_proof_line:
            update["proof_line"] = draft.proof_line
        else:
            update["proof_line"] = _clean_slot(draft.proof_line, draft.proof_line or "I've shipped directly relevant work recently.")
        return draft.model_copy(update=update)

    # ─── Icebreaker LLM call ────────────────────────────────────────────────
    def _build_recipient_context(self, recipient: dict, research_brief: dict) -> str:
        research_brief = research_brief or {}
        lines = [
            f"  Name: {recipient.get('first_name', '')} {recipient.get('last_name', '')}".rstrip(),
            f"  Title: {recipient.get('title', '')}",
            f"  Company: {recipient.get('company', '')}",
        ]
        headline = _trim(recipient.get('headline') or '', 200)
        about = _trim(recipient.get('about') or '', 200)
        recent = _trim(recipient.get('recent_activity') or '', 200)
        career = _trim(recipient.get('experience_summary') or '', 300)
        schools = recipient.get('schools') or []
        city = recipient.get('city') or ''
        recipient_detail = _trim((research_brief.get('recipient_detail') or ''), 300)
        company_news = _trim((research_brief.get('company_news') or ''), 300)

        if headline:
            lines.append(f"  Headline: {headline}")
        if about:
            lines.append(f"  About: {about}")
        if recent:
            lines.append(f"  Recent Activity: {recent}")
        if career:
            lines.append(f"  Career: {career}")
        if schools:
            lines.append(f"  Schools: {', '.join(schools)}")
        if city:
            lines.append(f"  Location: {city}")
        if recipient_detail:
            lines.append(f"  Web Research: {recipient_detail}")
        if company_news:
            lines.append(f"  Company News: {company_news}")
        return "\n".join(lines)

    def _build_icebreaker_prompt(self, persona: str, recipient: dict, jd_data: dict, research_brief: dict) -> str:
        recipient_block = self._build_recipient_context(recipient, research_brief)
        priority = _SOURCE_PRIORITY.get(persona, _SOURCE_PRIORITY['senior_ic'])
        university = self.user_profile.get('education', {}).get('university', '')
        role_title = jd_data.get('role_title', '')
        strategic_goal = jd_data.get('strategic_goal', '')

        return f"""You generate personalized icebreakers for cold networking emails. You do NOT write the full email — only the opener and template fills.

RULES:
- icebreaker: 1-2 sentences, 15-30 words. MUST be declarative statements, NEVER a question. The question goes in curiosity_question (if applicable), not here.
- Write in a Spartan, conversational tone. No corporate filler. No "I hope this finds you well."
- Shorten company names naturally (drop "Inc.", "Technologies", "Corporation", "Group").
- role_short = casual reference to the role the SENDER is applying for (see "Role Applied For" below), e.g. "the analyst role". NOT the recipient's title.
- subject_hook must pass this test: "Would someone on their team say this to them?"
  BAD: "Enhancing Client Onboarding" / "Insights on GRC Implementation"
  GOOD: "quick question about the implementation team" / "risk management work"
- subject_hook MUST NOT start with the word "your" — the email template prepends "your" where appropriate.
- For Recruiter/HM: fill their_challenge with a one-phrase problem from the JD context. Leave curiosity_question empty ("").
- For Peer/Senior/Alumni: fill curiosity_question with one genuine open-ended question about their experience. Leave their_challenge empty ("").
- curiosity_question must be DIFFERENT from anything asked or implied in the icebreaker (the icebreaker is a statement, the curiosity_question is the ask).
- curiosity_question should NOT ask about the company generally — ask about THEIR specific experience, a decision they made, or something from their About/activity.
- Never fabricate details. If no specific intel is available, write a role-anchored icebreaker referencing their title and team.

SOURCE PRIORITY for icebreaker content ({persona}):
{priority}

RECIPIENT CONTEXT:
{recipient_block}

SENDER CONTEXT:
  University: {university}
  Role Applied For: {role_title}
  Strategic Goal of Role: {strategic_goal}

PERSONA: {persona}
"""

    def generate_icebreaker(self, persona: str, recipient: dict, jd_data: dict, research_brief: dict = None) -> IcebreakerOutput:
        prompt = self._build_icebreaker_prompt(persona, recipient, jd_data, research_brief or {})
        response = client.beta.chat.completions.parse(
            model="gpt-4o",
            messages=[
                {"role": "system", "content": "You produce short, human-sounding icebreakers and template fills for cold networking emails. You never write full emails. Output strictly matches the schema."},
                {"role": "user", "content": prompt},
            ],
            response_format=IcebreakerOutput,
            temperature=0.6,
        )
        result = response.choices[0].message.parsed

        # Banned-phrase scan on the icebreaker
        low = result.icebreaker.lower()
        for phrase in BANNED_PHRASES:
            if phrase.lower() in low:
                print(f"   [Email QC] WARNING: Banned phrase in icebreaker: \"{phrase}\"")

        # Empty-field fallback
        if not result.subject_hook.strip():
            fallback = f"{result.role_short or 'the role'} at {result.company_short or recipient.get('company', '')}"
            result = result.model_copy(update={"subject_hook": fallback.strip()})
        return result

    # ─── Template assembly ──────────────────────────────────────────────────
    def _assemble_email(self, persona: str, ice: IcebreakerOutput, proof_point: str, recipient: dict) -> dict:
        user_name = self.user_profile.get('name', '')
        first_name_sender = user_name.split()[0] if user_name else ''
        university = self.user_profile.get('education', {}).get('university', '')
        university_short = _university_short(university)
        linkedin = self.user_profile.get('linkedin_url', '')
        email = self.user_profile.get('email', '')
        phone = self.user_profile.get('phone', '')

        first_name = recipient.get('first_name', 'There')
        if first_name.lower() in _INVALID_FIRST_NAMES:
            first_name = 'There'

        if persona == "recruiter":
            subject = f"{ice.role_short} — {ice.subject_hook}"
            body = (
                f"Hi {first_name},\n\n"
                f"{ice.icebreaker}\n\n"
                f"{proof_point}\n\n"
                f"Would a quick 10-minute call make sense to check fit? "
                f"If I'm reaching out to the wrong person, happy to be pointed in the right direction.\n\n"
                f"Best,\n{user_name}\n{email}\n{phone}\n{linkedin}"
            )
        elif persona == "hiring_manager":
            subject = f"{ice.subject_hook} — quick question"
            challenge = ice.their_challenge or "this area"
            body = (
                f"Hi {first_name},\n\n"
                f"{ice.icebreaker}\n\n"
                f"{proof_point}\n\n"
                f"Would you mind if I shared a quick note on how I'd approach {challenge}? "
                f"Happy to keep it to email, or 15 min if easier.\n\n"
                f"If I'm reaching out to the wrong person, could you point me to who owns this area?\n\n"
                f"Best,\n{user_name}\n{linkedin}"
            )
        elif persona == "bridge_contact":
            subject = ice.subject_hook
            body = (
                f"Hi {first_name},\n\n"
                f"{ice.icebreaker}\n\n"
                f"{ice.curiosity_question}\n\n"
                f"Could I send you a couple questions over email? No pressure at all.\n\n"
                f"{first_name_sender}\n{linkedin}"
            )
        elif persona == "senior_ic":
            hook = ice.subject_hook
            if hook.lower().startswith("your "):
                hook = hook[5:]
            subject = f"your {hook} — quick question"
            body = (
                f"Hi {first_name},\n\n"
                f"{ice.icebreaker}\n\n"
                f"{ice.curiosity_question}\n\n"
                f"Would you have 10 minutes to share your perspective? "
                f"Totally happy to keep it to email if that's easier.\n\n"
                f"{first_name_sender}\n{linkedin}"
            )
        elif persona == "bc_alumni":
            uni_tag = university_short or university or "alum"
            subject = f"{uni_tag} alum — {ice.subject_hook}"
            body = (
                f"Hi {first_name},\n\n"
                f"{ice.icebreaker}\n\n"
                f"{ice.curiosity_question}\n\n"
                f"Would you have 15 minutes for a quick call? "
                f"Completely flexible on timing — even a quick reply over email would be great.\n\n"
                f"{first_name_sender}\n{linkedin}"
            )
        else:
            subject = ice.subject_hook or "quick question"
            body = (
                f"Hi {first_name},\n\n{ice.icebreaker}\n\n"
                f"Would you have 10 minutes to share your perspective?\n\n"
                f"{first_name_sender}\n{linkedin}"
            )

        body = self._enforce_length(persona, body, proof_point, ice)
        return {"subject": subject, "body": body}

    def _enforce_length(self, persona: str, body: str, proof_point: str, ice: IcebreakerOutput) -> str:
        """If the assembled body exceeds persona budget, trim proof point first, then icebreaker."""
        budget = _PERSONA_WORD_BUDGET.get(persona)
        if not budget:
            return body
        _, max_words = budget
        word_count = len(body.split())
        if word_count <= max_words + 15:  # tolerance
            return body

        # Try removing proof point if present
        if proof_point and proof_point in body:
            trimmed = body.replace(f"{proof_point}\n\n", "").replace(proof_point, "")
            if len(trimmed.split()) <= max_words + 15:
                return trimmed
            body = trimmed

        # Try trimming icebreaker to first sentence
        if ice.icebreaker and ice.icebreaker in body:
            first_sent = ice.icebreaker.split('. ')[0].rstrip('.') + '.'
            body = body.replace(ice.icebreaker, first_sent, 1)
        return body

    # ─── Orchestrator ───────────────────────────────────────────────────────
    # ─── Two-layer orchestrator ─────────────────────────────────────────────
    def _generate_email_two_layer(self, persona: str, jd_data: dict, recipient: dict,
                                  research_brief: dict = None) -> dict:
        bundle = self.summarize_recipient(recipient, jd_data, research_brief or {})
        flavor = _pick_flavor(recipient)
        if _use_llm_experience_selector():
            try:
                selection = select_experience(
                    icebreaker_text=bundle.icebreaker_text,
                    recipient_ctx={
                        "recipient_role": recipient.get("enriched_title") or recipient.get("current_title", ""),
                        "jd_title": jd_data.get("role_title", ""),
                    },
                    fallback_fn=lambda: self._select_proof_point_semantic(jd_data, bundle),
                )
                achievement = selection["proof_line"]
                proof_source = selection["source"]
            except Exception as e:
                print(f"   [ExperienceSelector] unexpected failure, semantic fallback: {e}")
                achievement = self._select_proof_point_semantic(jd_data, bundle)
                proof_source = "fallback"
        else:
            achievement = self._select_proof_point_semantic(jd_data, bundle)
            proof_source = "fallback"
        draft = self.compose_email(
            bundle=bundle,
            persona=persona,
            flavor=flavor,
            jd_data=jd_data,
            achievement_text=achievement or "",
            recipient=recipient,
            proof_source=proof_source,
        )
        preserve_proof_line = proof_source == "llm"
        if preserve_proof_line and achievement:
            draft = draft.model_copy(update={"proof_line": achievement})
        draft = self._enforce_slot_lengths(draft, preserve_proof_line=preserve_proof_line)
        draft = self._scan_banned_phrases(draft, preserve_proof_line=preserve_proof_line)
        return self._render_email_from_slots(draft, recipient)

    def generate_email(self, persona: str, jd_data: dict, recipient: dict, research_brief: dict = None) -> dict:
        if persona in ("hiring_manager", "recruiter"):
            return self._generate_email_two_layer(persona, jd_data, recipient, research_brief)

        # Legacy single-layer path for senior_ic / bridge_contact / bc_alumni.
        ice = self.generate_icebreaker(persona, recipient, jd_data, research_brief)
        proof_point = ""
        return self._assemble_email(persona, ice, proof_point, recipient)


if __name__ == "__main__":
    print("Testing Hybrid Email Generation — 5 Persona Strategies\n")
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
    base_recipient = {"company": "Instacart", "city": "San Francisco"}
    test_research = {
        "recipient_detail": "",
        "company_news": "Instacart went public in September 2023 and is expanding its advertising platform.",
        "team_context": "",
    }

    personas = [
        ("recruiter", {**base_recipient, "first_name": "Sarah", "last_name": "Chen", "name": "Sarah Chen", "title": "Technical Recruiter",
                       "headline": "Technical Recruiter @ Instacart | Hiring Data & Finance Talent"}),
        ("hiring_manager", {**base_recipient, "first_name": "Jane", "last_name": "Park", "name": "Jane Park", "title": "Director of Finance",
                            "recent_activity": "Reposted: 'We're building out our ads analytics team — come help us make sense of marketplace economics.'"}),
        ("bridge_contact", {**base_recipient, "first_name": "Mike", "last_name": "Rivera", "name": "Mike Rivera", "title": "Senior Analyst",
                            "about": "Revenue ops analyst focused on marketplace unit economics and monetization levers. Previously at McKinsey.",
                            "experience_summary": "3 years in revenue ops, transitioned from consulting"}),
        ("senior_ic", {**base_recipient, "first_name": "David", "last_name": "Nguyen", "name": "David Nguyen", "title": "VP of Finance",
                       "recent_activity": "Shared a post on the shift from ad-spend optimization to unified marketplace economics.",
                       "experience_summary": "Led finance transformation at two Series D companies"}),
        ("bc_alumni", {**base_recipient, "first_name": "Elena", "last_name": "Ross", "name": "Elena Ross", "title": "Senior Financial Analyst",
                       "schools": ["Boston College", "NYU"],
                       "about": "BC Carroll grad working on marketplace analytics. Love turning messy data into clean decisions."}),
    ]

    for persona, recipient in personas:
        try:
            email = gen.generate_email(persona, test_jd_data, recipient, research_brief=test_research)
            print(f"\n{'='*60}")
            print(f"--- {persona.upper()} ---")
            print(f"Subject: {email['subject']}\n\n{email['body']}")
        except Exception as e:
            print(f"\n[ERROR in {persona}] {e}")
