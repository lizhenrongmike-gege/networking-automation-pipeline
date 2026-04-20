import os
import time
from dotenv import load_dotenv
from openpyxl import load_workbook
from openai import OpenAI
import re
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor
from jd_parser import parse_job_description
from discovery_api import ContactDiscoverer, _thread_ctx
from email_generator import EmailGenerator
from gmail_scheduler import DraftScheduler
from enrichment_router import EnrichmentRouter
from pre_email_research import PreEmailResearcher
from route_config import is_route_enabled, print_startup_summary


def _company_matches(enriched_company: str, target_company: str, company_url: str = "") -> bool:
    """Fuzzy company name matching that handles rebrandings and suffixes.

    Examples that should match:
      'Abnormal AI' vs 'Abnormal Security' (same company, rebranded)
      'Podium' vs 'Podium'
    Examples that should NOT match:
      'Prophet Security' vs 'Abnormal Security'
      'Google' vs 'Abnormal Security'
    """
    a = enriched_company.lower().strip()
    b = target_company.lower().strip()

    # Direct substring match (covers most cases)
    if a in b or b in a:
        return True

    # Strip common company suffixes and compare core names
    suffixes = {'inc', 'llc', 'ltd', 'co', 'corp', 'corporation', 'group',
                'ai', 'io', 'security', 'technologies', 'technology', 'tech',
                'software', 'labs', 'health', 'systems', 'solutions',
                'analytics', 'data', 'digital', 'platform', 'networks'}
    def _core(name: str) -> set:
        words = set(name.replace(',', '').replace('.', '').split())
        return words - suffixes

    core_a = _core(a)
    core_b = _core(b)
    if core_a and core_b and core_a & core_b:
        return True

    # Check against the LinkedIn slug (e.g., 'abnormal-ai' contains 'abnormal')
    if company_url:
        slug = company_url.lower().replace('-', ' ')
        slug_core = _core(slug)
        if core_a and slug_core and core_a & slug_core:
            return True

    return False

load_dotenv()

# ATS/job-board domains where the company slug lives in the URL path
_ATS_DOMAINS = {
    'jobs.ashbyhq.com', 'jobs.lever.co', 'boards.greenhouse.io',
    'job-boards.greenhouse.io', 'job-boards.eu.greenhouse.io',
    'apply.workable.com', 'careers.smartrecruiters.com',
    'jobs.smartrecruiters.com', 'jobs.jobvite.com',
    'jobs.workable.com', 'jobs.dayforcehcm.com',
}

# Path segments to skip when extracting company slug from ATS URLs
_ATS_SKIP_SEGMENTS = {'view', 'en-us', 'en', 'jobs', 'apply', 'candidateportal', 'external'}

# ATS/HR platform base domains — if the URL's root domain is one of these,
# the subdomain prefix (e.g. "akiva-technologies-llc") is the company slug
_ATS_BASE_DOMAINS = {
    'careerplug.com', 'myworkdayjobs.com', 'dayforcehcm.com',
    'adp.com', 'icims.com', 'ultipro.com', 'paylocity.com',
    'paycomonline.net', 'bamboohr.com', 'breezy.hr',
}

# Known bad Column A values — generic ATS/platform words, not real companies
_BAD_COLUMN_A = {
    'careers', 'jobs', 'career', 'job', 'workforcenow', 'careerplug',
    'hiring', 'apply', 'recruit', 'employment', 'opportunities',
}

def _extract_root_domain(domain: str) -> str:
    """Get the root domain (last two parts): 'akiva.careerplug.com' → 'careerplug.com'"""
    parts = domain.split('.')
    if len(parts) >= 2:
        return '.'.join(parts[-2:])
    return domain

