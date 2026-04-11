import os
from dotenv import load_dotenv
from openai import OpenAI
from jd_parser import parse_job_description
from discovery_api import ContactDiscoverer
from email_generator import EmailGenerator

load_dotenv()

jd_text = """About the Team
The Safety Systems team is in need of a Technical Program Manager to streamline our full safety stack and integration of various safety research and mitigations into ChatGPT and our API. This role is critical for driving safe deployment of our new models, synthesizing inputs from multiple stakeholders — ranging across research, product, engineering, legal, and policy — and ensuring all the risks are effectively and properly monitored, mitigated, or resolved. 

About the Role
As a Safety Engineering TPM, you will be responsible for critical tasks ranging from tracking safety engineering progress and risk tables to overseeing critical data infrastructure programs, acting as the connective tissue to enhance the deployment of OpenAI’s safety system. Additionally, you will create and execute a compute roadmap for your team to ensure that our top priorities are resourced while taking advantage of new opportunities to make key safety infrastructure investments. Your primary focus will be to build a foundational layer to support the safety of all of our models and products.

This role is based in San Francisco, CA. We use a hybrid work model of 3 days in the office per week and offer relocation assistance to new employees.

In this role, you will:
Manage key risk areas and corresponding stakeholders.
Work directly with safety engineers, engineering managers, and product managers to build common safety infrastructure.
Manage data and compute infrastructure, including data residency and capacity planning.
Design and run key internal programs, including incident management and processes for regularly updating our safety mitigations.
Prioritize and manage a portfolio of infrastructure requests from other internal teams.

You might thrive in this role if you:
Have an undergraduate or graduate degree in computer science or computer engineering, or a demonstrated track record of engineering expertise. 
Have an extensive track record of successfully delivering high-profile, complex technical projects against tight deadlines.
Are technically adept, and have effectively partnered with engineering and fundamental research teams of the highest caliber.
Have expertise in designing and implementing simple, scalable processes that solve complex problems.
Are relentlessly resourceful and thrive in ambiguous, fast-paced environments.
Have strong knowledge of content integrity and moderation, including industry best practices and regulatory guidelines.
Have exceptional written and verbal communication skills.
Care about AGI safety."""

def run_trace():
    print("--- STARTING OPEN AI TRACE RUN ---")
    company = "Open AI"
    
    print("\n[1/4] Parsing Job Description...")
    jd_data = parse_job_description(jd_text)
    print(f"Extracted Phase 11 Fields:")
    print(f" - Primary Team: {jd_data.approximate_team_name}")
    print(f" - Cross Functional: {jd_data.cross_functional_teams}")
    print(f" - Implicit Challenge: {jd_data.implicit_challenge}")
    print(f" - Strategic Goal: {jd_data.strategic_goal}")
    print(f" - Niche Tech Stack: {jd_data.niche_tech_stack}")
    
    
    print("\n[2/4] Discovering Contacts (Verbose Mode)...")
    discoverer = ContactDiscoverer()
    
    all_targets = []
    
    print("\n>> SEARCHING FOR HIRING MANAGERS")
    hms = discoverer.find_hiring_manager(company, jd_data.approximate_team_name)
    for t in hms:
        t['persona'] = 'hiring_manager'
    all_targets.extend(hms)
    
    print("\n[3/4] Testing Single Email Generation Output...")
    if not all_targets:
        print("No targets found to test email generation!")
        return
        
    email_gen = EmailGenerator()
    test_target = all_targets[0]
    
    print(f"\n>> GENERATING EMAIL TRACE FOR {test_target['persona'].upper()} ({test_target['name']})")
    email_content = email_gen.generate_email(test_target['persona'], jd_data.model_dump(), test_target)
    
    print("\n=== FINAL EMAIL OUTPUT ===")
    print(f"Subject: {email_content['subject']}")
    print(f"\n{email_content['body']}")
    print("==========================\n")

if __name__ == "__main__":
    run_trace()
