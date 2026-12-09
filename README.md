# PayWarrant

PayWarrant is a Confirmation-of-Payee gate for stablecoin invoices on QDay Aevum Testnet.
It lets a payer verify a business identity before releasing an exact amount of tUSD8, and
freezes the invoice if the payee's handle, legal-entity hash, or payout wallet changes after
issuance.

Built for **Aevum Builder Challenge #1** (chain ID 44005), tracks **Confirmation of Payee**
and **Invoice Payments**.

- Live web app: `https://cunyadasilva.github.io/paywarrant/`
- Demo video: `https://cunyadasilva.github.io/paywarrant/demo.mp4`
- Repository: `https://github.com/cunyadasilva/paywarrant`
- Network: QDay Aevum Testnet, chain ID `44005`
- Official tUSD8: `0x456569838f1d43009A91ebA4263147Afd7233483`

## Problem

Stablecoin invoices are settled by address, not by name. A business email compromise, a
copied invoice, or a silently rotated treasury wallet can redirect a payment with no
recovery path. Traditional bank rails provide Confirmation of Payee; on-chain payments
usually do not.

PayWarrant adds that missing check at the contract level:

1. A business registers an ERC-8004-style payee identity: a unique handle, a legal-entity
   hash, and an approved payout wallet.
2. An invoice snapshots those three values when it is issued.
3. At payment time, the settlement contract re-reads the live registry. If any value changed
   or the identity was revoked, payment reverts before tUSD8 moves.
4. A successful payment produces an immutable receipt hash and a public event.

## Live deployment

| Component | Address |
| --- | --- |
| PayeeRegistry | `0x1176b5977a10b74431449013e45d99323d15c4bf` |
| PayWarrant | `0xa2f776ca82770bc54801e8c4d3c997aba8621ea5` |
| tUSD8 | `0x456569838f1d43009A91ebA4263147Afd7233483` |

| Transaction | Hash |
| --- | --- |
| Deploy PayeeRegistry | `0xa7aed7f0f2448e55488d5b1588fafb324122dc106b6094ebe6905d44877781df` |
| Deploy PayWarrant | `0x5db15d1b60010e057e48d983aeae92e2d24bcc6e7f1ed1a388d38cecb6def8b7` |

Explorer: `https://explorer-test.qday.info`

## Live end-to-end proof

The integration test ran against the deployed contracts with real tUSD8 on Aevum.

| Step | Transaction |
| --- | --- |
| Register payee `northstar.logistics` | `0xc6d79de2fc9933ef79155577c579c76b3b0badc91678bc171f7e0c4ac7487890` |
| Register payee `acme.treasury` | `0x6707820fc5277347abb23e13a8f05b8d1fa78b5407ab213cfadddb751af176d2` |
| Create invoice 2 | `0x1b1ac8110ffc0dee40a71c35690e9a0c9dfb9ef70d84a2e3946fddbf7dfd42e3` |
| Change payout after issuance | `0x79032a24ae1930c5211c80430978127a74696becd9184844f95bb76daa4f1a72` |
| Restore approved payout | `0x09fa7135c98302bda7c4e2a4a0eb848d205f25585e7a2503c3c5430d5e4be2fd` |
| Approve 0.01 tUSD8 | `0x918372194ec6b93734ad10f59ea7d762ea95c95e800116b027e10afed7f43609` |
| Settle invoice 2 | `0x7f484df28b902b080e184bb69802db9a86e103f4f665e7b11f78977cf2257cb1` |
| Revoke payee | `0xbdae453d92ec90038c1f879d52f49cd1ed37a062c1c2271e6dc2d8615c0867b9` |
| Reinstate payee | `0x89927d4954e31f2495867e204d577849065cd63eec45e7153adbba5e858b757c` |

Settlement moved exactly `0.01 tUSD8` from the payer to the approved payout wallet.
Receipt hash: `0x71f7033d62309c84fa998b128a8821e9593985e4a7a4dc38486fbe612f9ab2d0`.
The integration script also proved that a changed payout, a revoked payee, and a second
settlement of the same invoice are rejected before any token transfer.

## Architecture

```mermaid
flowchart LR
  Merchant[Merchant] -->|registerPayee| Registry[PayeeRegistry ERC-721]
  Payer[Payer / Agent] -->|createInvoice snapshots identity| Settlement[PayWarrant]
  Settlement -->|preflight re-reads live profile| Registry
  Settlement -->|safeTransferFrom exact amount| Token[tUSD8 ERC-20]
  Settlement -->|InvoiceSettled + receipt hash| Audit[Public explorer event]
```

