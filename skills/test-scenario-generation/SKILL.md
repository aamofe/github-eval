# Skill: test-scenario-generation

## Purpose
Transform a Business Requirements Document into a comprehensive, structured
set of **test scenarios** covering functional, edge-case, and error-path
behaviours.

## Inputs
| Parameter       | Type   | Description                                        |
|-----------------|--------|----------------------------------------------------|
| `brd_content`   | string | Full Markdown text of the BRD                      |
| `report_dir`    | string | Directory where `test_scenarios.md` will be written|

## Outputs
- `{report_dir}/test_scenarios.md` — Markdown test scenario document
- Returns the full document text as a string

## Scenario Document Structure
Each scenario must follow this template:

```
### TS-<NNN>: <Short title>
- **Category**: functional | edge-case | error | performance
- **Preconditions**: <list preconditions>
- **Steps**:
  1. <step>
  2. <step>
- **Expected Result**: <what should happen>
- **Priority**: high | medium | low
```

## Coverage Requirements
Generate at minimum:
- One happy-path scenario per business rule
- One edge-case scenario per data model field that has a constraint
- One error-path scenario per external interface method
- At least 3 scenarios tagged `performance` if non-functional requirements mention latency

## Steps
1. Parse the BRD sections (modules, rules, data models, APIs).
2. For each item, draft one or more scenarios using the template above.
3. Deduplicate overlapping scenarios.
4. Sort by Priority (high → medium → low).
5. Write to `{report_dir}/test_scenarios.md`.

## Error handling
- If BRD content is shorter than 200 characters, log a warning and generate
  generic placeholder scenarios.

## Implementation reference
`tools/skill_runner.py` → `SkillRunner._test_scenario_generation()`