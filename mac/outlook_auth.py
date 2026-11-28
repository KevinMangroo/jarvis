"""Outlook (personal Microsoft account) sign-in for JARVIS. Works over SSH: it prints a short code,
and you enter it at microsoft.com/devicelogin on any device (your phone is fine).

    cd ~/jarvis/mac && .venv/bin/python outlook_auth.py

Needs data/ms_client_id.txt containing the Application (client) ID from your Microsoft app registration.
"""
import sys

from integrations import MS_CACHE_FILE, MS_CLIENT_FILE, MS_SCOPES, ms_app

if not MS_CLIENT_FILE.exists():
    raise SystemExit(f"Missing {MS_CLIENT_FILE}. Put your app's Application (client) ID in it (see README).")

app, cache = ms_app()
flow = app.initiate_device_flow(scopes=MS_SCOPES)
if "user_code" not in flow:
    raise SystemExit(f"Microsoft refused to start sign-in: {flow.get('error_description', flow)}\n"
                     "Check the app registration: personal accounts allowed, public client flows enabled.")
print(flow["message"], flush=True)   # "To sign in, use a web browser to open ... and enter the code ..."
result = app.acquire_token_by_device_flow(flow)  # waits until you finish in the browser
if "access_token" not in result:
    raise SystemExit(f"Sign-in failed: {result.get('error_description', result)}")
MS_CACHE_FILE.write_text(cache.serialize())
MS_CACHE_FILE.chmod(0o600)
print(f"Signed in as {result.get('id_token_claims', {}).get('preferred_username', 'your account')}.")
print("Restart JARVIS so it picks this up:  pkill -f 'uvicorn server:app'")
sys.exit(0)
