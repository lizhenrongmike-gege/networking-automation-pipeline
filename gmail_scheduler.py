import base64
import json
import os
import mimetypes
from datetime import datetime, timedelta
import zoneinfo
from typing import Optional
from email.message import EmailMessage
from gmail_auth import get_gmail_service

def estimate_timezone(state: str) -> str:
    """Very naive timezone estimator. Enhancements can be made."""
    if not state:
        return 'America/Los_Angeles' # Fallback PST
    
    state = state.upper()
    pst_states = ['CA', 'WA', 'OR', 'NV']
    mst_states = ['CO', 'UT', 'AZ', 'NM', 'WY', 'MT', 'ID']
    cst_states = ['TX', 'IL', 'MN', 'WI', 'IA', 'MO', 'AR', 'MS', 'AL', 'LA', 'OK', 'KS', 'NE', 'SD', 'ND']
    
    if state in pst_states: return 'America/Los_Angeles'
    if state in mst_states: return 'America/Denver'
    if state in cst_states: return 'America/Chicago'
    
    return 'America/New_York' # East coast heavy assumption

class DraftScheduler:
    def __init__(self):
        self.service = get_gmail_service()
        self.queue_file = "drafts_queue.json"

    def create_draft(self, to_email: str, subject: str, body: str, target_state: str, resume_path: Optional[str] = None) -> str:
        """Creates a Gmail draft and tracks its intended send time."""
        if not self.service:
            print("Failed to authenticate with Gmail.")
            return None

        # Build Email
        message = EmailMessage()
        message['To'] = to_email
        message['From'] = 'me'
        message['Subject'] = subject
        message.set_content(body)
        
        if resume_path and os.path.exists(resume_path):
            ctype, encoding = mimetypes.guess_type(resume_path)
            # Pyre type fixing:
            ctype = ctype or 'application/octet-stream'
            maintype, subtype = ctype.split('/', 1)
            with open(resume_path, 'rb') as fp:
                msg_data = fp.read()
            message.add_attachment(msg_data, maintype=maintype, subtype=subtype, filename=os.path.basename(resume_path))

        encoded_message = base64.urlsafe_b64encode(message.as_bytes()).decode()
        create_message = {'message': {'raw': encoded_message}}
        
        try:
            draft = self.service.users().drafts().create(userId="me", body=create_message).execute()
            
            # Calculate next day 8 AM in target timezone
            tz_str = estimate_timezone(target_state)
            tz = zoneinfo.ZoneInfo(tz_str)
            now = datetime.now(tz)
            
            # If it's already past 8 AM or very close, schedule for tomorrow
            send_date = now.replace(hour=8, minute=0, second=0, microsecond=0)
            if now.hour >= 7:
                send_date = send_date + timedelta(days=1)
                
            self._log_to_queue(draft['id'], to_email, send_date.isoformat())
            return draft['id']
        except Exception as e:
            print(f"Error creating draft: {e}")
            return None

    def _log_to_queue(self, draft_id: str, email: str, send_time: str):
        try:
            with open(self.queue_file, 'r') as f:
                queue = json.load(f)
        except Exception:
            queue = []
            
        queue.append({"draft_id": draft_id, "to_email": email, "scheduled_send": send_time, "status": "pending"})
        with open(self.queue_file, 'w') as f:
            json.dump(queue, f, indent=4)

if __name__ == "__main__":
    print("Testing Scheduler...")
    scheduler = DraftScheduler()
    scheduler.create_draft("test@example.com", "Test Subject", "Test Body", "CA")
    print("Draft logically queued.")
