# Invoice extractor example

A small plugin in the built-in runner and evaluator layout. It shows how the pieces of a `clo` project fit together and runs with no model, credential or network.

## Layout

- `plugin/run.py` reads one invoice as JSON on stdin and prints four fields as JSON. It parses the text with fixed rules and never reads the prompt or the config.
- `plugin/prompts/main.md` and `plugin/config/runtime.json` are the declared optimization surface.
- `clo/runner.py` runs the plugin on two fixed invoices and prints the result for the evaluator. A plugin that exits nonzero fails the runner.
- `clo/evaluator.py` scores `field_f1`, the share of the four fields that match the expected values, averaged over the cases. A case with no match scores 0.0. A runner result that cannot be read fails the evaluator and is never scored.
- `clo/policy.yaml` maximizes `field_f1` and stops after 20 iterations or 5 without improvement.

## Try it

Run this in this directory, or pass `--plugin-dir`.

```bash
clo scaffold-check
```

It checks the layout and the policy offline. Nothing optimizes or measures a plugin yet, so `clo` cannot score the example today.

## What this example can show

- The manifest, surface, policy, runner and evaluator layout, and the command that checks it offline.
- How the evaluator scores the plugin's real output, and that a failure is reported instead of becoming a score.

## What it cannot show

- Whether a model can improve a plugin, or how a score responds to a prompt change. The plugin already scores 1.0, and editing the prompt or the config cannot change the output of `plugin/run.py`. Use a plugin whose output depends on its surface for that.
- Anything about optimization. It returns with the next feature.
