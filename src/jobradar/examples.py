"""The example config, profile and .env that `jobradar init` copies from.

A wheel carries them in `jobradar/examples/` (see pyproject.toml); a source checkout has them at
the repo root. Either way `init` works from any folder, with or without a clone.
"""

from pathlib import Path

_PACKAGED = Path(__file__).parent / "examples"
_SOURCE_ROOT = Path(__file__).resolve().parents[2]

# name in the package -> name at the repo root
_NAMES = {
    "config.example.yaml": "config.example.yaml",
    "profile.example.yaml": "profile.example.yaml",
    "env.example": ".env.example",
}


def example_file(name: str) -> Path:
    """The path of an example file; it may not exist if the install is broken."""
    packaged = _PACKAGED / name
    return packaged if packaged.is_file() else _SOURCE_ROOT / _NAMES[name]
