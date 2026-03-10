# syntax=docker/dockerfile:1
#
# Default (open source): builds everything from scratch
#   docker build -f rvc_service/Dockerfile -t rvc-service .
#
# Fast (pre-built base): skips the slow dependency stage
#   docker build -f rvc_service/Dockerfile \
#     --build-arg BASE_IMAGE=victoranyirah/rvc-service-base:latest \
#     -t rvc-service .

ARG BASE_IMAGE=deps

# ── Stage 1: slow dependencies ────────────────────────────────────────────────
# Skipped entirely when BASE_IMAGE is overridden to a pre-built image.
FROM nvidia/cuda:12.1.0-cudnn8-runtime-ubuntu22.04 AS deps

ENV DEBIAN_FRONTEND=noninteractive \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    VECLIB_MAXIMUM_THREADS=1 \
    RVC_VOICES_DIR=/workspace/voices \
    RVC_DEVICE=cuda \
    RVC_F0_METHOD=pm \
    PORT=8001

RUN apt-get update && apt-get install -y --no-install-recommends \
        python3.10 python3.10-dev python3.10-venv python3-pip \
        libsndfile1 ffmpeg git build-essential cmake ninja-build \
    && rm -rf /var/lib/apt/lists/* \
    && update-alternatives --install /usr/bin/python3 python3 /usr/bin/python3.10 1 \
    && update-alternatives --install /usr/bin/python  python  /usr/bin/python3.10 1

WORKDIR /app

RUN pip install --no-cache-dir \
        "torch<2.6" "torchaudio<2.6" \
        --index-url https://download.pytorch.org/whl/cu121

COPY rvc_service/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

RUN python3 -c "\
from rvc_python.infer import RVCInference; \
import os; r = RVCInference(); \
os.makedirs(os.path.dirname(r.hubert_path), exist_ok=True)" && \
    python3 -c "\
from rvc_python.infer import RVCInference; \
r = RVCInference(); \
import urllib.request; \
urllib.request.urlretrieve( \
  'https://huggingface.co/Daswer123/RVC_Base/resolve/main/hubert_base.pt', \
  r.hubert_path)"

# ── Stage 2: application ──────────────────────────────────────────────────────
FROM ${BASE_IMAGE}

RUN apt-get update && apt-get install -y --no-install-recommends curl unzip \
    && rm -rf /var/lib/apt/lists/*

COPY rvc_service/main.py ./main.py
COPY rvc_service/entrypoint.sh ./entrypoint.sh
RUN chmod +x ./entrypoint.sh

EXPOSE 8001

ENTRYPOINT ["./entrypoint.sh"]
