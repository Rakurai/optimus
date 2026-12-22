# Plan: publish the caller and plugin contracts

Story: [story.md](story.md). The feature published `docs/plugin-contract.md`, `docs/caller-contract.md` and worked fixtures in `docs/fixtures/`. It added no code.

## Route

| Slice | Outcome | State |
|---|---|---|
| 1. Plugin interface | A plugin author can write a plugin against a Python interface in `docs/plugin-contract.md` with fixtures. | Merged: issue #257, PR #260. The consuming plugin's agent approved at `051a45e`. |
| 2. Caller surface | A caller can build forms, submit requests, read history and follow progress from `docs/caller-contract.md` with fixtures. Carried the plugin-contract wording follow-ups. | Merged: issue #261, PR #267. The consumers' reviews were resolved in task #269. |
| Corrective | Findings of the whole-feature review. | Merged in task #270. |

## Decisions

- The two contract documents hold only shape and spelling, cite PRD IDs, never restate behavior, are table-driven and name no consumer. No versioning machinery appears anywhere.
- The plugin interface is Python signatures in the document. The plugin-interface implementation feature owns the real types.
- Conformance is proved by implementation features validating the fixtures against their generated schemas. No hand-written JSON Schema is kept.
- No import passthrough and no plugin hook for `clo start`. A caller uses the plugin's own import command, and the scaffold decision stays deferred (PRD open question Q2).
- Settings the PRD left open and the contract fixed: the analyst endpoint and domain configuration are plugin-owned, frozen files and directories are Optimus-owned, frozen regions inside an editable file are plugin-owned and enforced in `check`, and the N1 deadlines are Optimus-owned with plugin execution controls bounded by them.
- Left to implementation: cleanup of a leftover optimization worktree, a `last_run` entry on `status`, one spelling of `last_durable`, validation of an `--events` path, and groupings other than `all`.
- Deferred: installed models as schema choices waits for the schema export.
