"""
crew.py — CrewAI agents, tasks, smart-skip logic, and EvaluationCrew.

Key fixes vs previous versions:
  1. litellm provider prefix: deepseek-ai/DeepSeek-V3 → openai/deepseek-ai/DeepSeek-V3
     when a custom base_url is set (硅基流动 OpenAI-compat endpoint).
  2. memory=False by default — 硅基流动 has no OpenAI embedding models.
  3. SmartSkipChecker runs BEFORE kickoff:
       • local clone exists       → skip git clone
       • running Docker container → reuse it
       • brd.md exists            → skip BRD extraction
       • tests/ exists            → skip test generation
  4. GitHub push disabled (commented out) — local-only mode.
  5. max_tokens + temperature set to prevent garbled output loops.
"""

import json
import os
import logging
import subprocess
import shutil
from pathlib import Path
from datetime import datetime

from crewai import Agent, Task, Crew, Process, LLM
from crewai.tools import tool

from tools.docker_tools import DockerTools
from tools.github_tools import GithubTools
from tools.skill_runner import SkillRunner
from tools.opentest_wrapper import OpentestWrapper
from tools.executor import TestExecutor
from tools.report_builder import ReportBuilder

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# litellm provider normalisation
# ---------------------------------------------------------------------------

def _normalize_model(raw_model: str, base_url: str) -> str:
    """
    When a custom base_url is set (any OpenAI-compat endpoint),
    litellm requires the model string to start with "openai/".

    Known provider prefixes that should NOT be double-prefixed:
        openai/  anthropic/  azure/  huggingface/  ollama/  groq/
        cohere/  mistral/  together/  bedrock/

    HuggingFace-style org/model names (deepseek-ai/X, Qwen/X, …)
    look like they have a provider prefix but don't — prepend "openai/".
    """
    if not base_url:
        return raw_model          # no custom endpoint → let litellm auto-detect

    _KNOWN = {
        "openai", "anthropic", "azure", "huggingface", "ollama",
        "groq", "cohere", "mistral", "together", "bedrock",
        "vertex_ai", "gemini", "replicate", "nlp_cloud",
    }
    parts = raw_model.split("/", 1)
    if len(parts) == 2 and parts[0].lower() in _KNOWN:
        return raw_model          # already correctly prefixed

    return f"openai/{raw_model}"  # wrap for custom OpenAI-compat endpoint


# ---------------------------------------------------------------------------
# EvalContext
# ---------------------------------------------------------------------------

class EvalContext:
    """Run-specific paths and smart-skip flags."""

    def __init__(self, target_repo_url: str) -> None:
        self.target_repo_url = target_repo_url
        parts = target_repo_url.rstrip("/").split("/")
        self.repo_owner = parts[-2]
        self.repo_name  = parts[-1]

        ts = datetime.utcnow().strftime("%Y-%m-%d-%H%M%S")
        self.run_id           = f"{self.repo_name}/{ts}"
        self.local_clone_path = Path(f"./tmp/{self.repo_name}")
        self.report_dir       = Path(f"./reports/{self.repo_name}/{ts}")
        self.container_name   = f"eval-{self.repo_name}-{ts.replace('-','')}"

        # smart-skip flags (set by SmartSkipChecker)
        self.skip_clone      : bool       = False
        self.reuse_container : bool       = False
        self.skip_brd        : bool       = False
        self.skip_testgen    : bool       = False
        self.prior_report_dir: Path | None = None


# ---------------------------------------------------------------------------
# SmartSkipChecker
# ---------------------------------------------------------------------------

