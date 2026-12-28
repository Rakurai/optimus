# Remove obsolete trust machinery

## Outcome

The operator gets a simpler existing system that reports the real cause of a failure. The cleanup runs against the current implementation, before anything replaces it, so every later feature starts from the smaller code. Optimus and its plugins trust their contracts: context selection is best effort and creates no confidentiality or verification requirement.

The feature succeeds by removing unnecessary responsibilities and code. A replacement exists only where it serves a specific operator-facing purpose. No deleted mechanism is replaced by a more general abstraction for the same responsibility.

## Behavior

1. **Format version.** Records carry no format version. The writer, the reader and the record field go together.
2. **Real causes.** A failure reports its actual cause to the operator. Exception messages, and the evaluator's stderr, pass through bounded for length. The optimizer credential's value is masked before truncation. There is no generic secret detection or redaction framework.
3. **Complete records.** A committed experiment record holds the full request and the evaluator's feedback, so both survive a restart. An abandoned try records the actual cause of its abandonment. Prompt-size bounds stay independent of record size. A directed change that abandons without a card is unchanged until the new iteration model replaces it.
4. **Audit log.** Nothing forbids audit content. The audit log keeps its current useful information, and no transcript, prompt, reply or file-content collection is added.
5. **Required names.** A plugin declares one list of required environment names, checked once for presence. Child processes receive the runtime variables and the declared names. The child environment allowlist stays, so the optimizer credential reaches a child only when a plugin declares its name, and the credential-in-child guard stays. Per-recipient secret handling, optional lists, the standalone run id declaration and separate evaluator and scaffold declarations are removed. Environment-name syntax validation stays. A plugin may declare any name, including the optimizer's credential name.
6. **Permissions.** Reads, globs and searches are not scoped to the worktree and have no symbolic-link rules. Edits through a symbolic link that resolves outside the editable surface stay refused, writes included, with a proportionate implementation.
7. **Leak tests.** Tests that only assert something does not appear are deleted with their mechanism. Their behavioral cases stay.

## Stays

The endpoint logic that clears inherited provider switches; credentials kept out of logs and committed records; handling of malformed model output; operator input checked once; try, repair, turn and time bounds; size limits on prompt content; the edit-surface Check and its PRD behavior (O7, F1).

## Acceptance

- No code, test or document refers to the removed mechanisms, and documents that described them (`docs/architecture.md`, `docs/adapter-interface.md`, `README.md`, `docs/sdk-permissions.md` where it states a requirement) describe the result.
- Each item's behavior above is observable in a named test, and the deleted leak assertions leave their files' behavioral cases passing.
- A failing runner, evaluator or SDK call shows the operator its bounded real message with the optimizer credential value masked.
- Required-name checking refuses a missing name and accepts a present one.
- A symbolic link out of the surface still refuses an edit, and a read outside the worktree is allowed.

## Out of scope

Directed-change cards for abandoned changes, new record or storage designs, any new audit collection, and edits to the sibling `comfy-opt` checkout. The `comfy-opt` adapter imports `SecretsConfig` and `DeclaredNames` and reads `manifest.secrets.standalone_run_id`, so the required-names slice breaks it. That break goes to the cross-repository coordinator, with no compatibility layer here, and a consumer's dependency pin must account for the changed interface.
