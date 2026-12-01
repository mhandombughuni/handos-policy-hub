"""Record the media type of each document version."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE document_versions ADD COLUMN media_type text NOT NULL
            DEFAULT 'text/plain'
        CHECK (media_type IN ('text/plain', 'text/csv'))
    """)


def downgrade() -> None:
    op.drop_column("document_versions", "media_type")
