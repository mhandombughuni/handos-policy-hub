from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.responses import PlainTextResponse
from psycopg.errors import ForeignKeyViolation
from pydantic import BaseModel, StringConstraints
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.auth import CurrentIdentity
from app.tenancy import Database, Tenant, require_editor

router = APIRouter(
    prefix="/organizations/{organization_id}/documents", tags=["knowledge"]
)
MAX_UPLOAD_BYTES = 262_144
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]


WRITE = [Depends(require_editor)]
Subject = Annotated[
    str, StringConstraints(min_length=1, max_length=255, pattern=r"^[^\x00]+$")
]
READ_ACCESS = """
    (
        NOT d.restricted OR :editor OR EXISTS (
            SELECT 1 FROM document_readers r
            WHERE r.organization_id = d.organization_id
              AND r.document_id = d.id AND r.subject = :subject
        )
    )
"""


class Visibility(BaseModel):
    restricted: bool


class Reader(BaseModel):
    subject: Subject


class Document(BaseModel):
    id: UUID
    title: str
    version: int
    created_at: datetime
    restricted: bool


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
    restricted: bool,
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
    return Document(
        id=document_id,
        title=title,
        version=version,
        created_at=created_at,
        restricted=restricted,
    )


@router.post("", status_code=201, openapi_extra=UPLOAD_SCHEMA)
def create_document(
    title: Annotated[Title, Query()],
    content: Upload,
    organization: Tenant,
    session: Database,
    restricted: bool = False,
) -> Document:
    if "\x00" in title:
        raise HTTPException(422, "Title must not contain null bytes")
    document_id = uuid4()
    session.execute(
        text(
            "INSERT INTO documents (organization_id, id, title, restricted) "
            "VALUES (:org, :id, :title, :restricted)"
        ),
        {
            "org": organization.id,
            "id": document_id,
            "title": title,
            "restricted": restricted,
        },
    )
    return store_version(
        session, organization.id, document_id, 1, title, content, restricted
    )


@router.get("")
def list_documents(
    organization: Tenant,
    identity: CurrentIdentity,
    session: Database,
    response: Response,
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[Document]:
    if q and "\x00" in q:
        raise HTTPException(422, "Search query must not contain null bytes")
    search = "AND v.search_vector @@ plainto_tsquery('simple', :query)" if q else ""
    rows = session.execute(
        text(f"""
            SELECT d.id, d.title, v.version, v.created_at, d.restricted
            FROM documents d JOIN document_versions v
                ON v.organization_id = d.organization_id AND v.document_id = d.id
                   AND v.version = d.current_version
            WHERE d.organization_id = :organization AND {READ_ACCESS} {search}
            ORDER BY v.created_at DESC, d.id
            LIMIT :limit OFFSET :offset
        """),
        {
            "organization": organization.id,
            "query": q,
            "limit": limit,
            "offset": offset,
            "editor": organization.role in ("owner", "admin"),
            "subject": identity.subject,
        },
    ).mappings()
    response.headers["Cache-Control"] = "no-store"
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
            RETURNING title, current_version, restricted
        """),
        {"organization": organization.id, "id": document_id},
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Document not found")
    return store_version(
        session,
        organization.id,
        document_id,
        row.current_version,
        row.title,
        content,
        row.restricted,
    )


@router.get("/{document_id}/versions/{version}", response_class=PlainTextResponse)
def read_version(
    document_id: UUID,
    version: Annotated[int, Path(ge=1, le=2147483647)],
    organization: Tenant,
    session: Database,
    identity: CurrentIdentity,
) -> PlainTextResponse:
    content = session.execute(
        text(f"""
            SELECT v.content FROM document_versions v
            JOIN documents d
                ON d.organization_id = v.organization_id AND d.id = v.document_id
            WHERE d.organization_id = :organization AND d.id = :id
              AND v.version = :version AND {READ_ACCESS}
        """),
        {
            "organization": organization.id,
            "id": document_id,
            "version": version,
            "editor": organization.role in ("owner", "admin"),
            "subject": identity.subject,
        },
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


@router.put("/{document_id}/visibility", dependencies=WRITE)
def change_visibility(
    document_id: UUID,
    body: Visibility,
    organization: Tenant,
    session: Database,
) -> Visibility:
    changed = session.scalar(
        text("""
        UPDATE documents SET restricted = :restricted
        WHERE organization_id = :org AND id = :id RETURNING id
    """),
        {"org": organization.id, "id": document_id, "restricted": body.restricted},
    )
    if changed is None:
        raise HTTPException(404, "Document not found")
    return body


def reader_scope(
    document_id: UUID, organization: Tenant, session: Database
) -> dict[str, UUID]:
    scope = {"org": organization.id, "id": document_id}
    exists = session.scalar(
        text("""
        SELECT 1 FROM documents WHERE organization_id = :org AND id = :id
    """),
        scope,
    )
    if exists is None:
        raise HTTPException(404, "Document not found")
    return scope


ReaderScope = Annotated[dict[str, UUID], Depends(reader_scope)]


@router.get("/{document_id}/readers", dependencies=WRITE)
def list_readers(
    scope: ReaderScope,
    session: Database,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> list[Reader]:
    subjects = session.scalars(
        text("""
        SELECT subject FROM document_readers
        WHERE organization_id = :org AND document_id = :id
        ORDER BY subject LIMIT :limit OFFSET :offset
    """),
        {**scope, "limit": limit, "offset": offset},
    )
    return [Reader(subject=subject) for subject in subjects]


@router.put("/{document_id}/readers", status_code=204, dependencies=WRITE)
def grant_reader(body: Reader, scope: ReaderScope, session: Database) -> Response:
    try:
        session.execute(
            text("""
            INSERT INTO document_readers (organization_id, document_id, subject)
            VALUES (:org, :id, :subject) ON CONFLICT DO NOTHING
        """),
            {**scope, "subject": body.subject},
        )
    except IntegrityError as exc:
        if (
            isinstance(exc.orig, ForeignKeyViolation)
            and exc.orig.diag.constraint_name == "document_readers_membership_fk"
        ):
            raise HTTPException(404, "Organization member not found") from None
        raise
    return Response(status_code=204)


@router.delete("/{document_id}/readers", status_code=204, dependencies=WRITE)
def revoke_reader(
    subject: Annotated[Subject, Query()],
    scope: ReaderScope,
    session: Database,
) -> Response:
    session.execute(
        text("""
        DELETE FROM document_readers
        WHERE organization_id = :org AND document_id = :id AND subject = :subject
    """),
        {**scope, "subject": subject},
    )
    return Response(status_code=204)
