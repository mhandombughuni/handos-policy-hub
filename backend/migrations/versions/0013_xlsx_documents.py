"""Allow Excel workbook originals."""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

DOCX_MEDIA = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def upgrade() -> None:
    op.execute(f"""
        ALTER TABLE document_versions
        DROP CONSTRAINT document_versions_format_check,
        ADD CONSTRAINT document_versions_format_check CHECK (
            (media_type IN ('text/plain', 'text/csv') AND original_bytes IS NULL)
            OR (media_type IN ('application/pdf', '{DOCX_MEDIA}', '{XLSX_MEDIA}')
                AND original_bytes IS NOT NULL
                AND octet_length(original_bytes) BETWEEN 1 AND 2097152)
        )
    """)


def downgrade() -> None:
    # PostgreSQL refuses the downgrade while Excel originals exist.
    op.execute(f"""
        ALTER TABLE document_versions
        DROP CONSTRAINT document_versions_format_check,
        ADD CONSTRAINT document_versions_format_check CHECK (
            (media_type IN ('text/plain', 'text/csv') AND original_bytes IS NULL)
            OR (media_type IN ('application/pdf', '{DOCX_MEDIA}')
                AND original_bytes IS NOT NULL
                AND octet_length(original_bytes) BETWEEN 1 AND 2097152)
        )
    """)
