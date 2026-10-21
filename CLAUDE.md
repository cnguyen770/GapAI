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

## Rules

- Never commit secrets. `.env` is git-ignored; only `.env.example` is tracked.
- No logged-in scraping — pasted text and public ATS pages only.
- Keep changes scoped to the current phase.
