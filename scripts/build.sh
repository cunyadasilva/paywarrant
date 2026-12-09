#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v solc >/dev/null 2>&1; then
  echo "solc not found in PATH" >&2
  exit 1
fi

rm -rf artifacts
mkdir -p artifacts web/abi
solc \
  --base-path . \
  --include-path node_modules \
  --include-path . \
  --evm-version shanghai \
  --optimize \
  --abi \
  --bin \
  --overwrite \
  -o artifacts \
  contracts/PayeeRegistry.sol \
  contracts/PayWarrant.sol

python3 - <<'PY'
import json
from pathlib import Path

for name in ("PayeeRegistry", "PayWarrant"):
    abi = json.loads(Path(f"artifacts/{name}.abi").read_text())
    Path(f"web/abi/{name}.json").write_text(json.dumps(abi, indent=2) + "\n")
    print(f"{name}: {len(abi)} ABI entries")
PY
