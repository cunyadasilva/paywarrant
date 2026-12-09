#!/usr/bin/env python3
"""PayWarrant agent CLI: preflight, register, and settle invoices with a budget cap."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from eth_abi import decode, encode
from eth_account import Account
from eth_utils import keccak

from deploy import ROOT, rpc, send_contract

TUSD8 = os.environ.get("TUSD8_ADDRESS", "0x456569838f1d43009A91ebA4263147Afd7233483")


def load_key() -> str:
    key = os.environ.get("PRIVATE_KEY", "").strip()
    if key:
        return key
    key_file = os.environ.get("PAYWARRANT_KEY_FILE", "").strip()
    if key_file:
        content = Path(key_file).read_text()
        for name in ("PRIVATE_KEY", "WALLET_EVM_STANDALONE_PRIVATE_KEY"):
            match = re.search(rf"^{name}\s*=\s*(.+)$", content, re.M)
            if match:
                return match.group(1).strip().strip('"').strip("'")
    raise SystemExit("PRIVATE_KEY or PAYWARRANT_KEY_FILE is required")


def addresses() -> tuple[str, str]:
    data = json.loads((ROOT / "deployments" / "aevum-44005.json").read_text())
    return data["contracts"]["PayeeRegistry"]["address"], data["contracts"]["PayWarrant"]["address"]


def selector(signature: str) -> str:
    return "0x" + keccak(text=signature)[:4].hex()


def eth_call(to: str, data: str):
    return rpc("eth_call", [{"to": to, "data": data, "value": "0x0"}, "latest"])


def preflight(paywarrant: str, invoice_id: int) -> tuple[int, bytes]:
    data = selector("preflight(uint256)") + encode(["uint256"], [invoice_id]).hex()
    raw = eth_call(paywarrant, data)
    status, reason = decode(["uint8", "bytes32"], bytes.fromhex(raw[2:]))
    return int(status), reason


def cmd_preflight(args) -> None:
    _, paywarrant = addresses()
    status, reason = preflight(paywarrant, args.invoice)
    print(json.dumps({"invoice": args.invoice, "ready": status == 1, "reason": reason.rstrip(b"\x00").decode(errors="replace")}))


def cmd_register(args) -> None:
    account = Account.from_key(load_key())
    registry, _ = addresses()
    legal_hash = keccak(text=args.legal) if not args.legal_hash else bytes.fromhex(args.legal_hash.removeprefix("0x"))
    data = selector("registerPayee(string,bytes32,address,string)") + encode(
        ["string", "bytes32", "address", "string"],
        [args.handle.lower(), legal_hash, args.payout, args.uri],
    ).hex()
    receipt = send_contract(account, registry, data)
    print(json.dumps({"tx": receipt["transactionHash"], "handle": args.handle.lower()}))


def cmd_pay(args) -> None:
    account = Account.from_key(load_key())
    _, paywarrant = addresses()
    status, reason = preflight(paywarrant, args.invoice)
    if status != 1:
        print(json.dumps({"error": "preflight blocked", "reason": reason.rstrip(b"\x00").decode(errors="replace")}))
        sys.exit(2)
    amount = args.amount if args.amount is not None else None
    if amount is not None and amount > args.max_amount:
        print(json.dumps({"error": "amount exceeds budget cap", "amount": amount, "cap": args.max_amount}))
        sys.exit(3)
    data = selector("payInvoice(uint256)") + encode(["uint256"], [args.invoice]).hex()
    receipt = send_contract(account, paywarrant, data)
    print(json.dumps({"tx": receipt["transactionHash"], "invoice": args.invoice, "payer": account.address}))


def cmd_balance(args) -> None:
    account = Account.from_key(load_key())
    data = selector("balanceOf(address)") + encode(["address"], [account.address]).hex()
    raw = eth_call(TUSD8, data)
    print(json.dumps({"address": account.address, "tUSD8": int(raw, 16) / 1_000_000}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("preflight", help="check an invoice without signing")
    p.add_argument("--invoice", type=int, required=True)
    p.set_defaults(func=cmd_preflight)

    r = sub.add_parser("register", help="register a payee identity")
    r.add_argument("--handle", required=True)
    r.add_argument("--legal", required=True)
    r.add_argument("--legal-hash", default="")
    r.add_argument("--payout", required=True)
    r.add_argument("--uri", default="https://paywarrant.example/identity")
    r.set_defaults(func=cmd_register)

    pay = sub.add_parser("pay", help="settle a ready invoice")
    pay.add_argument("--invoice", type=int, required=True)
    pay.add_argument("--amount", type=float, default=None, help="optional invoice amount for the cap check")
    pay.add_argument("--max-amount", type=float, default=0.05)
    pay.set_defaults(func=cmd_pay)

    balance = sub.add_parser("balance", help="show the agent's tUSD8 balance")
    balance.set_defaults(func=cmd_balance)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
