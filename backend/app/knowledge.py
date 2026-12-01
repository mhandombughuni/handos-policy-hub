from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, StringConstraints
from sqlalchemy import text

from app.tenancy import Database, Tenant

router = APIRouter(
    prefix="/organizations/{organization_id}/documents", tags=["knowledge"]
)
MAX_UPLOAD_BYTES = 262_144
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]


class Document(BaseModel):
    id: UUID
    title: str
    version: int
    created_at: datetime


def require_editor(organization: Tenant) -> None:
    if organization.role not in ("owner", "admin"):
        raise HTTPException(403, "Insufficient organization permissions")


async def read_upload(
    request: Request, _: Annotated[None, Depends(require_editor)]
) -> str:
    media_type = request.headers.get("content-type", "").partition(";")[0].strip()
    if media_type.lower() != "text/plain":
        raise HTTPException(415, "Expected UTF-8 plain text")
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "Document exceeds 256 KiB")
        payload.extend(chunk)
    try:
        content = payload.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(422, "Document must be UTF-8 text") from None
    if not content.strip() or "\x00" in content:
        raise HTTPException(
            422, "Document must contain nonempty text without null bytes"
        )
    return content


Upload = Annotated[str, Depends(read_upload)]
UPLOAD_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {"text/plain": {"schema": {"type": "string", "format": "binary"}}},
    },
}


def store_version(
    session: Database,
    organization: UUID,
    document_id: UUID,
    version: int,
    title: str,
    content: str,
) -> Document:
    created_at = session.execute(
        text("""
            INSERT INTO document_versions
                (organization_id, document_id, version, content)
            VALUES (:organization, :id, :version, :content) RETURNING created_at
        """),
        {
            "organization": organization,
            "id": document_id,
            "version": version,
            "content": content,
        },
    ).scalar_one()
    return Document(id=document_id, title=title, version=version, created_at=created_at)


@router.post("", status_code=201, openapi_extra=UPLOAD_SCHEMA)
def create_document(
    title: Annotated[Title, Query()],
    content: Upload,
    organization: Tenant,
    session: Database,
) -> Document:
    if "\x00" in title:
        raise HTTPException(422, "Title must not contain null bytes")
    document_id = uuid4()
    session.execute(
        text(
            "INSERT INTO documents (organization_id, id, title) "
            "VALUES (:org, :id, :title)"
        ),
        {"org": organization.id, "id": document_id, "title": title},
    )
    return store_version(session, organization.id, document_id, 1, title, content)


@router.get("")
def list_documents(
    organization: Tenant,
    session: Database,
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Document]:
    if q and "\x00" in q:
        raise HTTPException(422, "Search query must not contain null bytes")
    search = "AND v.search_vector @@ plainto_tsquery('simple', :query)" if q else ""
    rows = session.execute(
        text(f"""
            SELECT d.id, d.title, v.version, v.created_at
            FROM documents d JOIN document_versions v
                ON v.organization_id = d.organization_id AND v.document_id = d.id
                   AND v.version = d.current_version
            WHERE d.organization_id = :organization {search}
            ORDER BY v.created_at DESC, d.id
            LIMIT :limit OFFSET :offset
        """),
        {"organization": organization.id, "query": q, "limit": limit, "offset": offset},
    ).mappings()
    return [Document.model_validate(dict(row)) for row in rows]


@router.post("/{document_id}/versions", status_code=201, openapi_extra=UPLOAD_SCHEMA)
def append_version(
    document_id: UUID,
    content: Upload,
    organization: Tenant,
    session: Database,
) -> Document:
    row = session.execute(
        text("""
            UPDATE documents SET current_version = current_version + 1
            WHERE organization_id = :organization AND id = :id
            RETURNING title, current_version
        """),
        {"organization": organization.id, "id": document_id},
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Document not found")
    return store_version(
        session, organization.id, document_id, row.current_version, row.title, content
    )


@router.get("/{document_id}/versions/{version}", response_class=PlainTextResponse)
def read_version(
    document_id: UUID,
    version: Annotated[int, Path(ge=1, le=2147483647)],
    organization: Tenant,
    session: Database,
) -> PlainTextResponse:
    content = session.execute(
        text("""
            SELECT content FROM document_versions
            WHERE organization_id = :organization AND document_id = :id
              AND version = :version
        """),
        {"organization": organization.id, "id": document_id, "version": version},
    ).scalar_one_or_none()
    if content is None:
        raise HTTPException(404, "Document version not found")
    return PlainTextResponse(
        content,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": 'attachment; filename="document.txt"',
        },
    )
