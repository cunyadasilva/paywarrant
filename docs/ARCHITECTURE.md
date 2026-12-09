# Architecture

## Components

### PayeeRegistry

`PayeeRegistry.sol` is an ERC-721 identity registry with a business profile attached to each
token.

- `registerPayee` mints an identity and enforces a canonical handle.
- The handle is stored as a string plus `keccak256` hash. Names are ASCII lowercase and
  limited to 48 bytes.
- `legalEntityHash` is a caller-supplied commitment. PayWarrant never interprets the legal
  text; it only compares the hash.
- `payout` is the only address that can receive a settled invoice.
- `verifyPayee` returns a reason code so off-chain clients can explain a block without
  parsing revert data.
- `updatePayee`, `revokePayee`, and `reinstatePayee` are restricted to the NFT owner.

The contract has no upgrade proxy and no admin withdrawal path. The ERC-721 transfer does not
erase the profile: the new owner becomes responsible for the identity and can rotate or
revoke it. This mirrors an organizational identity transfer, but integrators should treat a
change of NFT owner as a governance event worth monitoring.

### PayWarrant

`PayWarrant.sol` is an invoice settlement contract bound to one tUSD8 token and one registry.

Each invoice stores:

- payer
- payee agent ID
- exact amount
- payment reference hash
- snapshot of handle hash, legal-entity hash, payout wallet
- creation and due timestamps
- paid and cancelled flags

`preflight` is a pure read of current state. `payInvoice` repeats the check inside the
transaction so a stale browser cannot settle an invoice after the registry changed.

Status 1 (`READY`) requires:

- invoice exists, unpaid, not cancelled, inside the due window
- payee identity exists and is not revoked
- live handle hash equals the snapshot
- live legal-entity hash equals the snapshot
- live payout equals the snapshot

Any other state returns status 0 with a reason code.

### Static frontend

The app is static HTML, CSS, and JavaScript. It uses two providers:

- `JsonRpcProvider` for read-only state, so the page works without a wallet
- `BrowserProvider` for wallet connection and signed transactions

The frontend does not run a backend, does not store keys, and does not trust a server for the
preflight result. It reads the contract directly.

## Data flow

```text
merchant wallet -> registerPayee -> PayeeRegistry identity NFT
payer wallet    -> createInvoice -> PayWarrant snapshot
payer browser   -> preflight    -> live registry comparison
payer wallet    -> payInvoice   -> exact tUSD8 transfer + receipt hash
```

## Trust boundaries

| Boundary | What crosses it | Control |
| --- | --- | --- |
| Merchant to registry | handle, legal hash, payout, URI | NFT owner signature |
| Payer to settlement | invoice ID and exact tUSD8 | payer signature and preflight |
| Registry to settlement | live profile read | immutable contract reference |
| Browser to chain | RPC reads and signed transactions | wallet, no custodian |
| Agent to chain | signed settlement | local key file and budget cap |

## Failure modes

- Payout changed: blocked with `PAYOUT_CHANGED`.
- Legal entity changed: blocked with `LEGAL_CHANGED`.
- Handle changed: blocked with `HANDLE_CHANGED`.
- Payee revoked: blocked with `PAYEE_REVOKED`.
- Invoice expired: blocked with `EXPIRED`.
- Replay after settlement: blocked with `PAID`.

The contract marks an invoice paid before calling `safeTransferFrom`, then reverts atomically
if the transfer fails. There is no partial settlement path.

## Extension points

- Replace the legal hash with an attestation from a KYB registry.
- Add ERC-4337 session keys for agents with per-invoice and per-day caps.
- Index `InvoiceSettled` and `PayeeUpdated` into a subgraph for audit exports.
- Bind the identity NFT to a verifiable credential or ENS-style resolver.
