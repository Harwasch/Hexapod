"""Default organization limits. Billing can supply other plans here."""

from app.config import Settings
from app.schemas.organizations import Entitlements


def limits(
    settings: Settings, plan: str = "default", *, company_configured: bool = False
) -> Entitlements:
    return Entitlements(
        plan=plan,
        seats=None,
        storage_bytes=None,
        daily_builds=settings.customer_daily_builds,
        daily_scans=settings.customer_daily_scans,
        places=settings.customer_max_places,
        sso=settings.auth_self_hosted and settings.sso and company_configured,
        activity_log=settings.organizations,
    )


def daily_signups(settings: Settings) -> int:
    """Service-wide, including new teams."""
    return settings.customer_new_accounts_per_day
