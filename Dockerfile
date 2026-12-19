FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
# Refresh the hash-locked deps: uv export --frozen --no-dev --extra serve --no-emit-project --format requirements-txt -o requirements/serve.txt
COPY requirements/serve.txt requirements/build.txt requirements/
RUN pip install --require-hashes -r requirements/serve.txt
COPY pyproject.toml README.md LICENSE ./
COPY docs/pypi.md docs/pypi.md
COPY src src
# Build the wheel with the hash-locked backend (requirements/build.txt), then install only that wheel.
RUN pip install --require-hashes -r requirements/build.txt \
 && pip wheel --no-deps --no-build-isolation --wheel-dir /tmp/dist . \
 && pip install --no-deps /tmp/dist/*.whl \
 && rm -rf /tmp/dist \
 && useradd --create-home --uid 10001 sqlguard
USER sqlguard
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8787/v1/health', timeout=2)" || exit 1
ENTRYPOINT ["sqlguardllm", "serve", "--host", "0.0.0.0"]
CMD ["--policy", "/policy/policy.yaml"]
