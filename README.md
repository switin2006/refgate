# RefGate

A small GitHub-style Git hosting platform, built to learn how pushes and merges work underneath.

> **Status: early development.** You can create a repo, then `clone`, `fetch` and `push` with normal Git. There is
> one test user, and no web pages or pull requests yet. See [PLAN.md](PLAN.md) for the design and milestones.

## Run it

You need Docker.

```bash
docker compose up --build --wait       # then open http://localhost:8000/health
docker compose run --rm --build test   # lint and tests
docker compose down                    # stop; add -v to also delete the database
```

Try a push. The test user is `dev` with password `dev`:

```bash
curl -u dev:dev --json '{"name": "demo"}' http://localhost:8000/api/repos
git clone http://dev:dev@localhost:8000/dev/demo.git
```

Database changes go in `refgate/db/migrations/` as `0001_name.sql`, `0002_name.sql` and so on. They run when the
app starts. Never edit one that has already been applied; add a new one.

## How a push works

Git receives the files, then hands the branch update to RefGate instead of applying it. RefGate moves the branch in
a PostgreSQL transaction, only if it is still where the pusher last saw it, and then updates Git's own copy on disk.
If the server dies in between, the copy is repaired on restart. Details: [docs/proc-receive.md](docs/proc-receive.md).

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
