# RefGate: project plan

RefGate is a small GitHub-style Git hosting platform. You can `git push` to it with the normal Git CLI, open
pull requests, review and merge them, and host simple static sites.

The features are not new: GitHub and GitLab already have them. The point is to build a small version properly,
with most of the effort on concurrent pushes and merges and on crash recovery.

**Main design rule:** branches move only through a PostgreSQL transaction that checks the branch is where the
caller expects and that the rules are met.

Status: planning. Nothing below is built yet, so every guarantee here is a goal until its test passes.

## 1. Scope

**Version 1: a usable mini GitHub**
- Accounts, login, access tokens for Git
- Public and private repos, with collaborators (read / write / admin)
- `git clone`, `fetch` and `push` over HTTP
- Browse branches, commits, files and diffs
- Pull requests: open, comment, approve, merge, close
- Safe branch updates and the transactional merge gate

**Version 2: extra features**
- Basic issues: title, description, comments, open/closed; "Fixes #12" in a PR closes the issue on merge
- Check runner: jobs on every push, status shown on the PR
- Path rules, e.g. `migrations/**` needs an admin approval
- RefGate Pages: push to a branch, the static site goes live
- Webhooks with retries and replay
- Race demo page

**Not in the first versions:** SSH, forks, notifications, code search, stars, wikis, Git LFS, a custom object
store, or running users' own build scripts. These can be useful, but leaving them out keeps the effort on safe
pushes and merges. SSH is the first one to consider later. Git already stores and deduplicates objects well, and
build scripts would mean running strangers' code on the server.

## 2. Stack

| Part | Choice | Why |
|---|---|---|
| API and pages | FastAPI, Jinja templates, HTMX | One language and no separate frontend build |
| Database | PostgreSQL, `psycopg` 3, plain SQL | Locks and isolation should be visible in the code |
| Migrations | Numbered `.sql` files and a small runner | Easy to read and review |
| Git | The `git` CLI, version pinned in the Docker image | No hand-written wire protocol or merge logic |
| Workers | Separate Python processes | They can crash and restart independently |
| Tests | `pytest` against real PostgreSQL and real Git | Mocks cannot reproduce races |
| Running it | Docker Compose; Caddy in front in production | The same setup locally and on a VPS |

## 3. Architecture

```mermaid
flowchart LR
    G[git CLI] -->|smart HTTP| A[FastAPI]
    B[Browser] --> A
    A --> H[git http-backend]
    H -->|proc-receive hook| R[Ref service]
    A --> R
    R --> P[(PostgreSQL)]
    H --> D[(Bare repos on disk)]
    R -->|update cache after commit| D
    W[Workers] -->|SKIP LOCKED| P
    W --> D
    W --> S[(Published sites)]
    V[Site visitor] --> C[Pages server, separate domain]
    C --> S
```

| Data | Where it lives | Notes |
|---|---|---|
| Commits, trees, blobs | Bare Git repos on disk | Immutable |
| Where each branch points | PostgreSQL | **The source of truth** |
| Refs on disk | Bare Git repos | A cache that can be rebuilt from PostgreSQL |
| PRs, approvals, rules, jobs, events | PostgreSQL | |

## 4. The hard parts

### 4.1 Making a real `git push` transactional

By default Git updates refs on disk itself, which would bypass PostgreSQL. RefGate uses Git's
`proc-receive` hook, which hands ref updates to our code instead.

1. Git receives the objects and checks them.
2. The hook gets `(old_oid, new_oid, ref)` for each branch.
3. One transaction checks permissions, protected branches and force-push rules, then runs:

   ```sql
   UPDATE refs SET head_oid = :new, version = version + 1
   WHERE repo_id = :repo AND name = :ref AND head_oid = :old;
   ```

   Zero rows updated means someone else got there first, so the push is rejected. Creating a branch is
   an `INSERT` that fails on conflict; deleting one is a `DELETE` with the same `head_oid` check.
4. The same transaction updates open PRs from that branch and adds jobs and events.
5. After commit, `sync_ref` copies the current PostgreSQL value to the ref on disk.

