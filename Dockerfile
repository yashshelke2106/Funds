# The pipeline and its tests with the exact versions of requirements.lock. The raw files are not in the image; mount data/.
#
#   docker build -t funds .
#   docker run --rm -v "$PWD/data:/app/data" -v "$PWD/data/raw:/app/data/raw:ro" funds       rebuild everything, no network
#   docker run --rm funds python -m pytest -q                                                the tests alone
#
# In PowerShell write ${PWD} for $PWD. On Linux add --user "$(id -u):$(id -g)" if data/ does not belong to user 1000. The
# memo, README and dashboard files are written inside the container; mount the whole project on /app to keep them.

# The digest is that of 3.12-slim on 2026-12-29. Dependabot proposes newer ones.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --uid 1000 --create-home app
WORKDIR /app

# Before the code, so that a code change does not install everything again.
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

# Writable for every user, because the pipeline rewrites its documents here and --user can be anyone.
COPY --chown=app --chmod=a+rwX . .
RUN chmod a+rwx /app
USER app

CMD ["python", "run_pipeline.py", "--offline"]
