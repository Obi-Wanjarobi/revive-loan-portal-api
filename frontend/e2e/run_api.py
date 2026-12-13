# Starts the REAL portal API on a throwaway SQLite DB; codes are written to a file instead of emailed.
import os, sys, json
os.environ.update(DATABASE_URL="sqlite:////var/tmp/p2e2e.db", JWT_SECRET="e2e", INTERNAL_API_KEY="e2e-key",
                  APPROVAL_SYNC_ENABLED="0", PORTAL_DOCS_EXPORT="0", CORS_ORIGINS="*")
sys.path.insert(0, "/home/claude/obi-wanjarobi/revive-loan-portal-api")
import main, client_access, uvicorn
def fake(email, code):
    open("/var/tmp/p2codes.jsonl", "a").write(json.dumps({"email": email, "code": code}) + "\n")
client_access.SENDER["fn"] = fake
uvicorn.run(main.app, host="127.0.0.1", port=8771, log_level="warning")
