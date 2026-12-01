"""Add tenant-scoped drafts and immutable review decisions."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE review_drafts (
            organization_id uuid NOT NULL REFERENCES organizations(id),
            id uuid NOT NULL,
            title varchar(200) NOT NULL,
            content varchar(12000) NOT NULL,
            submitted_by varchar(255) NOT NULL,
            submitted_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (organization_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE review_decisions (
            organization_id uuid NOT NULL,
            draft_id uuid NOT NULL,
            outcome text NOT NULL CHECK (outcome IN ('approved', 'rejected')),
            reason varchar(2000) NOT NULL,
            decided_by varchar(255) NOT NULL,
            decided_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (organization_id, draft_id),
            FOREIGN KEY (organization_id, draft_id)
                REFERENCES review_drafts (organization_id, id)
        )
    """)
    op.execute("""
        CREATE INDEX review_drafts_submitted_idx
        ON review_drafts (organization_id, submitted_at DESC, id)
    """)
    subject = "current_setting('handos.subject', true)"
    for table in ("review_drafts", "review_decisions"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        membership = f"""
            organization_id =
                nullif(current_setting('handos.organization', true), '')::uuid
            AND EXISTS (
                SELECT 1 FROM memberships
                WHERE memberships.organization_id = {table}.organization_id
                  AND subject = {subject}
        """
        op.execute(
            f"CREATE POLICY read_review ON {table} FOR SELECT USING ({membership}))"
        )
        op.execute(f"GRANT SELECT, INSERT ON {table} TO handos_runtime")
    op.execute(f"""
        CREATE POLICY submit_draft ON review_drafts FOR INSERT
        WITH CHECK (submitted_by = {subject} AND (
            organization_id =
                nullif(current_setting('handos.organization', true), '')::uuid
            AND EXISTS (
                SELECT 1 FROM memberships
                WHERE organization_id = review_drafts.organization_id
                  AND subject = {subject}
            )
        ))
    """)
    op.execute(f"""
        CREATE POLICY record_decision ON review_decisions FOR INSERT
        WITH CHECK (decided_by = {subject} AND (
            organization_id =
                nullif(current_setting('handos.organization', true), '')::uuid
            AND EXISTS (
                SELECT 1 FROM memberships
                WHERE organization_id = review_decisions.organization_id
                  AND subject = {subject} AND role IN ('owner', 'admin')
            )
            AND EXISTS (
                SELECT 1 FROM review_drafts
                WHERE organization_id = review_decisions.organization_id
                  AND id = review_decisions.draft_id AND submitted_by <> {subject}
            )
        ))
    """)


def downgrade() -> None:
    op.drop_table("review_decisions")
    op.drop_table("review_drafts")
