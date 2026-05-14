"""
tools/github_tools.py — GitHub operations: clone and push report.

Uses subprocess + git for cloning (no auth needed for public repos)
and PyGitHub + git for pushing to the report repository.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from github import Github, GithubException

logger = logging.getLogger(__name__)


class GithubTools:
    """Wraps GitHub interactions needed by the evaluation pipeline."""

    def __init__(self) -> None:
        self._token: str = os.environ.get("GITHUB_TOKEN", "")
        self._gh = Github(self._token) if self._token else Github()
        self._mirror: str = os.environ.get("GITHUB_MIRROR", "").rstrip("/")

    def _mirror_url(self, url: str, mirror: str) -> str:
        """Apply a specific mirror to url (same logic as _apply_mirror but explicit)."""
        proxy_prefixes = ("ghproxy.com", "mirror.ghproxy.com", "ghfast.top", "gh-proxy.com")
        host = mirror.replace("https://", "").replace("http://", "").split("/")[0]
        if any(host.endswith(p) for p in proxy_prefixes):
            return f"{mirror}/{url}"
        return url.replace("https://github.com", mirror)

    def _apply_mirror(self, url: str) -> str:
        """
        Rewrite a github.com URL to use the configured mirror.

        Supports two common mirror styles:

        Style A — prefix proxy (ghproxy):
          mirror = https://ghproxy.com
          https://github.com/owner/repo  →  https://ghproxy.com/https://github.com/owner/repo

        Style B — host replacement (gitclone):
          mirror = https://gitclone.com
          https://github.com/owner/repo  →  https://gitclone.com/github.com/owner/repo

        If GITHUB_MIRROR is empty the original URL is returned unchanged.
        """
        if not self._mirror or "github.com" not in url:
            return url

        # Detect style by whether the mirror host is a known proxy-prefix service
        proxy_prefixes = ("ghproxy.com", "mirror.ghproxy.com", "ghfast.top")
        mirror_host = self._mirror.replace("https://", "").replace("http://", "").split("/")[0]

        if any(mirror_host.endswith(p) for p in proxy_prefixes):
            # Style A: prepend mirror as a prefix before the full URL
            mirrored = f"{self._mirror}/{url}"
        else:
            # Style B: replace "https://github.com" with mirror host
            mirrored = url.replace("https://github.com", self._mirror)

        logger.info("Mirror applied: %s  →  %s", url, mirrored)
        return mirrored

    # ------------------------------------------------------------------
    # Clone
    # ------------------------------------------------------------------

    # Mirrors tried in order when the primary one fails.
    # gitclone.com replaces the host; others are prefix-style proxies.
    _FALLBACK_MIRRORS = [
        "https://gitclone.com",          # host-replace style: fastest in CN
        "https://gh-proxy.com",          # prefix style
        "https://ghfast.top",            # prefix style
    ]

    def clone_repo(self, repo_url: str, dest: str | Path, depth: int = 1) -> Path:
        """
        Clone *repo_url* into *dest*, with smart-skip and multi-mirror fallback.

        Skip logic:
          - If *dest* already exists AND contains at least one file, skip clone.

        Mirror fallback order:
          1. GITHUB_MIRROR env var (user-configured)
          2. Each mirror in _FALLBACK_MIRRORS
          3. Direct github.com (last resort)

        Returns the resolved destination path.
        """
        dest = Path(dest)

        # ---- skip if clone already present ----
        if dest.exists() and any(dest.iterdir()):
            logger.info("⏭  Clone exists, skipping: %s", dest)
            return dest.resolve()

        dest.parent.mkdir(parents=True, exist_ok=True)
        logger.info("Cloning %s → %s", repo_url, dest)

        # Build candidate URL list
        candidates: list[str] = []
        if self._mirror:
            candidates.append(self._apply_mirror(repo_url))
        for m in self._FALLBACK_MIRRORS:
            if m != self._mirror:          # avoid duplicating user-set mirror
                candidates.append(self._mirror_url(repo_url, m))
        candidates.append(self._inject_token(repo_url))   # direct as last resort

        last_error: Exception = RuntimeError("No candidates")
        for url in candidates:
            try:
                logger.info("Trying clone URL: %s", url)
                if dest.exists():
                    shutil.rmtree(dest)   # clean up partial clone from prev attempt
                self._git(["clone", "--depth", str(depth), url, str(dest)],
                          timeout=180)   # 3 min per attempt
                logger.info("✅ Clone succeeded via: %s", url)
                return dest.resolve()
            except Exception as exc:
                logger.warning("Clone failed (%s): %s", url, str(exc)[-120:])
                last_error = exc

        raise RuntimeError(
            f"All clone attempts failed for {repo_url}.\n"
            "Options:\n"
            "  1. Run manually: git clone <url> tmp/<repo>\n"
            "  2. Set a working GITHUB_MIRROR in .env\n"
            f"Last error: {last_error}"
        ) from last_error

    # ------------------------------------------------------------------
    # Push report
    # ------------------------------------------------------------------

    def push_report(
        self,
        report_repo_url: str,
        source_dir: str | Path,
        run_id: str,
        commit_message: str,
        branch: str = "main",
    ) -> str:
        """
        Push the contents of *source_dir* into the report repository
        under the sub-path *run_id* on *branch*.

        Strategy:
          1. Clone the report repo into a temp directory.
          2. Copy source_dir → <clone>/<run_id>/.
          3. git add + commit + push.

        Returns the URL of the pushed commit.
        """
        source_dir = Path(source_dir)
        if not source_dir.exists():
            raise FileNotFoundError(f"Report source directory not found: {source_dir}")

        import tempfile
        with tempfile.TemporaryDirectory(prefix="report_clone_") as tmpdir:
            clone_url = self._inject_token(report_repo_url)
            clone_dest = Path(tmpdir) / "report_repo"

            logger.info("Cloning report repo %s", report_repo_url)
            self._git(["clone", "--depth", "1", "-b", branch, clone_url, str(clone_dest)])

            # Copy artefacts
            dest_path = clone_dest / run_id
            dest_path.mkdir(parents=True, exist_ok=True)
            shutil.copytree(str(source_dir), str(dest_path), dirs_exist_ok=True)
            logger.info("Copied %s → %s", source_dir, dest_path)

            # Configure git identity (needed in CI environments)
            self._git(["-C", str(clone_dest), "config", "user.email", "eval-bot@example.com"])
            self._git(["-C", str(clone_dest), "config", "user.name", "EvalBot"])

            self._git(["-C", str(clone_dest), "add", "-A"])
            self._git(["-C", str(clone_dest), "commit", "-m", commit_message])
            self._git(["-C", str(clone_dest), "push", "origin", branch])
            logger.info("Report pushed to %s/%s", report_repo_url, run_id)

        return f"{report_repo_url}/tree/{branch}/{run_id}"

    # ------------------------------------------------------------------
    # Issue creation (optional)
    # ------------------------------------------------------------------

    def create_issue(
        self,
        repo_full_name: str,
        title: str,
        body: str,
        labels: list[str] | None = None,
    ) -> str:
        """Create a GitHub issue on *repo_full_name* (e.g. 'owner/repo')."""
        try:
            repo = self._gh.get_repo(repo_full_name)
            issue = repo.create_issue(title=title, body=body, labels=labels or [])
            logger.info("Created issue #%d: %s", issue.number, issue.html_url)
            return issue.html_url
        except GithubException as exc:
            logger.warning("Could not create issue on %s: %s", repo_full_name, exc)
            return ""

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _inject_token(self, url: str) -> str:
        """Rewrite https://github.com/... → https://<token>@github.com/..."""
        if self._token and "github.com" in url and "@" not in url:
            return url.replace("https://", f"https://{self._token}@")
        return url

    @staticmethod
    def _git(args: list[str], timeout: int = 300) -> str:
        """Run a git command, return stdout, raise on failure."""
        cmd = ["git"] + args
        logger.debug("git %s", " ".join(args))
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(
                f"git {args[0]} failed (exit {proc.returncode}):\n"
                f"{proc.stderr[-800:]}"
            )
        return proc.stdout