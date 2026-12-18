# Keep output when a baseline halts

As an operator, I want to find the output of a failed baseline after its temporary checkout disappears. If a judge was unavailable or the files changed during execution, I need to inspect what happened without treating the output as measured.

After fixing the cause I can authorize a new attempt under the same run ID. I can distinguish the attempts and still inspect the first one. An existing output belonging to someone else stays untouched.
