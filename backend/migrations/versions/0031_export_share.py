"""export share link: a whole-video MP4 a coach shares with another team by link (PLAN §5.2)

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-12 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # sha256 of the link's token; the raw token is shown once. Null: not shared.
    op.add_column("video_export", sa.Column("share_token_hash", sa.String(64), nullable=True))
    op.create_index(
        "ix_video_export_share_token_hash", "video_export", ["share_token_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_video_export_share_token_hash", table_name="video_export")
    op.drop_column("video_export", "share_token_hash")
