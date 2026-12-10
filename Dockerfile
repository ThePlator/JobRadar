# syntax=docker/dockerfile:1
# JobRadar with everything it needs: the dashboard, Tectonic for resume PDFs (its LaTeX
# packages already downloaded) and, with --build-arg BROWSER=1, Chromium for JavaScript pages.
# Your config, data, PDFs and .env live in the folder mounted at /radar (docker-compose.yml).
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

# Tectonic: one binary, pinned and checked.
ARG TARGETARCH
ARG TECTONIC=0.17.0
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) triple=x86_64-unknown-linux-musl; sum=8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7 ;; \
      arm64) triple=aarch64-unknown-linux-musl; sum=b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8 ;; \
      *) echo "no Tectonic build for ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    python - "$TECTONIC" "$triple" "$sum" <<'EOF'
import hashlib, io, sys, tarfile, urllib.request
v, triple, want = sys.argv[1:4]
url = (f"https://github.com/tectonic-typesetting/tectonic/releases/download/"
       f"tectonic%40{v}/tectonic-{v}-{triple}.tar.gz")
data = urllib.request.urlopen(url, timeout=120).read()
if hashlib.sha256(data).hexdigest() != want:
    sys.exit("Tectonic download doesn't match its checksum")
with tarfile.open(fileobj=io.BytesIO(data)) as tar:
    tar.extract("tectonic", "/usr/local/bin", filter="data")
EOF

WORKDIR /app

COPY pyproject.toml uv.lock README.md LICENSE config.example.yaml profile.example.yaml .env.example ./
ARG BROWSER=0
RUN uv sync --locked --no-dev --no-install-project $([ "$BROWSER" = 1 ] && echo --extra browser)

COPY src ./src
RUN uv sync --locked --no-dev $([ "$BROWSER" = 1 ] && echo --extra browser)

ENV PATH="/app/.venv/bin:$PATH" \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN if [ "$BROWSER" = 1 ]; then playwright install --with-deps chromium; fi

RUN useradd --create-home --uid 1000 jobradar && mkdir /radar && chown jobradar:jobradar /radar
USER jobradar

# Download the LaTeX packages the resume template uses now, not on your first resume.
RUN python -m jobradar.resume.warm

# JOBRADAR_CONTAINER: the dashboard listens on the container's interfaces (a published port
# can't reach 127.0.0.1 inside it); docker-compose.yml publishes it on the host's 127.0.0.1.
ENV JOBRADAR_CONTAINER=1
WORKDIR /radar
EXPOSE 8080
HEALTHCHECK --interval=1m --timeout=5s --start-period=30s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/static/app.css', timeout=4)"

ENTRYPOINT ["jobradar"]
CMD ["run"]
