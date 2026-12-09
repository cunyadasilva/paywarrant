const cfg = window.PAYWARRANT_CONFIG;
const { ethers } = window;

const REASONS = {
  READY: "READY",
  UNKNOWN_INVOICE: "UNKNOWN_INVOICE",
  PAID: "PAID",
  CANCELLED: "CANCELLED",
  EXPIRED: "EXPIRED",
  PAYEE_REVOKED: "PAYEE_REVOKED",
  HANDLE_CHANGED: "HANDLE_CHANGED",
  LEGAL_CHANGED: "LEGAL_CHANGED",
  PAYOUT_CHANGED: "PAYOUT_CHANGED",
};
const reasonCode = Object.fromEntries(
  Object.entries(REASONS).map(([name, label]) => [ethers.id(label), name])
);
const REASON_TEXT = {
  READY: "Live identity matches the invoice snapshot. Settlement is unlocked.",
  UNKNOWN_INVOICE: "This invoice does not exist on Aevum.",
  PAID: "This invoice has already been settled. Replay is blocked.",
  CANCELLED: "The payer cancelled this invoice.",
  EXPIRED: "The invoice due date has passed.",
  PAYEE_REVOKED: "The payee identity is revoked. Payment is frozen.",
  HANDLE_CHANGED: "The payee handle changed after this invoice was issued. Re-confirm before paying.",
  LEGAL_CHANGED: "The payee legal-entity hash changed after issuance. Re-confirm before paying.",
  PAYOUT_CHANGED: "The payout wallet changed after issuance. Payment is blocked by design.",
};

let registryAbi;
let paywarrantAbi;
let readProvider;
let registry;
let paywarrant;
let token;
let signer = null;
let currentInvoice = null;
let currentReason = null;
let currentStatus = 0;

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function short(value, head = 8, tail = 6) {
  const s = String(value ?? "");
  return s.length > head + tail + 3 ? `${s.slice(0, head)}…${s.slice(-tail)}` : s;
}

function amount(value) {
  if (value === undefined || value === null) return "—";
  const formatted = ethers.formatUnits(value, 6);
  return formatted.replace(/\.?0+$/, "") || "0";
}

function dateFrom(seconds) {
  if (!seconds) return "—";
  return new Date(Number(seconds) * 1000).toLocaleString(undefined, {
    dateStyle: "medium", timeStyle: "short",
  });
}

function toast(message, isError = false) {
  const node = $("toast");
  node.textContent = message;
  node.classList.toggle("error", isError);
  node.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => node.classList.remove("show"), 5200);
}

function friendlyError(error) {
  if (error?.code === 4001 || error?.info?.error?.code === 4001) return "Wallet request rejected.";
  const message = error?.shortMessage || error?.reason || error?.info?.error?.message || error?.message || String(error);
  if (/user rejected|denied transaction/i.test(message)) return "Transaction rejected in wallet.";
  if (/insufficient funds/i.test(message)) return "Not enough tQDAY for gas. Claim from the QDay faucet.";
  if (/transfer amount exceeds balance|ERC20InsufficientBalance/i.test(message)) return "Not enough tUSD8 in this wallet.";
  if (/PaymentNotReady/i.test(message)) return "Preflight blocked the payment. No funds moved.";
  return message.slice(0, 240);
}

function setStatus(el, text, state) {
  el.textContent = text;
  el.className = `status-badge ${state}`;
}

function setCheck(name, state, note) {
  const item = document.querySelector(`[data-check="${name}"]`);
  if (!item) return;
  item.classList.remove("pass", "fail");
  if (state) item.classList.add(state);
  const label = item.querySelector("div > span");
  if (label && note) label.textContent = note;
}

async function loadAbis() {
  const [reg, pw] = await Promise.all([
    fetch("abi/PayeeRegistry.json").then((r) => r.json()),
    fetch("abi/PayWarrant.json").then((r) => r.json()),
  ]);
  registryAbi = reg;
  paywarrantAbi = pw;
}

function bindContracts() {
  readProvider = new ethers.JsonRpcProvider(cfg.rpcUrl, cfg.chainId);
  registry = new ethers.Contract(cfg.registryAddress, registryAbi, readProvider);
  paywarrant = new ethers.Contract(cfg.paywarrantAddress, paywarrantAbi, readProvider);
  token = new ethers.Contract(cfg.tUSD8Address, [
    "function balanceOf(address) view returns (uint256)",
    "function decimals() view returns (uint8)",
  ], readProvider);
}

