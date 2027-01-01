"use strict";

const state = {
  info: null,
  cassettes: [],
  activeCassettePath: null,
  activeCassetteData: null,
  selectedEntryIdx: 0,
  tamperBase: null,
  tamperCurrent: null,
  tamperDiagnostics: [],
  simMode: "record",
  simCassette: null,
  simCalls: [],
};

const REDACT_PRESETS = {
  llm: {
    extraKeys: "",
    payload: {
      args: ["Summarize refund rules"],
      kwargs: {
        api_key: "sk-proj-1234567890abcdefghijklmnop",
        authorization: "Bearer eyJhbGciOiJIUzI1NiJ9.exampletoken12345",
        headers: {
          "x-api-key": "secret-header-value",
          "content-type": "application/json",
        },
        model: "example-model",
      },
    },
  },
  cloud: {
    extraKeys: "",
    payload: {
      args: [],
      kwargs: {
        aws_key: "AKIAIOSFODNN7EXAMPLE",
        github: "token ghp_1234567890abcdefghij123456",
        db_url: "postgres://admin:superSecretPass@db.internal:5432/app",
        region: "ap-south-1",
      },
    },
  },
  error: {
    extraKeys: "",
    payload: {
      type: "HTTPError",
      message: "401 Unauthorized for Authorization: Bearer abcd1234efgh5678ijkl9012 (key sk-live-9876543210fedcba1234)",
    },
  },
  custom: {
    extraKeys: "prompt, customer_email",
    payload: {
      args: [],
      kwargs: {
        prompt: "Internal system instructions containing PII",
        customer_email: "alice@example.com",
        order_id: "ORD-1042",
      },
    },
  },
};

const MODE_HINTS = {
  record: "In record mode, every call executes live and writes a fresh sealed cassette.",
  replay: "In replay mode, no live call runs. Any argument, tool, or length change raises an exception.",
  auto: "In auto mode, existing calls replay from the cassette and any extra calls run live and append.",
  off: "In off mode, calls run straight through without touching the cassette.",
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function shortHash(hash) {
  if (!hash) return "(missing)";
  if (hash === "0".repeat(64)) return "GENESIS (0000…)";
  return `${hash.slice(0, 10)}…${hash.slice(-6)}`;
}

let toastTimer = null;
function showToast(msg, isError = false) {
  const toast = document.getElementById("global-toast");
  toast.textContent = msg;
  toast.classList.toggle("err", isError);
  toast.classList.remove("hidden");
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.add("hidden"), 2800);
}

async function apiGet(url) {
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

async function apiPost(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function switchTab(tabId) {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabId);
  });
  document.querySelectorAll(".panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabId}`);
  });
}

function initNavigation() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-goto]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.goto));
  });
  document.querySelectorAll(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = document.getElementById(btn.dataset.copy);
      if (!target) return;
      try {
        await navigator.clipboard.writeText(target.textContent);
        showToast("Copied to clipboard");
      } catch {
        showToast("Clipboard unavailable in this context", true);
      }
    });
  });

  const toggle = document.getElementById("theme-toggle");
  const saved = localStorage.getItem("understudy-theme");
  if (saved === "light" || saved === "dark") {
    document.documentElement.setAttribute("data-theme", saved);
    toggle.textContent = saved === "dark" ? "Light mode" : "Dark mode";
  }
  toggle.addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme") || "dark";
    const next = current === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("understudy-theme", next);
    toggle.textContent = next === "dark" ? "Light mode" : "Dark mode";
  });
}

function renderOverviewInfo() {
  if (!state.info) return;
  document.getElementById("version-badge").textContent = `v${state.info.version} · 0 runtime deps`;
  document.getElementById("workspace-name").textContent = state.info.workspace;
  document.getElementById("stat-keys").textContent = String(state.info.default_secret_keys.length);
  document.getElementById("stat-patterns").textContent = String(state.info.default_secret_patterns.length);

  const keysWrap = document.getElementById("secret-keys-list");
  keysWrap.replaceChildren();
  state.info.default_secret_keys.forEach((key) => {
    keysWrap.appendChild(el("span", "chip", key));
  });

  const patWrap = document.getElementById("secret-patterns-list");
  patWrap.replaceChildren();
  state.info.default_secret_patterns.forEach((pat) => {
    patWrap.appendChild(el("div", "pattern-item", pat));
  });
}

