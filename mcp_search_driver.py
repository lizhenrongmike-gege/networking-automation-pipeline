import os
import sys
import asyncio
import json
from typing import Dict, List, Optional
from openai import OpenAI
from mcp.client.stdio import stdio_client, StdioServerParameters
from mcp.client.session import ClientSession

class MCPSearchDriver:
    """Uses linkedin-scraper-mcp to natively search people on LinkedIn."""

    def __init__(self):
        self.client = OpenAI()

    def _build_search_query(self, company: str, keyword: str, is_alumni_check: bool = False) -> str:
        if is_alumni_check:
            # e.g., "Boston College" "Abnormal Security"
            return f'"Boston College" "{company}"'
        else:
            # Use raw keyword string because it could be "Director of Engineering"
            # It will result in native search: "Director of Engineering" "Abnormal Security"
            return f'"{keyword}" "{company}"'

    def _llm_parse_search_results(self, raw_text: str, keyword: str, company: str, is_alumni_check: bool) -> List[Dict]:
        """Parses the text output of `search_people` into structured profiles."""
        prompt = f"""
You are an expert resume and LinkedIn profile extraction engine.
I will provide raw text scraped directly from a LinkedIn native search query.
Extract as many distinct, valid people as you can find. 

Target Company: {company}
Target Role/Keyword: {keyword}
Looking for Alumni: {"Yes (Boston College)" if is_alumni_check else "No"}

For each person found, output ONLY a valid JSON object with a "results" array.
Fields per object in the array:
- "name": full name parsed without credentials (string)
- "first_name": string
- "last_name": string
- "title": current job title as shown in the search result (string)
- "company": {company} (string, static)
- "linkedin_url": the absolute URL (string, e.g. "https://www.linkedin.com/in/..."). This is critical.
- "city": location / city if present (string), otherwise "Unknown"

Ensure the "name" accurately represents the "first_name" + "last_name".
If it explicitly says "Past" or "Former" for this company, do not include them.

Raw Search Results Text:
{raw_text[:15000]}
"""
        try:
            response = self.client.chat.completions.create(
                model="gpt-4o-mini",
                temperature=0.0,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": "You output JSON arrays containing extracted contact dictionaries wrapped in a single object `{\"results\": [...] }`."},
                    {"role": "user", "content": prompt}
                ]
            )
            data = json.loads(response.choices[0].message.content)
            results = data.get("results", [])
            for res in results:
                res["state"] = "" # Backwards compatibility for discovery_api.py
            return results
        except Exception as e:
            print(f"   [MCP Search] LLM parsing error: {e}")
            return []

    async def _async_search(self, company: str, keyword: str, location: str, is_alumni_check: bool) -> List[Dict]:
        search_query = self._build_search_query(company, keyword, is_alumni_check)
        print(f"   [MCP Search] Executing native LinkedIn search for: {search_query}")
        
        env = os.environ.copy()
        env["PLAYWRIGHT_BROWSERS_PATH"] = "/Users/lizhenrong/.linkedin-mcp/patchright-browsers"

        server_params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "linkedin_mcp_server"],
            env=env
        )

        try:
            async with stdio_client(server_params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    
                    raw_text = None
                    for i in range(12):
                        try:
                            args = {"keywords": search_query}
                            if location:
                                args["location"] = location

                            result = await session.call_tool(
                                "search_people",
                                arguments=args
                            )
                            if getattr(result, "isError", False):
                                err_msg = "".join([getattr(c, "text", str(c)) for c in result.content])
                                if "background" in err_msg.lower() or "setup" in err_msg.lower():
                                    print("   [MCP Search] Setup in progress... waiting 10s.")
                                    await asyncio.sleep(10)
                                    continue
                                else:
                                    print(f"   [MCP Search] Tool Error: {err_msg}")
                                    break
                                    
                            raw_text = "\n".join([getattr(c, "text", str(c)) for c in result.content])
                            break
                        except Exception as e:
                            err_msg = str(e)
                            if "background" in err_msg.lower() or "setup" in err_msg.lower():
                                print("   [MCP Search] Setup in progress... waiting 10s.")
                                await asyncio.sleep(10)
                            else:
                                print(f"   [MCP Search] Exception: {e}")
                                break
                    
                    if not raw_text:
                        print("   [MCP Search] Failed to get search results.")
                        return []
                        
                    print(f"   [MCP Search] Received native payload. Parsing via LLM...")
                    structured = self._llm_parse_search_results(raw_text, keyword, company, is_alumni_check)
                    print(f"   [MCP Search] Found {len(structured)} verified profiles natively.")
                    return structured
        except Exception as e:
            print(f"   [MCP Search] Fatal error starting MCP server: {e}")
            return []

    def search_linkedin(self, company: str, keyword: str, location: str = "", is_alumni_check: bool = False) -> List[Dict]:
        return asyncio.run(self._async_search(company, keyword, location, is_alumni_check))