async function readStats() {
  const [nextAgent, nextInvoice] = await Promise.all([
    registry.nextAgentId(),
    paywarrant.nextInvoiceId(),
  ]);
  const agents = Number(nextAgent) - 1;
  const invoices = Number(nextInvoice) - 1;
  $("statPayees").textContent = agents;
  $("statInvoices").textContent = invoices;

  let settled = 0n;
  let latestReceipt = null;
  const start = Math.max(1, invoices - 9);
  for (let id = start; id <= invoices; id++) {
    try {
      const inv = await paywarrant.getInvoice(id);
      if (inv.paid) {
        settled += inv.amount;
        latestReceipt = await paywarrant.receiptHash(id);
      }
    } catch {
      // Skip unknown IDs.
    }
  }
  $("statSettled").textContent = `${amount(settled)}`;
  $("latestReceipt").textContent = latestReceipt ? latestReceipt : "no settled invoice yet";
  return { agents, invoices };
}

async function loadRegistry() {
  const grid = $("registryGrid");
  const next = Number(await registry.nextAgentId());
  const ids = [];
  for (let id = next - 1; id >= 1 && ids.length < 12; id--) ids.push(id);
  if (!ids.length) {
    grid.innerHTML = '<p class="empty-state">No identities registered yet. Use the merchant console to create one.</p>';
    return;
  }
  const cards = [];
  for (const id of ids) {
    try {
      const profile = await registry.getProfile(id);
      const revoked = profile.revoked;
      cards.push(`
        <article class="identity-card">
          <div class="identity-top">
            <span class="identity-id">AGENT #${id}</span>
            <span class="tag ${revoked ? "revoked" : "active"}">${revoked ? "revoked" : "active"}</span>
          </div>
          <h3>${esc(profile.handle)}</h3>
          <div class="identity-row"><span>Payout</span><code>${esc(short(profile.payout))}</code></div>
          <div class="identity-row"><span>Legal hash</span><code>${esc(short(profile.legalEntityHash, 10, 8))}</code></div>
          <div class="identity-row"><span>Updated</span><span>${esc(dateFrom(profile.updatedAt))}</span></div>
        </article>
      `);
    } catch {
      // Skip missing identity IDs.
    }
  }
  grid.innerHTML = cards.join("");
}

async function loadInvoice(id) {
  if (!Number.isInteger(id) || id < 1) {
    toast("Enter a valid invoice ID.", true);
    return;
  }
  const view = $("invoiceView");
  view.classList.remove("empty-state");
  view.innerHTML = "<p>Reading the invoice and live identity snapshot…</p>";
  try {
    const [invoice, profile, preflight] = await Promise.all([
      paywarrant.getInvoice(id),
      paywarrant.getInvoice(id).then((inv) => registry.getProfile(inv.agentId)).catch(() => null),
      paywarrant.preflight(id),
    ]);
    currentInvoice = invoice;
    currentStatus = Number(preflight[0]);
    currentReason = reasonCode[preflight[1]] || preflight[1];

    const handle = profile ? profile.handle : `agent #${invoice.agentId}`;
    view.innerHTML = `
      <div class="invoice-title">
        <h4>Invoice #${id}</h4>
        <span class="status-badge ${currentStatus === 1 ? "ready" : "warn"}">${currentStatus === 1 ? "ready" : "blocked"}</span>
      </div>
      <div class="invoice-meta">
        <div class="meta-item"><span>Verified payee</span><strong>${esc(handle)}</strong></div>
        <div class="meta-item"><span>Amount</span><strong>${esc(amount(invoice.amount))} tUSD8</strong></div>
        <div class="meta-item"><span>Payer</span><strong>${esc(short(invoice.payer))}</strong></div>
        <div class="meta-item"><span>Payout</span><strong>${esc(short(invoice.expectedPayout))}</strong></div>
        <div class="meta-item"><span>Due</span><strong>${esc(dateFrom(invoice.dueAt))}</strong></div>
        <div class="meta-item"><span>Reference</span><strong>${esc(short(invoice.paymentRef, 10, 8))}</strong></div>
      </div>
      ${invoice.paid ? `<div class="reason-box ready">Settled on-chain. Receipt: <code>${esc(short(await paywarrant.receiptHash(id), 12, 10))}</code></div>` : ""}
    `;
    $("invoiceId").value = id;
    renderPreflight(currentStatus, currentReason);
    if (invoice.paid) await loadReceipt(id, invoice);
  } catch (error) {
    currentInvoice = null;
    currentStatus = 0;
    currentReason = "UNKNOWN_INVOICE";
    view.classList.add("empty-state");
    view.innerHTML = `<p>${esc(friendlyError(error))}</p>`;
    renderPreflight(0, "UNKNOWN_INVOICE");
  }
}