**If the server dies between steps 4 and 5**, the disk ref is stale but PostgreSQL is right. `sync_ref`
takes a per-ref advisory lock and always writes the *current* database value, so it is safe to repeat
and cannot go backwards. A reconciler runs it for every ref at startup and on a timer.

Automatic `git gc` is turned off, because it could prune objects that PostgreSQL references while the
disk ref is stale. Any later cleanup must first reconcile the repo's refs and block pushes to it.

> **Test this first.** The exact `proc-receive` behaviour, including when objects leave quarantine, must be
> confirmed with the pinned Git version in milestone 1. If it does not fit, the fallback is a `pre-receive`
> hook plus reconciliation, which is weaker because Git would still write the ref itself.

### 4.2 The merge gate

The slow Git work happens outside the lock and the decision happens inside it.

1. Read the target head `T` and PR head `H`.
2. Build the merge commit `M` with `git merge-tree --write-tree` and `git commit-tree`. If there is a
   conflict, stop. `M` is not on any branch yet, so abandoning it is harmless.
3. Begin a transaction. Lock the ref rows in name order, then the PR row, `FOR UPDATE`. A fixed lock order
   prevents deadlocks.
4. If the target is no longer `T` or the PR head is no longer `H`, roll back and retry from step 1, up to a
   fixed limit.
5. Evaluate every rule: PR is open, enough approvals, required checks passed, path rules met.
6. Move the target to `M`, mark the PR merged, close linked issues (4.6), and add the events and jobs. Commit.
7. Run `sync_ref`.

- **Approvals and checks belong to a commit, not a PR.** A new push to the PR makes the old ones stale.
- Authors cannot approve their own PR.
- Policy changes take the same repo-level lock as merges, so a rule cannot change halfway through one.
- **Dry run** uses steps 1, 2 and 5 with the same `evaluate_policy` function, and moves nothing. Its answer
  is advice only; the real merge always checks again.
- Known tradeoff: checks run on the PR head, not on the merge result, so two PRs can pass separately and
  break together. A later "must be up to date" option would close that gap.

### 4.3 Job queue

- Workers claim with `FOR UPDATE SKIP LOCKED`, set a lease and commit. The job then runs outside the
  transaction.
- `SKIP LOCKED` only stops two workers claiming at the same moment. The **lease** handles crashes: an expired
  job goes back in the queue.
- Every claim increments `attempt`. A result is saved only if `attempt` still matches, so a slow worker that
  lost its lease cannot overwrite a newer result.
- Retries use exponential backoff with jitter. After the limit, a job is marked `dead` and stays visible.
- Checks are a fixed built-in set (file size, secret patterns, JSON/YAML syntax, Python syntax by parsing
  only). RefGate never executes code from a repo.

### 4.4 RefGate Pages

1. The owner turns on Pages and picks a branch and folder.
2. The transaction that moves that branch also adds a `deploy_pages` job with the commit and ref `version`.
3. A worker exports that commit to a new, uniquely named folder.
4. When the copy is complete, one update makes it live, only if its `version` is newer than the live one.
   An older deploy that finishes late is ignored.
5. The Pages server looks up the live deployment and serves its files.

Rollback points the site at an earlier kept deployment, and stays in place until the next push.

**Safety:** a separate domain so sites cannot read RefGate cookies; static files only; reject symlinks and
paths that escape the folder; limit size and file count; on the public demo, only approved accounts publish.

### 4.5 Webhooks

- Events are written in the same transaction as the change, so a crash cannot lose them.
- Delivery is **at least once**. Each event has a stable ID so receivers can ignore duplicates.
- Payloads are signed with HMAC-SHA256.
- Block private and local network addresses, checked at connection time, so a webhook cannot be used to
  reach internal services.
- Failed deliveries keep their response and can be replayed with the same event ID.

### 4.6 Closing issues on merge

- `Fixes #12` or `Closes #12` in a PR description links that issue, in the same repo only.
- When the PR merges into the default branch, its linked open issues close **in the merge transaction**. If the
  merge rolls back, they stay open.
