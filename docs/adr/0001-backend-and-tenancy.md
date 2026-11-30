# ADR 0001 — Backend, dependency management, and tenancy

**Status** Accepted for the initial implementation.

Use Python 3.12 as the initial runtime baseline and uv to resolve and lock the backend dependency graph. Match the baseline in local tooling and CI. Use FastAPI with Pydantic, SQLAlchemy 2, Alembic, and the psycopg dialect. Build against local PostgreSQL with pgvector and verify the locked stack with an actual migration and readiness probe.

Use shared-schema tenancy with explicit membership authorization and database row-level security. Initially evaluate standards-based OIDC/JWT integration for identity. Keep provider identity distinct from application memberships and document grants. Reserve organization-specific databases as a possible future deployment option when required by contract.

- [FastAPI dependency guidance](https://fastapi.tiangolo.com/deployment/versions/)
- [uv lock and sync](https://docs.astral.sh/uv/concepts/projects/sync/)
- [SQLAlchemy PostgreSQL dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html)
- [pgvector documentation](https://github.com/pgvector/pgvector)
