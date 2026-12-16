| case | control | main requests | ceiling reached | elapsed s | subtype | is_error | assistant `error` values | structured_output | surface steps | CLI child exited |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| valid | none | 4 | no | 0.03 | success | False | None: 4 | {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."} | 28 | True |
| valid | max_turns=2 | 2 | no | 0.03 | error_max_turns | False | None: 2 | null | 28 | True |
| valid | max_turns=5 | 4 | no | 0.03 | success | False | None: 4 | {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."} | 28 | True |
| valid | max_budget_usd=0.01 (stub usage 10/10 tokens) | 4 | no | 0.03 | success | False | None: 4 | {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."} | 28 | True |
| valid | max_budget_usd=0.01 (stub usage 1M in/1k out tokens) | 1 | no | 0.02 | error_max_budget_usd | False | None: 1 | null | 20 | True |
| valid | env MAX_STRUCTURED_OUTPUT_RETRIES=2 | 4 | no | 0.03 | success | False | None: 4 | {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."} | 28 | True |
| valid | interrupt() after 3 s | 4 | no | 3.0 | success | False | None: 4 | {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."} | 28 | True |
| omit | none | 5731 | yes | 126.36 | none | none | None: 3000, unknown: 2728 | none | 28 | True |
| omit | max_turns=2 | 2 | no | 0.03 | error_max_turns | False | None: 2 | null | 28 | True |
| omit | max_turns=5 | 5372 | yes | 120.0 | none | none | None: 3000, unknown: 2369 | none | 28 | True |
| omit | max_budget_usd=0.01 (stub usage 10/10 tokens) | 34 | no | 0.08 | error_max_budget_usd | False | None: 34 | null | 28 | True |
| omit | max_budget_usd=0.01 (stub usage 1M in/1k out tokens) | 1 | no | 0.02 | error_max_budget_usd | False | None: 1 | null | 20 | True |
| omit | env MAX_STRUCTURED_OUTPUT_RETRIES=2 | 5251 | yes | 120.0 | none | none | None: 3000, unknown: 2248 | none | 28 | True |
| omit | interrupt() after 3 s | 980 | no | 3.0 | error_during_execution | False | None: 979 | null | 28 | True |
| malformed | none | 7 | no | 0.04 | error_max_structured_output_retries | True | None: 7 | null | 28 | True |
| malformed | max_turns=2 | 2 | no | 0.03 | error_max_turns | False | None: 2 | null | 28 | True |
| malformed | max_turns=5 | 5 | no | 0.04 | error_max_turns | False | None: 5 | null | 28 | True |
| malformed | max_budget_usd=0.01 (stub usage 10/10 tokens) | 7 | no | 0.04 | error_max_structured_output_retries | True | None: 7 | null | 28 | True |
| malformed | max_budget_usd=0.01 (stub usage 1M in/1k out tokens) | 1 | no | 0.02 | error_max_budget_usd | False | None: 1 | null | 20 | True |
| malformed | env MAX_STRUCTURED_OUTPUT_RETRIES=2 | 4 | no | 0.03 | error_max_structured_output_retries | True | None: 4 | null | 28 | True |
| malformed | interrupt() after 3 s | 7 | no | 3.0 | error_max_structured_output_retries | True | None: 7 | null | 28 | True |
| malformed-then-valid | none | 5 | no | 0.04 | success | False | None: 5 | {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."} | 28 | True |
| malformed-then-valid | max_turns=2 | 2 | no | 0.03 | error_max_turns | False | None: 2 | null | 28 | True |
| malformed-then-valid | max_turns=5 | 5 | no | 0.04 | success | False | None: 5 | {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."} | 28 | True |
| malformed-then-valid | max_budget_usd=0.01 (stub usage 10/10 tokens) | 5 | no | 0.04 | success | False | None: 5 | {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."} | 28 | True |
| malformed-then-valid | max_budget_usd=0.01 (stub usage 1M in/1k out tokens) | 1 | no | 0.02 | error_max_budget_usd | False | None: 1 | null | 20 | True |
| malformed-then-valid | env MAX_STRUCTURED_OUTPUT_RETRIES=2 | 4 | no | 0.04 | error_max_structured_output_retries | True | None: 4 | null | 28 | True |
| malformed-then-valid | interrupt() after 3 s | 5 | no | 3.0 | success | False | None: 5 | {"score": 0.78, "lesson": "More sampler steps raised the aesthetic score."} | 28 | True |