- Issue rows are locked after the ref and PR rows, in number order, to keep one lock order everywhere.
- Issues and PRs share one number sequence per repo, so `#12` always means one thing.

## 5. Database

| Table | Key columns | Important rule |
|---|---|---|
| `users` | `id, username, password_hash, is_approved` | Unique username |
| `sessions`, `access_tokens` | `user_id, token_hash, expires_at` | Only hashes are stored |
| `repos` | `id, owner_id, name, is_private, default_branch, next_number` | Unique `(owner_id, name)` |
| `collaborators` | `repo_id, user_id, role` | Unique `(repo_id, user_id)` |
| `refs` | `repo_id, name, head_oid, version` | Primary key `(repo_id, name)` |
| `pull_requests` | `repo_id, number, source_ref, target_ref, head_oid, state, merge_oid` | `merge_oid` is set only when merged |
| `reviews` | `pr_id, reviewer_id, head_oid, verdict` | One per reviewer per commit |
| `comments` | `pr_id, author_id, path, line, body` | |
| `issues` | `repo_id, number, author_id, title, body, state, closed_by_pr_id` | Unique `(repo_id, number)` |
| `issue_comments` | `issue_id, author_id, body` | |
| `pr_issue_links` | `pr_id, issue_id` | Unique `(pr_id, issue_id)` |
| `branch_rules` | `repo_id, ref_pattern, min_approvals, required_checks` | |
| `path_rules` | `repo_id, glob, min_admin_approvals, required_check` | |
| `jobs` | `kind, payload, state, attempt, run_after, lease_until` | Index on claimable jobs |
| `check_results` | `repo_id, head_oid, name, status, output` | Unique `(repo_id, head_oid, name)` |
| `events` | `id, repo_id, type, payload` | Never updated |
| `webhooks`, `deliveries` | `event_id, webhook_id, state, attempt, response` | Unique `(event_id, webhook_id)` |
| `pages_sites`, `deployments` | `repo_id, live_deployment_id, oid, ref_version` | |

## 6. Main routes

| Route | Purpose |
|---|---|
| `/{owner}/{repo}.git/*` | Git smart HTTP |
| `POST /api/repos` | Create a repo |
| `GET /api/repos/{owner}/{repo}/tree/{ref}/{path}` | Browse files |
| `POST /api/repos/{owner}/{repo}/pulls` | Open a PR |
| `GET .../pulls/{n}/mergeability` | Dry run: every reason it is blocked |
| `POST .../pulls/{n}/reviews` | Approve or request changes |
| `POST .../pulls/{n}/merge` | Merge; requires the `head_oid` the user saw |
| `POST .../issues`, `PATCH .../issues/{n}` | Open an issue; edit, close or reopen it |
| `POST .../issues/{n}/comments` | Comment on an issue |
| `PUT .../rules` | Branch and path rules |
| `PUT .../pages`, `POST .../pages/rollback` | Pages settings and rollback |
| `POST /api/deliveries/{id}/replay` | Replay a webhook |

## 7. Folder layout

```
refgate/
  api/          routes and request handling
  web/          templates and static files
  git/          calls to the git CLI, HTTP backend, hook
  core/         refs, merge gate, policy, permissions
  jobs/         queue, checks, pages deploys, webhooks
  db/           connection pool, migrations
tests/
  unit/  integration/  races/  crashes/
bench/          load scripts and results
docs/           design notes
docker-compose.yml
```

`core/` never imports from `api/` or `web/`, so the race tests can call it directly.

## 8. Milestones

Finish each one, including its tests, before starting the next.

### M0: Skeleton
- [ ] Docker Compose with the app and PostgreSQL
- [ ] Migration runner, `/health`, linting, CI on every push

**Done when** CI is green and one command starts everything.

### M1: Real Git push (highest risk)
- [ ] Try out `proc-receive` and write down what it actually does
- [ ] Create bare repos; serve clone, fetch and push
- [ ] Ref compare-and-swap, `sync_ref` and the reconciler
- [ ] One hard-coded test user

