"""Default organization limits. Billing can supply other plans here."""

from app.config import Settings
from app.schemas.organizations import Entitlements


def limits(settings: Settings, plan: str = "default") -> Entitlements:
    return Entitlements(
        plan=plan,
        seats=None,
        storage_bytes=None,
        daily_builds=settings.customer_daily_builds,
        daily_scans=settings.customer_daily_scans,
        places=settings.customer_max_places,
        sso=False,
        activity_log=settings.organizations,
    )
