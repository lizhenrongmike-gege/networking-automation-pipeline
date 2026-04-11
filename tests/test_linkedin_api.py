import os
from linkedin_enricher import LinkedInEnricher

def main():
    print("Testing LinkedIn Enricher API...")
    enricher = LinkedInEnricher(rate_limit_seconds=1.0)
    
    # Try enriching a common profile to see if it hits a challenge
    profile = enricher.enrich_profile("https://www.linkedin.com/in/williamhgates")
    print("\nResult:")
    if profile:
        print(f"Success! Name: {profile['full_name']}")
        print(f"Headline: {profile['headline']}")
    else:
        print("Enrichment failed or returned None. Check output for CHALLENGE errors.")

if __name__ == "__main__":
    main()
