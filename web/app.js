const sampleSignal = `BUY GOLD 3372 - 3375
SL 3365
TP1 3385
TP2 3395
TP3 3410`;

const elements = {
  signalText: document.querySelector("#signalText"),
  providerId: document.querySelector("#providerId"),
  bidPrice: document.querySelector("#bidPrice"),
  askPrice: document.querySelector("#askPrice"),
  analyzeButton: document.querySelector("#analyzeButton"),
  exampleButton: document.querySelector("#exampleButton"),
  spreadValue: document.querySelector("#spreadValue"),
  decisionBadge: document.querySelector("#decisionBadge"),
  decisionEmpty: document.querySelector("#decisionEmpty"),
  decisionContent: document.querySelector("#decisionContent"),
  decisionAction: document.querySelector("#decisionAction"),
  decisionReason: document.querySelector("#decisionReason"),
  resultSymbol: document.querySelector("#resultSymbol"),
  resultDirection: document.querySelector("#resultDirection"),
  resultPrice: document.querySelector("#resultPrice"),
  resultRR: document.querySelector("#resultRR"),
  resultVolume: document.querySelector("#resultVolume"),
  resultConfidence: document.querySelector("#resultConfidence"),
  resultFingerprint: document.querySelector("#resultFingerprint"),
  activityBody: document.querySelector("#activityBody"),
  clearActivityButton: document.querySelector("#clearActivityButton"),
  riskPercent: document.querySelector("#riskPercent"),
  riskOutput: document.querySelector("#riskOutput"),
  accountBalance: document.querySelector("#accountBalance"),
  accountEquity: document.querySelector("#accountEquity"),
  dailyPnl: document.querySelector("#dailyPnl"),
  openRisk: document.querySelector("#openRisk"),
  openPositions: document.querySelector("#openPositions"),
  equityMetric: document.querySelector("#equityMetric"),
  balanceMetric: document.querySelector("#balanceMetric"),
  riskMetric: document.querySelector("#riskMetric"),
  pnlMetric: document.querySelector("#pnlMetric"),
  positionsMetric: document.querySelector("#positionsMetric"),
  openRiskMetric: document.querySelector("#openRiskMetric"),
  toast: document.querySelector("#toast"),
  installButton: document.querySelector("#installButton"),
  telegramStatusDot: document.querySelector("#telegramStatusDot"),
  telegramStatusText: document.querySelector("#telegramStatusText"),
  mt5StatusDot: document.querySelector("#mt5StatusDot"),
  mt5StatusText: document.querySelector("#mt5StatusText"),
};

const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
let toastTimer;
let installPrompt;

function numberValue(element, fallback = 0) {
  const value = Number(element.value);
  return Number.isFinite(value) ? value : fallback;
}

function formatPrice(value) {
  return Number.isFinite(Number(value))
    ? Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : "—";
}

function reasonLabel(value) {
  const labels = {
    OK: "All executable rules satisfied",
    WAITING_FOR_ENTRY: "Waiting for price to enter the approved zone",
    PRICE_TOO_FAR: "Price moved beyond the allowed deviation",
    DEGRADED_RR: "Effective reward-to-risk is below 1.20",
    SPREAD_TOO_HIGH: "Current spread exceeds the safety limit",
    INVALID_SIGNAL: "Signal validation failed",
    DUPLICATE: "Duplicate signal blocked",
    DAILY_LOSS_LIMIT: "Daily loss guard is active",
    MAX_OPEN_RISK: "Open risk limit reached",
    MAX_POSITIONS: "Position limit reached",
    VOLUME_TOO_SMALL: "Calculated volume is below broker minimum",
  };
  return labels[value] || String(value || "Decision returned").replaceAll("_", " ");
}

function showToast(message, isError = false) {
  clearTimeout(toastTimer);
  elements.toast.textContent = message;
  elements.toast.classList.toggle("is-error", isError);
  elements.toast.classList.add("is-visible");
  toastTimer = setTimeout(() => elements.toast.classList.remove("is-visible"), 2800);
}

function updateSpread() {
  const spread = Math.max(0, numberValue(elements.askPrice) - numberValue(elements.bidPrice));
  elements.spreadValue.textContent = spread.toFixed(2);
}

