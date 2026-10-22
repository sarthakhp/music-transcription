"""Allow another Google account to submit songs from the phone.

Usage: python scripts/allow_uploader.py someone@gmail.com [--remove]
       python scripts/allow_uploader.py --deploy      (just deploy the file)
Edits the list in firebase/storage.rules, then publishes the file as the
bucket's Storage rules using the backend's service account (no CLI login).
"""
import re
import sys
from pathlib import Path

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

ROOT = Path(__file__).resolve().parent.parent
RULES = ROOT / "firebase" / "storage.rules"
KEY = ROOT / "firebase-service-account.json"
PROJECT = "music-transcription-6702c"
BUCKET = f"{PROJECT}.firebasestorage.app"
BLOCK = re.compile(r"(// UPLOADERS-BEGIN\n)(.*?)(\n\s*// UPLOADERS-END)", re.S)
API = "https://firebaserules.googleapis.com/v1"


def edit_list(email: str, remove: bool) -> None:
    text = RULES.read_text()
    m = BLOCK.search(text)
    emails = re.findall(r"'([^']+)'", m.group(2))
    if remove:
        emails = [e for e in emails if e != email]
    elif email not in emails:
        emails.append(email)
    body = ",\n".join(f"          '{e}'" for e in emails)
    RULES.write_text(text[: m.start(2)] + body + text[m.end(2):])
    print("Allowed uploaders:", ", ".join(emails))


def deploy() -> None:
    creds = service_account.Credentials.from_service_account_file(
        str(KEY), scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    session = AuthorizedSession(creds)
    created = session.post(
        f"{API}/projects/{PROJECT}/rulesets",
        json={"source": {"files": [{"name": "storage.rules", "content": RULES.read_text()}]}},
    )
    created.raise_for_status()
    ruleset = created.json()["name"]
    release = f"projects/{PROJECT}/releases/firebase.storage/{BUCKET}"
    updated = session.patch(
        f"{API}/{release}",
        json={"release": {"name": release, "rulesetName": ruleset}},
    )
    updated.raise_for_status()
    print("Deployed", ruleset)


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--deploy" not in sys.argv:
        if len(args) != 1 or "@" not in args[0]:
            sys.exit(__doc__)
        edit_list(args[0].strip().lower(), "--remove" in sys.argv)
    deploy()


if __name__ == "__main__":
    main()
