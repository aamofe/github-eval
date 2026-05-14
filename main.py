"""
main.py — Entry point for the GitHub Project Auto-Evaluation System.

Usage:
    python main.py <github_repo_url>

Example:
    python main.py https://github.com/Tencent/phxrpc
"""

import sys
import os
import logging
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from .env
load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def validate_env() -> None:
    """Ensure required environment variables are present."""
    required = ["GITHUB_TOKEN", "OPENAI_API_KEY", "REPORT_REPO_URL"]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        logger.error("Missing required environment variables: %s", missing)
        logger.error("Copy .env.example to .env and fill in the values.")
        sys.exit(1)


def parse_repo_url(url: str) -> str:
    """Basic validation that the URL looks like a GitHub repo."""
    url = url.rstrip("/")
    if not url.startswith("https://github.com/"):
        logger.error("URL must start with https://github.com/  Got: %s", url)
        sys.exit(1)
    parts = url.replace("https://github.com/", "").split("/")
    if len(parts) < 2:
        logger.error("URL must point to a specific repo (owner/repo). Got: %s", url)
        sys.exit(1)
    return url


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python main.py <github_repo_url>")
        sys.exit(1)

    target_repo = parse_repo_url(sys.argv[1])
    validate_env()

    # Ensure working/report directories exist
    Path("./tmp").mkdir(exist_ok=True)
    Path("./reports").mkdir(exist_ok=True)

    logger.info("═" * 60)
    logger.info("  GitHub Auto-Evaluation System")
    logger.info("  Target: %s", target_repo)
    logger.info("  Report repo: %s", os.getenv("REPORT_REPO_URL"))
    logger.info("═" * 60)

    from crew import EvaluationCrew  # import here so env is loaded first

    crew = EvaluationCrew()
    result = crew.run(target_repo)

    logger.info("═" * 60)
    logger.info("Evaluation complete.")
    logger.info("Result summary:\n%s", result)
    logger.info("═" * 60)


if __name__ == "__main__":
    main()