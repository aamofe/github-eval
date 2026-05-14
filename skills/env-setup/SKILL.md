# Skill: env-setup

## Purpose
Prepare an isolated Docker environment for a target repository so that it can
be compiled, run, and tested reproducibly.

## Inputs
| Parameter       | Type   | Description                                  |
|-----------------|--------|----------------------------------------------|
| `repo_path`     | string | Local path to the cloned repository          |
| `container_name`| string | Name to assign to the Docker container       |
| `report_dir`    | string | Local path where artefacts should be written |

## Outputs
JSON object:
```json
{
  "status": "ok",
  "container_name": "<name>",
  "repo_path": "<path>",
  "detected_hints": ["python", "cmake", ...]
}
```

## Steps
1. **Language detection** — scan the repository root for well-known build files
   (`CMakeLists.txt`, `setup.py`, `package.json`, `go.mod`, `Cargo.toml`, etc.)
   and populate a list of language/build-system hints.

2. **Dockerfile generation** — write `Dockerfile.eval` into the repository root.
   Start from `python:3.10-slim` and add:
   - `build-essential`, `git`, `cmake`, `protobuf-compiler` (always)
   - Language-specific extras based on hints (e.g. `nodejs`, `default-jdk`, `golang`)

3. **Image build** — `docker build -f Dockerfile.eval -t eval-image-<name> <repo_path>`

4. **Container start** — run detached with the repo mounted at `/workspace`:
   ```
   docker run -d --name <name> -v <repo_path>:/workspace eval-image-<name> tail -f /dev/null
   ```

5. **Dependency install** — run language-specific install commands inside the
   container (e.g. `pip install -r /workspace/requirements.txt`).

6. **Sanity check** — execute `echo container_ok` in the container to verify it
   is responsive.

## Error handling
- If `docker build` fails, retry once after removing `Dockerfile.eval` and
  regenerating it with a minimal set of packages.
- Log all output to `{report_dir}/test_logs/env-setup.log`.

## Implementation reference
`tools/skill_runner.py` → `SkillRunner._env_setup()`