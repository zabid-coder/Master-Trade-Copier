(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  const VIEW_META = {
    overview: { eyebrow: "Operations / Hub Overview", title: "Command Center" },
    "signal-lab": { eyebrow: "Signal Intelligence / Composer", title: "Signal & Command Lab" },
    positions: { eyebrow: "Execution / Active Risk", title: "Positions & Queue" },
    journal: { eyebrow: "Telemetry / Performance", title: "Journal & Analytics" },
    channels: { eyebrow: "Routing / Multi-Symbol", title: "Channels & Symbols" },
    settings: { eyebrow: "Safety / Prop-Firm Rules", title: "Risk & Hub Config" },
  };

  const SYMBOL_SAMPLE_QUOTES = {
    XAUUSD: { bid: 3373.8, ask: 3374.0, step: 1.0 },
    XAGUSD: { bid: 32.42, ask: 32.45, step: 0.1 },
    EURUSD: { bid: 1.0848, ask: 1.085, step: 0.001 },
    GBPUSD: { bid: 1.2648, ask: 1.265, step: 0.001 },
    USDJPY: { bid: 154.18, ask: 154.2, step: 0.1 },
    GBPJPY: { bid: 195.08, ask: 195.1, step: 0.1 },
    AUDUSD: { bid: 0.6548, ask: 0.655, step: 0.001 },
    USDCAD: { bid: 1.3848, ask: 1.385, step: 0.001 },
    USDCHF: { bid: 0.8848, ask: 0.885, step: 0.001 },
    US30: { bid: 43248, ask: 43250, step: 25 },
    NAS100: { bid: 21148, ask: 21150, step: 20 },
    SPX500: { bid: 5948.5, ask: 5949.0, step: 5 },
    GER40: { bid: 19498, ask: 19500, step: 15 },
    BTCUSD: { bid: 95480, ask: 95500, step: 250 },
    ETHUSD: { bid: 3348, ask: 3350, step: 20 },
  };

  const PRESETS = {
    "gold-buy": {
      symbol: "XAUUSD",
      bid: 3373.8,
      ask: 3374.0,
      text: "BUY GOLD 3372 - 3375\nSL 3365\nTP1 3385\nTP2 3395\nTP3 3410",
    },
    "gold-sell": {
      symbol: "XAUUSD",
      bid: 3378.5,
      ask: 3378.7,
      text: "SELL LIMIT XAUUSD 3380 - 3382\nSL 3390\nTP1 3368\nTP2 3356\nTP3 3342",
    },
    eurusd: {
      symbol: "EURUSD",
      bid: 1.0848,
      ask: 1.085,
      text: "EUR/USD BUY 1.0840 - 1.0855\nSL 1.0800\nTP1 1.0920 (+70 pips)\nTP2 1.0980",
    },
    "buy-now": {
      symbol: "XAUUSD",
      bid: 3373.8,
      ask: 3374.0,
      text: "GOLD BUY NOW\nSL 3364\nTP1 3388\nTP2 3402",
    },
    "be-cmd": {
      symbol: "XAUUSD",
      bid: 3380.2,
      ask: 3380.4,
      text: "Move SL to BE",
    },
    "close-50": {
      symbol: "XAUUSD",
      bid: 3384.0,
      ask: 3384.2,
      text: "CLOSE 50%",
    },
    "remove-sl": {
      symbol: "XAUUSD",
      bid: 3372.0,
      ask: 3372.2,
      text: "REMOVE SL",
    },
  };

  const state = {
    view: "overview",
    status: null,
    settings: null,
    providers: [],
    symbols: [],
    brokerSuffix: "",
    positions: [],
    positionEvents: [],
    waiting: [],
    signals: [],
    analytics: null,
    journalFilter: { action: "", provider_id: "" },
    symbolClassFilter: "",
    expandedSignalIds: new Set(),
    lastAnalysis: null,
    editingPositionId: null,
    sse: null,
    sseRetryTimer: null,
    sseAttempt: 0,
    refreshTimer: null,
    countdownTimer: null,
    deferredInstallPrompt: null,
    locked: false,
    initialized: false,
    pendingDeleteProviderId: null,
    pendingDeleteTimer: null,
  };

  // =========================================================================
  // DOM & formatting helpers (strictly XSS-safe: textContent + createElement)
  // =========================================================================
  function $(id) {
    return document.getElementById(id);
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => {
        if (v !== undefined && v !== null) node.setAttribute(k, String(v));
      });
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function fmtCurrency(value, signed = false) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "$0.00";
    const abs = Math.abs(n).toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    if (n < 0) return `-$${abs}`;
    if (signed && n > 0) return `+$${abs}`;
    return `$${abs}`;
  }

  function fmtPercent(value, decimals = 2) {
    const n = Number(value);
    if (!Number.isFinite(n)) return `${(0).toFixed(decimals)}%`;
    return `${n.toFixed(decimals)}%`;
  }

  function symbolDigits(canonical) {
    const found = state.symbols.find((s) => s.canonical_symbol === canonical);
    if (found && Number.isFinite(Number(found.digits))) return Number(found.digits);
    if (canonical && canonical.includes("JPY")) return 3;
    if (canonical && ["EURUSD", "GBPUSD", "AUDUSD", "USDCAD", "USDCHF"].includes(canonical)) return 5;
    if (canonical === "XAGUSD") return 3;
    return 2;
  }

  function symbolSpec(canonical) {
    return state.symbols.find((s) => s.canonical_symbol === canonical) || null;
  }

  function fmtPrice(value, canonical) {
    const n = Number(value);
    if (!Number.isFinite(n)) return "—";
    const d = symbolDigits(canonical);
    return n.toFixed(d);
  }

  function fmtTimeShort(iso) {
    if (!iso) return "—";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso).slice(11, 19);
    return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  }

  function fmtDateTimeShort(iso) {
    if (!iso) return "—";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso);
    return date.toLocaleString([], {
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  }

  function fmtCountdown(expiresIso) {
    if (!expiresIso) return "—";
    const target = new Date(expiresIso).getTime();
    if (Number.isNaN(target)) return "—";
    const diffSec = Math.max(0, Math.floor((target - Date.now()) / 1000));
    if (diffSec <= 0) return "EXPIRING";
    const hrs = Math.floor(diffSec / 3600);
    const mins = Math.floor((diffSec % 3600) / 60);
    const secs = diffSec % 60;
    const pad = (x) => String(x).padStart(2, "0");
    return hrs > 0 ? `${hrs}:${pad(mins)}:${pad(secs)}` : `${pad(mins)}:${pad(secs)}`;
  }

  function toast(message, kind = "info") {
    const stack = $("toastStack");
    if (!stack) return;
    const node = el("div", `toast is-${kind}`, message);
    stack.appendChild(node);
    while (stack.children.length > 4) {
      stack.removeChild(stack.firstChild);
    }
    window.setTimeout(() => {
      if (node.parentNode === stack) stack.removeChild(node);
    }, 3600);
  }

  function actionChipClass(action) {
    const val = String(action || "").toUpperCase();
    if (val === "ENTER" || val === "OPEN" || val === "BREAKEVEN" || val === "TP_PARTIAL_CLOSE" || val === "TP_FULL_CLOSE") {
      return "chip chip-emerald";
    }
    if (val === "WAIT" || val === "WAITING_ENTRY" || val === "AUTO_BREAKEVEN" || val === "PARTIAL_TP") {
      return "chip chip-amber";
    }
    if (val === "SKIP" || val === "REJECTED" || val === "SL_HIT" || val === "EXECUTION_FAILED") {
      return "chip chip-crimson";
    }
    if (val === "COMMAND" || val === "MANAGE") return "chip chip-cyan";
    return "chip chip-neutral";
  }

  function modeClass(mode) {
    const m = String(mode || "SIMULATION").toUpperCase();
    if (m === "LIVE") return "is-live";
    if (m === "DEMO") return "is-demo";
    return "is-sim";
  }

  // =========================================================================
  // API layer
  // =========================================================================
  async function api(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    let body = options.body;
    if (body !== undefined && body !== null && typeof body !== "string") {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(body);
    }
    const resp = await fetch(path, {
      method: options.method || "GET",
      credentials: "same-origin",
      headers,
      body,
    });
    if (resp.status === 401 && !path.startsWith("/api/auth/")) {
      handleUnauthorized();
      throw new Error("Authentication required");
    }
    const text = await resp.text();
    let data = {};
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = { raw: text };
      }
    }
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  function handleUnauthorized() {
    state.locked = true;
    stopSSE();
    setSseIndicator("locked", "LOCKED");
    $("pinUnlockError").hidden = true;
    $("pinOverlay").hidden = false;
    window.setTimeout(() => $("pinUnlockInput").focus(), 40);
  }

  // =========================================================================
  // Navigation & Modals
  // =========================================================================
  function switchView(viewName, options = {}) {
    if (!VIEW_META[viewName]) return;
    state.view = viewName;

    document.querySelectorAll(".nav-item[data-view]").forEach((btn) => {
      const active = btn.dataset.view === viewName;
      btn.classList.toggle("is-active", active);
      if (active) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });

    document.querySelectorAll(".view-pane[data-view-pane]").forEach((pane) => {
      pane.hidden = pane.dataset.viewPane !== viewName;
    });

    $("viewEyebrow").textContent = VIEW_META[viewName].eyebrow;
    $("viewTitle").textContent = VIEW_META[viewName].title;
    try {
      window.history.replaceState(null, "", `#${viewName}`);
    } catch {
      // Ignore history restrictions in sandboxed environments
    }

    if (viewName === "journal") {
      renderEquityCurve();
      if (state.initialized && !state.locked && !options.skipFetch) {
        refreshSignals().catch(() => {});
      }
    } else if (viewName === "positions") {
      renderPositionsView();
    } else if (viewName === "channels") {
      renderChannelsView();
    } else if (viewName === "settings") {
      populateSettingsForm();
    }
  }

  function openModal(id) {
    const node = $(id);
    if (node) node.hidden = false;
  }

  function closeModal(id) {
    const node = $(id);
    if (node) node.hidden = true;
  }

  // =========================================================================
  // SSE Real-Time Stream
  // =========================================================================
  function setSseIndicator(stateClass, label) {
    const pill = $("sseStatusPill");
    const dot = $("sseStatusDot");
    const text = $("sseStatusText");
    pill.className = `sse-pill is-${stateClass}`;
    dot.className =
      stateClass === "live"
        ? "dot is-online"
        : stateClass === "locked"
          ? "dot is-crimson"
          : "dot is-amber";
    text.textContent = label;
  }

  function startSSE() {
    if (state.locked || state.sse) return;
    setSseIndicator("reconnecting", "CONNECTING");
    const es = new EventSource("/api/events", { withCredentials: true });
    state.sse = es;

    const scheduleRefresh = () => {
      if (state.refreshTimer) return;
      state.refreshTimer = window.setTimeout(() => {
        state.refreshTimer = null;
        refreshLiveData().catch(() => {});
      }, 220);
    };

    es.onopen = () => {
      state.sseAttempt = 0;
      setSseIndicator("live", "LIVE STREAM");
    };

    es.addEventListener("status", (ev) => {
      try {
        const envelope = JSON.parse(ev.data);
        if (envelope && envelope.data && envelope.data.account) {
          state.status = envelope.data;
          renderStatusAndOverview();
        } else {
          scheduleRefresh();
        }
      } catch {
        scheduleRefresh();
      }
    });

    ["signal", "decision", "position", "waiting", "command", "kill_switch"].forEach((evName) => {
      es.addEventListener(evName, () => scheduleRefresh());
    });

    es.addEventListener("heartbeat", (ev) => {
      try {
        const env = JSON.parse(ev.data);
        const hb = env.data || {};
        if (typeof hb.waiting_count === "number" || typeof hb.open_positions === "number") {
          const totalBadge = (hb.open_positions || 0) + (hb.waiting_count || 0);
          updateNavBadge(totalBadge);
        }
      } catch {
        // Ignore malformed heartbeat
      }
    });

    es.onerror = async () => {
      if (state.sse !== es) return;
      stopSSE();
      if (state.locked) return;
      try {
        const authResp = await fetch("/api/auth/status", {
          cache: "no-store",
          credentials: "same-origin",
        });
        if (authResp.ok) {
          const authData = await authResp.json();
          if (authData && authData.pin_enabled && !authData.authenticated) {
            handleUnauthorized();
            return;
          }
        }
      } catch {
        // Network error — fall through to reconnect backoff
      }
      if (state.locked || state.sse) return;
      setSseIndicator("reconnecting", "RECONNECTING");
      const delay = Math.min(10000, 1000 * 2 ** Math.min(state.sseAttempt, 4));
      state.sseAttempt += 1;
      state.sseRetryTimer = window.setTimeout(() => {
        state.sseRetryTimer = null;
        startSSE();
      }, delay);
    };
  }

  function stopSSE() {
    if (state.sseRetryTimer) {
      window.clearTimeout(state.sseRetryTimer);
      state.sseRetryTimer = null;
    }
    if (state.sse) {
      state.sse.close();
      state.sse = null;
    }
  }

  function updateNavBadge(count) {
    const badge = $("navPositionsBadge");
    if (!badge) return;
    if (count > 0) {
      badge.textContent = String(count);
      badge.hidden = false;
    } else {
      badge.hidden = true;
    }
  }

  // =========================================================================
  // Data Loading
  // =========================================================================
  async function loadAllData() {
    await Promise.all([
      refreshStatus(),
      refreshSettings(),
      refreshProviders(),
      refreshSymbols(),
      refreshPositions(),
      refreshWaiting(),
      refreshSignals(),
      refreshAnalytics(),
    ]);
    populateProviderSelects();
    populateSymbolSelects();
    populateSettingsForm();
    renderAll();
  }

  async function refreshLiveData() {
    await Promise.all([
      refreshStatus(),
      refreshPositions(),
      refreshWaiting(),
      refreshSignals(),
      refreshAnalytics(),
    ]);
    renderStatusAndOverview();
    renderPositionsView();
    renderJournalView();
  }

  async function refreshStatus() {
    state.status = await api("/api/status");
  }

  async function refreshSettings() {
    state.settings = await api("/api/settings");
  }

  async function refreshProviders() {
    const data = await api("/api/providers");
    state.providers = Array.isArray(data.providers) ? data.providers : [];
  }

  async function refreshSymbols() {
    const data = await api("/api/symbols");
    state.brokerSuffix = data.broker_suffix || "";
    state.symbols = Array.isArray(data.symbols) ? data.symbols : [];
  }

  async function refreshPositions() {
    const data = await api("/api/positions");
    state.positions = Array.isArray(data.positions) ? data.positions : [];
    state.positionEvents = Array.isArray(data.events) ? data.events : [];
  }

  async function refreshWaiting() {
    const data = await api("/api/waiting");
    state.waiting = Array.isArray(data.waiting) ? data.waiting : [];
  }

  async function refreshSignals() {
    const params = new URLSearchParams({ limit: "120" });
    if (state.journalFilter.action) params.set("action", state.journalFilter.action);
    if (state.journalFilter.provider_id) params.set("provider_id", state.journalFilter.provider_id);
    const data = await api(`/api/signals?${params.toString()}`);
    state.signals = Array.isArray(data.signals) ? data.signals : [];
    if (state.view === "journal" || state.view === "overview") {
      renderJournalTable();
      renderOverviewEvents();
    }
  }

  async function refreshAnalytics() {
    state.analytics = await api("/api/analytics");
  }

  function renderAll() {
    renderStatusAndOverview();
    renderPositionsView();
    renderJournalView();
    renderChannelsView();
    updateSpreadReadout();
    syncSimButtonSymbol();
  }

  // =========================================================================
  // VIEW 1: Status Shell & Overview Command Center
  // =========================================================================
  function renderStatusAndOverview() {
    const st = state.status;
    if (!st) return;

    const mode = String(st.mode || "SIMULATION").toUpperCase();
    const mClass = modeClass(mode);
    const ksActive = Boolean(st.kill_switch_active);

    $("sidebarVersion").textContent = `v${st.version || "2.0.0"} Terminal`;
    $("topModePill").className = `mode-pill ${mClass}`;
    $("topModePill").textContent = mode;
    $("settingsModePill").className = `mode-pill ${mClass}`;
    $("settingsModePill").textContent = mode;

    const sideCard = $("sidebarModeCard");
    sideCard.className = `sidebar-footer ${mClass}`;
    $("sidebarModeShield").textContent = mode.charAt(0);
    $("sidebarModeTitle").textContent = mode;
    $("sidebarModeDesc").textContent =
      mode === "SIMULATION"
        ? "Paper broker active"
        : mode === "DEMO"
          ? "MT5 demo account only"
          : "LIVE capital execution";

    document.querySelectorAll("[data-mode-select]").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.modeSelect === mode);
    });

    // Bridges
    const tg = st.telegram || {};
    $("sidebarTelegramDot").className = `dot ${tg.connected ? "is-online" : tg.configured ? "is-amber" : "is-offline"}`;
    $("sidebarTelegramText").textContent = tg.connected
      ? "Connected"
      : tg.configured
        ? "Session pending"
        : tg.adapter_installed
          ? "Not configured"
          : "Adapter absent";

    const mt5 = st.mt5 || {};
    $("sidebarMt5Dot").className = `dot ${mt5.connected ? "is-online" : mt5.supported_host ? "is-amber" : "is-offline"}`;
    $("sidebarMt5Text").textContent = mt5.connected
      ? "Connected"
      : mt5.supported_host
        ? "Terminal offline"
        : "Windows host bridge";

    // Kill switch UI
    const ksBtn = $("killSwitchButton");
    ksBtn.classList.toggle("is-tripped", ksActive);
    $("killSwitchLabel").textContent = ksActive ? "Reset Kill-Switch" : "Kill-Switch";
    $("killSwitchBanner").hidden = !ksActive;
    $("killBannerReason").textContent = st.kill_switch_reason || "All new order executions are halted.";

    // Lock button & PIN status
    const pinOn = Boolean(st.pin_enabled);
    $("lockButton").hidden = !pinOn;
    $("pinStatusChip").textContent = pinOn ? "ENABLED" : "DISABLED";
    $("pinStatusChip").className = `chip ${pinOn ? "chip-emerald" : "chip-neutral"}`;
    $("btnDisablePin").hidden = !pinOn;

    // Diagnostics in settings
    $("diagPlatformChip").textContent = `${st.platform || "Host"} · v${st.version || "2.0.0"}`;
    $("diagTelegram").textContent = tg.connected
      ? "Connected"
      : `cfg:${tg.configured ? "yes" : "no"} · pkg:${tg.adapter_installed ? "yes" : "no"}`;
    $("diagMt5").textContent = mt5.connected
      ? "Connected"
      : `host:${mt5.supported_host ? "win" : "non-win"} · pkg:${mt5.adapter_installed ? "yes" : "no"}`;

    // Account KPIs
    const acct = st.account || {};
    const dd = st.drawdown || {};
    const an = st.analytics || state.analytics || {};
    const riskRules = (state.settings && state.settings.risk_rules) || {};

    $("overviewAcctTag").textContent = mode === "SIMULATION" ? "PAPER USD" : `${mode} USD`;
    $("topAccountEquity").textContent = fmtCurrency(acct.equity || 0);
    const loginTag = mt5.connected && mt5.login ? `#${mt5.login}` : mode === "SIMULATION" ? "PAPER" : mode;
    $("topAccountMeta").textContent = loginTag;
    $("kpiEquity").textContent = fmtCurrency(acct.equity || 0);
    $("kpiBalance").textContent = fmtCurrency(acct.balance || 0);
    const flt = Number(acct.floating_pnl || 0);
    const fltEl = $("kpiFloating");
    fltEl.textContent = `Float ${fmtCurrency(flt, true)}`;
    fltEl.className = `mono ${flt > 0 ? "positive" : flt < 0 ? "negative" : ""}`;

    const dailyPnl = Number(acct.daily_realized_pnl || 0);
    const dailyEl = $("kpiDailyPnl");
    dailyEl.textContent = fmtCurrency(dailyPnl, true);
    dailyEl.className = `kpi-value mono ${dailyPnl > 0 ? "positive" : dailyPnl < 0 ? "negative" : ""}`;

    const dailyDd = Number(dd.daily_drawdown_percent || 0);
    const dailyLimit = Number(dd.daily_limit_percent || riskRules.daily_loss_limit_percent || 3);
    const dailyRatio = dailyLimit > 0 ? Math.min(1, Math.max(0, dailyDd / dailyLimit)) : 0;
    $("kpiDailyDdPct").textContent = fmtPercent(dailyDd);
    $("kpiDailyLimitPct").textContent = fmtPercent(dailyLimit);
    const dFill = $("dailyGaugeFill");
    dFill.setAttribute("width", String(Math.round(dailyRatio * 200)));
    dFill.setAttribute("class", `gauge-fill ${dailyRatio >= 0.85 ? "is-crimson" : dailyRatio >= 0.55 ? "is-amber" : "is-emerald"}`);
    $("kpiDailyChip").textContent = dailyRatio >= 1 ? "BREACH" : dailyRatio >= 0.65 ? "CAUTION" : "SAFE";
    $("kpiDailyChip").className = `chip ${dailyRatio >= 1 ? "chip-crimson" : dailyRatio >= 0.65 ? "chip-amber" : "chip-emerald"}`;

    const overallDd = Number(dd.overall_drawdown_percent || 0);
    const overallLimit = Number(dd.overall_limit_percent || riskRules.max_overall_drawdown_percent || 8);
    const overallRatio = overallLimit > 0 ? Math.min(1, Math.max(0, overallDd / overallLimit)) : 0;
    $("kpiOverallDdPct").textContent = fmtPercent(overallDd);
    $("kpiOverallLimitPct").textContent = fmtPercent(overallLimit);
    $("kpiPeakEquity").textContent = fmtCurrency(acct.peak_equity || acct.balance || 0);
    const oFill = $("overallGaugeFill");
    oFill.setAttribute("width", String(Math.round(overallRatio * 200)));
    oFill.setAttribute("class", `gauge-fill ${overallRatio >= 0.85 ? "is-crimson" : overallRatio >= 0.55 ? "is-amber" : "is-gold"}`);
    $("kpiOverallChip").textContent = overallRatio >= 1 ? "TRIPPED" : overallRatio >= 0.65 ? "WARN" : "GUARDED";
    $("kpiOverallChip").className = `chip ${overallRatio >= 1 ? "chip-crimson" : overallRatio >= 0.65 ? "chip-amber" : "chip-cyan"}`;

    const openPos = Number(st.open_positions || 0);
    const maxPos = Number(riskRules.max_positions || 4);
    const openRisk = Number(acct.open_risk_percent || 0);
    const maxOpenRisk = Number(riskRules.max_open_risk_percent || 2);
    $("kpiPositions").textContent = `${openPos} / ${maxPos}`;
    $("kpiOpenRisk").textContent = `${fmtPercent(openRisk)} / ${fmtPercent(maxOpenRisk)}`;
    $("kpiWinRate").textContent = `${Number(an.win_rate || 0).toFixed(1)}%`;
    $("kpiProfitFactor").textContent = formatProfitFactor(an.profit_factor, an.wins);

    const waitCount = Number(st.waiting_count || state.waiting.length || 0);
    $("pipelineWaitingChip").textContent = `${waitCount} WAITING`;
    updateNavBadge(openPos + waitCount);

    renderOverviewPositions();
    renderOverviewEvents();
  }

  function formatProfitFactor(pf, wins) {
    if (pf === null || pf === undefined) {
      return Number(wins || 0) > 0 ? "∞" : "0.00";
    }
    const n = Number(pf);
    return Number.isFinite(n) ? n.toFixed(2) : "0.00";
  }

  function renderOverviewPositions() {
    const tbody = $("overviewPositionsBody");
    clearNode(tbody);
    const openList = state.positions.filter((p) => p.status !== "CLOSED").slice(0, 6);
    if (!openList.length) {
      const tr = el("tr", "empty-row");
      const td = el("td", "", "No open positions right now.");
      td.colSpan = 6;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    openList.forEach((p) => {
      const tr = el("tr");
      tr.appendChild(el("td", "mono", p.canonical_symbol));
      const sideTd = el("td");
      sideTd.appendChild(el("span", `chip ${p.direction === "BUY" ? "chip-emerald" : "chip-crimson"}`, p.direction));
      tr.appendChild(sideTd);
      tr.appendChild(el("td", "mono", `${Number(p.remaining_volume).toFixed(2)}`));
      tr.appendChild(el("td", "mono", fmtPrice(p.open_price, p.canonical_symbol)));
      const slTd = el("td", "mono", p.stop_loss > 0 ? fmtPrice(p.stop_loss, p.canonical_symbol) : "NONE");
      if (p.breakeven_moved) {
        slTd.appendChild(document.createTextNode(" "));
        slTd.appendChild(el("span", "chip chip-amber", "BE"));
      }
      tr.appendChild(slTd);
      const uPnl = Number(p.unrealized_pnl || 0);
      tr.appendChild(el("td", `mono ${uPnl > 0 ? "positive" : uPnl < 0 ? "negative" : ""}`, fmtCurrency(uPnl, true)));
      tbody.appendChild(tr);
    });
  }

  function renderOverviewEvents() {
    const list = $("overviewEventsFeed");
    clearNode(list);
    const items = [];
    state.signals.slice(0, 6).forEach((s) => {
      items.push({
        ts: s.received_at,
        title: `${s.canonical_symbol || "MSG"} ${s.direction || ""}`.trim(),
        badge: s.action || s.status,
        meta: `${s.provider_id} · ${s.reason || s.status} · ${fmtTimeShort(s.received_at)}`,
      });
    });
    state.positionEvents.slice(0, 4).forEach((e) => {
      items.push({
        ts: e.created_at,
        title: e.event_type,
        badge: e.event_type,
        meta: `Pos #${e.position_id || "—"} · ${fmtTimeShort(e.created_at)}`,
      });
    });
    items.sort((a, b) => String(b.ts || "").localeCompare(String(a.ts || "")));
    const top = items.slice(0, 7);
    if (!top.length) {
      list.appendChild(el("li", "feed-empty", "Awaiting signals or execution events."));
      return;
    }
    top.forEach((item) => {
      const li = el("li", "feed-item");
      const main = el("div", "feed-main");
      main.appendChild(el("div", "feed-title", item.title));
      main.appendChild(el("span", "feed-meta mono", item.meta));
      li.appendChild(main);
      li.appendChild(el("span", actionChipClass(item.badge), item.badge));
      list.appendChild(li);
    });
  }

  function setPipelineState(stageStatuses, summaryText) {
    $("pipelineSummary").textContent = summaryText;
    document.querySelectorAll("#pipelineTrack .pipeline-step").forEach((li) => {
      const st = stageStatuses[li.dataset.stage] || "";
      li.className = st ? `pipeline-step is-${st}` : "pipeline-step";
    });
  }

  // =========================================================================
  // VIEW 2: Signal & Command Lab + SVG Visual Price Ladder
  // =========================================================================
  function populateProviderSelects() {
    const labSel = $("labProvider");
    const jSel = $("journalProviderFilter");
    const prevLab = labSel.value;
    const prevJ = jSel.value;

    clearNode(labSel);
    clearNode(jSel);
    jSel.appendChild(new Option("All providers", ""));

    if (!state.providers.length) {
      labSel.appendChild(new Option("gold-desk", "gold-desk"));
      return;
    }
    state.providers.forEach((p) => {
      const label = p.enabled ? p.name : `${p.name} (paused)`;
      labSel.appendChild(new Option(label, p.id));
      jSel.appendChild(new Option(p.name, p.id));
    });
    if (prevLab && Array.from(labSel.options).some((o) => o.value === prevLab)) labSel.value = prevLab;
    if (prevJ && Array.from(jSel.options).some((o) => o.value === prevJ)) jSel.value = prevJ;
  }

  function populateSymbolSelects() {
    const labSym = $("labSymbol");
    const simSym = $("simSymbol");
    const prevLab = labSym.value || "XAUUSD";
    const prevSim = simSym.value || "XAUUSD";

    clearNode(labSym);
    clearNode(simSym);

    const list = state.symbols.length ? state.symbols : [{ canonical_symbol: "XAUUSD", enabled: true }];
    list.forEach((s) => {
      const label = s.enabled ? s.canonical_symbol : `${s.canonical_symbol} (off)`;
      labSym.appendChild(new Option(label, s.canonical_symbol));
      simSym.appendChild(new Option(label, s.canonical_symbol));
    });

    if (Array.from(labSym.options).some((o) => o.value === prevLab)) labSym.value = prevLab;
    if (Array.from(simSym.options).some((o) => o.value === prevSim)) simSym.value = prevSim;
    updateSpreadReadout();
  }

  function updateSpreadReadout() {
    const sym = $("labSymbol").value || "XAUUSD";
    const bid = Number($("labBid").value);
    const ask = Number($("labAsk").value);
    const spec = symbolSpec(sym);
    const maxSpread = spec ? Number(spec.max_spread) : 0.8;
    const digits = symbolDigits(sym);

    $("labMaxSpreadChip").textContent = `MAX SPREAD ${maxSpread.toFixed(Math.min(digits, 5))}`;

    const meter = $("labSpreadMeter");
    if (!Number.isFinite(bid) || !Number.isFinite(ask) || ask < bid) {
      $("labSpreadValue").textContent = "INVALID";
      $("labSpreadHint").textContent = "Ask must be >= Bid";
      meter.classList.add("is-wide");
      return;
    }
    const spread = ask - bid;
    $("labSpreadValue").textContent = spread.toFixed(Math.min(digits, 5));
    const wide = spread > maxSpread;
    meter.classList.toggle("is-wide", wide);
    $("labSpreadHint").textContent = wide ? `Exceeds limit (${maxSpread})` : "Within limit";
  }

  function applyPreset(presetKey) {
    const preset = PRESETS[presetKey];
    if (!preset) return;
    $("labRawText").value = preset.text;
    if (preset.symbol && Array.from($("labSymbol").options).some((o) => o.value === preset.symbol)) {
      $("labSymbol").value = preset.symbol;
    }
    $("labBid").value = String(preset.bid);
    $("labAsk").value = String(preset.ask);
    updateSpreadReadout();
  }

  async function runAnalyze(execute) {
    const rawText = $("labRawText").value.trim();
    if (!rawText) {
      toast("Enter a signal or command message first.", "warn");
      return;
    }
    const payload = {
      raw_text: rawText,
      provider_id: $("labProvider").value || "gold-desk",
      symbol: $("labSymbol").value || null,
      bid: Number($("labBid").value),
      ask: Number($("labAsk").value),
      execute: Boolean(execute),
    };
    const msgId = $("labMessageId").value.trim();
    const replyId = $("labReplyToId").value.trim();
    if (msgId) payload.telegram_message_id = Number(msgId);
    if (replyId) payload.reply_to_message_id = Number(replyId);

    $("btnAnalyzeOnly").disabled = true;
    $("btnAnalyzeExecute").disabled = true;
    try {
      const res = await api("/api/analyze", { method: "POST", body: payload });
      state.lastAnalysis = res;
      renderAnalysisResult(res);
      await refreshLiveData();
      if (res.kind === "command") {
        toast(
          res.result && res.result.applied
            ? `Command applied: ${res.command.action}`
            : `Command ${res.result ? res.result.reason : "not applied"}`,
          res.result && res.result.applied ? "success" : "warn"
        );
      } else {
        const action = res.decision ? res.decision.action : "DONE";
        toast(
          execute && action === "ENTER"
            ? `Signal ${action} — ${res.executions && res.executions.some((x) => x.success) ? "order executed" : "execution failed"}`
            : `Signal analyzed: ${action} (${res.decision ? res.decision.reason : ""})`,
          action === "ENTER" ? "success" : action === "WAIT" ? "warn" : "error"
        );
      }
    } catch (err) {
      toast(err.message, "error");
    } finally {
      $("btnAnalyzeOnly").disabled = false;
      $("btnAnalyzeExecute").disabled = false;
    }
  }

  function renderAnalysisResult(res) {
    $("labEmptyState").hidden = true;
    const badge = $("labDecisionBadge");

    if (res.kind === "command") {
      $("labSignalResult").hidden = true;
      $("labCommandResult").hidden = false;

      const applied = Boolean(res.result && res.result.applied);
      const reason = (res.result && res.result.reason) || "UNKNOWN";
      const act = (res.command && res.command.action) || "COMMAND";
      const isBlocked = reason === "REMOVE_SL_FORBIDDEN";

      badge.textContent = isBlocked ? "BLOCKED" : applied ? "COMMAND" : "NO MATCH";
      badge.className = `action-badge ${isBlocked ? "is-blocked" : "is-command"}`;
      $("labCommandBanner").className = `decision-banner ${isBlocked ? "is-skip" : "is-command"}`;
      $("labCommandAction").textContent = act;
      $("labCommandStatus").textContent = applied ? "APPLIED" : isBlocked ? "BLOCKED" : "IGNORED";
      $("labCommandStatus").className = `chip mono ${applied ? "chip-emerald" : isBlocked ? "chip-crimson" : "chip-amber"}`;
      $("labCommandReason").textContent = `Reason: ${reason}`;

      const list = $("labCommandList");
      clearNode(list);
      const results = (res.result && Array.isArray(res.result.results)) ? res.result.results : [];
      if (!results.length) {
        const resultObj = res.result || {};
        const friendlyReasons = {
          REMOVE_SL_FORBIDDEN: "Stop-loss removal is blocked by hub safety rules (allow_remove_sl = false).",
          NO_OPEN_POSITION: "No open position found for this provider.",
          NO_MATCHING_OPEN_POSITION: "No matching open position linked to that reply message ID.",
          NO_WAITING_SIGNAL: "No active waiting-entry signal found to cancel.",
          NO_MATCHING_WAITING_SIGNAL: "No waiting-entry signal matched that reply message ID.",
          UNKNOWN_COMMAND: "Command could not be matched to a supported management action.",
        };
        let summary = resultObj.message || friendlyReasons[reason];
        if (!summary && act === "CANCEL_WAITING" && applied) {
          summary = resultObj.signal_id
            ? `Cancelled waiting-entry signal #${resultObj.signal_id}.`
            : "Cancelled waiting-entry signal.";
        }
        if (!summary) {
          summary = applied
            ? `${act} applied (${reason}).`
            : `${act} not applied — ${reason}.`;
        }
        list.appendChild(el("div", "command-result-item", summary));
      } else {
        results.forEach((r) => {
          list.appendChild(
            el(
              "div",
              "command-result-item",
              `Position #${r.position_id || "—"} (Ticket ${r.ticket || "—"}) · ${r.applied ? "APPLIED" : "FAILED"} · ${r.reason || ""}`
            )
          );
        });
      }
      setPipelineState(
        { receive: "pass", parse: "pass", risk: isBlocked ? "fail" : "active", execute: applied ? "pass" : "warn" },
        `Command ${act} -> ${reason}`
      );
      return;
    }

    $("labCommandResult").hidden = true;
    $("labSignalResult").hidden = false;

    const sig = res.signal || {};
    const dec = res.decision || {};
    const val = res.validation || {};
    const action = String(dec.action || "SKIP").toUpperCase();
    const sym = sig.symbol || $("labSymbol").value || "XAUUSD";

    badge.textContent = action;
    badge.className = `action-badge ${action === "ENTER" ? "is-enter" : action === "WAIT" ? "is-wait" : "is-skip"}`;
    $("labDecisionBanner").className = `decision-banner ${action === "ENTER" ? "is-enter" : action === "WAIT" ? "is-wait" : "is-skip"}`;
    $("labActionText").textContent = action;
    $("labReasonChip").textContent = dec.reason || "OK";
    $("labReasonChip").className = actionChipClass(action);

    $("resSymbol").textContent = sym;
    $("resDirection").textContent = sig.direction || "—";
    $("resZone").textContent = sig.entry
      ? sig.entry.type === "MARKET"
        ? `MKT ${fmtPrice(sig.entry.low, sym)}`
        : `${fmtPrice(sig.entry.low, sym)}–${fmtPrice(sig.entry.high, sym)}`
      : "—";
    $("resExecPrice").textContent = dec.executable_price !== null && dec.executable_price !== undefined
      ? fmtPrice(dec.executable_price, sym)
      : "—";
    $("resRR").textContent = dec.effective_rr !== null && dec.effective_rr !== undefined
      ? `${Number(dec.effective_rr).toFixed(2)}R`
      : "—";
    const vp = dec.volume_plan;
    $("resVolume").textContent = vp ? `${Number(vp.volume).toFixed(2)} lots` : "—";
    $("resRiskAmount").textContent = vp ? fmtCurrency(vp.actual_risk_amount || vp.requested_risk_amount || 0) : "—";
    $("resConfidence").textContent = sig.parser_confidence !== undefined
      ? `${Math.round(Number(sig.parser_confidence) * 100)}%`
      : "—";
    $("resFingerprint").textContent = dec.signal_fingerprint || "—";

    // Validation & decision note pills
    const reasonsRow = $("labReasonsRow");
    clearNode(reasonsRow);
    const notes = [
      ...(Array.isArray(val.reasons) ? val.reasons.map((r) => ({ text: `VAL: ${r}`, cls: "chip chip-crimson mono" })) : []),
      ...(Array.isArray(dec.notes) ? dec.notes.map((n) => ({ text: n, cls: "chip chip-neutral mono" })) : []),
    ];
    if (notes.length) {
      notes.forEach((n) => reasonsRow.appendChild(el("span", n.cls, n.text)));
      reasonsRow.hidden = false;
    } else {
      reasonsRow.hidden = true;
    }

    // Execution result summary
    const execBox = $("labExecutionBox");
    clearNode(execBox);
    const execs = Array.isArray(res.executions) ? res.executions : [];
    if (execs.length) {
      const ok = execs.some((e) => e.success);
      execBox.className = `execution-box ${ok ? "" : "is-failed"}`;
      const lines = execs.map((e) =>
        e.success
          ? `FILLED Ticket #${e.ticket} · ${e.broker_symbol} · ${Number(e.volume).toFixed(2)} lots @ ${fmtPrice(e.price, sym)} (${e.mode})`
          : `REJECTED · ${e.comment || e.retcode}`
      );
      execBox.textContent = lines.join(" | ");
      execBox.hidden = false;
    } else {
      execBox.hidden = true;
    }

    setPipelineState(
      {
        receive: "pass",
        parse: val.valid === false ? "fail" : "pass",
        risk: action === "SKIP" ? "fail" : action === "WAIT" ? "warn" : "pass",
        execute: execs.some((e) => e.success) ? "pass" : action === "ENTER" ? "active" : action === "WAIT" ? "warn" : "fail",
      },
      `${sym} ${sig.direction || ""} -> ${action} (${dec.reason || ""})`
    );

    renderPriceLadder(sig, dec, res);
    renderTpSplitStrip(sig, vp);
  }

  function renderPriceLadder(sig, dec, res) {
    const svg = $("priceLadderSvg");
    clearNode(svg);

    const sym = sig.symbol || $("labSymbol").value || "XAUUSD";
    const sl = Number(sig.stop_loss);
    const entry = sig.entry;
    const tps = Array.isArray(sig.take_profits) ? sig.take_profits.map(Number).filter(Number.isFinite) : [];
    const bid = Number($("labBid").value);
    const ask = Number($("labAsk").value);
    const livePrice = dec.executable_price !== null && dec.executable_price !== undefined
      ? Number(dec.executable_price)
      : (sig.direction === "SELL" ? bid : ask);

    const prices = [];
    if (Number.isFinite(sl) && sl > 0) prices.push(sl);
    if (entry) {
      if (Number.isFinite(Number(entry.low))) prices.push(Number(entry.low));
      if (Number.isFinite(Number(entry.high))) prices.push(Number(entry.high));
    }
    tps.forEach((tp) => prices.push(tp));
    if (Number.isFinite(livePrice) && livePrice > 0) prices.push(livePrice);

    if (prices.length < 2) {
      const txt = svgEl("text", { x: 260, y: 135, "text-anchor": "middle", class: "svg-empty-text" });
      txt.textContent = "Incomplete price levels — unable to render ladder.";
      svg.appendChild(txt);
      return;
    }

    const minRaw = Math.min(...prices);
    const maxRaw = Math.max(...prices);
    const span = Math.max(maxRaw - minRaw, minRaw * 0.0005 || 1);
    const pad = span * 0.14;
    const pMin = minRaw - pad;
    const pMax = maxRaw + pad;

    const W = 520;
    const H = 270;
    const topY = 22;
    const botY = H - 22;
    const chartLeft = 82;
    const chartRight = 345;
    const priceToY = (p) => botY - ((p - pMin) / (pMax - pMin)) * (botY - topY);

    // Subtle background gridlines + left price axis
    const steps = 4;
    for (let i = 0; i <= steps; i += 1) {
      const p = pMin + ((pMax - pMin) * i) / steps;
      const y = priceToY(p);
      svg.appendChild(svgEl("line", { x1: chartLeft, y1: y, x2: chartRight, y2: y, class: "svg-grid-line" }));
      const lbl = svgEl("text", { x: chartLeft - 8, y: y + 3.5, "text-anchor": "end", class: "svg-axis-label" });
      lbl.textContent = fmtPrice(p, sym);
      svg.appendChild(lbl);
    }

    // Entry zone shaded band
    if (entry && Number.isFinite(Number(entry.low)) && Number.isFinite(Number(entry.high))) {
      const y1 = priceToY(Number(entry.high));
      const y2 = priceToY(Number(entry.low));
      const bandH = Math.max(6, y2 - y1);
      const bandY = (y1 + y2) / 2 - bandH / 2;
      svg.appendChild(svgEl("rect", { x: chartLeft, y: bandY, width: chartRight - chartLeft, height: bandH, rx: 3, class: "svg-zone-rect" }));
    }

    // Collect right-side marker labels with collision spacing
    const labels = [];
    const execRiskDist = Number.isFinite(livePrice) && Number.isFinite(sl) && Math.abs(livePrice - sl) > 0
      ? Math.abs(livePrice - sl)
      : entry
        ? Math.abs((Number(entry.low) + Number(entry.high)) / 2 - sl)
        : 0;

    if (Number.isFinite(sl) && sl > 0) {
      const y = priceToY(sl);
      svg.appendChild(svgEl("line", { x1: chartLeft, y1: y, x2: chartRight, y2: y, class: "svg-sl-line" }));
      labels.push({ y, text: `SL  ${fmtPrice(sl, sym)}`, cls: "svg-tag-sl", tCls: "svg-text-sl" });
    }

    if (entry) {
      const mid = (Number(entry.low) + Number(entry.high)) / 2;
      const y = priceToY(mid);
      const zoneText = entry.type === "MARKET"
        ? `MKT ${fmtPrice(mid, sym)}`
        : `ZONE ${fmtPrice(entry.low, sym)}–${fmtPrice(entry.high, sym)}`;
      labels.push({ y, text: zoneText, cls: "svg-tag-zone", tCls: "svg-text-zone" });
    }

    tps.forEach((tp, idx) => {
      const y = priceToY(tp);
      svg.appendChild(svgEl("line", { x1: chartLeft, y1: y, x2: chartRight, y2: y, class: "svg-tp-line" }));
      const rr = execRiskDist > 0 ? Math.abs(tp - livePrice) / execRiskDist : 0;
      const rrStr = rr > 0 ? ` · ${rr.toFixed(1)}R` : "";
      labels.push({ y, text: `TP${idx + 1} ${fmtPrice(tp, sym)}${rrStr}`, cls: "svg-tag-tp", tCls: "svg-text-tp" });
    });

    if (Number.isFinite(livePrice) && livePrice > 0) {
      const y = priceToY(livePrice);
      svg.appendChild(svgEl("line", { x1: chartLeft, y1: y, x2: chartRight, y2: y, class: "svg-live-line" }));
      const mx = chartLeft + (chartRight - chartLeft) * 0.5;
      const d = `M ${mx} ${y - 6} L ${mx + 6} ${y} L ${mx} ${y + 6} L ${mx - 6} ${y} Z`;
      svg.appendChild(svgEl("path", { d, class: "svg-live-diamond" }));
      labels.push({ y, text: `LIVE ${fmtPrice(livePrice, sym)}`, cls: "svg-tag-live", tCls: "svg-text-live" });
    }

    // Resolve label collisions vertically
    labels.sort((a, b) => a.y - b.y);
    const minGap = 22;
    for (let i = 1; i < labels.length; i += 1) {
      if (labels[i].y - labels[i - 1].y < minGap) {
        labels[i].y = labels[i - 1].y + minGap;
      }
    }
    const maxY = H - 14;
    if (labels.length && labels[labels.length - 1].y > maxY) {
      labels[labels.length - 1].y = maxY;
      for (let i = labels.length - 2; i >= 0; i -= 1) {
        if (labels[i + 1].y - labels[i].y < minGap) {
          labels[i].y = labels[i + 1].y - minGap;
        }
      }
    }

    labels.forEach((lbl) => {
      const pillW = W - (chartRight + 14) - 6;
      svg.appendChild(
        svgEl("rect", {
          x: chartRight + 12,
          y: lbl.y - 9.5,
          width: pillW,
          height: 19,
          rx: 4,
          class: lbl.cls,
        })
      );
      const t = svgEl("text", {
        x: chartRight + 20,
        y: lbl.y + 3.5,
        class: `svg-tag-text ${lbl.tCls}`,
      });
      t.textContent = lbl.text;
      svg.appendChild(t);
    });

    $("labLadderScaleLabel").textContent = `${sym} · ${sig.direction || "—"} · Spread ${Number(res.spread || 0).toFixed(Math.min(symbolDigits(sym), 5))}`;
  }

  function renderTpSplitStrip(sig, vp) {
    const strip = $("labTpSplitStrip");
    clearNode(strip);
    const tps = Array.isArray(sig.take_profits) ? sig.take_profits : [];
    if (!tps.length) return;

    const posRules = (state.settings && state.settings.position_rules) || {};
    const pcts = Array.isArray(posRules.tp_close_percentages) && posRules.tp_close_percentages.length
      ? posRules.tp_close_percentages
      : [40, 30, 30];
    const modeLabel = posRules.multi_tp_mode === "SPLIT_TICKETS" ? "Split Tickets" : "Smart Partial";
    strip.appendChild(el("span", "chip chip-gold mono", modeLabel));

    const totalLots = vp ? Number(vp.volume || 0) : 0;
    const weights = tps.map((_, idx) => Number(pcts[idx] !== undefined ? pcts[idx] : 100 / tps.length));
    const wSum = weights.reduce((acc, w) => acc + Math.max(0, w), 0) || 100;

    if (totalLots > 0 && totalLots < 0.02) {
      strip.appendChild(el("span", "tp-pill is-hit", `Min-lot ${totalLots.toFixed(2)} -> runner + BE @ TP${Number(posRules.breakeven_after_tp_index || 0) + 1}`));
      return;
    }

    tps.forEach((tp, idx) => {
      const sharePct = Math.round((Math.max(0, weights[idx]) / wSum) * 100);
      const lotHint = totalLots > 0 ? ` · ~${(totalLots * sharePct / 100).toFixed(2)}L` : "";
      strip.appendChild(el("span", "tp-pill", `TP${idx + 1} ${sharePct}%${lotHint}`));
    });
  }

  // =========================================================================
  // VIEW 3: Live Positions, Waiting Queue & Tick Simulator
  // =========================================================================
  function syncSimButtonSymbol() {
    const firstOpen = state.positions.find((p) => p.status !== "CLOSED");
    if (!firstOpen) return;
    const symSel = $("simSymbol");
    if (Array.from(symSel.options).some((o) => o.value === firstOpen.canonical_symbol)) {
      symSel.value = firstOpen.canonical_symbol;
    }
    const px = Number(firstOpen.current_price || firstOpen.open_price || 0);
    if (px > 0) {
      const spec = symbolSpec(firstOpen.canonical_symbol);
      const spread = spec ? Math.min(Number(spec.max_spread) * 0.25, 0.2) : 0.2;
      const d = symbolDigits(firstOpen.canonical_symbol);
      $("simBid").value = px.toFixed(d);
      $("simAsk").value = (px + spread).toFixed(d);
    }
  }

  function nudgeSimPrice(deltaRaw) {
    const sym = $("simSymbol").value || "XAUUSD";
    const digits = symbolDigits(sym);
    const quote = SYMBOL_SAMPLE_QUOTES[sym];
    const scale = quote ? quote.step : 1;
    const delta = Number(deltaRaw) * (sym === "XAUUSD" ? 1 : scale);
    const bid = Number($("simBid").value) || 0;
    const ask = Number($("simAsk").value) || bid;
    const spread = Math.max(0, ask - bid);
    const nextBid = Math.max(0, bid + delta);
    $("simBid").value = nextBid.toFixed(digits);
    $("simAsk").value = (nextBid + spread).toFixed(digits);
  }

  function jumpSimToTarget(targetKind) {
    const sym = $("simSymbol").value || "XAUUSD";
    const pos = state.positions.find((p) => p.status !== "CLOSED" && p.canonical_symbol === sym)
      || state.positions.find((p) => p.status !== "CLOSED");
    if (!pos) {
      toast("No open position to jump to.", "warn");
      return;
    }
    $("simSymbol").value = pos.canonical_symbol;
    const d = symbolDigits(pos.canonical_symbol);
    let targetPrice = null;
    if (targetKind === "sl") {
      targetPrice = Number(pos.stop_loss);
    } else {
      const tps = Array.isArray(pos.take_profits) ? pos.take_profits : [];
      const hits = Array.isArray(pos.tp_hits) ? pos.tp_hits : [];
      const nextIdx = tps.findIndex((_, i) => !hits.includes(i));
      targetPrice = nextIdx >= 0 ? Number(tps[nextIdx]) : Number(tps[0]);
    }
    if (!Number.isFinite(targetPrice) || targetPrice <= 0) {
      toast(`No valid ${targetKind.toUpperCase()} price on position.`, "warn");
      return;
    }
    const spread = pos.canonical_symbol === "XAUUSD" ? 0.2 : Math.pow(10, -d) * 2;
    const bid = pos.direction === "BUY" ? targetPrice : Math.max(0, targetPrice - spread);
    $("simBid").value = bid.toFixed(d);
    $("simAsk").value = (bid + spread).toFixed(d);
    toast(`Loaded ${targetKind.toUpperCase()} quote (${bid.toFixed(d)}). Click Push Tick to trigger.`, "info");
  }

  async function pushSimulatedTick() {
    const symbol = $("simSymbol").value || "XAUUSD";
    const bid = Number($("simBid").value);
    const ask = Number($("simAsk").value);
    if (!Number.isFinite(bid) || !Number.isFinite(ask) || bid <= 0 || ask < bid) {
      toast("Enter valid Bid and Ask values.", "warn");
      return;
    }
    $("btnPushTick").disabled = true;
    try {
      const res = await api("/api/tick", {
        method: "POST",
        body: { symbol, bid, ask },
      });
      const events = [];
      (res.position_events || []).forEach((e) => events.push(e.event_type));
      (res.waiting_events || []).forEach((e) => events.push(e.event_type));
      if ((res.expired_signal_ids || []).length) events.push(`${res.expired_signal_ids.length} EXPIRED`);

      $("tickFeedbackChip").textContent = events.length ? events.join(" · ") : `TICK ${fmtPrice(bid, symbol)}`;
      $("tickFeedbackChip").className = `chip mono ${events.length ? "chip-emerald" : "chip-cyan"}`;
      toast(
        events.length ? `Tick triggered: ${events.join(", ")}` : `Quote pushed: ${symbol} ${fmtPrice(bid, symbol)}`,
        events.length ? "success" : "info"
      );
      await refreshLiveData();
    } catch (err) {
      toast(err.message, "error");
    } finally {
      $("btnPushTick").disabled = false;
    }
  }

  function renderPositionsView() {
    const openList = state.positions.filter((p) => p.status !== "CLOSED");
    const closedList = state.positions.filter((p) => p.status === "CLOSED");

    $("openPositionsCount").textContent = `${openList.length} OPEN`;
    $("closedPositionsCount").textContent = `${closedList.length} CLOSED`;
    $("waitingCountChip").textContent = `${state.waiting.length} WAITING`;

    const grid = $("openPositionsList");
    clearNode(grid);
    if (!openList.length) {
      grid.appendChild(el("div", "empty-inline", "No open positions. Execute a signal in Signal Lab or via Telegram."));
    } else {
      openList.forEach((p) => grid.appendChild(buildPositionCard(p)));
    }

    renderWaitingQueue();
    renderClosedPositions(closedList);
  }

  function buildPositionCard(p) {
    const isBuy = p.direction === "BUY";
    const card = el("article", `pos-card ${isBuy ? "is-buy" : "is-sell"}`);

    const top = el("div", "pos-top");
    const title = el("div", "pos-title");
    title.appendChild(el("strong", "mono", p.canonical_symbol));
    title.appendChild(el("span", `chip ${isBuy ? "chip-emerald" : "chip-crimson"}`, p.direction));
    title.appendChild(el("span", `chip ${modeClass(p.mode) === "is-live" ? "chip-crimson" : modeClass(p.mode) === "is-demo" ? "chip-amber" : "chip-cyan"} mono`, p.mode));
    title.appendChild(el("span", "muted mono", `#${p.ticket}`));
    top.appendChild(title);

    const uPnl = Number(p.unrealized_pnl || 0);
    const rPnl = Number(p.realized_pnl || 0);
    const pnlBox = el("div", "pos-pnl");
    pnlBox.appendChild(el("strong", `mono ${uPnl > 0 ? "positive" : uPnl < 0 ? "negative" : ""}`, fmtCurrency(uPnl, true)));
    pnlBox.appendChild(el("small", "mono", `Realized ${fmtCurrency(rPnl, true)}`));
    top.appendChild(pnlBox);
    card.appendChild(top);

    const metrics = el("div", "pos-metrics");
    const addMetric = (label, val, extraChip) => {
      const box = el("div");
      box.appendChild(el("span", "", label));
      const strong = el("strong", "mono", val);
      if (extraChip) {
        strong.appendChild(document.createTextNode(" "));
        strong.appendChild(extraChip);
      }
      box.appendChild(strong);
      metrics.appendChild(box);
    };
    addMetric("Open -> Live", `${fmtPrice(p.open_price, p.canonical_symbol)} -> ${fmtPrice(p.current_price || p.open_price, p.canonical_symbol)}`);
    addMetric(
      "Stop Loss",
      p.stop_loss > 0 ? fmtPrice(p.stop_loss, p.canonical_symbol) : "NONE",
      p.breakeven_moved ? el("span", "chip chip-amber", "BE") : null
    );
    addMetric("Volume (Rem / Init)", `${Number(p.remaining_volume).toFixed(2)} / ${Number(p.initial_volume).toFixed(2)}`);
    card.appendChild(metrics);

    // TP milestone pills
    const tpRow = el("div", "tp-pills");
    const tps = Array.isArray(p.take_profits) ? p.take_profits : [];
    const hits = Array.isArray(p.tp_hits) ? p.tp_hits : [];
    tps.forEach((tp, idx) => {
      const hit = hits.includes(idx);
      tpRow.appendChild(el("span", `tp-pill ${hit ? "is-hit" : ""}`, `TP${idx + 1} ${fmtPrice(tp, p.canonical_symbol)}${hit ? " ✓" : ""}`));
    });
    if (tps.length) card.appendChild(tpRow);

    // Instant manual controls
    const actions = el("div", "pos-actions");
    const beBtn = el("button", "btn btn-secondary btn-xs", "Move BE");
    beBtn.type = "button";
    beBtn.addEventListener("click", () => runPositionAction(p.id, "BE"));

    const halfBtn = el("button", "btn btn-secondary btn-xs", "Close 50%");
    halfBtn.type = "button";
    halfBtn.addEventListener("click", () => runPositionAction(p.id, "CLOSE_PARTIAL", { close_percent: 50 }));

    const closeBtn = el("button", "btn btn-danger-outline btn-xs", "Close 100%");
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => runPositionAction(p.id, "CLOSE_FULL"));

    const editBtn = el("button", "btn btn-ghost btn-xs", "Edit SL/TP");
    editBtn.type = "button";
    editBtn.addEventListener("click", () => openEditPositionModal(p));

    actions.append(beBtn, halfBtn, closeBtn, editBtn);
    card.appendChild(actions);
    return card;
  }

  async function runPositionAction(positionId, action, extra = {}) {
    try {
      const res = await api(`/api/positions/${positionId}/action`, {
        method: "POST",
        body: { action, ...extra },
      });
      toast(
        res.applied ? `Action ${action} applied.` : `Action ${action}: ${res.reason || "failed"}`,
        res.applied ? "success" : "warn"
      );
      await refreshLiveData();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function openEditPositionModal(pos) {
    state.editingPositionId = pos.id;
    $("editPosMeta").textContent = `Ticket #${pos.ticket} · ${pos.canonical_symbol} ${pos.direction} @ ${fmtPrice(pos.open_price, pos.canonical_symbol)}`;
    $("editPosSl").value = pos.stop_loss > 0 ? String(pos.stop_loss) : "";
    const lastTp = Array.isArray(pos.take_profits) && pos.take_profits.length
      ? pos.take_profits[pos.take_profits.length - 1]
      : "";
    $("editPosTp").value = lastTp !== "" ? String(lastTp) : "";
    openModal("editPositionModal");
  }

  async function savePositionEdit() {
    const id = state.editingPositionId;
    if (!id) return;
    const slRaw = $("editPosSl").value.trim();
    const tpRaw = $("editPosTp").value.trim();
    if (slRaw === "" && tpRaw === "") {
      toast("Enter a new SL or TP value.", "warn");
      return;
    }

    const pos = state.positions.find((p) => p.id === id) || null;
    const currentSl = pos ? Number(pos.stop_loss || 0) : null;
    const currentTp = pos && Array.isArray(pos.take_profits) && pos.take_profits.length
      ? Number(pos.take_profits[pos.take_profits.length - 1])
      : null;

    let slVal = null;
    if (slRaw !== "") {
      slVal = Number(slRaw);
      if (!Number.isFinite(slVal) || slVal <= 0) {
        toast("Stop Loss must be greater than 0.", "error");
        return;
      }
    }

    let tpVal = null;
    if (tpRaw !== "") {
      tpVal = Number(tpRaw);
      if (!Number.isFinite(tpVal) || tpVal <= 0) {
        toast("Take Profit must be greater than 0.", "error");
        return;
      }
    }

    const shouldModifySl = slVal !== null && (currentSl === null || Math.abs(slVal - currentSl) > 1e-9);
    const shouldModifyTp = tpVal !== null && (currentTp === null || Math.abs(tpVal - currentTp) > 1e-9);
    if (!shouldModifySl && !shouldModifyTp) {
      toast("No changes to apply.", "info");
      return;
    }

    const btn = $("btnSavePositionEdit");
    btn.disabled = true;
    let appliedCount = 0;
    try {
      if (shouldModifySl) {
        const res = await api(`/api/positions/${id}/action`, {
          method: "POST",
          body: { action: "MODIFY_SL", price: slVal },
        });
        if (!res.applied) throw new Error(`SL modify rejected: ${res.reason}`);
        appliedCount += 1;
      }
      if (shouldModifyTp) {
        const res = await api(`/api/positions/${id}/action`, {
          method: "POST",
          body: { action: "MODIFY_TP", price: tpVal },
        });
        if (!res.applied) throw new Error(`TP modify rejected: ${res.reason}`);
        appliedCount += 1;
      }
      closeModal("editPositionModal");
      toast("Position SL/TP updated.", "success");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
      if (appliedCount > 0) await refreshLiveData();
    }
  }

  function renderWaitingQueue() {
    const tbody = $("waitingQueueBody");
    clearNode(tbody);
    if (!state.waiting.length) {
      const tr = el("tr", "empty-row");
      const td = el("td", "", "No signals waiting for entry retrace.");
      td.colSpan = 8;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    state.waiting.forEach((w) => {
      const sym = w.canonical_symbol || "XAUUSD";
      const tr = el("tr");
      tr.appendChild(el("td", "mono", `#${w.id}`));
      tr.appendChild(el("td", "mono", sym));
      const sideTd = el("td");
      sideTd.appendChild(el("span", `chip ${w.direction === "BUY" ? "chip-emerald" : "chip-crimson"}`, w.direction || "—"));
      tr.appendChild(sideTd);
      tr.appendChild(el("td", "mono", `${fmtPrice(w.entry_low, sym)}–${fmtPrice(w.entry_high, sym)}`));
      tr.appendChild(el("td", "mono", fmtPrice(w.stop_loss, sym)));
      const tps = Array.isArray(w.take_profits) ? w.take_profits.map((t) => fmtPrice(t, sym)).join(", ") : "—";
      tr.appendChild(el("td", "mono", tps));
      const cdTd = el("td", "mono warning-text", fmtCountdown(w.expires_at));
      cdTd.dataset.expiresAt = w.expires_at || "";
      tr.appendChild(cdTd);
      const actTd = el("td");
      const cancelBtn = el("button", "btn btn-danger-outline btn-xs", "Cancel");
      cancelBtn.type = "button";
      cancelBtn.addEventListener("click", () => cancelWaitingSignal(w.id));
      actTd.appendChild(cancelBtn);
      tr.appendChild(actTd);
      tbody.appendChild(tr);
    });
  }

  async function cancelWaitingSignal(signalId) {
    try {
      await api(`/api/waiting/${signalId}/cancel`, { method: "POST" });
      toast(`Cancelled waiting signal #${signalId}.`, "info");
      await refreshLiveData();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderClosedPositions(closedList) {
    const tbody = $("closedPositionsBody");
    clearNode(tbody);
    if (!closedList.length) {
      const tr = el("tr", "empty-row");
      const td = el("td", "", "No closed trades recorded yet.");
      td.colSpan = 8;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    closedList.forEach((p) => {
      const tr = el("tr");
      tr.appendChild(el("td", "mono", `#${p.ticket}`));
      tr.appendChild(el("td", "mono", p.mode));
      tr.appendChild(el("td", "mono", p.canonical_symbol));
      const sTd = el("td");
      sTd.appendChild(el("span", `chip ${p.direction === "BUY" ? "chip-emerald" : "chip-crimson"}`, p.direction));
      tr.appendChild(sTd);
      tr.appendChild(el("td", "mono", Number(p.initial_volume).toFixed(2)));
      tr.appendChild(el("td", "mono", `${fmtPrice(p.open_price, p.canonical_symbol)} -> ${fmtPrice(p.current_price, p.canonical_symbol)}`));
      const pnl = Number(p.realized_pnl || 0);
      tr.appendChild(el("td", `mono ${pnl > 0 ? "positive" : pnl < 0 ? "negative" : ""}`, fmtCurrency(pnl, true)));
      tr.appendChild(el("td", "mono muted", fmtDateTimeShort(p.closed_at)));
      tbody.appendChild(tr);
    });
  }

  // =========================================================================
  // VIEW 4: Journal & Analytics + SVG Equity Curve
  // =========================================================================
  function renderJournalView() {
    const an = state.analytics;
    if (an) {
      $("statTotalSignals").textContent = String(an.total_signals || 0);
      $("statClosedTrades").textContent = String(an.closed_trades || 0);
      $("statWinRate").textContent = `${Number(an.win_rate || 0).toFixed(1)}%`;
      $("statProfitFactor").textContent = formatProfitFactor(an.profit_factor, an.wins);
      const exp = Number(an.expectancy || 0);
      const expEl = $("statExpectancy");
      expEl.textContent = fmtCurrency(exp, true);
      expEl.className = `mono ${exp > 0 ? "positive" : exp < 0 ? "negative" : ""}`;
      const net = Number(an.net_realized_pnl || 0);
      const netEl = $("statNetPnl");
      netEl.textContent = fmtCurrency(net, true);
      netEl.className = `mono ${net > 0 ? "positive" : net < 0 ? "negative" : ""}`;
      $("statMaxDd").textContent = fmtPercent(an.max_drawdown_percent || 0);

      renderByProviderTable(Array.isArray(an.by_provider) ? an.by_provider : []);
    }
    renderEquityCurve();
    renderJournalTable();
  }

  function renderByProviderTable(rows) {
    const tbody = $("byProviderBody");
    clearNode(tbody);
    if (!rows.length) {
      const tr = el("tr", "empty-row");
      const td = el("td", "", "No provider metrics yet.");
      td.colSpan = 5;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    rows.forEach((r) => {
      const tr = el("tr");
      tr.appendChild(el("td", "", r.name || r.provider_id));
      tr.appendChild(el("td", "mono", String(r.signals || 0)));
      tr.appendChild(el("td", "mono", String(r.closed_trades || 0)));
      tr.appendChild(el("td", "mono", `${Number(r.win_rate || 0).toFixed(1)}%`));
      const pnl = Number(r.net_realized_pnl || 0);
      tr.appendChild(el("td", `mono ${pnl > 0 ? "positive" : pnl < 0 ? "negative" : ""}`, fmtCurrency(pnl, true)));
      tbody.appendChild(tr);
    });
  }

  function renderEquityCurve() {
    const svg = $("equityCurveSvg");
    clearNode(svg);
    const W = 760;
    const H = 220;
    const padL = 68;
    const padR = 20;
    const padT = 20;
    const padB = 30;
    const curve = (state.analytics && Array.isArray(state.analytics.equity_curve))
      ? state.analytics.equity_curve
      : [];

    if (!curve.length) {
      const acctEq = state.status && state.status.account ? Number(state.status.account.equity || 0) : 0;
      $("curvePeakChip").textContent = acctEq > 0 ? `PEAK ${fmtCurrency(acctEq)}` : "PEAK —";
      $("curveCurrentChip").textContent = acctEq > 0 ? `NOW ${fmtCurrency(acctEq)}` : "NOW —";
      if (acctEq > 0) {
        const y = H / 2;
        svg.appendChild(svgEl("line", { x1: padL, y1: y, x2: W - padR, y2: y, class: "svg-curve-baseline" }));
        const l = svgEl("text", { x: padL - 8, y: y + 4, "text-anchor": "end", class: "svg-axis-label" });
        l.textContent = fmtCurrency(acctEq);
        svg.appendChild(l);
      }
      const txt = svgEl("text", { x: W / 2, y: acctEq > 0 ? H / 2 + 28 : H / 2, "text-anchor": "middle", class: "svg-empty-text" });
      txt.textContent = "Baseline ready — execute or close trades to plot live equity progression.";
      svg.appendChild(txt);
      return;
    }

    const equities = curve.map((pt) => Number(pt.equity));
    const currentEq = equities[equities.length - 1];
    const peakEq = Math.max(...curve.map((pt) => Math.max(Number(pt.peak_equity || 0), Number(pt.equity || 0))));
    $("curvePeakChip").textContent = `PEAK ${fmtCurrency(peakEq)}`;
    $("curveCurrentChip").textContent = `NOW ${fmtCurrency(currentEq)}`;

    let minY = Math.min(...equities);
    let maxY = Math.max(...equities);
    const range = maxY - minY;
    const margin = range > 0 ? range * 0.16 : Math.max(100, currentEq * 0.01);
    minY -= margin;
    maxY += margin;

    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const toY = (v) => padT + plotH - ((v - minY) / (maxY - minY)) * plotH;

    // Gradient definition
    const defs = svgEl("defs");
    const grad = svgEl("linearGradient", { id: "equityAreaGrad", x1: "0", y1: "0", x2: "0", y2: "1" });
    grad.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#e5aa2f", "stop-opacity": "0.32" }));
    grad.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#e5aa2f", "stop-opacity": "0.02" }));
    defs.appendChild(grad);
    svg.appendChild(defs);

    // Gridlines
    for (let i = 0; i <= 3; i += 1) {
      const val = minY + ((maxY - minY) * i) / 3;
      const y = toY(val);
      svg.appendChild(svgEl("line", { x1: padL, y1: y, x2: W - padR, y2: y, class: "svg-grid-line" }));
      const lbl = svgEl("text", { x: padL - 8, y: y + 3.5, "text-anchor": "end", class: "svg-axis-label" });
      lbl.textContent = `$${Math.round(val).toLocaleString("en-US")}`;
      svg.appendChild(lbl);
    }

    if (curve.length === 1) {
      const y = toY(currentEq);
      svg.appendChild(svgEl("line", { x1: padL, y1: y, x2: W - padR, y2: y, class: "svg-curve-baseline" }));
      svg.appendChild(svgEl("circle", { cx: W - padR - 4, cy: y, r: 4.5, class: "svg-curve-dot" }));
      const t = svgEl("text", { x: W / 2, y: y + 26, "text-anchor": "middle", class: "svg-empty-text" });
      t.textContent = "1 snapshot recorded — additional snapshots draw the full curve.";
      svg.appendChild(t);
      return;
    }

    const coords = curve.map((pt, idx) => ({
      x: padL + (idx / (curve.length - 1)) * plotW,
      y: toY(Number(pt.equity)),
      pt,
    }));

    const lineD = coords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`).join(" ");
    const areaD = `${lineD} L ${coords[coords.length - 1].x.toFixed(1)} ${(padT + plotH).toFixed(1)} L ${coords[0].x.toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;

    svg.appendChild(svgEl("path", { d: areaD, class: "svg-curve-area" }));
    svg.appendChild(svgEl("path", { d: lineD, class: "svg-curve-line" }));

    const last = coords[coords.length - 1];
    svg.appendChild(svgEl("circle", { cx: last.x, cy: last.y, r: 4, class: "svg-curve-dot" }));

    const startLbl = svgEl("text", { x: padL, y: H - 8, class: "svg-axis-label" });
    startLbl.textContent = fmtDateTimeShort(curve[0].recorded_at);
    svg.appendChild(startLbl);

    const endLbl = svgEl("text", { x: W - padR, y: H - 8, "text-anchor": "end", class: "svg-axis-label" });
    endLbl.textContent = fmtDateTimeShort(curve[curve.length - 1].recorded_at);
    svg.appendChild(endLbl);
  }

  function renderJournalTable() {
    const tbody = $("journalTableBody");
    clearNode(tbody);
    if (!state.signals.length) {
      const tr = el("tr", "empty-row");
      const td = el("td", "", "No signals match this filter yet.");
      td.colSpan = 9;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    state.signals.forEach((s) => {
      const tr = el("tr", "ledger-row");
      tr.appendChild(el("td", "mono muted", fmtDateTimeShort(s.received_at)));
      tr.appendChild(el("td", "", s.provider_id));
      tr.appendChild(el("td", "mono", s.canonical_symbol || "—"));
      tr.appendChild(el("td", "mono", s.direction || "—"));

      const decTd = el("td");
      decTd.appendChild(el("span", actionChipClass(s.action || s.status), s.action || s.status));
      tr.appendChild(decTd);

      tr.appendChild(el("td", "mono muted", s.reason || "—"));
      tr.appendChild(el("td", "mono", s.effective_rr !== null && s.effective_rr !== undefined ? Number(s.effective_rr).toFixed(2) : "—"));
      tr.appendChild(el("td", "mono", s.calculated_volume !== null && s.calculated_volume !== undefined ? Number(s.calculated_volume).toFixed(2) : "—"));
      tr.appendChild(el("td", "mono", s.status));

      tr.addEventListener("click", () => {
        if (state.expandedSignalIds.has(s.id)) {
          state.expandedSignalIds.delete(s.id);
        } else {
          state.expandedSignalIds.add(s.id);
        }
        renderJournalTable();
      });
      tbody.appendChild(tr);

      if (state.expandedSignalIds.has(s.id)) {
        const dtr = el("tr", "ledger-detail-row");
        const dtd = el("td");
        dtd.colSpan = 9;
        const grid = el("div", "detail-grid");

        const rawBox = el("div");
        rawBox.appendChild(el("span", "eyebrow", "Raw Telegram Message"));
        rawBox.appendChild(el("pre", "raw-pre", s.raw_text || ""));

        const meta = el("div", "detail-meta");
        const addMeta = (label, val) => {
          const line = el("div");
          line.appendChild(el("strong", "", `${label}: `));
          line.appendChild(el("span", "mono", val));
          meta.appendChild(line);
        };
        addMeta("Fingerprint", s.fingerprint || "—");
        addMeta("Broker Symbol", s.broker_symbol || "—");
        addMeta("Confidence", `${Math.round(Number(s.parser_confidence || 0) * 100)}%`);
        addMeta("Rejection Reasons", (s.rejection_reasons || []).join(", ") || "None");
        addMeta("Decision Notes", (s.notes || []).join(" | ") || "None");
        if (s.expires_at) addMeta("Expires At", fmtDateTimeShort(s.expires_at));

        grid.append(rawBox, meta);
        dtd.appendChild(grid);
        dtr.appendChild(dtd);
        tbody.appendChild(dtr);
      }
    });
  }

  async function exportSignalsCsv() {
    try {
      const resp = await fetch("/api/signals/export.csv", { credentials: "same-origin" });
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "mtc-signals.csv";
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast("Exported signals CSV.", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // =========================================================================
  // VIEW 5: Channels & Symbols
  // =========================================================================
  function renderChannelsView() {
    renderProvidersList();
    $("globalSuffixInput").value = state.brokerSuffix || "";
    renderSymbolsTable();
  }

  function renderProvidersList() {
    const container = $("providersList");
    clearNode(container);
    if (!state.providers.length) {
      container.appendChild(el("div", "empty-inline", "No providers configured yet."));
      return;
    }
    state.providers.forEach((p) => {
      const card = el("article", "provider-card");

      const head = el("div", "provider-head");
      const titleBox = el("div");
      titleBox.appendChild(el("strong", "", p.name));
      titleBox.appendChild(el("small", "mono", `${p.id}${p.chat_ref ? ` · ${p.chat_ref}` : ""}`));
      head.appendChild(titleBox);

      const enLabel = el("label", "toggle-chip");
      const enCheck = document.createElement("input");
      enCheck.type = "checkbox";
      enCheck.checked = Boolean(p.enabled);
      enLabel.append(enCheck, el("span", "", p.enabled ? "ON" : "OFF"));
      enCheck.addEventListener("change", () => {
        updateProvider(p.id, { enabled: enCheck.checked });
      });
      head.appendChild(enLabel);
      card.appendChild(head);

      const sliderRow = el("div", "provider-slider-row");
      sliderRow.appendChild(el("span", "muted", "Risk mult:"));
      const range = document.createElement("input");
      range.type = "range";
      range.min = "0.25";
      range.max = "2.00";
      range.step = "0.05";
      range.value = String(Number(p.risk_multiplier || 1).toFixed(2));
      const out = el("strong", "mono", `${Number(p.risk_multiplier || 1).toFixed(2)}x`);
      range.addEventListener("input", () => {
        out.textContent = `${Number(range.value).toFixed(2)}x`;
      });
      sliderRow.append(range, out);
      card.appendChild(sliderRow);

      const symLine = el(
        "div",
        "muted mono",
        `Symbols: ${(p.allowed_symbols || []).length ? p.allowed_symbols.join(", ") : "ALL ALLOWED"}`
      );
      card.appendChild(symLine);

      const actions = el("div", "provider-actions");
      const saveBtn = el("button", "btn btn-secondary btn-xs", "Save Multiplier");
      saveBtn.type = "button";
      saveBtn.addEventListener("click", () => {
        updateProvider(p.id, { risk_multiplier: Number(range.value), enabled: enCheck.checked });
      });
      actions.appendChild(saveBtn);

      if (p.id !== "gold-desk") {
        const armed = state.pendingDeleteProviderId === p.id;
        const delBtn = el("button", "btn btn-danger-outline btn-xs", armed ? "Confirm Delete" : "Delete");
        delBtn.type = "button";
        delBtn.addEventListener("click", () => deleteProvider(p.id));
        actions.appendChild(delBtn);
      }
      card.appendChild(actions);
      container.appendChild(card);
    });
  }

  async function updateProvider(providerId, patch) {
    try {
      await api(`/api/providers/${encodeURIComponent(providerId)}`, {
        method: "PATCH",
        body: patch,
      });
      await refreshProviders();
      populateProviderSelects();
      renderProvidersList();
      toast(`Updated provider ${providerId}.`, "success");
    } catch (err) {
      renderProvidersList();
      toast(err.message, "error");
    }
  }

  async function deleteProvider(providerId) {
    if (state.pendingDeleteProviderId !== providerId) {
      state.pendingDeleteProviderId = providerId;
      if (state.pendingDeleteTimer) window.clearTimeout(state.pendingDeleteTimer);
      state.pendingDeleteTimer = window.setTimeout(() => {
        state.pendingDeleteProviderId = null;
        renderProvidersList();
      }, 4000);
      renderProvidersList();
      toast("Click Confirm Delete within 4s to remove provider.", "warn");
      return;
    }
    state.pendingDeleteProviderId = null;
    try {
      await api(`/api/providers/${encodeURIComponent(providerId)}`, { method: "DELETE" });
      await refreshProviders();
      populateProviderSelects();
      renderProvidersList();
      toast(`Deleted provider ${providerId}.`, "info");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function createProvider(event) {
    event.preventDefault();
    const name = $("newProviderName").value.trim();
    if (!name) return;
    const chatRef = $("newProviderChatRef").value.trim();
    const mult = Number($("newProviderMult").value) || 1.0;
    const symsRaw = $("newProviderSymbols").value.trim();
    const allowed = symsRaw ? symsRaw.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean) : [];
    try {
      await api("/api/providers", {
        method: "POST",
        body: { name, chat_ref: chatRef, risk_multiplier: mult, allowed_symbols: allowed, enabled: true },
      });
      $("addProviderForm").reset();
      $("newProviderMult").value = "1.00";
      await refreshProviders();
      populateProviderSelects();
      renderProvidersList();
      toast(`Added provider ${name}.`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderSymbolsTable() {
    const tbody = $("symbolsTableBody");
    clearNode(tbody);
    const filter = state.symbolClassFilter;
    const list = state.symbols.filter((s) => !filter || String(s.asset_class).toLowerCase() === filter);

    list.forEach((s) => {
      const tr = el("tr");

      const enTd = el("td");
      const enCheck = document.createElement("input");
      enCheck.type = "checkbox";
      enCheck.checked = Boolean(s.enabled);
      enTd.appendChild(enCheck);
      tr.appendChild(enTd);

      tr.appendChild(el("td", "mono", s.canonical_symbol));
      const classTd = el("td");
      classTd.appendChild(el("span", "chip chip-neutral", s.asset_class));
      tr.appendChild(classTd);

      const brokerIn = document.createElement("input");
      brokerIn.type = "text";
      brokerIn.className = "mono cell-input cell-input-wide";
      brokerIn.value = s.broker_symbol || s.canonical_symbol;
      const brokerTd = el("td");
      brokerTd.appendChild(brokerIn);
      tr.appendChild(brokerTd);

      const spreadIn = document.createElement("input");
      spreadIn.type = "number";
      spreadIn.step = "any";
      spreadIn.className = "mono cell-input";
      spreadIn.value = String(s.max_spread);
      const spreadTd = el("td");
      spreadTd.appendChild(spreadIn);
      tr.appendChild(spreadTd);

      const tolIn = document.createElement("input");
      tolIn.type = "number";
      tolIn.step = "any";
      tolIn.className = "mono cell-input";
      tolIn.value = String(s.entry_tolerance);
      const tolTd = el("td");
      tolTd.appendChild(tolIn);
      tr.appendChild(tolTd);

      const waitIn = document.createElement("input");
      waitIn.type = "number";
      waitIn.step = "any";
      waitIn.className = "mono cell-input";
      waitIn.value = String(s.max_wait_deviation);
      const waitTd = el("td");
      waitTd.appendChild(waitIn);
      tr.appendChild(waitTd);

      const actTd = el("td");
      const saveBtn = el("button", "btn btn-secondary btn-xs", "Save");
      saveBtn.type = "button";
      saveBtn.addEventListener("click", async () => {
        try {
          await api(`/api/symbols/${encodeURIComponent(s.canonical_symbol)}`, {
            method: "PUT",
            body: {
              enabled: enCheck.checked,
              broker_symbol: brokerIn.value.trim() || s.canonical_symbol,
              max_spread: Number(spreadIn.value),
              entry_tolerance: Number(tolIn.value),
              max_wait_deviation: Number(waitIn.value),
            },
          });
          await refreshSymbols();
          populateSymbolSelects();
          toast(`Saved ${s.canonical_symbol} mapping.`, "success");
        } catch (err) {
          toast(err.message, "error");
        }
      });
      actTd.appendChild(saveBtn);
      tr.appendChild(actTd);

      tbody.appendChild(tr);
    });
  }

  async function applyGlobalSuffix() {
    const suffix = $("globalSuffixInput").value.trim();
    try {
      const res = await api("/api/symbols/suffix", {
        method: "POST",
        body: { suffix },
      });
      state.brokerSuffix = res.broker_suffix || "";
      state.symbols = Array.isArray(res.symbols) ? res.symbols : state.symbols;
      populateSymbolSelects();
      renderSymbolsTable();
      toast(suffix ? `Applied suffix "${suffix}" to non-overridden symbols.` : "Cleared global broker suffix.", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // =========================================================================
  // VIEW 6: Settings, Execution Modes, Kill-Switch, PIN Auth
  // =========================================================================
  function populateSettingsForm() {
    const cfg = state.settings;
    if (!cfg) return;
    const r = cfg.risk_rules || {};
    const t = cfg.trade_rules || {};
    const p = cfg.position_rules || {};
    const ses = cfg.session_rules || {};

    $("cfgRiskPerTrade").value = String(r.risk_per_trade_percent ?? 0.5);
    $("cfgMaxRisk").value = String(r.max_risk_per_trade_percent ?? 2.0);
    $("cfgDailyLoss").value = String(r.daily_loss_limit_percent ?? 3.0);
    $("cfgOverallDd").value = String(r.max_overall_drawdown_percent ?? 8.0);
    $("cfgMaxOpenRisk").value = String(r.max_open_risk_percent ?? 2.0);
    $("cfgMaxPositions").value = String(r.max_positions ?? 4);
    $("cfgIncludeFloating").checked = Boolean(r.include_floating_in_daily_dd);

    $("cfgMinRr").value = String(t.min_executable_rr ?? 1.2);
    $("cfgExpirationMin").value = String(t.signal_expiration_minutes ?? 120);
    $("cfgMinConfidence").value = String(t.min_parser_confidence ?? 0.95);
    $("cfgEnterBetter").checked = Boolean(t.enter_better_price);

    $("cfgMultiTpMode").value = p.multi_tp_mode || "SINGLE_PARTIAL";
    $("cfgTpPercentages").value = Array.isArray(p.tp_close_percentages) ? p.tp_close_percentages.join(", ") : "40, 30, 30";
    $("cfgBeAfterTp").value = String(p.breakeven_after_tp_index ?? 0);
    $("cfgBeOffset").value = String(p.breakeven_offset_price ?? 0);
    $("cfgAllowRemoveSl").checked = Boolean(p.allow_remove_sl);
    $("cfgPersistLive").checked = Boolean(cfg.persist_live_mode);

    $("cfgSessionEnabled").checked = Boolean(ses.enabled);
    $("cfgSessionAsian").checked = Boolean(ses.allow_asian);
    $("cfgSessionLondon").checked = Boolean(ses.allow_london);
    $("cfgSessionNewYork").checked = Boolean(ses.allow_new_york);
    $("cfgSessionStart").value = ses.custom_start_utc || "";
    $("cfgSessionEnd").value = ses.custom_end_utc || "";
  }

  async function saveSettings(event) {
    event.preventDefault();
    const tpPcts = $("cfgTpPercentages")
      .value.split(",")
      .map((x) => Number(x.trim()))
      .filter((x) => Number.isFinite(x) && x > 0);
    if (!tpPcts.length) {
      toast("Enter valid positive TP close percentages (e.g. 40, 30, 30).", "warn");
      return;
    }

    const payload = {
      persist_live_mode: $("cfgPersistLive").checked,
      risk_rules: {
        risk_per_trade_percent: Number($("cfgRiskPerTrade").value),
        max_risk_per_trade_percent: Number($("cfgMaxRisk").value),
        daily_loss_limit_percent: Number($("cfgDailyLoss").value),
        max_overall_drawdown_percent: Number($("cfgOverallDd").value),
        max_open_risk_percent: Number($("cfgMaxOpenRisk").value),
        max_positions: Number($("cfgMaxPositions").value),
        include_floating_in_daily_dd: $("cfgIncludeFloating").checked,
      },
      trade_rules: {
        min_executable_rr: Number($("cfgMinRr").value),
        signal_expiration_minutes: Number($("cfgExpirationMin").value),
        min_parser_confidence: Number($("cfgMinConfidence").value),
        enter_better_price: $("cfgEnterBetter").checked,
      },
      position_rules: {
        multi_tp_mode: $("cfgMultiTpMode").value,
        tp_close_percentages: tpPcts,
        breakeven_after_tp_index: Number($("cfgBeAfterTp").value),
        breakeven_offset_price: Number($("cfgBeOffset").value || 0),
        allow_remove_sl: $("cfgAllowRemoveSl").checked,
      },
      session_rules: {
        enabled: $("cfgSessionEnabled").checked,
        allow_asian: $("cfgSessionAsian").checked,
        allow_london: $("cfgSessionLondon").checked,
        allow_new_york: $("cfgSessionNewYork").checked,
        custom_start_utc: $("cfgSessionStart").value.trim() || null,
        custom_end_utc: $("cfgSessionEnd").value.trim() || null,
      },
    };

    $("btnSaveSettings").disabled = true;
    try {
      state.settings = await api("/api/settings", { method: "PUT", body: payload });
      $("settingsSavedNote").textContent = `Saved at ${fmtTimeShort(new Date().toISOString())}`;
      await refreshStatus();
      renderStatusAndOverview();
      toast("Configuration persisted to SQLite.", "success");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      $("btnSaveSettings").disabled = false;
    }
  }

  async function requestModeSwitch(targetMode) {
    if (targetMode === "LIVE") {
      $("liveConfirmInput").value = "";
      $("btnConfirmLiveMode").disabled = true;
      openModal("liveModeModal");
      window.setTimeout(() => $("liveConfirmInput").focus(), 40);
      return;
    }
    try {
      await api("/api/hub/mode", { method: "POST", body: { mode: targetMode } });
      await refreshLiveData();
      toast(`Switched execution mode to ${targetMode}.`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function confirmLiveMode() {
    const phrase = $("liveConfirmInput").value;
    if (phrase !== "ENABLE LIVE") return;
    $("btnConfirmLiveMode").disabled = true;
    try {
      await api("/api/hub/mode", {
        method: "POST",
        body: { mode: "LIVE", confirm_phrase: phrase },
      });
      closeModal("liveModeModal");
      await refreshLiveData();
      toast("LIVE execution mode armed.", "warn");
    } catch (err) {
      toast(err.message, "error");
      $("btnConfirmLiveMode").disabled = false;
    }
  }

  function openKillSwitchDialog() {
    const tripped = Boolean(state.status && state.status.kill_switch_active);
    if (tripped) {
      $("ksModalTitle").textContent = "Reset Emergency Kill-Switch";
      $("ksModalDesc").textContent = "Re-enable order execution across channels. Verify drawdown and open risk first.";
      $("ksTripFields").hidden = true;
      $("btnConfirmKillSwitch").textContent = "Reset Kill-Switch";
      $("btnConfirmKillSwitch").className = "btn btn-primary";
    } else {
      $("ksModalTitle").textContent = "Emergency Kill-Switch";
      $("ksModalDesc").textContent = "Halts all new order executions immediately across every channel.";
      $("ksTripFields").hidden = false;
      $("ksCloseAll").checked = false;
      $("ksCancelWaiting").checked = false;
      $("btnConfirmKillSwitch").textContent = "Trip Kill-Switch";
      $("btnConfirmKillSwitch").className = "btn btn-kill is-tripped";
    }
    openModal("killSwitchModal");
  }

  async function confirmKillSwitch() {
    const tripped = Boolean(state.status && state.status.kill_switch_active);
    $("btnConfirmKillSwitch").disabled = true;
    try {
      if (tripped) {
        await api("/api/hub/kill-switch", { method: "POST", body: { active: false } });
        toast("Kill-switch reset — execution re-enabled.", "success");
      } else {
        await api("/api/hub/kill-switch", {
          method: "POST",
          body: {
            active: true,
            reason: $("ksReasonInput").value.trim() || "Manual emergency kill-switch",
            close_all_positions: $("ksCloseAll").checked,
            cancel_all_waiting: $("ksCancelWaiting").checked,
          },
        });
        toast("EMERGENCY KILL-SWITCH TRIPPED.", "error");
      }
      closeModal("killSwitchModal");
      await refreshLiveData();
    } catch (err) {
      toast(err.message, "error");
    } finally {
      $("btnConfirmKillSwitch").disabled = false;
    }
  }

  async function submitPinUpdate() {
    const pin = $("newPinInput").value.trim();
    if (pin.length < 4) {
      toast("PIN must be at least 4 characters.", "warn");
      return;
    }
    try {
      await api("/api/auth/pin", { method: "POST", body: { pin } });
      $("newPinInput").value = "";
      await refreshStatus();
      renderStatusAndOverview();
      toast("Dashboard PIN enabled/updated.", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function disablePin() {
    try {
      await api("/api/auth/pin", { method: "POST", body: { enabled: false } });
      await refreshStatus();
      renderStatusAndOverview();
      toast("Dashboard PIN disabled.", "info");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function lockTerminal() {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch {
      // Force local lock state even if request errors
    }
    handleUnauthorized();
  }

  async function unlockTerminal(event) {
    event.preventDefault();
    const pin = $("pinUnlockInput").value.trim();
    if (!pin) return;
    $("btnUnlockSubmit").disabled = true;
    $("pinUnlockError").hidden = true;
    try {
      await api("/api/auth/login", { method: "POST", body: { pin } });
      $("pinUnlockInput").value = "";
      $("pinOverlay").hidden = true;
      state.locked = false;
      await loadAllData();
      state.initialized = true;
      switchView(state.view, { skipFetch: true });
      startSSE();
      toast("Terminal unlocked.", "success");
    } catch (err) {
      $("pinUnlockError").textContent = err.message || "Invalid PIN";
      $("pinUnlockError").hidden = false;
    } finally {
      $("btnUnlockSubmit").disabled = false;
    }
  }

  async function resetPaperAccount() {
    const balance = Number($("resetPaperBalance").value);
    if (!Number.isFinite(balance) || balance <= 0) {
      toast("Enter a positive starting balance.", "warn");
      return;
    }
    const clearHistory = $("resetPaperClearDedupe").checked;
    try {
      await api("/api/settings/reset-paper", {
        method: "POST",
        body: { balance, clear_history: clearHistory },
      });
      await refreshLiveData();
      toast(`Paper account reset to ${fmtCurrency(balance)}.`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // =========================================================================
  // Event Wiring & Bootstrap
  // =========================================================================
  function bindEvents() {
    document.querySelectorAll(".nav-item[data-view]").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });
    document.querySelectorAll("[data-jump-view]").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.jumpView));
    });

    // Kill-switch & Lock
    $("killSwitchButton").addEventListener("click", openKillSwitchDialog);
    $("bannerResetKillBtn").addEventListener("click", openKillSwitchDialog);
    $("btnConfirmKillSwitch").addEventListener("click", confirmKillSwitch);
    $("lockButton").addEventListener("click", lockTerminal);

    // Modals close & Escape
    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
    });
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.hidden = true;
      });
    });
    window.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        ["killSwitchModal", "liveModeModal", "editPositionModal"].forEach(closeModal);
      }
    });

    // Signal Lab
    document.querySelectorAll("[data-preset]").forEach((btn) => {
      btn.addEventListener("click", () => applyPreset(btn.dataset.preset));
    });
    $("labSymbol").addEventListener("change", () => {
      const sym = $("labSymbol").value;
      const sample = SYMBOL_SAMPLE_QUOTES[sym];
      if (sample) {
        const d = symbolDigits(sym);
        $("labBid").value = sample.bid.toFixed(d);
        $("labAsk").value = sample.ask.toFixed(d);
      }
      updateSpreadReadout();
    });
    $("labBid").addEventListener("input", updateSpreadReadout);
    $("labAsk").addEventListener("input", updateSpreadReadout);
    $("btnAnalyzeOnly").addEventListener("click", () => runAnalyze(false));
    $("btnAnalyzeExecute").addEventListener("click", () => runAnalyze(true));

    // Positions & Tick Simulator
    $("btnPushTick").addEventListener("click", pushSimulatedTick);
    $("simSymbol").addEventListener("change", () => {
      const sym = $("simSymbol").value;
      const sample = SYMBOL_SAMPLE_QUOTES[sym];
      if (sample) {
        const d = symbolDigits(sym);
        $("simBid").value = sample.bid.toFixed(d);
        $("simAsk").value = sample.ask.toFixed(d);
      }
    });
    document.querySelectorAll("[data-nudge]").forEach((btn) => {
      btn.addEventListener("click", () => nudgeSimPrice(btn.dataset.nudge));
    });
    $("btnJumpTp1").addEventListener("click", () => jumpSimToTarget("tp1"));
    $("btnJumpSl").addEventListener("click", () => jumpSimToTarget("sl"));
    $("btnSavePositionEdit").addEventListener("click", savePositionEdit);

    // Journal
    document.querySelectorAll("#journalFilterPills [data-action-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#journalFilterPills .pill-btn").forEach((b) => b.classList.remove("is-active"));
        btn.classList.add("is-active");
        state.journalFilter.action = btn.dataset.actionFilter || "";
        refreshSignals().catch(() => {});
      });
    });
    $("journalProviderFilter").addEventListener("change", () => {
      state.journalFilter.provider_id = $("journalProviderFilter").value;
      refreshSignals().catch(() => {});
    });
    $("btnExportCsv").addEventListener("click", exportSignalsCsv);

    // Channels & Symbols
    $("addProviderForm").addEventListener("submit", createProvider);
    $("btnApplySuffix").addEventListener("click", applyGlobalSuffix);
    document.querySelectorAll("#symbolClassFilters [data-asset-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#symbolClassFilters .pill-btn").forEach((b) => b.classList.remove("is-active"));
        btn.classList.add("is-active");
        state.symbolClassFilter = btn.dataset.assetFilter || "";
        renderSymbolsTable();
      });
    });

    // Settings & Auth
    $("settingsForm").addEventListener("submit", saveSettings);
    document.querySelectorAll("[data-mode-select]").forEach((btn) => {
      btn.addEventListener("click", () => requestModeSwitch(btn.dataset.modeSelect));
    });
    $("liveConfirmInput").addEventListener("input", () => {
      $("btnConfirmLiveMode").disabled = $("liveConfirmInput").value !== "ENABLE LIVE";
    });
    $("btnConfirmLiveMode").addEventListener("click", confirmLiveMode);
    $("btnSetPin").addEventListener("click", submitPinUpdate);
    $("btnDisablePin").addEventListener("click", disablePin);
    $("btnResetPaper").addEventListener("click", resetPaperAccount);
    $("pinUnlockForm").addEventListener("submit", unlockTerminal);

    // PWA Install Prompt
    window.addEventListener("beforeinstallprompt", (ev) => {
      ev.preventDefault();
      state.deferredInstallPrompt = ev;
      $("installButton").hidden = false;
    });
    $("installButton").addEventListener("click", async () => {
      if (!state.deferredInstallPrompt) return;
      state.deferredInstallPrompt.prompt();
      await state.deferredInstallPrompt.userChoice;
      state.deferredInstallPrompt = null;
      $("installButton").hidden = true;
    });
  }

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/service-worker.js").catch(() => {});
    }
  }

  async function init() {
    bindEvents();
    registerServiceWorker();

    const hashView = window.location.hash.replace("#", "").trim();
    const initialView = VIEW_META[hashView] ? hashView : "overview";

    // Live countdown ticker for Waiting-Entry queue
    state.countdownTimer = window.setInterval(() => {
      document.querySelectorAll("[data-expires-at]").forEach((cell) => {
        if (cell.dataset.expiresAt) cell.textContent = fmtCountdown(cell.dataset.expiresAt);
      });
    }, 1000);

    try {
      const authStatus = await api("/api/auth/status");
      if (authStatus.pin_enabled && !authStatus.authenticated) {
        switchView(initialView, { skipFetch: true });
        handleUnauthorized();
        return;
      }
      state.locked = false;
      await loadAllData();
      state.initialized = true;
      switchView(initialView, { skipFetch: true });
      startSSE();
    } catch (err) {
      setSseIndicator("reconnecting", "OFFLINE");
      toast(`Failed to connect to hub: ${err.message}`, "error");
    }
  }

  init();
})();
