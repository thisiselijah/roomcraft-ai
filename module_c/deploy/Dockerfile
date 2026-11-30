# Module C service image (linux/amd64; GPU through the NVIDIA container runtime).
#
#   docker build -f deploy/Dockerfile -t module-c .        # from module_c/
#
# Build args (1 = include):
#   WITH_TRANSFORMERS  MiniCPM5 through transformers on CUDA (MODULE_C_LLM=transformers)
#   WITH_SPATIALLM     .venv-spatiallm to recognize new rooms without a layout (CUDA)
#   WITH_BLENDER       Blender 4.5 for renders
# With all three off the image runs placement with llama.cpp (MODULE_C_LLM=llamacpp) on any CPU.
FROM python:3.11-slim-bookworm

ARG WITH_TRANSFORMERS=1
ARG WITH_SPATIALLM=1
ARG WITH_BLENDER=1

ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/pipeline MODULE_C_DATA_DIR=/data HF_HOME=/app/models/.hf

# libgl/libgomp: open3d; the X libraries: headless Blender.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl xz-utils libgl1 libglib2.0-0 libgomp1 \
        libx11-6 libxi6 libxxf86vm1 libxfixes3 libxrender1 libxkbcommon0 libsm6 libice6 libegl1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pipeline/requirements.txt pipeline/requirements-minicpm.txt pipeline/requirements-spatiallm.txt /tmp/req/
COPY service/requirements.txt /tmp/req/service.txt

RUN python -m venv /app/.venv \
    && /app/.venv/bin/pip install -r /tmp/req/requirements.txt -r /tmp/req/service.txt

RUN if [ "$WITH_TRANSFORMERS" = 1 ]; then \
        /app/.venv/bin/pip install 'torch==2.8.0' --index-url https://download.pytorch.org/whl/cu128 \
        && /app/.venv/bin/pip install -r /tmp/req/requirements-minicpm.txt; \
    fi

RUN if [ "$WITH_SPATIALLM" = 1 ]; then \
        python -m venv /app/.venv-spatiallm \
        && /app/.venv-spatiallm/bin/pip install 'torch==2.8.0' 'torchvision==0.23.0' --index-url https://download.pytorch.org/whl/cu128 \
        && /app/.venv-spatiallm/bin/pip install -r /tmp/req/requirements-spatiallm.txt \
        && /app/.venv-spatiallm/bin/pip install --no-index --find-links https://data.pyg.org/whl/torch-2.8.0+cu128.html 'torch-scatter==2.1.2+pt28cu128' \
        && /app/.venv-spatiallm/bin/pip install "https://github.com/Dao-AILab/flash-attention/releases/download/v2.8.3.post2/flash_attn-2.8.3.post2+cu12torch2.8cxx11abiTRUE-cp311-cp311-linux_x86_64.whl#sha256=92aabf18ecfcf5d620ac7fe97fafe88f83e714b7a790e4bf219dff4a404cfb38"; \
    fi

RUN if [ "$WITH_BLENDER" = 1 ]; then \
        mkdir -p /app/runtime \
        && curl -fL --retry 3 -o /tmp/blender.tar.xz https://download.blender.org/release/Blender4.5/blender-4.5.0-linux-x64.tar.xz \
        && echo "1188b95cc12321c770b631939f7c25a096910b6f884a990bf9c0f62d52b38aec  /tmp/blender.tar.xz" | sha256sum -c - \
        && tar -xJf /tmp/blender.tar.xz -C /app/runtime && rm /tmp/blender.tar.xz; \
    fi

COPY pipeline /app/pipeline
COPY service /app/service
COPY examples /app/examples
COPY deploy/entrypoint.sh /app/entrypoint.sh

VOLUME ["/data", "/app/models"]
EXPOSE 8110
ENTRYPOINT ["/app/entrypoint.sh"]