def clean_company_url(url: str) -> str:
    if not url: return ""
    url = url.lower().strip()
    match = re.search(r'linkedin\.com/company/([^/]+)', url)
    if match: return match.group(1)
    if not url.startswith('http'): url = 'https://' + url
    parsed = urlparse(url)
    domain = parsed.netloc
    if domain.startswith('www.'): domain = domain[4:]

    # ATS detection: extract company slug from path instead of returning ATS domain
    if domain in _ATS_DOMAINS:
        path_parts = [p for p in parsed.path.strip('/').split('/') if p]
        # Skip generic path segments to find the company slug
        for part in path_parts:
            if part.lower() not in _ATS_SKIP_SEGMENTS and not re.fullmatch(r'[a-z0-9]{16,}', part.lower()) and '-' not in part:
                return part  # e.g., jobs.dayforcehcm.com/en-US/devry/... → devry
        # No usable slug found (e.g., jobs.workable.com/view/<hash>)
        return ""

    # ATS base domain detection: subdomain is the company slug
    # e.g., akiva-technologies-llc.careerplug.com → akiva-technologies-llc
    root = _extract_root_domain(domain)
    if root in _ATS_BASE_DOMAINS:
        prefix = domain[: -(len(root) + 1)]  # strip ".careerplug.com"
        if prefix and prefix not in ('www', 'jobs', 'careers', 'workforcenow'):
            return prefix
        # workforcenow.adp.com — prefix is generic, can't extract company
        return ""

    # Career subdomain pattern: careers.adyen.com → adyen.com
    first_label = domain.split('.')[0]
    if first_label in ('careers', 'career', 'jobs', 'job', 'apply', 'hiring', 'recruit'):
        stripped = domain[len(first_label) + 1:]  # remove "careers." prefix
        if stripped.count('.') >= 1:  # must still be a valid domain
            return stripped

    return domain

def _extract_company_domain(company_url: str) -> str:
    if not company_url:
        return ""
    match = re.search(r'linkedin\.com/company/([^/]+)', company_url)
    return match.group(1).rstrip('/') if match else ""

def _detect_small_company(company: str, jd_text: str) -> bool:
    """Use LLM to predict if a company is small/startup (→ prefer LinkedIn search) or large/well-known (→ Google is fine).
    Returns True if the company is likely small/startup, False otherwise."""
    client = OpenAI()
    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            temperature=0,
            max_tokens=10,
            messages=[{
                "role": "system",
                "content": "You are a company classifier. Given a company name and job description snippet, determine if this is a SMALL company (startup, <50 employees, niche/unknown firm) or a LARGE company (well-known brand, Fortune 500, 100+ employees). Reply with exactly one word: SMALL or LARGE."
            }, {
                "role": "user",
                "content": f"Company: {company}\nJob Description (first 300 chars): {jd_text[:300]}"
            }]
        )
        answer = (response.choices[0].message.content or "").strip().upper()
        is_small = "SMALL" in answer
        print(f"   [LLM Router] Company '{company}' classified as: {'SMALL -> prefer LinkedIn' if is_small else 'LARGE -> prefer Google/Tavily'}")
        return is_small
    except Exception as e:
        print(f"   [LLM Router] Detection failed ({e}), defaulting to Tavily-first.")
        return False

PER_PERSONA_TARGET = 6
MAX_BACKFILL_ROUNDS = 2


def _discover_with_tag(tag, fn, *args, **kwargs):
    """Set thread-local persona tag before calling discovery."""
    _thread_ctx.persona_tag = tag
    try:
        return fn(*args, **kwargs)
    finally:
        _thread_ctx.persona_tag = ''


def _apply_enrichment_filter(contacts, company, company_url):
    """Respect _filtered_out set by the enrichment gates."""
    for t in contacts:
        if t.get("_filtered_out"):
            reason = t.get("_filter_reason") or "gate_rejected"
            print(f"   [Enrichment Filter] {t.get('name')} removed: {reason}")
    return contacts


