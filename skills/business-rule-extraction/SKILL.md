# Skill: business-rule-extraction

## Purpose
Analyse the source code of a software project and produce a structured
**Business Requirements Document (BRD)** in Markdown.

## Inputs
| Parameter        | Type   | Description                                         |
|------------------|--------|-----------------------------------------------------|
| `repo_path`      | string | Local path to the cloned repository                 |
| `container_name` | string | Running Docker container (for executing build steps)|
| `report_dir`     | string | Directory where `brd.md` will be written            |

## Outputs
- `{report_dir}/brd.md` — Markdown BRD document
- Returns the full BRD text as a string

## BRD Sections
1. **Project Overview** — name, purpose, target users, tech stack
2. **Core Modules & Responsibilities** — list each module / package with a
   one-paragraph description of what it does
3. **Key Business Rules & Invariants** — numbered list of rules that the code
   enforces (e.g. "Request IDs must be globally unique", "Connections are
   pooled with max size N")
4. **Data Models** — key structs / classes / schemas with field descriptions
5. **External Interfaces / APIs** — RPC methods, REST endpoints, message queues
6. **Non-Functional Requirements** — observed performance targets, error
   handling patterns, security assumptions

## Steps
1. Scan the repository for source files (`.py`, `.cpp`, `.h`, `.go`, `.java`,
   `.ts`, `.js`, `.rs`).  Collect up to 20 representative files, preferring
   files in `src/`, `lib/`, `core/`, or the repo root.
2. Read the first 800 characters of each file to build a context window.
3. Also read `README.md` (or `README.rst`) if present.
4. Construct a prompt containing all snippets and send to the LLM
   (`gpt-4o` by default).
5. Write the LLM response to `{report_dir}/brd.md`.

## Error handling
- If the LLM call fails, retry once with a truncated prompt (max 4 000 tokens).
- Log token usage to `{report_dir}/test_logs/brd-extraction.log`.

## Implementation reference
`tools/skill_runner.py` → `SkillRunner._business_rule_extraction()`