# Start a project and integrate a finished branch

As an operator, I want to start an empty project in one command and to bring an approved branch into another as one commit, so that my first change has a branch to run on and the record of what I kept stays readable.

## Outcome

`clo start --platform NAME --project TEXT` creates the Git repository of an empty directory with one setup commit on `main` that holds only the platform's manifest. The setup commit is not a card. `clo optimize --branch main` then works on it.

`clo integrate --branch NAME --into NAME --message TEXT` squashes an approved branch into the target as one commit and deletes the branch. The commit has the target's tip as its only parent and the branch tip's tree. It carries the record of the branch's latest result, so `clo history` and `clo show` read it as a card. These two commands are the only places Optimus creates or deletes a branch.

## Behavior

- A platform may supply the manifest with an optional `bootstrap(project_name)` hook. A platform without it is refused. A refusal, including an existing `.git` or `clo`, leaves the directory as it was (`START_REFUSED`).
- `clo/output/` and `.clo-worktrees/` are excluded in the new repository, so the first change finds a clean checkout.
- `clo integrate` involves no model, render, evaluation or policy, and runs under the project lock.
- It refuses with exit 1 and changes nothing when the message is blank (`MESSAGE_REQUIRED`), a branch is missing (`BRANCH_NOT_FOUND`), the branch is the target or adds nothing (`NOTHING_TO_INTEGRATE`), the target moved past the branch's base (`TARGET_MOVED`), the checked-out target has uncommitted work (`DIRTY_CHECKOUT`), the branch is checked out anywhere or the target in another worktree (`BRANCH_IN_USE`), or the latest result card with output on the branch does not have exactly the tip's tree (`NOT_RENDERED`).
- The subject is `clo-integrate: ` and the first line of the message, at most 60 characters. The whole message is the `Hypothesis:` section. Metrics, constraints, evidence, output directory, run and experiment come from that latest card. There is no `CLO-Goal`.
- A checked-out target follows the commit as it does for a change. The branch is deleted only after the target moved, and a target that cannot move reports `BRANCH_MOVED` and keeps the branch.
- The JSON result is `commit_sha`, `into`, `deleted_branch` and `output_subpath`.

## Acceptance criteria

- `clo start` leaves one commit on `main` whose tree is only `clo/manifest.json` and whose message has no CLO trailers, and a run directory under `clo/output/` leaves the status clean.
- `clo start` on an existing `.git` or `clo`, or on a platform with no bootstrap, exits 1 and leaves the directory unchanged.
- The first `clo optimize --branch main --instruction ... --file clo/policy.yaml=...` on a started project commits a change.
- A rendered branch integrates into one commit with the old target tip as its only parent, the branch tip's tree and the latest card's record, the branch is gone, and `clo show` reads the commit's metrics.
- Each refusal above exits 1 with its code and leaves every ref as it was.

## Not in this feature

Publishing or pushing, merging without a squash, keeping the source branch, a command that installs a result into a checkout, and starting a project from existing work.
