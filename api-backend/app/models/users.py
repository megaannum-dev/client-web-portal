import enum
import secrets
import uuid
from datetime import date, datetime

from sqlalchemy import (
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Portal(str, enum.Enum):
    CLIENT = "client"
    ADMIN = "admin"


class AdminRole(str, enum.Enum):
    RM = "RM"
    MOBO = "MOBO"  # Middle/Back-Office — operational processing & firm-wide oversight.
    PM = "PM"
    COMPLIANCE = "COMPLIANCE"
    ADMIN = "ADMIN"


class AccountStatus(str, enum.Enum):
    ACTIVE = "active"
    DISABLED = "disabled"


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False), primary_key=True, default=uuid.uuid4
    )
    firebase_uid: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    portal: Mapped[Portal] = mapped_column(
        # values_callable: persist/read by enum VALUE ("client"/"admin"), not member
        # NAME. The migration backfill writes lowercase values and the whole system
        # (Firebase claims, portal_from_claims) uses lowercase, so the ORM must agree.
        SAEnum(
            Portal,
            native_enum=False,
            length=16,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        index=True,
    )
    # NOTE: `role` column is intentionally removed here. It is dropped in Section C
    # ONLY AFTER the backfill copies it into admin_profiles. Do not remove the
    # column from the live DB before the backfill runs (Section C ordering).

    # Account-level login gate (proposal § 4.6, revised 2026-07-18): one shared
    # two-value status for BOTH portals, not a per-profile-table concept. New
    # clients default DISABLED (not yet activated); admin enrollment (Backend
    # layer, BE-15) explicitly passes status=ACTIVE at insert time, overriding
    # this column default — the default only ever governs an insert that omits
    # the field, which in practice is only new client onboarding (BE-11).
    status: Mapped[AccountStatus] = mapped_column(
        SAEnum(
            AccountStatus,
            native_enum=False,
            length=16,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        default=AccountStatus.DISABLED,
        server_default=AccountStatus.DISABLED.value,
    )

    # Nullable self-referential FK: who authorised this account's provisioning
    # (the onboarding RM for a client, the enrolling super-admin for an internal
    # user; NULL for the bootstrap ADMIN and all pre-rework rows). ON DELETE
    # SET NULL, not the SQLAlchemy default RESTRICT — see Behavior/invariants.
    authorized_by: Mapped[str | None] = mapped_column(
        String(128),
        ForeignKey("users.firebase_uid", ondelete="SET NULL"),
        nullable=True,
    )

    # Written by login_and_bind on every successful login (Backend C-7). NULL =
    # never signed in, which is exactly how the directory derives StaffStatus
    # INITIATED: status == 'active' AND last_sign_in_at IS NULL (proposal D-4).
    #
    # INITIATED is DERIVED, not stored: no third AccountStatus value is added.
    # "May they sign in" (status) and "have they ever" (this column) are
    # independent facts; a third enum member would conflate them and force every
    # existing assert_can_authenticate / status comparison to learn about it.
    #
    # There is deliberately no password-expiry column of any kind: with the
    # set-password link (Backend C-3) no password is ever issued, so nothing
    # can expire. Link lifetime belongs to Firebase's action-link settings.
    last_sign_in_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # One-to-one to whichever profile matches `portal`. lazy="joined" avoids an
    # extra round-trip when serialising UserOut.
    admin_profile = relationship(
        "AdminProfile",
        uselist=False,
        lazy="joined",
        primaryjoin="User.id == AdminProfile.user_id",
        viewonly=True,
    )
    # E-3: client_profiles has TWO FKs into users (user_id -> users.id and
    # assigned_rm_uid -> users.firebase_uid), so this relationship is ambiguous
    # without explicit foreign_keys disambiguation.
    client_profile = relationship(
        "ClientProfile",
        uselist=False,
        lazy="joined",
        primaryjoin="User.id == ClientProfile.user_id",
        foreign_keys="ClientProfile.user_id",
        viewonly=True,
    )

    @property
    def role(self) -> str:  # type: ignore[override]
        """Derived wire value. 'CLIENT' for clients; admin_profiles.role for admins.
        Replaces the old users.role column; keeps UserOut/from_attributes working."""
        if self.portal == Portal.ADMIN:
            return self.admin_profile.role.value if self.admin_profile else "ADMIN"
        return "CLIENT"

    @property
    def name(self) -> str | None:
        """Derived wire value, mirrors `role`: read off whichever profile
        table matches `portal` rather than a column on `users` itself."""
        profile = self.admin_profile if self.portal == Portal.ADMIN else self.client_profile
        return profile.name if profile else None


def new_client_ref() -> str:
    """`C-` + 8 base32 chars (A-Z2-7): the opaque client id CRM documents carry."""
    # ponytail: no retry on a unique collision (32^8 space; ClientProfile is built
    # in 4 places, no shared helper). The insert would 500 once -- add a retry if clients reach millions.
    return "C-" + "".join(secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567") for _ in range(8))


class ClientProfile(Base):
    __tablename__ = "client_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False), ForeignKey("users.id"), primary_key=True
    )

    client_ref: Mapped[str] = mapped_column(String(32), nullable=False, default=new_client_ref)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    primary_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # FK to users.firebase_uid (the RM is itself a user). App-level invariant:
    # the referenced user must be an admin whose admin_profiles.role == 'RM'.
    # A plain FK cannot express that — enforce in the service layer when assigning.
    assigned_rm_uid: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.firebase_uid"), nullable=True
    )
    asst_rm_uid: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.firebase_uid"), nullable=True
    )
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    country_of_residence: Mapped[str | None] = mapped_column(String(255), nullable=True)
    authorized_person: Mapped[str | None] = mapped_column(String(255), nullable=True)
    initiate_method: Mapped[str | None] = mapped_column(String(255), nullable=True)
    occupation: Mapped[str | None] = mapped_column(String(255), nullable=True)  # proposal 018, B-2
    # Read-only on the wire (D-11) -- present on ClientProfileDTO, deliberately
    # absent from ClientProfilePatch; a client cannot self-edit a fact
    # Compliance has already verified against an identity document.
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)  # proposal 018, B-2
    # RM relationship-management notes -- free text, all nullable, no business
    # logic reads these. anniversary is a plain Date (recurring by month/day,
    # not tied to a specific year's event); the rest are Text since they're
    # free-form (e.g. "children" is names AND ages together, not a list).
    # DB-only (proposal 018, B-6): NOT on ClientProfileDTO/ClientProfilePatch
    # or any client-facing surface -- a client must never read or write their
    # own RM's notes about them. Exposing these is a future, separate proposal.
    anniversary: Mapped[date | None] = mapped_column(Date, nullable=True)
    spouse_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    children: Mapped[str | None] = mapped_column(Text, nullable=True)
    personal_interests: Mapped[str | None] = mapped_column(Text, nullable=True)
    communication_preferences: Mapped[str | None] = mapped_column(Text, nullable=True)
    gift_hospitality_preferences: Mapped[str | None] = mapped_column(Text, nullable=True)
    relationship_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        Index("ix_client_profiles_updated_at", "updated_at"),
        UniqueConstraint("client_ref", name="uq_client_profiles_client_ref"),
    )


class AdminProfile(Base):
    __tablename__ = "admin_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False), ForeignKey("users.id"), primary_key=True
    )
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[AdminRole] = mapped_column(
        # Same value-based convention as User.portal. (AdminRole value == name today,
        # so this is a no-op now, but it keeps both string-enum columns consistent and
        # prevents the migration/ORM representation mismatch if a value ever diverges.)
        SAEnum(
            AdminRole,
            native_enum=False,
            length=32,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
    )
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # The staff directory's "Dept" column (§4.1 StaffOut.department). Free text,
    # nullable, no business logic reads it.
    department: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # The wizard's "Start date" field, carried by StaffEnrollIn (§4.1). DATE, not
    # DATETIME: it is a calendar day, and the wizard's help text says "Defaults
    # to today". Same plain-Date treatment as ClientProfile.anniversary.
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The wizard's "Correspondence address" field, carried by StaffEnrollIn
    # (§4.1). TEXT, matching the existing client_profiles.address precedent.
    address: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
