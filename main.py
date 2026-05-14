"""
main.py — Entry point for the GitHub Project Auto-Evaluation System.

Usage:
    python main.py <github_repo_url> [user_query]

Examples:
    python main.py https://github.com/Tencent/phxrpc
    python main.py https://github.com/Tencent/phxrpc "重点分析RPC连接池的线程安全性"
    python main.py https://github.com/Tencent/phxrpc "focus on error handling and retry logic"
"""

import sys
import os
import logging
import textwrap
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ── ANSI colours (gracefully disabled on Windows / non-TTY) ──────────────────
import platform as _platform

_USE_COLOR = sys.stdout.isatty() and _platform.system() != "Windows"

def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _USE_COLOR else text

def BOLD(t):  return _c("1",     t)
def GREEN(t): return _c("32",    t)
def CYAN(t):  return _c("36",    t)
def YELLOW(t):return _c("33",    t)
def RED(t):   return _c("31",    t)
def DIM(t):   return _c("2",     t)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _banner() -> None:
    width = 62
    print()
    print(BOLD(CYAN("╔" + "═" * width + "╗")))
    print(BOLD(CYAN("║")) + BOLD("  🔍  GitHub Auto-Evaluation System".center(width)) + BOLD(CYAN("║")))
    print(BOLD(CYAN("╚" + "═" * width + "╝")))
    print()


def _print_config(target_repo: str, user_query: str | None) -> None:
    print(BOLD("  Configuration"))
    print(DIM("  " + "─" * 58))
    print(f"  {BOLD('Target repo :')} {target_repo}")
    print(f"  {BOLD('Report repo :')} {os.getenv('REPORT_REPO_URL', '(not set)')}")
    print(f"  {BOLD('LLM model   :')} {os.getenv('OPENAI_MODEL_NAME', 'gpt-4o')}")
    if user_query:
        wrapped = textwrap.fill(user_query, width=50, subsequent_indent=" " * 18)
        print(f"  {BOLD('User query  :')} {YELLOW(wrapped)}")
    else:
        print(f"  {BOLD('User query  :')} {DIM('(none — general evaluation)')}")
    print(DIM("  " + "─" * 58))
    print()


def validate_env() -> None:
    required = ["OPENAI_API_KEY"]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        print(RED(f"✖  Missing env vars: {missing}"))
        print(DIM("   Copy .env.example → .env and fill in the values."))
        sys.exit(1)

    # Warn (not error) if REPORT_REPO_URL is missing — push step will skip gracefully
    if not os.getenv("REPORT_REPO_URL"):
        print(YELLOW("⚠  REPORT_REPO_URL not set — GitHub push will be skipped."))
        print()


def parse_repo_url(url: str) -> str:
    url = url.rstrip("/")
    if not url.startswith("https://github.com/"):
        print(RED(f"✖  URL must start with https://github.com/  Got: {url}"))
        sys.exit(1)
    parts = url.replace("https://github.com/", "").split("/")
    if len(parts) < 2 or not all(parts[:2]):
        print(RED(f"✖  URL must point to owner/repo.  Got: {url}"))
        sys.exit(1)
    return url


def _ask_push(report_dir: Path, run_id: str) -> bool:
    """
    Interactive prompt after the pipeline finishes.
    Returns True if the user wants to push to GitHub.
    """
    report_url = report_dir / "evaluation_report.md"
    print()
    print(BOLD("─" * 62))
    print(BOLD(GREEN("  ✅  Evaluation complete!")))
    print()
    print(f"  Local report : {CYAN(str(report_dir))}")
    if report_url.exists():
        size_kb = report_url.stat().st_size // 1024
        print(f"  Report file  : evaluation_report.md  ({size_kb} KB)")
    print()

    repo_url = os.getenv("REPORT_REPO_URL", "").strip()
    token    = os.getenv("GITHUB_TOKEN",    "").strip()

    if not repo_url or not token:
        print(YELLOW("  ⚠  GitHub push skipped (REPORT_REPO_URL or GITHUB_TOKEN not set)."))
        print(BOLD("─" * 62))
        return False

    print(f"  Push target  : {CYAN(repo_url)}")
    print(f"  Run ID       : {run_id}")
    print()

    while True:
        try:
            ans = input(BOLD("  Push report to GitHub? [y/N] ")).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            ans = "n"

        if ans in ("y", "yes"):
            return True
        if ans in ("", "n", "no"):
            print(DIM("  Skipped. You can push later with:"))
            print(DIM(f"    python push_report.py {report_dir}"))
            print(BOLD("─" * 62))
            return False
        print(DIM("  Please enter y or n."))


def _do_push(report_dir: Path, run_id: str) -> None:
    """Push the report and print the result URL."""
    print()
    print(DIM("  Pushing to GitHub …"))
    try:
        from tools.github_tools import GithubTools
        gh = GithubTools()
        url = gh.push_report(
            report_repo_url=os.environ["REPORT_REPO_URL"],
            source_dir=report_dir,
            run_id=run_id,
            commit_message=f"chore: eval report {run_id}",
        )
        print(GREEN(f"  ✅  Pushed → {url}"))
    except Exception as exc:
        print(RED(f"  ✖  Push failed: {exc}"))
        print(DIM("  You can retry with: python push_report.py"))
    print(BOLD("─" * 62))


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    _banner()

    # ── Parse args ────────────────────────────────────────────────────
    if len(sys.argv) < 2:
        print(f"Usage: {BOLD('python main.py')} {CYAN('<github_repo_url>')} {YELLOW('[user_query]')}")
        print()
        print("Examples:")
        print(f"  python main.py https://github.com/Tencent/phxrpc")
        print(f"  python main.py https://github.com/Tencent/phxrpc {YELLOW(chr(34)+'重点分析RPC连接池的线程安全性'+chr(34))}")
        sys.exit(1)

    target_repo = parse_repo_url(sys.argv[1])
    user_query  = " ".join(sys.argv[2:]).strip() or None   # everything after URL joined

    validate_env()
    Path("./tmp").mkdir(exist_ok=True)
    Path("./reports").mkdir(exist_ok=True)

    _print_config(target_repo, user_query)

    # ── Run pipeline ─────────────────────────────────────────────────
    from crew import EvaluationCrew

    crew   = EvaluationCrew()
    result = crew.run(target_repo, user_query=user_query)

    # crew.run() returns a string; try to extract run metadata from it
    ctx = getattr(crew, "_last_ctx", None)
    if ctx:
        report_dir = ctx.report_dir
        run_id     = ctx.run_id
    else:
        # Fallback: find the most recent report dir
        base = Path(f"./reports/{target_repo.rstrip('/').split('/')[-1]}")
        runs = sorted([d for d in base.iterdir() if d.is_dir()], reverse=True) if base.exists() else []
        report_dir = runs[0] if runs else Path("./reports")
        run_id     = str(report_dir.relative_to(Path("./reports")))

    logger.info("Pipeline result: %s", str(result)[:200])

    # ── Post-run: ask user about GitHub push ─────────────────────────
    if _ask_push(report_dir, run_id):
        _do_push(report_dir, run_id)


if __name__ == "__main__":
    main()