async function loadCassettes() {
  try {
    const data = await apiGet("/api/cassettes");
    state.cassettes = data.cassettes || [];
    document.getElementById("stat-cassettes").textContent = String(state.cassettes.length);
    renderCassetteList();
    populateTamperSelector();
    if (state.cassettes.length > 0 && !state.activeCassettePath) {
      const firstValid = state.cassettes.find((c) => c.valid_format);
      if (firstValid) await openCassette(firstValid.path);
    }
  } catch (err) {
    showToast(`Failed to scan cassettes: ${err.message}`, true);
  }
}

function renderCassetteList() {
  const wrap = document.getElementById("cassette-list");
  wrap.replaceChildren();
  if (state.cassettes.length === 0) {
    wrap.appendChild(el("div", "empty-state", "No understudy/cassette/v1 JSON files found in this directory."));
    return;
  }
  state.cassettes.forEach((item) => {
    const btn = el("button", `cassette-item${item.path === state.activeCassettePath ? " active" : ""}`);
    btn.type = "button";
    const top = el("div", "cassette-item-top");
    top.appendChild(el("strong", "", item.name));
    const badge = el(
      "span",
      `pill ${item.verified ? "pill-ok" : "pill-err"}`,
      item.verified ? "intact" : "broken"
    );
    top.appendChild(badge);
    btn.appendChild(top);
    btn.appendChild(el("div", "cassette-item-path", item.path));
    btn.appendChild(el("div", "muted small", `${item.calls} calls · ${item.failed} failures`));
    btn.addEventListener("click", () => openCassette(item.path));
    wrap.appendChild(btn);
  });
}

async function openCassette(relPath) {
  try {
    const data = await apiGet(`/api/cassette?path=${encodeURIComponent(relPath)}`);
    state.activeCassettePath = data.path;
    state.activeCassetteData = data;
    state.selectedEntryIdx = 0;
    renderCassetteList();
    renderExplorerDetail();
  } catch (err) {
    showToast(`Could not load cassette: ${err.message}`, true);
  }
}

function renderExplorerDetail() {
  const data = state.activeCassetteData;
  const empty = document.getElementById("explorer-empty");
  const content = document.getElementById("explorer-content");
  if (!data) {
    empty.classList.remove("hidden");
    content.classList.add("hidden");
    return;
  }
  empty.classList.add("hidden");
  content.classList.remove("hidden");

  const { cassette, verification, diagnostics } = data;
  document.getElementById("exp-title").textContent = data.path;
  document.getElementById("exp-created").textContent = `created ${cassette.created_at || "—"} · ${cassette.schema}`;
  const badge = document.getElementById("exp-verify-badge");
  badge.className = `pill ${verification.ok ? "pill-ok" : "pill-err"}`;
  badge.textContent = verification.ok ? "chain intact" : `broken @ ${verification.broken_at}`;

  const failed = cassette.entries.filter((e) => !e.ok).length;
  const duration = cassette.entries.reduce((acc, e) => acc + (e.duration_ms || 0), 0);
  document.getElementById("exp-calls").textContent = String(cassette.entries.length);
  document.getElementById("exp-failed").textContent = String(failed);
  document.getElementById("exp-duration").textContent = `${duration.toFixed(3)} ms`;
  document.getElementById("exp-tail").textContent = cassette.tail_hash || "(missing)";

  const chainWrap = document.getElementById("exp-chain");
  chainWrap.replaceChildren();

  const genesis = el("div", "chain-node genesis");
  genesis.appendChild(el("div", "chain-node-head", "ORIGIN"));
  genesis.appendChild(el("div", "chain-node-tool", "GENESIS"));
  genesis.appendChild(el("div", "chain-node-hash", "0000000000…"));
  chainWrap.appendChild(genesis);

  cassette.entries.forEach((entry, idx) => {
    const diag = diagnostics[idx] || { ok: true };
    const link = el("span", `chain-link${diag.ok ? "" : " broken"}`, diag.ok ? "→" : "✕");
    chainWrap.appendChild(link);

    const node = el(
      "button",
      `chain-node ${diag.ok ? "ok" : "broken"}${idx === state.selectedEntryIdx ? " selected" : ""}`
    );
    node.type = "button";
    const head = el("div", "chain-node-head");
    head.appendChild(el("span", "", `#${entry.seq}`));
    head.appendChild(el("span", "", entry.ok ? `${entry.duration_ms}ms` : "ERROR"));
    node.appendChild(head);
    node.appendChild(el("div", "chain-node-tool", entry.tool));
    node.appendChild(el("div", "chain-node-hash", shortHash(entry.hash)));
    node.addEventListener("click", () => {
      state.selectedEntryIdx = idx;
      renderExplorerDetail();
    });
    chainWrap.appendChild(node);
  });

  renderEntryInspector(cassette.entries[state.selectedEntryIdx], diagnostics[state.selectedEntryIdx]);
}

