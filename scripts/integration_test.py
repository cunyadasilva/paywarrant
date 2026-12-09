#!/usr/bin/env python3
"""Live safety and settlement checks against deployed QDay Aevum contracts."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from eth_abi import decode, encode
from eth_account import Account
from eth_utils import keccak

from deploy import CHAIN_ID, ROOT, load_key, rpc, send_contract, wait_receipt

TUSD8 = os.environ.get("TUSD8_ADDRESS", "0x456569838f1d43009A91ebA4263147Afd7233483")
PAYEE_PAYOUT = os.environ.get("PAYEE_PAYOUT", "0xdd99BF5e4509D289Df2E0819ba4fecf56C10903a")
ALT_PAYOUT = os.environ.get("ALT_PAYOUT", "0xe47442960a245258FbF5A591369b01C89aE007DC")


def selector(signature: str) -> str:
    return "0x" + keccak(text=signature)[:4].hex()


def load_addresses() -> tuple[str, str]:
    data = json.loads((ROOT / "deployments" / "aevum-44005.json").read_text())
    return data["contracts"]["PayeeRegistry"]["address"], data["contracts"]["PayWarrant"]["address"]


def call(address: str, data: str):
    return rpc("eth_call", [{"to": address, "data": data, "value": "0x0"}, "latest"])


def call_uint(address: str, signature: str) -> int:
    out = call(address, selector(signature))
    return int(out, 16)


def token_balance(address: str) -> int:
    data = selector("balanceOf(address)") + encode(["address"], [address]).hex()
    return int(call(TUSD8, data), 16)


def verify_call(address: str, signature: str, types: list[str], values: list, returns: list[str]):
    data = selector(signature) + encode(types, values).hex()
    raw = call(address, data)
    return decode(returns, bytes.fromhex(raw[2:]))


def send(address: str, signature: str, types: list[str], values: list, account) -> dict:
    data = selector(signature) + encode(types, values).hex()
    receipt = send_contract(account, address, data)
    return receipt


def must_revert(address: str, signature: str, types: list[str], values: list, sender: str) -> None:
    data = selector(signature) + encode(types, values).hex()
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "eth_call",
        "params": [{"from": sender, "to": address, "data": data, "value": "0x0"}, "latest"],
    }
    import urllib.request

    req = urllib.request.Request(
        "https://rpc-test.qday.info",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 Chrome/131"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        body = json.loads(response.read())
    if "error" not in body:
        raise SystemExit(f"expected revert but call succeeded: {signature}")


def main() -> None:
    key = load_key()
    account = Account.from_key(key)
    registry, paywarrant = load_addresses()

    if int(rpc("eth_chainId", []), 16) != CHAIN_ID:
        raise SystemExit("wrong chain")

    print("payer", account.address)
    print("registry", registry)
    print("paywarrant", paywarrant)
    print("payee payout", PAYEE_PAYOUT)

    handle = "northstar.logistics"
    legal_text = "Northstar Logistics Ltd | SG | UEN 202412345Z"
    legal_hash = keccak(text=legal_text)
    uri = "https://paywarrant.example/identity/northstar.json"

    existing = verify_call(
        registry, "agentByHandle(string)", ["string"], [handle], ["uint256"]
    )[0]
    if existing == 0:
        receipt = send(
            registry,
            "registerPayee(string,bytes32,address,string)",
            ["string", "bytes32", "address", "string"],
            [handle, legal_hash, PAYEE_PAYOUT, uri],
            account,
        )
        print("registered payee tx", receipt["transactionHash"])
        agent_id = verify_call(
            registry, "agentByHandle(string)", ["string"], [handle], ["uint256"]
        )[0]
    else:
        agent_id = existing
        print("reusing payee agent", agent_id)

    if agent_id == 0:
        raise SystemExit("payee registration failed")
    print("agent", agent_id)

    # A second identity keeps the registry view useful in the UI.
    second = "acme.treasury"
    if verify_call(registry, "agentByHandle(string)", ["string"], [second], ["uint256"])[0] == 0:
        receipt = send(
            registry,
            "registerPayee(string,bytes32,address,string)",
            ["string", "bytes32", "address", "string"],
            [second, keccak(text="Acme Treasury Pte Ltd | SG | UEN 202598765Z"), ALT_PAYOUT, uri],
            account,
        )
        print("registered second payee tx", receipt["transactionHash"])

    amount = 10_000  # 0.01 tUSD8
    due_at = int(time.time()) + 7 * 24 * 3600
    ref = keccak(text="INV-2026-0001")

    before_id = call_uint(paywarrant, "nextInvoiceId()")
    receipt = send(
        paywarrant,
        "createInvoice(uint256,uint256,bytes32,uint64)",
        ["uint256", "uint256", "bytes32", "uint64"],
        [agent_id, amount, ref, due_at],
        account,
    )
    invoice_id = before_id
    print("created invoice", invoice_id, "tx", receipt["transactionHash"])

    status, reason = verify_call(
        paywarrant, "preflight(uint256)", ["uint256"], [invoice_id], ["uint8", "bytes32"]
    )
    print("preflight", status, reason.hex())
    if status != 1 or reason != keccak(text="READY"):
        raise SystemExit("expected READY preflight")

    # Changing the payout must block the stale invoice.
    receipt = send(
        registry,
        "updatePayee(uint256,string,bytes32,address)",
        ["uint256", "string", "bytes32", "address"],
        [agent_id, handle, legal_hash, ALT_PAYOUT],
        account,
    )
    print("changed payout tx", receipt["transactionHash"])
    status, reason = verify_call(
        paywarrant, "preflight(uint256)", ["uint256"], [invoice_id], ["uint8", "bytes32"]
    )
    print("preflight after change", status, reason.hex())
    if reason != keccak(text="PAYOUT_CHANGED"):
        raise SystemExit("expected PAYOUT_CHANGED")
    must_revert(paywarrant, "payInvoice(uint256)", ["uint256"], [invoice_id], account.address)
    print("blocked stale payment as expected")

    # Restore the approved payout and settle exact amount.
    receipt = send(
        registry,
        "updatePayee(uint256,string,bytes32,address)",
        ["uint256", "string", "bytes32", "address"],
        [agent_id, handle, legal_hash, PAYEE_PAYOUT],
        account,
    )
    print("restored payout tx", receipt["transactionHash"])

    payer_before = token_balance(account.address)
    payee_before = token_balance(PAYEE_PAYOUT)
    approval = send(
        TUSD8,
        "approve(address,uint256)",
        ["address", "uint256"],
        [paywarrant, amount],
        account,
    )
    print("approved tUSD8 tx", approval["transactionHash"])
    receipt = send(paywarrant, "payInvoice(uint256)", ["uint256"], [invoice_id], account)
    print("settled tx", receipt["transactionHash"])
    payer_after = token_balance(account.address)
    payee_after = token_balance(PAYEE_PAYOUT)
    print("payer delta", payer_before - payer_after, "payee delta", payee_after - payee_before)
    if payer_before - payer_after != amount or payee_after - payee_before != amount:
        raise SystemExit("exact amount check failed")

    receipt_hash = call(paywarrant, selector("receiptHash(uint256)") + encode(["uint256"], [invoice_id]).hex())
    print("receipt hash", receipt_hash)

    must_revert(paywarrant, "payInvoice(uint256)", ["uint256"], [invoice_id], account.address)
    print("double payment blocked as expected")

    # Create a ready invoice, prove revocation blocks it, then reinstate it for the UI.
    before_id = call_uint(paywarrant, "nextInvoiceId()")
    receipt = send(
        paywarrant,
        "createInvoice(uint256,uint256,bytes32,uint64)",
        ["uint256", "uint256", "bytes32", "uint64"],
        [agent_id, 20_000, keccak(text="INV-2026-0002"), due_at],
        account,
    )
    invoice_two = before_id
    print("created invoice", invoice_two, "tx", receipt["transactionHash"])

    receipt = send(registry, "revokePayee(uint256)", ["uint256"], [agent_id], account)
    print("revoked tx", receipt["transactionHash"])
    status, reason = verify_call(
        paywarrant, "preflight(uint256)", ["uint256"], [invoice_two], ["uint8", "bytes32"]
    )
    print("preflight after revoke", status, reason.hex())
    if reason != keccak(text="PAYEE_REVOKED"):
        raise SystemExit("expected PAYEE_REVOKED")
    must_revert(paywarrant, "payInvoice(uint256)", ["uint256"], [invoice_two], account.address)
    print("revoked payment blocked as expected")

    receipt = send(registry, "reinstatePayee(uint256)", ["uint256"], [agent_id], account)
    print("reinstated tx", receipt["transactionHash"])
    status, reason = verify_call(
        paywarrant, "preflight(uint256)", ["uint256"], [invoice_two], ["uint8", "bytes32"]
    )
    if status != 1:
        raise SystemExit("expected invoice two READY after reinstatement")
    print("invoice two READY for UI demo")

    print("PASS: CoP settlements, change detection, revocation and replay guards verified")


if __name__ == "__main__":
    main()
