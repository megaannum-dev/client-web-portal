"""IB Flex XML sync state model (migration 0063)."""

from datetime import date, datetime
from typing import Optional

from sqlalchemy import CHAR, Date, DateTime, func
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

_DT6 = DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


class IbFlexSyncState(Base):
    __tablename__ = "ib_flex_sync_state"

    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    xml_sha256: Mapped[Optional[str]] = mapped_column(CHAR(64), nullable=True)
    failed_sha256: Mapped[Optional[str]] = mapped_column(CHAR(64), nullable=True)
    validated_at: Mapped[Optional[datetime]] = mapped_column(_DT6, nullable=True)
    synced_at: Mapped[datetime] = mapped_column(
        _DT6, nullable=False, server_default=func.current_timestamp()
    )
