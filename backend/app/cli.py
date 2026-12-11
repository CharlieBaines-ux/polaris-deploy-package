"""Bootstrap CLI: python -m app.cli create-admin <email>  (password read from SWP_ADMIN_PASSWORD or prompt)."""
import getpass
import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.database import get_engine
from app.core.security import hash_password
from app.models import User


def create_admin(email: str, password: str) -> None:
    if len(password) < 12:
        sys.exit("Password must be at least 12 characters")
    with Session(get_engine()) as s:
        if s.scalar(select(User.id).where(User.email == email.lower())):
            sys.exit("User already exists")
        u = User(email=email.lower(), password_hash=hash_password(password), role="admin")
        s.add(u)
        s.flush()
        record_audit(s, action="create", object_type="user", object_id=str(u.id),
                     after={"email": u.email, "role": "admin"}, source="cli")
        s.commit()
    print(f"Created admin {email}")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "create-admin":
        sys.exit("usage: python -m app.cli create-admin <email>")
    create_admin(sys.argv[2], os.environ.get("SWP_ADMIN_PASSWORD") or getpass.getpass("Password: "))
