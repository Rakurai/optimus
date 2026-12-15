# Documentation standards

These standards own documentation discipline: where a fact lives, whether prose is needed, how current meaning is maintained, and how temporary working material is retired. The repository's documentation map assigns owners. These rules do not decide product behavior, architecture, or which optional documents must exist.

Write project documentation for a frontier agent with expert knowledge in its assigned role. Supply the intent, scope, ownership, and project-specific facts that expertise alone cannot recover. Keep each operative rule usable from its owning document. The README may address human readers.

## Edit the owner

Before editing prose, determine whether the task changes durable meaning or only its implementation. If the meaning is unchanged, a documentation edit is usually unnecessary.

Record what must remain true across valid implementations. For example, an export policy may require withholding unreviewed records; the schema supplies the column names and types. A change to column order alone needs a prose edit only if that order carries an agreed meaning. Correct a mechanical fact in its executable source and regenerate any derived view.

Identify the kind of truth: product requirement, domain fact, interface semantics, architectural constraint, engineering practice, or consequential rationale. Use the declared owner. Creating a new owner, restructuring documents, or resolving a design disagreement is an explicit planning/design action, not incidental coding cleanup.

State the complete owned meaning in its owner. If it is already correct there, stop. If it is stale, correct it in place. Remove duplicates within the affected semantic area after the owner is correct. Avoid expanding a local edit into speculative corpus restructuring.

## Distinguish kinds of truth

Domain meaning, engineering mechanism, and their concrete mapping are different claims. Do not turn the current code arrangement into a requirement, an implementation preference into an invariant, or an engineering choice into a domain fact.

Two statements duplicate a fact when changing the same proposition would require both to change and both assert the same kind of truth. A required behavior and the architecture chosen to implement it can legitimately co-change without being duplicates.

Use one authoritative home per fact. The document map identifies each owner. Keep durable project prose self-contained and omit cross-references to sibling docs, specs, or tracker records. Near-code prose does not gain repository-wide authority through proximity.

## Approved truth and working state

Durable documents state approved intended behavior and design. The session that settles a durable decision updates its owner. The feature specification carries approved changes while implementation progresses on its branch. The tracker records the work remaining to make those statements true. Integrated completed work must support them.

The slice plan and working notes describe planned or unresolved work explicitly. Do not publish unimplemented behavior as current product documentation on the default branch. A setup placeholder says what remains undecided and does not masquerade as an approved design.

Record requirements with sufficient scope to prevent a preference becoming a universal restriction. A consequential decision should be confirmed with the engineer; a recommendation is not approval. State uncertainty as a question or explicit unresolved alternative rather than a normative claim.

## History, rationale, and cleanup

State the approved rule directly and replace stale guidance. A temporary constraint needs a checkable removal condition when it belongs in canonical content.

Decision records preserve consequential rationale and negative results that would prevent repeated costly mistakes. They are provenance; current operative constraints live with their owners. Keep superseded records clearly historical. Do not preserve every rejected option or the full path of deliberation.

Working material identifies its provisional role and what governs instead. Keep freeform notes useful; no handoff schema is required. Transfer durable outcomes and remaining limitations into their owners, then delete spent plans. Retain active feature planning material through slice completion; retain its final Jira slice plan or HTML archive and retire the feature directory at feature completion. Version control holds obsolete history.

## References and executable facts

Use stable paths and requirement identifiers in work items and handoffs when they help someone find the governing decision. Plans may link to the work they track. Keep those navigation links in the working record.

Do not hand-maintain inventories of modules, schema fields, signatures, enum members, dependency versions, or configuration keys already owned by executable sources. Generated views must identify their source and be reproducible. A glossary is useful only if it owns definitions rather than copying them from another owner.

The slice plan owns the planned progression; do not maintain a separately edited Markdown copy. Reusable presentation assets are distinct from project content and should not be rewritten for routine planning changes.

## Wording and conflicts

Write for a paragraph that may be read without its neighbors. Name the subject and scope; avoid context-dependent references such as “the above.” Use normative language only where the artifact owns the constraint. Keep reasons beside a constraint when they prevent likely misapplication.

A material contradiction is a defect to report, not permission to trust the newest artifact. Repair an unambiguous stale statement within the authorized scope. Return an unresolved requirements or architecture disagreement to planning; never change intended behavior to match code as an incidental documentation edit.

Use readable headings and bullets; number steps only where sequence matters. Keep each logical paragraph on one source line to make diffs useful. Include only facts, constraints, or rationale that improve the reader's decisions.