function renderPreflight(status, reason) {
  const ready = status === 1;
  $("preflightBadge").className = `status-badge ${ready ? "ready" : ["PAID", "CANCELLED", "UNKNOWN_INVOICE"].includes(reason) ? "blocked" : "warn"}`;
  $("preflightBadge").textContent = ready ? "Ready to pay" : reason.replaceAll("_", " ").toLowerCase();

  const identityOk = !["HANDLE_CHANGED", "LEGAL_CHANGED", "PAYEE_REVOKED", "UNKNOWN_INVOICE"].includes(reason);
  const payoutOk = !["PAYOUT_CHANGED", "PAYEE_REVOKED", "UNKNOWN_INVOICE"].includes(reason);
  const statusOk = !["PAID", "CANCELLED", "EXPIRED", "UNKNOWN_INVOICE"].includes(reason);
  setCheck("identity", identityOk ? "pass" : "fail", identityOk ? "Handle and legal hash match the snapshot." : "Identity changed since issuance.");
  setCheck("payout", payoutOk ? "pass" : "fail", payoutOk ? "Live payout wallet matches the invoice." : "Payout wallet does not match the invoice.");
  setCheck("status", statusOk ? "pass" : "fail", statusOk ? "Invoice is open and inside its due window." : "Invoice cannot settle in its current state.");

  const box = $("reasonBox");
  box.className = `reason-box ${ready ? "ready" : statusOk ? "warn" : "blocked"}`;
  box.textContent = REASON_TEXT[reason] || `Preflight blocked: ${reason}.`;
  $("payBtn").disabled = !ready || !currentInvoice;
  $("payBtn").textContent = ready ? `Pay ${amount(currentInvoice?.amount)} tUSD8` : "Payment blocked";
}

async function loadRecent() {
  const latest = Number(await paywarrant.nextInvoiceId()) - 1;
  const ids = [...new Set([...cfg.demoInvoiceIds, latest, latest - 1, latest - 2].filter((id) => id >= 1))].slice(0, 8);
  const chips = [];
  for (const id of ids) {
    try {
      const inv = await paywarrant.getInvoice(id);
      const label = inv.paid ? "paid" : inv.cancelled ? "cancelled" : "open";
      chips.push(`<button class="invoice-chip" data-invoice="${id}" type="button">#${id} · ${label}</button>`);
    } catch {
      // Skip missing IDs.
    }
  }
  $("recentInvoices").innerHTML = chips.join("");
  document.querySelectorAll("[data-invoice]").forEach((button) => {
    button.addEventListener("click", () => loadInvoice(Number(button.dataset.invoice)));
  });
}

async function loadReceipt(id, invoice) {
  const hash = await paywarrant.receiptHash(id);
  $("receiptInvoice").textContent = `#${id}`;
  $("receiptPayer").textContent = short(invoice.payer);
  $("receiptPayout").textContent = short(invoice.expectedPayout);
  $("receiptAmount").textContent = `${amount(invoice.amount)} tUSD8`;
  $("receiptHash").textContent = hash;
  const settled = await readProvider.getLogs({
    address: cfg.paywarrantAddress,
    topics: [ethers.id("InvoiceSettled(uint256,address,address,uint256,bytes32)"), ethers.zeroPadValue(ethers.toBeHex(id), 32)],
    fromBlock: 0,
    toBlock: "latest",
  }).catch(() => []);
  const tx = settled.length ? settled[settled.length - 1].transactionHash : null;
  const link = $("receiptTx");
  link.textContent = tx ? short(tx) : "—";
  link.href = tx ? `${cfg.explorerUrl}/tx/${tx}` : "#";
}

async function connectWallet() {
  if (!window.ethereum) {
    toast("Install MetaMask or another EIP-1193 wallet to settle invoices.", true);
    return null;
  }
  try {
    const browserProvider = new ethers.BrowserProvider(window.ethereum);
    let network = await browserProvider.getNetwork();
    if (Number(network.chainId) !== cfg.chainId) {
      try {
        await window.ethereum.request({
          method: "wallet_switchEthereumChain",
          params: [{ chainId: `0x${cfg.chainId.toString(16)}` }],
        });
      } catch (switchError) {
        if (switchError.code === 4902 || switchError.code === -32603) {
          await window.ethereum.request({
            method: "wallet_addEthereumChain",
            params: [{
              chainId: `0x${cfg.chainId.toString(16)}`,
              chainName: cfg.chainName,
              nativeCurrency: { name: "tQDAY", symbol: cfg.nativeSymbol, decimals: 18 },
              rpcUrls: [cfg.rpcUrl],
              blockExplorerUrls: [cfg.explorerUrl],
            }],
          });
        } else {
          throw switchError;
        }
      }
      network = await browserProvider.getNetwork();
    }
    await window.ethereum.request({ method: "eth_requestAccounts" });
    signer = await browserProvider.getSigner();
    const address = await signer.getAddress();
    $("connectBtn").textContent = short(address, 6, 4);
    $("walletStatus").textContent = `Connected as ${address} on QDay Aevum`;
    toast("Wallet connected on QDay Aevum.");
    return signer;
  } catch (error) {
    toast(friendlyError(error), true);
    return null;
  }
}

