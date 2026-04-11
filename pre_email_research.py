"""
Pre-Email Research Module
Runs Tavily web searches to gather recipient-specific and company-specific
intelligence BEFORE email generation, so the LLM has real facts to personalize with.
"""

import os
import requests
from openai import OpenAI
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()

TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))


class ResearchBrief(BaseModel):
    recipient_detail: str = Field(
        default="",
        description="A specific, usable fact about the recipient: article they wrote, talk they gave, project they led, award, etc. Empty string if nothing found."
    )
    company_news: str = Field(
        default="",
        description="Recent company news: funding round, product launch, acquisition, hiring push, earnings. Empty string if nothing found."
    )
    team_context: str = Field(
        default="",
        description="Any detail about the recipient's team, department, or recent initiative. Empty string if nothing found."
    )


class PreEmailResearcher:
    """Runs lightweight Tavily searches to gather personalization intel before email generation."""

    def research_recipient(self, recipient_name: str, company: str) -> dict:
        """
        Search for recipient-specific and company-specific intel.
        Returns a dict with keys: recipient_detail, company_news, team_context.
        All values default to empty strings if nothing useful is found.
        """
        if not TAVILY_API_KEY:
            print("   [Pre-Email Research] TAVILY_API_KEY not set — skipping research.")
            return {"recipient_detail": "", "company_news": "", "team_context": ""}

        raw_snippets = []

        # Query 1: Recipient-specific search
        recipient_snippets = self._tavily_search(
            f'"{recipient_name}" "{company}"',
            max_results=3
        )
        if recipient_snippets:
            raw_snippets.append(f"=== RECIPIENT SEARCH: {recipient_name} at {company} ===")
            raw_snippets.extend(recipient_snippets)

        # Query 2: Company news search
        company_snippets = self._tavily_search(
            f'"{company}" news 2025 2026',
            max_results=3
        )
        if company_snippets:
            raw_snippets.append(f"=== COMPANY NEWS: {company} ===")
            raw_snippets.extend(company_snippets)

        if not raw_snippets:
            print(f"   [Pre-Email Research] No results found for {recipient_name} at {company}.")
            return {"recipient_detail": "", "company_news": "", "team_context": ""}

        # Distill raw snippets into structured research brief via LLM
        return self._distill_research(recipient_name, company, "\n\n".join(raw_snippets))

    def _tavily_search(self, query: str, max_results: int = 3) -> list:
        """Run a single Tavily search and return a list of title+content snippet strings."""
        url = "https://api.tavily.com/search"
        payload = {
            "api_key": TAVILY_API_KEY,
            "query": query,
            "search_depth": "basic",
            "include_answer": False,
            "max_results": max_results
        }
        try:
            response = requests.post(url, json=payload, timeout=15)
            response.raise_for_status()
            data = response.json()

            snippets = []
            for res in data.get("results", []):
                title = res.get("title", "")
                content = res.get("content", "")
                if title or content:
                    snippets.append(f"Title: {title}\nContent: {content[:500]}")
            return snippets
        except Exception as e:
            print(f"   [Pre-Email Research] Tavily error: {e}")
            return []

    def _distill_research(self, recipient_name: str, company: str, raw_text: str) -> dict:
        """Use LLM to extract structured personalization intel from raw search results."""
        prompt = f"""You are a research assistant preparing personalization intel for a cold outreach email.

Given the search results below about {recipient_name} at {company}, extract ONLY verifiable, specific facts.

RULES:
- recipient_detail: ONE specific fact about the PERSON (article they wrote, project they led, talk they gave, promotion, award). Must be attributable to this specific person, not just anyone at the company. Return empty string if nothing person-specific is found.
- company_news: ONE recent, specific company event (funding, product launch, acquisition, partnership, earnings milestone). Must be from 2024-2026. Return empty string if nothing recent/specific is found.
- team_context: ONE detail about the person's team or department (recent hire, team growth, product they shipped). Return empty string if nothing found.

DO NOT fabricate or infer details. If the search results don't contain useful information, return empty strings.

SEARCH RESULTS:
{raw_text[:3000]}"""

        try:
            response = client.beta.chat.completions.parse(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "Extract specific, verifiable facts from search results. Never fabricate. Return empty strings when unsure."},
                    {"role": "user", "content": prompt}
                ],
                response_format=ResearchBrief,
                temperature=0.0
            )
            result = response.choices[0].message.parsed
            brief = {
                "recipient_detail": result.recipient_detail,
                "company_news": result.company_news,
                "team_context": result.team_context,
            }

            # Log what we found
            found = [k for k, v in brief.items() if v]
            if found:
                print(f"   [Pre-Email Research] Found intel: {', '.join(found)}")
            else:
                print(f"   [Pre-Email Research] Search returned results but no usable intel for {recipient_name}.")
            return brief
        except Exception as e:
            print(f"   [Pre-Email Research] LLM distillation error: {e}")
            return {"recipient_detail": "", "company_news": "", "team_context": ""}


if __name__ == "__main__":
    print("Testing Pre-Email Research\n")
    researcher = PreEmailResearcher()

    test_cases = [
        ("Jane Park", "Instacart"),
        ("Sarah Chen", "Google"),
    ]

    for name, company in test_cases:
        print(f"\n{'='*50}")
        print(f"Researching: {name} at {company}")
        print(f"{'='*50}")
        brief = researcher.research_recipient(name, company)
        for key, value in brief.items():
            print(f"  {key}: {value if value else '(empty)'}")
