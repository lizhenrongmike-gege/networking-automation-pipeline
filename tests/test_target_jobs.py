import os
import json
import pandas as pd

# Force MCP discovery on for this test, bypassing .env settings
os.environ["ENABLE_LINKEDIN_MCP_DISCOVERY"] = "true"

from discovery_api import ContactDiscoverer

def test_first_job():
    print("Reading target_jobs.xlsx...")
    try:
        df = pd.read_excel("target_jobs.xlsx")
        if df.empty:
            print("The spreadsheet is empty!")
            return
            
        first_row = df.iloc[0]
        company = str(first_row.get("Company", ""))
        role = str(first_row.get("Role", ""))
        
        print(f"Found Job: {role} at {company}")
        print("Starting Sandbox MCP Discovery Test for Hiring Manager...")
        discoverer = ContactDiscoverer()
        
        results = discoverer.find_hiring_manager(company, role)
        
        print("\n\n=== FINAL RESULT ===")
        print(json.dumps(results, indent=2))
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test_first_job()
