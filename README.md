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

Check health with `docker compose ps`. The app services are not containerized yet —
they arrive in later phases.
