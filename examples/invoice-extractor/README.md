# Invoice extractor example

A small plugin in the built-in runner and evaluator layout. It shows how the pieces of a `clo` project fit together and runs with no model, credential or network.

## Layout

- `plugin/run.py` reads one invoice as JSON on stdin and prints four fields as JSON. It parses the text with fixed rules and never reads the prompt or the config.
- `plugin/prompts/main.md` and `plugin/config/runtime.json` are the declared optimization surface.
- `clo/runner.py` runs the plugin on two fixed invoices and prints the result for the evaluator. A plugin that exits nonzero fails the runner.
- `clo/evaluator.py` scores `field_f1`, the share of the four fields that match the expected values, averaged over the cases. A case with no match scores 0.0. A runner result that cannot be read fails the evaluator and is never scored.
- `clo/policy.yaml` maximizes `field_f1` and stops after 20 iterations or 5 without improvement.

## Try it

Run these in this directory, or pass `--plugin-dir`. `clo optimize` also needs a copy of the plugin in a Git repository with a branch to work on, for example `clo optimize --branch try/prompt`.

```bash
clo scaffold-check
clo evaluate
```

`clo evaluate` prints `field_f1` of 1.0. It needs no optimizer setting and no model credential. Break `plugin/run.py` and it exits nonzero instead of scoring.

## What this example can show

- The manifest, surface, policy, runner and evaluator contract, and the commands that check and measure it offline.
- A real measurement. The score is the plugin's actual output scored by the evaluator, and a failure is reported instead of becoming a score.
- The recording rules for an experiment whose score does not improve. Because the plugin ignores the surface, every edit leaves `field_f1` unchanged. Such a try is still measured and recorded, and it never beats an earlier one.

## What it cannot show

- Whether a model can improve a plugin, or how a score responds to a prompt change. The plugin already scores 1.0, and editing the prompt or the config cannot change the output of `plugin/run.py`. Use a plugin whose output depends on its surface for that.
- Any claim about a particular model or endpoint. `clo optimize` on this example needs a reachable endpoint and its credential, like any other plugin.