function renderEntryInspector(entry, diag) {
  const wrap = document.getElementById("exp-entry-detail");
  wrap.replaceChildren();
  if (!entry) {
    wrap.appendChild(el("div", "muted", "This cassette has no recorded entries."));
    return;
  }
  const grid = el("div", "kv-grid");
  const addRow = (key, value, isPre = false) => {
    grid.appendChild(el("div", "kv-key", key));
    const cell = el("div", "kv-val");
    if (isPre) {
      cell.appendChild(el("pre", "", JSON.stringify(value, null, 2)));
    } else {
      cell.textContent = String(value);
    }
    grid.appendChild(cell);
  };
  addRow("seq", entry.seq);
  addRow("tool", entry.tool);
  addRow("ok", entry.ok ? "true (returned result)" : "false (recorded exception)");
  addRow("duration_ms", entry.duration_ms);
  addRow("args_hash", entry.args_hash);
  addRow("args", entry.args, true);
  if (entry.ok) {
    addRow("result", entry.result, true);
  } else {
    addRow("error", entry.error, true);
  }
  addRow("prev", entry.prev || "(missing)");
  addRow("hash", entry.hash || "(missing)");
  if (diag && !diag.ok) {
    addRow("issues", diag.issues.join("; "));
  }
  wrap.appendChild(grid);
}

/* Tamper Lab */
function populateTamperSelector() {
  const sel = document.getElementById("tamper-source");
  sel.replaceChildren();
  state.cassettes
    .filter((c) => c.valid_format)
    .forEach((c) => {
      const opt = el("option", "", `${c.path} (${c.calls} calls)`);
      opt.value = c.path;
      sel.appendChild(opt);
    });
  if (sel.options.length > 0 && !state.tamperBase) {
    loadIntoTamperLab(sel.options[0].value);
  }
}

async function loadIntoTamperLab(relPath) {
  try {
    const data = await apiGet(`/api/cassette?path=${encodeURIComponent(relPath)}`);
    state.tamperBase = structuredClone(data.cassette);
    state.tamperCurrent = structuredClone(data.cassette);
    document.getElementById("tamper-source").value = relPath;
    await verifyTamperState();
  } catch (err) {
    showToast(`Failed to load into Tamper Lab: ${err.message}`, true);
  }
}

async function verifyTamperState() {
  if (!state.tamperCurrent) return;
  document.getElementById("tamper-json").value = JSON.stringify(state.tamperCurrent, null, 2);
  try {
    const res = await apiPost("/api/verify", { cassette: state.tamperCurrent });
    state.tamperDiagnostics = res.diagnostics || [];
    const banner = document.getElementById("tamper-status");
    const title = document.getElementById("tamper-status-title");
    const msg = document.getElementById("tamper-status-msg");
    banner.classList.toggle("ok", res.verification.ok);
    banner.classList.toggle("broken", !res.verification.ok);
    title.textContent = res.verification.ok
      ? `Chain intact (${res.verification.entries} entries)`
      : `BROKEN at call ${res.verification.broken_at}`;
    msg.textContent = res.verification.message;
    renderTamperChain();
  } catch (err) {
    const banner = document.getElementById("tamper-status");
    banner.classList.remove("ok");
    banner.classList.add("broken");
    document.getElementById("tamper-status-title").textContent = "Invalid cassette format";
    document.getElementById("tamper-status-msg").textContent = err.message;
  }
}