def process_batch(xlsx_filepath: str):
    print(f"--- Starting Batch Networking Workflow for '{xlsx_filepath}' ---")
    print_startup_summary()
    discoverer = ContactDiscoverer()
    enricher = EnrichmentRouter()
    email_gen = EmailGenerator()
    if os.getenv("FILL_RATE_TEST"):
        class _NoOpScheduler:
            def create_draft(self, *a, **kw):
                print("   [FILL_RATE_TEST] skipping Gmail draft creation.")
                return None
        scheduler = _NoOpScheduler()
    else:
        scheduler = DraftScheduler()
    researcher = PreEmailResearcher()
    _target_company = os.getenv("FILL_RATE_COMPANY")
    
    # Ensure drafts directory exists to avoid cluttering the workspace
    os.makedirs("drafts", exist_ok=True)
    
    if os.getenv("APOLLO_API_KEY") is None:
        print("NOTE: APOLLO_API_KEY not found in .env. Using mock data for testing.")
        
    total_generated = 0
    try:
        wb = load_workbook(xlsx_filepath)
        ws = wb.active
        
        for row in ws.iter_rows(min_row=2, values_only=True):  # skip header row
            company = str(row[0] or '').strip()
            jd_text = str(row[1] or '').strip()
            raw_url = str(row[2] or '').strip() if len(row) > 2 else ""
            company_url = clean_company_url(raw_url)
            
            if not jd_text or not company:
                continue
            if _target_company and _target_company.lower() not in company.lower():
                print(f"   [FILL_RATE_TEST] skipping {company} (want {_target_company}).")
                continue
            
            print(f"\n=========================================")
            print(f"Processing Job for: {company}")
            if company_url: print(f"Target Domain/Slug: {company_url}")
            print(f"=========================================")
            
            print("\n[1/4] Parsing Job Description...")
            try:
                jd_data = parse_job_description(jd_text)
                # Smart company name resolution: only trust Column A if it's plausible
                llm_company = jd_data.company_name
                col_a_lower = company.lower().strip()
                _bad_llm = not llm_company or llm_company.lower() in ('not specified', 'unknown', 'n/a', '')

                use_col_a = True  # default: trust Column A
                if col_a_lower in _BAD_COLUMN_A or col_a_lower in _ATS_BASE_DOMAINS:
                    use_col_a = False
                    print(f"   [Company Fix] Column A '{company}' is a platform name.")
                elif llm_company and llm_company.lower() != col_a_lower and col_a_lower not in jd_text.lower():
                    use_col_a = False
                    print(f"   [Company Fix] Column A '{company}' not found in JD text.")

                if use_col_a:
                    jd_data.company_name = company
                elif not _bad_llm:
                    print(f"   [Company Fix] Using LLM-extracted: '{llm_company}'")
                    jd_data.company_name = llm_company
                    company = llm_company
                else:
                    # Both Column A and LLM failed — try to derive from URL
                    url_slug = company_url.split('.')[0] if company_url else ''
                    # Clean slug: "akiva-technologies-llc" → "Akiva Technologies Llc"
                    url_company = url_slug.replace('-', ' ').replace('_', ' ').title() if url_slug else ''
                    if url_company and url_company.lower() not in _BAD_COLUMN_A:
                        print(f"   [Company Fix] LLM returned '{llm_company}'. Deriving from URL: '{url_company}'")
                        jd_data.company_name = url_company
                        company = url_company
                    else:
                        # Last resort: keep Column A
                        print(f"   [Company Fix] WARNING: Could not determine company. Keeping Column A: '{company}'")
                        jd_data.company_name = company

                print(f"Extracted Role: {jd_data.role_title} at {jd_data.company_name} (Team: {jd_data.approximate_team_name})")
            except Exception as e:
                print(f"Error parsing JD: {e}")
                continue

            # Smart routing: detect company size to choose search strategy
            prefer_linkedin = _detect_small_company(company, jd_text)

            hm_only = os.getenv("HM_ONLY") == "1"
            if hm_only:
                print("\n[2/4] Discovering Relevant Contacts (HM_ONLY mode — hiring_manager only)...")
            else:
                print("\n[2/4] Discovering Relevant Contacts (parallel)...")

            _common = dict(
                prefer_linkedin=prefer_linkedin,
                location=jd_data.location,
                is_remote=jd_data.is_remote,
                company_url=company_url,
                max_contacts=PER_PERSONA_TARGET,
            )

            with ThreadPoolExecutor(max_workers=5) as pool:
                f_mgr = pool.submit(_discover_with_tag, "HM",
                    discoverer.find_hiring_manager,
                    jd_data.company_name, jd_data.approximate_team_name,
                    jd_data.domain_keywords,
                    team_keyword=getattr(jd_data, 'team_keyword', ''),
                    team_keyword_2=getattr(jd_data, 'team_keyword_2', ''),
                    has_abbreviation=getattr(jd_data, 'has_abbreviation', False),
                    role_inferred_team=getattr(jd_data, 'role_inferred_team', ''),
                    company_domain=_extract_company_domain(raw_url),
                    **_common)
                if not hm_only:
                    f_rec = pool.submit(_discover_with_tag, "REC",
                        discoverer.find_recruiter,
                        jd_data.company_name, jd_data.approximate_team_name,
                        jd_data.domain_keywords, **_common)
                    f_br = pool.submit(_discover_with_tag, "PEER",
                        discoverer.find_bridge_contact,
                        jd_data.company_name, jd_data.approximate_team_name,
                        getattr(jd_data, 'cross_functional_teams', []),
                        jd_data.domain_keywords, **_common)
                    f_al = pool.submit(_discover_with_tag, "ALUM",
                        discoverer.find_bc_alumni,
                        jd_data.company_name, jd_data.domain_keywords, **_common)
                    f_ic = pool.submit(_discover_with_tag, "IC",
                        discoverer.find_senior_ic,
                        jd_data.company_name,
                        jd_data.role_title.replace("Senior", "").strip(),
                        jd_data.domain_keywords, **_common)

            managers = f_mgr.result()
            recruiters = [] if hm_only else f_rec.result()
            bridge_contacts = [] if hm_only else f_br.result()
            alumni = [] if hm_only else f_al.result()
            peers = [] if hm_only else f_ic.result()
            
            # Dedupe all discovered contacts by LinkedIn URL, tagging each with persona
            seen_urls = set()
            persona_pools = {
                'bc_alumni': [],
                'hiring_manager': [],
                'recruiter': [],
                'bridge_contact': [],
                'senior_ic': [],
            }
            for contacts, persona in [
                (alumni, 'bc_alumni'),
                (managers, 'hiring_manager'),
                (recruiters, 'recruiter'),
                (bridge_contacts, 'bridge_contact'),
                (peers, 'senior_ic'),
            ]:
                for c in contacts:
                    url = c.get('linkedin_url', '')
                    if url and url not in seen_urls:
                        c['persona'] = persona
                        persona_pools[persona].append(c)
                        seen_urls.add(url)

            # Phase 2 Fallback: if total unique contacts < 5, do a broad search
            total_unique = sum(len(v) for v in persona_pools.values())
            if total_unique < 5 and not hm_only:
                print(f"\n   [Auto-Detect] Phase 1 found only {total_unique} contacts. Triggering Phase 2 broad search...")
                broad_targets = discoverer.find_all_employees_broad(company, jd_text[:500], location=jd_data.location, is_remote=jd_data.is_remote, company_url=company_url)
                for t in broad_targets:
                    url = t.get('linkedin_url', '')
                    if url and url not in seen_urls:
                        p = t.get('persona', 'senior_ic')
                        if p not in persona_pools:
                            p = 'senior_ic'
                        persona_pools[p].append(t)
                        seen_urls.add(url)

            # Balanced selection: alumni first, then round-robin across other personas
            MAX_TOTAL = int(os.getenv("MAX_TOTAL", "10"))
            MAX_PER_PERSONA = int(os.getenv("MAX_PER_PERSONA", "3"))
            all_targets = []

            # Priority 1: BC alumni (warmest leads)
            for a in persona_pools['bc_alumni'][:MAX_PER_PERSONA]:
                all_targets.append(a)

            # Priority 2: round-robin through remaining personas
            other_order = ['hiring_manager', 'recruiter', 'bridge_contact', 'senior_ic']
            round_idx = 0
            while len(all_targets) < MAX_TOTAL:
                added_this_round = False
                for persona in other_order:
                    if len(all_targets) >= MAX_TOTAL:
                        break
                    pool = persona_pools[persona]
                    if round_idx < len(pool) and round_idx < MAX_PER_PERSONA:
                        all_targets.append(pool[round_idx])
                        added_this_round = True
                if not added_this_round:
                    break
                round_idx += 1

            if len(all_targets) < total_unique:
                print(f"   [Volume Balance] Selected {len(all_targets)} of {total_unique} contacts for balanced persona mix.")
                
            print(f"Discovered {len(all_targets)} strictly verified, unique contacts.")

            # Stage 1.5: Enrich contacts with full LinkedIn profile data
            if all_targets:
                print("\n[2.5/4] Enriching contacts via LinkedIn API...")
                target_slug = _extract_company_domain(company_url)
                all_targets = enricher.enrich_contacts(
                    all_targets,
                    target_company=company,
                    target_slug=target_slug,
                    company_url=company_url,
                )

                # Post-enrichment verification using full profile data
                contacts_before_filter = list(all_targets)
                _apply_enrichment_filter(all_targets, company, company_url)
                before_count = len(all_targets)
                all_targets = [t for t in all_targets if not t.get("_filtered_out")]
                filtered_count = before_count - len(all_targets)
                if filtered_count:
                    print(f"   [Enrichment Filter] Removed {filtered_count} false positives using LinkedIn profile data.")

                # --- Enrichment Backfill ---
                tried_urls = {t.get('linkedin_url', '') for t in all_targets}
                tried_urls |= {t.get('linkedin_url', '') for t in contacts_before_filter if t.get('_filtered_out')}

                for backfill_round in range(MAX_BACKFILL_ROUNDS):
                    deficit = MAX_TOTAL - len(all_targets)
                    if deficit <= 0:
                        break

                    survivor_counts = {}
                    for t in all_targets:
                        p = t.get('persona', 'senior_ic')
                        survivor_counts[p] = survivor_counts.get(p, 0) + 1

                    enrich_target = deficit * 2
                    replacements = []
                    persona_order = ['hiring_manager', 'recruiter', 'bridge_contact', 'senior_ic', 'bc_alumni']
                    for persona in persona_order:
                        if len(replacements) >= enrich_target:
                            break
                        current_count = survivor_counts.get(persona, 0)
                        available = [c for c in persona_pools[persona]
                                     if c.get('linkedin_url', '') not in tried_urls]
                        take = min(MAX_PER_PERSONA - current_count, len(available), enrich_target - len(replacements))
                        if take > 0:
                            replacements.extend(available[:take])
                            tried_urls.update(c.get('linkedin_url', '') for c in available[:take])

                    if not replacements:
                        print(f"   [Backfill] No more untried contacts in pool. Stopping.")
                        break

                    print(f"\n   [Backfill Round {backfill_round+1}] Enriching {len(replacements)} replacement contacts...")
                    replacements = enricher.enrich_contacts(
                        replacements,
                        target_company=company,
                        target_slug=target_slug,
                        company_url=company_url,
                    )

                    _apply_enrichment_filter(replacements, company, company_url)
                    before_bf = len(replacements)
                    replacements = [t for t in replacements if not t.get('_filtered_out')]
                    filtered_bf = before_bf - len(replacements)

                    if filtered_bf:
                        print(f"   [Enrichment Filter] Removed {filtered_bf} false positives in backfill round {backfill_round+1}.")

                    all_targets.extend(replacements[:MAX_TOTAL - len(all_targets)])
                    print(f"   [Backfill Round {backfill_round+1}] +{len(replacements)} survived. Total: {len(all_targets)}/{MAX_TOTAL}")

            print("\n[3/4] Generating Personalized Emails...")

            # Promote enriched fields before research/generation
            email_targets = []
            for target in all_targets:
                if target.get("_enriched"):
                    if target.get("enriched_title"):
                        target["title"] = target["enriched_title"]
                    if target.get("enriched_company"):
                        target["company"] = target["enriched_company"]
                # Promote enrichment fields for email generation
                target["headline"] = target.get("headline", "")
                target["about"] = target.get("about", "")
                target["recent_activity"] = target.get("recent_activity", "")
                target["experience_summary"] = target.get("enrichment_text", "")
                if not target.get("email"):
                    print(f"Skipping {target.get('name')} - No email found.")
                    continue
                email_targets.append(target)

            # Dedupe by email address (prevents double-emails when same person appears in multiple persona pools)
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

            # Phase A: Parallel pre-email research (5 workers)
            research_briefs = {}
            if is_route_enabled("pre_email_research") and email_targets:
                def _research_one(t):
                    name = t.get('name', '')
                    company = t.get('company', '')
                    print(f"   [Pre-Email Research] Researching {name} at {company}...")
                    return (name, researcher.research_recipient(name, company))
                with ThreadPoolExecutor(max_workers=5) as rpool:
                    rfutures = [rpool.submit(_research_one, t) for t in email_targets]
                for rf in rfutures:
                    name, brief = rf.result()
                    research_briefs[name] = brief

            # Phase B: Parallel email generation (4 workers)
            def _gen_email(t):
                brief = research_briefs.get(t.get('name'), {})
                content = email_gen.generate_email(t['persona'], jd_data.model_dump(), t, research_brief=brief)
                return (t, content)

            email_results = []
            if email_targets:
                with ThreadPoolExecutor(max_workers=4) as epool:
                    efutures = [epool.submit(_gen_email, t) for t in email_targets]
                for ef in efutures:
                    email_results.append(ef.result())

            # Phase C: Sequential draft creation (Gmail API)
            generated_count = 0
            for target, email_content in email_results:
                print(f"-> Drafting email for {target.get('name')} ({target.get('persona')})")
                draft_id = scheduler.create_draft(target.get('email'), email_content['subject'], email_content['body'], target.get('state'))
                if draft_id:
                    print(f"   [Success] Draft {draft_id} created in Gmail.")
                    generated_count += 1
                else:
                    print(f"   [Dry Run] Gmail auth missing, writing to local file instead.")
                    safe_name = target['name'].replace(' ', '_').replace('/', '_')
                    draft_path = os.path.join("drafts", f"draft_{safe_name}.txt")
                    with open(draft_path, "w", encoding='utf-8') as f_out:
                        f_out.write(f"TO: {target.get('email')}\nSUBJECT: {email_content['subject']}\n\n{email_content['body']}")
                    generated_count += 1
                time.sleep(1)

            total_generated += generated_count

        print("\n[4/4] Batch Workflow Complete!")
        print(f"Successfully processed {total_generated} emails across all companies for HITL review.")
    except Exception as e:
        print(f"Error reading Excel file: {e}")

if __name__ == "__main__":
    if not os.path.exists(".env"):
        print("Please create a .env file with OPENAI_API_KEY")
        with open(".env", "w") as f:
            f.write("OPENAI_API_KEY=\n")
    
    xlsx_file = "/Users/lizhenrong/Downloads/resume_tailoring_skill/inputs/batch_jds.xlsx"
    if os.path.exists(xlsx_file):
        process_batch(xlsx_file)
    else:
        print(f"Missing {xlsx_file}. Please create it with columns 'Company Name' and 'Job Description Text'.")