class SmartSkipChecker:
    """Inspects local state before the crew starts and sets skip flags."""

    def __init__(self, ctx: EvalContext) -> None:
        self.ctx = ctx

    def run(self) -> None:
        self._check_clone()
        self._check_container()
        self._check_prior_reports()
        self._print_summary()

    def _check_clone(self) -> None:
        p = self.ctx.local_clone_path
        if p.exists() and any(p.iterdir()):
            logger.info("⏭  SKIP clone — local copy found: %s", p)
            self.ctx.skip_clone = True
        else:
            logger.info("🔄 Will clone → %s", p)

    def _check_container(self) -> None:
        try:
            out = subprocess.run(
                ["docker", "ps", "--format", "{{.Names}}"],
                capture_output=True, text=True, timeout=10,
            ).stdout
            for name in out.splitlines():
                if name.startswith(f"eval-{self.ctx.repo_name}-"):
                    logger.info("⏭  REUSE container: %s", name)
                    self.ctx.reuse_container = True
                    self.ctx.container_name = name
                    return
        except Exception:
            pass
        logger.info("🔄 Will create container: %s", self.ctx.container_name)

    def _check_prior_reports(self) -> None:
        base = Path(f"./reports/{self.ctx.repo_name}")
        if not base.exists():
            return
        runs = sorted([d for d in base.iterdir() if d.is_dir()], reverse=True)
        if not runs:
            return
        latest = runs[0]
        self.ctx.prior_report_dir = latest
        logger.info("📂 Previous report: %s", latest)
        if (latest / "brd.md").exists():
            logger.info("⏭  SKIP BRD — reusing %s/brd.md", latest)
            self.ctx.skip_brd = True
        if (latest / "tests" / "test_generated.py").exists():
            logger.info("⏭  SKIP testgen — reusing %s/tests/", latest)
            self.ctx.skip_testgen = True

    def _print_summary(self) -> None:
        c = self.ctx
        logger.info(
            "Smart-skip | clone=%s  container=%s  brd=%s  tests=%s  prior=%s",
            "SKIP" if c.skip_clone      else "run",
            "REUSE" if c.reuse_container else "new",
            "SKIP" if c.skip_brd        else "run",
            "SKIP" if c.skip_testgen    else "run",
            c.prior_report_dir or "none",
        )


# ---------------------------------------------------------------------------
# @tool wrappers
# ---------------------------------------------------------------------------

@tool("clone_repository")
def clone_repository_tool(repo_url: str) -> str:
    """Clone a GitHub repository to ./tmp/<name>. Skips automatically if already present."""
    dest = Path(f"./tmp/{repo_url.rstrip('/').split('/')[-1]}")
    if dest.exists() and any(dest.iterdir()):
        logger.info("clone_repository_tool: local copy exists, skipping.")
        return str(dest)
    gh = GithubTools()
    gh.clone_repo(repo_url, dest)
    return str(dest)


@tool("ensure_docker_container")
def ensure_docker_container_tool(repo_name: str, clone_path: str) -> str:
    """
    Return a running Docker container for the repo.
    Reuses an existing eval-<repo_name>-* container; otherwise creates one.
    Returns: container_name=<name>
    """
    try:
        out = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=10,
        ).stdout
        for name in out.splitlines():
            if name.startswith(f"eval-{repo_name}-"):
                logger.info("Reusing existing container: %s", name)
                return f"container_name={name}"
    except Exception:
        pass
    docker = DockerTools()
    ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    container_name = f"eval-{repo_name}-{ts}"
    docker.create_container(container_name, clone_path)
    return f"container_name={container_name}"


@tool("run_command_in_container")
def run_command_in_container_tool(container_name: str, command: str) -> str:
    """Run a shell command inside the named Docker container."""
    return DockerTools().run_command(container_name, command)


@tool("destroy_docker_container")
def destroy_docker_container_tool(container_name: str) -> str:
    """Stop and remove the named Docker container."""
    DockerTools().destroy_container(container_name)
    return f"Container {container_name} destroyed."


@tool("run_skill")
def run_skill_tool(skill_name: str, params_json: str) -> str:
    """
    Execute a named skill: env-setup, business-rule-extraction,
    test-scenario-generation, test-code-generation, self-healing.
    params_json must be a valid JSON object string.
    """
    runner = SkillRunner()
    params = json.loads(params_json) if params_json.strip() else {}
    return runner.run_skill(skill_name, **params)

