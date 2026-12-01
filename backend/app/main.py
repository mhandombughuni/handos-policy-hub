import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from app.answers import OllamaAnswers
from app.answers import router as answers_router
from app.auth import TokenVerifier
from app.config import Settings
from app.db import build_engine, build_session_factory, check_database
from app.embeddings import OllamaEmbeddings
from app.evidence import router as evidence_router
from app.funding import router as funding_router
from app.knowledge import router as knowledge_router
from app.policy import router as policy_router
from app.publications import editorial, public
from app.reviews import router as reviews_router
from app.scenarios import router as scenarios_router
from app.semantic import router as semantic_router
from app.tenancy import router as organizations_router

logger = logging.getLogger("uvicorn.error")


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


def error(
    status: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    body = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(body.model_dump(), status_code=status, headers=headers)


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings if settings is not None else Settings()
    logger.setLevel(config.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = build_engine(config)
        app.state.document_workers = asyncio.Semaphore(2)
        app.state.engine = engine
        app.state.sessions = build_session_factory(engine)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="Handos Policy Hub",
        version="0.1.0",
        lifespan=lifespan,
        responses={500: {"model": ErrorResponse}},
    )

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "Request failed"
        return error(exc.status_code, "http_error", message, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        return error(422, "invalid_request", "Request validation failed")

    @app.middleware("http")
    async def handle_unexpected_errors(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        try:
            return await call_next(request)
        except Exception as exc:
            logger.error(
                '{"event":"request_failed","exception_type":"%s"}', type(exc).__name__
            )
            return error(500, "internal_error", "Internal server error")

    @app.get("/health", tags=["operations"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(
        "/ready",
        tags=["operations"],
        response_model=dict[str, str],
        responses={503: {"model": ErrorResponse}},
    )
    def ready(request: Request) -> Response:
        try:
            check_database(request.app.state.engine)
        except SQLAlchemyError:
            logger.warning('{"event":"database_unavailable"}')
            return error(503, "database_unavailable", "Database unavailable")
        return JSONResponse({"status": "ready"})

    api = APIRouter(prefix="/api/v1")

    @api.get("/")
    def index() -> dict[str, str]:
        return {"service": "handos-policy-hub", "api_version": "v1"}

    app.state.token_verifier = TokenVerifier(config)
    api.include_router(organizations_router)
    api.include_router(knowledge_router)
    api.include_router(evidence_router)
    api.include_router(funding_router)
    api.include_router(policy_router)
    api.include_router(scenarios_router)
    api.include_router(reviews_router)
    api.include_router(editorial)
    api.include_router(public)
    api.include_router(semantic_router)
    api.include_router(answers_router)
    app.state.embeddings = (
        OllamaEmbeddings(str(config.ollama_url), config.ollama_embedding_model)
        if config.ollama_url and config.ollama_embedding_model
        else None
    )
    app.state.answers = (
        OllamaAnswers(str(config.ollama_url), config.ollama_answer_model)
        if config.ollama_url and config.ollama_answer_model
        else None
    )
    app.include_router(api)
    return app
