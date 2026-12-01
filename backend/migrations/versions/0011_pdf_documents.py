"""Store PDF originals separately from indexed text."""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE document_versions DROP CONSTRAINT "
        "document_versions_media_type_check"
    )
    op.execute("""
        ALTER TABLE document_versions ADD COLUMN original_bytes bytea,
        ADD CONSTRAINT document_versions_format_check CHECK (
            (media_type IN ('text/plain', 'text/csv') AND original_bytes IS NULL)
            OR (media_type = 'application/pdf' AND original_bytes IS NOT NULL
                AND octet_length(original_bytes) BETWEEN 1 AND 2097152)
        )
    """)


def downgrade() -> None:
    # PDF records require the new storage format. The constraint rejects conversion
    # while PDF versions exist rather than discarding their original files.
    op.execute("""
        ALTER TABLE document_versions ADD CONSTRAINT document_versions_media_type_check
        CHECK (media_type IN ('text/plain', 'text/csv'))
    """)
    op.execute(
        "ALTER TABLE document_versions DROP CONSTRAINT document_versions_format_check"
    )
    op.drop_column("document_versions", "original_bytes")
