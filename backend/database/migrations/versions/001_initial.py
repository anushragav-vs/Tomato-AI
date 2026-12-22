"""Initial schema migration for Tomato AI Platform.

Revision ID: 001_initial
Revises:
Create Date: 2026-12-21
"""

from alembic import op
from backend.database.base import Base
import backend.database.models  # noqa: F401

revision = "001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
