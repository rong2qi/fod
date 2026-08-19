FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    FRONTEND_DIR=/srv/fod/frontend

WORKDIR /srv/fod

RUN groupadd --system --gid 10001 fod \
    && useradd --system --uid 10001 --gid fod --home-dir /srv/fod --shell /usr/sbin/nologin fod

COPY backend/requirements.txt /srv/fod/backend/requirements.txt
RUN python -m pip install --upgrade pip \
    && python -m pip install --requirement /srv/fod/backend/requirements.txt

COPY --chown=fod:fod backend /srv/fod/backend
COPY --chown=fod:fod frontend /srv/fod/frontend
COPY --chown=fod:fod deploy/scripts/check_worker_heartbeat.py /srv/fod/check_worker_heartbeat.py

WORKDIR /srv/fod/backend
USER fod

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
