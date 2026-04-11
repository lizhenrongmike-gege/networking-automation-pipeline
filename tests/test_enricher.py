import json
from linkedin_enricher import LinkedInEnricher

contacts = [
    {
        "name": "Daniel Sticker", 
        "linkedin_url": "https://www.linkedin.com/in/stickerdaniel/"
    }
]

print("Starting Sandbox Enrichment Test...")
enricher = LinkedInEnricher()
result = enricher.enrich_contacts(contacts)

print("\n\n=== FINAL RESULT ===")
print(json.dumps(result, indent=2))
