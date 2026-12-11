# Releasing JobRadar

A pushed tag does the release: [.github/workflows/release.yml](../.github/workflows/release.yml).

## Once, before the first release

These can't be done from code; the owner does them on the websites.

1. **PyPI trusted publisher.** On https://pypi.org/manage/account/publishing/, add a pending
   publisher: project `jobradar-agent`, owner `ThePlator`, repository `JobRadar`, workflow
   `release.yml`, environment `pypi`.
2. **TestPyPI**, the same on https://test.pypi.org/manage/account/publishing/ (pre-releases go
   there). It's a separate account.
3. **The `pypi` environment** in the repository: Settings → Environments → New environment →
   `pypi`. Under "Deployment branches and tags", allow tags matching `v*` only.
4. **After the first image push**, make it public: the `jobradar` package on your GitHub
   profile → Package settings → Change visibility → Public. GitHub makes new packages private.

## Each release

1. Set `version` in `pyproject.toml` (for example `1.0.0rc1`, then `1.0.0`) and, for a final
   release, rename `## [Unreleased]` in `CHANGELOG.md` to `## [1.0.0] - 2026-12-20` with a new
   empty `[Unreleased]` above it. Merge that PR.
2. Tag the merge commit and push the tag:

   ```bash
   git pull && git tag v1.0.0rc1 && git push origin v1.0.0rc1
   ```

3. Watch the Release run in the Actions tab. It checks that the tag matches `pyproject.toml`,
   runs everything CI runs, then publishes.

| Tag | PyPI | Image `ghcr.io/theplator/jobradar` | GitHub release notes |
|---|---|---|---|
| `v1.0.0rc1` (also `a1`, `b1`, `.dev1`) | TestPyPI | `1.0.0rc1` only | `[Unreleased]`, marked pre-release |
| `v1.0.0` | PyPI | `1.0.0` and `latest` | `[1.0.0]` |

Try a pre-release from TestPyPI in a fresh virtual environment. Take only JobRadar from
TestPyPI and everything else from PyPI: anyone can upload to TestPyPI, and it has broken copies
of packages like `fastapi` that pip would otherwise pick.

```bash
python3 -m venv /tmp/rc && /tmp/rc/bin/pip install --no-deps -i https://test.pypi.org/simple/ jobradar-agent==1.0.0rc1
```
```bash
/tmp/rc/bin/pip install jobradar-agent==1.0.0rc1 && /tmp/rc/bin/jobradar --version
```

If a run fails before the `pypi` job, fix it, delete the tag (`git push origin :v1.0.0rc1`,
`git tag -d v1.0.0rc1`) and tag again. Once PyPI has a version it can't be replaced: bump to
the next one (`1.0.0rc2`).