function renderTamperChain() {
  const wrap = document.getElementById("tamper-chain");
  wrap.replaceChildren();
  const entries = (state.tamperCurrent && state.tamperCurrent.entries) || [];
  if (entries.length === 0) {
    wrap.appendChild(el("div", "empty-state", "No entries remaining in cassette."));
    return;
  }
  entries.forEach((entry, idx) => {
    const diag = state.tamperDiagnostics[idx] || { ok: true, issues: [] };
    const row = el("div", `tamper-row ${diag.ok ? "ok" : "broken"}`);
    const badge = el("span", `pill ${diag.ok ? "pill-ok" : "pill-err"}`, diag.ok ? `#${idx} OK` : `#${idx} BAD`);
    row.appendChild(badge);

    const body = el("div");
    body.appendChild(el("div", "mono", `${entry.tool}  ·  result=${JSON.stringify(entry.result)}`));
    const hashLine = el("div", "muted mono small", `prev=${shortHash(entry.prev)}  hash=${shortHash(entry.hash)}`);
    body.appendChild(hashLine);
    if (!diag.ok && diag.issues.length > 0) {
      body.appendChild(el("div", "small", `Issue: ${diag.issues.join("; ")}`));
    }
    row.appendChild(body);

    const btn = el("button", "btn btn-ghost btn-xs", "Tamper result");
    btn.type = "button";
    btn.addEventListener("click", () => {
      entry.result = { tampered: true, note: "modified in Tamper Lab" };
      verifyTamperState();
    });
    row.appendChild(btn);
    wrap.appendChild(row);
  });
}

function initTamperLab() {
  document.getElementById("tamper-source").addEventListener("change", (e) => {
    if (e.target.value) loadIntoTamperLab(e.target.value);
  });
  document.getElementById("tamper-reset").addEventListener("click", () => {
    if (!state.tamperBase) return;
    state.tamperCurrent = structuredClone(state.tamperBase);
    verifyTamperState();
    showToast("Restored original cassette");
  });
  document.getElementById("atk-edit-result").addEventListener("click", () => {
    if (!state.tamperCurrent || state.tamperCurrent.entries.length === 0) return;
    const target = state.tamperCurrent.entries[0];
    if (target.result && typeof target.result === "object") {
      target.result = { ...target.result, tampered: true };
    } else {
      target.result = "TAMPERED";
    }
    verifyTamperState();
  });
  document.getElementById("atk-swap").addEventListener("click", () => {
    if (!state.tamperCurrent || state.tamperCurrent.entries.length < 2) {
      showToast("Need at least 2 entries to swap", true);
      return;
    }
    const [a, b] = [state.tamperCurrent.entries[0], state.tamperCurrent.entries[1]];
    state.tamperCurrent.entries[0] = b;
    state.tamperCurrent.entries[1] = a;
    verifyTamperState();
  });
  document.getElementById("atk-truncate").addEventListener("click", () => {
    if (!state.tamperCurrent || state.tamperCurrent.entries.length === 0) return;
    state.tamperCurrent.entries.pop();
    verifyTamperState();
  });
  document.getElementById("atk-strip-tail").addEventListener("click", () => {
    if (!state.tamperCurrent) return;
    state.tamperCurrent.tail_hash = "";
    verifyTamperState();
  });
  document.getElementById("tamper-reseal").addEventListener("click", async () => {
    if (!state.tamperCurrent) return;
    try {
      const res = await apiPost("/api/reseal", { cassette: state.tamperCurrent });
      state.tamperCurrent = res.cassette;
      await verifyTamperState();
      showToast("Chain re-sealed in memory");
    } catch (err) {
      showToast(`Re-seal failed: ${err.message}`, true);
    }
  });
  document.getElementById("tamper-verify-raw").addEventListener("click", async () => {
    try {
      state.tamperCurrent = JSON.parse(document.getElementById("tamper-json").value);
      await verifyTamperState();
    } catch (err) {
      showToast(`Invalid JSON: ${err.message}`, true);
    }
  });

  document.getElementById("exp-send-tamper").addEventListener("click", () => {
    if (!state.activeCassettePath) return;
    loadIntoTamperLab(state.activeCassettePath);
    switchTab("tamper");
  });
}

