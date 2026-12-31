"""Daily maintenance with the separate retention login described in scripts/audit_roles.md."""

from app.config import get_settings
from app.db import get_session_factory
from app.models.base import utcnow
from app.services.audit import expire

if __name__ == "__main__":
    with get_session_factory().begin() as db:
        expire(db, get_settings(), utcnow())
