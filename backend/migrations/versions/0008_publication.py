"""Add explicit public-draft intent and a public publication projection."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE review_drafts ADD COLUMN purpose text NOT NULL DEFAULT 'internal'
        CHECK (purpose IN ('internal', 'public'))
    """)
    op.execute("""
        CREATE TABLE publications (
            id uuid PRIMARY KEY,
            organization_id uuid NOT NULL,
            draft_id uuid NOT NULL,
            title varchar(200) NOT NULL,
            content varchar(12000) NOT NULL,
            published_by varchar(255) NOT NULL,
            published_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            withdrawn_at timestamptz,
            withdrawn_by varchar(255),
            UNIQUE (organization_id, draft_id),
            FOREIGN KEY (organization_id, draft_id)
                REFERENCES review_drafts (organization_id, id)
        )
    """)
    op.execute("""
        CREATE INDEX publications_visible_idx
        ON publications (published_at DESC, id) WHERE withdrawn_at IS NULL
    """)
    op.execute("ALTER TABLE publications ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE publications FORCE ROW LEVEL SECURITY")
    editor = """
        organization_id = nullif(current_setting('handos.organization', true), '')::uuid
        AND EXISTS (
            SELECT 1 FROM memberships
            WHERE memberships.organization_id = publications.organization_id
              AND subject = current_setting('handos.subject', true)
              AND role IN ('owner', 'admin')
        )
    """
    op.execute(f"""
        CREATE POLICY publication_read ON publications FOR SELECT
        USING (withdrawn_at IS NULL OR ({editor}))
    """)
    op.execute(f"""
        CREATE POLICY publication_create ON publications FOR INSERT
        WITH CHECK (
            ({editor}) AND withdrawn_at IS NULL AND withdrawn_by IS NULL
            AND published_by = current_setting('handos.subject', true)
            AND EXISTS (
                SELECT 1 FROM review_drafts d
                JOIN review_decisions r
                    ON r.organization_id = d.organization_id AND r.draft_id = d.id
                WHERE d.organization_id = publications.organization_id
                  AND d.id = publications.draft_id AND d.purpose = 'public'
                  AND r.outcome = 'approved'
                  AND d.title = publications.title AND d.content = publications.content
            )
        )
    """)
    op.execute(f"""
        CREATE POLICY publication_withdraw ON publications FOR UPDATE
        USING (withdrawn_at IS NULL AND ({editor}))
        WITH CHECK (
            withdrawn_at IS NOT NULL AND ({editor})
            AND withdrawn_by = current_setting('handos.subject', true)
        )
    """)
    op.execute("""
        GRANT SELECT, INSERT, UPDATE (withdrawn_at, withdrawn_by)
        ON publications TO handos_runtime
    """)


def downgrade() -> None:
    op.drop_table("publications")
    op.drop_column("review_drafts", "purpose")
