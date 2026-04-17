import os
import requests
import re
import threading
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel
from route_config import is_route_enabled
from concurrent.futures import ThreadPoolExecutor

load_dotenv()

_thread_ctx = threading.local()

def _log(msg):
    """Thread-safe logger that prepends persona prefix when running in parallel."""
    prefix = getattr(_thread_ctx, 'persona_tag', '')
    if prefix:
        stripped = msg.lstrip()
        indent = msg[:len(msg) - len(stripped)]
        print(f"{indent}[{prefix}] {stripped}")
    else:
        print(msg)

GOOGLE_SEARCH_API_KEY = os.getenv("GOOGLE_SEARCH_API_KEY")
GOOGLE_SEARCH_ENGINE_ID = os.getenv("GOOGLE_SEARCH_ENGINE_ID")
ZEROBOUNCE_API_KEY = os.getenv("ZEROBOUNCE_API_KEY")
BILLIONVERIFY_API_KEY = os.getenv("BILLIONVERIFY_API_KEY")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
VERTEX_API_KEY = os.getenv("VERTEX_API_KEY")
VERTEX_PROJECT_ID = os.getenv("VERTEX_PROJECT_ID")
VERTEX_ENGINE_ID = os.getenv("VERTEX_ENGINE_ID")

class LLMVerificationResult(BaseModel):
    is_valid_match: bool
    confidence: float = 1.0
    reason: str = ""

# Credential suffixes to strip from parsed names
_CREDENTIAL_SUFFIXES = re.compile(
    r',?\s*\b('
    r'MBA|PhD|Ph\.?D|CPA|PMP|CMP|CEP|CFE|CHRP|CFA|CISSP|CISM|'
    r'MSc|M\.?S\.?|B\.?S\.?|M\.?A\.?|B\.?A\.?|'
    r'PE|Esq|JD|J\.?D\.?|MD|M\.?D\.?|RN|'
    r'LCSW|SHRM|SPHR|CPM|CSM|CAPM|CompTIA|'
    r'CCNA|AWS|PgMP|ITIL|TOGAF'
    r')\b\.?', re.IGNORECASE
)

# Words that indicate a job title/description, not a person's name
_TITLE_WORDS = frozenset({
    'director', 'manager', 'president', 'coordinator', 'associate',
    'engineer', 'analyst', 'specialist', 'consultant', 'operations',
    'business', 'senior', 'junior', 'lead', 'head', 'chief', 'vp',
    'vice', 'recruiter', 'intern', 'founder', 'ceo', 'cto', 'cfo',
    'hiring', 'talent', 'staff', 'principal', 'partner', 'advisor',
})

def _clean_name_from_title(title_text: str) -> dict:
    """Parse and clean a name from a LinkedIn title string.
    Returns dict with 'name', 'first_name', 'last_name' or None if invalid."""
    # Reject entries with @ (e.g., "Business Operations @ Column")
    if '@' in title_text:
        return None

    name_part = title_text.split("-")[0].split("|")[0].strip()
    # Remove parenthetical content like (Rika) or (Sethi)
    name_part = re.sub(r'\(.*?\)', '', name_part).strip()
    # Remove slash alternates like "/ (Sethi)"
    name_part = re.sub(r'\s*/\s*\S*', '', name_part).strip()
    # Strip credential suffixes
    name_part = _CREDENTIAL_SUFFIXES.sub('', name_part).strip().rstrip(',').strip()
    # Remove trailing dots
    name_part = name_part.rstrip('.')

    names = name_part.split()
    if not names:
        return None
    first = names[0].capitalize()
    last = names[-1].capitalize() if len(names) > 1 else ""

    # Reject single-character last names (LinkedIn truncation: "Joe G.", "Sam C.")
    if last and len(last) <= 1:
        return None

    # Reject if first word is a common title/description word (not a person's name)
    if first.lower() in _TITLE_WORDS:
        return None

    # Reject if too many words (likely a description, not a name)
    if len(names) > 4:
        return None

    return {"name": name_part, "first_name": first, "last_name": last}


def _normalize_linkedin_url(url: str) -> str:
    if not url:
        return url
    url = url.split("?")[0].split("#")[0].rstrip("/")
    url = re.sub(r'https?://\w{2,3}\.linkedin\.com', 'https://www.linkedin.com', url)
    url = re.sub(r'/in/([^/]+)/\w{2}$', r'/in/\1', url)
    return url


_TAVILY_HM_SENIORITY = "(Director OR Manager OR Head OR Lead)"
_TAVILY_SENIORITY = "(Director OR VP OR Head OR Lead OR Manager OR Officer OR Senior OR Specialist)"
_VERTEX_SENIORITY = "(Director OR VP OR Head OR Lead)"


def _build_hm_queries(
    team_keyword: str,
    team_keyword_2: str,
    has_abbreviation: bool,
    role_inferred_team: str,
    company_name: str,
    company_domain: str,
    location: str,
) -> Dict[str, str]:
    loc = f'"{location}"' if location else ""
    domain_q = f'"{company_domain}"' if company_domain else f'"{company_name}"'

    is_multiword = " " in team_keyword and not has_abbreviation

    tk_r1 = f'"{team_keyword}"' if is_multiword else team_keyword
    if is_multiword:
        tk_r2_tavily = team_keyword_2
        tk_r2_vertex = team_keyword_2
    else:
        tk_r2_tavily = f'"{team_keyword_2}"'
        tk_r2_vertex = f'"{team_keyword_2}"'

    return {
        "tavily_r1": f'{tk_r1} {_TAVILY_HM_SENIORITY} {domain_q} {loc}'.strip(),
        "vertex_r1": f'{tk_r1} {company_name} {location} {_VERTEX_SENIORITY}'.strip(),
        "tavily_r2": f'site:linkedin.com/in/ {tk_r2_tavily} "{company_name}" {loc} "Currently" -Past -Former -Previous'.strip(),
        "vertex_r2": f'{tk_r2_vertex} {company_name} {location}'.strip(),
        "vertex_r3": f'{role_inferred_team} {company_name} {location} {_VERTEX_SENIORITY}'.strip(),
    }


