#!/usr/bin/env bash
# Run ON THE PI, once. No sudo needed (the Pi OS image has gcc, make, wget, python3).
# Builds llama.cpp at the last commit that still loads Q4_0_4_4 GGUF files.
# Commit 19d8762 (PR #10446, merged 7 Dec 2024) removed that file type, so we
# pin its parent, c2a16c0 (7 Dec 2024).
# Source: https://github.com/ggml-org/llama.cpp/commit/19d8762ab61df8286367588a80b9c7db4cb568db
# Uses the legacy Makefile (needs LLAMA_MAKEFILE=1), which on aarch64 compiles
# with -mcpu=native, so the Cortex-A76 dot-product kernels for Q4_0_4_4 are on.
set -euo pipefail

COMMIT=c2a16c0bdbe2e51adf318918bad82f0c3e3d6f3b
WORK="$HOME/pi_bench"
mkdir -p "$WORK" && cd "$WORK"

if [ ! -d llama.cpp ]; then
  # (if the Pi's internet is slow, copy llama.tar.gz here from the laptop first)
  [ -s llama.tar.gz ] || wget -q -O llama.tar.gz "https://github.com/ggml-org/llama.cpp/archive/${COMMIT}.tar.gz"
  tar xzf llama.tar.gz
  mv "llama.cpp-${COMMIT}" llama.cpp
  rm llama.tar.gz
fi
echo "$COMMIT" > "$WORK/llama_cpp_commit.txt"

cd llama.cpp
LLAMA_MAKEFILE=1 make -j4 llama-bench llama-quantize
mkdir -p build/bin
ln -sf "$PWD/llama-bench" build/bin/llama-bench
ln -sf "$PWD/llama-quantize" build/bin/llama-quantize

echo "Built llama.cpp at $COMMIT"
ls -l build/bin/

# Record the machine (goes into the paper's setup description)
{
  echo "model: $(tr -d '\0' < /proc/device-tree/model)"
  echo "kernel: $(uname -a)"
  grep -E '^(PRETTY_NAME)=' /etc/os-release
  echo "gcc: $(gcc --version | head -1)"
  free -h
  echo "throttled_at_setup: $(vcgencmd get_throttled)"
  echo "temp_at_setup: $(vcgencmd measure_temp)"
  echo "ext5v: $(vcgencmd pmic_read_adc EXT5V_V 2>/dev/null || echo n/a)"
  echo "cooling: $(cat /sys/class/thermal/cooling_device0/type 2>/dev/null || echo n/a)"
} | tee "$WORK/machine.txt"