@tool("execute_tests")
def execute_tests_tool(
    tests_dir: str,
    report_dir: str,
    target_repo_url: str,
    container_name: str | None = None,   # 可选，忽略
) -> str:
    """
    Full test cycle: copy tests into container → pytest → self-healing → opentest → build evaluation_report.md.
    The `container_name` parameter is ignored; the tool automatically finds or creates a suitable container.
    Returns JSON summary: {passed, failed, errors, coverage_pct}.
    """
    import subprocess
    import json
    from datetime import datetime
    from pathlib import Path
    from tools.docker_tools import DockerTools
    from tools.executor import TestExecutor

    repo_name = target_repo_url.rstrip("/").split("/")[-1]
    clone_path = Path(f"./tmp/{repo_name}").resolve()
    tests_path = Path(tests_dir)

    def get_container():
        out = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=10
        ).stdout
        for name in out.splitlines():
            if name.startswith(f"eval-{repo_name}-"):
                return name
        docker = DockerTools()
        ts = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        new_name = f"eval-{repo_name}-{ts}"
        docker.create_container(new_name, str(clone_path))
        return new_name

    try:
        container = get_container()
        logger.info("Using container: %s", container)
    except Exception as e:
        error_json = {"error": f"Container creation failed: {e}", "passed": 0, "failed": 0, "errors": [str(e)], "coverage_pct": 0}
        return json.dumps(error_json)

    if not tests_path.exists():
        error_json = {"error": f"Tests directory not found: {tests_dir}", "passed": 0, "failed": 0, "errors": [], "coverage_pct": 0}
        return json.dumps(error_json)

    try:
        summary = TestExecutor().execute(
            container_name=container,
            tests_dir=str(tests_path),
            report_dir=report_dir,
            target_repo_url=target_repo_url,
        )
    except Exception as e:
        logger.exception("Test execution failed")
        summary = {"error": str(e), "passed": 0, "failed": 0, "errors": [str(e)], "coverage_pct": 0}

    return json.dumps(summary)    

@tool("push_report_to_github")
def push_report_to_github_tool(source_dir: str, run_id: str) -> str:
    """Push the evaluation report directory to the configured REPORT_REPO_URL on GitHub."""
    report_repo_url = os.getenv("REPORT_REPO_URL", "").strip()
    if not report_repo_url:
        return "SKIPPED: REPORT_REPO_URL not set in .env"
    gh = GithubTools()
    commit_msg = f"chore: eval report {run_id}"
    url = gh.push_report(report_repo_url, source_dir, run_id, commit_msg)
    return f"Report pushed → {url}"


# ---------------------------------------------------------------------------
# EvaluationCrew
# ---------------------------------------------------------------------------

