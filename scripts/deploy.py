#!/usr/bin/env python3
"""Deploy PayeeRegistry and PayWarrant to QDay Aevum testnet."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from eth_abi import encode
from eth_account import Account
from eth_utils import to_checksum_address

ROOT = Path(__file__).resolve().parent.parent
RPC = os.environ.get("QDAY_RPC", "https://rpc-test.qday.info")
CHAIN_ID = 44005
TUSD8 = os.environ.get("TUSD8_ADDRESS", "0x456569838f1d43009A91ebA4263147Afd7233483")
EXPLORER = "https://explorer-test.qday.info"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"


def rpc(method: str, params: list):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    req = urllib.request.Request(
        RPC,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": UA},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"RPC {method} failed: HTTP {exc.code} {exc.read().decode(errors='replace')[:200]}") from exc
    if "error" in body:
        raise SystemExit(f"RPC {method} error: {body['error']}")
    return body.get("result")


def wait_receipt(tx_hash: str, timeout: int = 120) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        receipt = rpc("eth_getTransactionReceipt", [tx_hash])
        if receipt:
            if int(receipt.get("status", "0x0"), 16) != 1:
                raise SystemExit(f"transaction reverted: {tx_hash}")
            return receipt
        time.sleep(2)
    raise SystemExit(f"timeout waiting for receipt: {tx_hash}")


def send_contract(account, to: str | None, data: str) -> dict:
    nonce = int(rpc("eth_getTransactionCount", [account.address, "pending"]), 16)
    tx = {
        "chainId": CHAIN_ID,
        "nonce": nonce,
        "gasPrice": int(rpc("eth_gasPrice", []), 16),
        "data": data,
        "value": 0,
    }
    if to is not None:
        tx["to"] = to_checksum_address(to)
    call = {"from": account.address, "data": data, "value": "0x0"}
    if to is not None:
        call["to"] = to
    estimate = int(rpc("eth_estimateGas", [call]), 16)
    tx["gas"] = int(estimate * 1.25) + 50_000
    signed = account.sign_transaction(tx)
    raw = signed.raw_transaction.hex()
    if not raw.startswith("0x"):
        raw = "0x" + raw
    tx_hash = rpc("eth_sendRawTransaction", [raw])
    print(f"submitted {tx_hash}")
    receipt = wait_receipt(tx_hash)
    print(f"confirmed block={int(receipt['blockNumber'], 16)} status=1")
    return receipt


def deploy(account, name: str, args: bytes = b"") -> str:
    artifact = ROOT / "artifacts" / f"{name}.bin"
    if not artifact.exists():
        raise SystemExit(f"missing artifact {artifact}; run ./scripts/build.sh first")
    code = "0x" + artifact.read_text().strip() + args.hex()
    print(f"deploying {name}")
    receipt = send_contract(account, None, code)
    address = receipt["contractAddress"]
    print(f"{name} = {address}")
    return address


def update_config(registry: str, paywarrant: str) -> None:
    config = ROOT / "web" / "config.js"
    content = config.read_text() if config.exists() else ""
    template = f"""window.PAYWARRANT_CONFIG = {{
  chainId: 44005,
  chainName: "QDay Aevum Testnet",
  rpcUrl: "{RPC}",
  explorerUrl: "{EXPLORER}",
  nativeSymbol: "tQDAY",
  tUSD8Address: "{TUSD8}",
  registryAddress: "{registry}",
  paywarrantAddress: "{paywarrant}",
  demoInvoiceIds: [1, 2, 3, 4, 5]
}};
"""
    if "window.PAYWARRANT_CONFIG" not in content:
        content = template
    else:
        import re

        content = re.sub(r'registryAddress:\s*"[^"]*"', f'registryAddress: "{registry}"', content)
        content = re.sub(r'paywarrantAddress:\s*"[^"]*"', f'paywarrantAddress: "{paywarrant}"', content)
    config.write_text(content)


def load_key() -> str:
    key = os.environ.get("PRIVATE_KEY", "").strip()
    if key:
        return key
    key_file = os.environ.get("PAYWARRANT_KEY_FILE", "").strip()
    if key_file:
        content = Path(key_file).read_text()
        for name in ("PRIVATE_KEY", "WALLET_EVM_STANDALONE_PRIVATE_KEY"):
            match = __import__("re").search(rf"^{name}\s*=\s*(.+)$", content, __import__("re").M)
            if match:
                return match.group(1).strip().strip('"').strip("'")
    raise SystemExit("PRIVATE_KEY or PAYWARRANT_KEY_FILE is required for deployment")


def main() -> None:
    account = Account.from_key(load_key())

    actual_chain = int(rpc("eth_chainId", []), 16)
    if actual_chain != CHAIN_ID:
        raise SystemExit(f"wrong chain: expected {CHAIN_ID}, got {actual_chain}")

    summary_path = ROOT / "deployments" / "aevum-44005.json"
    if summary_path.exists():
        existing = json.loads(summary_path.read_text())
        if existing.get("contracts", {}).get("PayWarrant", {}).get("address"):
            print("existing deployment found; redeploying and overwriting summary")

    registry = deploy(account, "PayeeRegistry")
    constructor_args = encode(["address", "address"], [TUSD8, registry])
    paywarrant = deploy(account, "PayWarrant", constructor_args)

    summary = {
        "network": "QDay Aevum Testnet",
        "chainId": CHAIN_ID,
        "rpcUrl": RPC,
        "explorerUrl": EXPLORER,
        "deployer": account.address,
        "tUSD8": TUSD8,
        "contracts": {
            "PayeeRegistry": {"address": registry},
            "PayWarrant": {"address": paywarrant},
        },
    }
    summary_path.write_text(json.dumps(summary, indent=2) + "\n")
    update_config(registry, paywarrant)

    print("deployed and wrote", summary_path)
    print("registry", registry)
    print("paywarrant", paywarrant)


if __name__ == "__main__":
    main()
