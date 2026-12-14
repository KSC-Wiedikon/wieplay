"""label_rally: the rallies an admin asks to be tagged in full, for training and measuring
the action model (the training page, web /training)

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-14 21:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "label_rally",
        sa.Column(
            "segment_id",
            UUID(),
            sa.ForeignKey("segment.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "video_id", UUID(), sa.ForeignKey("video.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("added_by", sa.Integer(), nullable=True),
        sa.Column(
            "added_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("note", sa.String(200), nullable=True),
    )
    op.create_index("ix_label_rally_video_id", "label_rally", ["video_id"])


def downgrade() -> None:
    op.drop_index("ix_label_rally_video_id", table_name="label_rally")
    op.drop_table("label_rally")
