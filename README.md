# RefGate

A small GitHub-style Git hosting platform, built to learn how pushes and merges work underneath.

> **Status: early development.** Only the skeleton exists: the app starts, connects to PostgreSQL and reports its
> health. None of the features below work yet. See [PLAN.md](PLAN.md) for the design and milestones.

## Run it

You need Docker.

```bash
docker compose up --build --wait       # then open http://localhost:8000/health
docker compose run --rm --build test   # lint and tests
docker compose down                    # stop; add -v to also delete the database
```

Database changes go in `refgate/db/migrations/` as `0001_name.sql`, `0002_name.sql` and so on. They run when the
app starts. Never edit one that has already been applied; add a new one.

## What it will do

- `clone`, `fetch` and `push` with the normal `git` CLI
- Browse files, commits and branches
- Pull requests with comments, approvals and merging
- Automatic checks, and extra approval rules for chosen folders
- Host simple static sites from a branch

## What it focuses on

GitHub and GitLab already do all of this. RefGate is a much smaller version, not a replacement. Most of the
effort goes into one part: keeping branches, pull requests, approvals and checks consistent when several
people push or merge at the same time, or when the server crashes partway through.

These are goals until there are tests to back them up. Results will be added here once they exist.

## Planned stack

Python (FastAPI), PostgreSQL, the `git` CLI, HTMX and Docker Compose.
