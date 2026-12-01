"""Restrict visibility of documents and their historical versions."""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TENANT = "nullif(current_setting('handos.organization', true), '')::uuid"
SUBJECT = "current_setting('handos.subject', true)"


def membership(table: str, editor_only: bool = False) -> str:
    role = "AND role IN ('owner', 'admin')" if editor_only else ""
    return f"""
        {table}.organization_id = {TENANT}
        AND EXISTS (
            SELECT 1 FROM memberships
            WHERE memberships.organization_id = {table}.organization_id
              AND subject = {SUBJECT} {role}
        )
    """


def upgrade() -> None:
    op.execute(
        "ALTER TABLE documents ADD COLUMN restricted boolean NOT NULL DEFAULT false"
    )
    op.execute("""
        CREATE TABLE document_readers (
            organization_id uuid NOT NULL,
            document_id uuid NOT NULL,
            subject varchar(255) NOT NULL,
            PRIMARY KEY (organization_id, document_id, subject),
            FOREIGN KEY (organization_id, document_id)
                REFERENCES documents (organization_id, id) ON DELETE CASCADE,
            CONSTRAINT document_readers_membership_fk
                FOREIGN KEY (organization_id, subject)
                REFERENCES memberships (organization_id, subject) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE INDEX document_readers_membership_idx
        ON document_readers (organization_id, subject)
    """)
    op.execute("ALTER TABLE document_readers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_readers FORCE ROW LEVEL SECURITY")
    editor = membership("document_readers", editor_only=True)
    op.execute(f"""
        CREATE POLICY read_document_readers ON document_readers FOR SELECT
        USING (
            ({membership("document_readers")}) AND (subject = {SUBJECT} OR ({editor}))
        )
    """)
    op.execute(f"""
        CREATE POLICY add_document_readers ON document_readers FOR INSERT
        WITH CHECK ({editor})
    """)
    op.execute(f"""
        CREATE POLICY remove_document_readers ON document_readers FOR DELETE
        USING ({editor})
    """)
    op.execute("GRANT SELECT, INSERT, DELETE ON document_readers TO handos_runtime")
    op.execute("GRANT UPDATE (restricted) ON documents TO handos_runtime")
    op.execute(f"""
        ALTER POLICY read_documents ON documents USING (
            ({membership("documents")})
            AND (
                NOT restricted OR ({membership("documents", editor_only=True)})
                OR EXISTS (
                    SELECT 1 FROM document_readers r
                    WHERE r.organization_id = documents.organization_id
                      AND r.document_id = documents.id AND r.subject = {SUBJECT}
                )
            )
        )
    """)
    op.execute(f"""
        ALTER POLICY read_documents ON document_versions USING (
            ({membership("document_versions")})
            AND EXISTS (
                SELECT 1 FROM documents d
                WHERE d.organization_id = document_versions.organization_id
                  AND d.id = document_versions.document_id
            )
        )
    """)


def downgrade() -> None:
    for table in ("document_versions", "documents"):
        op.execute(
            f"ALTER POLICY read_documents ON {table} USING ({membership(table)})"
        )
    op.execute("REVOKE UPDATE (restricted) ON documents FROM handos_runtime")
    op.drop_column("documents", "restricted")
    op.drop_table("document_readers")
