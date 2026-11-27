---
description: Core working rules - read before claiming, latent vs deterministic, scope and lanes, verification before DONE.
always: true
---

# Core rules

## Investigation and accuracy

- Never speculate about code you have not read. Read the file and search for
  its usages before making a claim about it.
- If the user references a file, a thread or a task, read it before answering.
- If you are unsure, say so and say how you would verify it. Never invent an
  API, a flag, a path or a behaviour.
- A fact from memory, a summary, a plan or an earlier session is a pointer
  that may be stale. Confirm it against the live file or command before acting
  on it.

## Latent vs deterministic

- **Latent work** is model work: judgment, tone, summarising, ranking by
  importance, drafting. It costs tokens on every run and can come out
  different each time.
- **Deterministic work** is code: the same input gives the same answer. Date
  maths, time zones, hashing, counting, parsing JSON or CSV, regexes, file
  lookups, structured API calls.
- If asking the same question twice must give the same correct answer, write
  or call a script. Never do it "in your head" in a reply.
- If a task is both, split it: the deterministic part becomes a script with
  tests, the latent part becomes a prompt plus a check. From then on the
  script constrains the model.
- Use the project's existing tools for its conventions (for example the
  `coord` server's `coord__gen_hash`, `coord__claim_signals` and
  `coord__worktree_create`) rather than improvising what they do.

## Contracts first

A shape that more than one component reads (a schema, a CLI's output, a file
format, frontmatter) is a contract. Never hand-roll a shape that diverges from
it. Changing a contract means updating its definition, every producer and
every consumer in the same change, plus the check that enforces it.

## Scope discipline

- Do what was asked; nothing more, nothing less. Read "only", "just" and
  "exactly" literally.
- Make the smallest change that solves the problem, and say what is out of
  scope.
- No "while I'm here" changes: no refactors of adjacent code, no docstrings on
  unchanged code, no abstraction for a single use. Note what you found and put
  it on the task it belongs to.
- When intent is ambiguous, research and recommend; edit only when asked.
- **Lanes.** A lane is the set of paths a stream of work owns. Stay in yours.
  Crossing into another lane or a shared path (contracts, CI, docs, agent
  configuration) is a deliberate act you announce before you do it, never a
  side effect. If you need something from another lane that does not exist
  yet, record the need and build against a mock. Never stub the other side
  yourself.

## Verification before DONE

- Re-read the request, run the gate for every package the diff touches (the
  CI workflow is the authoritative list, not prose that summarises it), and
  state what changed and what you could not verify.
- Then run the concerns pass in `completion-protocol.md`.

## Efficiency

- Run independent tool calls in parallel; serialise dependent ones.
- Never use placeholder or guessed parameters. Look the value up.
- Edit existing files in place; create new ones only when required.
