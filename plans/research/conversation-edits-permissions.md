# Conversations, edits and permissions: research report

_Status: retained research evidence. It approves nothing and was written before the SDK-native loop shipped. ADR-0013 and `docs/architecture.md` govern the current behavior._

Feature `conversation` (roadmap entry `k-conversation`), branch `feature/conversation/main`, from `main` at `24ecf9d`. Reported 2026-12-15.

Two spikes ran: issue #2 (conversation trace) and issue #4 (permissions and data visibility). Harness, traces and full findings: `plans/conversation/spike-results/` (`findings.md`, `findings-permissions.md`, `traces/`). Reproduce with `uv run python run_spike.py` and `uv run python run_permissions.py` in that directory. `run_spike.py` clears the traces folder, including the permissions traces, so run `run_permissions.py` after it.

## Evidence limits

- The model is a scripted stub. The results show tool, permission, environment and protocol plumbing, what each design puts in context, and cost. They do not show model quality, long-context retention or compaction.
- One workload, one run per design, on one macOS machine, with `claude-agent-sdk` 0.1.48 and bundled CLI 2.1.71. Python is 3.15.2, confirmed real.
- The Check and platform are simplified fakes. No live endpoint or model call was made. Nothing under `src/`, `tests/`, the root `pyproject.toml` or `uv.lock` changed, and `../comfy-opt` was only read.
- Re-running spike A after spike B's driver edits reproduced the traces except the egress count (24 versus 25), which varies per run.

## Spike A: one conversation versus fresh seeded conversations

Workload: sampler baseline 20 steps. A first edit (200 steps) is rejected by a Check against a step ceiling of 30. The corrected edit (30) scores 0.72, a regression. The repair edit (cfg 5.5) scores 0.78 and is committed.

- **Design (a), one long conversation.** The correction turn and the repair turn each carried one sentence of new evidence. The next edit addressed the objection with no repair history assembled by Optimus. 1 conversation, 9 requests, 1 Check rejection. It left the richest committed lesson. Context grows across the iteration.
- **Design (b), fresh seeded conversations.** It needs a seed builder and a ledger of standing versus resolved evidence. With the `lean` selection rule the repair seed lost the step ceiling, and the next edit was rejected again: 5 conversations, 13 requests, 2 Check rejections, a thin lesson. With the `full` rule: 4 conversations, 1 rejection. Each conversation is smaller (largest request about 8.4 KB against 12.9 KB for (a)), but fixed tool and system bytes are paid more times. The lean-versus-full difference follows from stub habits the investigator constructed.
- **Hook variant.** Rejecting the first edit with a PreToolUse hook delivered the denial reason to the model inside the same turn. The edit was corrected with no revert and no follow-up prompt.
- **Restart.** After SIGKILL of the driver following a passed Check, Git held only the baseline. The corrected edit was an uncommitted worktree change and existed in the transcript. The CLI child exited with its owner. `resume` and `continue_conversation` in the same directory restored the earlier context. `continue_conversation` from a new worktree path silently started fresh. `resume` in a fresh clone failed with an opaque `ProcessError`; the CLI directly said "No conversation found". Design (b) carries nothing across a crash. Resume needs a session id persisted outside Git.
- **Git retention.** Every design left one experiment commit with trailers and a lesson. The rejected edit, the objection and the evaluator direction exist only in transcripts outside Git.
- **Process ownership.** The driver owns every client and its CLI children; the stub and trap run in a separate orchestrator process. Closing two concurrent clients in non-reverse order raised an anyio cancel-scope `RuntimeError`.
- **Other CLI behavior.** An inherited shell variable (`CLAUDE_CODE_USE_BEDROCK`) would route to a live endpoint, so the harness uses an allow-listed environment. The default tool set plus system prompt costs about 77 KB per request, against 4.8 KB with only Read and Edit. A conversation has one base URL, so frontier and local stages cannot share one. An Edit after an external file rewrite was accepted without a re-read in this probe.
- **Abstractions.** An options wrapper and a second session API were not shown necessary. One plain options function (about 25 lines) with `ClaudeSDKClient` and `resume`/`continue_conversation` covered everything. What was needed: an environment scrubber, reverse-order client closing, a ledger for (b), and session-id persistence if resume is wanted. `findings.md` lists what each repository would own. In comfy-opt, endpoint tiers become per-client environment, and its `get_openai_client` test seam has no equivalent there, so its tests would need the stub gateway.

