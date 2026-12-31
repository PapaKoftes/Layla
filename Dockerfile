FROM python:3.12-slim

WORKDIR /app

# Build dependencies for llama-cpp-python (compiled from source)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ cmake make git curl \
    && rm -rf /var/lib/apt/lists/*

COPY agent/requirements.txt ./requirements.txt
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY agent/ ./agent/
COPY personalities/ ./personalities/

# Models and database are mounted at runtime — do not bake into image.
# Mount a workspace and set sandbox_root in runtime_config to a path inside the mount (e.g. /data/workspace).
VOLUME ["/app/models", "/app/data"]

ENV PYTHONUNBUFFERED=1
WORKDIR /app/agent

# Persist DB, runtime_config.json, and models under the mounted /app/data volume.
# The app resolves all of these from LAYLA_DATA_DIR (db_connection.py / runtime_safety.py);
# the old LAYLA_DB_PATH was read nowhere, so the DB silently landed outside the volume.
ENV LAYLA_DATA_DIR=/app/data
# Callers reach a container over its own network, never loopback. Publish the port as 127.0.0.1:8000:8000.
ENV LAYLA_IN_CONTAINER=1

EXPOSE 8000

# Resource caps: prefer docker run --cpus=... --memory=... (see docs/RUNBOOKS.md).
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
