# Spike A findings: can one conversation carry a rejected edit to completion?

Working material for feature `conversation`; it approves nothing. The retired specification (`plans/conversation/spec.md` at merge commit `51e29d8`) governed scope, and `d-conversation` stays undecided until the lead decides it.

## Question and method

Can one conversation carry a rejected edit through correction, platform execution, local evaluation and repair without Optimus assembling a repair history?

The harness in this directory runs the real bundled Claude Code CLI through the Python SDK against a scripted stub gateway (a localhost server speaking the Anthropic Messages protocol, streaming) and a fake platform. Reproduce everything offline with one command from this directory: `uv run python run_spike.py`. It rewrites `traces/`; two consecutive runs produced byte-identical traces. `traces/summary.md` is the per-turn trace; `traces/*.json` hold the structured events and every recorded request.

- Pinned: `claude-agent-sdk==0.1.48`, bundled CLI `2.1.71`, recorded in `traces/environment.json`. The isolated project has its own `pyproject.toml` and `uv.lock`; nothing under `src/`, `tests/` or the repository `pyproject.toml` and lockfile changed, and `../comfy-opt` was only read.
- Workload: sampler surface `surfaces/sampler.yaml` (node 3, `steps: 20`, `cfg: 7.0`, baseline `aesthetic` 0.74) in a temporary Git repository with an experiment worktree. The first edit raises `steps` to 200 and is rejected by Optimus's Check against a platform step ceiling of 30. The corrected edit sets 30 and is evaluated at 0.72, a regression with an oversaturation direction ("set cfg to 5.5"). The repair edit is evaluated at 0.78 and the experiment is committed with a lesson.
- Designs, varying only the conversation choice: (a) one `ClaudeSDKClient` for the whole experiment, each turn adding only new evidence; (b) a fresh `ClaudeSDKClient` per turn, seeded from Optimus's ledger. Design (b) ran with two selection rules: `lean` (the latest unresolved Check objection and unresolved evaluator direction) and `full` (lean plus every earlier Check objection). A fourth run, `run-a-hook`, rejects the first edit with a `PreToolUse` hook inside the conversation instead of the post-turn Check.
- The Check, platform, evaluator, commit and worktree restore are deterministic Optimus-side code in a driver process. The orchestrator process hosts the stub and an egress trap and is a different process from the one that owns the client.

## Limitation that governs every result

The stub is a script, not a model. Its replies are a pure function of the request it receives: it acts on the step ceiling only if the objection text is in the request, and applies the evaluator's cfg direction only if that text is visible. The harness therefore shows what each design puts in front of the model, that the protocol, hooks, resume and process plumbing work with the real CLI, and what each design costs. It does not show that a real model would use the evidence, retain constraints better in a long context, or degrade as context grows. `k-gateway` owns model measurement. The stub's habits (raise `steps` to 200; also raise it to 40 on repair unless a ceiling is visible) are my construction and decide which design "fails"; they illustrate the dependency on carried evidence and are not a finding about models.

## Results

| scenario | conversations / CLI processes | turns | Check rejections | model requests | message bytes (sum over requests) | system+tools bytes (sum) | largest request |
| --- | --- | --- | --- | --- | --- | --- | --- |
| (a) run-a | 1 | 4 | 1 | 9 | 38,638 | 43,389 | 12,943 |
| (b) lean | 5 | 5 | 2 | 13 | 27,306 | 62,673 | 8,426 |
| (b) full | 4 | 4 | 1 | 10 | 20,163 | 48,210 | 8,355 |
| (a) with hook rejection | 1 | 3 | 0 (1 hook denial) | 8 | 30,156 | 38,568 | 11,937 |

All four runs committed the same tree change (`steps: 30`, `cfg: 5.5`), a single experiment commit on top of the baseline, and a clean primary checkout.

### Capability gained by each design

- **(a) one conversation.** The correction turn carried one sentence (the Check objection) because the rejected edit, the file reads and the objection were already in context. The repair turn carried one evaluator sentence, and the stub kept `steps` at 30 because the ceiling from turn 2 was still visible (9 requests, ceiling visible from request 4 onward). The committed lesson was the richest of the four: it recorded the cap, the rejected 200-step edit and the cfg fix, because the lesson turn could see all of them. Optimus assembled no repair history: the ledger was used only for the three one-sentence prompts. Cost: context grows (messages 790 bytes at the first request, 7,793 at the last) and the conversation holds every observation until it ends.
- **(b) fresh conversations.** Each conversation is small (largest request about 8.4 KB against 12.9 KB) and its content is exactly what Optimus chose to send, which makes the evidence that crossed each boundary inspectable. Optimus had to build the seed: the plan, the current tree diff, the rejected diff, the objection and the outstanding direction, in `seed_prompt` and a `Ledger` tracking what is resolved. Cost: one CLI process per turn, the fixed system and tool bytes paid once per request (62,673 against 43,389 bytes for lean versus (a)), and a selection rule that has to be right.

