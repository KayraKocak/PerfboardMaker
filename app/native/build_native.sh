#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CPP_FILE="$SCRIPT_DIR/router_core.cpp"

if [[ "$(uname -s)" == "Darwin" ]]; then
    OUT_FILE="$SCRIPT_DIR/router_core.dylib"
else
    OUT_FILE="$SCRIPT_DIR/router_core.so"
fi

CXX="${CXX:-}"
if [[ -z "$CXX" ]]; then
    if command -v g++ >/dev/null 2>&1; then
        CXX="g++"
    elif command -v clang++ >/dev/null 2>&1; then
        CXX="clang++"
    else
        echo "Error: g++ or clang++ is required to build $OUT_FILE." >&2
        exit 1
    fi
fi

"$CXX" -O3 -shared -fPIC -std=c++17 -pthread "$CPP_FILE" -o "$OUT_FILE"
echo "Built $OUT_FILE successfully using $CXX"
