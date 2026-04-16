import os
from pydantic import BaseModel, Field
from typing import List
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

# We expect an OPENAI_API_KEY environment variable.
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

class JobDescriptionData(BaseModel):
    company_name: str = Field(description="The name of the company hiring for the position.")
    role_title: str = Field(description="The formal title of the job role (e.g., Senior Data Scientist).")
    approximate_team_name: str = Field(description="The likely team or department this role belongs to (e.g., Engineering, Data, Product, Marketing).")
    core_skills: List[str] = Field(description="A list of 3-5 core technical or soft skills required.")
    seniority: str = Field(description="Estimated seniority level (e.g., Entry, Mid, Senior, Lead, Manager).")
    domain_keywords: List[str] = Field(description="A list of 1-3 highly specific technical, domain, or product keywords to tightly bound our search (e.g., 'Value-based Care', 'SQL Pipelines', 'Episodes of Care').")
    strategic_goal: str = Field(description="The overarching project or business mission the role is expected to achieve (e.g., 'designing end-to-end AI solutions' or 'scaling backend infrastructure for millions of users').")
    implicit_challenge: str = Field(description="The underlying pain point or bottleneck the team might be facing, inferred from agitation-heavy phrasing like 'scale', 'bottlenecks', 'human-in-the-loop', or 'technical debt'. Keep it to one short sentence.")
    niche_tech_stack: List[str] = Field(description="Specific, rare, or high-value frameworks/tools mentioned (e.g., 'LangGraph', 'MCP', 'Kubernetes'). Ignore ubiquitous tools like Slack or Git unless central to the role.")
    cross_functional_teams: List[str] = Field(description="Adjacent teams or departments this role will collaborate with (e.g., Marketing, Legal, Sales Ops). Extract from 'Who you will work with' sections.")
    location: str = Field(description="The geographic location of the role (e.g., 'San Francisco, CA', 'New York', 'London'). If not mentioned, output an empty string.")
    is_remote: bool = Field(description="Set to true if the role is explicitly described as remote, anywhere, or work from home.")
    team_keyword: str = Field(default="", description=(
        "Best search term for the PRIMARY team this role sits on. "
        "Use the abbreviation if one exists (e.g., 'GTM', 'RevOps', 'CS'). "
        "For single-word teams use the word itself (e.g., 'Marketing', 'Engineering'). "
        "For multi-word teams use the full phrase (e.g., 'Customer Support', 'Product Marketing'). "
        "The team is determined by where this role SITS organizationally, not by suffix words "
        "like 'Engineer' or 'Analyst' in the title. A 'GTM Engineer' sits on the GTM team, "
        "not the Engineering team."
    ))
    team_keyword_2: str = Field(default="", description=(
        "Second-best search variant for the primary team. "
        "If team_keyword is an abbreviation, this is the expanded form (e.g., 'Go-to-Market' for 'GTM'). "
        "If team_keyword is already a full word (e.g., 'Marketing'), repeat it here. "
        "If team_keyword is a multi-word phrase (e.g., 'Customer Support'), put the individual words unjoined here (e.g., 'Customer Support' again — the search layer handles quoting)."
    ))
    has_abbreviation: bool = Field(default=False, description=(
        "True if team_keyword is an abbreviation that has a longer expanded form "
        "(e.g., GTM→Go-to-Market, RevOps→Revenue Operations, CS→Customer Success). "
        "False if the team name has no standard abbreviation (e.g., Marketing, Engineering, AI)."
    ))
    role_inferred_team: str = Field(default="", description=(
        "Fallback team name inferred purely from the role title, ignoring the rest of the JD. "
        "Strip role suffixes (Engineer, Manager, Analyst, Specialist, etc.) and infer the team. "
        "Examples: 'Forward Deployed Engineer' → 'Engineering', "
        "'Growth Marketing Manager' → 'Growth Marketing', 'Agentic Operator' → 'AI'."
    ))

def parse_job_description(jd_text: str) -> JobDescriptionData:
    """
    Takes in the raw text of a job description and uses OpenAI to extract
    structured metadata about the role.
    """
    
    response = client.beta.chat.completions.parse(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": (
                "You are an elite technical recruiter and B2B sales strategist analyzing job descriptions. "
                "Extract highly accurate structured data. Pay special attention to implicit team challenges, "
                "strategic goals, niche tools, and cross-functional collaborations.\n\n"
                "TEAM EXTRACTION RULES (for team_keyword, team_keyword_2, has_abbreviation):\n"
                "1. Find every mention of '{X} team' or 'team of {X}' in the JD.\n"
                "2. Classify each as PRIMARY or CROSS_FUNCTIONAL:\n"
                "   - PRIMARY signals: 'join our', 'part of the', 'sits within', 'reporting to the', "
                "'about the', 'on the', 'hired into', 'building the', or the job title contains X.\n"
                "   - CROSS_FUNCTIONAL signals: 'work with the', 'collaborate with', 'partner with', "
                "'support the', 'interface with', 'across'.\n"
                "3. The job title containing X is the STRONGEST primary signal. "
                "A 'GTM Engineer' sits on the GTM team, not Engineering.\n"
                "4. From the PRIMARY set, pick the one closest to the job title.\n"
                "5. If no '{X} team' pattern exists, infer from the job title by stripping "
                "suffixes like Engineer, Manager, Analyst, Specialist, Coordinator, Consultant.\n"
                "6. For role_inferred_team: independently infer team from the role title alone, "
                "as a fallback signal."
            )},
            {"role": "user", "content": f"Parse the following Job Description:\n\n{jd_text}"}
        ],
        response_format=JobDescriptionData,
        temperature=0.1
    )
    
    return response.choices[0].message.parsed

if __name__ == "__main__":
    sample_jd = """
    About Instacart
    We are looking for a Strategic Finance Analyst on the Ads Revenue team. You will be reporting to the Director of Strategic Finance.
    You will need SQL, financial modeling, and Python skills.
    We are based in San Francisco.
    """
    print("Testing JD Parser...")
    try:
        parsed = parse_job_description(sample_jd)
        print(f"Company: {parsed.company_name}")
        print(f"Role: {parsed.role_title}")
        print(f"Team: {parsed.approximate_team_name}")
        print(f"Skills: {parsed.core_skills}")
        print(f"Seniority: {parsed.seniority}")
        print(f"Domain Keywords: {parsed.domain_keywords}")
        print(f"\n--- B2B Intelligence ---")
        print(f"Strategic Goal: {parsed.strategic_goal}")
        print(f"Implicit Challenge: {parsed.implicit_challenge}")
        print(f"Niche Tech: {parsed.niche_tech_stack}")
        print(f"Cross-Functional Teams: {parsed.cross_functional_teams}")
        print(f"Location: {parsed.location} (Remote: {parsed.is_remote})")
    except Exception as e:
        print(f"API Error (Did you set OPENAI_API_KEY?): {e}")
