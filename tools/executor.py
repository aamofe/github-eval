"""
tools/executor.py — High-level test execution helper used by the ExecutorAgent.

Combines:
  - pytest inside the Docker container
  - opentest-skill on the local test directory
  - self-healing skill on failures
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any

from tools.docker_tools import DockerTools
from tools.opentest_wrapper import OpentestWrapper
from tools.skill_runner import SkillRunner
from tools.report_builder import ReportBuilder

logger = logging.getLogger(__name__)


class TestExecutor:
    """Orchestrates the full test-run → self-heal → report cycle."""

    def __init__(self) -> None:
        self.docker = DockerTools()
        self.opentest = OpentestWrapper()
        self.skill_runner = SkillRunner()

    def execute(
        self,
        container_name: str,
        tests_dir: str | Path,
        report_dir: str | Path,
        target_repo_url: str,
        max_heal_retries: int = 3,
    ) -> dict[str, Any]:
        """
        Full execution flow:
          1. Copy tests into container
          2. Run pytest
          3. If failures → self-healing loop
          4. Run opentest locally
          5. Build evaluation_report.md

        Returns a summary dict.
        """
        tests_dir = Path(tests_dir)
        report_dir = Path(report_dir)
        log_dir = report_dir / "test_logs"
        log_dir.mkdir(parents=True, exist_ok=True)

        # Step 1 — copy tests into container
        logger.info("Copying tests into container %s", container_name)
        try:
            self.docker.run_command(container_name, "mkdir -p /workspace/tests")
            self.docker.copy_to_container(container_name, tests_dir, "/workspace/tests")
        except Exception as exc:
            logger.error("Failed to copy tests: %s", exc)
            return {"error": str(exc), "passed": 0, "failed": 0, "errors": [], "coverage_pct": 0}

        # Step 2 — run pytest
        pytest_cmd = (
            "cd /workspace && python -m pytest tests/ -v "
            "--tb=short --timeout=120 "
            "--cov=. --cov-report=xml:/workspace/coverage.xml "
            "2>&1"
        )
        exit_code, pytest_output = self.docker.run_command_safe(
            container_name, pytest_cmd, timeout=360
        )
        (log_dir / "pytest.log").write_text(pytest_output, encoding="utf-8")
        logger.info("pytest exit_code=%d  output_length=%d", exit_code, len(pytest_output))

        # Step 3 — self-healing if tests failed
        if exit_code != 0:
            logger.info("Tests failed — starting self-healing…")
            test_file_path = tests_dir / "test_generated.py"
            heal_result_json = self.skill_runner.run_skill(
                "self-healing",
                failure_log=pytest_output,
                test_file_path=str(test_file_path),
                container_name=container_name,
                max_retries=max_heal_retries,
            )
            try:
                heal_result = json.loads(heal_result_json)
            except json.JSONDecodeError:
                heal_result = {"healed": False}

            if heal_result.get("healed"):
                # Re-read the final log after healing
                exit_code, pytest_output = self.docker.run_command_safe(
                    container_name,
                    "cd /workspace && python -m pytest tests/ -v --tb=short 2>&1",
                    timeout=300,
                )
                (log_dir / "pytest_healed.log").write_text(pytest_output, encoding="utf-8")

        # Try to pull coverage.xml out of container
        try:
            cov_dest = report_dir / "coverage.xml"
            self.docker.run_command_safe(
                container_name,
                f"cat /workspace/coverage.xml",
                timeout=10,
            )
            subprocess_result = self.docker.run_command_safe(
                container_name, "cat /workspace/coverage.xml", timeout=10
            )
            if subprocess_result[0] == 0:
                cov_dest.write_text(subprocess_result[1], encoding="utf-8")
        except Exception:
            pass

        # Step 4 — parse pytest output for summary
        summary = self._parse_pytest_output(pytest_output)

        # Step 5 — run opentest locally
        ot_report_json = self.opentest.run_opentest(tests_dir)
        (log_dir / "opentest-report.json").write_text(ot_report_json, encoding="utf-8")

        # Step 6 — build evaluation_report.md
        builder = ReportBuilder(report_dir)
        builder.build(
            target_repo_url=target_repo_url,
            test_results=summary,
            opentest_report_json=ot_report_json,
        )

        return summary

    # ------------------------------------------------------------------

    @staticmethod
    def _parse_pytest_output(output: str) -> dict[str, Any]:
        """Extract passed/failed/error counts from pytest's summary line."""
        passed = failed = errors = 0
        for line in output.splitlines():
            # "5 passed, 2 failed, 1 error in 3.14s"
            parts = line.lower().split()
            for i, token in enumerate(parts):
                if token == "passed" and i > 0:
                    try:
                        passed = int(parts[i - 1])
                    except ValueError:
                        pass
                if token in ("failed", "error") and i > 0:
                    try:
                        n = int(parts[i - 1])
                        if token == "failed":
                            failed += n
                        else:
                            errors += n
                    except ValueError:
                        pass

        # Extract failing test names
        failing: list[str] = []
        for line in output.splitlines():
            if line.startswith("FAILED "):
                failing.append(line.split(" ", 1)[1].split(" ")[0])

        return {
            "passed": passed,
            "failed": failed,
            "errors": failing,
            "coverage_pct": "N/A",
        }