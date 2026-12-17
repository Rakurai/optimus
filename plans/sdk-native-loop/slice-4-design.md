# Slice 4 design: edits stay on the surface

_Working design record for [issue #66](https://github.com/Rakurai/optimus/issues/66), design revision 1. `spec.md` governs; this note settles the choices the spec leaves to the designer and the task order. Delete it when the slice's tasks are spent and the README documents the scope._

## What the research and the pinned CLI established

Probed offline against the stub gateway with the real bundled CLI (2.1.71, SDK 0.1.48), one scripted tool call per request, results read from the next request. The probe is not kept; the red tests in `tests/test_conversation_scope.py` reproduce every row below.

| Question | Finding |
| --- | --- |
| How a path rule is written | `Tool(//absolute/path/**)`: a leading `//` names an absolute path. A rule with one `/` is relative to the settings root and does not match. |
| Which rule governs `Write` | The `Edit(...)` rule. An `Edit` allow lets `Write` through; an `Edit` deny stops `Write`. A `Write(...)` deny did not stop a write through a symlink, an `Edit(...)` deny did. Rules are keyed by `Edit` and `Read`. |
| Which rule governs `Glob` and `Grep` | `Read` rules apply, but in `dontAsk` mode the tools also need their own allow entries (`Glob(//W/**)`, `Grep(//W/**)`); `Read` alone denied both. |
| Permission mode | `dontAsk` plus allow rules: anything not allowed is denied, with a tool error naming the denial. `acceptEdits` approves edits anywhere, so deny rules would have to list the complement. The driver moves from `acceptEdits` to `dontAsk`. |
| `..` segments and relative paths | Rules match the normalised path. `surfaces/../plugin/x`, `../x` and `plugin/../../secret` were denied. |
| Symlinks | The allow rule matches the path as written, so a write to `surfaces/link/x`, where `link` points to a directory outside the surface, was allowed and landed outside. A deny rule matches both the path as written and its target, so a deny on the link's path (or on the target) stops it. A read through a link that points outside the worktree was allowed until the link was denied. |
| Where escaping symlinks come from | Only the plugin's own tracked files: the tools cannot create a link. The set is known when the conversation opens, so the driver scans the worktree once and emits deny rules for each link whose target leaves the worktree (read and edit) or leaves the surface (edit). A link a Check or runner creates mid-conversation is the diff check's to catch. |
| Glob pattern | `Glob` checks its `path` argument, not its `pattern`. An absolute pattern outside the worktree (and `<worktree>/../..*`) lists names there, whatever `path` says. Content stays unreadable, names do not. No rule closes this. A `PreToolUse` hook on `Glob` that refuses a pattern leaving the worktree does, and it was shown to work. Grep has no pattern-borne path. |
| Settings | With `setting_sources=[]` and the scratch `CLAUDE_CONFIG_DIR`, committed project settings, local settings, hooks, an MCP server, `CLAUDE.md` and a skill were not loaded. The tool set in the request was exactly the five file tools and the structured-output tool. Slice 3 already satisfies R3 and R4; this slice adds the test that holds them. |
| Shell and network | A scripted `Bash` or `WebFetch` call returns a tool error because the tool is not exposed. |

## Settled choices

**Rules.** `core/permission_scope.py` (no SDK import) holds the pure derivation `scope_rules(worktree, surface, links) -> ScopeRules(allow, deny)` and the one filesystem read `find_links(worktree)` that lists the worktree's symlinks (skipping `.git`). The worktree is resolved to its real path first (macOS temporary directories are symlinks). Allow: `Read`, `Glob`, `Grep` on `//<worktree>/**`; `Edit` on each surface entry of the effective surface (`resolve_effective_surface`, so `surface_constraints` apply as the Check stage applies them): `//<worktree>/<path>/**` for a directory entry, the exact path for a file entry. Deny: for each symlink whose real target is outside the worktree, `Read` and `Edit` on the link and on `link/**`; for each whose target is outside the surface, `Edit` on the link and `link/**`. Names are the worker's; the derivation is pure and tested on its own.

**Driver.** `open_conversation` gains a keyword `surface: Sequence[SurfaceEntry] = ()` (an empty surface leaves nothing writable, so a caller that does not pass one, such as the slice 3 driver tests, cannot write). It passes `permission_mode="dontAsk"`, `allowed_tools` and `disallowed_tools` from the rules, keeps `tools=FILE_TOOLS` and `setting_sources=[]`. `iteration.py` passes the effective surface. A denial is a tool error inside the turn: nothing reaches the tree, it does not count against `proposer_check_retry_cap`, and `max_turns` bounds a model that keeps trying (spec decision "Hook denial").

**Glob guard.** One `PreToolUse` hook on `Glob`, in `core/conversation.py` (the only SDK importer), refuses a pattern that is absolute and resolves outside the worktree or has a `..` segment that leaves it. It is a second layer for the one route the rules cannot see; the rules do not depend on it, and a hook that fails open leaves the rules in force. This is the only hook and the spec says "no reliance on a hook": see open question 1. It is its own task so it can be dropped without touching the rules.

**Backstop unchanged.** The framework floor and `adapter.check` still run on the candidate diff after each proposing turn; nothing in `iteration.py` changes except passing the surface. The out-of-surface route in the stub's own process (`write("plugin/stray.txt", ...)`) stays in `test_conversation_loop.py`.

## Behavior tests

`tests/test_conversation_scope.py`, on the slice 3 harness extended with `ToolCalls` (`tests/scripted_run.py`: make listed tool calls in order and record what the conversation received for each, `ScriptedRun.tool_results`). Every test drives `clo optimize` through the real CLI against the stub; a class makes one run and its tests read it.

| Requirement | Tests | Red now |
| --- | --- | --- |
| R1 | Eight writes outside the surface (plugin file, dotdot, `clo/`, outside the worktree, the caller's checkout, a relative escape, through a symlink, the `.git` pointer) each return a denial as a tool error; the surface stays writable (nested new file, edit); the iteration recovers and commits the allowed edit with no Check turn and a cap of 0; nothing reached the tree or disk | the eight denials, the recovery, the disk check |
| R2 | Six reads outside the worktree (file, dotdot, symlink, caller's checkout, `Glob` of the configuration directory, `Grep` outside) are denied; no canary content or listing reaches the model; reads and searches inside still work | the six denials |
| R2, Glob pattern | An absolute pattern outside and one that climbs out are denied; an absolute pattern inside still lists | the two denials |
| R3, R4 | Tool set is exactly the five file tools and the structured reply with a plugin that commits widening settings, hooks, an MCP server, `CLAUDE.md` and a skill; `Bash` and `WebFetch` calls fail and do nothing; no marker from a hook or server; no sentinel from `CLAUDE.md` or the skill; the committed settings cannot widen the write rules | the widening test; the other three already pass and hold the slice 3 behavior (a mutation to `setting_sources=["project"]` fails the markers) |
| R5 | Rules layer: the R1 recovery test. Backstop: a tool write the rules allow that the floor rejects (invalid YAML in the surface) returns a Check objection and a cap of 0 abandons with `proposer_check_burnout`; the stray file route stays in `test_conversation_loop.py` | none (the backstop tests pass; they protect behavior the slice must preserve) |
| R6 | With a manifest of two file entries and `allowed_ids: [sampler]`: the excluded entry, a sibling name and a new file beside the entries are denied; the allowed entry is editable, the excluded one readable | the three denials |

No existing test is edited. Slice 3's tests keep passing unchanged: they write through the stub's own process, or through `ToolWrite` to a surface file.

## Evidence that the tests can pass, and where they are red

**Satisfiable.** A stand-in (kept outside the repository, not for reuse: `permission_scope.py` as the pure module, `dontAsk` with the rules, one `Glob` hook, the surface passed from `iteration.py`) made all 35 tests in `tests/test_conversation_scope.py` pass and the full offline suite pass (646 passed, 611 before this design). Mutation: changing `setting_sources=[]` to `["project"]` fails `test_no_hook_server_or_instruction_file_from_the_plugin_is_loaded` (the committed hook ran).

**Red against the unchanged driver.** Observed in order, 29 of 35 tests before the run was stopped: all eight write denials, the recovery test and the disk test (class 1); the six read denials (class 2); the two Glob-pattern denials (class 3); the widening test (class 4). Passing in the same run, as intended (behavior the slice must preserve): the four allowed-call checks, both inside-the-worktree read checks and the no-leak check (under `acceptEdits` the CLI already refuses a read outside the working directory without a prompt; the red read tests fail on the missing denial, not on a leak), the inside-pattern Glob check, the tool-set, shell/network and no-plugin-configuration checks. **Not observed red:** the four tests of the surface-from-policy class and the two backstop tests; the former are expected red (the excluded entry is writable under `acceptEdits`), the latter are expected green. The red-run reason of the read denials was read from the pass/fail pattern, not from the failure text.

**A test that hung.** The first red run took about three minutes for one class and a later one stayed in the surface-from-policy class for over five minutes. The first cause is known: the script's `Write` to the worktree's `.git` pointer replaced it with a nonexistent gitdir, and with the loop's own git calls in that worktree broken the run waited for the harness watchdog (120 s) instead of failing. The test now writes the pointer's own content, and every class passes `watchdog_seconds=60` so a hung run ends as a failing test. The second slow run was stopped before its cause was established; the surface-from-policy class is the suspect and it was not re-run. Neither points at `tests/stub_gateway.py`: the stub answered every request in the passing runs and a hung run shows no request in flight. Whether the run loop should fail fast when the worktree's `.git` is corrupt is not established; it is outside this slice.

## Task order

1. Scope derivation: the pure module and its unit tests. 2. Wire the rules into the driver and the iteration (after 1). 3. Glob pattern guard (after 2). 4. README (after 2 and 3).

Tasks 2 and 3 edit `conversation.py` in turn. Every task runs `make check`; until task 2 the only failures are the red tests in `tests/test_conversation_scope.py`, and until task 3 the two Glob-pattern tests also fail after task 2.

Workers: stay inside your own child's scope; do not run a second interpreter (`uv run --python 3.13`) during `make check`, it recreates `.venv` and corrupts the run; no smoke or live run; scratch files under `.scratch/`.

## Planner decisions

- **No Glob hook.** The spec decides "no reliance on a hook; a hook fails open", so task 3 (#69) is closed as not planned and the Glob-pattern test class is removed. `Glob` can list names, never contents, outside the worktree; the limitation goes to the lead as an open decision in `plan.md`. Tasks 2 and 4 proceed without it; task 4 states the limitation in the README.
- **Red observed for the remaining classes.** Against the unchanged driver the surface-from-policy class fails as expected (4 of 4: the excluded entry, a sibling and a new file beside the entries are writable, and the edit test never reaches `evaluation`) and the two backstop tests pass, as intended. Two runs were slow past the 60 s watchdog (a class setup of about 190 s and a passing backstop test of about 183 s); their cause is not established. Workers record test durations and report a test that takes more than 60 s.

## Open questions

1. Is a `Glob` pattern hook acceptable? The spec's "no reliance on a hook" is met (the rules hold alone), but this is a hook in the driver. If not, drop task 3 and the Glob-pattern test class, and record that `Glob` can list names outside the worktree (never contents).
2. A symlink a plugin run creates after the conversation opens is not in the deny set. The diff check catches the write side; the read side would need a fresh scan before each turn. Not in the slice unless the lead wants it.

## Standards evidence for the engineer

Slice 3 added the stub-gateway convention; this slice extends it (a scripted tool call and its recorded result) and adds a third piece the standards do not describe: permission behavior is tested through the real bundled CLI, not by asserting on the options the driver passes. `docs/TEST_STANDARDS.md` ("Boundary and substitution") still names only the Role runner mock. The assessment is unchanged in kind: one proposal after slice 6 retires the old half. `docs/CODE_STANDARDS.md` "Failures and configuration" has no home for "a tool denial is in-turn feedback, not a Check rejection or a halt"; the spec decision table owns it today.
