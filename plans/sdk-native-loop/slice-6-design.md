# Slice 6 design: retire the old stack and publish the contract

_Working design record for [issue #79](https://github.com/Rakurai/optimus/issues/79), design revision 1. `spec.md` governs; this note settles what the spec leaves to the designer: the module inventory, the tests to retire and the task order. Delete it when the slice's tasks are spent._

Base: `feature/sdk-native-loop/main` at `d69f7ff`. Slice branch `feature/sdk-native-loop/slice-79`. Design baseline: the red-test commit on that branch (see the issue comment).

## Inventory: what imports the old stack today

`agent_framework`, `azure` and `openai` are imported only by `llm.py`, `role_runner.py`, `agents/`, `skills/`, `workflow/` and, under `TYPE_CHECKING`, by `messages.py`, `adapters/base.py` and `adapters/base_adapter.py`. `run_loop.py` no longer calls the workflow: the new loop reaches the model only through `core/conversation.py`, `core/iteration.py`, `core/endpoint.py`, `core/release.py` and `core/audit.py`. `CLISubprocessAdapter` overrides none of the removed hooks.

## Modules (removed or kept)

| Module | Disposition | Reason |
| --- | --- | --- |
| `llm.py` | removed | Azure and OpenAI client, `classified_run`, `TransientCallError`, `StructuredOutputError`; callers are `role_runner`, `core/role_loop`, `workflow/role_specs`, `agents/factory` only. |
| `role_runner.py` | removed | `RoleRunner`, `DefaultRoleRunner`, `typed_call`, `SkillSpec`; only the old stack and `BasePlatformAdapter.role_runner` use it. |
| `workflow/` (`workflow.py`, `executors.py`, `role_specs.py`) | removed | The graph the conversation replaced; `run_loop` does not import it. |
| `agents/` (`factory`, `prompts`, `context`, `proposer_critic`) | removed | Agent factory, per-Role prompt builders and context providers for the retired Roles. |
| `skills/` (`_helper`, `diff_reader`, `history_explorer`, `patch_validator`, `patch_writer`, `surface_reader`) | removed | Agent Framework `Skill` tools; the conversation uses built-in file tools. `core/proposer_precheck` (kept) is the shared floor. |
| `core/role_loop.py`, `core/role_spec.py`, `models/role_spec.py` | removed | Retry state machine and `RoleSpec` driver for the retired Roles; `RoleHalt` exception lives here. |
| `prompts/` experiment_planner, failure_evaluator, success_evaluator, patch_proposer, proposer_critic (each with its `_user` file, 10 files) | removed | Loaded only by `agents/`. |
| `prompts/` experimenter_system, turn_opening, turn_check, turn_repair, turn_evaluation, `__init__` | kept | Loaded by `core/conversation.py` and `core/release.py`. |
| `messages.py` | kept, pruned | Keep `IterationInput`, `IterationContext`, `iteration_context_from_input`, `SuccessEvalOutput`, `FailureEvalOutput`, `AbandonSignal`, `IterationTerminal`, `IterationCommitted`, `IterationObserver` (the loop and the observer seam use them; `FailureEvalOutput` stays so the public terminal union and the `revise` record path do not change). Remove `ITERATION_CTX_KEY`, `store_iteration_context`, `get_iteration_context`, `AnalysisResult`, `PlanResult`, `RepairRequest`, `ProposerOutput`, `RunOutput`, `RouterOutput`, `EvalOutput`, `FailureEvalInput`, `RoleMessage` and the `agent_framework` import. |
| `adapters/base.py` | kept, pruned | Remove `context_provider`, `proposer_precheck`, `proposer_check`, `role_runner`, `post_process` and the `TYPE_CHECKING` imports; fix the `scaffold_check` and `describe_runner_output` docstrings that name them. `AgentRole` stays: it types `prompt_fragment(role=None)`, which the published contract keeps. |
| `adapters/base_adapter.py` | kept, pruned | Remove the same five defaults, `__init__` and `_runner_cache`; keep `format_runner_stream`, `describe_runner_output`, `check`, `prompt_fragment`. |
| `adapters/cli_subprocess.py`, `adapters/registry.py`, `adapters/__init__.py` | kept | No removed hook is defined or looked up there; `load_adapter` is unchanged. |
| `core/run_loop.py` | kept, pruned | Remove `TransientHalt` and `RoleHalt` and the `HaltSignal` members; keep `ObserverHalt`, `ConversationHalt`, `build_record` (terminals), observer firing. Rewrite docstrings that cite the workflow or ADR-0008/0009/0010. |
| `core/iteration.py`, `conversation.py`, `endpoint.py`, `release.py`, `audit.py`, `permission_scope.py` | kept | The loop. |
| `core/proposer_precheck.py` | kept | Framework floor (surface, syntax) of the Check stage; docstring names the removed `patch_validator` skill. |
| `core/abandon_envelope.py`, `models/abandon_envelope.py` | kept | Abandon marker codec; `RoleMalformedPayload` and its reasons are the abandon vocabulary and committed markers must keep parsing. |
| `core/experiment_history.py`, `git_ops.py`, `goal_evaluator.py`, `metrics_envelope.py`, `plugin_context.py`, `progress.py`, `secrets.py` | kept | `clo history`, `show`, `apply`, run start and the loop use them. |
| `models/agents.py` | kept, pruned | `FailureAnalysis` (stored in repair-burnout markers), `SuccessAnalysis`, `ExperimentPlan`, `ProposerResult` (the terminals carry them) stay. Remove `CommitEnvelope`: no reader anywhere. |
| `models/__init__.py` and the other `models/` modules | kept | No old-stack import. `Policy` keeps `schema_retry_cap`, `transient_retry_cap`, `optimizer.deployment`, `temperature`, `log_llm_content`: no code reads them after the removal, but `policy.yaml` files and the schema are caller-facing (open question 2). |
| `cli/` (all commands) | kept | `optimize_cmd.py` loses the `RoleHalt` and `transient_halt` dispatch; exit 2 stays for `conversation_halt` and `observer_halt`. |

## Tests to retire (one line each)

Whole files, all exercising only the removed stack:

- `test_llm.py`: `clo.llm` client, classification and retry.
- `test_typed_call.py`: `typed_call` in the Role runner.
- `test_workflow_topology.py`: the graph's edges.
- `test_workflow_executors.py`: the executors through a mocked `WorkflowContext`.
- `test_role_loop.py`: `run_role_loop` retry state machine.
- `test_role_spec.py`: `RoleSpec` and `drive_role`.
- `test_role_halt.py`: `core.role_spec.RoleHalt` and the `role_halt` exit; the loop's halts are covered by `test_conversation_exits.py::TestTheCommandMapsAHalt`.
- `test_role_schema_retry.py`: schema retry in `DefaultRoleRunner`; the new loop's malformed-reply protection is `test_conversation_exits.py::TestAMissingOrMalformedReplyAbandonsTheIteration`.
- `test_agents.py`: agent factory, per-Role prompts and context providers.
- `test_agent_factory_endpoint.py`: the agent factory's endpoint; the endpoint seam is `test_endpoint.py`.
- `test_skills.py`: Agent Framework skills.
- `test_iteration_context_passthrough.py`: one `IterationContext` across the executors' adapter hooks; the hooks and executors are gone, and the observer context is read in `test_run_loop.py` and `test_conversation_exits.py`.
- `test_repair_loopback_message_edge.py`: the failure-evaluator to proposer edge.

Parts of surviving files:

- `test_experiment_history.py::TestSearchDisplaysZeroAsAScore` and its `clo.skills.history_explorer` import: tests the skill's formatter; a zero score parsing and deriving stays protected by `derive_measured_parent_score` tests in the same file.
- `test_recorded_experiments.py::TestZeroIsAScore`, the two `search_experiments` lines (the listing assertions after `test_..._zero...`) and the import: the skill's display; `first.primary_after == 0.0` and the `get_experiment_log` assertions beside them keep the claim.
- `test_cli.py::TestOptimizeTransientHalt` and its `TransientHalt` import: the type is removed; exit 2 for a halt is held by `TestTheCommandMapsAHalt`. Keep a test for the `observer_halt` exit if none exists.
- `tests/scripted_run.py::_legacy_runner_reached` and its `patch("clo.role_runner...")`: guard against reaching a module that no longer exists.
- Comment-only: `tests/fixtures/conversation_adapter.py` docstring names the removed hooks.

Kept, re-pointed in design (existing assertions that encoded the superseded contract): `test_adapter_registry.py::TestCLISubprocessAdapter::test_implements_platform_adapter_protocol` and `TestBasePlatformAdapter::test_minimal_subclass_picks_up_advisory_defaults` now assert the removed hooks are absent and `check` and `prompt_fragment` default; `test_post_process_default_is_identity` is deleted (the hook is removed). Kept unchanged: `test_proposer_precheck.py`, `test_terminal_dispatch.py`, `test_abandon_envelope.py`, `test_conversation_seams.py::..._without_context_provider_role_runner_or_post_process_completes` (it now states the contract).

## Behavior tests (red now)

| Requirement | Test | Red now |
| --- | --- | --- |
| R3 import guard (acceptance 9) | `test_layer_boundaries.py::test_nothing_imports_the_retired_stack`, `::test_nothing_patches_or_names_the_retired_stack_by_string` | more than 60 offending imports across `src/`, `tests/` and `examples/`; more than 40 test lines naming the stack |
| R3 layering | `::test_no_layer_boundary_violations` (allow-list per layer), `::test_the_package_holds_only_the_loops_layers` | 7 violations; five extra top-level entries |
| R1 | `test_adapter_contract.py` four new tests (protocol members, base adapter, CLI-subprocess adapter, `load_adapter` result); `test_adapter_registry.py` two updated tests | all fail on the five removed members |
| R4 | `test_packaging.py`: declared dependencies, lock, mypy overrides | 3 of 4 (the pin on `claude-agent-sdk==0.1.48` passes: behavior to preserve) |
| R5, R6, R7 | no test: prose is checked by the independent review against the task outcomes | |

## Evidence the tests can pass

A stand-in (kept in `.scratch/slice-79/standin/`, untracked, not for reuse: the removal of the old stack and the 13 retired test files, the five hooks and their imports, `messages.py` pruned, `scripted_run.py` without the legacy guard, and a `pyproject.toml` and `uv.lock` relocked without the old dependencies) made all 42 tests of the four files pass. `uv lock` removed 20 packages: `agent-framework-core`, `agent-framework-openai`, `azure-ai-projects`, `azure-core`, `azure-identity`, `azure-storage-blob`, `charset-normalizer`, `distro`, `importlib-metadata`, `isodate`, `jiter`, `msal`, `msal-extensions`, `openai`, `opentelemetry-api`, `requests`, `sniffio`, `tqdm`, `urllib3`, `zipp`. Nothing under `src/`, `tests/` or `examples/` imports `requests`, `urllib3`, `tqdm`, `sniffio`, `msal` or `opentelemetry`. Collecting the stand-in suite showed exactly two import errors left, `test_experiment_history.py` and `test_recorded_experiments.py` (`clo.skills`), which the retirement list covers; the full stand-in suite was not run.

## Baseline and durations

Red baseline in the worktree: 4 of 4 layer tests, 4 of 4 new contract tests, 2 of 2 updated registry tests, 3 of 4 packaging tests fail; every other test in those files passes. `uv run ruff check src/ tests/ examples/` and `uv run mypy` pass on the design commits. No real-CLI test was run in this design (no durations to record, none over 60 s); the design tests read source and `pyproject.toml` and run in under 1 s. The full offline suite was not run; the last recorded result is slice 5's.

## Task order

1. [#80](https://github.com/Rakurai/optimus/issues/80) **Remove the workflow graph, agents, skills and Role loop** (R2, R3 part): delete `workflow/`, `agents/`, `skills/`, `core/role_loop.py`, `core/role_spec.py`, `models/role_spec.py`, the ten unused prompts and the retired tests that import them (`test_workflow_*`, `test_role_loop`, `test_role_spec`, `test_role_halt`, `test_role_schema_retry`, `test_agents`, `test_skills`, `test_iteration_context_passthrough`, `test_repair_loopback_message_edge`, the `search_experiments` parts). Leaves `role_runner.py` and `llm.py` as unused modules so `make check` stays green.
2. [#81](https://github.com/Rakurai/optimus/issues/81) **Remove the Role runner and `llm`, narrow the adapter contract and the shared types** (R1, R2, R3 rest; blocked by #80): delete `role_runner.py`, `llm.py`, `test_llm`, `test_typed_call`, `test_agent_factory_endpoint`; remove the five hooks; prune `messages.py`, `models/agents.py`, `run_loop.py` and `optimize_cmd.py`; drop the legacy guard from `scripted_run.py`. Turns the layer, import-guard and contract tests green.
3. [#82](https://github.com/Rakurai/optimus/issues/82) **Packaging** (R4; blocked by #81): remove the four dependencies and the mypy overrides, relock, check a clean `uv sync` and `clo --help` on 3.12 and, in its own fresh checkout under `.scratch/`, 3.13. Turns `test_packaging.py` green.
4. [#83](https://github.com/Rakurai/optimus/issues/83) **Architecture** (R5; blocked by #81): rewrite `docs/architecture.md`.
5. [#84](https://github.com/Rakurai/optimus/issues/84) **Glossary** (R5; blocked by #81): update Role, Role runner, Check stage, halt, abandon, and the Skills and Role-execution sections.
6. [#85](https://github.com/Rakurai/optimus/issues/85) **ADRs** (R6; blocked by #83): supersede or keep each, and the new ADR.
7. [#86](https://github.com/Rakurai/optimus/issues/86) **README** (R7; blocked by #83): drop the old stack, link the contract.

#80 to #82 each run the full `make check` once at the end (about 12 minutes, foreground, nothing else running); #83 to #86 run `make check-fast`. Workers: stay inside your own child's scope; never run a second interpreter inside the worktree during `make check`; report any test over 60 s.

## ADR dispositions (proposed, for task 6)

| ADR | Disposition |
| --- | --- |
| 0001 workflow graph as orchestrator | superseded by the new ADR: one conversation per iteration, the run loop drives |
| 0003 executor-native testing | superseded: no executors; the stub-gateway convention is the test seam (architecture, testing section) |
| 0004 skills receive pre-built context | superseded: no skills; the released projection in the opening turn replaces it |
| 0005 validation owned by the proposer skill | superseded in its mechanism: the Check stage is inline in `core/iteration.py`; keeps the `clo scaffold-check` split, which moves into architecture |
| 0006 Role execution as a seam | superseded: no Role runner; the endpoint seam replaces it |
| 0007 no patch artifact | keeps (the conversation edits the worktree) |
| 0008 memory file format is an adapter concern | superseded: no planner, no memory; `prior_terminal` has no reader |
| 0009 planner schema burnout halts the chain | superseded: the exits table classifies halt and abandon |
| 0010 workflow yields typed terminals | keeps in substance (the run loop builds the record from the terminal); the text names the workflow, so the worker states the pointer if it judges it displaced |
| 0011 framework provides primitives, not policy | keeps |
| 0002, 0012 | checked, left unless wrong |
| new 0013 | records the conversation per iteration and the one-way choices (permission model, release and audit seams, the deadline as the bound for failure rows); none of the existing ADRs does |

## Standards that go stale (not edited here)

`CLAUDE.md` and `AGENTS.md` (identical project guidance): the `clo.role_runner.get_openai_client` mock convention, "the proposer's Check stage runs inline in `patch_proposer_executor`", "no `validator` agent role", the `RoleRunner` references, `agents` and `workflow` in the layering sentence. `docs/CODE_STANDARDS.md`: the seams list (`RoleRunner`, executor message types), "the product defines exactly three degradations" (Role abandons, Role halts, Enrichment substitutes), failure classification at `classified_run` with `TransientCallError`/`StructuredOutputError`, "Model integration" (`IterationContextProvider`, `agent_framework` containment, `typed_call`, `create_agent`), the `agent_framework` `Any` example, and no home for "classify an ending from the result, the error and the cancel state, never `subtype` alone" or "a tool denial is in-turn feedback". `docs/TEST_STANDARDS.md`: "Boundary and substitution" (executor `._original_func`, the `get_openai_client` mock, `DefaultRoleRunner`), "Failure paths" (transient halt, Role schema burnout), the layer-boundary rule's wording, and no home for the stub gateway, scripted tool calls, injected faults and the no-leftover-child assertion. The reassessment at feature completion proposes the corrections.

## Open questions

1. `FailureEvalOutput` and the `revise` terminal path are kept: nothing in the loop produces them, but they are in the public `IterationTerminal` union the observer seam delivers, and `revise` records exist in history. Remove in a later feature, or now?
2. `Policy` fields only the old stack read (`schema_retry_cap`, `transient_retry_cap`, `optimizer.deployment`, `temperature`, `log_llm_content`) are kept, as is `IterationInput.prior_terminal` (the planner's input; part of the observer's `IterationContext`). Removing them changes the policy schema and observer context, which this slice's scope excludes. Confirm they stay for a later cleanup.
3. `prompt_fragment(role=None)` keeps its `AgentRole` literal (four retired Role names) so an adapter that overrides it with that signature still type-checks; the loop passes no argument. Confirm, or narrow the type in a contract change.
4. Slice size: tasks 1 to 3 (code and packaging) and 4 to 7 (documents) are separable; see the handoff for the proposed split.