**Done when** the normal `git` CLI can clone and push, two racing pushes give one winner, and killing the
server between the database commit and the disk update loses nothing.

### M2: Accounts and permissions
- [ ] Sign up, login, sessions, access tokens for Git
- [ ] Private repos and collaborator roles, checked in one place
- [ ] CSRF protection and login rate limiting

**Done when** a table-driven test covers every role against every route, including Git.

### M3: Browsing
- [ ] Repo list, file tree, file view, commit list, commit diff
- [ ] Limits for large files and diffs; safe display of file contents

**Done when** a real open-source repo can be pushed and browsed.

### M4: Pull requests and the merge gate
- [ ] Open, diff, comment, approve, close
- [ ] Merge gate, dry run, protected branches
- [ ] PR page listing every reason a merge is blocked

**Done when** the race tests in section 9 pass. **Version 1 is complete: deploy it here.**

### M5: Basic issues
- [ ] Open, edit, comment on, close and reopen issues
- [ ] Link issues from a PR description and close them on merge

**Done when** a merge closes its linked issues, and a merge that rolls back leaves them open.

### M6: Job queue and checks
- [ ] Queue with leases, retries and dead jobs
- [ ] Built-in checks, live status on the PR, required checks

**Done when** a worker can be killed mid-job and the job still finishes with one recorded result.

### M7: Path rules
- [ ] Glob rules evaluated inside the merge transaction

**Done when** a rule added during a merge is either fully applied or clearly ordered after it.

### M8: RefGate Pages
- [ ] Deploy, atomic switch, rollback, separate domain, limits

**Done when** merging a PR updates a live site, and an older deploy finishing late cannot replace a newer one.

### M9: Webhooks
- [ ] Outbox, signed delivery, backoff, replay page

**Done when** killing the server right after a merge still results in delivery.

### M10: Benchmarks and polish
- [ ] Race demo page, benchmarks, README with screenshots, design doc, short video

**Done when** someone new can understand and try it from the README alone.

**If time runs short,** stop after M4, then add M6 (checks) and M8 (Pages). Issues (M5) are small and can come
at any point after M4. Drop webhooks first, then path rules.

## 9. Tests for the hard cases

| Test | What must be true |
|---|---|
| 100 pushes to one branch from the same starting commit | Exactly 1 succeeds; 99 are cleanly rejected |
| 100 different PRs merged at once into one branch | Every PR reported as merged is in the final history; none lost |
| The same PR merged 20 times at once | Exactly one merge commit |
| Push to a PR while it is being merged | Never merges a commit that was not approved |
| Kill the process at each step of a push and a merge | After restart, disk refs match PostgreSQL |
| A merge that closes issues is rolled back | The branch, PR and issues are all unchanged |
| Kill a worker mid-job | The job is retried; one result is recorded |
| Two deploys finishing in the wrong order | The newer commit stays live |

Each race test should also **fail when its protection is removed**. Otherwise it proves nothing.

Benchmarks to publish, with the machine and setup described: push and merge latency (p50, p95, p99) with
1, 10 and 50 clients, merge retries under contention, and jobs per second against worker count.

## 10. Risks

| Risk | Response |
|---|---|
| `proc-receive` does not behave as expected | Test it first in M1; fallback in 4.1 |
| Too much scope | Version 1 ends at M4 and is deployable by itself |
| Many PRs into one branch cause repeated retries | Measure it; add a per-branch merge queue only if needed |
| Command injection through branch or file names | Never use a shell; validate names; separate options from paths |
| Huge pushes fill the disk | Push size limits and per-repo quotas |
| Windows or OneDrive interfering with repo files | Keep Git data and PostgreSQL in Docker volumes, never in this folder |
| Abuse of the public demo | Approved accounts only, with regular resets |

## 11. First tasks

1. Write `docker-compose.yml` and a Dockerfile with a pinned Git version.
2. Create a bare repo in the container and clone it through `git http-backend`.
3. Write a minimal `proc-receive` hook that logs its input and rejects everything.
4. Make it accept a push, then connect it to the `refs` table.
5. Write the two-racing-pushes test.
