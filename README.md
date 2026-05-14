# GitHub Project Auto-Evaluation System

An AI-powered pipeline built on **CrewAI** that automatically:

1. Clones any GitHub repository into an isolated Docker container
2. Extracts business rules (BRD) from the source code
3. Generates pytest integration tests from those rules
4. Executes the tests with self-healing (up to 3 LLM-assisted repair cycles)
5. Publishes a structured evaluation report to a dedicated GitHub repository

---

## Prerequisites

| Tool | Version | Notes |
|------|---------|-------|
| Python | 3.10+ | |
| Docker | 24+ | daemon must be running |
| Node.js + npm | 18+ | for `opentest-skill` |
| Git | any modern | must be on `$PATH` |

---

## Quick Start

### 1. Clone this project

```bash
git clone https://github.com/aamofe/github-eval.git
cd github-eval
```

### 2. Create a virtual environment and install dependencies

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configure environment variables

```bash
cp .env.example .env
# Edit .env and fill in:
#   GITHUB_TOKEN     — personal access token with repo + write access on the report repo
#   OPENAI_API_KEY   — OpenAI API key
#   REPORT_REPO_URL  — e.g. https://github.com/your-username/ai-evaluation-reports
```

### 4. Create the report repository on GitHub

Create an **empty** public/private repository at the URL you set as `REPORT_REPO_URL`
(just initialise it with a README so it has a `main` branch).

### 5. Run the evaluation

```bash
python main.py https://github.com/Tencent/phxrpc
```

The system will:
- Print progress logs to stdout
- Write artefacts to `./reports/<repo-name>/<timestamp>/`
- Push the report to `REPORT_REPO_URL/<repo-name>/<timestamp>/`

---

## Project Structure

```
github-eval/
├── main.py                          # Entry point
├── crew.py                          # CrewAI agents & tasks
├── requirements.txt
├── .env.example
├── tools/
│   ├── docker_tools.py              # Container lifecycle
│   ├── github_tools.py              # Clone & push
│   ├── skill_runner.py              # Skill dispatcher
│   ├── opentest_wrapper.py          # opentest-skill integration
│   ├── report_builder.py            # Assembles evaluation_report.md
│   └── conftest_template.py         # Copied into generated tests/
├── skills/
│   ├── env-setup/SKILL.md
│   ├── business-rule-extraction/SKILL.md
│   ├── test-scenario-generation/SKILL.md
│   ├── test-code-generation/SKILL.md
│   └── self-healing/SKILL.md
├── reports/                         # Local artefacts (git-ignored)
└── tmp/                             # Cloned repos (git-ignored)
```

---

## Report Repository Layout

After a run, the report repo will contain:

```
ai-evaluation-reports/
└── phxrpc/
    └── 2024-06-01-143022/
        ├── evaluation_report.md     ← main human-readable report
        ├── brd.md                   ← Business Requirements Document
        ├── test_scenarios.md        ← test scenario catalogue
        ├── tests/
        │   ├── conftest.py
        │   └── test_generated.py
        └── test_logs/
            ├── pytest.log
            └── opentest-report.json
```

---

## Configuration Reference

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `GITHUB_TOKEN` | ✅ | — | PAT with `repo` scope |
| `OPENAI_API_KEY` | ✅ | — | OpenAI key |
| `REPORT_REPO_URL` | ✅ | — | Destination for reports |
| `OPENAI_MODEL_NAME` | ❌ | `gpt-4o` | LLM model |
| `DOCKER_BASE_IMAGE` | ❌ | `python:3.10-slim` | Base Docker image |
| `WORK_DIR` | ❌ | `./tmp` | Temp directory for clones |

---

## How Each Agent Works

| Agent | Skill(s) Used | Output |
|-------|--------------|--------|
| **EnvironmentAgent** | `env-setup` | Running Docker container |
| **AnalyzerAgent** | `business-rule-extraction` | `brd.md` |
| **TestGenAgent** | `test-scenario-generation`, `test-code-generation` | `test_scenarios.md`, `tests/` |
| **ExecutorAgent** | `self-healing` + opentest | `test_logs/`, JSON summary |
| **ReporterAgent** | GitHub push | URL of published report |

---

## Troubleshooting

**`Docker daemon is not running`**  
Start Docker Desktop or run `sudo systemctl start docker`.

**`npm: command not found`**  
Install Node.js: https://nodejs.org/en/download — then re-run.

**`GITHUB_TOKEN has insufficient permissions`**  
The PAT needs `repo` scope (Settings → Developer settings → Personal access tokens).

**`OpenAI rate limit`**  
Lower parallelism or switch to `OPENAI_MODEL_NAME=gpt-3.5-turbo` for cheaper runs.

---

## Extending the System

- **Add a new skill**: create `skills/<name>/SKILL.md` and add a method to
  `SkillRunner` in `tools/skill_runner.py`.
- **Add a new agent**: define it in `crew.py` and wire it into `_make_tasks`.
- **Use a different LLM**: CrewAI supports Anthropic Claude, Mistral, etc. —
  set the `llm` parameter on each `Agent` instance.

---

## License

MIT