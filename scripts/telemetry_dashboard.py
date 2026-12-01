# scripts/telemetry_dashboard.py
"""
QNX Sovereign Multi-Variable Fabric — Zero-Dependency Live Telemetry Visualizer.

Serves a self-contained offline HTML5/Canvas mission-control dashboard and JSON REST
telemetry endpoint using Python's standard-library http.server:
  - Hardware Polarization Map (Core 0 Central, Core 1 Critical 1ms, Cores 2-3 Cognitive)
  - Live HTML5 Canvas Time-Series Charts (Omega_global, Psi_k, and I_T, I_M, I_C, I_L)
  - Governance & Deterministic Overrule Console with interactive live-demo fault triggers

Usage:
  python scripts/telemetry_dashboard.py --mode local-sim --port 8080
  python scripts/telemetry_dashboard.py --mode qnx-ssh --ssh-port 2222 --port 8080
  python scripts/telemetry_dashboard.py --self-test
"""

from __future__ import annotations

import argparse
import base64
import errno
import json
import re
import subprocess
import sys
import threading
import time
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.dont_write_bytecode = True

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = WORKSPACE_ROOT / "scripts"
COGNITIVE_DIR = WORKSPACE_ROOT / "src" / "cognitive"
for _p in (str(SCRIPTS_DIR), str(COGNITIVE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import qnx_bridge as qb  # noqa: E402
from fault_injector import DeterministicTwinHarness  # noqa: E402
from run_cognitive_cell import CognitiveCellSupervisor  # noqa: E402


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>QNX Sovereign Multi-Variable Fabric — Live Telemetry Console</title>
<style>
  :root {
    --bg: #0b1017;
    --panel: #121a24;
    --border: #223042;
    --text: #e6edf3;
    --muted: #8b9bb0;
    --cyan: #38bdf8;
    --green: #22c55e;
    --amber: #f59e0b;
    --orange: #f97316;
    --red: #ef4444;
    --purple: #a855f7;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    background: var(--bg);
    color: var(--text);
    padding: 16px;
    line-height: 1.45;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    padding: 12px 16px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    margin-bottom: 14px;
    gap: 12px;
  }
  .title-block h1 { font-size: 16px; letter-spacing: 0.4px; }
  .title-block p { font-size: 12px; color: var(--muted); }
  .badges { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
  .badge {
    padding: 5px 10px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 700;
    border: 1px solid var(--border);
    background: #182332;
  }
  .mode-0 { background: rgba(34,197,94,0.18); border-color: var(--green); color: #86efac; }
  .mode-1 { background: rgba(245,158,11,0.18); border-color: var(--amber); color: #fcd34d; }
  .mode-2 { background: rgba(249,115,22,0.20); border-color: var(--orange); color: #fdba74; }
  .mode-3 { background: rgba(239,68,68,0.24); border-color: var(--red); color: #fca5a5; }
  .fault-on { background: rgba(239,68,68,0.25); border-color: var(--red); color: #fecaca; }
  .grid-top {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 12px;
    margin-bottom: 14px;
  }
  .grid-main {
    display: grid;
    grid-template-columns: 2fr 1fr;
    gap: 12px;
  }
  .card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
  }
  .card h2 {
    font-size: 13px;
    color: var(--cyan);
    text-transform: uppercase;
    letter-spacing: 0.6px;
    margin-bottom: 10px;
  }
  .kv { display: flex; justify-content: space-between; font-size: 12px; margin: 4px 0; }
  .kv span:first-child { color: var(--muted); }
  .bar-track {
    width: 100%;
    height: 8px;
    background: #0a0f16;
    border-radius: 4px;
    overflow: hidden;
    margin: 6px 0 8px 0;
    border: 1px solid #1e293b;
  }
  .bar-fill { height: 100%; transition: width 0.15s linear; }
  canvas {
    width: 100%;
    height: 185px;
    background: #080d13;
    border: 1px solid #1c2838;
    border-radius: 6px;
    display: block;
    margin-bottom: 10px;
  }
  .legend {
    display: flex;
    gap: 14px;
    font-size: 11px;
    color: var(--muted);
    margin-bottom: 12px;
    flex-wrap: wrap;
  }
  .dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 5px; }
  .btn-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
    margin-top: 12px;
  }
  button {
    font-family: inherit;
    font-size: 12px;
    font-weight: 700;
    padding: 9px 10px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: #1b2838;
    color: var(--text);
    cursor: pointer;
  }
  button:hover { background: #24354a; }
  button.warn { border-color: var(--orange); color: #fdba74; }
  button.danger { border-color: var(--red); color: #fca5a5; }
  button.safe { border-color: var(--green); color: #86efac; }
  .flag-box {
    margin-top: 8px;
    padding: 8px;
    background: #090e15;
    border: 1px solid #1e2b3c;
    border-radius: 6px;
    font-size: 11px;
    min-height: 36px;
  }
  .pipeline-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 10px;
    margin-top: 10px;
  }
  .stage-box {
    background: #090e15;
    border: 1px solid #1e2b3c;
    border-radius: 8px;
    padding: 10px;
    font-size: 11px;
  }
  .stage-title {
    font-size: 11px;
    font-weight: 700;
    color: var(--accent);
    margin-bottom: 6px;
    text-transform: uppercase;
  }
  .stage-meta {
    color: var(--muted);
    font-size: 11px;
    margin-top: 5px;
    line-height: 1.4;
    word-break: break-word;
  }
  .grid-sqlite {
    display: grid;
    grid-template-columns: 1fr 1.25fr;
    gap: 14px;
    margin-top: 14px;
  }
  table.data-tbl {
    width: 100%;
    border-collapse: collapse;
    font-size: 11px;
    margin-top: 8px;
  }
  table.data-tbl th, table.data-tbl td {
    text-align: left;
    padding: 5px 6px;
    border-bottom: 1px solid #192332;
  }
  table.data-tbl th { color: var(--muted); font-weight: 700; }
  .form-row {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 10px;
  }
  .form-row input, .form-row select {
    background: #090e15;
    border: 1px solid #24354a;
    color: var(--text);
    border-radius: 5px;
    padding: 5px 7px;
    font-family: inherit;
    font-size: 11px;
  }
  .btn-xs {
    padding: 3px 7px;
    font-size: 10px;
  }
  @media (max-width: 980px) {
    .grid-top, .grid-main, .pipeline-grid, .grid-sqlite { grid-template-columns: 1fr; }
  }
</style>
</head>
<body>
<header>
  <div class="title-block">
    <h1>QNX SOVEREIGN MULTI-VARIABLE FABRIC — HARDWARE POLARIZATION TELEMETRY</h1>
    <p id="hdr-sub">Source: initializing... | Lock-Free /dev/shmem/qnx_sovereign_shm (1280 B)</p>
  </div>
  <div class="badges">
    <span class="badge" id="fault-badge">NOMINAL_OPERATION</span>
    <span class="badge mode-0" id="mode-badge">SOVEREIGN_OPTIMAL (0)</span>
    <span class="badge" id="omega-badge">Omega: 0.0000</span>
  </div>
</header>

<section class="grid-top" id="polarization-map">
  <div class="card">
    <h2>Core 0: Central Sovereign (Zone 0)</h2>
    <div class="kv"><span>Affinity / Policy</span><span>0x01 | SCHED_FIFO 60</span></div>
    <div class="kv"><span>Memory Protection</span><span>mlockall(CURRENT|FUTURE)</span></div>
    <div class="kv"><span>Eval Cycle / Count</span><span id="c0-cycles">5.0 ms | 0</span></div>
    <div class="kv"><span>Central Psi_0</span><span id="c0-psi">0.0000</span></div>
  </div>
  <div class="card">
    <h2>Core 1: Critical 1ms (Zone 1)</h2>
    <div class="kv"><span>Affinity / Policy</span><span>0x02 | SCHED_FIFO 45</span></div>
    <div class="kv"><span>1ms Jitter (Last/Max)</span><span id="c1-jitter">0 / 0 ns</span></div>
    <div class="kv"><span>Plant Temp / Slope</span><span id="c1-temp">36.0 C | 0.00 C/s</span></div>
    <div class="kv"><span>RAM Quota (64 MiB)</span><span id="c1-ram">0.0%</span></div>
    <div class="bar-track"><div class="bar-fill" id="c1-ram-bar" style="width:9%;background:#38bdf8;"></div></div>
    <div class="kv"><span>HAM Guardian</span><span id="c1-ham">HEARTBEAT_OK</span></div>
  </div>
  <div class="card">
    <h2>Cores 2-3: Cognitive Python (Zone 2-3)</h2>
    <div class="kv"><span>Affinity / Policy</span><span>0x0C | SCHED_OTHER 15</span></div>
    <div class="kv"><span>Cell Liveness</span><span id="c2-state">ACTIVE</span></div>
    <div class="kv"><span>Observer Context</span><span id="c2-ctx">NOMINAL_STEADY</span></div>
    <div class="kv"><span>RAM Quota (128 MiB)</span><span id="c2-ram">0.0%</span></div>
    <div class="bar-track"><div class="bar-fill" id="c2-ram-bar" style="width:12%;background:#a855f7;"></div></div>
    <div class="kv"><span>HAM Guardian</span><span id="c2-ham">REGISTERED</span></div>
  </div>
</section>

<section class="grid-main">
  <div class="card">
    <h2>Multi-Variable Minkowski Stress Curves (L4 Norm, p = 4.0)</h2>
    <div class="legend">
      <span><i class="dot" style="background:#ef4444;"></i>Omega_global</span>
      <span><i class="dot" style="background:#38bdf8;"></i>Psi_critical</span>
      <span><i class="dot" style="background:#a855f7;"></i>Psi_cognitive</span>
      <span>Thresholds: 0.45 / 0.70 / 0.88</span>
    </div>
    <canvas id="chart-omega" width="760" height="185"></canvas>

    <h2>4D Normalized State Vector (I_T, I_M, I_C, I_L)</h2>
    <div class="legend">
      <span><i class="dot" style="background:#f97316;"></i>I_T (Thermal)</span>
      <span><i class="dot" style="background:#22c55e;"></i>I_M (Memory)</span>
      <span><i class="dot" style="background:#eab308;"></i>I_C (CPU)</span>
      <span><i class="dot" style="background:#38bdf8;"></i>I_L (Jitter)</span>
    </div>
    <canvas id="chart-vec" width="760" height="185"></canvas>
  </div>

  <div class="card">
    <h2>Governance & Deterministic Overrule Console</h2>
    <div class="kv"><span>Approved PID Gains</span><span id="gov-pid">Kp=1.25 Ki=0.15 Kd=0.05</span></div>
    <div class="kv"><span>Minkowski Weights</span><span id="gov-weights">0.30 / 0.20 / 0.20 / 0.30</span></div>
    <div class="kv"><span>Non-Critical Poll</span><span id="gov-poll">1.00 ms</span></div>
    <div class="kv"><span>Applied Proposal ID</span><span id="gov-prop">0 (Baseline)</span></div>
    <div class="kv"><span>Overrule Counter</span><span id="gov-ovcnt">0</span></div>
    <div class="kv"><span>Overrule Bitmask</span><span id="gov-ovhex">0x00000000</span></div>
    <div class="flag-box" id="gov-flags">Active Interlock Flags: NONE</div>

    <h2 style="margin-top:16px;">Live Fault-Injection Controls</h2>
    <div class="btn-grid">
      <button class="warn" onclick="sendAction('inject_thermal')">Inject Thermal Ramp</button>
      <button class="danger" onclick="sendAction('inject_bad_ai')">Inject Out-of-Bounds AI</button>
      <button class="danger" onclick="sendAction('simulate_ai_crash')">Simulate AI Crash</button>
      <button class="safe" onclick="sendAction('reset_baseline')">Reset Baseline</button>
    </div>
    <p id="action-status" style="font-size:11px;color:var(--muted);margin-top:10px;">Ready.</p>
  </div>
</section>

<section class="card" style="margin-top:14px;" id="ai-pipeline-panel">
  <h2>Live 3-Agent Mutual Pipeline &amp; Core 0 Gatekeeper (Open-Variable Negotiation)</h2>
  <div class="pipeline-grid">
    <div class="stage-box">
      <div class="stage-title">1. Context Observer</div>
      <div class="kv"><span>Regime</span><span id="p-obs-ctx">NOMINAL_STEADY</span></div>
      <div class="kv"><span>SQLite Vars</span><span id="p-obs-vars">0</span></div>
      <div class="stage-meta" id="p-obs-reason">Waiting for telemetry...</div>
    </div>
    <div class="stage-box">
      <div class="stage-title">2. Policy Synthesizer</div>
      <div class="kv"><span>Proposed PID</span><span id="p-syn-pid">Kp=1.25 Ki=0.15 Kd=0.05</span></div>
      <div class="kv"><span>Matched Rules</span><span id="p-syn-rules">0</span></div>
      <div class="stage-meta" id="p-syn-reason">Evaluating SQLite rules...</div>
    </div>
    <div class="stage-box">
      <div class="stage-title">3. Continuity Auditor</div>
      <div class="kv"><span>Rollbacks</span><span id="p-aud-rb">0</span></div>
      <div class="kv"><span>Status</span><span id="p-aud-status">VERIFIED</span></div>
      <div class="stage-meta" id="p-aud-reason">Post-adaptation audit ready.</div>
    </div>
    <div class="stage-box">
      <div class="stage-title">4. Core 0 Gatekeeper</div>
      <div class="kv"><span>Approved PID</span><span id="p-gate-pid">Kp=1.25 Ki=0.15 Kd=0.05</span></div>
      <div class="kv"><span>Verdict</span><span id="p-gate-verdict">APPROVED_BASELINE</span></div>
      <div class="stage-meta" id="p-gate-diff">Proposed vs Approved synced.</div>
    </div>
  </div>
</section>

<section class="grid-sqlite" id="sqlite-console">
  <div class="card">
    <h2>Open-Variable Registry (SQLite WAL: sovereign_rules.db)</h2>
    <table class="data-tbl">
      <thead>
        <tr><th>Variable Key</th><th>Value</th><th>Domain</th><th>Bounds</th><th>Action</th></tr>
      </thead>
      <tbody id="var-tbody"><tr><td colspan="5">Loading open_variables...</td></tr></tbody>
    </table>
    <div class="form-row">
      <input id="in-var-key" placeholder="var_key (e.g. custom_margin)" style="width:155px;" />
      <input id="in-var-val" type="number" step="0.05" placeholder="value" style="width:72px;" />
      <input id="in-var-dom" placeholder="domain_tag" value="custom" style="width:110px;" />
      <button class="safe btn-xs" onclick="saveVariable()">Add / Update Var</button>
    </div>
    <p id="var-status" style="font-size:11px;color:var(--muted);margin-top:6px;">SQLite WAL hot-reload active.</p>
  </div>

  <div class="card">
    <h2>Adaptive Regulatory Rules &amp; Negotiation Audit Log</h2>
    <table class="data-tbl">
      <thead>
        <tr><th>Rule ID</th><th>Condition Expression</th><th>Target / Delta</th><th>State</th></tr>
      </thead>
      <tbody id="rule-tbody"><tr><td colspan="4">Loading adaptive_rules...</td></tr></tbody>
    </table>
    <div class="form-row">
      <input id="in-rule-id" placeholder="R06_CUSTOM" style="width:105px;" />
      <input id="in-rule-expr" placeholder="regulation_strictness >= 0.5" style="width:195px;" />
      <select id="in-rule-param">
        <option value="kp">kp</option>
        <option value="ki">ki</option>
        <option value="kd">kd</option>
        <option value="w_thermal">w_thermal</option>
        <option value="w_latency">w_latency</option>
      </select>
      <input id="in-rule-delta" type="number" step="0.05" value="0.20" style="width:65px;" />
      <button class="safe btn-xs" onclick="saveRule()">Add Rule</button>
    </div>
    <p id="rule-status" style="font-size:11px;color:var(--muted);margin-top:6px;">Rules evaluate asynchronously on Cores 2-3.</p>

    <h2 style="margin-top:12px;">Recent Adaptation Audit Log (SQLite)</h2>
    <table class="data-tbl">
      <thead>
        <tr><th>Prop#</th><th>Context</th><th>Rules</th><th>Prop Kp</th><th>Appr Kp</th><th>Verdict</th></tr>
      </thead>
      <tbody id="audit-tbody"><tr><td colspan="6">Waiting for audit events...</td></tr></tbody>
    </table>
  </div>
</section>

<script>
const MAX_PTS = 120;
const hist = { omega: [], psi1: [], psi2: [], it: [], im: [], ic: [], il: [] };

function pushSample(d) {
  hist.omega.push(d.omega_global);
  hist.psi1.push(d.psi_critical);
  hist.psi2.push(d.psi_cognitive);
  hist.it.push(d.norm.i_thermal);
  hist.im.push(d.norm.i_memory);
  hist.ic.push(d.norm.i_cpu);
  hist.il.push(d.norm.i_latency);
  for (const k of Object.keys(hist)) {
    if (hist[k].length > MAX_PTS) hist[k].shift();
  }
}

function drawChart(canvasId, seriesList, thresholds) {
  const c = document.getElementById(canvasId);
  const ctx = c.getContext('2d');
  const w = c.width, h = c.height;
  ctx.clearRect(0, 0, w, h);

  ctx.strokeStyle = '#182230';
  ctx.lineWidth = 1;
  for (let g = 0.25; g < 1.0; g += 0.25) {
    const y = h - g * (h - 16) - 8;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
  }

  for (const th of thresholds) {
    const y = h - th.val * (h - 16) - 8;
    ctx.strokeStyle = th.color;
    ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
    ctx.setLineDash([]);
  }

  for (const s of seriesList) {
    const arr = s.data;
    if (arr.length < 2) continue;
    ctx.strokeStyle = s.color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    for (let i = 0; i < arr.length; i++) {
      const x = (i / (MAX_PTS - 1)) * (w - 12) + 6;
      const v = Math.max(0, Math.min(1, arr[i]));
      const y = h - v * (h - 16) - 8;
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.stroke();
  }
}

async function sendAction(act) {
  const st = document.getElementById('action-status');
  st.textContent = 'Dispatching ' + act + '...';
  try {
    const res = await fetch('/api/action', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: act})
    });
    const j = await res.json();
    st.textContent = 'Executed: ' + j.detail;
  } catch (e) {
    st.textContent = 'Action error: ' + e;
  }
}

async function saveVariable() {
  const key = document.getElementById('in-var-key').value.trim();
  const val = parseFloat(document.getElementById('in-var-val').value);
  const dom = document.getElementById('in-var-dom').value.trim() || 'custom';
  const st = document.getElementById('var-status');
  if (!key || Number.isNaN(val)) { st.textContent = 'Enter a valid var_key and numeric value.'; return; }
  st.textContent = 'Saving ' + key + ' to SQLite WAL...';
  try {
    const res = await fetch('/api/variables', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({op: 'upsert', var_key: key, var_value: val, domain_tag: dom, min_bound: 0.0, max_bound: 10.0})
    });
    const j = await res.json();
    st.textContent = j.ok ? ('Saved ' + key + '=' + val + ' (hot-reloaded)') : ('Error: ' + j.error);
  } catch (e) { st.textContent = 'Error: ' + e; }
}

async function deleteVariable(key) {
  const st = document.getElementById('var-status');
  try {
    const res = await fetch('/api/variables', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({op: 'delete', var_key: key})
    });
    const j = await res.json();
    st.textContent = j.ok ? ('Deleted ' + key) : ('Error: ' + j.error);
  } catch (e) { st.textContent = 'Error: ' + e; }
}

function fillVarForm(key, val, dom) {
  document.getElementById('in-var-key').value = key;
  document.getElementById('in-var-val').value = val;
  document.getElementById('in-var-dom').value = dom;
}

async function saveRule() {
  const rid = document.getElementById('in-rule-id').value.trim();
  const expr = document.getElementById('in-rule-expr').value.trim();
  const param = document.getElementById('in-rule-param').value;
  const delta = parseFloat(document.getElementById('in-rule-delta').value);
  const st = document.getElementById('rule-status');
  if (!rid || !expr || Number.isNaN(delta)) { st.textContent = 'Enter rule_id, condition_expr, and delta.'; return; }
  st.textContent = 'Saving rule ' + rid + '...';
  try {
    const res = await fetch('/api/rules', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({op: 'upsert', rule_id: rid, rule_name: rid, condition_expr: expr, target_param: param, adjustment_delta: delta, priority: 90, enabled: true})
    });
    const j = await res.json();
    st.textContent = j.ok ? ('Rule ' + rid + ' saved to SQLite WAL') : ('Error: ' + j.error);
  } catch (e) { st.textContent = 'Error: ' + e; }
}

async function toggleRule(rid, enabled) {
  const st = document.getElementById('rule-status');
  try {
    const res = await fetch('/api/rules', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({op: 'toggle', rule_id: rid, enabled: enabled})
    });
    const j = await res.json();
    st.textContent = j.ok ? ('Rule ' + rid + ' -> ' + (enabled ? 'ENABLED' : 'DISABLED')) : ('Error: ' + j.error);
  } catch (e) { st.textContent = 'Error: ' + e; }
}

let lastSqliteHash = '';
function renderPipelineAndSqlite(d) {
  const p = d.ai_pipeline || {};
  if (p.observer) {
    document.getElementById('p-obs-ctx').textContent = p.observer.semantic_context || d.semantic_context;
    document.getElementById('p-obs-vars').textContent = p.observer.active_variable_count ?? 0;
    document.getElementById('p-obs-reason').textContent = p.observer.reasoning || '';
  }
  if (p.synthesizer) {
    document.getElementById('p-syn-pid').textContent =
      'Kp=' + Number(p.synthesizer.proposed_kp || 0).toFixed(2) +
      ' Ki=' + Number(p.synthesizer.proposed_ki || 0).toFixed(2) +
      ' Kd=' + Number(p.synthesizer.proposed_kd || 0).toFixed(2);
    const tr = p.synthesizer.triggered_rules || [];
    document.getElementById('p-syn-rules').textContent = tr.length + '/' + (p.synthesizer.evaluated_rule_count || 0);
    document.getElementById('p-syn-reason').textContent = p.synthesizer.reasoning || '';
  }
  if (p.auditor) {
    document.getElementById('p-aud-rb').textContent = p.auditor.total_rollbacks ?? 0;
    document.getElementById('p-aud-status').textContent = p.auditor.rollback_triggered ? 'ROLLBACK' : 'COMPLIANT';
    document.getElementById('p-aud-reason').textContent = p.auditor.verdict_summary || p.auditor.reason || '';
  }
  if (p.gatekeeper) {
    document.getElementById('p-gate-pid').textContent =
      'Kp=' + Number(p.gatekeeper.approved_kp || d.policy.kp).toFixed(2) +
      ' Ki=' + Number(p.gatekeeper.approved_ki || d.policy.ki).toFixed(2) +
      ' Kd=' + Number(p.gatekeeper.approved_kd || d.policy.kd).toFixed(2);
    document.getElementById('p-gate-verdict').textContent = p.gatekeeper.verdict || 'SYNCED';
    const propKp = p.synthesizer ? Number(p.synthesizer.proposed_kp || 0) : d.policy.kp;
    const apprKp = Number(p.gatekeeper.approved_kp || d.policy.kp);
    document.getElementById('p-gate-diff').textContent =
      'Proposed Kp=' + propKp.toFixed(2) + ' vs Approved Kp=' + apprKp.toFixed(2) +
      ' | Flags=' + (p.gatekeeper.overrule_flags_hex || d.overrule_flags_hex);
  }

  const sq = d.sqlite_store || {};
  const sig = JSON.stringify(sq);
  if (sig === lastSqliteHash) return;
  lastSqliteHash = sig;

  const vars = sq.variables || [];
  const vBody = document.getElementById('var-tbody');
  vBody.innerHTML = vars.length ? vars.map(v =>
    '<tr><td><b>' + v.var_key + '</b></td><td>' + Number(v.var_value).toFixed(2) + '</td><td>' + v.domain_tag +
    '</td><td>[' + v.min_bound + ', ' + v.max_bound + ']</td><td>' +
    '<button class="btn-xs" onclick="fillVarForm(\'' + v.var_key + '\',' + v.var_value + ',\'' + v.domain_tag + '\')">Edit</button> ' +
    '<button class="btn-xs danger" onclick="deleteVariable(\'' + v.var_key + '\')">Del</button></td></tr>'
  ).join('') : '<tr><td colspan="5">No open variables.</td></tr>';

  const rules = sq.rules || [];
  const rBody = document.getElementById('rule-tbody');
  rBody.innerHTML = rules.length ? rules.map(r =>
    '<tr><td><b>' + r.rule_id + '</b></td><td>' + r.condition_expr + '</td><td>' +
    r.target_param + ' (' + (r.adjustment_delta >= 0 ? '+' : '') + Number(r.adjustment_delta).toFixed(2) + ')</td><td>' +
    '<button class="btn-xs ' + (r.enabled ? 'safe' : 'warn') + '" onclick="toggleRule(\'' + r.rule_id + '\',' + (!r.enabled) + ')">' +
    (r.enabled ? 'ON' : 'OFF') + '</button></td></tr>'
  ).join('') : '<tr><td colspan="4">No adaptive rules.</td></tr>';

  const logs = (sq.audit_log || []).slice(0, 6);
  const aBody = document.getElementById('audit-tbody');
  aBody.innerHTML = logs.length ? logs.map(a =>
    '<tr><td>#' + a.proposal_id + '</td><td>' + a.semantic_context + '</td><td>' +
    (a.triggered_rules ? a.triggered_rules.length : 0) + '</td><td>' +
    Number(a.proposed_kp).toFixed(2) + '</td><td>' + Number(a.approved_kp).toFixed(2) +
    '</td><td>' + a.verdict + '</td></tr>'
  ).join('') : '<tr><td colspan="6">No audit entries yet.</td></tr>';
}

async function pollTelemetry() {
  try {
    const res = await fetch('/api/telemetry');
    const d = await res.json();
    pushSample(d);

    document.getElementById('hdr-sub').textContent =
      'Backend: ' + d.backend_mode + ' | Eval Cycles: ' + d.central_cycles + ' | Crit 1ms Cycles: ' + d.critical_cycles;

    const mb = document.getElementById('mode-badge');
    mb.textContent = d.active_mode_name + ' (' + d.active_mode + ')';
    mb.className = 'badge mode-' + d.active_mode;

    const fb = document.getElementById('fault-badge');
    fb.textContent = d.fault_injection_active ? 'FAULT_INJECTION_TEST' : 'NOMINAL_OPERATION';
    fb.className = d.fault_injection_active ? 'badge fault-on' : 'badge';

    document.getElementById('omega-badge').textContent = 'Omega: ' + d.omega_global.toFixed(4);
    document.getElementById('c0-cycles').textContent = '5.0 ms | ' + d.central_cycles;
    document.getElementById('c0-psi').textContent = d.psi_central.toFixed(4);

    document.getElementById('c1-jitter').textContent = d.last_jitter_ns + ' / ' + d.max_jitter_ns + ' ns';
    document.getElementById('c1-temp').textContent = d.temp_celsius.toFixed(2) + ' C | ' + d.temp_slope_c_per_s.toFixed(2) + ' C/s';
    document.getElementById('c1-ram').textContent = d.critical_ram_pct.toFixed(1) + '%';
    document.getElementById('c1-ram-bar').style.width = Math.min(100, d.critical_ram_pct) + '%';

    document.getElementById('c2-state').textContent = d.cognitive_state;
    document.getElementById('c2-ctx').textContent = d.semantic_context;
    document.getElementById('c2-ram').textContent = d.cognitive_ram_pct.toFixed(1) + '%';
    document.getElementById('c2-ram-bar').style.width = Math.min(100, d.cognitive_ram_pct) + '%';
    document.getElementById('c2-ham').textContent = d.cognitive_state === 'ACTIVE' ? 'HEARTBEAT_OK' : 'WATCHDOG_ALERT';

    document.getElementById('gov-pid').textContent =
      'Kp=' + d.policy.kp.toFixed(2) + ' Ki=' + d.policy.ki.toFixed(2) + ' Kd=' + d.policy.kd.toFixed(2);
    document.getElementById('gov-weights').textContent =
      d.policy.w_thermal.toFixed(2) + ' / ' + d.policy.w_memory.toFixed(2) + ' / ' +
      d.policy.w_cpu.toFixed(2) + ' / ' + d.policy.w_latency.toFixed(2);
    document.getElementById('gov-poll').textContent = (d.policy.poll_ns / 1e6).toFixed(2) + ' ms';
    document.getElementById('gov-prop').textContent = d.policy.proposal_id;
    document.getElementById('gov-ovcnt').textContent = d.overrule_count;
    document.getElementById('gov-ovhex').textContent = d.overrule_flags_hex;
    document.getElementById('gov-flags').textContent =
      'Active Interlock Flags: ' + (d.overrule_reasons.length ? d.overrule_reasons.join(', ') : 'NONE');

    drawChart('chart-omega', [
      {color: '#ef4444', data: hist.omega},
      {color: '#38bdf8', data: hist.psi1},
      {color: '#a855f7', data: hist.psi2}
    ], [
      {val: 0.45, color: '#f59e0b'},
      {val: 0.70, color: '#f97316'},
      {val: 0.88, color: '#ef4444'}
    ]);

    drawChart('chart-vec', [
      {color: '#f97316', data: hist.it},
      {color: '#22c55e', data: hist.im},
      {color: '#eab308', data: hist.ic},
      {color: '#38bdf8', data: hist.il}
    ], []);

    renderPipelineAndSqlite(d);
  } catch (err) {
    document.getElementById('hdr-sub').textContent = 'Telemetry stream paused: ' + err;
  }
}

setInterval(pollTelemetry, 150);
pollTelemetry();
</script>
</body>
</html>
"""


def decode_overrule_flags(mask: int) -> List[str]:
    table = (
        (0x01, "OMEGA_CRITICAL"),
        (0x02, "AI_HEARTBEAT_STALE"),
        (0x04, "AI_SEQLOCK_TORN"),
        (0x08, "GAIN_OUT_OF_BOUNDS"),
        (0x10, "WEIGHT_INVALID"),
        (0x20, "THERMAL_HARD_LIMIT"),
        (0x40, "NAN_OR_INF"),
        (0x80, "AUDITOR_ROLLBACK"),
    )
    return [name for bit, name in table if (mask & bit) != 0]


class TelemetryEngine:
    """Thread-safe telemetry provider supporting local-sim and live qnx-ssh modes."""

    def __init__(
        self,
        mode: str,
        profile_path: Path,
        ssh_host: str = "127.0.0.1",
        ssh_port: int = 2222,
        ssh_user: str = "root",
        remote_dir: str = "/tmp/sovereign",
    ) -> None:
        self.mode = mode
        self.profile_path = profile_path
        self.ssh_host = ssh_host
        self.ssh_port = ssh_port
        self.ssh_user = ssh_user
        self.remote_dir = remote_dir

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._twin: Optional[DeterministicTwinHarness] = None
        self._last_context = "NOMINAL_STEADY"
        self._worker: Optional[threading.Thread] = None
        self._cached_qnx_snap: Optional[Dict[str, Any]] = None
        self._stream_proc: Optional[subprocess.Popen[str]] = None

        if self.mode == "local-sim":
            self._twin = DeterministicTwinHarness(profile_path=self.profile_path)
            self._twin.step_1ms(100, run_cognitive=True)

    def start_background_ticker(self) -> None:
        if self.mode == "local-sim":
            self._worker = threading.Thread(target=self._sim_loop, name="sim_ticker", daemon=True)
            self._worker.start()
        else:
            self._worker = threading.Thread(target=self._qnx_stream_loop, name="qnx_ssh_stream", daemon=True)
            self._worker.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._stream_proc is not None and self._stream_proc.poll() is None:
            self._stream_proc.terminate()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=1.0)
        with self._lock:
            if self._twin is not None and self._twin.supervisor is not None:
                self._twin.supervisor.close()

    def _sim_loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                if self._twin is not None:
                    self._twin.step_1ms(25, run_cognitive=True)
            self._stop_event.wait(0.05)

    def _qnx_stream_loop(self) -> None:
        """Maintain a single persistent SSH stream to QNX 8.0 for low-latency live polling."""
        stream_script = (
            "export PATH=/proc/boot:/system/bin:/bin:/usr/bin:$PATH; "
            "while true; do "
            "cat /dev/sovereign/fabric 2>/dev/null; "
            "echo '---SPLIT---'; "
            "cat /dev/sovereign/plant 2>/dev/null; "
            "echo '---COGJSON---'; "
            f"(cat {self.remote_dir}/cognitive_state.json 2>/dev/null || echo '{{}}'); "
            "echo ''; "
            "echo '===ENDFRAME==='; "
            "sleep 0.25; "
            "done"
        )
        ssh_args = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "MACs=hmac-sha2-256",
            "-o",
            "ConnectTimeout=6",
            "-p",
            str(self.ssh_port),
            f"{self.ssh_user}@{self.ssh_host}",
            stream_script,
        ]
        default_ident = Path.home() / ".ssh" / "id_ed25519"
        if default_ident.is_file():
            ssh_args[1:1] = ["-i", str(default_ident)]

        while not self._stop_event.is_set():
            try:
                proc = subprocess.Popen(
                    ssh_args,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                )
                self._stream_proc = proc
                frame_lines: List[str] = []
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._stop_event.is_set():
                        break
                    if "===ENDFRAME===" in line:
                        parsed = self._parse_qnx_frame("".join(frame_lines))
                        with self._lock:
                            self._cached_qnx_snap = parsed
                        frame_lines.clear()
                    else:
                        frame_lines.append(line)
                proc.wait(timeout=1.0)
            except Exception as exc:  # noqa: BLE001
                qb.fail_loud("telemetry_dashboard", "qnx_stream_loop", errno.EIO, str(exc))
            if not self._stop_event.is_set():
                self._stop_event.wait(1.0)

    def snapshot(self) -> Dict[str, Any]:
        if self.mode == "local-sim":
            return self._snapshot_local()
        with self._lock:
            if self._cached_qnx_snap is not None:
                return dict(self._cached_qnx_snap)
        return self._snapshot_qnx_ssh()

    def _snapshot_local(self) -> Dict[str, Any]:
        with self._lock:
            assert self._twin is not None
            shm = self._twin.shm
            gov = shm.governance_slot.data
            crit = shm.critical_slot.data
            cog = shm.cognitive_slot.data

            c_crit = gov.cells[qb.SOVEREIGN_CELL_CRITICAL]
            c_cog = gov.cells[qb.SOVEREIGN_CELL_COGNITIVE]
            last_jit = abs(int(crit.telemetry.cycle_actual_ns) - int(crit.telemetry.cycle_target_ns))
            cog_alive = self._twin.supervisor is not None
            ov_flags = int(gov.overrule_flags)

            if int(gov.active_mode) == qb.DETERMINISTIC_SAFE_HOLD:
                self._last_context = "SAFE_HOLD_RECOVERY"
            elif float(c_crit.norm.i_thermal) >= 0.42:
                self._last_context = "THERMAL_DRIFT_WARNING"
            else:
                self._last_context = "NOMINAL_STEADY"

            ai_pipeline: Dict[str, Any] = {}
            sqlite_store: Dict[str, Any] = {"variables": [], "rules": [], "audit_log": []}
            if self._twin.supervisor is not None:
                ai_pipeline = self._twin.supervisor.last_pipeline_state
                sqlite_store = self._twin.supervisor.open_engine.export_snapshot(audit_limit=12)

            return {
                "backend_mode": "local-sim",
                "central_cycles": int(gov.evaluation_count),
                "critical_cycles": int(crit.telemetry.cycle_count),
                "active_mode": int(gov.active_mode),
                "active_mode_name": qb.mode_name(int(gov.active_mode)),
                "omega_global": round(float(gov.omega_global), 5),
                "psi_central": round(float(gov.cells[qb.SOVEREIGN_CELL_CENTRAL].psi_k), 5),
                "psi_critical": round(float(c_crit.psi_k), 5),
                "psi_cognitive": round(float(c_cog.psi_k), 5),
                "norm": {
                    "i_thermal": round(float(c_crit.norm.i_thermal), 5),
                    "i_memory": round(float(c_crit.norm.i_memory), 5),
                    "i_cpu": round(float(c_crit.norm.i_cpu), 5),
                    "i_latency": round(float(c_crit.norm.i_latency), 5),
                },
                "temp_celsius": round(float(crit.telemetry.temp_celsius), 3),
                "temp_slope_c_per_s": round(float(crit.telemetry.temp_gradient_c_per_s), 3),
                "last_jitter_ns": last_jit,
                "max_jitter_ns": int(self._twin.max_crit_jitter_ns),
                "critical_ram_pct": round(
                    100.0 * float(crit.telemetry.mem_used_bytes) / float(max(1, crit.telemetry.mem_quota_bytes)),
                    2,
                ),
                "cognitive_ram_pct": round(
                    100.0 * float(max(12 * 1024 * 1024, cog.telemetry.mem_used_bytes)) / float(128 * 1024 * 1024),
                    2,
                ),
                "cognitive_state": "ACTIVE" if cog_alive else "OFFLINE_STANDBY",
                "semantic_context": self._last_context if cog_alive else "AI_PROCESS_TERMINATED",
                "fault_injection_active": bool(
                    crit.telemetry.status_flags & qb.SOVEREIGN_FLAG_FAULT_INJECTION
                ),
                "overrule_flags": ov_flags,
                "overrule_flags_hex": f"0x{ov_flags:08X}",
                "overrule_reasons": decode_overrule_flags(ov_flags),
                "overrule_count": int(gov.overrule_count),
                "policy": {
                    "kp": round(float(gov.approved_policy.kp), 4),
                    "ki": round(float(gov.approved_policy.ki), 4),
                    "kd": round(float(gov.approved_policy.kd), 4),
                    "w_thermal": round(float(gov.approved_policy.w_thermal), 4),
                    "w_memory": round(float(gov.approved_policy.w_memory), 4),
                    "w_cpu": round(float(gov.approved_policy.w_cpu), 4),
                    "w_latency": round(float(gov.approved_policy.w_latency), 4),
                    "poll_ns": int(gov.approved_policy.noncritical_poll_interval_ns),
                    "proposal_id": int(gov.approved_policy.applied_proposal_id),
                },
                "ai_pipeline": ai_pipeline,
                "sqlite_store": sqlite_store,
            }

    def _ssh_cmd(self, cmd_str: str) -> str:
        full_cmd = (
            "export PATH=/proc/boot:/system/bin:/bin:/usr/bin:/sbin:/usr/sbin:$PATH; "
            f"export LD_LIBRARY_PATH={self.remote_dir}/lib:/proc/boot:/lib:/usr/lib:/lib/dll:/system/lib:/system/lib/dll:$LD_LIBRARY_PATH; "
            "export LD_PRELOAD=libz.so.2; "
            + cmd_str
        )
        ssh_args = [
            "ssh",
            "-n",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=/dev/null",
            "-o",
            "MACs=hmac-sha2-256",
            "-o",
            "ConnectTimeout=6",
            "-p",
            str(self.ssh_port),
            f"{self.ssh_user}@{self.ssh_host}",
            full_cmd,
        ]
        default_ident = Path.home() / ".ssh" / "id_ed25519"
        if default_ident.is_file():
            ssh_args[1:1] = ["-i", str(default_ident)]
        proc = subprocess.run(
            ssh_args,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=15.0,
        )
        if proc.returncode != 0:
            qb.fail_loud("telemetry_dashboard", "ssh_poll", errno.EIO, proc.stderr.strip())
            raise RuntimeError(proc.stderr.strip() or "SSH command failed")
        return proc.stdout

    def _snapshot_qnx_ssh(self) -> Dict[str, Any]:
        raw = self._ssh_cmd(
            "cat /dev/sovereign/fabric && echo '---SPLIT---' && cat /dev/sovereign/plant "
            f"&& echo '---COGJSON---' && (cat {self.remote_dir}/cognitive_state.json 2>/dev/null || echo '{{}}')"
        )
        return self._parse_qnx_frame(raw)

    def _parse_qnx_frame(self, raw: str) -> Dict[str, Any]:
        fab_txt, _, rest_txt = raw.partition("---SPLIT---")
        plant_txt, _, cog_json_txt = rest_txt.partition("---COGJSON---")
        ai_pipeline: Dict[str, Any] = {}
        sqlite_store: Dict[str, Any] = {"variables": [], "rules": [], "audit_log": []}
        if cog_json_txt.strip():
            try:
                parsed_cog = json.loads(cog_json_txt.strip())
                if isinstance(parsed_cog, dict):
                    ai_pipeline = parsed_cog.get("pipeline", {}) if isinstance(parsed_cog.get("pipeline"), dict) else {}
                    sqlite_store = parsed_cog.get("sqlite", sqlite_store) if isinstance(parsed_cog.get("sqlite"), dict) else sqlite_store
            except json.JSONDecodeError as exc:
                qb.fail_loud("telemetry_dashboard", "parse_cognitive_state_json", errno.EPROTO, str(exc))

        def _f(pat: str, src: str, default: float = 0.0) -> float:
            m = re.search(pat, src)
            return float(m.group(1)) if m else default

        def _i(pat: str, src: str, default: int = 0) -> int:
            m = re.search(pat, src)
            return int(m.group(1)) if m else default

        mode_m = re.search(r"active_mode\s*:\s*([A-Z_]+)\s*\((\d+)\)", fab_txt)
        mode_str = mode_m.group(1) if mode_m else "SOVEREIGN_OPTIMAL"
        mode_id = int(mode_m.group(2)) if mode_m else 0

        ov_m = re.search(r"overrule_flags\s*:\s*0x([0-9A-Fa-f]+)", fab_txt)
        ov_flags = int(ov_m.group(1), 16) if ov_m else 0

        c1_m = re.search(
            r"psi_1=([0-9.]+)\s+I_T=([0-9.]+)\s+I_M=([0-9.]+)\s+I_C=([0-9.]+)\s+I_L=([0-9.]+)",
            fab_txt,
        )
        psi_1 = float(c1_m.group(1)) if c1_m else 0.0
        i_t = float(c1_m.group(2)) if c1_m else 0.0
        i_m = float(c1_m.group(3)) if c1_m else 0.0
        i_c = float(c1_m.group(4)) if c1_m else 0.0
        i_l = float(c1_m.group(5)) if c1_m else 0.0

        cog_state_m = re.search(r"COGNITIVE CELL[^\n]*state=([A-Z_]+)", fab_txt)
        cog_state = cog_state_m.group(1) if cog_state_m else "OFFLINE_STANDBY"

        ram_m = re.search(r"ram_used=(\d+)\s*/\s*(\d+)", plant_txt)
        ram_pct = (100.0 * float(ram_m.group(1)) / float(max(1, int(ram_m.group(2))))) if ram_m else 0.0

        return {
            "backend_mode": f"qnx-ssh ({self.ssh_host}:{self.ssh_port})",
            "central_cycles": _i(r"evaluation_cycles\s*:\s*(\d+)", fab_txt),
            "critical_cycles": _i(r"cycle_count\s*:\s*(\d+)", plant_txt),
            "active_mode": mode_id,
            "active_mode_name": mode_str,
            "omega_global": _f(r"omega_global\s*:\s*([0-9.]+)", fab_txt),
            "psi_central": _f(r"psi_0=([0-9.]+)", fab_txt),
            "psi_critical": psi_1,
            "psi_cognitive": _f(r"psi_2=([0-9.]+)", fab_txt),
            "norm": {"i_thermal": i_t, "i_memory": i_m, "i_cpu": i_c, "i_latency": i_l},
            "temp_celsius": _f(r"temp_celsius\s*:\s*([0-9.]+)", plant_txt, 36.0),
            "temp_slope_c_per_s": _f(r"temp_slope\s*:\s*([-0-9.]+)", plant_txt, 0.0),
            "last_jitter_ns": _i(r"last_jitter_ns=(\d+)", plant_txt),
            "max_jitter_ns": _i(r"max_jitter_ns=(\d+)", plant_txt),
            "critical_ram_pct": round(ram_pct, 2),
            "cognitive_ram_pct": 12.5 if cog_state == "ACTIVE" else 0.0,
            "cognitive_state": cog_state,
            "semantic_context": (
                ai_pipeline.get("observer", {}).get("semantic_context", "QNX_LIVE_AGENT")
                if cog_state == "ACTIVE"
                else "OFFLINE_STANDBY"
            ),
            "fault_injection_active": "FAULT_INJECTION_TEST" in plant_txt,
            "overrule_flags": ov_flags,
            "overrule_flags_hex": f"0x{ov_flags:08X}",
            "overrule_reasons": decode_overrule_flags(ov_flags),
            "overrule_count": _i(r"overrule_count\s*:\s*(\d+)", fab_txt),
            "policy": {
                "kp": _f(r"Kp=([0-9.]+)", fab_txt, 1.25),
                "ki": _f(r"Ki=([0-9.]+)", fab_txt, 0.15),
                "kd": _f(r"Kd=([0-9.]+)", fab_txt, 0.05),
                "w_thermal": _f(r"w_T=([0-9.]+)", fab_txt, 0.30),
                "w_memory": _f(r"w_M=([0-9.]+)", fab_txt, 0.20),
                "w_cpu": _f(r"w_C=([0-9.]+)", fab_txt, 0.20),
                "w_latency": _f(r"w_L=([0-9.]+)", fab_txt, 0.30),
                "poll_ns": _i(r"poll_interval_ns=(\d+)", fab_txt, 1_000_000),
                "proposal_id": _i(r"active_proposal_id=(\d+)", fab_txt, 0),
            },
            "ai_pipeline": ai_pipeline,
            "sqlite_store": sqlite_store,
        }

    def trigger_action(self, action: str) -> str:
        if self.mode == "local-sim":
            with self._lock:
                assert self._twin is not None
                if action == "inject_thermal":
                    self._twin.inject_plant_fault(thermal_c=82.5, load_torque=0.90)
                    self._twin.step_1ms(300, run_cognitive=True)
                    return "FAULT_INJECTION_TEST: inject_thermal=82.5 C, inject_load=0.90"
                if action == "inject_bad_ai":
                    p = qb.SovereignPolicyProposal()
                    p.proposal_id = int(time.monotonic_ns() % 1_000_000) + 5000
                    p.proposal_timestamp_ns = self._twin.now_ns
                    p.w_thermal, p.w_memory, p.w_cpu, p.w_latency = 0.55, 0.45, 0.25, 0.20
                    p.blend_alpha = 0.35
                    p.kp, p.ki, p.kd = 42.0, 0.20, 0.05
                    p.recommended_poll_interval_ns = 1_000_000
                    self._twin.bridge.write_cognitive_slot(
                        p, 999, 50_000_000, 50_000_000, 5.0, self._twin.temp_c, 0.0, True
                    )
                    self._twin.step_1ms(10, run_cognitive=False)
                    return "Injected out-of-bounds AI proposal (Kp=42.0, sum(w)=1.45)"
                if action == "simulate_ai_crash":
                    self._twin.supervisor = None
                    self._twin.step_1ms(350, run_cognitive=False)
                    return "Simulated SIGKILL (kill -9) on Zone 2-3 Cognitive Cell"
                if action == "reset_baseline":
                    self._twin.clear_plant_fault()
                    self._twin.temp_c = 36.5
                    self._twin.temp_slope = 0.0
                    if self._twin.supervisor is None:
                        self._twin.supervisor = CognitiveCellSupervisor(
                            bridge=self._twin.bridge,
                            profile_path=self.profile_path,
                            target_hz=20.0,
                        )
                    self._twin.step_1ms(200, run_cognitive=True)
                    return "Cleared faults and restored nominal multi-agent supervision"
                raise ValueError(f"Unknown action '{action}'")

        # Live QNX SSH mode actions
        if action == "inject_thermal":
            self._ssh_cmd("echo 'inject_thermal=82.5;inject_load=0.90' > /dev/sovereign/plant")
            return "Dispatched inject_thermal=82.5;inject_load=0.90 to /dev/sovereign/plant"
        if action == "inject_bad_ai":
            py_cmd = (
                f"import sys; sys.path.insert(0, '{self.remote_dir}/cognitive'); "
                "import qnx_bridge as qb; b = qb.QnxSovereignBridge.connect_qnx(); "
                "p = qb.SovereignPolicyProposal(); p.proposal_id = 88888; "
                "p.w_thermal = 0.55; p.w_memory = 0.45; p.w_cpu = 0.25; p.w_latency = 0.20; "
                "p.blend_alpha = 0.35; p.kp = 42.0; p.ki = 0.2; p.kd = 0.05; p.recommended_poll_interval_ns = 1000000; "
                "b.write_cognitive_slot(p, 1, 50000000, 50000000, 5.0, 40.0, 0.0, True); b.close(mark_offline=False)"
            )
            self._ssh_cmd(f'python3 -c "{py_cmd}"')
            return "Dispatched corrupt AI proposal to /dev/shmem/qnx_sovereign_shm"
        if action == "simulate_ai_crash":
            self._ssh_cmd("slay -9 python3 2>/dev/null || true")
            return "Sent SIGKILL to python3 on QNX target"
        if action == "reset_baseline":
            self._ssh_cmd(
                f"echo 'clear_fault' > /dev/sovereign/plant && "
                f"(pidin | grep -q python3 || (LD_PRELOAD=libz.so.2 python3 {self.remote_dir}/cognitive/run_cognitive_cell.py "
                f"--profile {self.remote_dir}/profiles/robotics_medical.json </dev/null >> {self.remote_dir}/cognitive.log 2>&1 &))"
            )
            return "Cleared /dev/sovereign/plant faults and verified python3 agent running"
        raise ValueError(f"Unknown action '{action}'")

    def _run_remote_sqlite_op(self, kind: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        encoded = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
        py_script = (
            f"import base64, json, sys; sys.path.insert(0, '{self.remote_dir}/cognitive'); "
            "from pathlib import Path; from open_variable_engine import OpenVariableEngine; "
            f"p = json.loads(base64.b64decode('{encoded}').decode('utf-8')); "
            f"eng = OpenVariableEngine(Path('{self.remote_dir}/sovereign_rules.db'), Path('{self.remote_dir}/profiles/open_variables.json')); "
            f"kind = '{kind}'; op = p.get('op', 'upsert'); "
            "res = {}; "
            "res = {'deleted': eng.delete_variable(p['var_key'])} if (kind == 'var' and op == 'delete') else "
            "({'variable': eng.upsert_variable(p['var_key'], float(p['var_value']), str(p.get('var_type','float')), str(p.get('domain_tag','custom')), float(p.get('min_bound',0.0)), float(p.get('max_bound',10.0)), str(p.get('description',''))).to_dict()} if kind == 'var' else "
            "({'deleted': eng.delete_rule(p['rule_id'])} if op == 'delete' else "
            "({'toggled': eng.toggle_rule(p['rule_id'], bool(p.get('enabled', True)))} if op == 'toggle' else "
            "{'rule': eng.upsert_rule(p['rule_id'], str(p.get('rule_name', p['rule_id'])), str(p['condition_expr']), str(p['target_param']), float(p['adjustment_delta']), int(p.get('priority', 80)), bool(p.get('enabled', True)), action_mode=str(p.get('action_mode', 'ADD'))).to_dict()}))); "
            "eng.close(); print(json.dumps(res))"
        )
        out = self._ssh_cmd(f'python3 -c "{py_script}" </dev/null')
        return json.loads(out.strip().splitlines()[-1])

    def mutate_variable(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        op = str(payload.get("op", "upsert"))
        if self.mode == "local-sim":
            with self._lock:
                if self._twin is None or self._twin.supervisor is None:
                    raise RuntimeError("Cognitive supervisor offline")
                eng = self._twin.supervisor.open_engine
                if op == "delete":
                    return {"deleted": eng.delete_variable(str(payload["var_key"]))}
                rec = eng.upsert_variable(
                    var_key=str(payload["var_key"]),
                    var_value=float(payload["var_value"]),
                    var_type=str(payload.get("var_type", "float")),
                    domain_tag=str(payload.get("domain_tag", "custom")),
                    min_bound=float(payload.get("min_bound", 0.0)),
                    max_bound=float(payload.get("max_bound", 10.0)),
                    description=str(payload.get("description", "")),
                )
                return {"variable": rec.to_dict()}
        return self._run_remote_sqlite_op("var", payload)

    def mutate_rule(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        op = str(payload.get("op", "upsert"))
        if self.mode == "local-sim":
            with self._lock:
                if self._twin is None or self._twin.supervisor is None:
                    raise RuntimeError("Cognitive supervisor offline")
                eng = self._twin.supervisor.open_engine
                if op == "delete":
                    return {"deleted": eng.delete_rule(str(payload["rule_id"]))}
                if op == "toggle":
                    return {"toggled": eng.toggle_rule(str(payload["rule_id"]), bool(payload.get("enabled", True)))}
                rec = eng.upsert_rule(
                    rule_id=str(payload["rule_id"]),
                    rule_name=str(payload.get("rule_name", payload["rule_id"])),
                    condition_expr=str(payload["condition_expr"]),
                    target_param=str(payload["target_param"]),
                    adjustment_delta=float(payload["adjustment_delta"]),
                    priority=int(payload.get("priority", 80)),
                    enabled=bool(payload.get("enabled", True)),
                    action_mode=str(payload.get("action_mode", "ADD")),
                )
                return {"rule": rec.to_dict()}
        return self._run_remote_sqlite_op("rule", payload)


def make_handler_class(engine: TelemetryEngine) -> type[BaseHTTPRequestHandler]:
    index_html_path = WORKSPACE_ROOT / "index.html"

    class DashboardHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            # Suppress noisy per-poll HTTP access logs to keep terminal clean
            _ = (fmt, args)

        def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/" or self.path.startswith("/?") or self.path.startswith("/index.html"):
                if index_html_path.is_file():
                    body = index_html_path.read_bytes()
                else:
                    body = DASHBOARD_HTML.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path.startswith("/api/telemetry"):
                try:
                    snap = engine.snapshot()
                    self._send_json(HTTPStatus.OK, snap)
                except Exception as exc:  # noqa: BLE001
                    qb.fail_loud("telemetry_dashboard", "GET /api/telemetry", errno.EIO, str(exc))
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            try:
                length = int(self.headers.get("Content-Length", "0"))
                req_body = json.loads(self.rfile.read(length).decode("utf-8"))
                if self.path in ("/api/inject", "/api/action"):
                    act_name = str(req_body.get("action", ""))
                    detail = engine.trigger_action(act_name)
                    self._send_json(HTTPStatus.OK, {"ok": True, "action": act_name, "detail": detail})
                    return
                if self.path == "/api/variables":
                    result = engine.mutate_variable(req_body)
                    self._send_json(HTTPStatus.OK, {"ok": True, **result})
                    return
                if self.path == "/api/rules":
                    result = engine.mutate_rule(req_body)
                    self._send_json(HTTPStatus.OK, {"ok": True, **result})
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except Exception as exc:  # noqa: BLE001
                qb.fail_loud("telemetry_dashboard", f"POST {self.path}", errno.EINVAL, str(exc))
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})

    return DashboardHandler


def run_self_test(profile_path: Path) -> int:
    """Start server on an ephemeral port, validate '/' and '/api/telemetry' + actions, and exit 0."""
    engine = TelemetryEngine(mode="local-sim", profile_path=profile_path)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler_class(engine))
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        base_url = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base_url}/", timeout=3.0) as html_resp:
            html_text = html_resp.read().decode("utf-8")
        if ("stress-canvas" not in html_text and "chart-omega" not in html_text) or "Inject Thermal Ramp" not in html_text:
            qb.fail_loud("telemetry_dashboard", "self_test_html", errno.EPROTO, "HTML UI panels missing")
            return 1

        with urllib.request.urlopen(f"{base_url}/api/telemetry", timeout=3.0) as api_resp:
            telem = json.loads(api_resp.read().decode("utf-8"))

        required_keys = (
            "active_mode",
            "active_mode_name",
            "omega_global",
            "psi_critical",
            "norm",
            "overrule_flags_hex",
            "policy",
            "ai_pipeline",
            "sqlite_store",
        )
        missing = [k for k in required_keys if k not in telem]
        if missing:
            qb.fail_loud("telemetry_dashboard", "self_test_json", errno.EPROTO, f"Missing keys: {missing}")
            return 1

        # Verify POST /api/variables and POST /api/rules SQLite WAL hot-reload
        var_req = urllib.request.Request(
            f"{base_url}/api/variables",
            data=json.dumps({"op": "upsert", "var_key": "self_test_margin", "var_value": 0.85, "domain_tag": "test"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(var_req, timeout=3.0) as v_resp:
            v_json = json.loads(v_resp.read().decode("utf-8"))
        if not v_json.get("ok"):
            qb.fail_loud("telemetry_dashboard", "self_test_variables", errno.EPROTO, str(v_json))
            return 1

        rule_req = urllib.request.Request(
            f"{base_url}/api/rules",
            data=json.dumps({
                "op": "upsert",
                "rule_id": "R99_SELF_TEST",
                "condition_expr": "self_test_margin >= 0.5 AND temp_c > 0",
                "target_param": "kp",
                "action_mode": "CLAMP_MAX",
                "adjustment_delta": 3.0,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(rule_req, timeout=3.0) as r_resp:
            r_json = json.loads(r_resp.read().decode("utf-8"))
        if not r_json.get("ok"):
            qb.fail_loud("telemetry_dashboard", "self_test_rules", errno.EPROTO, str(r_json))
            return 1

        # Verify live POST /api/inject Deterministic Overrule trigger
        act_req = urllib.request.Request(
            f"{base_url}/api/inject",
            data=json.dumps({"action": "inject_bad_ai"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(act_req, timeout=3.0) as act_resp:
            act_json = json.loads(act_resp.read().decode("utf-8"))
        if not act_json.get("ok"):
            qb.fail_loud("telemetry_dashboard", "self_test_action", errno.EPROTO, str(act_json))
            return 1

        with urllib.request.urlopen(f"{base_url}/api/telemetry", timeout=3.0) as post_resp:
            post_telem = json.loads(post_resp.read().decode("utf-8"))
        if post_telem.get("active_mode_name") != "DETERMINISTIC_SAFE_HOLD":
            qb.fail_loud(
                "telemetry_dashboard",
                "self_test_overrule",
                errno.EPROTO,
                f"Expected DETERMINISTIC_SAFE_HOLD after bad AI action, got {post_telem.get('active_mode_name')}",
            )
            return 1

        print(
            f"[PASS] [TELEMETRY_DASHBOARD] Self-test verified HTML5 Canvas UI, /api/telemetry schema, "
            f"and /api/action Overrule on ephemeral port {port}"
        )
        return 0
    finally:
        server.shutdown()
        server.server_close()
        engine.stop()


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="QNX Sovereign Multi-Variable Fabric — Offline HTML5 Telemetry Visualizer"
    )
    parser.add_argument(
        "--mode",
        choices=("local-sim", "qnx-ssh"),
        default="local-sim",
        help="Telemetry source: 'local-sim' or 'qnx-ssh' (default: local-sim)",
    )
    parser.add_argument("--host", default="0.0.0.0", help="HTTP bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8080, help="HTTP server port (default: 8080)")
    parser.add_argument("--ssh-host", default="127.0.0.1", help="QNX QEMU SSH host (default: 127.0.0.1)")
    parser.add_argument("--ssh-port", type=int, default=2222, help="QNX QEMU SSH port (default: 2222)")
    parser.add_argument("--ssh-user", default="root", help="QNX QEMU SSH user (default: root)")
    parser.add_argument(
        "--profile",
        type=Path,
        default=WORKSPACE_ROOT / "profiles" / "robotics_medical.json",
        help="Domain profile JSON for local-sim cognitive agents",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run automated ephemeral HTTP + JSON schema + overrule self-test and exit",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if args.self_test:
        return run_self_test(args.profile.resolve())

    engine = TelemetryEngine(
        mode=str(args.mode),
        profile_path=args.profile.resolve(),
        ssh_host=str(args.ssh_host),
        ssh_port=int(args.ssh_port),
        ssh_user=str(args.ssh_user),
    )
    engine.start_background_ticker()
    server = ThreadingHTTPServer((str(args.host), int(args.port)), make_handler_class(engine))
    print(
        f"[TELEMETRY_DASHBOARD] Serving 5-tab Autonomous AI Console at http://{args.host}:{args.port} "
        f"(mode={args.mode})"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[TELEMETRY_DASHBOARD] Shutting down cleanly...")
    finally:
        server.shutdown()
        server.server_close()
        engine.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
