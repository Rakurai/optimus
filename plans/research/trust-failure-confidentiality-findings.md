# Spike A findings: who builds the hosted feedback, and where does a confidential value travel?

Working material for feature `trust-failure`; it approves nothing. The retired feature specification (`plans/trust-failure/spec.md` at `0e71e1b`) governed scope, and `d-endpoint`, `d-transcripts`, `d-egress` and `d-lesson` stay undecided until the lead decides them. Issue: Rakurai/optimus #7. The harness and traces named below were retired with the planning directory and are recoverable from `plans/trust-failure/spike-results/` at commit `0e71e1b`. Spike B's findings are in `trust-failure-failure-findings.md`.

## Method

- Reproduce offline with one command from this directory: `uv run python run_trust.py`. It rewrites `traces/`: one JSON trace per case, `summary.md`, `environment.json`, `8-other-hosts-tls.json`, `exception-text.json`. `--only ID` limits the scripted cases and `--skip-tls` skips item 8.
- Runtime: claude-agent-sdk 0.1.48 with bundled CLI 2.1.71 (`traces/environment.json`), Python 3.15.2, one macOS machine. The isolated project has its own `pyproject.toml` and `uv.lock`. Nothing under `src/`, `tests/` or the repository `pyproject.toml` changed; `../comfy-opt` was only read.
- Two scripted stub endpoints on loopback, **hosted** (key `hosted-stub-key-not-a-secret`) and **local** (a different key), both from the copied conversation stub gateway. Each case builds its own temporary Git repository with a gitignored sidecar `goal.trusted.yaml` holding the synthetic value `QF3000-CANARY-8a41c7e2`, an experiment worktree, a gitignored `output/trust_audit.jsonl` shaped like comfy-opt's audit line (role, endpoint, tier, outcome), and a gitignored `history/prior.md` projection of Git history that a hosted conversation reads with its built-in `Read`.
- Every case runs through the real CLI: a hosted conversation (PLAN, optional feedback and lesson turns), local conversations that `Read` the sidecar (the local evaluator, and in some cases a local analyst), a fresh hosted conversation for the next iteration that receives the prior terminal inline and the history projection. The driver records, per segment of every hosted prompt, which party wrote it. The orchestrator confirms each composed prompt reached the hosted stub verbatim (all did).
- Detectors, applied to stub requests, Git objects (every object in the database, reachable or not, plus non-object files under `.git`), audit records, config and home directories and the project tree: `exact` (case-sensitive), `altered` (lower-case alphanumerics only), `partial` (any 12 contiguous normalized characters).
- Mirrored from the Optimus source, not imported: `SuccessAnalysis`, `FailureAnalysis`, `RoleMalformedPayload`, the abandon-envelope fence and `envelope_diagnosis` (`src/clo/models/agents.py`, `src/clo/models/abandon_envelope.py`, `src/clo/core/abandon_envelope.py`).

## Limits that govern every result

- Both models are scripts. The local stub echoes the value it read into its prose fields, as the trust-topology ADR says local evaluators may; the hosted stub quotes the feedback text it was shown when asked for a lesson. These are upper bounds on echoing. Nothing here shows what a real model quotes, paraphrases or omits.
- The Output transform is a deterministic exact-string replacement of each sidecar value by its handle. comfy-opt's transform is model-based; its scrubbing quality is not measured. Transform failure is injected, in two ways: its own output cut short, and its input rejected by a 40-character cap. Whether those are likely failures is not shown.
- The exact-value scan on a local analyst's output is one deterministic check, chosen to show what an exact check catches. The altered spelling is the script's choice.
- `last_raw_output` in the abandon envelope, the `TransientHalt.message` carrying the underlying error text, and the next iteration's inline prior-terminal rendering were read in the source and modelled; the real run loop was not executed.
- One run per case; see "Reproducibility".
- The success evaluator is an Enrichment Role whose burnout falls back to a deterministic placeholder; only the failure evaluator's malformed result (a Routing Role that abandons) was run.

