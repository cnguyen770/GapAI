# GapAI

GapAI is a job-posting copilot: it takes a job posting (pasted text or a public ATS
page), extracts the skills and requirements it asks for, and helps you understand and
respond to it. The project is a monorepo with three services — a C# .NET 8 ingestion
API (`ingest/`), a Python 3.12 FastAPI AI service and worker (`ai/`), and a React +
Vite front end (`web/`) — sharing one Postgres (pgvector) database and one Redis
instance. See [CLAUDE.md](CLAUDE.md) for the phase plan and decisions.

## Running the infrastructure

```bash
cp .env.example .env   # fill in values; never commit .env
docker compose up -d   # starts Postgres (host port 5434) and Redis (host port 6380)
```

Check health with `docker compose ps`. This also builds and starts the ingest service on
host port 5080. Apply the database migration before using it:

```bash
cd ai
pip install -e ".[dev]"
alembic upgrade head   # uses DATABASE_URL from the repo root .env
```

## Worker

`ai/app/worker` consumes `postings:ingested`, extracts skills with the configured LLM
provider, chunks and embeds the posting with Ollama `nomic-embed-text`, and stores the
results in `extractions`, `extraction_skills` and `chunks`. `docker compose up -d` runs
it as the `worker` service (it applies migrations first); Ollama must be running on the
host with `ollama pull nomic-embed-text`. To run it outside Docker:

```bash
cd ai
python -m app.worker
python scripts/load_eval_postings.py           # send the eval postings through ingest
python -m app.worker.enqueue --status done     # reprocess after a prompt change
```

## Search and ask API

`ai/app/api` (FastAPI, host port 8001 in Docker) searches saved postings and answers
questions with numbered citations.

```bash
curl -s localhost:8001/health
curl -s -X POST localhost:8001/search -H 'Content-Type: application/json' \
  -d '{"query": "ROS 2 rosbag", "k": 5, "mode": "hybrid", "filters": {"external_only": true}}'
curl -s -X POST localhost:8001/ask -H 'Content-Type: application/json' \
  -d '{"question": "Which postings require a security clearance?", "k": 5}'
```

Filters: `role_type`, `company`, `skill`, `external_only`. To run it outside Docker:
`cd ai && uvicorn app.api.main:app --port 8001`.

## Ingest service

`ingest/Ingest.Api` (.NET 8 minimal API) accepts a posting as pasted text or a public
URL, cleans it to plain text, dedupes it by SHA-256 of the lowercased clean text, stores
it in `postings`, and publishes its id to the Redis stream `postings:ingested`.

| Endpoint | Result |
| --- | --- |
| `POST /postings` `{"text": "..."}` or `{"url": "https://..."}`, optional `company`, `title`, `external_id` | `202` new (`queued`, or `pending` if Redis publish failed), `200` duplicate (fills missing metadata), `400` neither/both fields, `409` `external_id` taken by another posting, `422` fetch failed, unsafe URL or text under 200 characters |
| `GET /postings/{id}/status` | `{ id, status, error, company, title, external_id, created_at, updated_at }` or `404` |
| `GET /health` | `200` when Postgres and Redis are reachable, else `503` |

URLs must be http(s) on a public address (loopback, private, link-local and unique-local
addresses are refused); fetches time out after 10 s, are capped at 2 MB and follow at
most 3 redirects. Rows stuck in `pending` for over 30 s are re-published every 30 s.

```bash
curl -i -X POST localhost:5080/postings -H 'Content-Type: application/json' \
  -d "$(jq -Rs '{text: .}' ai/tests/fixtures/sample_posting.txt)"
curl -i -X POST localhost:5080/postings -H 'Content-Type: application/json' \
  -d '{"url": "https://boards.greenhouse.io/example/jobs/123"}'
curl localhost:5080/postings/<id>/status
curl localhost:5080/health
```

To run it outside Docker (Development settings point at `localhost:5434` and
`localhost:6380`; override with `ConnectionStrings__Postgres` / `ConnectionStrings__Redis`):

```bash
dotnet run --project ingest/Ingest.Api   # http://localhost:5080
dotnet test ingest/Ingest.sln
```