class EvaluationCrew:
    """Orchestrates the five-agent evaluation pipeline."""

    def __init__(self) -> None:
        self._raw_model = os.getenv("OPENAI_MODEL_NAME", "gpt-4o")
        self._base_url  = os.getenv("OPENAI_API_BASE", "").strip()
        self._api_key   = os.environ["OPENAI_API_KEY"]
        self._llm       = self._make_llm()

    # ------------------------------------------------------------------
    # LLM factory
    # ------------------------------------------------------------------

    def _make_llm(self) -> LLM:
        """
        Build the CrewAI LLM with the correct litellm model string.

        FIX: model names like 'deepseek-ai/DeepSeek-V3' are HuggingFace-style
        org/model names, NOT litellm provider prefixes.  When a custom base_url
        is set we must prepend 'openai/' so litellm routes to that endpoint.
        """
        model = _normalize_model(self._raw_model, self._base_url)
        kwargs: dict = {
            "model":       model,
            "api_key":     self._api_key,
            "max_tokens":  int(os.getenv("LLM_MAX_TOKENS",  "4096")),
            "temperature": float(os.getenv("LLM_TEMPERATURE", "0.1")),
        }
        if self._base_url:
            kwargs["base_url"] = self._base_url
        logger.info(
            "LLM configured | raw=%s  normalized=%s  base_url=%s",
            self._raw_model, model, self._base_url or "(OpenAI official)",
        )
        return LLM(**kwargs)

    # ------------------------------------------------------------------
    # Agent factories
    # ------------------------------------------------------------------

    def _environment_agent(self) -> Agent:
        return Agent(
            role="Environment Setup Specialist",
            goal="Clone the repo and prepare an isolated Docker container.",
            backstory=(
                "Expert DevOps engineer. You detect language/build systems and "
                "spin up reproducible Docker environments quickly."
            ),
            tools=[clone_repository_tool, ensure_docker_container_tool,
                   run_command_in_container_tool, run_skill_tool],
            llm=self._llm, verbose=True, allow_delegation=False,
        )

    def _analyzer_agent(self) -> Agent:
        return Agent(
            role="Business Rule Analyst",
            goal="Analyse source code and produce a comprehensive BRD.",
            backstory=(
                "Senior software architect skilled at extracting business logic, "
                "APIs, data models, and invariants from any codebase."
            ),
            tools=[run_command_in_container_tool, run_skill_tool],
            llm=self._llm, verbose=True, allow_delegation=False,
        )

    def _testgen_agent(self) -> Agent:
        return Agent(
            role="Test Generation Engineer",
            goal="Turn the BRD into exhaustive pytest integration tests.",
            backstory=(
                "QA automation expert producing robust pytest suites covering "
                "happy paths, edge cases, and error conditions."
            ),
            tools=[run_skill_tool],
            llm=self._llm, verbose=True, allow_delegation=False,
        )

    def _executor_agent(self) -> Agent:
        return Agent(
            role="Test Execution & Self-Healing Engineer",
            goal="Run tests, capture results, auto-repair failures (max 3 tries).",
            backstory=(
                "Build engineer who runs CI pipelines, analyses failure logs, "
                "and applies targeted patches to test code."
            ),
            tools=[execute_tests_tool, run_command_in_container_tool, run_skill_tool],
            llm=self._llm, verbose=True, allow_delegation=False,
        )

    def _reporter_agent(self) -> Agent:
        return Agent(
            role="Evaluation Reporter",
            goal="Confirm the report file exists and clean up the Docker container.",
            backstory=(
                "Technical writer who verifies evaluation reports are complete "
                "and reliably cleans up resources after each run."
            ),
            tools=[destroy_docker_container_tool],   # push is handled by main.py CLI
            llm=self._llm, verbose=True, allow_delegation=False,
        )

    # ------------------------------------------------------------------
    # Task factory
    # ------------------------------------------------------------------

    def _make_tasks(self, ctx: EvalContext,
                    env_a, ana_a, tgen_a, exec_a, rep_a,
                    user_query: str | None = None) -> list[Task]:

        # Build a reusable query note inserted into relevant tasks
        if user_query:
            query_note = (
                f"\n⭐ USER FOCUS: The user specifically asked: \"{user_query}\"\n"
                "   Prioritise this topic in your analysis and outputs.\n"
            )
        else:
            query_note = ""

        # ---- env task ------------------------------------------------
        skip_clone_note = (
            f"NOTE: Local clone already exists at '{ctx.local_clone_path}'. "
            "Use it directly — do NOT re-clone.\n"
            if ctx.skip_clone else ""
        )
        reuse_container_note = (
            f"NOTE: Container '{ctx.container_name}' is already running. "
            "Use it directly — do NOT create a new one.\n"
            if ctx.reuse_container else ""
        )
        t_env = Task(
            description=(
                f"{skip_clone_note}{reuse_container_note}"
                f"1. Ensure repo is cloned to '{ctx.local_clone_path}'.\n"
                f"2. Ensure Docker container '{ctx.container_name}' is running "
                f"   with '{ctx.local_clone_path}' mounted at /workspace.\n"
                f"3. Run 'env-setup' skill: "
                f'{{"repo_path": "{ctx.local_clone_path}", '
                f'"container_name": "{ctx.container_name}", '
                f'"report_dir": "{ctx.report_dir}"}}.\n'
                "4. Verify: run 'echo container_ok' in the container.\n"
                "5. Return: container_name=<name>,clone_path=<path>"
            ),
            expected_output="container_name=<name>,clone_path=<path>",
            agent=env_a,
        )

        # ---- BRD task ------------------------------------------------
        brd_note = ""
        if ctx.skip_brd and ctx.prior_report_dir:
            brd_note = (
                f"NOTE: BRD already exists at '{ctx.prior_report_dir}/brd.md'. "
                f"Copy it to '{ctx.report_dir}/brd.md' and return its content. "
                "Skip the extraction skill.\n"
            )
        t_analyze = Task(
            description=(
                f"{brd_note}"
                f"{query_note}"
                "1. Run 'business-rule-extraction' skill (skip if noted above).\n"
                "   Pass params as JSON: "
                f'{{ "repo_path": "{ctx.local_clone_path}", '
                f'"report_dir": "{ctx.report_dir}", '
                f'"container_name": "{ctx.container_name}" }}\n'
                f"2. Ensure '{ctx.report_dir}/brd.md' exists with valid content.\n"
                "3. Return the full BRD content."
            ),
            expected_output="BRD Markdown content.",
            agent=ana_a, context=[t_env],
        )

        # ---- test-gen task -------------------------------------------
        testgen_note = ""
        if ctx.skip_testgen and ctx.prior_report_dir:
            testgen_note = (
                f"NOTE: Tests already exist at '{ctx.prior_report_dir}/tests/'. "
                f"Copy them to '{ctx.report_dir}/tests/' and return that path. "
                "Skip generation.\n"
            )
        t_testgen = Task(
            description=(
                f"{testgen_note}"
                f"{query_note}"
                "1. Run 'test-scenario-generation' skill with params:\n"
                f'   {{ "brd_content": "<BRD from previous task>", "report_dir": "{ctx.report_dir}" }}\n'
                f"   Save to '{ctx.report_dir}/test_scenarios.md'.\n"
                "2. Run 'test-code-generation' skill with params:\n"
                f'   {{ "scenarios_content": "<scenarios text>", '
                f'"report_dir": "{ctx.report_dir}", '
                f'"repo_path": "{ctx.local_clone_path}" }}\n'
                f"   Save to '{ctx.report_dir}/tests/'.\n"
                "3. Return the tests directory path."
            ),
            expected_output=f"{ctx.report_dir}/tests/",
            agent=tgen_a, context=[t_analyze],
        )

        # ---- execute task --------------------------------------------
        t_execute = Task(
            description=(
                "Call the 'execute_tests' tool with the following parameters:\n"
                f"  - tests_dir      = '{ctx.report_dir}/tests'\n"
                f"  - report_dir     = '{ctx.report_dir}'\n"
                f"  - target_repo_url = '{ctx.target_repo_url}'\n"
                f"  - container_name = 'auto'   (any string, tool will ignore it)\n"
                "After the tool returns, **immediately output the JSON string as your Final Answer**."
            ),
            expected_output='{"passed": N, "failed": N, "errors": [...], "coverage_pct": X}',
            agent=exec_a,
            context=[t_testgen],
        )

        # ---- report task — local confirmation + container cleanup ----
        prior_note = ""
        if ctx.prior_report_dir and (ctx.prior_report_dir / "evaluation_report.md").exists():
            prior_note = (
                f"NOTE: A previous report exists at "
                f"'{ctx.prior_report_dir}/evaluation_report.md'. "
                "Add a 'Changes Since Last Run' section comparing results.\n"
            )
        t_report = Task(
            description=(
                f"{prior_note}"
                f"1. Confirm '{ctx.report_dir}/evaluation_report.md' exists. "
                "   If missing, write a brief summary from the test results.\n"
                f"2. Destroy the Docker container '{ctx.container_name}'.\n"
                f"3. Return the local path: '{ctx.report_dir}/evaluation_report.md'\n"
                "   (GitHub push is handled separately by the CLI — do NOT call push tool.)"
            ),
            expected_output=f"Local report path: {ctx.report_dir}/evaluation_report.md",
            agent=rep_a, context=[t_analyze, t_execute],
        )

        return [t_env, t_analyze, t_testgen, t_execute, t_report]

    # ------------------------------------------------------------------
    # Seed artefacts from prior run
    # ------------------------------------------------------------------

    @staticmethod
    def _seed_from_prior(ctx: EvalContext) -> None:
        prior = ctx.prior_report_dir
        dest  = ctx.report_dir
        for src, name in [
            (prior / "brd.md",            "brd.md"),
            (prior / "test_scenarios.md", "test_scenarios.md"),
        ]:
            if src.exists() and ctx.skip_brd:
                dst = dest / name
                if not dst.exists():
                    shutil.copy2(src, dst)
                    logger.info("Seeded %s from prior run", name)
        tests_src = prior / "tests"
        tests_dst = dest / "tests"
        if tests_src.exists() and ctx.skip_testgen and not tests_dst.exists():
            shutil.copytree(tests_src, tests_dst)
            logger.info("Seeded tests/ from prior run")

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(self, target_repo_url: str, user_query: str | None = None) -> str:
        """
        Run the full evaluation pipeline.

        Args:
            target_repo_url: GitHub repository URL to evaluate.
            user_query:      Optional free-text question / focus area from the
                             user (e.g. "重点分析线程安全" or "focus on error handling").
                             Injected into BRD, test-gen, and execute task
                             descriptions so every agent is aware of it.
        """
        ctx = EvalContext(target_repo_url)
        ctx.report_dir.mkdir(parents=True, exist_ok=True)
        (ctx.report_dir / "test_logs").mkdir(parents=True, exist_ok=True)

        # Expose ctx so main.py can read report_dir / run_id after kickoff
        self._last_ctx = ctx

        # ---- smart-skip pre-checks -----------------------------------
        checker = SmartSkipChecker(ctx)
        checker.run()
        if ctx.prior_report_dir:
            self._seed_from_prior(ctx)

        # ---- agents & tasks ------------------------------------------
        env_a  = self._environment_agent()
        ana_a  = self._analyzer_agent()
        tgen_a = self._testgen_agent()
        exec_a = self._executor_agent()
        rep_a  = self._reporter_agent()
        tasks  = self._make_tasks(ctx, env_a, ana_a, tgen_a, exec_a, rep_a,
                                  user_query=user_query)

        # ---- memory: OFF by default ----------------------------------
        use_memory = os.getenv("CREWAI_MEMORY", "false").lower() == "true"
        crew_kwargs: dict = {
            "agents":  [env_a, ana_a, tgen_a, exec_a, rep_a],
            "tasks":   tasks,
            "process": Process.sequential,
            "verbose": True,
            "memory":  use_memory,
        }
        if use_memory:
            embed_model = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
            crew_kwargs["embedder"] = {
                "provider": "openai",
                "config": {
                    "model":    embed_model,
                    "api_key":  self._api_key,
                    **({"api_base": self._base_url} if self._base_url else {}),
                },
            }

        crew = Crew(**crew_kwargs)
        logger.info(
            "Kickoff | repo=%s  run_id=%s  memory=%s  model=%s  query=%s",
            target_repo_url, ctx.run_id, use_memory,
            _normalize_model(self._raw_model, self._base_url),
            f'"{user_query}"' if user_query else "(none)",
        )
        result = crew.kickoff(inputs={
            "target_repo_url": target_repo_url,
            "repo_name":       ctx.repo_name,
            "container_name":  ctx.container_name,
            "report_dir":      str(ctx.report_dir),
            "run_id":          ctx.run_id,
            "user_query":      user_query or "",
        })
        return str(result)