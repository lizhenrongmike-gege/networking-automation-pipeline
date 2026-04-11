import os
# Force MCP discovery on for this test, bypassing .env settings
os.environ["ENABLE_LINKEDIN_MCP_DISCOVERY"] = "true"

import json
from discovery_api import ContactDiscoverer

print("Starting Sandbox MCP Discovery Test...")
discoverer = ContactDiscoverer()

# Find a Hiring Manager
results = discoverer.find_hiring_manager("Instacart", "Data Science")

print("\n\n=== FINAL RESULT ===")
print(json.dumps(results, indent=2))
