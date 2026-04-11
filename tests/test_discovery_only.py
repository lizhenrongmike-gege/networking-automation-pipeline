import os
from jd_parser import parse_job_description
from discovery_api import ContactDiscoverer

jd_pinterest = """About Pinterest:
Millions of people around the world come to our platform to find creative ideas, dream about new possibilities and plan for memories that will last a lifetime. At Pinterest, we’re on a mission to bring everyone the inspiration to create a life they love, and that starts with the people behind the product.

Discover a career where you ignite innovation for millions, transform passion into growth opportunities, celebrate each other’s unique experiences and embrace the flexibility to do your best work. Creating a career you love? It’s Possible.

At Pinterest, AI isn't just a feature, it's a powerful partner that augments our creativity and amplifies our impact, and we’re looking for candidates who are excited to be a part of that. To get a complete picture of your experience and abilities, we’ll explore your foundational skills and how you collaborate with AI.

We're building a new capability at Pinterest: embedding AI-native engineering directly inside our business functions. The AI Solutions Engineer will partner with teams across Marketing, Finance, Sales, HR, Legal, and other functions to surface high-value automation opportunities, then design and ship the AI-powered tools that bring those opportunities to life.

This is a hands-on, mid-level software engineering role for someone who is equally comfortable reading a business process flowchart and writing production-grade Python. You'll work end-to-end — from discovery and scoping through prototyping, launch, and iteration — using the latest agentic frameworks, tool-calling patterns, and responsible AI practices.

What you'll do:
Discover and scope AI opportunities: Partner with internal teams across corporate functions to understand their workflows, pain points, and goals, and identify high‑value AI/automation opportunities. Map and improve business processes: document current workflows, identify bottlenecks, and propose AI‑enabled changes that deliver clear business outcomes (e.g., time or cost savings, improved quality or compliance).
Design end-to-end AI solutions: Design and implement AI‑enabled tools and workflows that integrate with existing systems and data sources, and that are intuitive for non‑technical users.
Build and ship production-quality software: Write clean, maintainable code and tests. Use standard CI/CD and environment practices. Implement logging, monitoring, and basic guardrails so we can understand and improve performance, quality, cost, and reliability over time.

What we're looking for:
Software engineering foundation. A CS, Engineering, Data Science, or related degree (or equivalent experience), with demonstrated ability to build and operate production systems — backend services, internal tools, integrations, or data applications.
Hands-on AI and automation delivery. You've shipped AI-powered or automation-driven solutions in a real environment.
Agentic AI literacy. You understand how modern agentic systems are constructed — the difference between local and remote agents, how MCP works, what Agent Skills and Hooks are for.
System design and architecture thinking. You can sketch a data flow, reason about integration points, evaluate trade-offs between approaches, and design for failure.

Preferred Qualifications
Practical experience with agentic frameworks such as LangGraph, Claude Agent SDK, or comparable tooling
Familiarity with MCP server design — including building, deploying, and securing MCP-compliant tool servers.
Experience with RAG (Retrieval-Augmented Generation) pipelines, vector databases, or enterprise search integrations.
"""

jd_spiral_scout = """JD2: AI Solutions Engineer
Spiral Scout is an AI-native international software development company where innovation meets high-performance engineering. Our team architects the future of digital ecosystems by combining deep-rooted expertise in custom web and mobile design with cutting-edge Generative AI. This approach allows us to bridge the gap between traditional software excellence and the next generation of AI-first development.

We are seeking an AI Solutions Engineer to design and implement AI-powered solutions and intelligent workflows that solve complex client challenges. In this role, you will be responsible for the entire lifecycle of AI-driven systems - from interpreting ambiguous requirements to deploying production-ready solutions. You will leverage our proprietary AI platform, Wippy, as a core component of your toolkit to accelerate delivery. We value engineers who prioritize functional execution and rapid iteration over prolonged theoretical planning.

What You Will Do
Architect AI Systems: Design and build end-to-end AI agents and workflows tailored to specific client needs.
Solution Implementation: Utilize the Wippy platform and modern LLM frameworks to implement and scale AI-driven automation.
Backend Integration: Develop and maintain the backend logic, APIs, and data flows required to support AI architectures.
Rapid Prototyping: Transition from concept to a functional prototype within hours to validate technical approaches and logic.
Requirement Translation: Interpret ambiguous client needs and translate them into reliable, working AI-powered solutions.
End-to-End Ownership: Take full accountability for tasks from the initial ideation phase through to deployment and client-side integration.

Required Skills & Expertise
AI Orchestration: Hands-on experience building AI agents and LLM-based workflows in production environments.
Backend Engineering: Strong command of backend engineering, including asynchronous processing, integrations, and data flow design.
Prototyping Proficiency: Demonstrated ability to rapidly build and test solutions under tight deadlines.
Modern Tooling: Practical experience with AI-assisted development tools (e.g., Cursor, Claude, or GitHub Copilot).
Infrastructure: Ability to work with cloud environments and manage the deployment of solutions independently.
Language: Professional English proficiency (B2+ or C1 level).
Experience Level: Senior-level expertise is preferred.

Mindset
Self-Directed Execution: You are capable of driving a problem to a solution independently, without the need for step-by-step guidance.
Technical Accountability: You understand the direct impact of your work on client delivery and project timelines.
Experimental Approach: You actively explore and experiment with new technologies on your own initiative.
Resilience under Ambiguity: You remain effective and focused even when project requirements are not fully defined.
Bias for Action: You prefer the process of building, testing, and iterating over prolonged theoretical planning.
"""

