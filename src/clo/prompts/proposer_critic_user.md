A patch has been proposed for this iteration. Review the changes against the manifest's contracts and any platform-specific rules supplied via context.

Hypothesis: {hypothesis}
Change strategy: {change_strategy}
Proposer rationale: {rationale}

Consult the diff directly — `git diff <baseline>..HEAD` of the worktree is the canonical record of what changed. Treat the proposer's rationale as a hint about intent, not as ground truth about the edits.

Use your `diff-reader` skill: `read_diff` for the full unified diff, `list_changed_files` for a quick overview. Use `patch-validator`'s `validate_syntax` to inspect specific files. The mechanical pre-check (file syntax + surface-path compliance) has already passed; focus only on rule violations the mechanical layer cannot see.

Reply in free prose. If the patch is clean, say so in one short sentence containing the token `LGTM`. Otherwise name each concern specifically and ground every concern in concrete diff content (the file, the hunk) plus an explicit rule.
