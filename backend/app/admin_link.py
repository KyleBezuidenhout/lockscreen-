"""Print a one-time link for ADMIN_EMAIL to choose (or reset) the admin password.

    python -m app.admin_link

Run it on the machine that hosts the backend. This is the only way an admin account is created.
"""
import sys

from .auth import issue_invite
from .config import get_settings
from .db import SessionLocal
from .main import init_db


def main() -> int:
    email = get_settings().admin_email
    if not email:
        print("Set ADMIN_EMAIL in backend/.env first")
        return 1
    init_db()
    with SessionLocal() as db:
        _, link = issue_invite(db, "admin", email)
    print(f"Open this within 24 hours to set the password for {email}:\n\n  {link}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
