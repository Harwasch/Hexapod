"""Default organization limits. Billing can supply other plans here."""

from app.config import Settings
from app.schemas.organizations import Entitlements


def limits(
    settings: Settings, plan: str = "default", *, company_configured: bool = False
) -> Entitlements:
    overrides = settings.organization_plans.get(plan, {}) if settings.organizations else {}
    return Entitlements(
        plan=plan,
        owned_teams=overrides.get("ownedTeams", settings.customer_owned_teams),
        seats=overrides.get("seats"),
        storage_bytes=overrides.get("storageBytes"),
        daily_builds=overrides.get("dailyBuilds", settings.customer_daily_builds),
        daily_scans=overrides.get("dailyScans", settings.customer_daily_scans),
        places=overrides.get("places", settings.customer_max_places),
        sso=settings.auth_self_hosted and settings.sso and company_configured,
        activity_log=settings.organizations,
    )


def daily_signups(settings: Settings) -> int:
    """Service-wide sign-up budget."""
    return settings.customer_new_accounts_per_day
