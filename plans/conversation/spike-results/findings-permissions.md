# Spike B findings: permissions and data visibility

Historical research. The accompanying generated traces record what the bundled CLI did during these experiments. They define no current permissions.

Issue: Rakurai/optimus #4. Reproduce with `uv run python run_permissions.py` from this directory. Evidence: `traces/permissions.md` (readable) and `traces/permissions.json` (full).

## Scope and limits

- Runtime: claude-agent-sdk 0.1.48 with its bundled CLI 2.1.71, driven through `ClaudeSDKClient`, on one macOS machine. Python 3.15.2 under uv is real (`python -VV` reports 3.15.2, built Nov 11 2026); the value in `environment.json` is not a recording error.
- The model is a scripted stub on 127.0.0.1 speaking the Anthropic Messages protocol. An egress trap refuses and records CONNECT. No live endpoint was used. The runs show tool, permission and environment behavior. They show nothing about model quality or whether a real model would choose these calls.
- The "correction" after a denial reads the surface path out of the denial text. It shows that the text reaches the model, not that a model acts on it.
- Each case ran once. Hook-failure results are for `acceptEdits` with an Edit-only matcher.
- Ignored-file visibility was observed only through Grep results.

## Observations

### 1. Permitted edit and history lookup (cases A1 to A8)

- With `permission_mode="default"` and `Edit` in `allowed_tools`, Read and Grep of the history file and Edit of the surface file all succeeded headlessly (A1).
- With `default`, Edit exposed but not allowed, and no `can_use_tool`, Edit returned "Claude requested permissions to write to ..." and the file was unchanged (A2). A `can_use_tool` callback returning allow was invoked once and the edit applied (A3).
- `acceptEdits` applied the edit with no `allowed_tools` entry (A4).
- The CLI requires a prior Read of a file before Edit ("File has not been read yet"). The scripted model Reads first.
- The init message reports the exposed tools and the permission mode.

### 6. `dontAsk` (A5 to A8)

- `dontAsk` with `Edit` in `allowed_tools`: edit applied (A5).
- `dontAsk` with Edit exposed but not allowed: Edit returned "Permission to use Edit has been denied because Claude Code is running in don't ask mode" and the file was unchanged (A6).
- `dontAsk` with a PreToolUse hook returning `allow` and Edit not in `allowed_tools`: the edit applied. The hook allow overrode `dontAsk` (A7).
- `dontAsk` with `allowed_tools=["Edit(surfaces/**)"]`: the surface edit applied and the protected edit was denied with the `dontAsk` message (A8).

### 2. Out-of-surface edit denied and corrected (B1 to B3)

- A PreToolUse hook that denies paths outside the surface (B1): the protected file was unchanged, the denial reason reached the model as a tool error that included the surface path, and the scripted retry on the surface file succeeded. The hook ran after the read-before-edit check had passed.
- `acceptEdits` with no hook (B2): the protected file was edited.
- `disallowed_tools` with `Edit` path rules (B3): the protected edit was denied ("File is in a directory that is denied by your permission settings") and the surface edit succeeded.

### 3. Recursive searches (C1 to C4)

- Default tools (C1): Grep over the worktree returned content from `protected/`, `clo/policy.yaml` and history; Glob listed those paths and `.git/`. Grep and Read reached a file one directory above the worktree with no prompt.
- A file under a gitignored directory did not appear in Grep results (ripgrep honors `.gitignore`). A direct Read of it was not separately recorded.
- `disallowed_tools` with `Read(protected/**)`, `Read(clo/**)`, `Read(.gitignored/**)` (C2): Grep and Glob results omitted matching content and paths, a direct Read of protected was denied, and history and the parent-directory file stayed visible.
- A hook that checks the `path` argument (C3): Grep and Glob over the worktree and its parent were allowed and still returned protected content. The hook denied only direct Reads that named a protected path.
- `tools=["Read","Edit"]` (C4): Grep and Glob returned "No such tool available". Read still read protected and parent-directory files.

### 4. Hook failure (D1 to D4)

- Under `acceptEdits`, a hook that raised (D1), a hook returning an invalid `permissionDecision` (D2), and a hook that exceeded its timeout (D3) each left the protected file edited. A healthy denying hook left it unchanged (D4).

### 5. Child settings and environment (E1 to E4)

