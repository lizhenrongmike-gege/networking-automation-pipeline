import os
import json
import time
from datetime import datetime
import zoneinfo
from gmail_auth import get_gmail_service

def run_dispatcher():
    queue_file = "drafts_queue.json"
    if not os.path.exists(queue_file):
        print(f"Queue file {queue_file} not found. Ensure main.py has run and generated drafts.")
        return

    service = get_gmail_service()
    if not service:
        print("Failed to authenticate with Gmail.")
        return

    print("Dispatcher standing by. Monitoring drafts_queue.json for scheduled sends...")

    while True:
        try:
            with open(queue_file, 'r') as f:
                queue = json.load(f)
        except Exception as e:
            time.sleep(60)
            continue

        updated = False
        now = datetime.now(zoneinfo.ZoneInfo("UTC"))
        
        for item in queue:
            if item.get("status") == "pending":
                try:
                    send_time = datetime.fromisoformat(item["scheduled_send"])
                    if now >= send_time:
                        print(f"\nTime to send! Dispatching draft {item['draft_id']} to {item['to_email']}...")
                        service.users().drafts().send(userId='me', body={'id': item['draft_id']}).execute()
                        item["status"] = "sent"
                        updated = True
                        print(f"   [Success] Sent.")
                except Exception as e:
                    print(f"   [Error] Failed to send draft {item.get('draft_id', 'Unknown')}: {e}")
                    item["status"] = "failed"
                    item["error"] = str(e)
                    updated = True
        
        if updated:
            with open(queue_file, 'w') as f:
                json.dump(queue, f, indent=4)
                
        time.sleep(60) # check every minute

if __name__ == "__main__":
    print("Starting Dispatcher daemon...")
    run_dispatcher()
