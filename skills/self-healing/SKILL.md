# Skill: self-healing

## Purpose
Automatically repair failing pytest tests by analysing failure logs and
applying LLM-generated patches — up to a configurable number of retries.

## Inputs
| Parameter        | Type    | Description                                              |
|------------------|---------|----------------------------------------------------------|
| `failure_log`    | string  | Combined stdout+stderr from the failed pytest run        |
| `test_file_path` | string  | Absolute local path to `test_generated.py`              |
| `container_name` | string  | Name of the Docker container to re-run tests in          |
| `max_retries`    | integer | Maximum repair attempts (default: 3)                     |

## Outputs
JSON object:
```json
{
  "healed": true,
  "attempts": 2,
  "output": "<last pytest stdout tail>"
}
```
or on failure:
```json
{
  "healed": false,
  "attempts": 3,
  "last_log": "<last failure tail>"
}
```

## Repair Strategy
For each attempt:
1. **Log triage** — extract the first failing test name and its traceback from
   the log (look for `FAILED` lines and `E ` prefixed lines).
2. **Patch prompt** — send the failure excerpt and the full current test file
   to the LLM with the instruction: "Fix the test code so the failing test
   passes. Return only the corrected Python file."
3. **Apply patch** — overwrite `test_file_path` with the LLM response.
4. **Re-run** — `docker exec` → `pytest tests/test_generated.py -v`.
5. **Evaluate** — if `pytest` exits 0, mark as healed and stop.

## Constraints
- Never modify source code of the project under test.
- Only modify the generated test file.
- If the failure log indicates a missing dependency (e.g. `ModuleNotFoundError`),
  first try `pip install <module>` inside the container before patching the test.
- Append a `# healed: attempt N` comment at the top of the patched file.

## Implementation reference
`tools/skill_runner.py` → `SkillRunner._self_healing()`