"""Add per-user Google Drive OAuth connections.

Revision ID: 1a2b3c4d5e6f
Revises: f102635bd9a8
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "1a2b3c4d5e6f"
down_revision: str | Sequence[str] | None = "f102635bd9a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "books",
        "file_media_id",
        existing_type=sa.Uuid(),
        type_=sa.String(length=255),
        existing_nullable=True,
        postgresql_using="file_media_id::text",
    )
    op.alter_column(
        "books",
        "cover_media_id",
        existing_type=sa.Uuid(),
        type_=sa.String(length=255),
        existing_nullable=True,
        postgresql_using="cover_media_id::text",
    )
    op.create_table(
        "google_drive_connections",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("encrypted_credentials", sa.String(length=8192), nullable=False),
        sa.Column("folder_id", sa.String(length=255), nullable=False),
        sa.Column("drive_email", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    op.drop_table("google_drive_connections")
    op.execute("UPDATE books SET file_media_id = NULL WHERE left(file_media_id, 7) = 'gdrive_'")
    op.execute("UPDATE books SET cover_media_id = NULL WHERE left(cover_media_id, 7) = 'gdrive_'")
    op.alter_column(
        "books",
        "cover_media_id",
        existing_type=sa.String(length=255),
        type_=sa.Uuid(),
        existing_nullable=True,
        postgresql_using="cover_media_id::uuid",
    )
    op.alter_column(
        "books",
        "file_media_id",
        existing_type=sa.String(length=255),
        type_=sa.Uuid(),
        existing_nullable=True,
        postgresql_using="file_media_id::uuid",
    )