### Contracts

- `PayeeRegistry.sol`: ERC-721 identity registry. Handles are strict lowercase ASCII with
  `[a-z0-9._-]{3,48}`; each identity stores a legal-entity hash, payout wallet, revoked
  state, and update timestamp.
- `PayWarrant.sol`: exact-amount invoice settlement. The payer is the only account allowed
  to settle or cancel. `preflight` returns a status and one of ten explicit reason codes.
  `payInvoice` re-runs the same check, marks the invoice paid before the token transfer,
  and stores a receipt hash.

### Trust boundary

- The browser does not decide whether a payment is safe. It only displays the contract's
  preflight result.
- No backend or custodian holds user funds. The static app talks directly to Aevum RPC and
  the user's wallet.
- The registry owner can pause? No. Revision is per identity and controlled by the identity
  NFT owner. PayWarrant has no admin withdrawal path.
- A changed payout intentionally freezes existing invoices. The payer must cancel and create
  a new invoice against the new profile, creating a visible audit trail.
- Exact-amount checks mean an underpayment or overpayment cannot be silently accepted.

## Core flows

### Payer

1. Open the invoice by ID in the web console.
2. Read the live preflight. A READY state requires matching handle, legal hash, payout,
   active identity, open invoice, and an unexpired due date.
3. Sign `payInvoice`. The contract transfers exactly `amount` tUSD8 to the approved payout
   wallet and emits `InvoiceSettled`.

### Merchant

1. Connect the owner wallet.
2. Register a handle, legal-entity line, payout wallet, and metadata URI. The legal line is
   hashed locally with `keccak256`.
3. Issue an invoice against the agent ID and reference. The contract snapshots the profile.

### Agent

```bash
PAYWARRANT_KEY_FILE=/path/to/key.env python3 scripts/agent_cli.py preflight --invoice 1
PAYWARRANT_KEY_FILE=/path/to/key.env python3 scripts/agent_cli.py pay --invoice 1 --max-amount 0.05
```

The agent CLI refuses a non-READY invoice and enforces a per-payment budget cap.

## Local run

```bash
npm install --no-audit --no-fund
./scripts/build.sh
python3 -m http.server 8080 --directory web
# open http://localhost:8080
```

Deploy:

```bash
PAYWARRANT_KEY_FILE=/path/to/key.env python3 scripts/deploy.py
```

Live integration checks:

```bash
PAYWARRANT_KEY_FILE=/path/to/key.env python3 scripts/integration_test.py
```

The integration sequence registers payees, issues invoices, proves payout-change blocking,
settles an exact tUSD8 amount, proves replay blocking, and proves revocation blocking.

## Docker

```bash
docker build -t paywarrant .
docker run --rm -p 8080:8080 paywarrant
```

The image only serves the static app. Contract calls are signed by the user's wallet on the
host, so the image contains no keys.

## Security model

- Exact-amount settlement and one-time invoice IDs block replay.
- Payout snapshots block silent treasury rotation.
- Revocation freezes every open invoice for that identity.
- Registry updates emit events and update `updatedAt`, giving auditors a timeline.
- No private keys in the repo, frontend, or Docker image.
- `SafeERC20`, `ReentrancyGuard`, custom errors, and checks-effects-interactions are used in
  the settlement path.
- `createInvoice` and `payInvoice` are permissioned to the payer; `updatePayee`, `revokePayee`,
  and `reinstatePayee` are permissioned to the identity NFT owner.

## Limitations

- The legal-entity hash is an attestation committed by the merchant, not a government KYC
  proof. A production deployment should bind it to a registrar or KYB attestor.
- Testnet only. tUSD8 and tQDAY have no mainnet value.
- The demo invoices belong to the deployer wallet. A connected judge can register their own
  identity and issue invoices.
- Metadata URIs are not content-addressed yet.

## Roadmap

1. Add signed payee attestations from a KYB provider.
2. Support ERC-4337 session keys with per-merchant budgets and expiry.
3. Index events into a subgraph for invoice history and downloadable audit packs.
4. Add a merchant webhook for settlement and revocation alerts.
5. Ship a mainnet deployment path with the same contract interfaces.

## Technologies

- Solidity 0.8.26, compiled with solc 0.8.37, Shanghai EVM target
- OpenZeppelin Contracts 5.1.0
- QDay Aevum Testnet, chain 44005
- tUSD8 ERC-20, 6 decimals
- Vanilla JavaScript, HTML, CSS, ethers 6 UMD
- Python 3.11, eth-account, eth-abi for deploy and live checks

## License

MIT. See `LICENSE`.
