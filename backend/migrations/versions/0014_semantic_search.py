"""Add version-scoped document passages with permission-aware embeddings."""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE document_embeddings (
            organization_id uuid NOT NULL,
            document_id uuid NOT NULL,
            version integer NOT NULL,
            model varchar(120) NOT NULL,
            passage_number integer NOT NULL CHECK (passage_number >= 0),
            passage varchar(900) NOT NULL,
            embedding vector(768) NOT NULL,
            PRIMARY KEY (organization_id, document_id, version, model, passage_number),
            FOREIGN KEY (organization_id, document_id, version)
                REFERENCES document_versions (organization_id, document_id, version)
                ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE document_embeddings ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_embeddings FORCE ROW LEVEL SECURITY")
    readable = """
        organization_id = nullif(current_setting('handos.organization', true), '')::uuid
        AND EXISTS (
            SELECT 1 FROM document_versions v
            WHERE v.organization_id = document_embeddings.organization_id
              AND v.document_id = document_embeddings.document_id
              AND v.version = document_embeddings.version
        )
    """
    editor = f"""
        ({readable}) AND EXISTS (
            SELECT 1 FROM memberships m
            WHERE m.organization_id = document_embeddings.organization_id
              AND m.subject = current_setting('handos.subject', true)
              AND m.role IN ('owner', 'admin')
        )
    """
    op.execute(f"""
        CREATE POLICY embedding_read ON document_embeddings FOR SELECT
        USING ({readable})
    """)
    op.execute(f"""
        CREATE POLICY embedding_write ON document_embeddings FOR INSERT
        WITH CHECK ({editor})
    """)
    op.execute("GRANT SELECT, INSERT ON document_embeddings TO handos_runtime")


def downgrade() -> None:
    op.drop_table("document_embeddings")
