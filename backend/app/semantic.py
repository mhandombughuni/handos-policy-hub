import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text

from app.auth import CurrentIdentity
from app.embeddings import EmbeddingUnavailable, OllamaEmbeddings
from app.knowledge import READ_ACCESS
from app.tenancy import Database, Tenant, require_editor

router = APIRouter(
    prefix="/organizations/{organization_id}/documents", tags=["semantic search"]
)
PASSAGE_LENGTH = 900
PASSAGE_OVERLAP = 120
BATCH_SIZE = 32


def get_embeddings(request: Request) -> OllamaEmbeddings:
    provider: OllamaEmbeddings | None = request.app.state.embeddings
    if provider is None:
        raise HTTPException(503, "Semantic search is not configured")
    return provider


Embeddings = Annotated[OllamaEmbeddings, Depends(get_embeddings)]


class IndexResult(BaseModel):
    document_id: UUID
    version: int
    passage_count: int


class SearchInput(BaseModel):
    query: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)
    ]
    limit: Annotated[int, Field(ge=1, le=25)] = 10


class Match(BaseModel):
    document_id: UUID
    title: str
    version: int
    passage_number: int
    passage: str
    distance: float
    source_path: str


def passages(content: str) -> list[str]:
    result = []
    step = PASSAGE_LENGTH - PASSAGE_OVERLAP
    for start in range(0, len(content), step):
        passage = content[start : start + PASSAGE_LENGTH].strip()
        if passage:
            result.append(passage)
        if start + PASSAGE_LENGTH >= len(content):
            break
    return result


def embed(provider: OllamaEmbeddings, inputs: list[str]) -> list[list[float]]:
    try:
        return provider.embed(inputs)
    except EmbeddingUnavailable:
        raise HTTPException(503, "Embedding service unavailable") from None


@router.post("/{document_id}/semantic-index", dependencies=[Depends(require_editor)])
def index_document(
    document_id: UUID,
    organization: Tenant,
    session: Database,
    provider: Embeddings,
) -> IndexResult:
    scope = {"org": organization.id, "id": document_id, "model": provider.model}
    row = session.execute(
        text("""
        SELECT v.version, v.content FROM documents d
        JOIN document_versions v ON v.organization_id = d.organization_id
            AND v.document_id = d.id AND v.version = d.current_version
        WHERE d.organization_id = :org AND d.id = :id
    """),
        scope,
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Document not found")
    scope["version"] = row.version
    existing = session.scalar(
        text("""
        SELECT count(*) FROM document_embeddings
        WHERE organization_id = :org AND document_id = :id
          AND version = :version AND model = :model
    """),
        scope,
    )
    if existing:
        return IndexResult(
            document_id=document_id, version=row.version, passage_count=existing
        )
    chunks = passages(row.content)
    for start in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[start : start + BATCH_SIZE]
        vectors = embed(provider, batch)
        session.execute(
            text("""
            INSERT INTO document_embeddings
                (organization_id, document_id, version, model, passage_number,
                 passage, embedding)
            VALUES (:org, :id, :version, :model, :number, :passage,
                    CAST(:vector AS vector))
            ON CONFLICT DO NOTHING
        """),
            [
                {
                    **scope,
                    "number": start + offset,
                    "passage": passage,
                    "vector": json.dumps(vector),
                }
                for offset, (passage, vector) in enumerate(
                    zip(batch, vectors, strict=True)
                )
            ],
        )
    return IndexResult(
        document_id=document_id, version=row.version, passage_count=len(chunks)
    )


@router.post("/semantic-search")
def semantic_search(
    body: SearchInput,
    organization: Tenant,
    identity: CurrentIdentity,
    session: Database,
    provider: Embeddings,
    response: Response,
) -> list[Match]:
    response.headers["Cache-Control"] = "no-store"
    return retrieve_passages(body, organization, identity, session, provider)


def retrieve_passages(
    body: SearchInput,
    organization: Tenant,
    identity: CurrentIdentity,
    session: Database,
    provider: OllamaEmbeddings,
) -> list[Match]:
    vector = embed(provider, [body.query])[0]
    rows = session.execute(
        text(f"""
        SELECT e.document_id, d.title, e.version, e.passage_number, e.passage,
               e.embedding <=> CAST(:vector AS vector) AS distance
        FROM document_embeddings e
        JOIN documents d ON d.organization_id = e.organization_id
            AND d.id = e.document_id AND d.current_version = e.version
        WHERE e.organization_id = :org AND e.model = :model AND {READ_ACCESS}
        ORDER BY distance, e.document_id, e.passage_number
        LIMIT :limit
    """),
        {
            "org": organization.id,
            "model": provider.model,
            "vector": json.dumps(vector),
            "editor": organization.role in ("owner", "admin"),
            "subject": identity.subject,
            "limit": body.limit,
        },
    ).mappings()
    root = f"/api/v1/organizations/{organization.id}/documents"
    return [
        Match.model_validate(
            {
                **row,
                "source_path": f"{root}/{row['document_id']}/versions/{row['version']}",
            }
        )
        for row in rows
    ]
