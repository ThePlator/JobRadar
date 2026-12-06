"""JobRadar: watch job channels, rank postings, build tailored resumes, track it all in Notion."""

import os
from importlib.metadata import PackageNotFoundError, version

# LiteLLM loads the nearest .env into the environment when it's imported (in its default
# "DEV" mode), found from the working directory or by walking up from .venv to the repo's
# own .env. JobRadar reads only the .env it is pointed at (config.py), so a sandbox copy or
# a test never picks up the real keys. Set LITELLM_MODE yourself to change this.
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

try:
    __version__ = version("jobradar-agent")
except PackageNotFoundError:  # running from a source tree without an install
    __version__ = "0.0.0"
