# Architecture

Begin with a Python modular monolith. FastAPI handles HTTP contracts, application services enforce policy and transactions, and SQLAlchemy and Alembic manage PostgreSQL persistence and schema changes. PostgreSQL full-text search and pgvector can support document retrieval once ingestion is introduced. Keep generated OpenAPI under the versioned API contract.

```mermaid
flowchart LR
  Private[Institutional clients] --> API[FastAPI modular monolith]
  Identity[OIDC identity provider] --> API
  API --> DB[(PostgreSQL and pgvector)]
  API -. Future .-> Objects[(Private object storage)]
  API -. Future .-> AI[AI provider adapters]
  API -. Approved publication .-> Public[Public intelligence layer]
```

Resolve identities from validated tokens and memberships before accessing tenant resources. Use tenant-scoped queries and PostgreSQL row-level security with a restricted application role. Include the tenant in foreign keys where relationships cross tenant-scoped tables. Reserve schema changes for a separate migration identity. Test isolation with at least two synthetic organizations.

Expose AI through provider adapters with explicit data and model policies, timeouts, usage accounting, and provenance. Treat documents and external content as untrusted. Require approvals before consequential actions. Use background workers when ingestion requires independent retries and scheduling.

Evaluate licenses for application dependencies, container images, models, and document parsers before commercial deployment. Review residency, retention, and backup requirements before choosing managed services. Use the repository license as the baseline for distribution review.
