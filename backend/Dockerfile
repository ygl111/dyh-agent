FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

ARG INSTALL_EMBEDDINGS=false

RUN addgroup --system app && adduser --system --ingroup app app
WORKDIR /app

# Keep the dependency layer independent from application source changes so
# Docker can reuse the comparatively expensive base/embedding dependencies.
COPY pyproject.toml ./
RUN INSTALL_EMBEDDINGS="$INSTALL_EMBEDDINGS" python - <<'PY'
import os
import subprocess
import sys
import tomllib

with open("pyproject.toml", "rb") as project_file:
    project = tomllib.load(project_file)

dependencies = list(project["build-system"]["requires"])
dependencies.extend(project["project"].get("dependencies", []))
if os.environ.get("INSTALL_EMBEDDINGS", "false").lower() == "true":
    # This service runs BGE-M3 on CPU. Installing the default Linux torch
    # wheel can pull several gigabytes of unused CUDA runtime libraries.
    subprocess.check_call([
        sys.executable,
        "-m",
        "pip",
        "install",
        "--index-url",
        "https://download.pytorch.org/whl/cpu",
        "--extra-index-url",
        "https://pypi.org/simple",
        "torch==2.8.0+cpu",
    ])
    dependencies.extend(
        project["project"].get("optional-dependencies", {}).get("embeddings", [])
    )

subprocess.check_call([sys.executable, "-m", "pip", "install", *dependencies])
PY

COPY pyproject.toml alembic.ini ./
COPY migrations ./migrations
COPY src ./src
RUN pip install --no-deps --no-build-isolation .

RUN mkdir -p /app/storage/uploads /app/storage/quarantine && chown -R app:app /app
RUN install -d -m 0700 -o app -g app /run/secrets/resumematch
USER app

EXPOSE 8000
CMD ["uvicorn", "resumematch.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
