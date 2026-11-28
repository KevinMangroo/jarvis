"""Google sign-in for JARVIS. Run once per Google account, ON THE MAC (sitting at it, not over SSH),
because it opens a browser for you to approve access.

    cd ~/jarvis/mac
    .venv/bin/python google_auth.py personal     # sign in with your first Google account
    .venv/bin/python google_auth.py school       # then the second one

The label is just a name for the account (letters, numbers, dashes). In the browser, pick the
matching Google account each time. Needs data/credentials.json from Google Cloud.
"""
import re
import sys
import time

from google_auth_oauthlib.flow import InstalledAppFlow

from integrations import CREDS_FILE, GOOGLE_DIR, SCOPES

if len(sys.argv) != 2 or not re.fullmatch(r"[A-Za-z0-9-]{1,20}", sys.argv[1]):
    raise SystemExit("Usage: .venv/bin/python google_auth.py LABEL   (e.g. personal, school)")
label = sys.argv[1].lower()
if not CREDS_FILE.exists():
    raise SystemExit(f"Missing {CREDS_FILE}. Download it from Google Cloud (see README) and put it there.")

print(f"Opening a browser. Sign in with the Google account you want saved as '{label}'.")
flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_FILE), SCOPES)
# select_account makes Google ask which account, instead of reusing whoever is signed in
creds = flow.run_local_server(port=0, prompt="consent select_account", access_type="offline")
GOOGLE_DIR.mkdir(exist_ok=True)
path = GOOGLE_DIR / f"{label}.json"
path.write_text(creds.to_json())
path.chmod(0o600)
(GOOGLE_DIR / f"{label}.issued").write_text(str(time.time()))   # Testing-mode tokens last 7 days from now
print(f"Signed in. Saved as '{label}'.")
print("Restart JARVIS so it picks this up:  pkill -f 'uvicorn server:app'")
