# Slice 257 design: the plugin interface

Working document for issue #257 (design revision 1). The slice issue and `docs/PRD.md` govern. This file holds the writing decisions and the read-through checklist that stand in for code tests, because the slice changes documentation only. It is deleted with `plans/contract/` at feature completion.

## Where things go

| Item | Location |
|---|---|
| Python interface, tables, ownership and evidence shapes | `docs/plugin-contract.md` (extend in place) |
| Worked fixtures | `docs/fixtures/plugin/*.json`. Slice 2 adds `docs/fixtures/caller/`. |
| Fixture index | A table in `docs/plugin-contract.md` naming each fixture file and the PI it shows |

Fixtures are plain JSON documents, not JSON Schema and not code. They carry no version field. The Python lives only as fenced signatures in `docs/plugin-contract.md`; no module is added.

## Decisions for the writer

These settle shape choices the issue leaves to design. Each is within revision 1. Where one proves unworkable, the writer returns it as a question instead of changing PRD behavior.

| PI | Decision |
|---|---|
| PI1 | One class, `DomainPlugin`, with a method per capability in P1 and optional capabilities as methods whose presence declares them (the `bootstrap` convention in `docs/adapter-interface.md` carries over). All hooks are synchronous; Optimus calls each from a worker thread under the deadline in N1. The incremental-results capability takes a callback argument rather than being async. A table lists, per hook, the P1 capability, when Optimus calls it, inputs, return and required or optional. A second table gives the per-try call order. There is no import hook: one row says so, because the plugin's own import command serves callers. |
| PI2 | Optimus materializes the requested revision as a detached, read-only tree and passes it as the plugin's project directory (as an optimization's linked checkout is today). The request also carries the parsed rubric and the declared input files by name. A separate writable evidence directory is supplied per attempt. The plugin never receives the operator's checkout path. |
| PI3 | The execution request carries `first_sample_index` and `count`, so a continuing batch asks for samples that follow the earlier ones. It also carries earlier answers keyed by output content digest, question ID and measurement context, so a plugin can report that an identical output was already answered. The plugin reports a content digest and measurement context per output (capability "Reuse measurements"). Optimus, not the plugin, decides what combines (N3). |
| PI4 | A `run`-source question gains a `measurement` field naming one of the measurements the plugin declared. It is required when source is `run` and absent otherwise. Add it to the existing Question fields table. |
| PI5 | Failure facts carry a `responsibility` of `candidate` or `infrastructure` and a `kind` from a closed table that the writer defines, each row citing the F2 outcome it feeds. The plugin reports facts and a classification. Optimus decides retry, repair, abandon or halt (F1, F2). Failure to observe an answer is an unavailable observation with a reason, not a failure. |
| PI6 | Guidance is a hook that Optimus calls once per role per operation with the artifact and effective-configuration context, and may cache for that operation. It returns plain text per role. No role or persona framing. Roles are the R1 responsibilities. |
| PI7 | One table lists each setting with owner `Optimus` or `Plugin`. Optimus owns the default sample count, try, Check, repair, model-turn and time limits, and deadlines (C1, N1). The plugin owns domain configuration declared through its schema contribution. Where the PRD is silent for an item the issue names (analyst endpoint, frozen inputs), the writer stops and returns the question; it does not choose. |
| PI8 | An evidence reference holds a path relative to the attempt's evidence directory using forward slashes, the media type, and a digest written `<algorithm>:<hex>`. A reference never holds an absolute path or a segment that escapes the root, and the reader states these four outcomes distinctly: missing, unreadable, unsupported, mismatched (G2). |
| PI9 | A plugin declares row kinds: ID, human label, answer type, source, subject scope, `measurement` where source is `run`, parameters, bounds, allowed values and units. Observation shapes extend the existing Observation fields table with the output record fields: output ID, sample ID, `media_type`, evidence reference, content digest. Which form a row takes in the caller's schema belongs to slice 2. |
| PI10 | Fixture files, one per shape: `row-kinds.json`, `run-question.json`, `execution-request.json`, `execution-result.json`, `observations.json`, `evidence-reference.json`, `failure-candidate.json`, `failure-infrastructure.json`. Include one non-image row kind (N4). |

## Read-through checklist

A reviewer answers each item by reading. A failed item is a defect or a recorded deliberate omission with its reason.

### Coverage

- [ ] PI1: every P1 capability row maps to a named hook row; call-order table exists; the sync decision and its reason are stated; the sentence saying the contract prescribes no programming interface is removed or replaced.
- [ ] PI2: one table row states how tree, inputs and rubric arrive; the operator's checkout is excluded; O4 is cited.
- [ ] PI3: continuation index and earlier answers are fields of the request; C4 and N3 are cited.
- [ ] PI4: `measurement` appears in the Question fields table with its presence rule; M1 is cited.
- [ ] PI5: the responsibility values and the kind table exist; each kind cites the F2 row it feeds.
- [ ] PI6: the guidance hook, its roles, its call cadence and its text-only shape are stated; R1 and R2 are cited.
- [ ] PI7: the ownership table is complete for the items G6 names; no unsupported item is decided; the default sample count is Optimus's (C1).
- [ ] PI8: path root, separator, digest spelling, media type and the four reader outcomes are stated; G2 and C2 are cited.
- [ ] PI9: row kind and output record tables exist and include `media_type`.
- [ ] PI10: all eight fixture files exist and each is indexed in `docs/plugin-contract.md`.
- [ ] Each of G1 to G8 is answered in the contract or recorded there as deliberately left to implementation with its reason.

### Discipline

- [ ] Every PRD ID cited exists in `docs/PRD.md` and is relevant to the row that cites it.
- [ ] No sentence restates a PRD behavior. Each row gives shape or spelling plus an ID.
- [ ] The new content is table-driven. Prose is limited to one-line scope statements and reasons that prevent misreading.
- [ ] No version field, negotiation, handshake or compatibility table appears in the document or any fixture. A search for `version`, `compat` and `negotiat` returns only unrelated words.
- [ ] Fixture JSON parses and no fixture uses a field the document does not declare. Fixtures never show an absolute path.
- [ ] Python blocks parse (`ast.parse`) and use only names the tables define.
- [ ] `docs/PRD.md` is unchanged. A conflict found is returned to the engineer, not edited.
- [ ] `make check-fast` passes. No tests are run.
