# GapAI

GapAI is a job-posting copilot. This file records the decisions that guide how we
build it so every phase stays consistent.

## Build style

Claude writes the code; Drew directs. Each phase ends with an **explain-back**
(Claude explains what was built and why) before moving on to the next phase. Keep
changes scoped to the current phase — do not pull work forward.

## Phases

- **0 — Setup** (this phase): monorepo scaffolding, Postgres + Redis via Docker, CI,
  one passing test per service. No application logic.
- **1 — LLM extraction**: extract structured skills/requirements from a posting.
- **2 — Eval set**: 30 labeled postings to start, kept as a fixed held-out set.
- **3 — C# ingestion**: the `ingest/` service pulls and normalizes postings.
- **4 — Worker + embeddings**: background worker, embeddings, DB tables/migrations.
- **5 — RAG with citations**: retrieval-augmented answers that cite sources.
- **6 — Agent with tools**: an agent that can call tools.
- **7 — React UI**: the `web/` front end.
- **8 — Tracing + Claude backend + README**: observability, Claude as a backend, docs.
- **9 — (optional) Own extractor**: train a custom extractor.
- **10 — (optional) Deployment**.

## LLM providers

All providers sit behind a single interface. Skills come from LLM calls — **no model
training before Phase 9**.

- **Groq `openai/gpt-oss-20b`** — dev default, with `gpt-oss-120b` for comparison.
- **Ollama `qwen2.5:7b`** — local, runs on the host.
- **Claude Haiku** — final eval.

## Host ports

Other projects on this machine already use 5432, 5433, and 6379, so GapAI uses:

- **Postgres** — host `5434` (container `5432`).
- **Redis** — host `6380` (container `6379`).
- **Ollama** — host `11434` (runs on the host, not in Docker). App services added in
  later phases get `extra_hosts: ["host.docker.internal:host-gateway"]` to reach it.

## Phase 1 — LLM extraction (ai/)

Files (package `app`, under `ai/`):

- `app/config.py` — pydantic-settings `Settings`, reads the repo root `.env`.
- `app/schemas.py` — `Skill`, `PostingExtraction` (strict: no extra fields, every
  field required; `min_years_experience` is `null` when unknown).
- `app/llm/` — provider interface (`base.py`: `complete_json(system, user, schema)`
  → `LLMResponse` with text, provider, model, latency, tokens; shared HTTP 429
  retry) plus `groq.py` and `ollama.py`. `get_provider(name, settings)` picks one.
- `app/prompts.py` — extraction system prompt and `PROMPT_VERSION`. Bump the
  version whenever the prompt text changes.
- `app/skills.py` — alias map, `normalize_skill_name()`, dedupe (required wins).
- `app/extract.py` — `extract(text, provider)` + CLI. Retries invalid output up to
  2 times with the error sent back, then drops skills whose evidence is not in
  the posting.

Run the CLI from `ai/` (JSON on stdout, run summary on stderr, non-zero on failure):

```sh
python -m app.extract tests/fixtures/sample_posting.txt --provider groq
python -m app.extract tests/fixtures/sample_posting.txt --provider ollama
python -m app.extract tests/fixtures/sample_posting.txt --prompt-version v1
```

`app/prompts.py` keeps every prompt version; `--prompt-version` picks one (default
is `PROMPT_VERSION`, currently `v2`).

Tests: `pytest` runs offline. Tests marked `live` call real providers and are
skipped unless selected with `pytest -m live`. CI never runs them.

## Phase 2 — Eval set and harness

Labeling rules and the label format live in `evals/LABELING.md`.

Data layout (repo root):

- `evals/postings/<id>.txt` — raw posting text (git-ignored).
- `evals/labels/<id>.json` — hand labels (committed).
- `evals/results/` — run outputs and `summary.md` (committed).
- `.cache/` — cached extraction responses (git-ignored), keyed by provider, model,
  prompt version, posting text and run number.