def _detect_small_company(company: str, jd_text: str) -> bool:
    from openai import OpenAI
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

def test_jds():
    discoverer = ContactDiscoverer()

    jds = [
        ("Pinterest", jd_pinterest),
        ("Spiral Scout", jd_spiral_scout)
    ]

    for company, jd_text in jds:
        print(f"\n=========================================")
        print(f"Processing Job for: {company}")
        print(f"=========================================")
        print("\n[Stage 1] Parsing Job Description...")
        jd_data = parse_job_description(jd_text)
        jd_data.company_name = company
        print(f"Extracted Role: {jd_data.role_title} at {jd_data.company_name} (Team: {jd_data.approximate_team_name})")
        
        prefer_linkedin = _detect_small_company(company, jd_text)
        
        print("\n[Stage 2] Discovering & Verifying Relevant Contacts...")
        
        managers = discoverer.find_hiring_manager(jd_data.company_name, jd_data.approximate_team_name, jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote)
        recruiters = discoverer.find_recruiter(jd_data.company_name, jd_data.approximate_team_name, jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote)
        bridge_contacts = discoverer.find_bridge_contact(jd_data.company_name, jd_data.approximate_team_name, getattr(jd_data, 'cross_functional_teams', []), jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote)
        alumni = discoverer.find_bc_alumni(jd_data.company_name, jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote)
        peers = discoverer.find_senior_ic(jd_data.company_name, jd_data.role_title.replace("Senior", "").strip(), jd_data.domain_keywords, prefer_linkedin=prefer_linkedin, location=jd_data.location, is_remote=jd_data.is_remote)
        
        all_targets = []
        seen_urls = set()
        
        for pool, label in [(managers, "hiring_manager"), (recruiters, "recruiter"), (bridge_contacts, "bridge_contact"), (alumni, "bc_alumni"), (peers, "senior_ic")]:
            for p in pool:
                url = p.get('linkedin_url', '')
                if url and url not in seen_urls:
                    p['persona'] = label
                    all_targets.append(p)
                    seen_urls.add(url)
                    
        # Fallback broad search
        if len(all_targets) < 5:
            print(f"\n   [Auto-Detect] Phase 1 found only {len(all_targets)} contacts. Triggering Phase 2 broad search to hit target volume...")
            broad_targets = discoverer.find_all_employees_broad(company, jd_text[:500], location=jd_data.location, is_remote=jd_data.is_remote)
            for t in broad_targets:
                url = t.get('linkedin_url', '')
                if url and url not in seen_urls:
                    t['persona'] = 'broad_employee'
                    all_targets.append(t)
                    seen_urls.add(url)
                    
        if len(all_targets) > 10:
            print(f"\nLimiting to top 10 discovered targets (found {len(all_targets)} total).")
            del all_targets[10:]
            
        print(f"\n✅ Discovered {len(all_targets)} strictly verified, unique contacts for {company}:")
        for idx, t in enumerate(all_targets):
            print(f"  {idx+1}. {t.get('name')} | {t.get('title')} | Persona: {t.get('persona')} | Email: {t.get('email')} | URL: {t.get('linkedin_url')}")

if __name__ == "__main__":
    test_jds()
