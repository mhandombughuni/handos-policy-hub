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
HANDOS_TEST_DATABASE_URL=postgresql+psycopg://handos_runtime:handos_runtime_local@127.0.0.1:5432/handos uv run --locked pytest --cov=app
```

## Database roles

Compose initializes a restricted `handos_runtime` login on a new volume and runs
Alembic with the migration identity. If reusing a Stage 1 development volume,
provision the role before bringing up the migration and API services:

```sh
docker compose up -d db
docker compose exec -T db sh /docker-entrypoint-initdb.d/01-runtime-role.sh
docker compose up --build
```

For native PostgreSQL, install pgvector, create a restricted login named
`handos_runtime` with the same attributes as the init script, and run Alembic with
the migration owner's `DATABASE_URL`. Start Uvicorn with the runtime login's URL.
Run these commands from `backend/`:

```sh
DATABASE_URL="$HANDOS_MIGRATION_URL" uv run --locked alembic upgrade head
DATABASE_URL="$HANDOS_RUNTIME_URL" uv run --locked uvicorn app.main:create_app --factory --no-access-log
```

Keep migrations explicit while tables are defined in SQL. Use a migration role
that owns the schema and can grant the runtime role the permissions in the
migrations. Preinstall pgvector when the migration role cannot create it.

## Identity and organizations

Set `OIDC_ISSUER`, `OIDC_AUDIENCE`, and `OIDC_JWKS_URL` together for one trusted
issuer. Configure the provider to issue RS256-signed API access tokens with an
immutable subject, the API audience, and, for invitation redemption, an email
and the boolean `email_verified` claim. Use an audience reserved for the API.
Treat changing the issuer as a user identity migration.

All organization routes require a bearer access token.

| Method and path under `/api/v1` | Access |
| --- | --- |
| POST /organizations | Register a workspace and become its owner |
| GET /organizations | List your memberships, with limit and offset |
| GET /organizations/{organization_id} | Select a workspace where you have a membership |
| POST /organizations/{organization_id}/invitations | Owners invite admins or members. Admins invite members |
| POST /organizations/{organization_id}/invitations/accept | Redeem the token with the matching verified email |

The client selects the tenant with the organization ID in each request. The
server verifies membership and sets the tenant for the current database
transaction. The invitation endpoint returns the token once. Share it privately
with the intended recipient. It expires in seven days and is consumed atomically
with membership creation. Existing roles are preserved when a member redeems
another invitation.

## Institutional documents

The private document API is under `/api/v1/organizations/{organization_id}/documents`.
All requests use the organization bearer token flow. Owners and admins upload
documents. Members can list, search, and download documents they can read.

| Method and path relative to the document collection | Behavior |
| --- | --- |
| POST `?title=Quarterly%20report` | Create the document and its first version |
| GET `?q=irrigation&limit=25&offset=0` | List current versions, optionally matching whole terms in their text |
| POST `/{document_id}/versions` | Append a version and make it current |
| GET `/{document_id}/versions/{version}` | Download an immutable version as text |

Send uploads as raw UTF-8 bodies with `Content-Type: text/plain` or
`Content-Type: text/csv`. Each body must contain nonblank text without null
bytes and is capped at 256 KiB. CSV uses comma delimiters, a header with named
columns, and matching column counts on nonblank rows. Quoted fields and an
optional UTF-8 BOM are supported. CSV is stored and indexed as text. The API
does not evaluate spreadsheet formulas.

Search uses PostgreSQL full-text matching with the simple dictionary. Each
version has its own media type. Downloads preserve the original bytes and use
a matching file extension. Earlier versions remain downloadable and are excluded
from search. Existing versions remain `text/plain`.

The application checks membership and write permissions. PostgreSQL checks the
active tenant and membership again under the restricted runtime role. Versions
are added in the same transaction that updates the current version. Use
synthetic documents during development. The API stores document content and originals in PostgreSQL. Retention controls are future work.

### PDF uploads

Send the original bytes with `Content-Type: application/pdf`. Each PDF can be up
to 2 MiB and 100 pages. The API indexes up to 256 KiB of extracted UTF-8 text and
returns the unchanged PDF as an attachment when the version is downloaded.
PDFs need a searchable text layer. Encrypted files and image-only scans are
rejected. OCR is outside this increment.

The PDF parser is [pypdf](https://github.com/py-pdf/pypdf/blob/main/LICENSE),
licensed under BSD-3-Clause.

### Word uploads

Send an unencrypted `.docx` as a raw upload with
`application/vnd.openxmlformats-officedocument.wordprocessingml.document`.
The 2 MiB upload limit and 256 KiB extracted UTF-8 limit also apply to Word.
Search indexes paragraphs and table-cell text from the document body. The API
returns the original file as a `.docx` attachment. Headers, footers, embedded
files, and legacy `.doc` files are outside this increment.

PDF and Word share a separate extraction process with wall-clock and CPU
limits, a Linux address-space limit, and a concurrency cap per API process.
The Word parser reads only the content-type declarations and main document XML
from the archive. It bounds each XML part and rejects DTDs using
[defusedxml](https://github.com/tiran/defusedxml).

### Excel uploads

Send a standard unencrypted `.xlsx` as a raw upload with
`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`. The API
indexes visible worksheet names and cell values. Formula cells contribute
their cached values when present. The extraction process neither calculates
formulas nor follows external workbook links. Hidden worksheets are excluded
from search. The downloaded workbook is the unchanged original, including
any hidden sheets or formulas it contains.

Workbook limits are 2 MiB uploaded, 16 MiB expanded, 32 sheets, 10,000 rows,
256 columns per row, 50,000 cell positions, and 256 KiB of extracted text.
Row and cell limits apply across visible sheets. Workbooks need at least one
searchable value in a visible sheet. Legacy `.xls` and macro-enabled `.xlsm`
formats are outside this increment. Excel shares the bounded extraction
worker and uses [openpyxl in read-only mode](https://openpyxl.readthedocs.io/en/stable/optimized.html).

### Document access

Documents are organization-readable by default, including documents migrated from
earlier stages. Owners and admins can set `restricted=true` when uploading or
PUT `{"restricted": true}` to `/{document_id}/visibility` later. Restricted
documents remain visible to owners and admins. Other members need an explicit
read grant to discover or download any version of the document.

- GET `/{document_id}/readers` lists grants with optional `limit` and `offset`.
- PUT `/{document_id}/readers` with `{"subject": "<OIDC subject>"}` adds an
  idempotent grant for an existing member of this organization.
- DELETE `/{document_id}/readers?subject=<OIDC subject>` revokes that grant.

Only owners and admins manage grants. Grants persist when a document becomes
organization-readable again, and take effect when it is restricted. To
withdraw a grant, remove it explicitly. Downgrading migration 0009 removes
this feature and restores organization-wide access.

### Semantic search

Set `OLLAMA_URL` to the base URL of an approved locally hosted Ollama instance
and `OLLAMA_EMBEDDING_MODEL` to an installed, stable model that supports
768-dimensional embeddings. The API sends document passages and search queries
to that service. In Compose, the service must be reachable from the API
container. Leave both settings blank to disable semantic indexing and search.
The integration uses the [Ollama embedding API](https://docs.ollama.com/api/embed).

- Owners and admins POST to `/{document_id}/semantic-index` to index the current
  document version. Indexing is explicit for existing documents and after each
  upload. Repeating the request for the same version and model reuses the index.
- Members POST `{"query": "water treatment", "limit": 10}` to
  `/semantic-search`. Results contain matching passages, cosine distance,
  and an authenticated download path to the exact source version.

Both paths are relative to the organization document collection. The API ranks
accessible passages from current indexed versions using exact cosine distance.
Older versions and other model indexes are excluded. Uploads and full-text
search work independently of the embedding service. If the model changes, use
a new configured model identifier and index the documents again.

### Source-linked answers

Set `OLLAMA_ANSWER_MODEL` to a locally installed model that supports
[Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs).
This setting is separate from the embedding model. Keep it blank to leave
answers disabled. Use the approved Ollama service configured for semantic search.

Members can POST `{"question": "What did the water assessment find?"}` to
`/api/v1/organizations/{organization_id}/documents/answers`. The endpoint sends
the question and up to six accessible, indexed passages to the answer model.
If retrieval finds no passages, it returns an empty claim list without calling
the answer model.

The response includes the configured model, prompt version, and up to five
draft claims. Each claim includes a verbatim quote and an authenticated
download path to the source version. The server checks quote text and passage
IDs against retrieval results and rechecks document access and versions before
returning. A matching quote confirms that the cited text exists. Staff still
need to judge whether the passage supports the claim before using it in a
consequential decision. The model has no application tools and the endpoint
does not save answers or publish content.

## Programs and results indicators

The private evidence API is under `/api/v1/organizations/{organization_id}/programs`.
Owners and admins create records. Organization members can list them. Each list
supports `limit` and `offset`.

| Method | Path relative to the program collection | Request or filter |
| --- | --- | --- |
| POST | Collection root | Program `name` |
| GET | Collection root | Pagination |
| POST | `/{program_id}/indicators` | `name`, `result_level`, `unit`, and optional `baseline` and `target` |
| GET | `/{program_id}/indicators` | Optional `result_level` filter and pagination |
| POST | `/{program_id}/indicators/{indicator_id}/observations` | `observed_on` as an ISO calendar date, `value`, and a `source` reference |
| GET | `/{program_id}/indicators/{indicator_id}/observations` | Pagination, newest dates first |

The supported results levels are `input`, `activity`, `output`, `outcome`, and
`impact`. An indicator records what the program measures. Establishing whether
the program caused the result requires a separate evaluation design.

Send decimal values as strings to preserve precision across clients. Values
support up to 14 digits before and six after the decimal point and are returned
as strings. Use the indicator's unit for its baseline, target, and observations.
An indicator accepts one observation per calendar date. A repeat submission
receives HTTP 409. Use synthetic aggregates and source references during
development.

## Funding opportunity register

The private register is under
`/api/v1/organizations/{organization_id}/funding-opportunities`.
Owners and admins create or update records. Members can read their organization's
register.

| Method | Path relative to the collection | Behavior |
| --- | --- | --- |
| POST | Collection root | Register a funding opportunity |
| GET | Collection root | List opportunities with optional status and deadline filters |
| GET | `/{opportunity_id}` | Read one opportunity |
| PUT | `/{opportunity_id}` | Replace editable fields and retain the record ID and creation timestamp |

A record requires a `title`, `funder`, and HTTPS `source_url`. Use the official
announcement URL where available. The API stores the link as a reference.
Use an ISO calendar date for the optional `deadline`. Tracking `status` is
`watching` by default and can be set to `reviewing` or `archived`. On PUT, fields
omitted from the replacement take their defaults.

List filters include `status`, inclusive `deadline_from` and `deadline_through`,
`limit`, and `offset`. Results are ordered by earliest deadline with undated
records last. Date filters exclude undated records. This register supports
staff-entered opportunities. Automated discovery, eligibility checks, and
application workflows are outside this increment.

## Policy developments

The private policy register is under
`/api/v1/organizations/{organization_id}/policy-developments`. Owners and admins
can POST a staff-entered record with `title`, `jurisdiction`, ISO date
`published_on`, HTTPS `source_url`, and `summary`. Members can GET a record by ID
or list records by newest publication date. The list accepts a case-insensitive
`jurisdiction` filter, inclusive `published_from` and `published_through` bounds,
and `limit` and `offset` for pagination. The register stores source references
for staff review. Automated monitoring and alerts are future work.

## Funding disruption scenarios

Organization members can POST to
`/api/v1/organizations/{organization_id}/scenarios/funding-disruption`. The
request supplies one currency code and an ordered array of 1–20 annual
assumptions. Each year supplies `baseline_funding` and `planned_cost` as
nonnegative integers in the currency's minor units, each up to
100,000,000,000,000, and `reduction_bps` from 0 to 10,000. For example:

```json
{
  "currency": "USD",
  "years": [{"baseline_funding": 10000, "planned_cost": 9500, "reduction_bps": 1000}]
}
```

The example returns scenario funding of 9,000 and a scenario gap of 500.
The calculation applies each reduction only to that year's stated funding,
rounds retained funding to the nearest minor unit with ties rounded up, and
calculates each gap as the positive difference between planned cost and
available funding. The totals sum the annual values and gaps, with no surplus
carry-forward. The endpoint assumes a single currency, unchanged stated costs
under disruption, and no inflation adjustment or discounting. It calculates
from the supplied assumptions and does not persist the request or result.

## Human review of drafts

Organization members can submit a `title` and plain-text `content` by POSTing
to `/api/v1/organizations/{organization_id}/review-drafts`. GET on the collection
returns paginated summaries. GET on `/{draft_id}` returns the full draft and
its decision. An owner or admin other than the submitter can POST an
`outcome` of `approved` or `rejected` and a `reason` to
`/{draft_id}/decision`. The server records the actor and timestamp. A second
decision, including a retry after a successful request, receives HTTP 409.
These are internal reviews of immutable drafts and decisions.

## Public policy briefs

Submit a draft with `purpose: "public"` to request editorial review for public
release. Drafts default to `internal`, including existing drafts. An independent
owner or admin must approve the draft before an owner or admin can explicitly
POST to `/api/v1/organizations/{organization_id}/review-drafts/{draft_id}/publication`.

Anyone can GET `/api/v1/public/briefs` to list published titles and timestamps or
GET `/api/v1/public/briefs/{brief_id}` for the text. The public response contains
the brief ID, title, publication time, and, on detail requests, content. The
publication is a snapshot of the approved draft. Publisher and reviewer
identities remain private. A draft can be published once.

An owner or admin can withdraw an active brief with DELETE
`/api/v1/organizations/{organization_id}/publications/{brief_id}`. Withdrawal
records the actor and time and removes the brief from subsequent public API
responses. Public clients may have retained copies. To publish a revision,
submit and review a new public draft.