async function payCurrentInvoice() {
  if (!currentInvoice || currentStatus !== 1) return;
  if (!signer) {
    signer = await connectWallet();
    if (!signer) return;
  }
  const button = $("payBtn");
  button.disabled = true;
  button.textContent = "Waiting for wallet…";
  try {
    const writable = new ethers.Contract(cfg.paywarrantAddress, paywarrantAbi, signer);
    const tx = await writable.payInvoice(currentInvoice.id ?? $("invoiceId").value);
    toast(`Transaction submitted: ${short(tx.hash)}`);
    button.textContent = "Confirming on Aevum…";
    await tx.wait();
    toast(`Invoice #${$("invoiceId").value} settled on-chain.`);
    const id = Number($("invoiceId").value);
    await loadInvoice(id);
    await Promise.all([loadStats(), loadRecent(), loadRegistry()]);
  } catch (error) {
    toast(friendlyError(error), true);
    button.disabled = false;
    renderPreflight(currentStatus, currentReason);
  }
}

async function submitRegister(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const status = form.querySelector("[data-status]");
  if (!signer) {
    signer = await connectWallet();
    if (!signer) return;
  }
  const data = new FormData(form);
  status.textContent = "Waiting for wallet…";
  status.className = "form-status";
  try {
    const legalHash = ethers.id(String(data.get("legal")));
    const writable = new ethers.Contract(cfg.registryAddress, registryAbi, signer);
    const tx = await writable.registerPayee(
      String(data.get("handle")).trim().toLowerCase(),
      legalHash,
      String(data.get("payout")).trim(),
      String(data.get("uri")).trim()
    );
    status.textContent = `Submitted ${short(tx.hash)}. Waiting for confirmation…`;
    await tx.wait();
    const agentId = await registry.agentByHandle(String(data.get("handle")).trim().toLowerCase());
    document.querySelector('#invoiceForm [name="agentId"]').value = agentId.toString();
    status.textContent = `Identity registered as agent #${agentId}.`;
    status.className = "form-status success";
    toast(`Payee identity #${agentId} registered.`);
    await Promise.all([loadStats(), loadRegistry()]);
  } catch (error) {
    status.textContent = friendlyError(error);
    status.className = "form-status error";
  }
}

async function submitInvoice(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const status = form.querySelector("[data-status]");
  if (!signer) {
    signer = await connectWallet();
    if (!signer) return;
  }
  const data = new FormData(form);
  status.textContent = "Waiting for wallet…";
  status.className = "form-status";
  try {
    const agentId = BigInt(String(data.get("agentId")));
    const value = ethers.parseUnits(String(data.get("amount")), 6);
    const reference = ethers.id(String(data.get("reference")));
    const dueAt = BigInt(Math.floor(Date.now() / 1000) + Number(data.get("days")) * 86400);
    const before = await paywarrant.nextInvoiceId();
    const writable = new ethers.Contract(cfg.paywarrantAddress, paywarrantAbi, signer);
    const tx = await writable.createInvoice(agentId, value, reference, dueAt);
    status.textContent = `Submitted ${short(tx.hash)}. Waiting for confirmation…`;
    await tx.wait();
    status.textContent = `Invoice #${before} created.`;
    status.className = "form-status success";
    toast(`Invoice #${before} created and snapshotted.`);
    await Promise.all([loadStats(), loadRecent()]);
    await loadInvoice(Number(before));
  } catch (error) {
    status.textContent = friendlyError(error);
    status.className = "form-status error";
  }
}

function updateDocLinks() {
  const links = document.querySelectorAll(".doc-links a");
  if (links[1]) links[1].href = `${cfg.explorerUrl}/address/${cfg.registryAddress}`;
  if (links[2]) links[2].href = `${cfg.explorerUrl}/address/${cfg.paywarrantAddress}`;
  $("footerNetwork").textContent = `${cfg.chainName} · ${cfg.chainId}`;
}

async function init() {
  updateDocLinks();
  try {
    await loadAbis();
    bindContracts();
    const { invoices } = await readStats();
    await Promise.all([loadRegistry(), loadRecent()]);
    const initial = invoices >= 1 ? invoices : cfg.demoInvoiceIds[0];
    if (initial) await loadInvoice(initial);
  } catch (error) {
    toast(`Read-only chain load failed: ${friendlyError(error)}`, true);
  }
}

$("connectBtn").addEventListener("click", connectWallet);
$("loadInvoice").addEventListener("click", () => loadInvoice(Number($("invoiceId").value)));
$("invoiceId").addEventListener("keydown", (event) => {
  if (event.key === "Enter") loadInvoice(Number($("invoiceId").value));
});
$("payBtn").addEventListener("click", payCurrentInvoice);
$("registerForm").addEventListener("submit", submitRegister);
$("invoiceForm").addEventListener("submit", submitInvoice);

init();