function updateAccountSummary() {
  const equity = numberValue(elements.accountEquity, 10000);
  const balance = numberValue(elements.accountBalance, 10000);
  const pnl = numberValue(elements.dailyPnl);
  const risk = numberValue(elements.riskPercent, 0.5);
  const openRisk = numberValue(elements.openRisk);
  const positions = Math.max(0, Math.trunc(numberValue(elements.openPositions)));

  elements.equityMetric.textContent = money.format(equity);
  elements.balanceMetric.textContent = money.format(balance);
  elements.riskMetric.textContent = `${risk.toFixed(2)}%`;
  elements.riskOutput.textContent = `${risk.toFixed(2)}%`;
  elements.pnlMetric.textContent = money.format(pnl);
  elements.pnlMetric.classList.toggle("positive", pnl >= 0);
  elements.pnlMetric.classList.toggle("negative", pnl < 0);
  elements.positionsMetric.textContent = `${positions} / 4`;
  elements.openRiskMetric.textContent = `${openRisk.toFixed(2)}%`;
}

function setConnectionStatus(dot, label, connected, connectedText, disconnectedText) {
  dot.classList.toggle("is-online", connected);
  dot.classList.toggle("is-offline", !connected);
  label.textContent = connected ? connectedText : disconnectedText;
}

async function loadRuntimeStatus() {
  try {
    const response = await fetch("/api/status", { cache: "no-store" });
    if (!response.ok) throw new Error("Status unavailable");
    const status = await response.json();
    setConnectionStatus(
      elements.telegramStatusDot,
      elements.telegramStatusText,
      status.telegram.connected,
      "Account connected",
      status.telegram.configured ? "Login required" : "Not configured"
    );
    const mt5Ready = status.mt5.supported_host && status.mt5.adapter_installed;
    setConnectionStatus(
      elements.mt5StatusDot,
      elements.mt5StatusText,
      mt5Ready,
      "Windows adapter ready",
      status.mt5.supported_host ? "Adapter not installed" : "Windows hub required"
    );
  } catch {
    elements.telegramStatusText.textContent = "Status unavailable";
    elements.mt5StatusText.textContent = "Status unavailable";
  }
}

function requestPayload() {
  return {
    raw_text: elements.signalText.value,
    provider_id: elements.providerId.value,
    bid: numberValue(elements.bidPrice),
    ask: numberValue(elements.askPrice),
    risk_percent: numberValue(elements.riskPercent, 0.5),
    balance: numberValue(elements.accountBalance, 10000),
    equity: numberValue(elements.accountEquity, 10000),
    daily_realized_pnl: numberValue(elements.dailyPnl),
    open_risk_percent: numberValue(elements.openRisk),
    open_positions: numberValue(elements.openPositions),
  };
}

function setPipelineComplete() {
  document.querySelectorAll("[data-pipeline]").forEach((step, index) => {
    setTimeout(() => step.classList.add("is-complete"), index * 90);
  });
}

function renderDecision(result) {
  const { decision, signal } = result;
  const action = decision.action || "SKIP";
  const actionClass = action.toLowerCase();
  const volume = decision.volume_plan?.volume;

  elements.decisionEmpty.hidden = true;
  elements.decisionContent.hidden = false;
  elements.decisionBadge.textContent = action;
  elements.decisionBadge.className = `decision-badge is-${actionClass}`;
  elements.decisionAction.textContent = action;
  elements.decisionReason.textContent = reasonLabel(decision.reason);
  elements.resultSymbol.textContent = signal.symbol || "—";
  elements.resultDirection.textContent = signal.direction || "—";
  elements.resultPrice.textContent = formatPrice(decision.executable_price);
  elements.resultRR.textContent = decision.effective_rr == null ? "—" : Number(decision.effective_rr).toFixed(2);
  elements.resultVolume.textContent = volume == null ? "—" : `${Number(volume).toFixed(2)} lots`;
  elements.resultConfidence.textContent = `${Math.round(Number(signal.parser_confidence || 0) * 100)}%`;
  elements.resultFingerprint.textContent = decision.signal_fingerprint || "—";
  setPipelineComplete();
  addActivity(result);
}

