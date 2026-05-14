"""
tools/docker_tools.py — Docker container lifecycle management.

Key improvements vs original:
  1. Real-time build progress printed to stderr (no more silent 10-min hangs).
  2. Two-phase build: `docker pull` base image first (with CN mirror fallback),
     then `docker build` — so you see exactly where it stalls.
  3. CN-friendly base image: ubuntu:22.04 via mirrors.aliyun.com by default.
  4. Configurable via env vars:
       DOCKER_BASE_IMAGE      e.g. ubuntu:22.04  (default)
       DOCKER_REGISTRY_MIRROR e.g. mirrors.aliyun.com  (default)
       DOCKER_BUILD_TIMEOUT   seconds for docker build  (default 900)
       DOCKER_PULL_TIMEOUT    seconds for docker pull   (default 300)
  5. `_stream_subprocess`: streams stdout/stderr line-by-line so the operator
     can see progress instead of waiting for the timeout to fire.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration (all overridable via environment)
# ---------------------------------------------------------------------------

# Base image — ubuntu:22.04 pulls smaller layers than python:3.10-slim in CN
BASE_IMAGE: str = os.getenv("DOCKER_BASE_IMAGE", "ubuntu:22.04")

# CN Docker registry mirror.  Common choices:
#   mirrors.aliyun.com          (Alibaba Cloud — fastest, free account needed)
#   mirror.ccs.tencentyun.com   (Tencent Cloud — free)
#   hub-mirror.c.163.com        (NetEase)
#   registry.docker-cn.com      (Docker official CN — often slow)
# Set to empty string "" to disable mirroring (direct Docker Hub).
REGISTRY_MIRROR: str = os.getenv("DOCKER_REGISTRY_MIRROR", "mirrors.aliyun.com")

BUILD_TIMEOUT: int = int(os.getenv("DOCKER_BUILD_TIMEOUT", "900"))   # 15 min
PULL_TIMEOUT:  int = int(os.getenv("DOCKER_PULL_TIMEOUT",  "300"))   #  5 min


def _mirror_image(image: str) -> str:
    """
    Prepend the registry mirror host to a Docker Hub image name.

    docker.io/library/ubuntu:22.04 → mirrors.aliyun.com/library/ubuntu:22.04
    ubuntu:22.04                   → mirrors.aliyun.com/library/ubuntu:22.04
    """
    if not REGISTRY_MIRROR:
        return image
    # Already has a registry host (contains a dot before the first slash)
    parts = image.split("/")
    if len(parts) >= 2 and "." in parts[0]:
        return image   # e.g. gcr.io/xxx — leave as-is
    # Official library image: ubuntu:22.04 → library/ubuntu:22.04
    if len(parts) == 1:
        image = f"library/{image}"
    return f"{REGISTRY_MIRROR}/{image}"


class DockerTools:
    """Thin wrapper around the Docker CLI for evaluation container management."""

    # ------------------------------------------------------------------
    # Container lifecycle
    # ------------------------------------------------------------------

    def create_container(
        self,
        container_name: str,
        clone_path: str | Path,
        extra_packages: list[str] | None = None,
    ) -> str:
        """
        Build a Docker image for the cloned repository and start a container.

        Phase 1 — pull base image (with CN mirror fallback, real-time progress)
        Phase 2 — docker build   (real-time progress streamed to logger)
        Phase 3 — docker run     (detached, repo mounted at /workspace)

        Returns the container ID.
        """
        clone_path = Path(clone_path).resolve()
        dockerfile_path = clone_path / "Dockerfile.eval"
        image_tag = f"eval-image-{container_name}"

        # ---- Phase 1: pull base image --------------------------------
        self._pull_base_image(BASE_IMAGE)

        # ---- Generate Dockerfile ------------------------------------
        packages = " ".join(extra_packages or [
            "python3", "python3-pip", "python3-dev",
            "build-essential", "git", "curl", "wget",
            "cmake", "protobuf-compiler", "libprotobuf-dev",
            "libssl-dev", "libffi-dev", "pkg-config",
            "nodejs", "npm",                     # ← 添加这两项
        ])

        # IMPORTANT: always use the plain local tag (ubuntu:22.04) in FROM,
        # NOT the mirror URL.  The mirror is only used during `docker pull`;
        # after pull+retag the image lives as BASE_IMAGE on this machine.
        dockerfile_content = (
            f"FROM {BASE_IMAGE}\n"
            "ENV DEBIAN_FRONTEND=noninteractive\n"
            # Switch apt sources to Aliyun inside the container for fast installs
            "RUN sed -i 's|http://archive.ubuntu.com|http://mirrors.aliyun.com|g' "
            "    /etc/apt/sources.list 2>/dev/null || true && \\\n"
            "    sed -i 's|http://security.ubuntu.com|http://mirrors.aliyun.com|g' "
            "    /etc/apt/sources.list 2>/dev/null || true\n"
            f"RUN apt-get update -qq && apt-get install -y --no-install-recommends \\\n"
            f"    {packages} \\\n"
            "    && rm -rf /var/lib/apt/lists/*\n"
            "RUN ln -sf /usr/bin/python3 /usr/bin/python 2>/dev/null || true\n"
            "RUN python3 -m pip install --upgrade pip pytest pytest-cov "
            "    -i https://pypi.tuna.tsinghua.edu.cn/simple --quiet\n"
            "RUN npm config set unsafe-perm true\n"          # ← 添加这一行
            "WORKDIR /workspace\n"

        )
        dockerfile_path.write_text(dockerfile_content)
        logger.info("Dockerfile written to %s", dockerfile_path)

        # ---- Phase 2: build image (stream progress) -----------------
        logger.info("Building image %s  (timeout=%ds) …", image_tag, BUILD_TIMEOUT)
        self._stream_subprocess(
            ["docker", "build",
             "--progress=plain",        # show each layer step
             "-f", str(dockerfile_path),
             "-t", image_tag,
             str(clone_path)],
            label=f"docker build {image_tag}",
            timeout=BUILD_TIMEOUT,
        )
        logger.info("Image built: %s", image_tag)

        # ---- Phase 3: start container --------------------------------
        result = self._run_subprocess(
            [
                "docker", "run", "-d",
                "--name", container_name,
                "-v", f"{clone_path}:/workspace",
                "--network", "bridge",
                image_tag,
                "tail", "-f", "/dev/null",
            ],
            label=f"docker run {container_name}",
        )
        container_id = result.strip()
        logger.info("Container started: %s  (id=%s)", container_name, container_id[:12])
        return container_id

    def _pull_base_image(self, image: str) -> None:
        """
        Pull the base image, trying the CN mirror first, then direct Docker Hub.
        Logs real-time pull progress.
        """
        candidates: list[str] = []
        mirrored = _mirror_image(image)
        if mirrored != image:
            candidates.append(mirrored)
        candidates.append(image)   # fallback: direct

        for pull_image in candidates:
            logger.info("Pulling base image: %s  (timeout=%ds) …", pull_image, PULL_TIMEOUT)
            try:
                self._stream_subprocess(
                    ["docker", "pull", pull_image],
                    label=f"docker pull {pull_image}",
                    timeout=PULL_TIMEOUT,
                )
                # If the mirrored image has a different name, retag it
                if pull_image != image:
                    self._run_subprocess(
                        ["docker", "tag", pull_image, image],
                        label="docker tag",
                    )
                    logger.info("Retagged %s → %s", pull_image, image)
                logger.info("Base image ready: %s", image)
                return
            except Exception as exc:
                logger.warning("Pull failed for %s: %s", pull_image, str(exc)[-200:])

        # All attempts failed — check if image already exists locally
        check = subprocess.run(
            ["docker", "image", "inspect", image],
            capture_output=True, timeout=10,
        )
        if check.returncode == 0:
            logger.info("Base image already in local cache: %s", image)
        else:
            raise RuntimeError(
                f"Could not pull base image '{image}'.\n"
                "Fix options:\n"
                "  1. Pull manually: docker pull mirrors.aliyun.com/library/ubuntu:22.04\n"
                "     then: docker tag mirrors.aliyun.com/library/ubuntu:22.04 ubuntu:22.04\n"
                "  2. Set DOCKER_REGISTRY_MIRROR= in .env to disable mirror and use VPN.\n"
                "  3. Set DOCKER_BASE_IMAGE to a local image that already exists."
            )

    # ------------------------------------------------------------------
    # Command execution inside container
    # ------------------------------------------------------------------

    def run_command(
        self,
        container_name: str,
        command: str,
        workdir: str = "/workspace",
        timeout: int = 300,
    ) -> str:
        """Execute a shell command inside the container. Raises on non-zero exit."""
        cmd = ["docker", "exec", "--workdir", workdir,
               container_name, "bash", "-c", command]
        logger.info("exec [%s]: %s", container_name, command[:150])
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            output = proc.stdout + proc.stderr
            if proc.returncode != 0:
                logger.warning("Exit %d:\n%s", proc.returncode, output[-1500:])
                raise RuntimeError(
                    f"Exit {proc.returncode} in {container_name}: {output[-400:]}"
                )
            return output
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"exec timed out after {timeout}s: {command[:80]}")

    def run_command_safe(
        self,
        container_name: str,
        command: str,
        workdir: str = "/workspace",
        timeout: int = 300,
    ) -> tuple[int, str]:
        """Like run_command but returns (exit_code, output) instead of raising."""
        cmd = ["docker", "exec", "--workdir", workdir,
               container_name, "bash", "-c", command]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            return proc.returncode, proc.stdout + proc.stderr
        except subprocess.TimeoutExpired:
            return 124, f"Timeout after {timeout}s"

    def copy_to_container(
        self, container_name: str, src: str | Path, dest_in_container: str
    ) -> None:
        """docker cp src → container:dest"""
        self._run_subprocess(
            ["docker", "cp", str(src), f"{container_name}:{dest_in_container}"],
            label=f"docker cp → {container_name}:{dest_in_container}",
        )

    def destroy_container(self, container_name: str) -> None:
        """Stop and remove the container (best-effort, no exception raised)."""
        for cmd in (
            ["docker", "stop", "--time", "5", container_name],
            ["docker", "rm",   "--force", container_name],
        ):
            try:
                self._run_subprocess(cmd, label=" ".join(cmd[:2]))
            except Exception as exc:
                logger.warning("%s: %s", " ".join(cmd[:2]), exc)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _stream_subprocess(
        cmd: list[str],
        label: str = "",
        timeout: int = 900,
    ) -> None:
        """
        Run *cmd* and stream stdout+stderr line-by-line to the logger in
        real time so long operations (docker pull / build) don't look frozen.

        Raises RuntimeError on non-zero exit or timeout.
        """
        logger.debug("Streaming: %s", " ".join(cmd))
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,   # merge stderr into stdout
                text=True,
                bufsize=1,                  # line-buffered
            )
        except FileNotFoundError:
            raise RuntimeError(
                "docker CLI not found. Please install Docker and ensure it is on PATH."
            )

        deadline = time.monotonic() + timeout
        lines: list[str] = []

        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            lines.append(line)
            # Print to stderr so it appears even when stdout is captured by CrewAI
            print(f"  [docker] {line}", file=sys.stderr, flush=True)
            logger.debug("[docker] %s", line)
            if time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError(
                    f"[{label}] timed out after {timeout}s.\n"
                    f"Last output:\n" + "\n".join(lines[-10:])
                )

        proc.wait()
        if proc.returncode != 0:
            raise RuntimeError(
                f"[{label}] failed (exit {proc.returncode}).\n"
                f"Last output:\n" + "\n".join(lines[-20:])
            )

    @staticmethod
    def _run_subprocess(
        cmd: list[str],
        label: str = "",
        timeout: int = 60,
    ) -> str:
        """Run *cmd*, return stdout, raise RuntimeError on failure."""
        logger.debug("Running: %s", " ".join(cmd))
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(
                f"[{label}] failed (exit {proc.returncode}):\n"
                f"{proc.stderr[-800:]}"
            )
        return proc.stdout

    @staticmethod
    def is_docker_available() -> bool:
        try:
            subprocess.run(["docker", "info"], capture_output=True, timeout=10, check=True)
            return True
        except Exception:
            return False