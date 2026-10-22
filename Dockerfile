FROM node:22.23.3-bookworm-slim AS node

FROM python:3.12.12-slim-bookworm

ENV VIRTUAL_ENV=/app/venv \
    PATH="/app/venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FIREFOX_BIN=/usr/bin/firefox-esr

WORKDIR /app

# Firefox's Debian package supplies its GTK/X11 libraries for headless tests.
# libgomp1 supports native inference wheels; fonts keep layout fixtures usable.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates firefox-esr fonts-dejavu-core libgomp1 libstdc++6 make \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /tmp/omnirush

# The vanilla frontend only needs the Node executable for its built-in tests.
COPY --from=node /usr/local/bin/node /usr/local/bin/node

COPY backend/requirements.lock backend/requirements.lock
RUN python -m venv /app/venv \
    && /app/venv/bin/python -m pip install --no-cache-dir --no-deps -r backend/requirements.lock \
    && /app/venv/bin/python -m pip check

COPY backend/ backend/
COPY frontend/ frontend/
COPY Makefile .python-version .nvmrc ./

EXPOSE 8000
VOLUME ["/app/data", "/app/uploads"]

CMD ["/app/venv/bin/python", "-m", "uvicorn", "main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