### Does the next edit address the objection?

- (a): yes in the repair turn. The ceiling was visible and the stub kept `steps` at 30. The Check passed first time after the repair.
- (b) lean: no. The repair conversation's seed carried the evaluator direction but not the already-resolved ceiling objection, so the stub raised `steps` to 40 and the Check rejected it a second time. The next seed carried the new objection, so the third edit passed, but the price was an extra Check round, conversation and CLI process (5 conversations against 4). The committed lesson lost the cap and the rejected edit.
- (b) full: yes, because the seed carried every earlier objection. This is a stronger statement about Optimus's selection rule than about conversations: a standing constraint (the ceiling) outlives the turn in which it was discovered, so the rule must say which evidence is standing.
- (a) with hook: the denial reason reached the model as a tool error inside the same turn ("steps 200 exceeds the platform step ceiling of 30"), and the next edit in that turn was 30. No second conversation, follow-up prompt or revert was needed because a denied edit never reached disk. The Check after the turn passed with no objection.

### Restart outcome

The driver was SIGKILLed after the corrected edit passed the Check, before the platform run (`traces/crash-*`). Git held only the baseline commit; the corrected edit existed only as an uncommitted modification in the worktree and in the conversation transcript.

- With (a), the bundled CLI child exited within 3 seconds of the driver dying (one process before, none after), so a crashed owner does not leave a running conversation.
- `resume=<session id>` in the same worktree path restored the 13 earlier messages including the objection and the rejected edit. `continue_conversation=True` in the same path did the same (15 messages, since the earlier resume probe had added a turn). Both need the transcript on the same machine; resume additionally needs the session id, which lives nowhere in Git, so Optimus would have to persist it somewhere to use `resume`.
- `continue_conversation=True` from a re-created worktree at a new path silently started a fresh conversation with 1 message: this CLI version scopes lookup to the working directory. The documentation states newer CLIs (2.1.223 and later) search beyond the current directory; that was not tested.
- `resume` of the session id in a fresh `git clone` with a new config directory failed: the SDK raised an opaque `ProcessError` ("Check stderr output for details") and the `stderr` callback received nothing; running the CLI directly printed `No conversation found with session ID`. A fresh checkout recovers nothing of the conversation.
- With (b) nothing carries over at all: the ledger is process memory, so a restart begins a new PLAN conversation with 1 message and no objection. Both designs lose the in-flight edit under today's rule that commits are the only state and worktrees are discarded on restart.

### Which process owns the client

The driver process owns every `ClaudeSDKClient` and therefore every CLI child (recorded per turn: one `claude` child for (a); a new child per turn for (b); two concurrent children in the two-endpoint probe). The orchestrator (stub, trap) is separate, so a driver crash does not take the gateway down. Closing clients in the wrong order fails: with two clients connected, disconnecting the first-connected first raised `RuntimeError: Attempted to exit a cancel scope that isn't the current tasks's current cancel scope`. Concurrent conversations must be nested and closed in reverse order within one task.

### What Git retains

After every design, Git held exactly the baseline and one experiment commit with trailers and the lesson text. It did not hold the rejected 200-step edit, the Check objection, the evaluator direction or the platform log, in any design; the first three exist only in the SDK transcripts under the config directory (the rejected edit appears in 1 of 1 transcript for (a) and in 2 of 5 for (b) lean). Whether a failed edit or an objection must stay inspectable is a decision for spike 2 and the lead.

### Mechanics observed with the real CLI

