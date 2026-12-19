# Project intent

Optimus lets an operator direct one change or delegate a bounded search, on a branch the operator names. Both are the same loop and leave the same kind of history: commits the operator can inspect, compare and use again. A try can stand alone, without a search goal or a score.

## What the operator can rely on

- The operator names an existing branch. Optimus adds commits to it and never switches a branch. It creates a branch only to start an empty project, and deletes one only when the operator integrates it.
- One change is one commit: the edit, with what was requested, what happened and where the output is. An experiment is a run of such commits chosen by an approved objective, scope and budget. It compares evidence, learns and stops. Search is only the same change repeated, with the model choosing each idea.
- Reopening the branch explains what was requested, what changed, which inputs ran and what happened. Losing a conversation does not lose the history. Evidence stays local.
- A successful execution stands on its own. A failed or missing score cannot turn it into a failed execution: output that exists is committed, scored or not. A change that fails before usable output, and any try that is interrupted, leaves no commit and no output. A failed try in an experiment leaves an empty commit with its idea and the reason, so later tries can learn from it.
- Nothing reaches the operator's other work by itself. The operator reviews a finished branch and approves it with `clo integrate`, which squashes it into a named target as one commit that reads as a card, or integrates it with Git. An experiment's earlier tries stay where they are, including those that did not improve.

## Scope

The CLI supports standalone evaluation, a single directed change on a named branch, and sequential score-driven experiments on a named branch. An engineer supplies a plugin, allowed files, runner, evaluator and goal files. `clo start` creates an empty project's repository from its platform's manifest.

The Claude Agent SDK is the sole agent runtime. Configuration supports a local endpoint. A local setting alone cannot enforce network isolation or a request limit. Hosted operation and autonomous coordination across projects are outside this scope.