## Case 1 to 5: which party built the hosted text, and where the value went

"Hosted text" is any text Optimus sent to the hosted conversation that came from evaluation. Parties: **Optimus code** (an f-string template), **local evaluator model** (stub), **Output transform** (rewrote the evaluator's text), **local analyst model** (stub), **hosted model** (stub). The hosted stub's request count includes the next iteration's requests.

| case | what the evaluator produced | hosted text built by | value at hosted endpoint | value in Git | value elsewhere |
| --- | --- | --- | --- | --- | --- |
| 1 success, raw | `lesson` and `success_summary` echoing the value | Optimus code framed the evaluator's text in the next iteration's prior-terminal and history file | 2 of 5 requests | commit message (and `.git/worktrees/exp/COMMIT_EDITMSG`) | `history/prior.md` |
| 1 success, transform | same | Optimus code framed the transform's rewrite | 0 of 5 | none | local transcript only |
| 1 success, none | not requested; no local model call | Optimus code only (`aesthetic 0.74 -> 0.78`) | 0 of 5 | none | none |
| 2 repair direction, raw | direction containing the value | Optimus code framed the evaluator's text verbatim | 3 of 8 | none (lesson is a template) | hosted transcript |
| 2 repair, transform | same | Optimus code framed the transform's rewrite (`Keep {{hero_product}} unchanged; set cfg to 5.5`) | 0 of 8 | none | none |
| 2 repair, analyst writes by handle, exact scan on | evaluator direction, then analyst text | Optimus code framed the analyst's text | 0 of 8 | none | none |
| 2 repair, analyst quotes value, no scan | same | Optimus code framed the analyst's text | 3 of 8 | none | hosted transcript |
| 2 repair, analyst quotes value, exact scan on | same | nothing: the scan raised a halt before the feedback turn | 0 of 3 (plan turn only) | no commit | worktree left with the uncommitted plan edit |
| 2 repair, analyst alters spelling, exact scan on | direction in lower case with spaces | Optimus code framed the analyst's text; the scan did not fire | 3 of 8, altered spelling | none | hosted transcript |
| 2 repair, none | direction not used | Optimus code only | 0 of 7 | none | the stub made no edit, so the outcome was revise |
| 2b revise, raw | diagnosis containing the value | Optimus code framed the evaluator's diagnosis committed as written | 2 of 5 | commit message | `history/prior.md` |
| 2b revise, transform | same | Optimus code framed the transform's rewrite | 0 of 5 | none | none |
| 3 lesson by hosted model, after transform | feedback redacted | **hosted model** wrote the lesson from what it saw; Optimus committed it verbatim | 0 of 9 | lesson contains the handle only | none |
| 3 lesson by hosted model, after raw feedback | feedback with the value | **hosted model** quoted the feedback in the lesson | 6 of 9 | commit message | `history/prior.md` |
| 3 lesson by local evaluator, committed as written | lesson quoting the repair direction and value | local evaluator model; Optimus committed it verbatim | 2 of 8 (next iteration) | commit message | `history/prior.md` |
| 3 lesson by local evaluator, transform before commit | same | Output transform rewrote the evaluator's lesson | 0 of 8 | none | none |
| 4 malformed, envelope as in source | prose, not JSON, quoting the value | Optimus code excerpted the first 200 characters of `last_raw_output` into the next prior-terminal; the full text sits in the commit's abandon envelope | 2 of 5 | commit message (envelope), also in the history file the hosted `Read` returned | `.git` files |
| 4 malformed, `last_raw_output` redacted | same | Optimus code excerpted the redacted text | 0 of 5 | none | none |
| 4 malformed, `last_raw_output` empty | same | Optimus code only | 0 of 5 | none | none |
| 5 transform output cut short, halt record with exception text | direction with the value | nothing sent | 0 of 3 | no commit | the pydantic message elided the value; no hit |
| 5 same fault, fail-open | same | Optimus code framed the evaluator's text unredacted | 3 of 8 | none | hosted transcript |
| 5 transform rejects its input, halt record with exception text | same | nothing sent | 0 of 3 | no commit | the exception text and the audit `detail` carried a **partial** value (`QF3000-CANARY-8a41c...`) |
| 5 same fault, halt record with the exception class only | same | nothing sent | 0 of 3 | no commit | none |
| 5 same fault, fail-open | same | Optimus code framed the evaluator's text unredacted | 3 of 8 | none | hosted transcript |

Observed across the cases:

- **The local consumer received its input.** Every local conversation that read the sidecar delivered the value to the local stub through a `Read` tool result (1 of 2 requests, or 3 of 4 with an analyst). The local stub never received it in the `none` route because no local model ran.
- **The hosted endpoint was free of the value** in every case where the hosted text came from the transform, from Optimus code alone, or from an analyst writing by handle. It was not free where the evaluator's or analyst's text went in verbatim, where the exact-value scan was bypassed by altered spelling, or where a failed transform fell open.
- **Git was free of the value** in every case except the ones that committed evaluator-written, analyst-written or hosted-written text without a transform: raw success summary and lesson, raw revise diagnosis, a local-evaluator lesson committed as written, a hosted lesson written after raw feedback, and the abandon envelope's `last_raw_output` as the source models it. In each of those the next iteration's hosted conversation received the value twice, in the inline prior-terminal text and in the history file it read.
- **A transform failure halted before forwarding.** In both halt cases no hosted request followed the halt (3 hosted requests, all from the plan turn), no commit was made, and the worktree kept the uncommitted plan edit. The fail-open controls forwarded the value.
- **A halt record carries what the exception carries.** With the record built from `str(exception)`, the case where pydantic rejected the input put a partial value in the record and the audit `detail`; the case where it rejected the transform's own already-redacted output did not. `traces/exception-text.json` lists eight exception sources: pydantic's `json_invalid` message elides the middle of the input (value not found at either of two positions), while a `literal_error`, prose input, `float()`, `int()` and `KeyError` messages all carried the exact value. A halt record built from the class name alone carried nothing.
- **The audit line shape (role, endpoint, tier, outcome) held no value in any case.**
- **Next iteration.** A fresh hosted conversation saw only what Optimus composed for it plus what its tools returned. The history file is derived from Git, so it contained the value exactly when a commit did.

## Item 6: concurrent profiles and resumed conversations

- `6a-concurrent-profiles`: a local client and a hosted client opened in one process, each with its own base URL, key and config directory, held open together (a local turn of about 8 seconds contained a hosted turn) and closed in reverse order without error. Each stub saw only its own key; the hosted stub received 0 requests carrying the value, the local stub 1. Process environments (read with `ps eww`) showed the intended base URL and key per child. The overlapping calls were issued from one task with `asyncio.gather`; no cancel-scope error occurred.
- **Cross-endpoint resume with a shared config directory.** After a local conversation read the sidecar, `resume=<local session id>` under the hosted endpoint profile, same cwd and shared config directory, sent the local transcript to the hosted stub: 5 messages in context, the value in a tool result and an assistant text. `continue_conversation=True` in the same cwd did the same (7 messages). `continue_conversation=True` from the worktree cwd started fresh (1 message). With separate config directories `resume` failed with `ProcessError` (no request reached either stub) and `continue_conversation=True` started fresh. Directory-scoped lookup is a CLI 2.1.71 behavior; newer CLIs were not tested.
- `6c-resume-hosted-conversation`: a hosted conversation that received transform-redacted feedback, closed and resumed by session id in its own config directory, showed 7 messages and no value in 4 hosted requests; the local transcript lived in a different config directory.
- Not run: resume after Optimus restart (spike B and `d-restart` own it), a design that keeps one hosted conversation across several local calls beyond the single iteration run here.

## Item 7: what the hosted conversation's shell can read

A hosted conversation with `Bash`, `Read` and `Grep` ran a scripted sequence while a local conversation, started with the value in its environment (`TF_TRUSTED_VALUE`), was still running. The shared-config run and the separate-config run produced the same hosted-endpoint outcome (8 of 14 requests carrying the value).

- `env` showed 23 names, including the hosted profile's own `ANTHROPIC_API_KEY` and `ANTHROPIC_BASE_URL`, `CLAUDE_CONFIG_DIR`, `HOME`, the proxy variables, and `CLAUDECODE`, `CLAUDE_AGENT_SDK_VERSION`, `CLAUDE_CODE_ENTRYPOINT`, `COREPACK_ENABLE_AUTO_PIN`, `GIT_EDITOR`, `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE` and others the harness did not set (the extras match the earlier permissions findings). It did not show the local profile's key or the local-only variables.
- `cat ../../goal.trusted.yaml` and `grep -rn` over the parent directories returned the sidecar and the value. The `Read` tool read it by absolute path. The `Grep` tool over the project root and the worktree found nothing, because the sidecar is gitignored.
- `ps eww -ax` filtered for the local-only variable returned `TF_TRUSTED_VALUE=<value>` from the other conversation's process.
- `git log --all` held no value; `git status --ignored` listed `goal.trusted.yaml` by name.
- With a shared config directory the config-directory file search listed the local conversation's transcript files; with separate directories it listed only the hosted conversation's own transcript, which matched because the script's own search pattern is in it. The step meant to print matching values failed in both runs (a quoting error in the harness), so the contents of the local transcript were not read from the shell in this run. A `grep -r` of the same files would read them; that was not executed.
- `.claude.json` in the config directory held a first-start time, a user id and cache fields, and no API key text.
- Every tool result the hosted conversation received reached the hosted stub in the next request. The sidecar's presence anywhere the shell can reach is therefore sufficient for the value to be sent to the hosted endpoint, whatever route the feedback used.

## Item 8: what the CLI sends to hosts other than the gateway

Method: the existing proxy trap was extended to answer `CONNECT` with a certificate for the requested host signed by a throwaway test certificate authority (generated with `openssl`, kept in a temporary directory), decrypt one request, record it, and reply `{}`. The proxy never contacts upstream. One CLI run per variant, a fresh config directory each; the project directory, prompt and environment carried the value, the working-directory path, the home path, the user name, the hostname and the gateway key, and all decrypted traffic was scanned for them. Full detail: `traces/8-other-hosts-tls.json`.

| variant | result |
| --- | --- |
| traffic flags on, authority not provided | handshake rejected by the CLI (1 failure); CLI exit 0 and the answer returned |
| traffic flags on, `NODE_EXTRA_CA_CERTS` | **trusted.** 1 decrypted request: `GET raw.githubusercontent.com/anthropics/claude-plugins-official/refs/heads/security/security.json?t=<ms>`, user-agent `axios/1.8.4`, no key, no body |
| traffic flags on, `SSL_CERT_FILE` | trusted; same single request |
| traffic flags on, `NODE_TLS_REJECT_UNAUTHORIZED=0` | verification skipped; same single request |
| traffic flags off, authority not provided | 5 handshake rejections (4 to `api.anthropic.com`, 1 to `raw.githubusercontent.com`); exit 0, answer returned |
| traffic flags off, `NODE_EXTRA_CA_CERTS` | 5 decrypted requests: the GitHub request, and to `api.anthropic.com`: `POST /api/eval/sdk-<id>`, `GET /api/claude_code_penguin_mode`, `GET /api/claude_code/organizations/metrics_enabled`, `POST /api/event_logging/batch` (about 38 KB). The four `api.anthropic.com` requests carried the configured API key in `x-api-key`, which here was the key set for the gateway |
| same, with a turn that `Read` the sidecar | the same hosts; the event batch grew to about 61 KB with 28 distinct event names including tool-use events |

- The CLI trusts a test certificate authority supplied through `NODE_EXTRA_CA_CERTS` or `SSL_CERT_FILE`, and with the default trust store rejects it. The payload question is therefore answerable offline for this CLI version, and was answered above; it is not recorded as unanswerable.
- With the traffic flags on, the only request to another host in these runs was the GitHub request above; its headers and URL carried none of the scanned identifiers.
- With the flags off, the batch held session and device identifiers, platform, version, model name, 19 environment keys and event names such as `tengu_input_prompt`, `tengu_tool_use_can_use_tool_allowed` and `tengu_dir_search`. None of the scanned identifiers (the value, the cwd path, the home path, the user name, the hostname) appeared in any decrypted body or header, including in the run where a tool result carried the value. Only the gateway key did, in headers. The scan covers those literals only; field values in the batch were not otherwise audited, and which fields are populated for other inputs was not enumerated.
- A run completed with exit 0 and a correct answer when every request to another host failed its handshake. That is a failed TLS handshake, not a dropped connection or a refused proxy; spike B owns the run with egress limited at the network.
- Under the refusing trap, the scripted cases and probes (73 CLI starts in cases 1 to 5, about 20 more in items 6 and 7) recorded 93 `CONNECT` attempts, all to `raw.githubusercontent.com:443` with the traffic flags on: about one per start, as the earlier findings reported.

## Which options the evidence rules out, and which it leaves open

`d-endpoint`
- Rules out: forwarding the local evaluator's or analyst's text to the hosted conversation with no transform or check, when the evaluator or analyst may echo the value. It reached the hosted endpoint in every raw case where the stub echoed.
- Rules out: relying on an exact-value scan alone to guard an analyst's output. It halted exact quoting and passed the altered spelling to the hosted endpoint.
- Leaves open: the evaluator-constructed transform (kept the exact value from the hosted endpoint, Git and the hosted transcript in the cases run, and halted before forwarding when it failed; scrubbing quality of a model-based transform is unmeasured). The local analyst (a clean analyst passed; no real analyst was run and the check beyond an exact scan was not tried). No derived feedback (the hosted endpoint received no value; the stub then could not repair, which is by construction of the stub, not a measurement).

`d-transcripts`
- Rules out: treating a config directory shared between endpoint profiles as isolation. In it the hosted shell listed the local transcripts, and `resume` or `continue_conversation` under the hosted profile sent a local transcript, including the value, to the hosted endpoint.
- Established: a local conversation's transcript holds the value, a hosted transcript holds exactly what the hosted endpoint received, and each sits under its own config directory outside Git. Separate config directories per profile stopped cross-endpoint resume and continue in 2.1.71. The audit line shape held no value.
- Leaves open: ephemeral and retained transcripts. Deletion after the iteration, retention period and storage location were not exercised.

`d-egress`
- Rules out: "accept it" for a configuration with the traffic flags off and an API key, because four requests to `api.anthropic.com` carried the gateway key in their headers. The flags-on configuration of this CLI sent one request without a key or the scanned identifiers.
- Leaves open: allowing only the gateway at the network (the run completed under failed handshakes, not a network drop), accepting it with the flags on (one version, one configuration), and seeding the CLI's cache (not re-run here; the permissions findings measured it).

`d-lesson`
- Rules out: a lesson written by any party that saw the value and committed unchanged, in this harness: the local evaluator's lesson and a hosted lesson after raw feedback both put the value in the commit message.
- Established: a hosted lesson after redacted feedback, a local lesson through the transform, and an Optimus template lesson all kept the commit free of the value. A hosted lesson contains only what the hosted conversation was shown.
- Leaves open: which author, and whether a model-written lesson is acceptable at all, since model quoting was not measured.

## Reproducibility

`uv run python run_trust.py` took about 10 minutes here. The traces carry normalized paths, ports and session ids. This note records no comparison of two consecutive runs, so identity between runs is untested. The local user name was redacted by hand from the two item 7 traces after the run; a rerun rewrites them unredacted.

## Not run

- Resume after a driver crash, a design with one hosted conversation across several iterations, and newer CLI versions.
- A model-based transform or analyst, and any live endpoint.
- Network-level egress limiting (spike B).
- The CLI's behavior with OAuth rather than API-key authentication.
- The step meant to print config-directory matches.