class ContactDiscoverer:
    def __init__(self):
        self.zerobounce_base = "https://api.zerobounce.net/v2/validate"
        self.verified_domain_patterns = {} # Caches the successful pattern index (e.g., {"instacart.com": 3})
        self._domain_locks: Dict[str, threading.Lock] = {}
        self._domain_locks_guard = threading.Lock()
    def _generate_permutations(self, first_name: str, last_name: str, domain: str) -> List[str]:
        f = first_name.lower().strip()
        l = last_name.lower().strip()
        fi = f[0] if f else ""
        li = l[0] if l else ""
        
        f = re.sub(r'[^a-z]', '', f)
        l = re.sub(r'[^a-z]', '', l)
        domain = domain.lower()
        
        return [
            f"{f}.{l}@{domain}",    # john.doe@
            f"{f}{l}@{domain}",      # johndoe@
            f"{fi}{l}@{domain}",     # jdoe@
            f"{f}@{domain}",         # john@
            f"{f}_{l}@{domain}",     # john_doe@
            f"{l}@{domain}",         # doe@
            f"{f}.{li}@{domain}",    # john.d@
            f"{fi}.{l}@{domain}",    # j.doe@
            f"{l}.{f}@{domain}"      # doe.john@
        ]

    def _verify_email_billionverify(self, email: str) -> bool:
        if not BILLIONVERIFY_API_KEY:
            return False
            
        url = "https://api.billionverify.com/v1/verify/single"
        headers = {"BV-API-KEY": BILLIONVERIFY_API_KEY}
        payload = {"email": email}
        
        try:
            response = requests.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
            
            if data.get("status") in ["valid", "catch-all"]:
                return True
            return False
        except Exception as e:
            print(f"Error querying BillionVerify for {email}: {e}")
            return False

    def _discover_email_format(self, domain: str) -> Optional[int]:
        if not TAVILY_API_KEY or not OPENAI_API_KEY:
            return None
            
        print(f"   [NLP Email Discovery] Searching for '{domain}' email format...")
        try:
            url = "https://api.tavily.com/search"
            payload = {
                "api_key": TAVILY_API_KEY,
                "query": f"\"@{domain}\" email format OR contact",
                "search_depth": "basic",
                "include_answer": False,
                "max_results": 4
            }
            response = requests.post(url, json=payload, timeout=15)
            response.raise_for_status()
            data = response.json()
            
            snippets = []
            for res in data.get("results", []):
                snippets.append(f"Title: {res.get('title')}\nContent: {res.get('content')}")
                
            snippets_text = "\n\n".join(snippets)
            if not snippets_text:
                return None
                
            client = OpenAI(api_key=OPENAI_API_KEY)
            prompt = f"""Based on the following search results for the domain '{domain}', determine the most common email format.
            
            Search Results:
            {snippets_text}
            
            Choose the index (0-8) that matches the format described:
            0: [first].[last] (john.doe)
            1: [first][last] (johndoe)
            2: [first_initial][last] (jdoe)
            3: [first] (john)
            4: [first]_[last] (john_doe)
            5: [last] (doe)
            6: [first].[last_initial] (john.d)
            7: [first_initial].[last] (j.doe)
            8: [last].[first] (doe.john)
            
            If the results clearly state the format, return the corresponding integer index. If there is no clear format mentioned, or it's a completely different format not listed, return -1.
            """
            
            class EmailFormatExtraction(BaseModel):
                pattern_index: int
                
            completion = client.beta.chat.completions.parse(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "You extract email formats from text."},
                    {"role": "user", "content": prompt}
                ],
                response_format=EmailFormatExtraction,
                temperature=0.0
            )
            
            idx = completion.choices[0].message.parsed.pattern_index
            if 0 <= idx <= 8:
                return idx
            return None
            
        except Exception as e:
            print(f"   [NLP Email Discovery] Error: {e}")
            return None

    @staticmethod
    def _slug_to_domain(company_url: str) -> Optional[str]:
        """Try to derive a corporate domain from a LinkedIn slug.
        e.g. 'abnormal-ai' -> 'abnormal.ai', 'assorthealth' -> 'assorthealth.com'
        """
        if not company_url:
            return None
        slug = company_url.lower().strip().rstrip('/')
        # If it's already a domain (contains a dot), return as-is
        if '.' in slug:
            return slug
        # Try common TLD patterns from the slug itself
        # e.g. "abnormal-ai" -> "abnormal.ai", "company-io" -> "company.io"
        for tld in ['-ai', '-io', '-co', '-dev', '-app', '-tech']:
            if slug.endswith(tld):
                return slug.replace(tld, '.' + tld[1:], 1)
        # Default: slug + .com (e.g., "improvado" -> "improvado.com")
        clean_slug = slug.replace('-', '')
        return f"{clean_slug}.com"

    def _find_verified_email(self, first_name: str, last_name: str, company: str, company_url: str = "") -> str:
        # Clean company name: strip legal suffixes and special chars for domain
        clean_name = re.sub(r'\s*\(.*?\)\s*', '', company)  # "OpenFunnel (YC F24)" → "OpenFunnel"
        clean_name = re.sub(r'\b(Inc\.?|LLC|Corp\.?|Ltd\.?|Co\.?)\b', '', clean_name, flags=re.IGNORECASE)
        primary_domain = f"{re.sub(r'[^a-z0-9]', '', clean_name.lower())}.com"

        # Build list of candidate domains: slug-derived first (more reliable), name-derived fallback
        slug_domain = self._slug_to_domain(company_url)
        if slug_domain:
            domains_to_try = [slug_domain]
            if slug_domain != primary_domain:
                domains_to_try.append(primary_domain)
        else:
            domains_to_try = [primary_domain]

        for domain in domains_to_try:
            permutations = self._generate_permutations(first_name, last_name, domain)

            if domain in self.verified_domain_patterns:
                pattern_idx = self.verified_domain_patterns[domain]
                if pattern_idx == -1:
                    _log(f"   [Cache] No known pattern for {domain}, using first.last default")
                    return permutations[0]
                if pattern_idx < len(permutations):
                    cached_email = permutations[pattern_idx]
                    _log(f"   [Cache] Using verified pattern for {domain}: {cached_email}")
                    return cached_email

            # Per-domain lock: only one thread does NLP discovery, others wait and use cache
            with self._domain_locks_guard:
                if domain not in self._domain_locks:
                    self._domain_locks[domain] = threading.Lock()
            domain_lock = self._domain_locks[domain]

            with domain_lock:
                # Re-check cache after acquiring lock (another thread may have populated it)
                if domain in self.verified_domain_patterns:
                    pattern_idx = self.verified_domain_patterns[domain]
                    if pattern_idx == -1:
                        _log(f"   [Cache] No known pattern for {domain}, using first.last default")
                        return permutations[0]
                    if pattern_idx < len(permutations):
                        cached_email = permutations[pattern_idx]
                        _log(f"   [Cache] Using verified pattern for {domain}: {cached_email}")
                        return cached_email

                # ATTEMPT NLP EMAIL FORMAT DISCOVERY FIRST
                discovered_idx = self._discover_email_format(domain)
                if discovered_idx is not None:
                    predicted_email = permutations[discovered_idx]
                    _log(f"   [NLP Email Discovery] Predicted format implies: {predicted_email}")

                    # Optionally test it with BillionVerify
                    if BILLIONVERIFY_API_KEY:
                        if self._verify_email_billionverify(predicted_email):
                            _log(f"   [BillionVerify] Confirmed valid: {predicted_email}")
                        else:
                            _log(f"   [BillionVerify] Not confirmed via SMTP (likely Catch-All server). Trusting NLP discovery: {predicted_email}")

                    self.verified_domain_patterns[domain] = discovered_idx
                    return predicted_email

                if discovered_idx is None:
                    self.verified_domain_patterns[domain] = -1

                _log(f"   [Permutator] Generated {len(permutations)} patterns for {first_name} {last_name} @ {domain}. Testing...")

                for idx, email in enumerate(permutations[:5]):
                    if BILLIONVERIFY_API_KEY:
                        if self._verify_email_billionverify(email):
                            _log(f"   [BillionVerify] Valid email found: {email}")
                            self.verified_domain_patterns[domain] = idx
                            return email

                if domain != domains_to_try[-1]:
                    _log(f"   [Email Discovery] {domain} failed, trying slug-derived domain...")

        if not BILLIONVERIFY_API_KEY:
            # Fall back to first domain's first permutation
            fallback = self._generate_permutations(first_name, last_name, domains_to_try[0])[0]
            _log(f"   [BillionVerify] Key missing. Using hypothetical valid email: {fallback}")
            return fallback

        _log("   [BillionVerify] No valid email found across all domain candidates.")
        return None

    def _verify_profile_with_llm(self, raw_content: str, company: str, keyword: str, is_alumni_check: bool = False, jd_context: str = "", company_url: str = "") -> bool:
        if not OPENAI_API_KEY or not raw_content:
            return True # Fail-open if no LLM or no content

        client = OpenAI(api_key=OPENAI_API_KEY)

        prompt = f"""Analyze this LinkedIn profile snippet and determine if this person likely works at '{company}'.

RULES (in priority order):
1. REJECT if there is EXPLICIT evidence they work at a DIFFERENT company (e.g., "Software Engineer at Google" when we want "Acme Corp"). The company name must clearly be different, not just absent.
2. REJECT if they are explicitly a FORMER/PAST employee (e.g., "Ex-{company}", "Previously at {company}").
3. ACCEPT if the text mentions '{company}' (or its known alias) in a way suggesting CURRENT employment, even if their exact title is unclear or truncated.
4. For TITLE/ROLE matching: Accept if their role is LOOSELY related to '{keyword}' or is in a similar domain/seniority. Do NOT require an exact title match. For example, "Recruiting Coordinator" matches "Technical Recruiter"; "Engineering Leader" matches "Director of Engineering"; "Tech Recruiter" matches "Technical Recruiter".
"""
        if is_alumni_check:
            prompt += f"""5. ALUMNI CHECK: We are looking for Boston College alumni at '{company}'. You must evaluate TWO conditions:

   CONDITION A — Company match: Does this person CURRENTLY work at '{company}'?
   CONDITION B — Alumni match: Is there evidence of a Boston College connection?

   Decision matrix:
   - Company YES + "Boston College" in text → ACCEPT (confidence 0.9+)
   - Company YES + snippet is SHORT/TRUNCATED (under ~300 chars) with no education info visible → ACCEPT (confidence 0.5) — Google's search already matched this profile for "Boston College", so the full page likely mentions it even if the snippet doesn't
   - Company YES + snippet is LONG (300+ chars) with education details visible but NO mention of Boston College → REJECT (confidence 0.7) — enough text to see education, and BC isn't there
   - Company YES + snippet mentions a DIFFERENT university but NOT Boston College → REJECT (confidence 0.8)
   - Company NO → REJECT regardless of alumni status
"""
        # Enhanced disambiguation context
        if jd_context:
            prompt += f"\nDISAMBIGUATION: The target company '{company}' is described as: {jd_context[:300]}. "
            prompt += f"Reject only if there is CLEAR evidence they work at a similarly-named but DIFFERENT organization.\n"
        if company_url:
            prompt += f"\nThe official company domain/slug is '{company_url}'. Use this to disambiguate if needed.\n"

        prompt += f"""
KEY PRINCIPLE: When the snippet is too short or truncated to confirm details, DEFAULT TO ACCEPT as long as the company name matches. Missing information is NOT grounds for rejection — only CONTRADICTING information is.

Return is_valid_match=true to accept, false to reject.
Set confidence between 0.0 and 1.0 (1.0 = certain match, 0.5 = uncertain but no counter-evidence, 0.0 = certain mismatch).
Provide a brief reason for your decision.

Profile text: {str(raw_content)[:2000]}"""

        try:
            response = client.beta.chat.completions.parse(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "You verify LinkedIn profile matches. Accept when the company matches and there is no contradicting evidence. Reject only when there is clear evidence of a mismatch. Truncated or missing information is NOT a reason to reject."},
                    {"role": "user", "content": prompt}
                ],
                response_format=LLMVerificationResult,
                temperature=0.0
            )
            result = response.choices[0].message.parsed
            if not result.is_valid_match and result.confidence > 0.3:
                _log(f"   [LLM Verify] Low-confidence rejection (conf={result.confidence:.1f}): {result.reason[:80]}")
            return result.is_valid_match
        except Exception as e:
            _log(f"   [LLM Verify] Error: {e}")
            return True # fail-open

    def _search_tavily(self, company: str, keyword: str, domain_keywords: Optional[List[str]] = None, is_alumni_check: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
        """Uses Tavily Search API with multi-round progressive broadening.
        Round 1: Strict exact-match query (works for large companies).
        Round 2: Broader query with unquoted keywords (catches small companies).
        Round 3: Company-only search to find any employee (last resort).
        """
        url = "https://api.tavily.com/search"
        
        loc_str = f'"{location}"' if location and not is_remote else ""
        url_str = f'"{company_url}"' if company_url else ""
        
        # Build multiple query strategies — strict to broad
        queries = []
        
        if is_alumni_check:
            # Round 1: Strict alumni search
            queries.append(f'site:linkedin.com/in/ "{company}" "Boston College" {loc_str} {url_str} {url_str} "Present" OR "Currently" -Past -Former -Previous'.replace("  ", " "))
            # Round 2: Broader alumni search
            queries.append(f'site:linkedin.com/in/ {company} Boston College {loc_str} {url_str} "Present" OR "Currently" -Past -Former -Previous'.replace("  ", " "))
        else:
            # Round 1: Strict — exact keyword + exact company
            query_parts = [f'"{keyword}"', f'"{company}"']
            if loc_str:
                query_parts.append(loc_str)
            if url_str: query_parts.append(url_str)
            query_parts.extend(['"Present" OR "Currently"', '-Past', '-Former', '-Previous'])
            if domain_keywords:
                query_parts.extend(domain_keywords[:2])
            queries.append(f"site:linkedin.com/in/ {' '.join(query_parts)}")
            
            # Round 2: Broader — unquoted keyword words + exact company
            kw_words = ' '.join(w for w in keyword.split() if w.lower() not in ('of', 'the', 'and', 'at', 'for', 'in'))
            queries.append(f'site:linkedin.com/in/ {kw_words} "{company}" {loc_str} {url_str} {url_str} "Present" OR "Currently" -Past -Former -Previous'.replace("  ", " "))
            
            # Round 3: Broadest — just company name to find any employee
            queries.append(f'site:linkedin.com/in/ "{company}" employee {url_str} "Present" OR "Currently" -Past -Former -Previous')
        
        results = []
        seen_urls = set()
        
        for i, query in enumerate(queries):
            if len(results) >= max_contacts:
                break

            round_label = f"Round {i+1}/{len(queries)}"
            _log(f"   [Tavily] {round_label}: {query[:80]}...")
            
            payload = {
                "api_key": TAVILY_API_KEY,
                "query": query,
                "max_results": 10,
                "include_raw_content": True
            }
            try:
                response = requests.post(url, json=payload)
                response.raise_for_status()
                data = response.json()
                
                for item in data.get("results", []):
                    item_url = item.get("url", "")
                    if item_url in seen_urls:
                        continue
                    seen_urls.add(item_url)
                    
                    raw_content = item.get("raw_content", "") or item.get("content", "")
                    
                    # LLM Verification
                    if not self._verify_profile_with_llm(raw_content, company, keyword, is_alumni_check):
                        _log(f"   [Tavily] LLM Rejected false positive: {item.get('title')}")
                        continue
                    
                    parsed = _clean_name_from_title(item.get("title", ""))
                    if not parsed:
                        _log(f"   [Tavily] Skipped (bad name parse): {item.get('title')}")
                        continue

                    results.append({
                        "name": parsed["name"],
                        "first_name": parsed["first_name"],
                        "last_name": parsed["last_name"],
                        "title": keyword,
                        "company": company,
                        "linkedin_url": item.get("url", ""),
                        "city": "Unknown",
                        "state": "",
                    })
                    _log(f"   [Tavily] Verified: {parsed['name']} ({round_label})")
                    
                    if len(results) >= max_contacts:
                        break
            except Exception as e:
                _log(f"   [Tavily] Error in {round_label}: {e}")
                continue
        
        if results:
            _log(f"   [Tavily] Found {len(results)} verified contacts.")
        else:
            _log(f"   [Tavily] No verified contacts found after {len(queries)} rounds.")
        return results

    def _search_google_cse(self, company: str, keyword: str, domain_keywords: Optional[List[str]] = None, is_alumni_check: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
        """Enhanced Google Custom Search — uses multiple query strategies with LLM verification.
        Searches LinkedIn profiles via Google's index (100 free queries/day)."""
        _log(f"   [Google CSE] Searching for {keyword} at {company}...")
        
        loc_str = f'"{location}"' if location and not is_remote else ""
        url_str = f'"{company_url}"' if company_url else ""
        
        # Build multiple query strategies for better recall
        queries = []
        if is_alumni_check:
            queries.append(f'site:linkedin.com/in/ "{company}" "Boston College" {loc_str} {url_str} {url_str}'.strip())
            queries.append(f'site:linkedin.com/in/ "{company}" Boston College alumni {loc_str} {url_str}'.strip())
        else:
            # Strategy 1: Exact company + keyword (most precise)
            queries.append(f'site:linkedin.com/in/ "{keyword}" "{company}" {loc_str} {url_str}'.strip())
            # Strategy 2: Company + keyword words (broader, catches variants)
            kw_words = ' '.join(w for w in keyword.split() if w.lower() not in ('of', 'the', 'and', 'at', 'for', 'in'))
            queries.append(f'site:linkedin.com/in/ {kw_words} "{company}" {loc_str} {url_str} {url_str}'.strip())
        
        url = "https://www.googleapis.com/customsearch/v1"
        results = []
        seen_urls = set()
        
        for query in queries:
            if len(results) >= max_contacts:
                break

            start_index = 1
            while start_index <= 21 and len(results) < max_contacts:
                params = {
                    "key": GOOGLE_SEARCH_API_KEY,
                    "cx": GOOGLE_SEARCH_ENGINE_ID,
                    "q": query,
                    "num": 10,
                    "start": start_index
                }
                try:
                    response = requests.get(url, params=params)
                    response.raise_for_status()
                    data = response.json()
                    
                    items = data.get("items", [])
                    if not items:
                        break  # exhaust query
                        
                    for item in items:
                        link = item.get("link", "")
                        if link in seen_urls:
                            continue
                        seen_urls.add(link)
                        
                        raw_content = f"{item.get('title', '')} {item.get('snippet', '')}"
                        if not self._verify_profile_with_llm(raw_content, company, keyword, is_alumni_check):
                            _log(f"   [Google CSE] LLM Rejected: {item.get('title')}")
                            continue
                        
                        parsed = _clean_name_from_title(item.get("title", ""))
                        if not parsed:
                            _log(f"   [Google CSE] Skipped (bad name parse): {item.get('title')}")
                            continue

                        results.append({
                            "name": parsed["name"],
                            "first_name": parsed["first_name"],
                            "last_name": parsed["last_name"],
                            "title": keyword,
                            "company": company,
                            "linkedin_url": link,
                            "city": "Unknown",
                            "state": "",
                        })
                        _log(f"   [Google CSE] Verified: {parsed['name']} - {link}")
                        
                        if len(results) >= max_contacts:
                            break

                    start_index += 10
                except Exception as e:
                    _log(f"   [Google CSE] Error with query '{query[:50]}...' at start={start_index}: {e}")
                    break
        
        return results



    def _search_vertex_ai(self, company: str, keyword: str, domain_keywords: Optional[List[str]] = None, is_alumni_check: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
        """Vertex AI Search — searches Google's deep index restricted to linkedin.com.
        Uses the Discovery Engine searchLite endpoint (10,000 free queries/month).
        """
        url = (
            f"https://discoveryengine.googleapis.com/v1/"
            f"projects/{VERTEX_PROJECT_ID}/locations/global/"
            f"collections/default_collection/engines/{VERTEX_ENGINE_ID}/"
            f"servingConfigs/default_search:searchLite"
        )
        params = {"key": VERTEX_API_KEY}
        
        loc_str = f'"{location}"' if location and not is_remote else ""
        url_str = f'"{company_url}"' if company_url else ""
        
        # Build queries — strict to broad
        queries = []
        if is_alumni_check:
            queries.append(f'"Boston College" "{company}" {loc_str} {url_str} "Present" OR "Currently" -Past -Former -Previous'.replace("  ", " "))
        else:
            queries.append(f'"{keyword}" "{company}" {loc_str} {url_str} "Present" OR "Currently" -Past -Former -Previous'.replace("  ", " "))
            # Broader fallback: unquoted keywords
            kw_words = ' '.join(w for w in keyword.split() if w.lower() not in ('of', 'the', 'and', 'at', 'for', 'in'))
            queries.append(f'{kw_words} "{company}" {loc_str} {url_str} "Present" OR "Currently" -Past -Former -Previous'.replace("  ", " "))
        
        results = []
        seen_urls = set()
        
        for i, query in enumerate(queries):
            if len(results) >= max_contacts:
                break

            round_label = f"Round {i+1}/{len(queries)}"
            _log(f"   [Vertex AI] {round_label}: {query[:60]}...")
            
            offset = 0
            while offset <= 20 and len(results) < max_contacts:
                payload = {"query": query, "pageSize": 10, "offset": offset}
                try:
                    response = requests.post(url, params=params, json=payload)
                    response.raise_for_status()
                    data = response.json()
                    
                    docs = data.get("results", [])
                    if not docs:
                        break
                        
                    for result in docs:
                        doc = result.get("document", {}).get("derivedStructData", {})
                        link = doc.get("link", "")
                        title = doc.get("title", "")
                        
                        if not link or link in seen_urls:
                            continue
                        if "/in/" not in link:
                            continue
                        seen_urls.add(link)
                        
                        snippets = doc.get("snippets", [{}])
                        snippet_text = snippets[0].get("snippet", "") if snippets else ""
                        
                        metatags = doc.get("pagemap", {}).get("metatags", [{}])
                        og_description = metatags[0].get("og:description", "") if metatags else ""
                        og_title = metatags[0].get("og:title", "") if metatags else ""
                        
                        raw_content = f"{og_title} {og_description} {snippet_text}"
                        
                        verify_keyword = keyword if i == 0 else "employee or team member"
                        if not self._verify_profile_with_llm(raw_content, company, verify_keyword, is_alumni_check, company_url=company_url):
                            _log(f"   [Vertex AI] LLM Rejected: {title}")
                            continue
                        
                        first_name = metatags[0].get("profile:first_name", "") if metatags else ""
                        last_name = metatags[0].get("profile:last_name", "") if metatags else ""
                        
                        if first_name and last_name:
                            # Clean credential suffixes from metatag names too
                            first_name = _CREDENTIAL_SUFFIXES.sub('', first_name).strip().rstrip(',').strip()
                            last_name = _CREDENTIAL_SUFFIXES.sub('', last_name).strip().rstrip(',').strip()
                            # Reject single-char last names
                            if len(last_name) <= 1:
                                _log(f"   [Vertex AI] Skipped (truncated last name): {first_name} {last_name}")
                                continue
                            name_part = f"{first_name} {last_name}"
                        else:
                            parsed = _clean_name_from_title(title)
                            if not parsed:
                                _log(f"   [Vertex AI] Skipped (bad name parse): {title}")
                                continue
                            name_part = parsed["name"]
                            first_name = parsed["first_name"]
                            last_name = parsed["last_name"]

                        results.append({
                            "name": name_part,
                            "first_name": first_name.capitalize(),
                            "last_name": last_name.capitalize() if last_name else "",
                            "title": keyword,
                            "company": company,
                            "linkedin_url": link,
                            "city": "Unknown",
                            "state": "",
                        })
                        _log(f"   [Vertex AI] Verified: {name_part} - {link} ({round_label})")
                        
                        if len(results) >= max_contacts:
                            break

                    offset += 10
                except Exception as e:
                    _log(f"   [Vertex AI] Error in {round_label} at offset {offset}: {e}")
                    break
        
        if results:
            _log(f"   [Vertex AI] Found {len(results)} verified contacts.")
        else:
            _log(f"   [Vertex AI] No verified contacts found after {len(queries)} rounds.")
        return results

    def _search_tavily_hm(self, query: str, company: str, keyword: str, max_results: int = 15) -> List[Dict]:
        url = "https://api.tavily.com/search"
        payload = {
            "api_key": TAVILY_API_KEY,
            "query": query,
            "max_results": max_results,
            "include_raw_content": True,
            "include_domains": ["linkedin.com"],
            "search_depth": "advanced",
        }
        results = []
        seen_urls = set()
        try:
            response = requests.post(url, json=payload)
            response.raise_for_status()
            data = response.json()

            for item in data.get("results", []):
                item_url = _normalize_linkedin_url(item.get("url", ""))
                if not item_url or item_url in seen_urls:
                    continue
                if "/in/" not in item_url:
                    continue
                seen_urls.add(item_url)

                raw_content = item.get("raw_content", "") or item.get("content", "")
                if not self._verify_profile_with_llm(raw_content, company, keyword):
                    _log(f"   [Tavily HM] LLM Rejected: {item.get('title')}")
                    continue

                parsed = _clean_name_from_title(item.get("title", ""))
                if not parsed:
                    _log(f"   [Tavily HM] Skipped (bad name parse): {item.get('title')}")
                    continue

                results.append({
                    "name": parsed["name"],
                    "first_name": parsed["first_name"],
                    "last_name": parsed["last_name"],
                    "title": keyword,
                    "company": company,
                    "linkedin_url": item_url,
                    "city": "Unknown",
                    "state": "",
                })
                _log(f"   [Tavily HM] Verified: {parsed['name']}")
        except Exception as e:
            _log(f"   [Tavily HM] Error: {e}")

        _log(f"   [Tavily HM] {len(results)} verified from query.")
        return results

    def _search_vertex_ai_hm(self, query: str, company: str, keyword: str, max_results: int = 15) -> List[Dict]:
        url = (
            f"https://discoveryengine.googleapis.com/v1/"
            f"projects/{VERTEX_PROJECT_ID}/locations/global/"
            f"collections/default_collection/engines/{VERTEX_ENGINE_ID}/"
            f"servingConfigs/default_search:searchLite"
        )
        params = {"key": VERTEX_API_KEY}
        payload = {"query": query, "pageSize": max_results, "offset": 0}

        results = []
        seen_urls = set()
        try:
            response = requests.post(url, params=params, json=payload)
            response.raise_for_status()
            data = response.json()

            for result in data.get("results", []):
                doc = result.get("document", {}).get("derivedStructData", {})
                link = _normalize_linkedin_url(doc.get("link", ""))
                title = doc.get("title", "")

                if not link or link in seen_urls or "/in/" not in link:
                    continue
                seen_urls.add(link)

                snippets = doc.get("snippets", [{}])
                snippet_text = snippets[0].get("snippet", "") if snippets else ""
                metatags = doc.get("pagemap", {}).get("metatags", [{}])
                og_description = metatags[0].get("og:description", "") if metatags else ""
                og_title = metatags[0].get("og:title", "") if metatags else ""
                raw_content = f"{og_title} {og_description} {snippet_text}"

                if not self._verify_profile_with_llm(raw_content, company, keyword):
                    _log(f"   [Vertex HM] LLM Rejected: {title}")
                    continue

                first_name = metatags[0].get("profile:first_name", "") if metatags else ""
                last_name = metatags[0].get("profile:last_name", "") if metatags else ""

                if first_name and last_name:
                    first_name = _CREDENTIAL_SUFFIXES.sub('', first_name).strip().rstrip(',').strip()
                    last_name = _CREDENTIAL_SUFFIXES.sub('', last_name).strip().rstrip(',').strip()
                    if len(last_name) <= 1:
                        continue
                    name_part = f"{first_name} {last_name}"
                else:
                    parsed = _clean_name_from_title(title)
                    if not parsed:
                        continue
                    name_part = parsed["name"]
                    first_name = parsed["first_name"]
                    last_name = parsed["last_name"]

                results.append({
                    "name": name_part,
                    "first_name": first_name.capitalize(),
                    "last_name": last_name.capitalize() if last_name else "",
                    "title": keyword,
                    "company": company,
                    "linkedin_url": link,
                    "city": "Unknown",
                    "state": "",
                })
                _log(f"   [Vertex HM] Verified: {name_part}")
        except Exception as e:
            _log(f"   [Vertex HM] Error: {e}")

        _log(f"   [Vertex HM] {len(results)} verified from query.")
        return results

    def _discover_hm(
        self, company: str, team_keyword: str, team_keyword_2: str,
        has_abbreviation: bool, role_inferred_team: str,
        company_domain: str, location: str, company_url: str,
        max_contacts: int = 15,
    ) -> List[Dict]:
        queries = _build_hm_queries(
            team_keyword=team_keyword, team_keyword_2=team_keyword_2,
            has_abbreviation=has_abbreviation, role_inferred_team=role_inferred_team,
            company_name=company, company_domain=company_domain, location=location,
        )

        results = []
        seen_urls = set()

        def _merge(new_results: List[Dict]):
            for r in new_results:
                url = _normalize_linkedin_url(r.get("linkedin_url", ""))
                if url and url not in seen_urls:
                    seen_urls.add(url)
                    r["linkedin_url"] = url
                    results.append(r)

        tavily_enabled = is_route_enabled("tavily") and TAVILY_API_KEY
        vertex_enabled = is_route_enabled("vertex_ai") and VERTEX_ENGINE_ID

        _log(f"   [HM Discovery] Round 1 (tight) for {company}...")
        r1_results = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = []
            if tavily_enabled:
                futures.append(pool.submit(
                    self._search_tavily_hm, queries["tavily_r1"],
                    company=company, keyword=team_keyword, max_results=15))
            if vertex_enabled:
                futures.append(pool.submit(
                    self._search_vertex_ai_hm, queries["vertex_r1"],
                    company=company, keyword=team_keyword, max_results=15))
            for f in futures:
                r1_results.extend(f.result())
        _merge(r1_results)
        _log(f"   [HM Discovery] R1: {len(results)} unique after merge.")

        if len(results) < max_contacts:
            _log(f"   [HM Discovery] Round 2 (loose) for {company}...")
            r2_results = []
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = []
                if tavily_enabled:
                    futures.append(pool.submit(
                        self._search_tavily_hm, queries["tavily_r2"],
                        company=company, keyword=team_keyword, max_results=15))
                if vertex_enabled:
                    futures.append(pool.submit(
                        self._search_vertex_ai_hm, queries["vertex_r2"],
                        company=company, keyword=team_keyword, max_results=15))
                for f in futures:
                    r2_results.extend(f.result())
            _merge(r2_results)
            _log(f"   [HM Discovery] R1+R2: {len(results)} unique after merge.")

        if len(results) < max_contacts and vertex_enabled:
            _log(f"   [HM Discovery] Round 3 (role-inferred, Vertex only) for {company}...")
            r3_results = self._search_vertex_ai_hm(
                queries["vertex_r3"], company=company,
                keyword=role_inferred_team, max_results=15)
            _merge(r3_results)
            _log(f"   [HM Discovery] R1+R2+R3: {len(results)} unique after merge.")

        if not results and is_route_enabled("google_cse") and GOOGLE_SEARCH_ENGINE_ID:
            _log(f"   [HM Discovery] All rounds empty, falling back to Google CSE...")
            cse_results = self._search_google_cse(
                company, f"Director of {team_keyword}", location=location,
                company_url=company_url, max_contacts=max_contacts)
            _merge(cse_results)

        if not results:
            _log(f"   [HM Discovery] No results after all rounds for {company}.")

        return results[:max_contacts]

    def _discover_employees(self, company: str, keyword: str, domain_keywords: Optional[List[str]] = None, is_alumni_check: bool = False, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
        """Smart Router: Chooses search strategy based on env config and company size."""
        if is_route_enabled("linkedin_mcp_discovery"):
            _log(f"   [Router] Routing to native MCP Search Driver...")
            from mcp_search_driver import MCPSearchDriver
            driver = MCPSearchDriver()
            return driver.search_linkedin(company=company, keyword=keyword, location=location, is_alumni_check=is_alumni_check)

        results = []
        
        if prefer_linkedin and is_route_enabled("vertex_ai") and VERTEX_ENGINE_ID:
            # Small company detected: go straight to Vertex AI (Google's deep LinkedIn index)
            _log("   [Router] Small company detected -> Vertex AI LinkedIn search first")
            results = self._search_vertex_ai(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url, max_contacts=max_contacts)
            if not results and is_route_enabled("tavily"):
                results = self._search_tavily(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url, max_contacts=max_contacts)
        else:
            # Default: try Tavily (free, general web) first
            if is_route_enabled("tavily"):
                results = self._search_tavily(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url, max_contacts=max_contacts)
            # Then Vertex AI Search as LinkedIn-targeted fallback
            if not results and is_route_enabled("vertex_ai") and VERTEX_ENGINE_ID:
                results = self._search_vertex_ai(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url, max_contacts=max_contacts)

        # Google CSE as additional fallback (if enabled)
        if not results and is_route_enabled("google_cse") and GOOGLE_SEARCH_ENGINE_ID:
            results = self._search_google_cse(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url, max_contacts=max_contacts)
            
        if not results:
            _log("   [Router] All active Search APIs returned no results for this query.")
            
        return results
    



    def find_hiring_manager(self, company: str, team_name: str, domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 15, team_keyword: str = "", team_keyword_2: str = "", has_abbreviation: bool = False, role_inferred_team: str = "", company_domain: str = "") -> List[Dict]:
        _log(f"\n-> Discovering Hiring Managers for {team_name} at {company}...")
        if team_keyword and company_domain:
            targets = self._discover_hm(
                company=company, team_keyword=team_keyword,
                team_keyword_2=team_keyword_2 or team_keyword,
                has_abbreviation=has_abbreviation,
                role_inferred_team=role_inferred_team or team_keyword,
                company_domain=company_domain, location=location,
                company_url=company_url, max_contacts=max_contacts,
            )
        else:
            targets = self._discover_employees(company, f"Director of {team_name}", domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
        for t in targets:
            t["email"] = self._find_verified_email(t.get("first_name", ""), t.get("last_name", ""), company, company_url=company_url)
        return targets

    def find_senior_ic(self, company: str, functional_role: str, domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
        _log(f"\n-> Discovering Senior ICs for {functional_role} at {company}...")
        targets = self._discover_employees(company, f"Senior {functional_role}", domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
        for t in targets:
            t["email"] = self._find_verified_email(t.get("first_name", ""), t.get("last_name", ""), company, company_url=company_url)
        return targets

    def find_bc_alumni(self, company: str, domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
        _log(f"\n-> Discovering Boston College Alumni at {company}...")
        targets = self._discover_employees(company, "Boston College", domain_keywords, is_alumni_check=True, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
        for t in targets:
            t["email"] = self._find_verified_email(t.get("first_name", ""), t.get("last_name", ""), company, company_url=company_url)
        return targets

    def find_recruiter(self, company: str, team_name: str, domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
        _log(f"\n-> Discovering Recruiters for {team_name} at {company}...")
        targets = self._discover_employees(company, "Technical Recruiter", domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
        if not targets:
            targets = self._discover_employees(company, "Talent Acquisition", domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
        for t in targets:
            t["email"] = self._find_verified_email(t.get("first_name", ""), t.get("last_name", ""), company, company_url=company_url)
        return targets

    def find_bridge_contact(self, company: str, primary_team: str, cross_functional_teams: List[str], domain_keywords: Optional[List[str]] = None, prefer_linkedin: bool = False, location: str = "", is_remote: bool = False, company_url: str = "", max_contacts: int = 10) -> List[Dict]:
        """Bridge Contact Strategy: Find an engineer, analyst, or peer embedded in the primary team or an adjacent team."""
        _log(f"\n-> Discovering Bridge Contacts (Peers) on {primary_team} at {company}...")
        targets = []

        # Priority 1: Search the primary team mentioned in the JD
        if primary_team:
            _log(f"   [Bridge Search] Querying for Peer on {primary_team}...")
            targets = self._discover_employees(company, primary_team, domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)

        # Priority 2: Fall back to cross-functional teams if primary team yields nothing
        if not targets:
            for team in cross_functional_teams:
                if not team:
                    continue
                _log(f"   [Bridge Search Fallback] Querying across {team}...")
                targets = self._discover_employees(company, team, domain_keywords, prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url, max_contacts=max_contacts)
                if targets:
                    break
        
        for t in targets:
            t["email"] = self._find_verified_email(t.get("first_name", ""), t.get("last_name", ""), company, company_url=company_url)
        return targets

    @staticmethod
    def _assign_persona(title: str) -> str:
        """Auto-assign a persona based on the person's LinkedIn title."""
        title_lower = title.lower()
        manager_keywords = ['director', 'vp', 'head of', 'chief', 'founder', 'ceo', 'cto', 'coo', 'president', 'manager', 'lead']
        for kw in manager_keywords:
            if kw in title_lower:
                return 'hiring_manager'
        return 'senior_ic'

    def find_all_employees_broad(self, company: str, jd_context: str = "", location: str = "", is_remote: bool = False, company_url: str = "") -> List[Dict]:
        """Phase 2 fallback: broad search for ANY employee at the company."""
        print(f"\n-> [Phase 2 Fallback] Broad search for any employee at {company}...")
        
        if is_route_enabled("linkedin_mcp_discovery"):
            from mcp_search_driver import MCPSearchDriver
            driver = MCPSearchDriver()
            targets = driver.search_linkedin(company=company, keyword="", location=location, is_alumni_check=False)
            for t in targets:
                t["email"] = self._find_verified_email(t.get("first_name", ""), t.get("last_name", ""), company, company_url=company_url)
                t["persona"] = self._assign_persona(t.get("title", ""))
            return targets

        if not is_route_enabled("tavily"):
            print("   [Phase 2] No Tavily key — cannot run broad search.")
            return []
        
        url_str = f' "{company_url}"' if company_url else ""
        query = f'site:linkedin.com/in/ "{company}"{url_str}'
        url = "https://api.tavily.com/search"
        payload = {
            "api_key": TAVILY_API_KEY,
            "query": query,
            "max_results": 8,
            "include_raw_content": True
        }
        
        try:
            response = requests.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
            
            results = []
            for item in data.get("results", []):
                raw_content = item.get("raw_content", "") or item.get("content", "")
                
                # Enhanced LLM verification with JD context for disambiguation
                if not self._verify_profile_with_llm(raw_content, company, "employee", jd_context=jd_context):
                    print(f"   [Phase 2] LLM Rejected (wrong company?): {item.get('title')}")
                    continue
                
                title = item.get("title", "")
                parsed = _clean_name_from_title(title)
                if not parsed:
                    print(f"   [Phase 2] Skipped (bad name parse): {title}")
                    continue

                # Extract their actual job title from the LinkedIn page title
                actual_title = ""
                if "-" in title:
                    actual_title = title.split("-")[1].strip().split("|")[0].strip()

                persona = self._assign_persona(actual_title)

                profile = {
                    "name": parsed["name"],
                    "first_name": parsed["first_name"],
                    "last_name": parsed["last_name"],
                    "title": actual_title or "Employee",
                    "company": company,
                    "linkedin_url": item.get("url", ""),
                    "city": "Unknown",
                    "state": "CA",
                    "persona": persona
                }
                profile["email"] = self._find_verified_email(parsed["first_name"], parsed["last_name"], company, company_url=company_url)
                results.append(profile)
                print(f"   [Phase 2] Found: {parsed['name']} — {actual_title} (→ {persona})")
                
                if len(results) >= 10:
                    break
            
            print(f"   [Phase 2] Total verified employees found: {len(results)}")
            return results
        except Exception as e:
            print(f"   [Phase 2] Error: {e}")
            return []



if __name__ == "__main__":
    print("Testing Custom Bypass Engine...")
    discoverer = ContactDiscoverer()
    print("Managers:", discoverer.find_hiring_manager("Instacart", "Data Science"))