/* Redaction Lab */
async function runRedaction() {
  const inputText = document.getElementById("redact-input").value;
  let payload;
  try {
    payload = JSON.parse(inputText);
  } catch (err) {
    showToast(`Invalid JSON input: ${err.message}`, true);
    return;
  }
  const extraRaw = document.getElementById("redact-extra-keys").value;
  const extraKeys = extraRaw.split(",").map((s) => s.trim()).filter(Boolean);
  try {
    const res = await apiPost("/api/redact", { payload, extra_keys: extraKeys });
    document.getElementById("redact-output").textContent = JSON.stringify(res.scrubbed, null, 2);
    document.getElementById("redact-match-hash").textContent = res.match_hash;
    document.getElementById("redact-stored-hash").textContent = res.stored_hash;
    const explain = document.getElementById("redact-explain");
    if (res.changed) {
      explain.textContent =
        "Secrets were scrubbed before storage. Because args_hash is computed from the real input, the match hash differs from the scrubbed hash — allowing safe git commits that still replay exactly.";
    } else {
      explain.textContent = "No secrets matched the configured keys or patterns; input was unchanged.";
    }
  } catch (err) {
    showToast(`Redaction error: ${err.message}`, true);
  }
}

function initRedactionLab() {
  const loadPreset = (name) => {
    const preset = REDACT_PRESETS[name];
    if (!preset) return;
    document.getElementById("redact-extra-keys").value = preset.extraKeys;
    document.getElementById("redact-input").value = JSON.stringify(preset.payload, null, 2);
    runRedaction();
  };
  document.querySelectorAll("[data-redact-preset]").forEach((btn) => {
    btn.addEventListener("click", () => loadPreset(btn.dataset.redactPreset));
  });
  document.getElementById("redact-run").addEventListener("click", runRedaction);
  loadPreset("llm");
}

/* Drift Diff */
function getBaseCassetteForDiff() {
  if (state.activeCassetteData && state.activeCassetteData.cassette) {
    return structuredClone(state.activeCassetteData.cassette);
  }
  return {
    schema: "understudy/cassette/v1",
    created_at: "2027-01-01T12:00:00.000+00:00",
    meta: {},
    tail_hash: "0".repeat(64),
    entries: [
      {
        seq: 0,
        tool: "lookup_order",
        args_hash: "aaa",
        args: { args: ["ORD-1042"], kwargs: {} },
        ok: true,
        result: { id: "ORD-1042", status: "shipped", eta_days: 4 },
        error: null,
        duration_ms: 0.03,
        at: "2027-01-01T12:00:00.000+00:00",
        prev: "0".repeat(64),
        hash: "111",
      },
      {
        seq: 1,
        tool: "refund_policy",
        args_hash: "bbb",
        args: { args: ["returns"], kwargs: {} },
        ok: true,
        result: { topic: "returns", window_days: 30, restocking_fee: false },
        error: null,
        duration_ms: 0.01,
        at: "2027-01-01T12:00:00.000+00:00",
        prev: "111",
        hash: "222",
      },
    ],
  };
}

function applyDiffPreset(kind) {
  const baseline = getBaseCassetteForDiff();
  const candidate = structuredClone(baseline);
  if (kind === "result" && candidate.entries[0]) {
    candidate.entries[0].result = { ...candidate.entries[0].result, eta_days: 9, status: "delayed" };
  } else if (kind === "redacted" && baseline.entries[0]) {
    baseline.entries[0].args = { args: [], kwargs: { api_key: "[redacted]" } };
    baseline.entries[0].args_hash = "1111111111111111111111111111111111111111111111111111111111111111";
    candidate.entries[0].args = { args: [], kwargs: { api_key: "[redacted]" } };
    candidate.entries[0].args_hash = "9999999999999999999999999999999999999999999999999999999999999999";
  } else if (kind === "length") {
    if (candidate.entries[1]) candidate.entries[1].tool = "policy_search";
    candidate.entries.push({
      seq: candidate.entries.length,
      tool: "send_email",
      args_hash: "ccc",
      args: { args: ["alice@example.com"], kwargs: {} },
      ok: true,
      result: { queued: true },
      error: null,
      duration_ms: 0.4,
      at: "2027-01-01T12:00:01.000+00:00",
      prev: "222",
      hash: "333",
    });
  }
  document.getElementById("diff-baseline").value = JSON.stringify(baseline, null, 2);
  document.getElementById("diff-candidate").value = JSON.stringify(candidate, null, 2);
  runDiff();
}

