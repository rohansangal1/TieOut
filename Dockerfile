# Tieout command-line image.
#   docker build -t tieout .
#   docker run --rm -v "$PWD/data:/app/data" tieout synth --out data/synthetic/fake_capital
# Secrets (.env) are never copied in (see .dockerignore); pass them at run time with --env-file .env.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install the dependencies first, from pyproject.toml and an empty package, so a code edit does
# not invalidate this layer; then install the real package on top without its dependencies.
COPY pyproject.toml README.md ./
RUN mkdir -p src/tieout && touch src/tieout/__init__.py \
    && pip install --upgrade pip && pip install ".[graph]" \
    && pip uninstall -y tieout && rm -rf build src
COPY src ./src
RUN pip install --no-deps . && rm -rf build

# configs/ sits next to pyproject.toml: tieout.config.repo_root() looks for both.
COPY configs ./configs

RUN useradd --create-home --uid 1000 tieout && mkdir -p data && chown -R tieout:tieout /app
USER tieout

ENTRYPOINT ["tieout"]
CMD ["--help"]
