"""Add tenant-scoped documents and immutable text versions."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TENANT = "nullif(current_setting('handos.organization', true), '')::uuid"
SUBJECT = "current_setting('handos.subject', true)"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE documents (
            organization_id uuid NOT NULL REFERENCES organizations(id),
            id uuid NOT NULL,
            title varchar(160) NOT NULL,
            current_version integer NOT NULL DEFAULT 1 CHECK (current_version > 0),
            PRIMARY KEY (organization_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE document_versions (
            organization_id uuid NOT NULL,
            document_id uuid NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            content text NOT NULL CHECK (octet_length(content) BETWEEN 1 AND 262144),
            created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            search_vector tsvector GENERATED ALWAYS AS (
                to_tsvector('simple'::regconfig, content)
            ) STORED,
            PRIMARY KEY (organization_id, document_id, version),
            FOREIGN KEY (organization_id, document_id)
                REFERENCES documents (organization_id, id) ON DELETE CASCADE
        )
    """)
    op.execute(
        "CREATE INDEX document_search_idx ON document_versions "
        "USING GIN (search_vector)"
    )
    for table in ("documents", "document_versions"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        member = f"""
            organization_id = {TENANT} AND EXISTS (
                SELECT 1 FROM memberships
                WHERE memberships.organization_id = {table}.organization_id
                  AND subject = {SUBJECT}
        """
        editor = member + " AND role IN ('owner', 'admin'))"
        op.execute(
            f"CREATE POLICY read_documents ON {table} FOR SELECT USING ({member}))"
        )
        op.execute(
            f"CREATE POLICY add_documents ON {table} FOR INSERT WITH CHECK ({editor})"
        )
        if table == "documents":
            op.execute(f"""
                CREATE POLICY advance_version ON documents FOR UPDATE
                USING ({editor}) WITH CHECK ({editor})
            """)
    op.execute("GRANT SELECT, INSERT ON documents, document_versions TO handos_runtime")
    op.execute("GRANT UPDATE (current_version) ON documents TO handos_runtime")


def downgrade() -> None:
    op.drop_table("document_versions")
    op.drop_table("documents")
