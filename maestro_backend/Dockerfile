# syntax=docker/dockerfile:1

# Runtime base image. Default: NVIDIA CUDA runtime (GPU capable, compatible with
# driver 575.x). For CPU-only hosts (and Apple Silicon / ARM) docker-compose.cpu.yml
# passes BASE_IMAGE=ubuntu:24.04 and a CPU torch index (see TORCH_INDEX_URL).
ARG BASE_IMAGE=nvidia/cuda:12.9.1-base-ubuntu24.04
ARG BUILDER_IMAGE=ubuntu:24.04

# -----------------------------------------------------------------------------
# Stage 1: builder - compilers and -dev headers live here only. Everything is
# installed into a virtualenv that the runtime stage copies.
# -----------------------------------------------------------------------------
FROM ${BUILDER_IMAGE} AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    git \
    python3 \
    python3-dev \
    python3-pip \
    python3-setuptools \
    python3-wheel \
    python3-venv \
    libffi-dev \
    libjpeg-dev \
    libopenjp2-7-dev \
    libcairo2-dev \
    libpango1.0-dev \
    && rm -rf /var/lib/apt/lists/*

ENV VIRTUAL_ENV=/opt/venv
RUN python3 -m venv $VIRTUAL_ENV
ENV PATH="$VIRTUAL_ENV/bin:$PATH"

# requirements.lock is the fully pinned, resolved set (see requirements.txt for
# how it is generated). Set TORCH_INDEX_URL (e.g. https://download.pytorch.org/whl/cpu)
# to install torch/torchvision/torchaudio from that index instead of PyPI; the
# CUDA runtime wheels (nvidia-*, triton) are then skipped. The lock pins torch
# 2.8.0, and a "2.8.0+cpu" wheel satisfies that pin.
ARG TORCH_INDEX_URL=""
COPY requirements.lock /tmp/requirements.lock
RUN if [ -n "$TORCH_INDEX_URL" ]; then \
        grep -E '^(torch|torchvision|torchaudio)==' /tmp/requirements.lock > /tmp/torch.txt \
        && pip install --no-cache-dir -r /tmp/torch.txt --index-url "$TORCH_INDEX_URL" \
        && grep -Ev '^(nvidia-|triton)' /tmp/requirements.lock > /tmp/requirements.filtered \
        && pip install --no-cache-dir --no-deps -r /tmp/requirements.filtered; \
    else \
        pip install --no-cache-dir --no-deps -r /tmp/requirements.lock; \
    fi

# -----------------------------------------------------------------------------
# Stage 2: runtime - only shared libraries, no compilers.
# -----------------------------------------------------------------------------
FROM ${BASE_IMAGE}

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    # WeasyPrint / image runtime libraries
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libpangocairo-1.0-0 \
    libharfbuzz0b \
    libffi8 \
    libjpeg-turbo8 \
    libopenjp2-7 \
    libcairo2 \
    libgdk-pixbuf2.0-0 \
    libfribidi0 \
    libglib2.0-0 \
    pandoc \
    && rm -rf /var/lib/apt/lists/*

# Run the app as an unprivileged user. The ubuntu base images ship a default
# "ubuntu" user on uid/gid 1000, so remove it first. Override the ids at build
# time (--build-arg APP_UID=...) to match the owner of your bind-mounted dirs.
ARG APP_UID=1000
ARG APP_GID=1000
RUN if id ubuntu >/dev/null 2>&1; then userdel -r ubuntu; fi \
    && if getent group ubuntu >/dev/null 2>&1; then groupdel ubuntu; fi \
    && groupadd -g ${APP_GID} app \
    && useradd -m -u ${APP_UID} -g ${APP_GID} -s /usr/sbin/nologin app

COPY --from=builder /opt/venv /opt/venv
ENV VIRTUAL_ENV=/opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Model/cache locations live under the app user's home (compose mounts the host
# model cache at /home/app/.cache/huggingface).
ENV HOME=/home/app
ENV HF_HOME=/home/app/.cache/huggingface
# marker downloads a font on first use into site-packages/static by default, which the
# non-root app user cannot write; keep it in the persistent datalab cache instead.
# (FONT_PATH must be set too: marker computes its default from the class-level FONT_DIR.)
ENV FONT_DIR=/home/app/.cache/datalab/fonts \
    FONT_PATH=/home/app/.cache/datalab/fonts/GoNotoCurrent-Regular.ttf
ENV PYTHONPATH=/app

# Pre-create the mount points owned by the app user so fresh named volumes and
# new bind mounts start with the right ownership.
RUN mkdir -p /app/ai_researcher/data /app/data /app/reports \
        /home/app/.cache/huggingface /home/app/.cache/datalab \
    && chown -R app:app /app /home/app

# Copy the application code (line endings are enforced by .gitattributes)
COPY --chown=app:app . /app/
RUN chmod +x /app/start.sh /app/docker-entrypoint.sh

# Expose port for FastAPI
EXPOSE 8000

# The entrypoint starts as root only to fix ownership of mounted data dirs left
# behind by earlier root-run containers, then drops to the app user.
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["/app/start.sh"]