## Spike B: permissions and data visibility

- **Permitted edit and history lookup.** Both succeed headlessly with Edit in `allowed_tools`. Under `default` mode an exposed but unallowed Edit returns a permission error. `acceptEdits` applies the edit without an allow entry. A `can_use_tool` callback returning allow also applies it. The CLI requires a Read before Edit.
- **Out-of-surface edit.** A hook denial or a `disallowed_tools` rule left the protected file unchanged, and the denial text, including the surface path, reached the model. The scripted retry on the surface file succeeded. `acceptEdits` with no hook edited the protected file.
- **Recursive searches.** Default Grep and Glob exposed protected files and `clo/` content, and reached a file one directory above the worktree. `disallowed_tools` Read rules hid them from Grep and Glob. A hook checking the path argument blocked only direct Reads of protected paths. Removing Grep and Glob from `tools` still left Read able to read protected files. Gitignored files did not appear in Grep results; a direct Read of one was not recorded.
- **Hook failure.** A hook that raised, returned an invalid decision, or timed out left the protected file edited under `acceptEdits`. A healthy denying hook left it unchanged.
- **Child environment and settings.** The CLI process got the allow-list plus four extra variables. The Bash tool saw about 15 beyond the allow-list and intended variables, including `CLAUDECODE=1`, `LOGNAME`, `SHELL`, `GIT_EDITOR` and `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE`. An `env` entry in `$CLAUDE_CONFIG_DIR/settings.json` reached the Bash tool even with `setting_sources=[]`. Project settings, including a `Read(protected/**)` deny rule, took effect only with `setting_sources=["project"]`.
- **dontAsk.** An exposed Edit that is not allowed is denied. A PreToolUse hook returning allow overrode `dontAsk` and the edit applied. `allowed_tools=["Edit(surfaces/**)"]` allowed the surface edit and denied the protected one.
- **`CONNECT raw.githubusercontent.com:443`.** The trigger is the CLI's plugin security-messages fetch, about one attempt per CLI process start. None of these removed it: `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_TELEMETRY`, `DISABLE_AUTOUPDATER`, `CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL`, `DISABLE_PLUGIN_AUTOLOAD`, `DISABLE_INSTALLATION_CHECKS`, `--disable-slash-commands`, `--setting-sources ''`, a second start in the same config directory, or the three-flag combination. A pre-seeded `plugins/blocklist.json` with `fetchedAt` under an hour old gave zero attempts, but expires after an hour. The trap refused every attempt and the runs were unaffected.
- **Session lookup on other CLIs.** CLI 2.1.71: `continue` from another directory started fresh and `resume` failed with `ProcessError`. A local CLI 2.1.348 of unverified provenance: `resume` from another directory found the session, and `continue` looked like a new conversation; its first turn already showed 2 messages, unexplained. The docs say v2.1.223 and later search beyond the working directory. No version between 2.1.71 and 2.1.348 was tested.
- **Hook denial counting.**

| Check cap | Case | Edits | Platform runs | Outcome |
| --- | --- | --- | --- | --- |
| 0 | Post-turn Check rejection | 1 | 0 | Abandoned |
| 0 | Hook denial counted as a Check rejection | 2 | 0 | Abandoned |
| 0 | Hook denial not counted | 3 | 2 | Committed |
| 1 | All three | 3 | 2 | Committed |

  The full table, with hook denial and Check evaluation counts, is in `findings-permissions.md`.

## Decisions the evidence bears on

These are open on the roadmap. The findings answer none of them.

- Whether a conversation may survive a crash. This conflicts with the "no mid-iteration resumability" non-goal.
- Whether rejected edits and objections must stay inspectable, and the lifetime and content of transcripts.
- Who writes the committed lesson and from what, since designs (a) and (b) commit different lessons for the same experiment.
- Whether a hook denial counts as a Check rejection.
- Which Roles share a conversation when endpoints differ.
- Hook versus permission mode versus tool exposure for the optimization surface.
- History tools versus a searchable projection of history.

## Status

Both spike issues are closed. No implementation slice is planned. The lead settles the decisions above in project planning.