async function runDiff() {
  let baseline;
  let candidate;
  try {
    baseline = JSON.parse(document.getElementById("diff-baseline").value);
    candidate = JSON.parse(document.getElementById("diff-candidate").value);
  } catch (err) {
    showToast(`Invalid JSON in diff input: ${err.message}`, true);
    return;
  }
  try {
    const report = await apiPost("/api/diff", { baseline, candidate });
    const summary = document.getElementById("diff-summary");
    summary.replaceChildren();
    summary.appendChild(
      el("span", `pill ${report.drifted ? "pill-warn" : "pill-ok"}`, report.drifted ? "drift detected" : "no drift")
    );
    summary.appendChild(
      el(
        "span",
        "",
        `${report.identical_calls} identical · ${report.changes.length} changed · ${report.added.length} added · ${report.removed.length} removed`
      )
    );

    const wrap = document.getElementById("diff-changes");
    wrap.replaceChildren();
    if (!report.drifted) {
      wrap.appendChild(el("div", "empty-state", "Runs match call-for-call."));
      return;
    }
    report.changes.forEach((change) => {
      const card = el("div", "diff-item change");
      card.appendChild(el("strong", "", `call ${change.seq} · ${change.kind} · ${change.tool}`));
      card.appendChild(el("div", "mono small", change.detail));
      wrap.appendChild(card);
    });
    report.added.forEach((item) => {
      const card = el("div", "diff-item added");
      card.appendChild(el("strong", "", `added · ${item}`));
      wrap.appendChild(card);
    });
    report.removed.forEach((item) => {
      const card = el("div", "diff-item removed");
      card.appendChild(el("strong", "", `removed · ${item}`));
      wrap.appendChild(card);
    });
  } catch (err) {
    showToast(`Diff failed: ${err.message}`, true);
  }
}

function initDiffLab() {
  document.getElementById("diff-preset-identical").addEventListener("click", () => applyDiffPreset("identical"));
  document.getElementById("diff-preset-result").addEventListener("click", () => applyDiffPreset("result"));
  document.getElementById("diff-preset-redacted").addEventListener("click", () => applyDiffPreset("redacted"));
  document.getElementById("diff-preset-length").addEventListener("click", () => applyDiffPreset("length"));
  document.getElementById("diff-run").addEventListener("click", runDiff);
  document.getElementById("exp-send-diff").addEventListener("click", () => {
    if (!state.activeCassetteData) return;
    document.getElementById("diff-baseline").value = JSON.stringify(state.activeCassetteData.cassette, null, 2);
    switchTab("diff");
    showToast("Loaded cassette as diff baseline");
  });
  applyDiffPreset("result");
}

/* Replay Simulator */
function defaultSimCalls() {
  return [
    { tool: "lookup_order", args: ["ORD-1042"], kwargs: {}, fail: false },
    { tool: "refund_policy", args: ["returns"], kwargs: {}, fail: false },
    { tool: "fetch_profile", args: [], kwargs: { user: "alice", api_key: "sk-live-secret1234567890" }, fail: false },
  ];
}

function renderSimCalls() {
  const wrap = document.getElementById("sim-calls");
  wrap.replaceChildren();
  state.simCalls.forEach((call, idx) => {
    const row = el("div", "sim-call-row");
    row.appendChild(el("span", "muted mono", `#${idx}`));

    const toolInput = document.createElement("input");
    toolInput.type = "text";
    toolInput.value = call.tool;
    toolInput.placeholder = "tool_name";
    toolInput.addEventListener("input", () => { call.tool = toolInput.value; });
    row.appendChild(toolInput);

    const argsInput = document.createElement("input");
    argsInput.type = "text";
    argsInput.value = JSON.stringify({ args: call.args, kwargs: call.kwargs });
    argsInput.title = "JSON object with args list and kwargs object";
    argsInput.addEventListener("change", () => {
      try {
        const parsed = JSON.parse(argsInput.value);
        call.args = Array.isArray(parsed.args) ? parsed.args : [];
        call.kwargs = parsed.kwargs && typeof parsed.kwargs === "object" ? parsed.kwargs : {};
      } catch {
        showToast(`Call #${idx} arguments must be valid JSON`, true);
      }
    });
    row.appendChild(argsInput);

    const failLabel = el("label", "sim-fail-toggle");
    const failBox = document.createElement("input");
    failBox.type = "checkbox";
    failBox.checked = Boolean(call.fail);
    failBox.addEventListener("change", () => { call.fail = failBox.checked; });
    failLabel.appendChild(failBox);
    failLabel.appendChild(el("span", "", "Fail"));
    row.appendChild(failLabel);

    const del = el("button", "btn btn-ghost btn-xs", "Remove");
    del.type = "button";
    del.addEventListener("click", () => {
      state.simCalls.splice(idx, 1);
      renderSimCalls();
    });
    row.appendChild(del);

    wrap.appendChild(row);
  });
}