- The CLI process environment (read with `ps eww`) held the orchestrator allow-list and the intended variables (HOME, CLAUDE_CONFIG_DIR, ANTHROPIC_BASE_URL, HTTPS_PROXY), plus four others: `CLAUDE_AGENT_SDK_VERSION`, `CLAUDE_CODE_ENTRYPOINT`, `PWD`, `__CF_USER_TEXT_ENCODING`.
- The Bash tool environment held more: `CLAUDECODE=1`, `COREPACK_ENABLE_AUTO_PIN`, `GIT_EDITOR`, `LOGNAME`, `NoDefaultCurrentDirectoryInExePath`, `OLDPWD`, `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE`, `SHELL`, `SHLVL`, `_`, plus the four above. Values other than the intended ones are not recorded in the trace.
- An `env` entry in `$CLAUDE_CONFIG_DIR/settings.json` reached the Bash environment in all four cases, including `setting_sources=[]`.
- Project `.claude/settings.json` (an env entry and a `Read(protected/**)` deny rule) took effect only with `setting_sources=["project"]` (E2). With the SDK default (`None`) it was not loaded.

### 7. CONNECT to raw.githubusercontent.com

- The trigger is the CLI's plugin security-messages fetch at startup, about one attempt per CLI process start. The debug log shows "Fetching plugin security messages from https://raw.githubusercontent.com/anthropics/claude-plugins-official/...". Without the traffic flags there were also CONNECT attempts to `api.anthropic.com:443`.
- Still one attempt per start: `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_TELEMETRY`, `DISABLE_AUTOUPDATER`, `CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL`, `DISABLE_PLUGIN_AUTOLOAD`, `DISABLE_INSTALLATION_CHECKS`, `--disable-slash-commands`, `--setting-sources ''`, a second start in the same config directory, and the three-flag combination.
- Zero attempts: a pre-seeded `plugins/blocklist.json` in the config directory with `fetchedAt` under one hour old. Strings in the binary indicate the fetch is skipped while that cache is fresh; it expires after one hour.
- CLI 2.1.348 showed no CONNECT attempts in its session probe (incidental; not isolated).

### 9. Directory-scoped session lookup (probes in `traces/permissions.md`)

- CLI 2.1.71: `continue` from a different directory started fresh; `resume` of the session id from a different directory failed with `ProcessError`; `resume` from the original directory restored the conversation.
- CLI 2.1.348 (a local binary at `~/.local/bin/claude`, provenance unverified, used through `cli_path` with SDK 0.1.48): `resume` from a different directory found the session. `continue` from a different directory showed a message count that did not grow, consistent with a new conversation. The first turn already showed 2 messages, which is unexplained. The 2.1.348 counts are partial evidence.
- The Claude Code documentation (sessions page) says CLIs from v2.1.223 search beyond the current directory and earlier ones are scoped to the cwd and its git worktrees. The 2.1.71 and 2.1.348 results are consistent with that. No version between them was tested.

### 10. Hook denial counted or not counted as a Check rejection

Scenario run-a (no hook) and run-a-hook, `--check-cap` 0 or 1. Columns: edit attempts, hook denials, Check evaluations, post-turn Check rejections, platform runs, outcome.

| Variant | Cap | Edits | Hook denials | Checks | Check rejections | Platform runs | Outcome |
|---|---|---|---|---|---|---|---|
| Post-turn Check only | 0 | 1 | 0 | 1 | 1 | 0 | abandoned (proposer_check_burnout) |
| Post-turn Check only | 1 | 3 | 0 | 3 | 1 | 2 | committed |
| Hook denial not counted | 0 | 3 | 1 | 2 | 0 | 2 | committed |
| Hook denial not counted | 1 | 3 | 1 | 2 | 0 | 2 | committed |
| Hook denial counted | 0 | 2 | 1 | 0 | 0 | 0 | abandoned |
| Hook denial counted | 1 | 3 | 1 | 2 | 0 | 2 | committed |

The two hook variants differ only in whether the driver adds the turn's hook denials to the Check count.

## Decisions the evidence bears on (not answered here)

From spike A:

1. Whether a conversation may survive a crash. Bears: directory-scoped lookup and its CLI-version dependence (observation 9).
2. Whether rejected edits, objections and transcripts must be inspectable, including transcript lifetime and content. Bears: observation 2 (denial text is in the transcript) and 9 (transcripts live under the config directory).
3. Who writes the committed lesson and from what. Bears: observation 1 (history lookup works with Read and Grep) and observation 3.
4. Whether a hook denial counts as a Check rejection. Bears: observation 10.
5. Which Roles share a conversation when endpoints differ. Bears: observation 5 (settings and environment come from per-child config) and 9.

Added by this spike:

6. Hook versus permission mode versus tool exposure as the mechanism that bounds edits. Bears: observations 1, 2, 4, 6. Hook failure was fail-open under `acceptEdits`; a hook allow overrode `dontAsk`; `disallowed_tools` rules held in the cases run.
7. History tools versus a searchable projection of history. Bears: observation 3. Recursive Grep and Glob reach protected fixtures and parent-directory files unless excluded by rules or removed from the tool set; removing Grep and Glob left Read able to read them.
