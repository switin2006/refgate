# How Git's `proc-receive` hook behaves

RefGate relies on this hook to stop Git moving branches by itself. These are the results of an experiment with
**Git 2.47.3**, the version in the Docker image, using a hook that only answered "ok" or "no" and never touched
a ref. Repeat it before moving to another Git version.

Setup: a bare repo with `receive.procReceiveRefs = refs`, which sends every ref to the hook.

## What Git does

| Question | Result |
|---|---|
| Does Git move the ref after the hook says `ok`? | **No.** The client is told it worked, but the ref on disk is unchanged. Moving it is our job. |
| Can another process read the new objects while the hook runs? | **Yes.** They have already left quarantine. |
| What if the hook says `ng`? | The push is rejected and the client sees our reason. |
| What if the hook crashes, says nothing or is missing? | The push is rejected. It fails safe. |
| Can one push have some refs accepted and others rejected? | Yes, each ref gets its own answer. |
| Which old value does the hook get? | The one the client was shown, which comes from the refs on disk. |

## What Git leaves to us

| Not enforced by Git here | What RefGate does |
|---|---|
| `git push --atomic`: the hook is told about it, but Git accepted one ref while the other was rejected | Rolls back the whole transaction |
| `receive.denyNonFastForwards`: a force push went through with it on | Protected branches will need their own check (M4) |
| The `update` hook does not run | Nothing depends on it |

The experiment did not cover ref names, branches pointing at something other than a commit, or deleting the
default branch. RefGate checks all three itself, and tests cover them.

## Consequences

- **The refs on disk can be out of date.** A client shown an old value sends it as the expected one, and the
  compare-and-swap in PostgreSQL rejects the push. RefGate then updates the disk, so a second try works.
- **A push can be reported as failed after it was saved**, if the server dies between the commit and the answer.
  Any server has this problem. Pushing again is safe: RefGate sees the branch is already where the client wants
  it and answers `ok`.
- **Rejected pushes leave unused objects behind.** Automatic cleanup is off, because Git cannot see what
  PostgreSQL refers to. They take up space until there is a safe cleanup job.
