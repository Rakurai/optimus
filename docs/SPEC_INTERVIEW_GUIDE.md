# Spec Interview Guide

A coding agent should interview the team before generating the implementation spec. It should ask the following.

## Product scope

1. What runtimes must be supported first?
2. Should the first implementation be local-only, service-backed, or both?
3. Is the CLI the canonical interface?
4. Which coding-agent interfaces are required?

## Plugin contract

1. What manifest fields are required?
2. What schema format should be used for input/output contracts?
3. Should plugin execution be per-case, batch, or both?
4. How should plugins report cost, latency, and traces?
5. How strict should output schema validation be?

## Evaluation

1. What evaluator interface should be required?
2. Should evaluators be subprocesses, Python modules, containers, or all of these?
3. What fields must every evaluation result contain?
4. How should evaluator failures be represented?
5. Should LLM-as-judge evaluators be supported, and under what constraints?

## Optimization surface

1. What artifact kinds should be optimizable (prompts, executors, tools, graph edges, configs, scripts)?
2. What artifact kinds require explicit human approval for changes?
3. Should generated code patches be allowed?
4. Should dependency changes be allowed?
5. What optimization strategies are required beyond LLM patch proposal?

## Git experiment lineage

1. What branch naming convention should be used?
2. What commit message fields are required vs. optional?
3. What are acceptable limits for branch depth, fan-out, and total experiments?
4. Should cherry-pick be the default combination strategy?
5. Under what conditions should branch merges be allowed?
6. What cleanup operations should require human review?

## Experiment planner

1. Should the planner and patch optimizer be separate components or phases of one agent?
2. What context should the planner receive from the Experiment History MCP Server?
3. How should the planner balance exploration vs. exploitation?
4. What signals should trigger a stop decision?

## Experiment History MCP Server

1. What search and retrieval capabilities are required at launch?
2. What indexing strategy should be used (keyword, embedding, hybrid)?
3. How should context budgets be managed?
4. How should staleness be detected and surfaced?

## Adapters

1. What is the minimum CLI adapter behavior?
2. What is the expected Microsoft Agent Framework plugin shape?
3. How should adapter-specific validation work?
4. How should traces be collected?
5. How should adapter hints be represented in the manifest?

## Experiment memory and compaction

1. What automatic summarization is safe to run without review?
2. What cleanup operations require human review?
3. How should lessons and failed directions be structured?
4. What triggers a cleanup proposal?

## Packaging and publishing

1. What publish targets are needed?
2. What should be included in a package?
3. Should eval datasets be included, excluded, or optionally included?
4. Should benchmark summaries be included?
5. What validation is required before packaging?

## Security

1. What sandboxing guarantees are required?
2. Are plugins allowed network access during evaluation?
3. Are plugins allowed to execute arbitrary commands?
4. How should secrets be provided to plugin runs?
5. What audit log is required?
6. How should secrets be redacted from Git commit messages and metadata?
