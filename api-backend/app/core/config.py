from datetime import time
from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "mysql+pymysql://portal:portalsecret@localhost:3306/portal"
    firebase_project_id: str | None = None
    firebase_credentials_path: str | None = None
    firebase_service_account_json: str | None = None
    # Public Web API key (NOT a secret -- same value the frontends embed). Required to ask
    # Firebase to SEND the set-password email via Identity Toolkit; see identity/mailer.py.
    firebase_web_api_key: str | None = None
    cors_origins: str = "http://localhost:3000,http://localhost:3001"
    firebase_auth_disabled: bool = False
    app_env: str = "development"

    # PM workspace — file storage (BE-1); renamed 014 C-5 (shared with onboarding KYC docs)
    storage_backend: str = "local"  # "local" | "nas"
    storage_root: str = "./crm_filesystem"  # base for the seven bucket defaults below (BE-5)
    storage_root_marketing: str | None = None  # default: {storage_root}/marketing
    storage_root_kyc: str | None = None  # default: {storage_root}/kyc
    storage_root_contact_log: str | None = None  # default: {storage_root}/contact_log
    storage_root_reports: str | None = None  # default: {storage_root}/reports
    storage_root_legal: str | None = "./crm_filesystem/legal_docs"  # default: {storage_root}/legal
    storage_root_statements: str | None = None  # default: {storage_root}/statements
    storage_root_chat: str | None = None  # default: {storage_root}/chat
    storage_root_ib_flex: str | None = None  # default: {storage_root}/ib_flex
    storage_root_ic_notes: str | None = None  # default: {storage_root}/ic_notes
    storage_root_sop: str | None = None  # default: {storage_root}/sop
    storage_root_signing_keys: str | None = None  # default: {storage_root}/signing_keys

    # Override for the CRM document-signing key id (a subdir of the signing_keys bucket).
    # Unset = the newest key in that bucket signs, and startup creates one if there is none
    # (see app/core/signing.py). get_settings is cached, so a change needs a restart.
    crm_signing_key_id: str | None = None

    # Newest trading day the allocation scan may reach, as YYYYMMDD. Left
    # unset it resolves to the newest day the IB flex archive holds records
    # for, so allocation never runs ahead of the source data it allocates.
    # Set it to pin the scan (e.g. to bootstrap an empty archive). Resolved
    # once per run() and never re-read, so it cannot drift mid-scan.
    pta_anchor_date: str | None = None
    pta_lookback_period: Literal["week", "month", "quarter", "year"] = "month"
    # Pull 1 wall-clock start time and timezone. Default 07:00 Asia/Hong_Kong
    # equals 18:00 EST (winter) / 19:00 EDT (summer), always >= ib_after_market (18:00 ET).
    pta_scheduler_time: time = time(7, 0)
    pta_scheduler_tz: str = "Asia/Hong_Kong"

    # Bootstrap CLI — pre-seeded Super Admin (BE-20)
    bootstrap_admin_email: str | None = None
    bootstrap_admin_name: str = "Bootstrap Admin"

    # IB Flex — two interchangeable transports (mirrors storage_backend: "local"|"nas")
    ib_flex_transport: str = "stored"  # "stored" (read Bucket.IB_FLEX) | "live" (Flex Web Service)
    ib_flex_token: str | None = None
    ib_flex_query_id: str | None = None
    ib_flex_activity_query_id: str | None = None  # Activity Flex ("AF"); same token
    ib_flex_validation_query_id: str | None = None
    ib_flex_cache_ttl_seconds: int = 900
    ib_flex_retry_backoff_seconds: int = 900
    ib_flex_rate_limit_cooldown_seconds: int = 600
    ib_flex_http_timeout_seconds: int = 30
    ib_flex_max_poll_attempts: int = 60
    # ET cash-session window. Same-day Flex ingest is refused only while the
    # Eastern clock is inside [ib_before_market, ib_after_market).
    ib_before_market: time = time(9, 30)
    # ET clock time after which today's Flex session may be ingested (HH:MM).
    ib_after_market: time = time(18, 0)

    @model_validator(mode="after")
    def _market_window_is_ordered(self) -> "Settings":
        if self.ib_before_market >= self.ib_after_market:
            raise ValueError("ib_before_market must be strictly before ib_after_market")
        return self

    # Master accounts and the client accounts configured under each.
    # JSON object, for example {"F1234567": ["U1111111", "U2222222"]}.
    # Empty dict means no masters are configured. get_settings is cached,
    # so a change needs an API process restart.
    ib_accounts: dict[str, list[str]] = {}


# D-4: roles in this set see every client_profiles row, unfiltered. Only ADMIN is
# firm-wide; every other role with CLIENT_VIEW (RM, COMPLIANCE, ...) is scoped to
# its own book. An explicit allowlist, not "every role except RM", so no role is
# swept into full visibility by accident if it later gains CLIENT_VIEW. A module
# constant, not a Settings field: an env var must not be able to widen access.
# Strings because this module can't import AdminRole (models/users.py ->
# core/database.py -> core/config.py would be an import cycle); AdminRole is a str
# enum, so `role in FULL_VISIBILITY_ROLES` works for an AdminRole or a plain string.
FULL_VISIBILITY_ROLES = frozenset({"ADMIN"})


@lru_cache
def get_settings() -> Settings:
    return Settings()
