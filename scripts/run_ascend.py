import os
import time
from dotenv import load_dotenv
from openai import OpenAI
from jd_parser import parse_job_description
from discovery_api import ContactDiscoverer
from email_generator import EmailGenerator
from gmail_scheduler import DraftScheduler

load_dotenv()

jd_ascend = """Solutions Engineer
San Francisco
What We Do
Ascend is transforming the $10T global insurance industry by combining AI automation with embedded fintech. 

While insurance represents 7.2% of global GDP, outdated financial infrastructure like PDFs, emails, and manual reconciliation continues to slow the industry down. Ascend is the first and market-leading finance automation platform built specifically for insurance, driving the industry’s rapid digital transformation.

In just five years:

Trusted by thousands of insurance businesses nationwide

Processes billions in transactions annually, growing 200%+ YoY

Built a world-class team of 70+ across San Francisco and Columbus

How We Do It
Ascend automates the insurance financial lifecycle, from collections to disbursements. We streamline operations and drive real profitability.

AI is rapidly driving the cost of software down, opening the door to faster innovation and broader access. At the same time, it is shifting where value is created. The strongest companies embed directly into financial workflows, capturing value at the point where money moves.

Ascend brings AI and fintech together to automate financial operations inside the transaction itself. Customers do not just adopt software. They unlock powerful financial efficiency with a proven 5-7x return on investment.

Why We Do It
Insurance is a $10T+ industry running on legacy systems. AI alone won’t fix it, but AI-powered automation embedded into payments and transactions will.

Ascend’s mission is to become the leading financial automation platform for insurance by 2030—powering the entire industry’s financial operations while transforming the way trillions of dollars move.

Your Role
Ascend is hiring a Solutions Engineer (Contract) to take full ownership of a critical AI-driven data extraction workflow. You’ll shape how automation powers the insurance industry—improving accuracy, scalability, and customer experience at every step.

You’ll dive deep into complex data problems, fine-tune prompts, and refine systems that power the automation layer behind Ascend’s financial infrastructure. This role is a mix of hands-on problem-solving, experimentation, and collaboration with Product, Operations, and Engineering teams to make our automation more reliable and intelligent.

This is a contract role based on-site at our San Francisco office, 40 hours per week for six months. 

Responsibilities
Own and optimize prompt logic
Identify and resolve data extraction issues using prompt engineering and analytical problem-solving.
Design systems that enable scalable, high-accuracy iteration on prompt workflows.
Technical implementation & tooling
Partner with internal teams to improve testing, monitoring, and refinement processes.
Support new customer and organization onboarding through internal tooling improvements.
Provide feedback and insights to shape the broader product roadmap.
Customer & stakeholder collaboration
Work closely with internal and external users to gather context, troubleshoot challenges, and deliver consistent, high-quality results.
Quality assurance & reporting
Track and analyze extraction accuracy metrics, uncovering trends and root causes.
Recommend process improvements to reduce manual work over time.
Build reusable playbooks and prompt strategies to support future automation efforts.
Why This Role Matters
This is a chance to own a critical piece of Ascend’s AI-powered automation systems and see your work directly impact product performance, customer satisfaction, and company growth.

You’ll thrive here if you love solving tough technical problems, moving quickly, and building systems that scale intelligently. This role is perfect for someone who operates at the intersection of data, engineering, and product thinking—and takes pride in turning complexity into clarity.

What We’re Looking For
Exceptional analytical and critical thinking skills, with a track record of breaking down complex problems into actionable solutions.
Experience with AI-powered document processing, prompt engineering, or data extraction workflows.
Proven ability to work with large, unstructured datasets to identify patterns and improve accuracy.
Strong communication skills, with the ability to translate technical concepts for both technical and non-technical audiences.
Bonus: Familiarity with large language models (LLMs) and their applications in automation or data systems.
Contract Details
Location: On-site in San Francisco (SoMa)
Schedule: Full-time, 40 hours per week
Type: Contract (6 months) with full time conversion
Compensation: $35-45 per hour
Benefits Note: Healthcare Coverage, 401k, and leave are not included until converted to full time
"""

