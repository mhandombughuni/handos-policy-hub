# Development setup

Use Git, uv, Python 3.12, and Docker with Compose v2. Node.js is reserved for frontend work. VS Code can open the repository root and use the backend virtual environment once installed.

The initial workspace had Git 2.54.0, Python 3.14.7, and Node.js 22.14.0 on PATH. Python 3.12, uv, Docker, and Compose were absent. The GitHub default branch was `main` and the initial commit contained the project license. The workspace was empty before cloning.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Docker with Compose](https://docs.docker.com/compose/install/). Run `uv python install 3.12` and verify the Docker daemon with `docker info`. Copy `.env.example` to `.env` for local development and keep your overrides out of Git.

## Start the backend

```sh
cp .env.example .env
docker compose up --build
```

Compose starts PostgreSQL with pgvector, runs Alembic once, then starts the API.
Open http://127.0.0.1:8000/docs for OpenAPI. The liveness probe is
`GET /health`, the database readiness probe is `GET /ready`, and the versioned
service index is `GET /api/v1/`. Errors use an `error` object with `code` and
`message` fields.

To run checks with the Compose database available:

```sh
cd backend
uv sync --locked
uv run --locked ruff check .
uv run --locked mypy app
HANDOS_TEST_DATABASE_URL=postgresql+psycopg://handos:handos_local@127.0.0.1:5432/handos uv run --locked pytest --cov=app
```

For a native run with an equivalent PostgreSQL instance, set `DATABASE_URL` in
the root `.env` or export it, then run `uv run --locked alembic upgrade head`
and `uv run --locked uvicorn app.main:create_app --factory --no-access-log`
from `backend/`. The local database role can install extensions. A hosted
environment should preinstall pgvector or grant that privilege only to the
migration identity.
