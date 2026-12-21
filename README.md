# RefGate

A small GitHub-style Git hosting platform, built to learn how pushes and merges work underneath.

> **Status: planning.** Nothing is built yet. See [PLAN.md](PLAN.md) for the design and milestones.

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
