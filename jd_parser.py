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

def parse_job_description(jd_text: str) -> JobDescriptionData:
    """
    Takes in the raw text of a job description and uses OpenAI to extract
    structured metadata about the role.
    """
    
    response = client.beta.chat.completions.parse(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": "You are an elite technical recruiter and B2B sales strategist analyzing job descriptions. Extract highly accurate structured data. Pay special attention to implicit team challenges, strategic goals, niche tools, and cross-functional collaborations that can be used for highly targeted cold outreach."},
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