Code lives in `ai/app/evals/` (`labels.py`, `label.py`, `scoring.py`, `cache.py`,
`run.py`). Run from `ai/`:

```sh
python -m app.evals.label add <id> --file <path> --company <name> --role <title> [--url <url>]
python -m app.evals.label list
python -m app.evals.label split --heldout <n> --seed 42
python -m app.evals.label check
python -m app.evals.run --provider groq|ollama [--split dev|heldout] [--runs 3] [--limit n] [--prompt-version v1|v2]
```

`add` drafts skills by keyword-matching the alias map in `app/skills.py` (no LLM).
`split` only draws new held-out postings from done postings with no split yet, and
refuses to move any posting already in `heldout`. `run` scores only `done` labels.

**Held-out postings are never used to tune prompts.** Tune on `dev`; run
`--split heldout` only for final comparisons.

## Phase 3 — C# ingestion (ingest/)

**Alembic in `ai/` owns the database schema.** Every table, index and constraint is
created or changed by a migration in `ai/alembic/versions/`. The C# service only reads
and writes rows — it never creates or alters tables. Migrations read `DATABASE_URL` from
the repo root `.env`; run them from `ai/` with `alembic upgrade head`.

`ingest/Ingest.Api` layout:

- `Postings/` — `PostingEndpoints` (`POST /postings`, `GET /postings/{id}/status`),
  `IPostingRepository` (Npgsql + Dapper), `IPostingPublisher` (StackExchange.Redis
  `XADD postings:ingested MAXLEN ~ 10000` with `posting_id`, `enqueued_at`),
  `PendingRepublisher` (re-publishes rows pending > 30 s, every 30 s).
- `Text/` — `TextCleaner` (pure, AngleSharp) and `ContentHasher` (SHA-256 hex of the
  lowercased clean text; unique in `postings.content_hash`).
