# Skill: test-code-generation

## Purpose
Convert test scenarios into executable **pytest** integration-test code that
can be run inside the Docker container against the target project.

## Inputs
| Parameter           | Type   | Description                                         |
|---------------------|--------|-----------------------------------------------------|
| `scenarios_content` | string | Full Markdown text of the test scenarios document   |
| `report_dir`        | string | Directory where `tests/test_generated.py` is written|
| `repo_path`         | string | Local clone path (used to read source for context)  |

## Outputs
- `{report_dir}/tests/test_generated.py` — pytest test file
- Returns the path to the `tests/` directory

## Code Generation Rules
1. **One function per scenario** — function name format: `test_ts_<NNN>_<slug>`.
2. **Docstring** — first line is the scenario title; subsequent lines are the steps.
3. **Fixtures** — define a session-scoped `project_root` fixture pointing to
   `/workspace` inside the container.
4. **Interaction style** — prefer `subprocess.run` for CLI-based projects;
   `requests` for HTTP APIs; direct Python imports if the project is a library.
5. **Assertions** — every test must have at least one `assert` statement.
6. **Marks** — use `@pytest.mark.slow` for tests expected to take > 5 s;
   `@pytest.mark.error_path` for error-condition tests.
7. **No hardcoded paths** — use the `project_root` fixture.

## Steps
1. Read the test scenarios Markdown.
2. Read up to 10 source snippets from the repo for API/interface context.
3. Prompt the LLM to generate the full pytest file.
4. Strip Markdown code fences from the response.
5. Write to `{report_dir}/tests/test_generated.py`.
6. Also write a minimal `conftest.py` with the `project_root` fixture.

## Error handling
- Validate that the generated file parses as Python (`ast.parse`); if not,
  re-prompt with the syntax error message.

## Implementation reference
`tools/skill_runner.py` → `SkillRunner._test_code_generation()`