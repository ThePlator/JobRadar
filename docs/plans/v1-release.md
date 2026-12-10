# Plan: v1.0 release

Status: in progress (planned 2026-12-10). Checkboxes live in `PLAN.md` under "v1.0".

## Goal

Someone who has never seen JobRadar gets scored jobs in under 15 minutes **without cloning the
repo**: `pip install jobradar-agent` (or `uv tool install`, or Docker), `jobradar init`,
`jobradar run`.

## Steps (one pull request each)

| Step | Issue | What |
|---|---|---|
| 1 | #148 | Works from a pip install: the example files ship inside the package, the dashboard is part of every install, metadata is current, CI installs the built wheel in an empty folder and runs `init` |
| 2 | #149 | Docker image that does everything: dashboard, Tectonic with the `classic` template pre-warmed, Playwright behind a build argument; compose publishes `127.0.0.1:8080` only; `docker compose run --rm jobradar init`; CI runs `doctor --quick` in the image |
| 3 | #150 | Release workflow: a `v*` tag runs the tests, publishes to PyPI by trusted publishing and the image to `ghcr.io/theplator/jobradar`, and makes a GitHub release from the CHANGELOG; `rc` tags go to TestPyPI |
| 4 | #145 | Docs: install three ways, Docker in SETUP.md, guides for each key, troubleshooting per `doctor` message, the website's install snippet |
| 5 | #146 | Release 1.0.0: version, CHANGELOG, timed fresh installs by pip and by Docker, the tag |
| - | #147 | WhatsApp as an experimental source; separate, doesn't block the tag |

## Decisions

- The dashboard (FastAPI, Uvicorn) is a normal dependency: it's how most people use JobRadar,
  and a missing extra was the most likely first-run failure. The `web` extra stays, empty, so
  old install commands keep working. `browser` (Playwright) stays an extra: it's large.
- The example config, profile and `.env` stay at the repo root, where the docs point. The wheel
  carries copies (hatch `force-include`), and `jobradar.examples.example_file()` finds either.
- In Docker the server must listen on all interfaces inside the container; compose publishes it
  on the host's 127.0.0.1 only, so the dashboard is still reachable from this computer only.
- The owner sets up PyPI trusted publishing and pushes the release tag; no tokens in the repo.