- `Fetching/` — `UrlGuard` (http/https only, rejects non-public addresses, resolver is
  injectable) and `HttpUrlFetcher` (10 s, 2 MB, 3 redirects; the guard runs on every
  hop and inside the socket connect callback so DNS rebinding can't bypass it).
- `Health/` — `/health` checks Postgres and Redis; `503` if either fails.

Status flow: insert `pending` → publish → `queued`. If publishing fails the row stays
`pending` and the republisher retries. `processing`/`done`/`failed` belong to the Phase 4
worker. Config comes from `ConnectionStrings__Postgres` and `ConnectionStrings__Redis`
(Development defaults: `localhost:5434`, `localhost:6380`). In Docker the service runs
on host port **5080**.

## Phase 4 — Worker, storage and embeddings (ai/)

Migration `0002` adds the `vector` extension, `postings.attempts`, and the
`extractions`, `extraction_skills` and `chunks` tables (HNSW cosine index on
`chunks.embedding`, `vector(768)`). SQLAlchemy models in `app/db.py` mirror the
migrations; `alembic/env.py` uses them as `target_metadata`, and a test checks that
autogenerate finds no difference.

- `app/chunking.py` — `chunk_text(text, size, overlap)`: line-aligned chunks with
  `char_start`/`char_end` into the clean text. Overlap is whole trailing lines that fit
  in `CHUNK_OVERLAP`, so a chunk whose last line is longer than the overlap has none.
  Lines longer than `CHUNK_SIZE` are split at spaces.
- `app/embeddings.py` — `Embedder` protocol, `OllamaEmbedder` (`nomic-embed-text` via
  `/api/embed`, batched, `search_document: ` / `search_query: ` prefixes, dimension 768
  enforced).
- `app/worker/` — consumer group `extractors` on `postings:ingested`. Per message:
  skip (and ack) missing or `done` postings → `processing`, `attempts + 1` → extract →
  chunk → embed → one transaction replaces extraction, skills and chunks and sets `done`
  → ack. A failure stores the error, sets the posting back to `queued` and leaves the
  message unacked; messages idle over 300 s are reclaimed every 60 s, and the 3rd
  failed delivery sets `failed` and writes `postings:dead`. SIGTERM/SIGINT finish the
  current message first.

Settings (root `.env`): `REDIS_URL`, `WORKER_PROVIDER` (groq), `WORKER_PROMPT_VERSION`
(v2), `EMBEDDING_MODEL`, `CHUNK_SIZE` (400, picked by the Phase 5 sweep), `CHUNK_OVERLAP` (100).

```sh
python -m app.worker                                   # run the worker
python -m app.worker.enqueue --status failed|pending|done|all   # reprocess
python scripts/load_eval_postings.py                  # POST evals/postings/*.txt to INGEST_URL
TEST_DATABASE_URL=postgresql+psycopg://...:5434/gapai_test pytest   # DB-backed tests
```

DB-backed tests skip unless `TEST_DATABASE_URL` points at a disposable database (they
migrate it and truncate `postings`); CI provides one as a service container. In Docker
the `worker` service runs `alembic upgrade head` and then the worker, reaching Ollama on
the host through `host.docker.internal`.

## Phase 5 — Retrieval, /ask and the retrieval eval (ai/)

Migration `0003` adds `postings.company`, `title`, `external_id` (unique; the eval
posting id), `chunks.chunk_size` / `chunk_overlap`, and a generated
`chunks.text_search` tsvector with a GIN index. The C# ingest API accepts the three
metadata fields, fills only null ones on a duplicate, and returns `409` when an
`external_id` already belongs to a different posting.

- `app/retrieval.py` — `Retriever.search(query, k, mode, filters)`. `vector` orders by
  cosine distance of `embed_query`; `hybrid` fuses the top 50 vector and top 50
  full-text hits (ranked with `ts_rank_cd`) with reciprocal rank fusion (k=60). The
  full-text query ORs the question's `to_tsvector('english', ...)` lexemes after
  dropping a stemmed stoplist of domain-common words (`FULLTEXT_STOPWORDS`); if nothing
  remains, hybrid uses the vector ranking alone. Filters: `role_type`,
  `company` (case-insensitive), `skill` (canonicalized, via `extraction_skills`),
  `external_only`.
- `app/ask.py` — numbers excerpts `[1]..[k]` with company and title, calls the
  `ASK_PROVIDER` with the ask prompt (`app/prompts.py`: `ask-v1` strict, `ask-v2` answers
  partially and says what is missing; default `ASK_PROMPT_VERSION`; add a new version
  whenever the prompt text changes), and parses citations (`[n]` and full-width `【n】`),
  invalid numbers, uncited sentences, list introductions (a line ending in ":" followed
  by list items) and the exact abstention sentence.
- `app/api/main.py` — FastAPI: `GET /health`, `POST /search`, `POST /ask`. Docker
  service `api` on host port **8001**.
- `python -m app.chunks.rebuild --size N --overlap M` re-chunks and re-embeds every
  posting.

Retrieval eval (`evals/retrieval/questions.jsonl`, run from `ai/`):

```sh
python -m app.evals.retrieval split --heldout 12 --seed 42
python -m app.evals.retrieval run --split dev --k 3 5 10 --mode vector hybrid
python -m app.evals.retrieval sweep --split dev      # sizes 400/800/1200; rebuilds at the winner
python -m app.evals.answers --split dev --prompt-version ask-v1 ask-v2 --k 5 10
```

Runs use `external_only`, collapse chunks to postings in rank order, and exclude
`unanswerable` questions from hit@k / recall@k / MRR. Hybrid runs record each
question's full-text candidate count. The sweep picks the winner by dev recall@5
(ties: MRR@5); the current defaults (chunk size 400, `hybrid`) come from it. The
answers eval reports citation coverage over all sentences and excluding list
introductions. **Held-out questions are never
used to tune chunking, retrieval or the ask prompt**; tune on `dev`.

## Rules

- Never commit secrets. `.env` is git-ignored; only `.env.example` is tracked.
- No logged-in scraping — pasted text and public ATS pages only.
- Keep changes scoped to the current phase.