class ObservableDiscoverer(ContactDiscoverer):
    def _verify_profile_with_llm(self, raw_content: str, company: str, keyword: str, is_alumni_check: bool = False, jd_context: str = "") -> bool:
        print("\n" + "="*80)
        print(f"🕵️  LLM VERIFIER EVALUATING SNIPPET FOR: {company} | {keyword}")
        print("="*80)
        print("RAW SNIPPET FEED:")
        print(f"```text\n{raw_content}\n```")
        print("="*80)
        
        result = super()._verify_profile_with_llm(raw_content, company, keyword, is_alumni_check, jd_context)
        print(f"🤖 LLM VERDICT: {'✅ ACCEPTED' if result else '❌ REJECTED'}")
        print("="*80 + "\n")
        return result

    def _discover_employees(self, company: str, keyword: str, domain_keywords=None, is_alumni_check=False, prefer_linkedin=False, location="", is_remote=False):
        print(f"\n[OBSERVABILITY HOOK] Computing parallel search results for '{keyword}'...")
        
        # We manually intercept the routing algorithm to force both engines to 
        # run strictly for demonstrative/observability purposes without the LLM gatekeeper mutating the lists.
        print("\n--- 🔍 TAVILY RAW UNVERIFIED RESULTS ---")
        tavily_raw = super()._search_tavily(company, keyword, domain_keywords, is_alumni_check, location, is_remote)
        for idx, t in enumerate(tavily_raw):
            print(f"  {idx+1}. {t.get('name')}: {t.get('title')} | Link: {t.get('linkedin_url')}")
            
        print("\n--- 🔍 VERTEX AI RAW UNVERIFIED RESULTS ---")
        vertex_raw = super()._search_vertex_ai(company, keyword, domain_keywords, is_alumni_check, location, is_remote)
        if not vertex_raw:
            print("  [Vertex] Found 0 results or API misconfigured.")
        for idx, v in enumerate(vertex_raw):
            print(f"  {idx+1}. {v.get('name')}: {v.get('title')} | Link: {v.get('linkedin_url')}")
            
        print("\n[ROUTER] Returning to standard routed workflow & ML gatekeeper...")
        return super()._discover_employees(company, keyword, domain_keywords, is_alumni_check, prefer_linkedin, location, is_remote)


def main():
    print("--- Starting Observable Pipeline for Ascend ---")
    discoverer = ObservableDiscoverer()
    email_gen = EmailGenerator()
    scheduler = DraftScheduler()
    
    os.makedirs("drafts", exist_ok=True)
    company = "Ascend"
    
    print("\n[1/4] Parsing Job Description...")
    jd_data = parse_job_description(jd_ascend)
    jd_data.company_name = company
    print(f"Extracted Role: {jd_data.role_title} at {jd_data.company_name} (Team: {jd_data.approximate_team_name})")
    
    prefer_linkedin = False
    
    print("\n[2/4] Discovering Relevant Contacts...")
    
    # We will just run Hiring Manager to keep log clear
    managers = discoverer.find_hiring_manager(jd_data.company_name, jd_data.approximate_team_name, jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote)
    
    all_targets = []
    seen_urls = set()
    
    for m in managers:
        url = m.get('linkedin_url', '')
        if url and url not in seen_urls:
            m['persona'] = 'hiring_manager'
            all_targets.append(m)
            seen_urls.add(url)
            
    print(f"Discovered {len(all_targets)} strictly verified, unique contacts.")

    print("\n[3/4] Generating Personalized Emails...")
    generated_count = 0
    for target in all_targets:
        if not target.get("email"):
            print(f"Skipping {target.get('name')} - No email found.")
            continue
            
        print(f"-> Drafting email for {target.get('name')} ({target.get('persona')})")
        
        # Provide JD Dump + Target Dictionary
        email_content = email_gen.generate_email(target['persona'], jd_data.model_dump(), target)
        
        # Pass to Gmail Scheduler. Resume attach logic is omitted to isolate the test scope.
        draft_id = scheduler.create_draft(target.get('email'), email_content['subject'], email_content['body'], target.get('state'), None)
        if draft_id:
            print(f"   [Success] Draft {draft_id} created in Gmail.")
            generated_count += 1
        else:
            print(f"   [Dry Run] Gmail auth missing/failed, writing to local file instead.")
            safe_name = target['name'].replace(' ', '_').replace('/', '_')
            draft_path = os.path.join("drafts", f"draft_Ascend_{safe_name}.txt")
            with open(draft_path, "w", encoding='utf-8') as f_out:
                f_out.write(f"TO: {target.get('email')}\nSUBJECT: {email_content['subject']}\n\n{email_content['body']}")
            generated_count += 1
            
        print("   [Rate Limit Defense] Sleeping for 4 seconds...")
        time.sleep(4)
            
    print("\n[4/4] Pipeline Complete!")
    print(f"Successfully drafted {generated_count} emails for Ascend.")

if __name__ == "__main__":
    main()
