import os
import json
import yaml

def condense_career_ledger():
    ledger_path = "/Users/lizhenrong/Downloads/resume_tailoring_skill/career_ledger.yaml"
    out_path = "/Users/lizhenrong/Downloads/networking_automatic_workflow/networking_metrics.json"
    
    print(f"Reading massive Career Ledger from: {ledger_path}")
    
    try:
        with open(ledger_path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
    except Exception as e:
        print(f"Error loading YAML: {e}")
        return

    metrics_array = []
    
    # Process work experiences
    for xp in data.get('work_experience', []):
        role_name = f"{xp.get('title')} at {xp.get('company')}"
        for ach in xp.get('achievements', []):
            action = ach.get('action')
            metric = ach.get('metric')
            outcome = ach.get('outcome')
            
            # Only keep achievements that actually have quantified metrics or outcomes
            if action and (metric or outcome):
                metrics_array.append({
                    "role_context": role_name,
                    "action": action,
                    "metric": metric,
                    "outcome": outcome
                })
                
    # Process independent projects
    for proj in data.get('independent_projects', []):
        proj_name = f"Independent Project: {proj.get('title')}"
        for ach in proj.get('achievements', []):
            action = ach.get('action')
            metric = ach.get('metric')
            outcome = ach.get('outcome')
            
            if action and (metric or outcome):
                metrics_array.append({
                    "role_context": proj_name,
                    "action": action,
                    "metric": metric,
                    "outcome": outcome
                })

    print(f"Successfully extracted {len(metrics_array)} quantified achievements.")
    
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(metrics_array, f, indent=2)
        
    print(f"Metrics saved to -> {out_path}")
    
if __name__ == "__main__":
    condense_career_ledger()
