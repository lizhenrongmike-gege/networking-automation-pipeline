import re

with open("discovery_api.py", "r") as f:
    text = f.read()

# 1. Update _verify_profile_with_llm
text = text.replace(
    'def _verify_profile_with_llm(self, raw_content: str, company: str, keyword: str, is_alumni_check: bool = False, jd_context: str = "") -> bool:',
    'def _verify_profile_with_llm(self, raw_content: str, company: str, keyword: str, is_alumni_check: bool = False, jd_context: str = "", company_url: str = "") -> bool:'
)

prompt_insertion = '''        if company_url:
            prompt += f"\\nSTRICT URL REQUIREMENT: The official company domain/slug is '{company_url}'. "
            prompt += f"If the profile explicitly lists a website for their employment that does NOT match this domain, REJECT them.\\n"
            
        prompt += "If yes to all, return true. Otherwise false.\\n\\n"'''

text = text.replace(
    'prompt += "If yes to all, return true. Otherwise false.\\n\\n"',
    prompt_insertion
)

# 2. Add company_url="" to the base search functions
for func in ['_search_tavily', '_search_google_cse', '_search_vertex_ai', '_discover_employees', 'find_hiring_manager', 'find_senior_ic', 'find_bc_alumni', 'find_recruiter']:
    text = re.sub(
        rf'(def {func}\(.*?)is_remote: bool = False\)',
        r'\1is_remote: bool = False, company_url: str = "")',
        text
    )

# Bridge contact has a different signature pattern but ends in is_remote
text = re.sub(
    r'(def find_bridge_contact\(.*?)is_remote: bool = False\)',
    r'\1is_remote: bool = False, company_url: str = "")',
    text
)

# Broad search had missing location args, so I need to completely replace its signature
text = text.replace(
    'def find_all_employees_broad(self, company: str, jd_context: str = "") -> List[Dict]:',
    'def find_all_employees_broad(self, company: str, jd_context: str = "", location: str = "", is_remote: bool = False, company_url: str = "") -> List[Dict]:'
)

# 3. Add URL logic to _search_tavily
tavily_orig = '        loc_str = f\'"{location}"\' if location and not is_remote else ""\n        \n        # Build multiple query strategies'
tavily_new = '        loc_str = f\'"{location}"\' if location and not is_remote else ""\n        url_str = f\'"{company_url}"\' if company_url else ""\n        \n        # Build multiple query strategies'
text = text.replace(tavily_orig, tavily_new)

# Inject url_str into Tavily queries
text = re.sub(
    r'(queries\.append\(f\'site:linkedin\.com/in/ "{company}" "Boston College" \{loc_str\})',
    r'\1 {url_str}',
    text
)
text = re.sub(
    r'(queries\.append\(f\'site:linkedin\.com/in/ \{company\} Boston College \{loc_str\})',
    r'\1 {url_str}',
    text
)
text = text.replace('query_parts.append(loc_str)', 'query_parts.append(loc_str)\n            if url_str: query_parts.append(url_str)')
text = re.sub(
    r'(queries\.append\(f\'site:linkedin\.com/in/ \{kw_words\} "{company}" \{loc_str\})',
    r'\1 {url_str}',
    text
)
text = text.replace(
    'queries.append(f\'site:linkedin.com/in/ "{company}" employee "Present"',
    'queries.append(f\'site:linkedin.com/in/ "{company}" employee {url_str} "Present"'
)

# 4. Add URL logic to _search_google_cse
cse_orig = '        loc_str = f\'"{location}"\' if location and not is_remote else ""\n        \n        # Build multiple query strategies'
cse_new = '        loc_str = f\'"{location}"\' if location and not is_remote else ""\n        url_str = f\'"{company_url}"\' if company_url else ""\n        \n        # Build multiple query strategies'
text = text.replace(cse_orig, cse_new)

text = re.sub(r'(queries\.append\(f\'site:linkedin\.com/in/ "{company}" "Boston College" \{loc_str\})', r'\1 {url_str}', text)
text = re.sub(r'(queries\.append\(f\'site:linkedin\.com/in/ "{company}" Boston College alumni \{loc_str\})', r'\1 {url_str}', text)
text = re.sub(r'(queries\.append\(f\'site:linkedin\.com/in/ "{keyword}" "{company}" \{loc_str\})', r'\1 {url_str}', text)
text = re.sub(r'(queries\.append\(f\'site:linkedin\.com/in/ \{kw_words\} "{company}" \{loc_str\})', r'\1 {url_str}', text)

# 5. Add URL logic to _search_vertex_ai
vertex_orig = '        loc_str = f\'"{location}"\' if location and not is_remote else ""\n        \n        # Build queries'
vertex_new = '        loc_str = f\'"{location}"\' if location and not is_remote else ""\n        url_str = f\'"{company_url}"\' if company_url else ""\n        \n        # Build queries'
text = text.replace(vertex_orig, vertex_new)

text = re.sub(r'(queries\.append\(f\'"Boston College" "{company}" \{loc_str\})', r'\1 {url_str}', text)
text = re.sub(r'(queries\.append\(f\'"{keyword}" "{company}" \{loc_str\})', r'\1 {url_str}', text)
text = re.sub(r'(queries\.append\(f\'\{kw_words\} "{company}" \{loc_str\})', r'\1 {url_str}', text)

# 6. Pass company_url in _verify_profile_with_llm calls inside the 3 search strategies
text = text.replace(
    'if not self._verify_profile_with_llm(content, company, keyword, is_alumni_check, jd_context=jd_context):',
    'if not self._verify_profile_with_llm(content, company, keyword, is_alumni_check, jd_context=jd_context, company_url=company_url):'
)

text = text.replace(
    'if not self._verify_profile_with_llm(raw_content, company, verify_keyword, is_alumni_check):',
    'if not self._verify_profile_with_llm(raw_content, company, verify_keyword, is_alumni_check, company_url=company_url):'
)

# 7. Pass company_url from _discover_employees down to _search_X
text = text.replace(
    'results = self._search_vertex_ai(company, keyword, domain_keywords, is_alumni_check, location, is_remote)',
    'results = self._search_vertex_ai(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url)'
)
text = text.replace(
    'results = self._search_tavily(company, keyword, domain_keywords, is_alumni_check, location, is_remote)',
    'results = self._search_tavily(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url)'
)
text = text.replace(
    'results = self._search_google_cse(company, keyword, domain_keywords, is_alumni_check, location, is_remote)',
    'results = self._search_google_cse(company, keyword, domain_keywords, is_alumni_check, location, is_remote, company_url)'
)

# 8. Pass company_url from wrapper methods down to _discover_employees
text = text.replace(
    'prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote)',
    'prefer_linkedin=prefer_linkedin, location=location, is_remote=is_remote, company_url=company_url)'
)

# 9. Inject URL into find_all_employees_broad
text = text.replace(
    'query = f\'site:linkedin.com/in/ "{company}"\'',
    'url_str = f\' "{company_url}"\' if company_url else ""\n        query = f\'site:linkedin.com/in/ "{company}"{url_str}\''
)

with open("discovery_api.py", "w") as f:
    f.write(text)
print("Discovery API successfully patched by AntiGravity!")