function setSimMode(mode) {
  state.simMode = mode;
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === mode);
  });
  document.getElementById("sim-mode-hint").textContent = MODE_HINTS[mode] || "";
}

async function runSimulation() {
  try {
    const res = await apiPost("/api/simulate", {
      mode: state.simMode,
      cassette: state.simMode === "record" || state.simMode === "off" ? null : state.simCassette,
      calls: state.simCalls,
    });
    if (res.mode === "record" || res.mode === "auto") {
      state.simCassette = res.cassette;
    }
    const summary = document.getElementById("sim-summary");
    summary.textContent =
      `mode=${res.mode} · live=${res.summary.live_calls} · replayed=${res.summary.replayed_calls} · errors=${res.summary.errors} · chain=${res.verification.ok ? "intact" : "broken"}`;

    const eventsWrap = document.getElementById("sim-events");
    eventsWrap.replaceChildren();
    res.events.forEach((ev) => {
      const cls = ev.ok ? (ev.action === "replayed" ? "replayed" : "recorded") : "error";
      const card = el("div", `sim-event ${cls}`);
      const header = el("div", "cassette-item-top");
      header.appendChild(el("strong", "mono", `#${ev.step} ${ev.tool}`));
      header.appendChild(
        el(
          "span",
          `pill ${ev.ok ? (ev.action === "replayed" ? "pill-ok" : "pill-accent") : "pill-err"}`,
          ev.action
        )
      );
      card.appendChild(header);
      if (ev.ok) {
        card.appendChild(el("pre", "", JSON.stringify(ev.result, null, 2)));
      } else {
        card.appendChild(el("pre", "", `${ev.error_type}: ${ev.message}`));
      }
      eventsWrap.appendChild(card);
    });

    document.getElementById("sim-cassette-json").textContent = state.simCassette
      ? JSON.stringify(state.simCassette, null, 2)
      : "null";
    const meta = document.getElementById("sim-cassette-meta");
    meta.textContent = state.simCassette
      ? `${state.simCassette.entries.length} recorded calls · tail ${shortHash(state.simCassette.tail_hash)}`
      : "No cassette recorded yet.";
  } catch (err) {
    showToast(`Simulation failed: ${err.message}`, true);
  }
}

function initSimulator() {
  state.simCalls = defaultSimCalls();
  renderSimCalls();
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => setSimMode(btn.dataset.mode));
  });
  document.getElementById("sim-add-call").addEventListener("click", () => {
    state.simCalls.push({ tool: "get_weather", args: ["Pune"], kwargs: {}, fail: false });
    renderSimCalls();
  });
  document.getElementById("sim-reset-calls").addEventListener("click", () => {
    state.simCalls = defaultSimCalls();
    renderSimCalls();
  });
  document.getElementById("sim-clear-cassette").addEventListener("click", () => {
    state.simCassette = null;
    document.getElementById("sim-cassette-json").textContent = "null";
    document.getElementById("sim-cassette-meta").textContent = "Cassette cleared.";
    showToast("In-memory cassette cleared");
  });
  document.getElementById("sim-run").addEventListener("click", runSimulation);
}

async function bootstrap() {
  initNavigation();
  initTamperLab();
  initRedactionLab();
  initDiffLab();
  initSimulator();
  document.getElementById("refresh-cassettes").addEventListener("click", loadCassettes);

  try {
    state.info = await apiGet("/api/info");
    renderOverviewInfo();
  } catch (err) {
    showToast(`Failed to connect to understudy API: ${err.message}`, true);
  }
  await loadCassettes();
}

bootstrap();