function addCell(row, text) {
  const cell = document.createElement("td");
  cell.textContent = text;
  row.appendChild(cell);
  return cell;
}

function addActivity(result) {
  elements.activityBody.querySelector(".empty-row")?.remove();
  const row = document.createElement("tr");
  const analyzedAt = new Date(result.analyzed_at);
  const decision = result.decision;
  const signal = result.signal;

  addCell(row, analyzedAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }));
  addCell(row, signal.provider_id || "—");
  addCell(row, `${signal.direction || "—"} ${signal.symbol || "—"}`);
  addCell(row, formatPrice(decision.executable_price));
  const decisionCell = addCell(row, "");
  const badge = document.createElement("span");
  badge.className = `table-badge is-${String(decision.action || "skip").toLowerCase()}`;
  badge.textContent = decision.action || "SKIP";
  decisionCell.appendChild(badge);
  addCell(row, decision.effective_rr == null ? "—" : Number(decision.effective_rr).toFixed(2));
  addCell(row, decision.volume_plan?.volume == null ? "—" : Number(decision.volume_plan.volume).toFixed(2));
  elements.activityBody.prepend(row);

  while (elements.activityBody.rows.length > 8) {
    elements.activityBody.deleteRow(-1);
  }
}

async function analyzeSignal() {
  if (!elements.signalText.value.trim()) {
    showToast("Add a signal message before analysis.", true);
    elements.signalText.focus();
    return;
  }

  elements.analyzeButton.disabled = true;
  elements.analyzeButton.textContent = "Analyzing...";
  document.querySelectorAll("[data-pipeline]").forEach((step) => step.classList.remove("is-complete"));

  try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(requestPayload()),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Signal analysis failed");
    renderDecision(result);
    showToast(`${result.decision.action}: ${reasonLabel(result.decision.reason)}`);
  } catch (error) {
    elements.decisionBadge.textContent = "ERROR";
    elements.decisionBadge.className = "decision-badge is-error";
    showToast(error.message || "Signal analysis failed", true);
  } finally {
    elements.analyzeButton.disabled = false;
    elements.analyzeButton.textContent = "Analyze signal";
  }
}

document.querySelectorAll(".nav-item").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".nav-item").forEach((item) => item.classList.remove("is-active"));
    button.classList.add("is-active");
    document.querySelector(`#${button.dataset.target}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
  });
});

elements.analyzeButton.addEventListener("click", analyzeSignal);
window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  installPrompt = event;
  elements.installButton.hidden = false;
});
elements.installButton.addEventListener("click", async () => {
  if (!installPrompt) return;
  installPrompt.prompt();
  const choice = await installPrompt.userChoice;
  if (choice.outcome === "accepted") elements.installButton.hidden = true;
  installPrompt = undefined;
});
window.addEventListener("appinstalled", () => {
  elements.installButton.hidden = true;
  showToast("MTC installed successfully.");
});
elements.exampleButton.addEventListener("click", () => {
  elements.signalText.value = sampleSignal;
  elements.providerId.value = "gold-desk";
  elements.bidPrice.value = "3373.80";
  elements.askPrice.value = "3374.00";
  updateSpread();
  showToast("Example signal loaded.");
});
elements.clearActivityButton.addEventListener("click", () => {
  elements.activityBody.replaceChildren();
  const row = document.createElement("tr");
  row.className = "empty-row";
  const cell = document.createElement("td");
  cell.colSpan = 7;
  cell.textContent = "No signals analyzed in this session.";
  row.appendChild(cell);
  elements.activityBody.appendChild(row);
});

[elements.bidPrice, elements.askPrice].forEach((input) => input.addEventListener("input", updateSpread));
[
  elements.riskPercent,
  elements.accountBalance,
  elements.accountEquity,
  elements.dailyPnl,
  elements.openRisk,
  elements.openPositions,
].forEach((input) => input.addEventListener("input", updateAccountSummary));

updateSpread();
updateAccountSummary();
loadRuntimeStatus();

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => navigator.serviceWorker.register("/service-worker.js"));
}
