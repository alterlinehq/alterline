#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$SCRIPT_DIR/.venv"

# Find Python 3.10
PY=""
for candidate in python3.10 python3 python; do
    if command -v "$candidate" &>/dev/null; then
        version=$("$candidate" -c "import sys; print(sys.version_info[:2])")
        if [ "$version" = "(3, 10)" ]; then
            PY="$candidate"
            break
        fi
    fi
done

if [ -z "$PY" ]; then
    echo "❌ Python 3.10 not found. Install it with: pyenv install 3.10.14"
    exit 1
fi

# Create venv if it doesn't exist
if [ ! -d "$VENV" ]; then
    echo "🔧 Creating Python 3.10 venv..."
    "$PY" -m venv "$VENV"
    "$VENV/bin/pip" install -q "pip<24.1"
    echo "📦 Installing dependencies..."
    "$VENV/bin/pip" install -r "$SCRIPT_DIR/requirements.txt"
    echo "✅ Setup complete"
fi

# Start the service
export RVC_VOICES_DIR="${RVC_VOICES_DIR:-voices}"
# Device selection:
#   cpu  — default; works on all platforms (~250ms/chunk on Apple Silicon)
#   cuda — NVIDIA GPU (~35ms/chunk)
#   mps  — NOT supported: RVC's decoder uses conv1d with >65536 output channels,
#           which exceeds the Metal GPU API limit. PYTORCH_ENABLE_MPS_FALLBACK=1
#           does not catch this because the limit is enforced inside the Metal
#           kernel, after PyTorch's dispatch layer.
# Pass RVC_DEVICE=cuda (or mps, unsupported) to override.
# Note: mps is not supported — RVC decoder conv1d exceeds the Metal 65536-channel limit.
export RVC_DEVICE="${RVC_DEVICE:-cpu}"
if [ "$RVC_DEVICE" = "mps" ]; then
    echo "⚠️  WARNING: RVC_DEVICE=mps is not supported (Metal conv1d >65536 channel limit)."
    echo "   Falling back to cpu. Set RVC_DEVICE=cpu to suppress this warning."
    export RVC_DEVICE="cpu"
fi
# Limit BLAS thread count — prevents threading-related segfaults on macOS
export OMP_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export MKL_NUM_THREADS=1
PORT="${PORT:-8001}"

cd "$SCRIPT_DIR/.."
echo "🎙  Starting RVC service on port $PORT (device=$RVC_DEVICE, voices=$RVC_VOICES_DIR)"
exec "$VENV/bin/uvicorn" rvc_service.main:app --host 0.0.0.0 --port "$PORT"
