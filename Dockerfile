# Debian slim uses glibc, keeping compatibility broad for future native tools.
FROM python:3.12-slim-bookworm AS app-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MEDIASYNC_HOST=0.0.0.0 \
    MEDIASYNC_PORT=8080 \
    MEDIASYNC_DB=/data/mediasync.sqlite3

WORKDIR /opt/mediasync
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && groupadd --system --gid 10001 mediasync \
    && useradd --system --uid 10001 --gid mediasync --home-dir /nonexistent --shell /usr/sbin/nologin mediasync \
    && mkdir -p /data /work /output /logs \
    && chown -R mediasync:mediasync /opt/mediasync /data /work /output /logs

USER mediasync:mediasync

# Small web/API image: Python and application only.
FROM app-base AS api
EXPOSE 8080
ENTRYPOINT ["python"]
CMD ["-m", "mediasync.api"]

# Build the pinned upstream RedSync release outside the final runtime image.
FROM golang:1.27.4-bookworm AS redsync-builder
ARG REDSYNC_VERSION=v0.2.2
RUN apt-get update \
    && apt-get install -y --no-install-recommends git make \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch "${REDSYNC_VERSION}" https://github.com/720pixel/RedSync.git /build/RedSync
WORKDIR /build/RedSync
RUN make VERSION="${REDSYNC_VERSION#v}" build \
    && install -D RedSync /out/bin/RedSync \
    && install -D LICENSE /out/licenses/RedSync/LICENSE \
    && install -D NOTICE /out/licenses/RedSync/NOTICE

# Tool-bearing worker image: media utilities and RedSync are kept out of the API image.
FROM app-base AS worker
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg mediainfo mkvtoolnix \
    && rm -rf /var/lib/apt/lists/*
COPY --from=redsync-builder /out/bin/RedSync /usr/local/bin/RedSync
COPY --from=redsync-builder /out/licenses/RedSync /usr/share/licenses/RedSync
USER mediasync:mediasync
ENTRYPOINT ["python"]
CMD ["-m", "mediasync.workers.runner"]
