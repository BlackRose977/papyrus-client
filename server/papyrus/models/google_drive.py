"""Per-user Google Drive connection credentials."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from papyrus.core.database import Base


class GoogleDriveConnection(Base):
    """Encrypted OAuth credentials and Papyrus Library folder for one account."""

    __tablename__ = "google_drive_connections"

    user_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True
    )
    encrypted_credentials: Mapped[str] = mapped_column(String(8192), nullable=False)
    folder_id: Mapped[str] = mapped_column(String(255), nullable=False)
    drive_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
