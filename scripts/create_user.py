"""Create a TalentOps staff account.

Usage:
    python scripts/create_user.py <email> <role> "<Full Name>"
    role: admin | recruiter | hiring_manager
The password is prompted for (not passed on the command line).

Accounts are stored in the app_documents table for the current data namespace:
"dev" locally, "prod" when IS_PRODUCTION=true. To create a production account from
your machine (with SUPABASE_SERVICE_ROLE_KEY in .env):
    IS_PRODUCTION=true AUTH_SECRET=x python scripts/create_user.py you@company.com admin "Your Name"
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import auth  # noqa: E402

if len(sys.argv) < 3:
    sys.exit(__doc__)
email, role = sys.argv[1], sys.argv[2]
name = sys.argv[3] if len(sys.argv) > 3 else email
password = getpass.getpass("Password (min 10 chars): ")
try:
    user = auth.create_user(email, name, role, password)
except ValueError as exc:
    sys.exit(f"Error: {exc}")
print(f"Created {user['role_label']} account for {user['email']}")
