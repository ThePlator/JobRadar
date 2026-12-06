import os
import subprocess
import sys
from pathlib import Path

CHECK = (
    "import os, jobradar.llm; "
    "print(os.environ.get('GEMINI_API_KEY', '-'), os.environ.get('LITELLM_MODE', '-'))"
)


def fresh_import(cwd: Path, **env: str) -> list[str]:
    """Import jobradar.llm in a new Python (nothing cached) and report the two variables."""
    clean = {k: v for k, v in os.environ.items() if k not in {"GEMINI_API_KEY", "LITELLM_MODE"}}
    out = subprocess.run(  # noqa: S603 (a fixed command: this Python and the snippet above)
        [sys.executable, "-c", CHECK], cwd=cwd, env=clean | env, capture_output=True,
        text=True, timeout=120, check=True,
    )  # fmt: skip
    return out.stdout.split()


def test_importing_jobradar_never_loads_a_stray_env_file(tmp_path: Path) -> None:
    """LiteLLM loads the nearest .env into the environment when it's imported (found from
    the working directory, or by walking up from .venv to the repo's real .env). JobRadar
    reads only its own .env, so a sandbox or test never picks up the real keys."""
    (tmp_path / ".env").write_text("GEMINI_API_KEY=stray-key-from-env-file\n")
    assert fresh_import(tmp_path) == ["-", "PRODUCTION"]


def test_an_explicit_litellm_mode_is_respected(tmp_path: Path) -> None:
    assert fresh_import(tmp_path, LITELLM_MODE="DEV")[1] == "DEV"
