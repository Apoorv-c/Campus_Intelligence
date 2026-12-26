# Decision note 000 — Stack and project setup

Date: 26 December 2026

## What we changed
Chose the stack the PRD leaves open (Section 19): Python + FastAPI for the API, Next.js for the web app, PostgreSQL 16 with pgvector in Docker, and hand-written SQL migrations applied by a small Python runner.

## Why
- The user chose Python + FastAPI and Next.js.
- The PRD needs PostgreSQL features (Section 11): row-level security, exclusion constraints, full-text search and pgvector. So PostgreSQL stays.
- A small SQL runner keeps every constraint, trigger and RLS policy visible in plain SQL files. It is easier to explain than an ORM migration tool.
- pgvector, citext and pgcrypto are enabled in migration `0001_baseline.sql`.

## What we considered instead
- Node + Fastify and React + Vite (my first proposal). Rejected by the user.
- SQLAlchemy + Alembic. More moving parts at this stage. SQLAlchemy can be added later for queries; migrations stay as SQL.
- SQLite or MySQL. They cannot do row-level security or exclusion constraints, so they fail the PRD.

## How we tested it
- `docker info` shows engine 29.9.3.
- `docker compose up -d` starts PostgreSQL 16 with pgvector.
- Migration runner applies `0001_baseline.sql` and can run again without changes.
- `GET /api/v1/health` returns `status: ok` with the three extensions.
- Next.js dev server starts at http://localhost:3000 and shows the API health result.

## Which requirement it affects
- Section 14.1 (starter architecture choices).
- Section 11.2 (preventing duplicates and conflicting updates) — SQL constraints stay visible.
- Section 18.1 (a classmate can set the project up from the README in under 30 minutes).
