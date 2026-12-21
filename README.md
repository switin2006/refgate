# RefGate

A small Git hosting platform where no branch moves without passing a transactional gate.

> **Status: planning.** Nothing is built yet. See [PLAN.md](PLAN.md) for the design and milestones.

## Goals

- Works with the normal `git` CLI: `clone`, `fetch` and `push`
- Pull requests with reviews, required checks and path-based rules
- Merges that stay correct when many people push and merge at once
- RefGate Pages: merge to a branch and a static site goes live

## Planned stack

Python (FastAPI), PostgreSQL, the `git` CLI, HTMX and Docker Compose.
