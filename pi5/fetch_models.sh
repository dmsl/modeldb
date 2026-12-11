#!/usr/bin/env bash
# Run ON THE PI after setup.sh. Downloads the three models straight onto the Pi
# (about 11.2 GB), checks their SHA-256 against the Hugging Face file pages, and
# converts the two Q8_0 files to Q4_0_4_4 with the pinned llama.cpp build.
#
# Sources (checked 4 Dec 2026):
#  - Phi-3.5-mini-instruct Q4_0_4_4 exists ready-made (bartowski), 2.18 GB.
#  - OLMoE-1B-7B-0924 (base) and Qwen2.5-1.5B (base): no Q4_0_4_4 file is still
#    online, so we fetch Q8_0 and requantize. Speed should match a direct
#    quantization closely; the paper must say we requantized from Q8_0.
set -euo pipefail

WORK="$HOME/pi_bench"
Q="$WORK/llama.cpp/build/bin/llama-quantize"
mkdir -p "$WORK/models" "$WORK/src"

fetch() {  # url  dest  sha256
  local url="$1" dest="$2" want="$3"
  if [ ! -f "$dest" ]; then
    echo "downloading $(basename "$dest")"
    wget -c -q --show-progress -O "$dest.part" "$url"
    mv "$dest.part" "$dest"
  fi
  echo "checking sha256 of $(basename "$dest")"
  echo "$want  $dest" | sha256sum -c -
}

fetch "https://huggingface.co/bartowski/Phi-3.5-mini-instruct-GGUF/resolve/main/Phi-3.5-mini-instruct-Q4_0_4_4.gguf" \
      "$WORK/models/Phi-3.5-mini-instruct-Q4_0_4_4.gguf" \
      d732ee9149ed3127969a0ebef76c458eca838bc11a40a63aea10a58780470746

fetch "https://huggingface.co/QuantFactory/Qwen2.5-1.5B-GGUF/resolve/main/Qwen2.5-1.5B.Q8_0.gguf" \
      "$WORK/src/Qwen2.5-1.5B-Q8_0.gguf" \
      a7d1fe4d251eb42b531d169551ebd0befc83c85f304f13825cba5e65e7dba330

fetch "https://huggingface.co/allenai/OLMoE-1B-7B-0924-GGUF/resolve/main/olmoe-1b-7b-0924-q8_0.gguf" \
      "$WORK/src/OLMoE-1B-7B-0924-Q8_0.gguf" \
      f2049d5ac4a1c226bedb5b704dab0098d938199e7ddc052662e9159fab50e1b7

until [ -x "$Q" ] && ! pgrep -f setup.sh >/dev/null; do
  echo "waiting for setup.sh to finish building llama-quantize..."; sleep 30
done

for name in Qwen2.5-1.5B OLMoE-1B-7B-0924; do
  out="$WORK/models/${name}-Q4_0_4_4-from-Q8_0.gguf"
  if [ ! -f "$out" ]; then
    echo "requantizing $name to Q4_0_4_4"
    "$Q" --allow-requantize "$WORK/src/${name}-Q8_0.gguf" "$out" Q4_0_4_4 4
  fi
done

echo
echo "Model files (published sizes: Phi 2.175 GB, OLMoE 3.926 GB, Qwen 1.12 GB):"
ls -l --block-size=MB "$WORK/models"
sha256sum "$WORK/models"/*.gguf | tee "$WORK/models_sha256.txt"
df -h "$HOME" | tail -1
echo "Once bench.py has finished you can delete $WORK/src to free about 9 GB."
