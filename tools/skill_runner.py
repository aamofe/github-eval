"""
tools/skill_runner.py — Executes named Skills by dispatching to Python
implementations.  Each Skill has a SKILL.md descriptor in skills/<name>/
and a corresponding Python function here.

Skill names:
  business-rule-extraction
  test-scenario-generation
  test-code-generation
  env-setup
  self-healing
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
def _normalize_model(raw_model: str, base_url: str) -> str:
    """Same as in crew.py — add 'openai/' prefix for custom endpoints."""
    if not base_url:
        return raw_model
    known = {"openai","anthropic","azure","huggingface","ollama","groq","cohere","mistral","together","bedrock"}
    parts = raw_model.split("/", 1)
    if len(parts) == 2 and parts[0].lower() in known:
        return raw_model
    return f"openai/{raw_model}"

class SkillRunner:
    """Maps skill names to Python implementations."""

    SKILL_DIR = Path(__file__).parent.parent / "skills"

    def _llm_completion(self, prompt: str, max_tokens: int = 4096, temperature: float = None) -> str:
        import litellm
        raw_model = os.getenv("OPENAI_MODEL_NAME", "deepseek-ai/DeepSeek-V3")
        base_url  = os.getenv("OPENAI_API_BASE", "").strip()
        api_key   = os.environ["OPENAI_API_KEY"]
        model     = _normalize_model(raw_model, base_url)

        if temperature is None:
            temperature = float(os.getenv("LLM_TEMPERATURE", "0.1"))

        response = litellm.completion(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            api_key=api_key,
            api_base=base_url if base_url else None,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        return response.choices[0].message.content
    # @staticmethod
    # def _openai_client():
    #     """
    #     Return an openai.OpenAI client that respects OPENAI_API_BASE.
    #     This lets any OpenAI-compatible provider (e.g. 硅基流动) work
    #     without code changes — just set the env var.
    #     """
    #     import openai
    #     kwargs: dict = {"api_key": os.environ["OPENAI_API_KEY"]}
    #     base_url = os.getenv("OPENAI_API_BASE", "").strip()
    #     if base_url:
    #         kwargs["base_url"] = base_url
    #     return openai.OpenAI(**kwargs)

    def run_skill(self, skill_name: str, **kwargs: Any) -> str:
        """
        Dispatch to the appropriate skill implementation.
        Returns a string result (usually JSON or Markdown text).
        """
        dispatch = {
            "env-setup": self._env_setup,
            "business-rule-extraction": self._business_rule_extraction,
            "test-scenario-generation": self._test_scenario_generation,
            "test-code-generation": self._test_code_generation,
            "self-healing": self._self_healing,
        }
        if skill_name not in dispatch:
            raise ValueError(f"Unknown skill '{skill_name}'. Available: {list(dispatch)}")
        logger.info("Running skill '%s' with params: %s", skill_name, list(kwargs))
        return dispatch[skill_name](**kwargs)

    # ------------------------------------------------------------------
    # env-setup
    # ------------------------------------------------------------------

    def _env_setup(
        self,
        repo_path: str,
        container_name: str,
        report_dir: str,
        **_: Any,
    ) -> str:
        """
        Detect repo language/build system and ensure the container has
        the right packages installed.
        """
        from tools.docker_tools import DockerTools
        repo = Path(repo_path)
        docker = DockerTools()

        # Detect language hints
        hints = self._detect_language(repo)
        logger.info("Language hints for %s: %s", repo.name, hints)

        # Install language-specific extras
        install_cmds = self._build_install_commands(hints)
        for cmd in install_cmds:
            try:
                docker.run_command(container_name, cmd, timeout=180)
            except Exception as exc:
                logger.warning("Install step failed (continuing): %s", exc)

        Path(report_dir).mkdir(parents=True, exist_ok=True)
        (Path(report_dir) / "test_logs").mkdir(parents=True, exist_ok=True)

        result = {
            "status": "ok",
            "container_name": container_name,
            "repo_path": repo_path,
            "detected_hints": hints,
        }
        return json.dumps(result)

    @staticmethod
    def _detect_language(repo: Path) -> list[str]:
        hints: list[str] = []
        checks = {
            "cmake": ["CMakeLists.txt"],
            "autoconf": ["configure.ac", "configure.in"],
            "make": ["Makefile"],
            "python": ["setup.py", "pyproject.toml", "requirements.txt"],
            "nodejs": ["package.json"],
            "java": ["pom.xml", "build.gradle"],
            "go": ["go.mod"],
            "rust": ["Cargo.toml"],
            "cpp": ["*.cpp", "*.cc", "*.cxx", "*.h", "*.hpp"],
        }
        for hint, patterns in checks.items():
            for pattern in patterns:
                if list(repo.rglob(pattern)):
                    hints.append(hint)
                    break
        return hints

    @staticmethod
    def _build_install_commands(hints: list[str]) -> list[str]:
        cmds: list[str] = []
        if "cmake" in hints or "cpp" in hints:
            cmds.append("apt-get install -y --no-install-recommends cmake g++ make libssl-dev 2>/dev/null || true")
        if "autoconf" in hints:
            cmds.append("apt-get install -y --no-install-recommends autoconf automake libtool 2>/dev/null || true")
        if "python" in hints:
            cmds.append("pip install -r /workspace/requirements.txt 2>/dev/null || true")
        if "nodejs" in hints:
            cmds.append("curl -fsSL https://deb.nodesource.com/setup_20.x | bash - && apt-get install -y nodejs 2>/dev/null || true")
        if "java" in hints:
            cmds.append("apt-get install -y --no-install-recommends default-jdk 2>/dev/null || true")
        if "go" in hints:
            cmds.append("apt-get install -y --no-install-recommends golang 2>/dev/null || true")
        return cmds

    # ------------------------------------------------------------------
    # business-rule-extraction
    # ------------------------------------------------------------------

    def _business_rule_extraction(self, **kwargs) -> str:
        # 兼容参数名：repo_path 或 clone_path
        repo_path = kwargs.get('repo_path') or kwargs.get('clone_path')
        if not repo_path:
            raise ValueError("Missing 'repo_path' (or 'clone_path')")
        report_dir = kwargs.get('report_dir')
        if not report_dir:
            raise ValueError("Missing 'report_dir'")
        container_name = kwargs.get('container_name', '')
        # 其余逻辑不变
        ...
        """
        Use the LLM (via OpenAI) to read representative source files and
        extract business rules into a BRD Markdown document.
        """
        import openai

        repo = Path(repo_path)
        snippets = self._gather_source_snippets(repo, max_files=20, max_chars=800)
        prompt = (
            "You are a senior software architect.\n"
            "Analyse the following source code snippets from a software project "
            "and produce a **Business Requirements Document (BRD)** in Markdown.\n\n"
            "Include these sections:\n"
            "1. Project Overview\n"
            "2. Core Modules & Responsibilities\n"
            "3. Key Business Rules & Invariants\n"
            "4. Data Models\n"
            "5. External Interfaces / APIs\n"
            "6. Non-Functional Requirements (performance, security, etc.)\n\n"
            "Source snippets:\n\n"
            + snippets
        )

        brd = self._llm_completion(prompt, max_tokens=4096)

        brd_path = Path(report_dir) / "brd.md"
        brd_path.parent.mkdir(parents=True, exist_ok=True)
        brd_path.write_text(brd, encoding="utf-8")
        logger.info("BRD written to %s (%d chars)", brd_path, len(brd))
        return brd

    @staticmethod
    def _gather_source_snippets(
        repo: Path, max_files: int = 20, max_chars: int = 800
    ) -> str:
        extensions = {".py", ".cpp", ".cc", ".h", ".go", ".java", ".ts", ".js", ".rs"}
        files: list[Path] = []
        for ext in extensions:
            files.extend(repo.rglob(f"*{ext}"))
            if len(files) >= max_files:
                break
        files = files[:max_files]

        parts: list[str] = []
        for f in files:
            try:
                content = f.read_text(errors="replace")[:max_chars]
                parts.append(f"### {f.relative_to(repo)}\n```\n{content}\n```")
            except Exception:
                pass
        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # test-scenario-generation
    # ------------------------------------------------------------------

    def _test_scenario_generation(self, **kwargs) -> str:
        brd_content = kwargs.get('brd_content')
        report_dir = kwargs.get('report_dir')
        if not brd_content or not report_dir:
            raise ValueError("Missing 'brd_content' or 'report_dir'")
        
        prompt = (
            "You are a QA engineer. Given the following BRD, produce a comprehensive "
            "**Test Scenarios document** in Markdown.\n\n"
            "For each scenario include: ID, Description, Preconditions, Steps, Expected Result.\n"
            "Cover: happy paths, edge cases, error conditions, boundary values.\n\n"
            f"BRD:\n{brd_content[:6000]}"
        )
        scenarios = self._llm_completion(prompt, max_tokens=4096)

        out = Path(report_dir) / "test_scenarios.md"
        out.write_text(scenarios, encoding="utf-8")
        logger.info("Test scenarios written to %s", out)
        return scenarios

    # ------------------------------------------------------------------
    # test-code-generation
    # ------------------------------------------------------------------

    def _test_code_generation(self, **kwargs) -> str:
        scenarios_content = kwargs.get('scenarios_content')
        report_dir = kwargs.get('report_dir')
        repo_path = kwargs.get('repo_path') or kwargs.get('clone_path')
        if not scenarios_content or not report_dir or not repo_path:
            raise ValueError("Missing 'scenarios_content', 'report_dir' or 'repo_path'")

        repo = Path(repo_path)
        src_snippets = self._gather_source_snippets(repo, max_files=10, max_chars=600)

        prompt = (
            "You are a Python test automation engineer.\n"
            "Generate a complete pytest test suite (one or more .py files) based on "
            "the test scenarios below.\n"
            "- Use pytest fixtures for setup/teardown.\n"
            "- Mark slow tests with @pytest.mark.slow.\n"
            "- Each test function must have a docstring explaining the scenario.\n"
            "- Use subprocess or HTTP requests to interact with the system under test.\n"
            "- Return ONLY valid Python code, no explanations.\n\n"
            f"Test scenarios:\n{scenarios_content[:3000]}\n\n"
            f"Relevant source snippets:\n{src_snippets}"
        )
        test_code = self._llm_completion(prompt, max_tokens=4096)

        # Strip possible markdown fences
        if "```python" in test_code:
            test_code = test_code.split("```python", 1)[1].split("```")[0]
        elif "```" in test_code:
            test_code = test_code.split("```", 1)[1].split("```")[0]

        tests_dir = Path(report_dir) / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        test_file = tests_dir / "test_generated.py"

        import ast as _ast
        try:
            _ast.parse(test_code)
        except SyntaxError as syn_err:
            logger.warning("Generated test code has syntax errors: %s — re-prompting", syn_err)
            fix_prompt = (
                f"The following Python code has a syntax error: {syn_err}\n"
                "Return the corrected Python code only, no explanations.\n\n"
                f"{test_code}"
            )
            test_code = self._llm_completion(fix_prompt, max_tokens=4096)
            for fence in ("```python", "```"):
                if fence in test_code:
                    test_code = test_code.split(fence, 1)[1].split("```")[0]
                    break

        test_file.write_text(test_code, encoding="utf-8")

        conftest_template = Path(__file__).parent / "conftest_template.py"
        if conftest_template.exists():
            (tests_dir / "conftest.py").write_text(
                conftest_template.read_text(encoding="utf-8"), encoding="utf-8"
            )

        logger.info("Test code written to %s", test_file)
        return str(tests_dir)

    # ------------------------------------------------------------------
    # self-healing
    # ------------------------------------------------------------------

    def _self_healing(self, **kwargs) -> str:
        failure_log = kwargs.get('failure_log')
        test_file_path = kwargs.get('test_file_path')
        container_name = kwargs.get('container_name')
        max_retries = kwargs.get('max_retries', 3)
        if not failure_log or not test_file_path or not container_name:
            raise ValueError("Missing required parameters")

        from tools.docker_tools import DockerTools
        docker = DockerTools()
        test_path = Path(test_file_path)

        for attempt in range(1, max_retries + 1):
            logger.info("Self-healing attempt %d/%d", attempt, max_retries)
            original_code = test_path.read_text(encoding="utf-8")

            prompt = (
                "You are a QA engineer fixing a broken pytest test file.\n"
                "Given the FAILURE LOG and CURRENT TEST CODE, output a corrected version "
                "of the test code that will pass.\n"
                "Return ONLY the corrected Python code with no explanations.\n\n"
                f"FAILURE LOG:\n{failure_log[-3000:]}\n\n"
                f"CURRENT TEST CODE:\n{original_code}"
            )
            fixed_code = self._llm_completion(prompt, max_tokens=4096)

            if "```python" in fixed_code:
                fixed_code = fixed_code.split("```python", 1)[1].split("```")[0]
            elif "```" in fixed_code:
                fixed_code = fixed_code.split("```", 1)[1].split("```")[0]

            test_path.write_text(fixed_code, encoding="utf-8")

            docker.copy_to_container(container_name, test_path, "/workspace/tests/test_generated.py")
            exit_code, output = docker.run_command_safe(
                container_name,
                "cd /workspace && python -m pytest tests/test_generated.py -v 2>&1",
            )
            if exit_code == 0:
                logger.info("Self-healing succeeded on attempt %d", attempt)
                return json.dumps({"healed": True, "attempts": attempt, "output": output[-500:]})

            failure_log = output

        return json.dumps({"healed": False, "attempts": max_retries, "last_log": failure_log[-500:]})
        