- Inherited environment is a hazard. Running inside another Claude Code session fails (`CLAUDECODE`), and the author's environment carried `CLAUDE_CODE_USE_BEDROCK`, `AWS_*`, `ANTHROPIC_MODEL` and proxy variables that would redirect the CLI to a live endpoint. The harness launches the driver with an allow-listed environment and a temporary `HOME` and `CLAUDE_CONFIG_DIR`; Optimus would own that scrubbing.
- Egress beyond the gateway: the CLI attempted `CONNECT raw.githubusercontent.com:443` 24 times across the full run (about once per CLI process start), despite `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`. The trap refused them and the runs succeeded. The string table of the CLI binary links that host to plugin and changelog fetches; the cause was not verified. A deployment needs an egress policy.
- Stub protocol: the CLI accepted a stub speaking the streaming Messages protocol (SSE), sent `metadata.user_id` carrying the session id, and made one model request per assistant step with no auxiliary calls observed.
- Hooks: `PreToolUse` and `PostToolUse` callbacks fired in-process for every `Read` and `Edit` (3 per edit turn), gave the actual edit input, and a `permissionDecision: "deny"` reason arrived at the model as the tool result.
- External file change: an `Edit` after Optimus rewrote the file between turns (identical bytes, and changed bytes) was accepted without a re-read in this probe, so a restored file did not by itself force a re-read; the stub re-read anyway after a revert because the restore message told it the file changed.
- Fixed cost per request: the default tool set (18 tools) and Claude Code system prompt were 77 KB (61,258 bytes of tool schemas plus 15,729 of system) against 4.8 KB with `tools=["Read", "Edit"]` and a one-line system prompt. This cost multiplies by requests and, in (b), by conversations; it does not distinguish the designs.
- Two endpoints: one client per endpoint kept separate contexts (the frontier client had 3 messages at its second turn; the local client's turn did not appear in it), and the local stub saw only its own client's request. A conversation has one `ANTHROPIC_BASE_URL`, so a stage that must run on a different endpoint is a different conversation by construction.

## What the team would own

Counts are of what the harness needed, not a design.

- **Optimus.** A function building `ClaudeAgentOptions` (about 25 lines here: cwd, env, tools, system prompt, `setting_sources=[]`, permission mode, hooks, `resume`); an environment builder that allow-lists variables and sets gateway, key, config directory, proxy and traffic flags; one `PreToolUse` surface guard and a `PostToolUse` recorder; the Check, evaluator, platform call, revert and commit code that already exists in some form; prompt builders for each turn kind (delta prompts for (a), seed prompts and a ledger for (b)); client lifecycle with LIFO closing; persistence of a session id if resume is wanted; transcript retention and clean-up.
- **comfy-opt.** Its `ComfyRoleRunner` and `ROLE_TIERS` map each Role to an endpoint tier and write an audit line; under the SDK the tier decides the CLI environment (`base_url`, key, model) of a conversation, so endpoint routing moves from a per-call `Endpoint` to per-client `env`. Its fake-model test seam (`clo.role_runner.get_openai_client`) has no equivalent; its tests would need a stub gateway or a fake at the SDK boundary. Its ComfyUI platform run and local evaluator are unchanged and run in the driver, between turns, which is where this harness ran them.
- **Fixtures.** The stub gateway (about 220 lines) and its scripted policy (about 200), an egress trap, a temporary-repository builder, a fake platform and a restart harness. This spike's copies are reusable by the permissions spike.

## Proposed abstractions

- **Options wrapper: not shown necessary.** Every variation across both designs (`resume`, `continue_conversation`, gateway) fitted one plain function; no generic wrapper over `ClaudeAgentOptions` was needed. The environment builder is required, but because of the leakage hazard above, not for ergonomics.
- **Second session API: not shown necessary.** `ClaudeSDKClient` as a context manager covered (a) and (b); `resume` and `continue_conversation` covered restart. The one genuine gap is storage of a session id outside Git, which is a persistence decision, not an API.
- **Needed in practice:** a ledger of what is resolved versus standing (needed by (b), and by (a) only for the one-sentence prompts), and clean reverse-order lifecycle if conversations overlap.

## Decisions that change what an engineer observes

Raised for the lead; none is decided here.

- Whether a conversation may survive a crash. `resume` or `continue` would make a restarted run continue mid-iteration, which contradicts the current "no mid-iteration resumability" non-goal and needs a persisted session id.
- Whether rejected edits, Check objections and evaluator directions must be inspectable after the run. Today they live only in transcripts, which also hold anything the model saw, so their lifetime is also a confidentiality decision.
- Who writes the commit's lesson and from what. In (a) it reflects the whole experiment; in (b) it reflects only the seed, so the engineer sees different committed lessons for the same experiment.
- Whether a hook denial counts as a Check rejection. The harness counted only the post-turn Check as a rejection; the Check retry caps in Optimus today count the post-turn Check.
- Which Roles share a conversation when endpoints differ (frontier proposer, local evaluator).

## Recommendation input for `d-conversation`

The evidence does not choose. It supports these statements within its limits:

- Inside one stage on one endpoint, (a) carried the objection and the repair history with no assembly and produced the fullest lesson, at the cost of a growing context. In-conversation rejection by hook also needed no revert. If the target model keeps constraints in a long context, (a) removes the selection rule that (b) has to get right.
- Where a trust boundary or endpoint changes, a new conversation is forced by construction, so (b) is the only choice there. Its seed must say which evidence is standing; a lean rule lost the step ceiling in this workload.
- Per-iteration conversations (a within an iteration, fresh at iteration start) match the existing rule that the iteration is the unit lost on restart, and need no session id persistence. Resuming across a crash is possible on one machine but needs new durable state outside Git.

## Limitations of the evidence

- Scripted replies; no model quality, compaction, long-context degradation or tool-call reliability measured, and no live gateway used.
- One workload, one attempt per design; the lean-versus-full difference is produced by the stub's stated habits.
- The restart probes ran on one machine, with the bundled CLI `2.1.71`, whose lookup is directory-scoped; newer CLIs and the SDK's session store adapter were not tested.
- The Check and platform are simplified fakes; the confidentiality path (a local evaluator seeing confidential values) is spike 4's, and permissions behavior under `dontAsk` is spike B's.
- Python 3.15.2 was selected by `uv` on the author's machine; it is recorded in `traces/environment.json`.
