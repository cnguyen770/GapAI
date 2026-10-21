-- GapAI database bootstrap (Phase 0).
-- Runs automatically on first container start via /docker-entrypoint-initdb.d.
-- Tables and migrations arrive in Phase 4; this only enables pgvector.
CREATE EXTENSION IF NOT EXISTS vector;
