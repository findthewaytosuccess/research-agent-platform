#!/usr/bin/env bash
set -euo pipefail

# Run on the Linux GPU host. Keep the training/Transformers environments intact.
ROOT=${RESEARCH_ROOT:-/data/researchagent}
UV="$ROOT/tools/uv/bin/uv"
export UV_CACHE_DIR="$ROOT/cache/uv"
export TMPDIR="$ROOT/tmp"
export UV_HTTP_TIMEOUT=120
export UV_CONCURRENT_DOWNLOADS=6
mkdir -p "$TMPDIR" "$UV_CACHE_DIR"
if [ ! -x "$ROOT/venv-vllm/bin/python" ]; then
    "$UV" venv --python /usr/bin/python3 "$ROOT/venv-vllm"
fi

# PyPI's default v0.21 binary uses CUDA 13. Use the official CUDA 12.9 build.
WHEEL=${VLLM_WHEEL_PATH:-https://github.com/vllm-project/vllm/releases/download/v0.21.0/vllm-0.21.0%2Bcu129-cp38-abi3-manylinux_2_34_x86_64.whl}
"$UV" pip install --python "$ROOT/venv-vllm/bin/python" \
    --torch-backend cu129 --default-index https://mirrors.aliyun.com/pypi/simple \
    "$WHEEL" 'transformers==5.16.1' 'bitsandbytes==0.48.2'
"$ROOT/venv-vllm/bin/python" -c \
    'import torch,vllm,vllm._C; print(vllm.__version__,torch.__version__,torch.version.cuda,torch.cuda.is_available())'
"$UV" pip check --python "$ROOT/venv-vllm/bin/python"
