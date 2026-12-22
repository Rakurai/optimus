# SDK permission and visibility findings

Evidence for scoping what each role can read, search and edit (PRD R1). It records observed behavior of the Claude Agent SDK and its bundled CLI. [Architecture](architecture.md) states the rules the code applies today.

**Versions and limits.** claude-agent-sdk 0.1.48 with CLI 2.1.71, on one macOS machine, driven through `ClaudeSDKClient`. The model was a scripted stub on a loopback Messages gateway with an egress trap that refused and recorded `CONNECT`. The runs show tool, permission and environment behavior. They show nothing about model quality or whether a real model would choose these calls. Each case ran once. Recheck every finding when the SDK pin changes. The harness (`run_permissions.py`, `run_spike.py`) is in the history of merge commit `51e29d8`, under `plans/conversation/spike-results/`. `tests/stub_gateway.py` and `tests/test_conversation_scope.py` carry the reusable parts.

## Findings

**Edits and permission modes**

- The CLI requires a prior `Read` of a file before `Edit`.
- `default` mode with `Edit` exposed but not allowed returns a permission error and leaves the file unchanged. `acceptEdits` applies the edit with no allow entry, including to a protected file when no hook or rule stops it.
- `dontAsk` denies an exposed tool that is not allowed. `allowed_tools=["Edit(surfaces/**)"]` allowed the surface edit and denied the protected one.
- A `PreToolUse` hook returning `allow` overrides `dontAsk`.

**Hooks fail open.** Under `acceptEdits`, a hook that raised, one that returned an invalid decision and one that timed out each left the protected file edited. A healthy denying hook held. Path-scoped permission rules (`disallowed_tools`) held in every case run, and the denial text, including the surface path, reaches the model as a tool error.

**Search and read visibility**

- With default tools, `Grep` and `Glob` over the worktree returned content and paths from protected directories, `clo/policy.yaml`, history and `.git/`, and `Grep` and `Read` reached a file one directory above the worktree.
- `disallowed_tools` rules of the form `Read(path/**)` hid matching content and paths from `Grep` and `Glob` as well as denying direct reads. This is the mechanism that works for withholding files.
- A hook that checks the `path` argument blocked only direct reads. `Grep` and `Glob` still returned protected content.
- Removing `Grep` and `Glob` from `tools` left `Read` able to read protected files and parent-directory files.
- Files under a gitignored directory did not appear in `Grep` results because ripgrep honors `.gitignore`. A direct `Read` of one was not recorded.

**Settings and environment**

- With the SDK default for settings sources, project `.claude/settings.json` (including a deny rule) was not loaded. It took effect only with `setting_sources=["project"]`.
- An `env` entry in `$CLAUDE_CONFIG_DIR/settings.json` reached the Bash tool even with `setting_sources=[]`. Use a fresh scratch configuration directory per conversation.
- The CLI process held the orchestrator's allow-listed environment plus four extra variables. The Bash tool saw about fifteen more, including `CLAUDECODE=1`, `SHELL` and `GIT_EDITOR`. An inherited `CLAUDE_CODE_USE_BEDROCK` would route a run to a live endpoint, so the child's environment is built, not inherited.

**Cost and context.** The default tool set plus system prompt costs about 77 KB per request, against 4.8 KB with only `Read` and `Edit`.

**Network.** The CLI makes about one `CONNECT raw.githubusercontent.com:443` per process start, for its plugin security-messages fetch. None of `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_TELEMETRY`, `DISABLE_AUTOUPDATER`, the marketplace, plugin-autoload and installation-check switches, `--disable-slash-commands` or an empty `--setting-sources` removed it. A seeded `plugins/blocklist.json` less than an hour old did, and it expires. Without the traffic flag the CLI also tried `api.anthropic.com:443`. The trap refused every attempt and runs were unaffected. Optimus guarantees no network isolation (PRD, scope).

**Sessions.** On CLI 2.1.71, `continue` from a different directory started a fresh conversation and `resume` of a session id from a different directory failed with `ProcessError`. `resume` from the original directory restored context, and a fresh clone could not resume. Documentation says later CLIs search beyond the working directory. No version between 2.1.71 and 2.1.348 was tested. Transcripts live under the configuration directory. PRD F3 never relies on resuming a conversation.

**Concurrent clients.** The driver must own every client and its CLI child. Closing two concurrent clients in anything but reverse order raised an anyio cancel-scope `RuntimeError`. The SDK's `close()` has no timeout, so the child is ended directly.

**Denial counting.** A permission denial returned in-turn is feedback and was not counted as a Check rejection. Counting it against a Check cap of 0 abandoned a try that would otherwise have committed after one correction.

## What this means for R1

- Withhold the rubric and Git history from the builder with path-scoped deny rules. The builder's `Read`, `Grep` and `Glob` must all be covered, since removing tools or checking paths in a hook leaves a route.
- Do not enforce an information limit with a hook alone.
- Give each role its own scratch configuration directory so roles cannot read one another's transcripts or settings.
- Verify each limit by inspecting actual tool results, as PRD A2 requires, because rule behavior is version dependent.
