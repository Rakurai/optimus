# Project intent

Optimus lets an operator direct one change or delegate a bounded search. Both paths produce a history the operator can inspect, compare and use again. An iteration can stand alone, without a search goal or a score.

## MVP2 product direction

Every operation available to autonomous optimization must be independently usable by a human-directed client under the same domain constraints and authorization boundaries.

An operator can start with an empty project, describe a workflow, inspect the proposed controls and supply the required inputs. From an existing version they can request an exact adjustment or describe an effect, protect properties they want to keep, and review what will actually run. They can execute without an analyst, regenerate unchanged content, or ask for measurements later without paying for another execution.

An operator can also start an exploration at a chosen revision. The search chooses successive changes within an approved objective, scope and budget. It can compare evidence, learn and stop. Only the operator authorizes what reaches Main. An idea from an older branch can be adapted to today's Main without importing every change from that branch.

## What the operator can rely on

- Reopening a project explains what was requested, what changed, which inputs ran, what happened and where the result came from. Losing a conversation does not lose the history.
- A successful execution stands on its own. A failed assessment cannot turn it into a failed execution. A failed attempt leaves its available evidence and the last usable Main intact.
- The operator accepts the first result separately. On established Main, **Apply and run** authorizes the exact reviewed change and publication on success, including a deliberate rerun. An outdated approval cannot overwrite intervening work. Exploration and Integration candidates stay separate until the operator accepts a selected adaptation.

## Released capability

The released CLI supports standalone evaluation and sequential, score-driven experiments on Git branches. An engineer supplies a plugin, allowed files, runner, evaluator and goal. Search keeps measured and abandoned records. The engineer can select a result to install in the checkout. The MVP2 authoring and Main operations above are planned.

The Claude Agent SDK is the sole agent runtime. The released configuration supports a local endpoint. A local setting alone cannot enforce network isolation or a request limit. Hosted operation and autonomous coordination across projects remain outside this scope.
