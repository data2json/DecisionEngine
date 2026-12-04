"""Offline-ready Workbench UI served directly from FastAPI at /ui."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, Response

router = APIRouter(tags=["workbench"])
_WORKBENCH_CSS = (Path(__file__).with_name("static") / "workbench.css").read_text(encoding="utf-8")

WORKBENCH_HTML = """<!doctype html>
<html lang="en" class="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>DecisionEngine Workbench</title>
  <link rel="stylesheet" href="/ui/workbench.css" />
  <style>
    * { scrollbar-width: thin; scrollbar-color: #334155 #090d16; }
    *::-webkit-scrollbar { width: 8px; height: 8px; }
    *::-webkit-scrollbar-track { background: #090d16; }
    *::-webkit-scrollbar-thumb { background: #334155; border-radius: 9999px; border: 2px solid #090d16; }
    *::-webkit-scrollbar-thumb:hover { background: #475569; }
    *::-webkit-scrollbar-corner { background: transparent; }
    textarea { resize: none; field-sizing: content; max-height: 360px; overflow-y: auto; }
    .tabular-nums { font-variant-numeric: tabular-nums; }
  </style>
</head>
<body class="bg-[#090d16] text-slate-100 min-h-screen font-sans antialiased">
  <header class="border-b border-slate-800 bg-slate-900/90 backdrop-blur sticky top-0 z-30">
    <div class="w-full px-4 py-3 flex items-center justify-between gap-4">
      <div class="flex items-center gap-3">
        <span class="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 font-bold text-sm shadow-sm">DE</span>
        <div>
          <h1 class="text-sm font-semibold leading-tight tracking-tight">DecisionEngine Workbench</h1>
          <p class="text-xs text-slate-400">Single-pass FP8 structured decision inference</p>
        </div>
      </div>

      <div class="flex items-center gap-2.5">
        <!-- Compact API Key Popover -->
        <div class="relative">
          <button id="api-key-btn" type="button" onclick="toggleApiKeyPopover()"
                  class="inline-flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-full bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition">
            <span id="api-key-dot" class="h-1.5 w-1.5 rounded-full bg-slate-500"></span>
            <span>API Key</span>
          </button>
          <div id="api-key-popover" class="hidden absolute right-0 mt-2 w-72 bg-slate-900 border border-slate-700 rounded-xl p-3.5 shadow-2xl z-40 space-y-2.5">
            <div class="flex items-center justify-between">
              <span class="text-xs font-medium text-slate-200">X-API-Key Header</span>
              <button type="button" onclick="toggleApiKeyPopover(false)" class="text-xs text-slate-400 hover:text-slate-200">×</button>
            </div>
            <div class="relative flex items-center">
              <input id="api-key-input" type="password" placeholder="Optional bearer / API key"
                     class="w-full bg-slate-950 border border-slate-700 rounded-md pl-2.5 pr-8 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
                     oninput="updateApiKey(this.value)" />
              <button type="button" onclick="toggleKeyVisibility()" title="Show/hide key"
                      class="absolute right-2 text-[11px] text-slate-400 hover:text-slate-200">👁</button>
            </div>
            <div class="flex items-center justify-between text-[11px] text-slate-400">
              <span>Stored in localStorage</span>
              <button type="button" onclick="clearApiKey()" class="text-rose-400 hover:text-rose-300">Clear</button>
            </div>
          </div>
        </div>

        <span id="health-badge" class="text-xs px-2.5 py-1 rounded-full bg-slate-800 text-slate-300 border border-slate-700">Checking...</span>
      </div>
    </div>

    <nav class="w-full px-4 flex gap-6 text-xs border-t border-slate-800/70">
      <button onclick="showTab('cascades')" data-tab="cascades" class="tab-btn py-2.5 border-b-2 border-indigo-500 text-white font-medium">Pipelines</button>
      <button onclick="showTab('playground')" data-tab="playground" class="tab-btn py-2.5 border-b-2 border-transparent text-slate-400 hover:text-slate-200">Playground</button>
      <button onclick="showTab('tools')" data-tab="tools" class="tab-btn py-2.5 border-b-2 border-transparent text-slate-400 hover:text-slate-200">Tools</button>
      <button onclick="showTab('reviews')" data-tab="reviews" class="tab-btn py-2.5 border-b-2 border-transparent text-slate-400 hover:text-slate-200">Review Queue</button>
      <button onclick="showTab('jobs')" data-tab="jobs" class="tab-btn py-2.5 border-b-2 border-transparent text-slate-400 hover:text-slate-200">Jobs &amp; Audit</button>
      <button onclick="showTab('registry')" data-tab="registry" class="tab-btn py-2.5 border-b-2 border-transparent text-slate-400 hover:text-slate-200">Models</button>
      <button onclick="showTab('eval')" data-tab="eval" class="tab-btn py-2.5 border-b-2 border-transparent text-slate-400 hover:text-slate-200">Eval Samples</button>
    </nav>
  </header>

  <main class="w-full px-4 py-5">
    <!-- PLAYGROUND -->
    <section id="tab-playground" class="tab-panel hidden flex flex-col lg:flex-row gap-4 lg:gap-0 lg:h-[calc(100vh-8.25rem)]">
      <!-- LEFT: REQUEST -->
      <div id="pg-left" style="flex-basis: 44%" class="flex flex-col bg-[#0f1523] border border-white/[0.06] rounded-xl overflow-hidden min-h-0 lg:min-w-[420px]">
        <!-- Header Bar -->
        <div class="px-5 py-2.5 border-b border-slate-800 flex items-center justify-between gap-2 shrink-0 h-12">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Request</h2>
          <button type="button" onclick="copyCurl()" class="text-[11px] px-2.5 py-1 rounded-md bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition">Copy cURL</button>
        </div>

        <!-- Un-truncated Model & Schema Sub-Row -->
        <div class="px-5 py-2 border-b border-slate-800/80 bg-slate-950/40 grid grid-cols-1 sm:grid-cols-2 gap-2.5 shrink-0">
          <div class="flex items-center gap-2 min-w-0">
            <span class="text-[11px] font-medium text-slate-400 shrink-0">Model</span>
            <select id="model-select" title="Active model" class="flex-1 min-w-0 bg-slate-950 border border-slate-700 rounded-md px-2.5 py-1 text-xs text-slate-100 focus:outline-none focus:border-indigo-500">
              <option value="">Default Model</option>
            </select>
          </div>
          <div class="flex items-center gap-2 min-w-0">
            <span class="text-[11px] font-medium text-slate-400 shrink-0">Schema</span>
            <select id="schema-select" onchange="loadSelectedSchema()" class="flex-1 min-w-0 bg-slate-950 border border-slate-700 rounded-md px-2.5 py-1 text-xs text-slate-100 focus:outline-none focus:border-indigo-500">
              <option value="">Custom Fields</option>
            </select>
          </div>
        </div>

        <!-- Scrollable Form Body -->
        <div class="p-5 space-y-4 overflow-y-auto flex-1 min-h-0">
          <!-- State Input with Plain Text / Valid JSON indicator -->
          <div>
            <div class="flex items-center justify-between mb-1.5">
              <label class="text-xs font-medium text-slate-300">State</label>
              <div class="flex items-center gap-1.5">
                <span id="state-mode-badge" class="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">Plain Text</span>
                <button id="state-format-btn" type="button" onclick="formatStateJson()" class="hidden text-[10px] px-1.5 py-0.5 rounded bg-indigo-950 hover:bg-indigo-900 text-indigo-300 border border-indigo-800">Format</button>
              </div>
            </div>
            <textarea id="state-input" rows="3" oninput="updateStateBadge()" class="w-full bg-slate-950 border border-slate-700/90 rounded-lg p-3 text-sm text-slate-100 focus:outline-none focus:border-indigo-500">Customer ordered a laptop that arrived with a cracked screen and requested a full refund within 3 days of delivery.</textarea>
          </div>

          <!-- Dynamic Questions Builder -->
          <div class="space-y-2.5">
            <div class="flex items-center justify-between">
              <label class="text-xs font-medium text-slate-300">Questions</label>
              <div class="flex items-center gap-1.5">
                <button type="button" onclick="addQuestion('noul')" title="Binary Yes/No probability (noul)" class="text-[11px] px-2 py-1 rounded-md bg-indigo-950/80 hover:bg-indigo-900/80 text-indigo-200 border border-indigo-800/80">+ Binary</button>
                <button type="button" onclick="addQuestion('choice')" title="Categorical options with criteria" class="text-[11px] px-2 py-1 rounded-md bg-emerald-950/60 hover:bg-emerald-900/60 text-emerald-200 border border-emerald-800/70">+ Choice</button>
                <button type="button" onclick="addQuestion('score')" title="Ordinal score scale (0..N)" class="text-[11px] px-2 py-1 rounded-md bg-amber-950/60 hover:bg-amber-900/60 text-amber-200 border border-amber-800/70">+ Score</button>
              </div>
            </div>
            <div id="questions-builder" class="space-y-2.5"></div>
          </div>

          <!-- Compact Image Dropzone -->
          <div>
            <label class="block text-xs font-medium text-slate-300 mb-1.5">Optional Image</label>
            <div id="dropzone" onclick="document.getElementById('image-file').click()"
                 ondragover="event.preventDefault(); this.classList.add('border-indigo-500')"
                 ondragleave="this.classList.remove('border-indigo-500')"
                 ondrop="handleImageDrop(event)"
                 class="border border-dashed border-slate-700 hover:border-slate-500 rounded-lg py-2 px-3 bg-slate-950/60 cursor-pointer flex items-center justify-between gap-3 transition">
              <div id="image-preview-area" class="flex items-center gap-2.5 text-xs text-slate-300">
                <span>Drop an image or click to attach (PNG/JPG/WebP)</span>
              </div>
              <button id="clear-image-btn" type="button" onclick="event.stopPropagation(); clearImage()" class="hidden text-xs px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200">Remove</button>
              <input id="image-file" type="file" accept="image/*" class="hidden" onchange="handleImageSelect(this.files[0])" />
            </div>
          </div>

          <!-- Collapsible Raw JSON -->
          <details id="advanced-json-details" class="border-t border-slate-800 pt-3">
            <summary class="text-xs text-slate-300 cursor-pointer hover:text-white select-none">Advanced: Raw Questions JSON</summary>
            <div class="mt-2 space-y-1.5">
              <textarea id="questions-json-raw" rows="6" oninput="syncFromRawJson()" class="w-full bg-slate-950 border border-slate-700 rounded-lg p-2.5 text-xs font-mono text-slate-200 focus:outline-none focus:border-indigo-500"></textarea>
              <div id="json-error-msg" class="text-[11px] text-rose-400 hidden"></div>
            </div>
          </details>
        </div>

        <!-- Sticky Action Footer -->
        <div class="px-5 py-3 border-t border-white/[0.06] bg-[#0f1523] flex gap-2.5 shrink-0">
          <button id="btn-sync" onclick="runDecision('/predict')" class="flex-[7] bg-indigo-600 hover:bg-indigo-500 text-white font-medium py-2 px-4 rounded-lg text-sm flex items-center justify-center gap-2 transition">
            <span>Run Sync</span>
            <kbd class="text-[11px] px-1.5 py-0.5 rounded bg-black/25 text-white/90 font-mono">⌘↵</kbd>
          </button>
          <button id="btn-async" onclick="runDecision('/jobs')" title="Enqueue into PostgreSQL SKIP LOCKED GPU worker queue" class="flex-[3] bg-[#161e2e] hover:bg-slate-800 text-slate-200 font-medium py-2 px-3 rounded-lg text-xs border border-white/[0.08] transition">Enqueue Async</button>
        </div>
      </div>

      <!-- RESIZE HANDLE -->
      <div id="pg-resizer" title="Drag to resize panes" class="hidden lg:flex items-center justify-center w-3 cursor-col-resize group shrink-0 select-none">
        <div class="w-1 h-12 rounded-full bg-white/10 group-hover:bg-indigo-500 transition"></div>
      </div>

      <!-- RIGHT: DECISION DISTRIBUTION -->
      <div id="pg-right" style="flex-basis: 56%" class="flex flex-col bg-[#0f1523] border border-white/[0.06] rounded-xl overflow-hidden min-h-0 min-w-0">
        <!-- Header Bar with Segmented View / Chart Type Radio -->
        <div class="px-5 py-2.5 border-b border-slate-800 flex items-center justify-between gap-2 shrink-0 h-12">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Decision Distribution</h2>
          <div id="right-view-toggle" class="hidden inline-flex items-center rounded-lg bg-slate-950 p-0.5 border border-slate-800 text-[11px]" role="radiogroup" aria-label="Chart display mode">
            <label class="cursor-pointer"><input type="radio" name="chart-mode" value="bars" checked onchange="setRightView('bars')" class="sr-only" /><span id="seg-bars" class="inline-block px-2 py-1 rounded-md bg-slate-800 text-white font-medium">Bars</span></label>
            <label class="cursor-pointer"><input type="radio" name="chart-mode" value="donut" onchange="setRightView('donut')" class="sr-only" /><span id="seg-donut" class="inline-block px-2 py-1 rounded-md text-slate-400 hover:text-slate-200">Pie + Stats</span></label>
            <label class="cursor-pointer"><input type="radio" name="chart-mode" value="radar" onchange="setRightView('radar')" class="sr-only" /><span id="seg-radar" class="inline-block px-2 py-1 rounded-md text-slate-400 hover:text-slate-200">Radar</span></label>
            <label class="cursor-pointer"><input type="radio" name="chart-mode" value="json" onchange="setRightView('json')" class="sr-only" /><span id="seg-json" class="inline-block px-2 py-1 rounded-md text-slate-400 hover:text-slate-200">JSON</span></label>
          </div>
        </div>

        <!-- Telemetry Strip (visible after run) -->
        <div id="telemetry-strip" class="hidden px-5 py-2 border-b border-slate-800/80 bg-slate-950/40 flex items-center justify-between gap-2 text-[11px] shrink-0">
          <div class="flex items-center gap-3 font-mono text-slate-300 truncate">
            <span id="tel-model" class="text-indigo-300"></span>
            <span class="text-slate-600">·</span>
            <span id="tel-latency"></span>
            <span class="text-slate-600">·</span>
            <span id="tel-fields" class="text-slate-400"></span>
          </div>
          <button type="button" onclick="copyResponseJson()" class="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 shrink-0">Copy JSON</button>
        </div>

        <!-- Scrollable Output Body -->
        <div class="p-5 overflow-y-auto flex-1 min-h-0 flex flex-col">
          <!-- Centered Empty State -->
          <div id="empty-state" class="flex-1 flex flex-col items-center justify-center text-center px-6 py-12 space-y-2">
            <div class="h-10 w-10 rounded-xl bg-slate-800/80 border border-slate-700 flex items-center justify-center text-indigo-400 font-mono text-sm">P(y)</div>
            <p class="text-sm font-medium text-slate-200">Ready for single-pass inference</p>
            <p class="text-xs text-slate-400 max-w-xs">Configure your state and questions on the left, then press <kbd class="px-1.5 py-0.5 rounded bg-slate-800 text-slate-200 font-mono">⌘↵</kbd> to inspect calibrated decision distributions.</p>
          </div>

          <!-- Distribution Cards -->
          <div id="answers-view" class="hidden space-y-3 text-sm"></div>

          <!-- Raw JSON View -->
          <pre id="raw-json" class="hidden bg-slate-950 border border-slate-800 rounded-lg p-3.5 text-xs font-mono overflow-auto flex-1 text-slate-200"></pre>
        </div>
      </div>
    </section>

    <!-- CASCADES -->
    <section id="tab-cascades" class="tab-panel flex flex-col lg:flex-row gap-4 lg:gap-0 lg:h-[calc(100vh-8.25rem)]">
      <!-- LEFT: CASCADE BUILDER -->
      <div id="cs-left" style="flex-basis: 50%" class="flex flex-col bg-slate-900 border border-slate-800 rounded-xl overflow-hidden min-h-0 min-w-0">
        <div class="px-5 py-2.5 border-b border-slate-800 flex items-center justify-between gap-2 shrink-0 h-12">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Pipeline Builder</h2>
          <div class="flex items-center gap-1.5">
            <button type="button" onclick="newBlankPipeline()" class="text-[11px] px-2.5 py-1 rounded-md bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700">+ New</button>
            <button type="button" onclick="loadIpCascadePreset()" class="text-[11px] px-2.5 py-1 rounded-md bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700">IP Triage Preset</button>
          </div>
        </div>

        <div class="p-5 space-y-4 overflow-y-auto flex-1 min-h-0">
          <!-- Load Saved Pipeline & Version Controls -->
          <div class="p-3 rounded-lg bg-[#161e2e] border border-white/[0.08] space-y-2.5">
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label class="block text-[11px] font-medium text-slate-400 mb-1">Load Saved Pipeline</label>
                <div class="flex gap-1.5">
                  <select id="pipeline-picker" onchange="onPipelinePickerChange()" class="flex-1 min-w-0 bg-[#090d16] border border-white/[0.1] rounded-md px-2.5 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"></select>
                  <button type="button" onclick="refreshSavedGraphs()" title="Refresh saved pipelines" class="px-2 py-1.5 rounded-md bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs border border-slate-700">↻</button>
                </div>
              </div>
              <div>
                <label class="block text-[11px] font-medium text-slate-400 mb-1">Pipeline Name (for Save)</label>
                <input id="pipeline-name-input" type="text" oninput="updatePipelineName(this.value)" placeholder="e.g. soc_ip_triage" class="w-full bg-[#090d16] border border-white/[0.1] rounded-md px-2.5 py-1.5 text-xs font-mono text-slate-100 focus:outline-none focus:border-indigo-500" />
              </div>
            </div>
            <div id="cascade-versions-bar" class="space-y-1.5 text-xs"></div>
          </div>

          <div>
            <label class="block text-xs font-medium text-slate-300 mb-1.5">Input State</label>
            <textarea id="cascade-state-input" rows="2" class="w-full bg-slate-950 border border-slate-700/90 rounded-lg p-3 text-sm text-slate-100 focus:outline-none focus:border-indigo-500">Suspicious login attempt from 185.220.101.4 on admin account #4821.</textarea>
          </div>

          <div class="space-y-2.5">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <label class="text-xs font-medium text-slate-300">Pipeline Steps</label>
              <div class="flex flex-wrap items-center gap-1">
                <span id="cascade-tools-badge" class="text-[11px] text-slate-300 font-mono mr-1"></span>
                <button type="button" onclick="addCascadeNode('extract')" class="text-[11px] px-2 py-0.5 rounded bg-cyan-950/70 hover:bg-cyan-900/70 text-cyan-200 border border-cyan-800/70">+ Extract</button>
                <button type="button" onclick="addCascadeNode('decision')" class="text-[11px] px-2 py-0.5 rounded bg-indigo-950/80 hover:bg-indigo-900/80 text-indigo-200 border border-indigo-800/80">+ Decision</button>
                <button type="button" onclick="addCascadeNode('tool')" class="text-[11px] px-2 py-0.5 rounded bg-amber-950/60 hover:bg-amber-900/60 text-amber-200 border border-amber-800/70">+ Tool</button>
                <button type="button" onclick="addCascadeNode('review')" class="text-[11px] px-2 py-0.5 rounded bg-rose-950/60 hover:bg-rose-900/60 text-rose-200 border border-rose-800/70">+ Review</button>
                <button type="button" onclick="addCascadeNode('stop')" class="text-[11px] px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700">+ Stop</button>
              </div>
            </div>
            <div id="cascade-steps-view" class="space-y-2.5"></div>
          </div>

          <details class="border-t border-slate-800 pt-3">
            <summary class="text-xs text-slate-300 cursor-pointer hover:text-white select-none">Import from .de DSL</summary>
            <div class="mt-2 space-y-2">
              <textarea id="cascade-dsl-input" rows="8" placeholder="pipeline my_flow&#10;  extract ip = ip&#10;  decide triage:&#10;    is_risky? &quot;Is this risky?&quot;&#10;  when decisions.triage.is_risky == &quot;yes&quot; -> tool lookup_ip(ip=extracted.ip)" class="w-full bg-slate-950 border border-slate-700 rounded-lg p-2.5 text-xs font-mono text-slate-200 focus:outline-none focus:border-indigo-500"></textarea>
              <button type="button" onclick="compileDslToPipeline()" class="px-3 py-1.5 rounded-md bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium">Compile .de → Pipeline</button>
            </div>
          </details>
        </div>

        <div class="px-5 py-3 border-t border-white/[0.1] bg-[#0f1523] shadow-[0_-8px_20px_rgba(0,0,0,0.45)] flex gap-2.5 shrink-0 z-10">
          <button onclick="runCascade()" class="flex-[7] bg-indigo-600 hover:bg-indigo-500 text-white font-medium py-2 px-4 rounded-lg text-sm transition">Run Pipeline</button>
          <button onclick="saveCascadeGraph()" class="flex-[3] bg-[#1a1e2c] hover:bg-slate-700 text-slate-100 font-medium py-2 px-3 rounded-lg text-xs border border-white/[0.1] transition">Save New Version</button>
        </div>
      </div>

      <!-- RESIZE HANDLE -->
      <div id="cs-resizer" title="Drag to resize panes" class="hidden lg:flex items-center justify-center w-3 cursor-col-resize group shrink-0 select-none">
        <div class="w-1 h-12 rounded-full bg-slate-800 group-hover:bg-indigo-500 transition"></div>
      </div>

      <!-- RIGHT: CASCADE TRACE -->
      <div id="cs-right" style="flex-basis: 50%" class="flex flex-col bg-slate-900 border border-slate-800 rounded-xl overflow-hidden min-h-0 min-w-0">
        <div class="px-5 py-2.5 border-b border-slate-800 flex items-center justify-between gap-2 shrink-0 h-12">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Execution Trace</h2>
          <span id="cascade-telemetry" class="text-xs font-mono text-slate-300"></span>
        </div>
        <div id="cascade-trace-view" class="p-5 overflow-y-auto flex-1 min-h-0 space-y-3">
          <div class="h-full flex flex-col items-center justify-center text-center px-6 py-12 space-y-2">
            <div class="h-10 w-10 rounded-xl bg-slate-800/80 border border-slate-700 flex items-center justify-center text-cyan-400 font-mono text-sm">DAG</div>
            <p class="text-sm font-medium text-slate-200">Deterministic Extract → Decision → Tool Pipeline</p>
            <p class="text-xs text-slate-400 max-w-xs">Click <b>Run Pipeline</b> to execute the pipeline and inspect extracted entities, tool outputs, and calibrated decisions at each hop.</p>
          </div>
        </div>
      </div>
    </section>

    <!-- TOOLS REGISTRY & TESTER -->
    <section id="tab-tools" class="tab-panel hidden grid grid-cols-1 lg:grid-cols-2 gap-5">
      <div class="bg-[#0f1523] border border-white/[0.07] rounded-xl p-5 space-y-4">
        <div class="flex items-center justify-between gap-2">
          <div>
            <div class="flex items-center gap-2">
              <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Code-Defined Tools</h2>
              <span id="tools-count-badge" class="text-[10px] font-mono px-2 py-0.5 rounded-full bg-[#1a1e2c] text-slate-300 border border-white/[0.08]">0 tools</span>
            </div>
            <p class="text-[11px] text-slate-400 mt-0.5">Registered via <code class="font-mono text-indigo-300">@tool</code> in Python (<code class="font-mono text-slate-300">DECISION_TOOL_MODULES</code>).</p>
          </div>
          <button onclick="refreshToolsTab()" class="text-xs text-indigo-400 hover:underline">Refresh</button>
        </div>
        <input id="tools-search" type="text" oninput="renderToolsCatalog()" placeholder="Filter by name, param, or module..." class="w-full bg-[#090d16] border border-white/[0.1] rounded-md px-2.5 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500" />
        <div id="tools-catalog" class="space-y-2 text-xs"></div>
      </div>

      <div class="bg-[#0f1523] border border-white/[0.07] rounded-xl p-5 space-y-4">
        <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Live Tool Tester</h2>
        <div class="space-y-3 text-xs">
          <div>
            <label class="block text-slate-300 mb-1">Tool</label>
            <select id="tool-test-name" onchange="onToolSelectChange(this.value)" class="w-full bg-[#090d16] border border-white/[0.1] rounded-md px-2.5 py-1.5 font-mono text-slate-100 focus:outline-none focus:border-indigo-500"></select>
          </div>
          <div>
            <div class="flex items-center justify-between mb-1">
              <label class="text-slate-300">Params (JSON)</label>
              <button type="button" onclick="formatToolParams()" class="text-[11px] text-indigo-400 hover:underline">Format JSON</button>
            </div>
            <textarea id="tool-test-params" rows="5" class="w-full bg-[#090d16] border border-white/[0.1] rounded-md p-2.5 font-mono text-xs text-slate-100 focus:outline-none focus:border-indigo-500 resize-y">{
  "ip": "185.220.101.4"
}</textarea>
          </div>
          <div class="flex items-center justify-end gap-2">
            <button type="button" onclick="document.getElementById('tool-test-output').innerHTML='<span class=\'text-slate-500\'>Cleared.</span>'; document.getElementById('tool-test-meta').textContent='';" class="px-3 py-1.5 rounded-md bg-[#1a1e2c] hover:bg-slate-700 text-slate-200 border border-white/[0.08]">Clear</button>
            <button type="button" onclick="runToolTest()" class="px-4 py-1.5 rounded-md bg-indigo-600 hover:bg-indigo-500 text-white font-medium">Run Tool</button>
          </div>
        </div>
        <div class="rounded-lg bg-[#090d16] border border-white/[0.08] overflow-hidden">
          <div class="px-3 py-1.5 border-b border-white/[0.06] flex items-center justify-between text-[11px] bg-[#131620]">
            <span id="tool-test-meta" class="font-mono text-slate-400">Ready</span>
            <button type="button" onclick="copyToolOutput()" class="text-indigo-400 hover:underline">Copy JSON</button>
          </div>
          <pre id="tool-test-output" class="p-3 text-xs font-mono text-slate-200 overflow-auto min-h-[220px] max-h-96"><span class="text-slate-500">Run a tool test to inspect its JSON output.</span></pre>
        </div>
      </div>
    </section>

    <!-- REVIEW QUEUE -->
    <section id="tab-reviews" class="tab-panel hidden space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Human-in-the-Loop Review Queue</h2>
          <p class="text-xs text-slate-400">Low-confidence decisions (&lt; 0.75) sorted lowest-confidence first; resolutions automatically feed Eval Samples.</p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <div class="inline-flex rounded-lg bg-[#090d16] border border-white/[0.08] p-0.5 text-xs">
            <button type="button" id="rev-tab-open" onclick="setReviewFilter('open')" class="px-2.5 py-1 rounded-md bg-indigo-600 text-white font-medium">Open (0)</button>
            <button type="button" id="rev-tab-resolved" onclick="setReviewFilter('resolved')" class="px-2.5 py-1 rounded-md text-slate-400 hover:text-white">Resolved (0)</button>
            <button type="button" id="rev-tab-all" onclick="setReviewFilter('all')" class="px-2.5 py-1 rounded-md text-slate-400 hover:text-white">All (0)</button>
          </div>
          <input id="reviews-search" type="text" oninput="renderReviewsPage(1)" placeholder="Filter by field or input..." class="w-48 bg-[#090d16] border border-white/[0.1] rounded-md px-2.5 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500" />
          <button onclick="refreshReviews()" class="bg-[#1a1e2c] hover:bg-slate-700 text-xs px-3 py-1.5 rounded-md border border-white/[0.1]">Refresh</button>
        </div>
      </div>

      <div id="reviews-bulk-bar" class="hidden flex items-center justify-between px-3.5 py-2 rounded-lg bg-[#161e2e] border border-indigo-500/40 text-xs">
        <div class="flex items-center gap-3">
          <label class="flex items-center gap-1.5 text-slate-200 cursor-pointer"><input type="checkbox" id="reviews-select-all" onchange="toggleSelectAllReviews(this.checked)" class="rounded" /> Select page</label>
          <span id="reviews-selected-count" class="text-indigo-300 font-mono">0 selected</span>
        </div>
        <button type="button" onclick="bulkApproveSelectedReviews()" class="px-3 py-1 rounded-md bg-emerald-700 hover:bg-emerald-600 text-white font-medium">Bulk Approve Selected</button>
      </div>

      <div id="reviews-list" class="space-y-3 text-xs"></div>
      <div id="reviews-pager" class="flex items-center justify-between text-xs text-slate-400 pt-1"></div>
    </section>

    <!-- JOBS & AUDIT -->
    <section id="tab-jobs" class="tab-panel hidden space-y-6">
      <div class="flex items-center justify-between">
        <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Async Jobs Queue</h2>
        <button onclick="refreshJobsAndAudit()" class="bg-slate-800 hover:bg-slate-700 text-xs px-3 py-1.5 rounded-md border border-slate-700">Refresh</button>
      </div>
      <div id="jobs-table" class="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden text-xs"></div>

      <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200 pt-2">Recent Audit Logs</h2>
      <div id="audit-table" class="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden text-xs"></div>
    </section>

    <!-- SCHEMAS & MODELS -->
    <section id="tab-registry" class="tab-panel hidden grid grid-cols-1 lg:grid-cols-2 gap-5">
      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-4">
        <div class="flex items-center justify-between">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Schema Registry</h2>
          <button onclick="refreshRegistry()" class="text-xs text-indigo-400 hover:underline">Refresh</button>
        </div>
        <div id="schemas-list" class="space-y-2 text-xs"></div>
      </div>

      <div class="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-4">
        <div class="flex items-center justify-between">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Model Config Registry</h2>
          <button onclick="refreshRegistry()" class="text-xs text-indigo-400 hover:underline">Refresh</button>
        </div>
        <div id="models-list" class="space-y-2 text-xs"></div>
      </div>
    </section>

    <!-- EVAL -->
    <section id="tab-eval" class="tab-panel hidden space-y-4">
      <div class="flex items-center justify-between gap-3">
        <div>
          <h2 class="text-xs font-semibold uppercase tracking-wider text-slate-200">Eval Samples &amp; Recalibration</h2>
          <p class="text-xs text-slate-400">Ground-truth samples (including resolved HITL reviews) for offline evaluation and temperature refitting.</p>
        </div>
        <div class="flex items-center gap-2">
          <button onclick="runRecalibration(false)" class="bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium px-3 py-1.5 rounded-md">Fit Temperature (T)</button>
          <button onclick="runRecalibration(true)" class="bg-emerald-700 hover:bg-emerald-600 text-white text-xs font-medium px-3 py-1.5 rounded-md">Fit &amp; Apply to Active Model</button>
          <button onclick="refreshEval()" class="bg-slate-800 hover:bg-slate-700 text-xs px-3 py-1.5 rounded-md border border-slate-700">Refresh</button>
        </div>
      </div>
      <div id="recal-result" class="hidden p-4 rounded-xl bg-[#161e2e] border border-white/[0.08] text-xs font-mono"></div>
      <div id="eval-list" class="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden text-xs"></div>
    </section>
  </main>

  <div id="toast" class="fixed bottom-4 right-4 hidden bg-slate-800 border border-slate-700 text-slate-100 text-xs px-3.5 py-2 rounded-lg shadow-lg z-50"></div>

  <script>
    const keyInput = document.getElementById('api-key-input');
    keyInput.value = localStorage.getItem('de_api_key') || '';
    let cachedSchemas = [];
    let attachedImageUri = null;
    let lastRequestState = null;
    let lastResponseJson = null;
    let rightViewMode = 'bars';

    let questionsState = [
      {
        name: 'approve_refund',
        type: 'noul',
        instructions: 'Should we approve the full refund?',
        options: [],
      },
      {
        name: 'priority',
        type: 'choice',
        instructions: 'What support priority should this ticket receive?',
        options: [
          { key: 'low', desc: 'Minor issue, can wait.' },
          { key: 'medium', desc: 'Standard support request.' },
          { key: 'high', desc: 'Damaged high-value item needing immediate attention.' },
        ],
      },
    ];

    function toast(msg) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.remove('hidden');
      clearTimeout(el._t);
      el._t = setTimeout(() => el.classList.add('hidden'), 2400);
    }

    function updateApiKeyDot() {
      const dot = document.getElementById('api-key-dot');
      const hasKey = keyInput.value.trim().length > 0;
      dot.className = 'h-1.5 w-1.5 rounded-full ' + (hasKey ? 'bg-emerald-400' : 'bg-slate-500');
    }

    function updateApiKey(val) {
      localStorage.setItem('de_api_key', val);
      function initSplitResizer(containerId, leftId, rightId, resizerId, storageKey) {
      const container = document.getElementById(containerId);
      const left = document.getElementById(leftId);
      const right = document.getElementById(rightId);
      const handle = document.getElementById(resizerId);
      if (!container || !left || !right || !handle) return;

      const applyPct = (pct) => {
        const clamped = Math.min(75, Math.max(25, pct));
        left.style.flexBasis = clamped + '%';
        right.style.flexBasis = (100 - clamped) + '%';
        localStorage.setItem(storageKey, String(clamped));
      };

      const saved = parseFloat(localStorage.getItem(storageKey));
      if (!Number.isNaN(saved)) applyPct(saved);

      handle.addEventListener('mousedown', (e) => {
        e.preventDefault();
        document.body.style.cursor = 'col-resize';
        document.body.classList.add('select-none');
        const onMove = (ev) => {
          const rect = container.getBoundingClientRect();
          if (rect.width <= 0) return;
          applyPct(((ev.clientX - rect.left) / rect.width) * 100);
        };
        const onUp = () => {
          document.body.style.cursor = '';
          document.body.classList.remove('select-none');
          window.removeEventListener('mousemove', onMove);
          window.removeEventListener('mouseup', onUp);
        };
        window.addEventListener('mousemove', onMove);
        window.addEventListener('mouseup', onUp);
      });
    }

    initSplitResizer('tab-playground', 'pg-left', 'pg-right', 'pg-resizer', 'de_split_pg');
    initSplitResizer('tab-cascades', 'cs-left', 'cs-right', 'cs-resizer', 'de_split_cs');

    updateApiKeyDot();
    }

    function clearApiKey() {
      keyInput.value = '';
      updateApiKey('');
      toast('API key cleared');
    }

    function toggleApiKeyPopover(force) {
      const pop = document.getElementById('api-key-popover');
      if (typeof force === 'boolean') {
        pop.classList.toggle('hidden', !force);
      } else {
        pop.classList.toggle('hidden');
      }
    }

    function toggleKeyVisibility() {
      keyInput.type = keyInput.type === 'password' ? 'text' : 'password';
    }

    function apiHeaders(extra = {}) {
      const h = { ...extra };
      const k = keyInput.value.trim();
      if (k) h['X-API-Key'] = k;
      return h;
    }

    function escapeHtml(s) {
      return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function updateStateBadge() {
      const raw = document.getElementById('state-input').value.trim();
      const badge = document.getElementById('state-mode-badge');
      const fmtBtn = document.getElementById('state-format-btn');
      if (raw.startsWith('{') && raw.endsWith('}')) {
        try {
          const parsed = JSON.parse(raw);
          if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            badge.textContent = 'Valid JSON';
            badge.className = 'text-[10px] px-1.5 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-800';
            fmtBtn.classList.remove('hidden');
            return;
          }
        } catch {}
      }
      badge.textContent = 'Plain Text';
      badge.className = 'text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700';
      fmtBtn.classList.add('hidden');
    }

    function formatStateJson() {
      const el = document.getElementById('state-input');
      try {
        el.value = JSON.stringify(JSON.parse(el.value), null, 2);
        updateStateBadge();
      } catch {}
    }

    function buildQuestionsPayload() {
      const out = {};
      for (const q of questionsState) {
        const name = (q.name || '').trim();
        if (!name) continue;
        if (q.type === 'noul') {
          const item = { type: 'noul', instructions: q.instructions || '' };
          const yesDesc = (q.yesDesc || '').trim();
          const noDesc = (q.noDesc || '').trim();
          if (yesDesc || noDesc) {
            item.criteria = {
              yes: yesDesc || 'The answer is yes.',
              no: noDesc || 'The answer is no.',
            };
          }
          out[name] = item;
        } else if (q.type === 'score') {
          out[name] = {
            type: 'score',
            instructions: q.instructions || '',
            criteria: q.options.map(o => o.desc || o.key || ''),
          };
        } else {
          const criteria = {};
          for (const o of q.options) {
            if ((o.key || '').trim()) criteria[o.key.trim()] = o.desc || '';
          }
          out[name] = { type: 'choice', instructions: q.instructions || '', criteria };
        }
      }
      return out;
    }

    function loadQuestionsFromObject(obj) {
      questionsState = Object.entries(obj || {}).map(([name, spec]) => {
        const t = spec.type || 'choice';
        let options = [];
        if (t === 'choice' && spec.criteria && typeof spec.criteria === 'object') {
          options = Object.entries(spec.criteria).map(([k, v]) => ({ key: k, desc: String(v) }));
        } else if (t === 'score' && Array.isArray(spec.criteria)) {
          options = spec.criteria.map((v, i) => ({ key: String(i), desc: String(v) }));
        }
        let yesDesc = '';
        let noDesc = '';
        if (t === 'noul' && spec.criteria && typeof spec.criteria === 'object') {
          yesDesc = String(spec.criteria.yes ?? spec.criteria.true ?? '');
          noDesc = String(spec.criteria.no ?? spec.criteria.false ?? '');
        }
        return { name, type: t, instructions: spec.instructions || '', options, yesDesc, noDesc };
      });
      renderQuestionsBuilder();
    }

    function syncRawTextarea() {
      document.getElementById('questions-json-raw').value = JSON.stringify(buildQuestionsPayload(), null, 2);
      document.getElementById('json-error-msg').classList.add('hidden');
    }

    function syncFromRawJson() {
      const errEl = document.getElementById('json-error-msg');
      try {
        const parsed = JSON.parse(document.getElementById('questions-json-raw').value);
        errEl.classList.add('hidden');
        loadQuestionsFromObject(parsed);
      } catch (e) {
        errEl.textContent = e.message;
        errEl.classList.remove('hidden');
      }
    }

    function typeBadge(t) {
      if (t === 'noul') return '<span title="Binary Yes/No log-prob decision" class="text-[10px] px-1.5 py-0.5 rounded bg-indigo-950 text-indigo-300 border border-indigo-800/80">Binary (noul)</span>';
      if (t === 'score') return '<span title="Ordinal numeric score 0..N" class="text-[10px] px-1.5 py-0.5 rounded bg-amber-950 text-amber-300 border border-amber-800/80">Score</span>';
      return '<span title="Categorical single-choice" class="text-[10px] px-1.5 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-800/80">Choice</span>';
    }

    function cardAccentClass(t) {
      if (t === 'noul') return 'border-l-[3px] border-l-indigo-500';
      if (t === 'score') return 'border-l-[3px] border-l-amber-500';
      return 'border-l-[3px] border-l-emerald-500';
    }

    function renderQuestionsBuilder() {
      const container = document.getElementById('questions-builder');
      container.innerHTML = questionsState.map((q, qi) => {
        const optsHtml = q.type === 'noul' ? `
          <div class="space-y-1.5 pt-1">
            <div class="flex items-center gap-1.5">
              <span class="w-12 text-[11px] font-mono text-indigo-300">yes</span>
              <input value="${escapeHtml(q.yesDesc || '')}" oninput="questionsState[${qi}].yesDesc=this.value; syncRawTextarea()" placeholder="Optional 'yes' description (default if blank)" class="flex-1 bg-slate-900 border border-slate-700/80 rounded px-2 py-1 text-xs text-slate-100 focus:outline-none focus:border-indigo-500" />
            </div>
            <div class="flex items-center gap-1.5">
              <span class="w-12 text-[11px] font-mono text-slate-400">no</span>
              <input value="${escapeHtml(q.noDesc || '')}" oninput="questionsState[${qi}].noDesc=this.value; syncRawTextarea()" placeholder="Optional 'no' description (default if blank)" class="flex-1 bg-slate-900 border border-slate-700/80 rounded px-2 py-1 text-xs text-slate-100 focus:outline-none focus:border-indigo-500" />
            </div>
          </div>` : `
          <div class="space-y-1.5 pt-1">
            ${q.options.map((o, oi) => `
              <div class="flex items-center gap-1.5">
                ${q.type === 'choice'
                  ? `<input value="${escapeHtml(o.key)}" oninput="questionsState[${qi}].options[${oi}].key=this.value; syncRawTextarea()" placeholder="option" class="w-32 bg-[#0f1523] border border-white/[0.08] rounded px-2 py-1 text-xs font-medium text-slate-100 focus:outline-none focus:border-indigo-500 shrink-0" />`
                  : `<span class="w-7 text-center text-xs font-mono tabular-nums text-slate-300 shrink-0">${oi}</span>`}
                <input value="${escapeHtml(o.desc)}" oninput="questionsState[${qi}].options[${oi}].desc=this.value; syncRawTextarea()" placeholder="criteria description" class="flex-1 bg-[#0f1523] border border-white/[0.08] rounded px-2.5 py-1 text-xs text-slate-100 focus:outline-none focus:border-indigo-500" />
                <button type="button" onclick="removeOption(${qi}, ${oi})" class="text-slate-400 hover:text-rose-400 px-1 text-xs">×</button>
              </div>
            `).join('')}
            <button type="button" onclick="addOption(${qi})" class="text-[11px] text-indigo-400 hover:text-indigo-300">+ Add option</button>
          </div>`;

        return `<div class="p-3.5 rounded-lg bg-[#161e2e] border border-white/[0.07] ${cardAccentClass(q.type)} space-y-2.5">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2 flex-1">
              <input value="${escapeHtml(q.name)}" oninput="questionsState[${qi}].name=this.value; syncRawTextarea()" placeholder="field_name" class="bg-[#0f1523] border border-white/[0.08] rounded px-2 py-1 text-xs font-semibold text-slate-100 w-44 focus:outline-none focus:border-indigo-500" />
              ${typeBadge(q.type)}
            </div>
            <button type="button" onclick="removeQuestion(${qi})" class="text-xs text-slate-400 hover:text-rose-400">Remove</button>
          </div>
          <textarea rows="2" oninput="questionsState[${qi}].instructions=this.value; syncRawTextarea()" placeholder="Question prompt / instructions..." class="w-full bg-[#0f1523] border border-white/[0.08] rounded px-2.5 py-1.5 text-xs text-slate-100 leading-relaxed focus:outline-none focus:border-indigo-500">${escapeHtml(q.instructions)}</textarea>
          ${optsHtml}
        </div>`;
      }).join('');
      syncRawTextarea();
    }

    function addQuestion(type) {
      const idx = questionsState.length + 1;
      if (type === 'noul') {
        questionsState.push({ name: `flag_${idx}`, type: 'noul', instructions: 'Does this apply?', options: [] });
      } else if (type === 'score') {
        questionsState.push({
          name: `score_${idx}`,
          type: 'score',
          instructions: 'Rate on a 0-2 scale.',
          options: [{ key: '0', desc: 'Low' }, { key: '1', desc: 'Medium' }, { key: '2', desc: 'High' }],
        });
      } else {
        questionsState.push({
          name: `category_${idx}`,
          type: 'choice',
          instructions: 'Choose the best category.',
          options: [{ key: 'option_a', desc: 'First option' }, { key: 'option_b', desc: 'Second option' }],
        });
      }
      renderQuestionsBuilder();
    }

    function removeQuestion(qi) {
      questionsState.splice(qi, 1);
      renderQuestionsBuilder();
    }

    function addOption(qi) {
      const n = questionsState[qi].options.length;
      questionsState[qi].options.push({ key: `opt_${n + 1}`, desc: '' });
      renderQuestionsBuilder();
    }

    function removeOption(qi, oi) {
      questionsState[qi].options.splice(oi, 1);
      renderQuestionsBuilder();
    }

    async function handleImageSelect(file) {
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        attachedImageUri = reader.result;
        const kb = (file.size / 1024).toFixed(1);
        document.getElementById('image-preview-area').innerHTML = `
          <img src="${attachedImageUri}" class="h-8 w-8 object-cover rounded border border-slate-700" />
          <div><div class="text-slate-100 font-medium">${escapeHtml(file.name)}</div><div class="text-[11px] text-slate-400">${kb} KB · attached</div></div>`;
        document.getElementById('clear-image-btn').classList.remove('hidden');
      };
      reader.readAsDataURL(file);
    }

    function handleImageDrop(event) {
      event.preventDefault();
      document.getElementById('dropzone').classList.remove('border-indigo-500');
      if (event.dataTransfer.files && event.dataTransfer.files[0]) {
        handleImageSelect(event.dataTransfer.files[0]);
      }
    }

    function clearImage() {
      attachedImageUri = null;
      document.getElementById('image-file').value = '';
      document.getElementById('image-preview-area').innerHTML = '<span>Drop an image or click to attach (PNG/JPG/WebP)</span>';
      document.getElementById('clear-image-btn').classList.add('hidden');
    }

    function buildRequestBody() {
      const rawState = document.getElementById('state-input').value.trim();
      let state = rawState;
      if (rawState.startsWith('{') && rawState.endsWith('}')) {
        try { state = JSON.parse(rawState); } catch {}
      }
      const body = { state, questions: buildQuestionsPayload() };
      if (attachedImageUri) body.images = [attachedImageUri];
      return body;
    }

    function copyCurl() {
      const body = buildRequestBody();
      const key = keyInput.value.trim();
      const keyFlag = key ? ` \\\n  -H "X-API-Key: ${key}"` : '';
      const cmd = `curl -X POST "${location.origin}/predict" \\\n  -H "Content-Type: application/json"${keyFlag} \\\n  -d '${JSON.stringify(body)}'`;
      navigator.clipboard.writeText(cmd);
      toast('Copied cURL command');
    }

    function copyResponseJson() {
      if (!lastResponseJson) return;
      navigator.clipboard.writeText(JSON.stringify(lastResponseJson, null, 2));
      toast('Copied JSON response');
    }

    function setRightView(mode) {
      rightViewMode = mode;
      const distEl = document.getElementById('answers-view');
      const jsonEl = document.getElementById('raw-json');
      for (const m of ['bars', 'donut', 'radar', 'json']) {
        const el = document.getElementById('seg-' + m);
        if (el) {
          el.className = 'inline-block px-2 py-1 rounded-md ' + (m === mode ? 'bg-slate-800 text-white font-medium' : 'text-slate-400 hover:text-slate-200');
        }
      }
      if (mode === 'json') {
        distEl.classList.add('hidden');
        jsonEl.classList.remove('hidden');
      } else {
        jsonEl.classList.add('hidden');
        distEl.classList.remove('hidden');
        if (lastResponseJson && lastResponseJson.answers) {
          renderAnswerCards(lastResponseJson);
        }
      }
    }

    function showTab(name) {
      document.querySelectorAll('.tab-panel').forEach(el => el.classList.add('hidden'));
      document.getElementById('tab-' + name).classList.remove('hidden');
      document.querySelectorAll('.tab-btn').forEach(btn => {
        const active = btn.dataset.tab === name;
        btn.className = 'tab-btn py-2.5 border-b-2 ' + (active ? 'border-indigo-500 text-white font-medium' : 'border-transparent text-slate-400 hover:text-slate-200');
      });
      if (name === 'cascades') initCascadesTab();
      if (name === 'tools') refreshToolsTab();
      if (name === 'reviews') refreshReviews();
      if (name === 'jobs') refreshJobsAndAudit();
      if (name === 'registry') refreshRegistry();
      if (name === 'eval') refreshEval();
    }

    async function checkHealth() {
      const badge = document.getElementById('health-badge');
      try {
        const r = await fetch('/health');
        const data = await r.json();
        if (r.ok) {
          badge.textContent = data.model_ready ? 'Engine Primed' : 'API Ready';
          badge.className = 'text-xs px-2.5 py-1 rounded-full bg-emerald-950 text-emerald-300 border border-emerald-800';
        } else {
          badge.textContent = 'HTTP ' + r.status;
        }
      } catch {
        badge.textContent = 'Offline';
      }
    }

    function formatOptionLabel(field, opt, ansType, maxLen = 0) {
      let label = String(opt);
      if (ansType === 'score') {
        const q = questionsState.find(item => item.name === field);
        const idx = Number(opt);
        if (q && q.options && q.options[idx] && q.options[idx].desc) {
          label = `${opt}: ${q.options[idx].desc}`;
        }
      }
      if (maxLen > 0 && label.length > maxLen) {
        return label.slice(0, maxLen - 1) + '…';
      }
      return label;
    }

    function renderAnswerCards(data) {
      const view = document.getElementById('answers-view');
      const palette = ['#6366f1', '#10b981', '#f59e0b', '#64748b', '#06b6d4', '#8b5cf6'];
      const outputStateObj = {};
      for (const [f, a] of Object.entries(data.answers || {})) {
        outputStateObj[f] = a.decision;
      }
      const inFmt = typeof lastRequestState === 'string' ? lastRequestState : JSON.stringify(lastRequestState, null, 2);
      const outFmt = JSON.stringify(outputStateObj, null, 2);
      const stateSummaryCard = `<div class="grid grid-cols-1 md:grid-cols-2 gap-3 p-3.5 rounded-lg bg-[#090d16] border border-white/[0.06]">
        <div class="min-w-0 space-y-1">
          <div class="text-[10px] font-semibold uppercase tracking-wider text-slate-400">Input State</div>
          <pre class="text-[11px] font-mono text-slate-300 whitespace-pre-wrap break-words max-h-28 overflow-y-auto">${escapeHtml(inFmt)}</pre>
        </div>
        <div class="min-w-0 space-y-1 border-t md:border-t-0 md:border-l border-white/[0.06] pt-2 md:pt-0 md:pl-3">
          <div class="text-[10px] font-semibold uppercase tracking-wider text-emerald-400">Output State</div>
          <pre class="text-[11px] font-mono text-emerald-200 whitespace-pre-wrap break-words max-h-28 overflow-y-auto">${escapeHtml(outFmt)}</pre>
        </div>
      </div>`;
      view.innerHTML = stateSummaryCard + Object.entries(data.answers).map(([field, ans]) => {
        let entries = Object.entries(ans.probabilities || {});
        if (ans.type === 'noul' && entries.length === 2 && entries[0][0] === 'no' && entries[1][0] === 'yes') {
          entries = [entries[1], entries[0]];
        }
        const entropy = -entries.reduce((acc, [, p]) => acc + (p > 1e-12 ? p * Math.log2(p) : 0), 0);
        const extra = ans.expected_score !== undefined ? ` · E[score]=${Number(ans.expected_score).toFixed(3)}` : (ans.noul !== undefined ? ` · noul=${Number(ans.noul).toFixed(3)}` : '');
        const statsLine = `<div class="text-[11px] font-mono tabular-nums text-slate-500">H=${entropy.toFixed(3)} bits · type=${escapeHtml(ans.type)}${extra}</div>`;

        let bodyHtml = '';
        if (rightViewMode === 'donut') {
          let offset = 0;
          const r = 52, circ = 2 * Math.PI * r;
          const slices = entries.map(([, p], idx) => {
            const dash = Math.max(0, p * circ - (entries.length > 1 ? 1.5 : 0));
            const seg = `<circle r="${r}" cx="68" cy="68" fill="transparent" stroke="${palette[idx % palette.length]}" stroke-width="14" stroke-dasharray="${dash.toFixed(2)} ${circ.toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 68 68)" />`;
            offset += p * circ;
            return seg;
          }).join('');
          const centerLbl = formatOptionLabel(field, ans.decision, ans.type, 14);
          const rows = entries.map(([opt, p], idx) => {
            const odds = p < 1 - 1e-9 ? (p / Math.max(1 - p, 1e-9)) : Infinity;
            const logOdds = Number.isFinite(odds) && odds > 0 ? Math.log(odds).toFixed(2) : '+∞';
            const fullLbl = formatOptionLabel(field, opt, ans.type);
            return `<div class="grid grid-cols-[1fr_auto_auto] items-start gap-x-4 py-1.5 border-t border-white/[0.06] text-xs">
              <div class="flex items-start gap-2 text-slate-200 leading-snug"><span class="h-2.5 w-2.5 mt-1 rounded-sm inline-block shrink-0" style="background:${palette[idx % palette.length]}"></span><span>${escapeHtml(fullLbl)}</span></div>
              <div class="text-right font-mono tabular-nums text-indigo-300 shrink-0">${(p * 100).toFixed(2)}%</div>
              <div class="text-right font-mono tabular-nums text-slate-400 shrink-0 w-12">${logOdds}</div>
            </div>`;
          }).join('');
          bodyHtml = `<div class="flex flex-col sm:flex-row items-center gap-5">
            <svg width="136" height="136" viewBox="0 0 136 136" class="shrink-0">
              ${slices}
              <text x="68" y="65" text-anchor="middle" fill="#f8fafc" font-size="16" font-weight="600" font-family="ui-monospace, monospace">${(ans.confidence * 100).toFixed(1)}%</text>
              <text x="68" y="81" text-anchor="middle" fill="#94a3b8" font-size="10" font-family="system-ui, sans-serif">${escapeHtml(centerLbl)}</text>
            </svg>
            <div class="flex-1 w-full">
              <div class="grid grid-cols-[1fr_auto_auto] gap-x-4 pb-1 text-[11px] text-slate-400 font-medium"><span>Option</span><span class="text-right">Prob</span><span class="text-right w-12">Log-Odds</span></div>
              ${rows}
            </div>
          </div>`;
        } else if (rightViewMode === 'radar' && entries.length > 2) {
          const cx = 140, cy = 96, maxR = 62, n = entries.length;
          const rings = [0.25, 0.5, 0.75, 1.0].map(scale => {
            const pts = entries.map((_, i) => {
              const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
              return `${(cx + maxR * scale * Math.cos(a)).toFixed(1)},${(cy + maxR * scale * Math.sin(a)).toFixed(1)}`;
            }).join(' ');
            return `<polygon points="${pts}" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="1" />`;
          }).join('');
          const axes = entries.map((_, i) => {
            const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
            return `<line x1="${cx}" y1="${cy}" x2="${(cx + maxR * Math.cos(a)).toFixed(1)}" y2="${(cy + maxR * Math.sin(a)).toFixed(1)}" stroke="rgba(255,255,255,0.12)" stroke-width="1" />`;
          }).join('');
          const dataPts = entries.map(([, p], i) => {
            const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
            const r = Math.max(0.06, p) * maxR;
            return `${(cx + r * Math.cos(a)).toFixed(1)},${(cy + r * Math.sin(a)).toFixed(1)}`;
          }).join(' ');
          const vLabels = entries.map(([opt, p], i) => {
            const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
            const lx = cx + (maxR + 22) * Math.cos(a);
            const ly = cy + (maxR + 15) * Math.sin(a);
            const lbl = formatOptionLabel(field, opt, ans.type, 16);
            return `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="middle" fill="#cbd5e1" font-size="10" font-family="system-ui, sans-serif">${escapeHtml(lbl)} ${(p * 100).toFixed(0)}%</text>`;
          }).join('');
          bodyHtml = `<div class="flex flex-col items-center">
            <svg width="280" height="192" viewBox="0 0 280 192">${rings}${axes}<polygon points="${dataPts}" fill="rgba(99,102,241,0.32)" stroke="#6366f1" stroke-width="2" />${vLabels}</svg>
          </div>`;
        } else {
          bodyHtml = `<div class="space-y-2.5">${entries.map(([opt, p]) => {
            const pct = (p * 100).toFixed(1);
            const isTop = String(opt) === String(ans.decision);
            const fullLbl = formatOptionLabel(field, opt, ans.type);
            return `<div class="space-y-1">
              <div class="flex justify-between gap-3 text-xs"><span class="leading-snug ${isTop ? 'text-indigo-300 font-medium' : 'text-slate-200'}">${escapeHtml(fullLbl)}</span><span class="font-mono tabular-nums text-slate-300 shrink-0">${pct}%</span></div>
              <div class="h-2 bg-slate-800/80 rounded-full overflow-hidden"><div class="h-full ${isTop ? 'bg-indigo-500' : 'bg-slate-600'}" style="width:${pct}%"></div></div>
            </div>`;
          }).join('')}</div>`;
        }
        const topDecisionLbl = formatOptionLabel(field, ans.decision, ans.type, 28);
        const qObj = questionsState.find(item => item.name === field);
        const headline = (qObj && qObj.instructions) ? qObj.instructions : field;
        return `<div class="p-4 rounded-lg bg-[#161e2e] border border-white/[0.07] ${cardAccentClass(ans.type)} space-y-3">
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0 space-y-1">
              <div class="text-base font-semibold text-white leading-snug">${escapeHtml(headline)}</div>
              <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] font-mono tabular-nums text-slate-400">
                <span class="text-slate-300">${escapeHtml(field)}</span>
                <span class="text-slate-600">·</span>
                <span>H=${entropy.toFixed(3)} bits</span>
                <span class="text-slate-600">·</span>
                <span>type=${escapeHtml(ans.type)}${extra}</span>
              </div>
            </div>
            <span class="text-xs px-2.5 py-1 rounded-md bg-indigo-950/90 text-indigo-200 border border-indigo-500/30 font-mono tabular-nums shrink-0">${escapeHtml(topDecisionLbl)} (${(ans.confidence * 100).toFixed(1)}%)</span>
          </div>
          ${bodyHtml}
        </div>`;
      }).join('');
    }

    function renderAnswers(data) {
      lastResponseJson = data;
      document.getElementById('empty-state').classList.add('hidden');
      document.getElementById('right-view-toggle').classList.remove('hidden');
      document.getElementById('telemetry-strip').classList.remove('hidden');
      document.getElementById('raw-json').textContent = JSON.stringify(data, null, 2);

      const ms = data.timing && data.timing.inference_ms;
      const fieldCount = data.answers ? Object.keys(data.answers).length : 0;
      document.getElementById('tel-model').textContent = data.model || 'async-queue';
      document.getElementById('tel-latency').textContent = ms ? `${ms.toFixed(1)} ms` : (data.status || 'queued');
      document.getElementById('tel-fields').textContent = fieldCount ? `${fieldCount} decision${fieldCount === 1 ? '' : 's'} · 1 pass` : 'background job';

      const view = document.getElementById('answers-view');
      if (!data.answers) {
        view.innerHTML = `<div class="p-3.5 rounded-lg bg-slate-950 border border-slate-800 text-slate-200 flex items-center justify-between">
          <span>Enqueued job <code class="text-indigo-300">${escapeHtml(data.job_id || '')}</code> (${escapeHtml(data.status || 'pending')})</span>
          <button onclick="showTab('jobs')" class="text-xs text-indigo-400 hover:underline">View in Jobs →</button>
        </div>`;
        setRightView(rightViewMode);
        return;
      }
      renderAnswerCards(data);
      setRightView(rightViewMode);
    }

    async function runDecision(endpoint) {
      const body = buildRequestBody();
      lastRequestState = body.state;
      document.getElementById('empty-state').classList.add('hidden');
      const view = document.getElementById('answers-view');
      view.classList.remove('hidden');
      document.getElementById('raw-json').classList.add('hidden');
      view.innerHTML = '<div class="p-3 rounded-lg bg-slate-950 border border-slate-800 text-indigo-300 animate-pulse">Running inference...</div>';
      const r = await fetch(endpoint, {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify(body),
      });
      const data = await r.json();
      if (!r.ok) {
        view.innerHTML = `<div class="p-3 rounded-lg bg-rose-950 border border-rose-800 text-rose-200">HTTP ${r.status}: ${escapeHtml(data.detail || JSON.stringify(data))}</div>`;
        document.getElementById('raw-json').textContent = JSON.stringify(data, null, 2);
        return;
      }
      renderAnswers(data);
    }

    async function refreshJobsAndAudit() {
      const [jr, ar] = await Promise.all([
        fetch('/jobs?limit=30', { headers: apiHeaders() }),
        fetch('/audit?limit=30', { headers: apiHeaders() }),
      ]);
      const jobs = jr.ok ? await jr.json() : [];
      const audits = ar.ok ? await ar.json() : [];
      document.getElementById('jobs-table').innerHTML = jobs.length
        ? `<table class="w-full text-left"><thead class="bg-slate-800/60 text-slate-300"><tr><th class="p-2.5">Job ID</th><th class="p-2.5">Status</th><th class="p-2.5">Attempts</th><th class="p-2.5">Created</th></tr></thead><tbody>${jobs.map(j => `<tr class="border-t border-slate-800"><td class="p-2.5 font-mono">${j.job_id}</td><td class="p-2.5">${j.status}</td><td class="p-2.5">${j.attempts}</td><td class="p-2.5 text-slate-400">${j.created_at || ''}</td></tr>`).join('')}</tbody></table>`
        : '<div class="p-4 text-slate-400">No jobs yet.</div>';
      document.getElementById('audit-table').innerHTML = audits.length
        ? `<table class="w-full text-left"><thead class="bg-slate-800/60 text-slate-300"><tr><th class="p-2.5">Time</th><th class="p-2.5">Model</th><th class="p-2.5">Decisions</th></tr></thead><tbody>${audits.map(a => `<tr class="border-t border-slate-800"><td class="p-2.5 text-slate-400">${a.created_at}</td><td class="p-2.5 font-mono">${a.model}</td><td class="p-2.5 font-mono">${Object.entries((a.response_payload || {}).answers || {}).map(([k, v]) => `${k}=${v.decision}`).join(', ')}</td></tr>`).join('')}</tbody></table>`
        : '<div class="p-4 text-slate-400">No audit logs yet.</div>';
    }

    async function refreshRegistry() {
      const [sr, mr] = await Promise.all([
        fetch('/pipelines', { headers: apiHeaders() }),
        fetch('/models', { headers: apiHeaders() }),
      ]);
      const rawPipelines = sr.ok ? await sr.json() : [];
      cachedSchemas = rawPipelines
        .map(p => {
          const decNode = (p.spec_json?.nodes || []).find(n => n.type === 'decision');
          return decNode ? { name: p.name, version: p.version, description: p.description, demo_state: p.spec_json?.demo_state ?? null, questions_schema: decNode.questions || {} } : null;
        })
        .filter(Boolean);
      const models = mr.ok ? await mr.json() : [];
      const sel = document.getElementById('schema-select');
      sel.innerHTML = '<option value="">Custom Fields</option>' + cachedSchemas.map((s, i) => `<option value="${i}">${s.name} v${s.version}</option>`).join('');
      const msel = document.getElementById('model-select');
      msel.innerHTML = models.length
        ? models.map(m => `<option value="${m.name}" ${m.is_active ? 'selected' : ''}>${m.name}</option>`).join('')
        : '<option value="">Default Model</option>';
      document.getElementById('schemas-list').innerHTML = cachedSchemas.length
        ? cachedSchemas.map(s => `<div class="p-3 rounded-lg bg-slate-950 border border-slate-800"><div class="font-semibold text-slate-100">${escapeHtml(s.name)} <span class="text-slate-400">v${s.version}</span></div><div class="text-slate-300">${escapeHtml(s.description || '')}</div></div>`).join('')
        : '<div class="text-slate-400">No schemas registered.</div>';
      document.getElementById('models-list').innerHTML = models.length
        ? models.map(m => `<div class="p-3 rounded-lg bg-slate-950 border border-slate-800 flex items-center justify-between"><div><div class="font-semibold text-slate-100">${escapeHtml(m.name)} ${m.is_active ? '<span class="ml-1 text-emerald-400">(active)</span>' : ''}</div><div class="text-slate-400 font-mono">${escapeHtml(m.checkpoint_path)} · T=${m.temperature}</div></div>${m.is_active ? '' : `<button onclick="activateModel('${escapeHtml(m.name)}')" class="px-2.5 py-1 rounded bg-indigo-600 hover:bg-indigo-500 text-white">Activate</button>`}</div>`).join('')
        : '<div class="text-slate-400">No models registered.</div>';
    }

    async function activateModel(name) {
      await fetch(`/models/${encodeURIComponent(name)}/activate`, { method: 'PATCH', headers: apiHeaders() });
      refreshRegistry();
    }

    function loadSelectedSchema() {
      const idx = document.getElementById('schema-select').value;
      if (idx === '') return;
      const s = cachedSchemas[Number(idx)];
      if (s) {
        loadQuestionsFromObject(s.questions_schema);
        if (s.demo_state !== undefined && s.demo_state !== null) {
          const el = document.getElementById('state-input');
          el.value = typeof s.demo_state === 'string' ? s.demo_state : JSON.stringify(s.demo_state, null, 2);
          updateStateBadge();
        }
      }
    }

    let _catalogTools = [];
    let _activeToolName = '';
    let _lastToolRawOutput = '';

    async function refreshToolsTab() {
      const r = await fetch('/tools/catalog', { headers: apiHeaders() });
      _catalogTools = r.ok ? await r.json() : [];
      document.getElementById('tools-count-badge').textContent = `${_catalogTools.length} tool${_catalogTools.length === 1 ? '' : 's'}`;
      const sel = document.getElementById('tool-test-name');
      if (sel) {
        const prev = _activeToolName || sel.value || (_catalogTools[0]?.name || '');
        sel.innerHTML = _catalogTools.map(t => `<option value="${escapeHtml(t.name)}" ${t.name === prev ? 'selected' : ''}>${escapeHtml(t.name)}(${escapeHtml((t.params || []).join(', '))})</option>`).join('');
        if (!_activeToolName && _catalogTools.length) {
          selectToolForTest(_catalogTools[0].name, _catalogTools[0].params || []);
        }
      }
      renderToolsCatalog();
    }

    function renderToolsCatalog() {
      const q = (document.getElementById('tools-search')?.value || '').trim().toLowerCase();
      const filtered = _catalogTools.filter(t => {
        if (!q) return true;
        return `${t.name} ${(t.params || []).join(' ')} ${t.description || ''} ${t.source || ''}`.toLowerCase().includes(q);
      });
      document.getElementById('tools-catalog').innerHTML = filtered.map(t => {
        const sig = `${t.name}(${(t.params || []).join(', ')})`;
        const isSelected = t.name === _activeToolName;
        const cleanDesc = (t.description || 'No description').replace(/`/g, '');
        return `<div class="p-3 rounded-lg bg-[#131620] border ${isSelected ? 'border-indigo-500 ring-1 ring-indigo-500/40' : 'border-white/[0.07]'} flex items-center justify-between gap-2 transition">
          <div class="min-w-0">
            <div class="font-mono font-semibold text-slate-100">${escapeHtml(sig)}</div>
            <div class="text-[11px] text-slate-300 mt-0.5">${escapeHtml(cleanDesc)}</div>
            <div class="text-[10px] text-slate-400 font-mono mt-1">${escapeHtml(t.source || '')}</div>
          </div>
          <button onclick="selectToolForTest('${escapeHtml(t.name)}', ${escapeHtml(JSON.stringify(t.params || []))})" class="shrink-0 text-[11px] px-2.5 py-1 rounded bg-[#1a1e2c] hover:bg-slate-700 text-indigo-300 border border-white/[0.08]">Test →</button>
        </div>`;
      }).join('') || '<div class="text-slate-400">No matching tools.</div>';
    }

    function onToolSelectChange(name) {
      const found = _catalogTools.find(t => t.name === name);
      if (found) selectToolForTest(found.name, found.params || []);
    }

    function selectToolForTest(name, params) {
      _activeToolName = name;
      const sel = document.getElementById('tool-test-name');
      if (sel) sel.value = name;
      const tmpl = {};
      if (name === 'jc_parse') {
        tmpl.parser = 'syslog';
        tmpl.text = 'Dec  3 04:01:12 prod-web-01 sshd[4821]: Failed password for root from 185.220.101.4 port 55122 ssh2';
      } else if (name === 'grok_extract') {
        tmpl.pattern = '%{IP:client_ip} %{WORD:method} %{URIPATHPARAM:path}';
        tmpl.text = '185.220.101.4 GET /../../etc/passwd';
      } else {
        for (const p of (params || [])) {
          tmpl[p] = p === 'ip' ? '185.220.101.4' : p === 'message' ? 'hello' : '';
        }
      }
      document.getElementById('tool-test-params').value = JSON.stringify(tmpl, null, 2);
      renderToolsCatalog();
    }

    function formatToolParams() {
      const el = document.getElementById('tool-test-params');
      try {
        el.value = JSON.stringify(JSON.parse(el.value || '{}'), null, 2);
      } catch (err) {
        toast(`Invalid JSON: ${err.message}`);
      }
    }

    function copyToolOutput() {
      if (!_lastToolRawOutput) return;
      navigator.clipboard.writeText(_lastToolRawOutput);
      toast('Copied JSON output');
    }

    async function saveToolDef() {
      const body = {
        name: document.getElementById('tool-name').value.trim(),
        kind: document.getElementById('tool-kind').value,
        target: document.getElementById('tool-target').value.trim(),
        params_schema: JSON.parse(document.getElementById('tool-params-schema').value || '{}'),
      };
      const r = await fetch('/tools/definitions', {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify(body),
      });
      toast(r.ok ? `Saved tool ${body.name}` : `Error (${r.status})`);
      if (r.ok) refreshToolsTab();
    }

    async function runToolTest() {
      const name = document.getElementById('tool-test-name').value.trim();
      let params;
      try {
        params = JSON.parse(document.getElementById('tool-test-params').value || '{}');
      } catch (err) {
        toast(`Invalid JSON params: ${err.message}`);
        return;
      }
      const metaEl = document.getElementById('tool-test-meta');
      const outEl = document.getElementById('tool-test-output');
      metaEl.innerHTML = '<span class="text-indigo-300">Running...</span>';
      const r = await fetch(`/tools/${encodeURIComponent(name)}/invoke`, {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ params }),
      });
      const data = await r.json().catch(() => ({ detail: `HTTP ${r.status}` }));
      _lastToolRawOutput = JSON.stringify(data, null, 2);
      if (r.ok) {
        metaEl.innerHTML = `<span class="text-emerald-300 font-semibold">OK</span> · ${data.elapsed_ms ?? 0} ms`;
      } else {
        metaEl.innerHTML = `<span class="text-rose-400 font-semibold">HTTP ${r.status}</span>`;
      }
      outEl.innerHTML = highlightJson(data);
    }

    let _allReviewRows = [];
    let _reviewFilter = 'open';
    let _reviewPage = 1;
    const _selectedReviews = new Set();
    const _expandedReviews = new Set();

    function setReviewFilter(mode) {
      _reviewFilter = mode;
      _selectedReviews.clear();
      for (const m of ['open', 'resolved', 'all']) {
        const b = document.getElementById(`rev-tab-${m}`);
        if (b) b.className = m === mode ? 'px-2.5 py-1 rounded-md bg-indigo-600 text-white font-medium' : 'px-2.5 py-1 rounded-md text-slate-400 hover:text-white';
      }
      renderReviewsPage(1);
    }

    function toggleReviewSelect(id, checked) {
      if (checked) _selectedReviews.add(id);
      else _selectedReviews.delete(id);
      updateBulkBar();
    }

    function toggleSelectAllReviews(checked) {
      document.querySelectorAll('.review-cb').forEach(cb => {
        cb.checked = checked;
        if (checked) _selectedReviews.add(cb.value);
        else _selectedReviews.delete(cb.value);
      });
      updateBulkBar();
    }

    function updateBulkBar() {
      const bar = document.getElementById('reviews-bulk-bar');
      const cnt = document.getElementById('reviews-selected-count');
      if (!bar || !cnt) return;
      const openVisible = _reviewFilter !== 'resolved';
      bar.classList.toggle('hidden', !openVisible);
      cnt.textContent = `${_selectedReviews.size} selected`;
    }

    function toggleReviewExpand(id) {
      if (_expandedReviews.has(id)) _expandedReviews.delete(id);
      else _expandedReviews.add(id);
      renderReviewsPage(_reviewPage);
    }

    async function bulkApproveSelectedReviews() {
      const ids = [..._selectedReviews];
      if (!ids.length) { toast('Select at least one open item first'); return; }
      for (const id of ids) {
        await fetch(`/reviews/${id}/resolve`, {
          method: 'POST',
          headers: apiHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ action: 'approve', override_label: null }),
        });
      }
      _selectedReviews.clear();
      toast(`Approved ${ids.length} review item(s)`);
      refreshReviews();
    }

    async function refreshReviews() {
      const r = await fetch('/reviews?limit=200', { headers: apiHeaders() });
      _allReviewRows = r.ok ? await r.json() : [];
      const openCount = _allReviewRows.filter(t => t.status === 'open').length;
      const resCount = _allReviewRows.length - openCount;
      document.getElementById('rev-tab-open').textContent = `Open (${openCount})`;
      document.getElementById('rev-tab-resolved').textContent = `Resolved (${resCount})`;
      document.getElementById('rev-tab-all').textContent = `All (${_allReviewRows.length})`;
      renderReviewsPage(_reviewPage);
    }

    function renderReviewsPage(page = 1) {
      _reviewPage = page;
      const q = (document.getElementById('reviews-search')?.value || '').trim().toLowerCase();
      let filtered = _allReviewRows.filter(t => {
        if (_reviewFilter === 'open' && t.status !== 'open') return false;
        if (_reviewFilter === 'resolved' && t.status === 'open') return false;
        if (q) {
          const hay = `${t.field_name} ${t.model_decision} ${JSON.stringify((t.request_payload || {}).state)}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
      if (_reviewFilter === 'open') {
        filtered = [...filtered].sort((a, b) => a.confidence - b.confidence);
      }

      const PAGE_SIZE = 20;
      const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
      _reviewPage = Math.min(_reviewPage, totalPages);
      const slice = filtered.slice((_reviewPage - 1) * PAGE_SIZE, _reviewPage * PAGE_SIZE);
      updateBulkBar();

      document.getElementById('reviews-list').innerHTML = slice.length
        ? slice.map(t => {
            const opts = Object.keys(t.probabilities || {});
            const confPct = (t.confidence * 100).toFixed(1);
            const confCls = t.confidence < 0.55 ? 'text-rose-400 font-semibold' : t.confidence < 0.75 ? 'text-amber-300 font-semibold' : 'text-emerald-300';
            const pillCls = t.status === 'open'
              ? 'bg-amber-950/70 text-amber-300 border border-amber-700/70'
              : t.status === 'approved'
              ? 'bg-emerald-950/70 text-emerald-300 border border-emerald-700/70'
              : 'bg-indigo-950/70 text-indigo-300 border border-indigo-700/70';
            const pillText = t.status === 'overridden' && t.override_label ? `overridden → ${t.override_label}` : t.status;
            const rawState = (t.request_payload || {}).state;
            const expanded = _expandedReviews.has(t.id);
            const bodyHtml = typeof rawState === 'object' && rawState !== null
              ? `<pre class="font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words ${expanded ? '' : 'max-h-20 overflow-hidden'}">${highlightJson(rawState)}</pre>`
              : `<div class="text-slate-200 text-xs leading-relaxed whitespace-pre-wrap break-words ${expanded ? '' : 'line-clamp-3'}">${escapeHtml(String(rawState ?? ''))}</div>`;
            const actions = t.status === 'open'
              ? `<div class="flex flex-wrap items-center gap-2 pt-1">
                   <button onclick="resolveReview('${t.id}', 'approve')" class="px-2.5 py-1 rounded bg-emerald-700 hover:bg-emerald-600 text-white font-medium">Approve (${escapeHtml(t.model_decision)})</button>
                   ${opts.filter(o => o !== t.model_decision).map(o => `<button onclick="resolveReview('${t.id}', 'override', '${escapeHtml(o)}')" class="px-2.5 py-1 rounded bg-[#1a1e2c] hover:bg-amber-700 text-slate-200 border border-white/[0.08]">Override → ${escapeHtml(o)}</button>`).join('')}
                 </div>`
              : '';
            return `<div class="p-4 rounded-xl bg-[#131620] border border-white/[0.07] border-l-[3px] ${t.status === 'open' ? 'border-l-amber-500' : 'border-l-emerald-500'} space-y-2.5">
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-center gap-2.5 min-w-0">
                  ${t.status === 'open' ? `<input type="checkbox" class="review-cb rounded" value="${t.id}" ${_selectedReviews.has(t.id) ? 'checked' : ''} onchange="toggleReviewSelect('${t.id}', this.checked)" />` : ''}
                  <span class="font-mono font-semibold text-slate-100 truncate">${escapeHtml(t.field_name)} → ${escapeHtml(t.model_decision)} <span class="${confCls}">(${confPct}%)</span></span>
                </div>
                <span class="shrink-0 text-[10px] uppercase tracking-wider px-2 py-0.5 rounded-full font-semibold ${pillCls}">${escapeHtml(pillText)}</span>
              </div>
              <div class="bg-[#090d16] p-2.5 rounded-lg border border-white/[0.06] space-y-1">
                ${bodyHtml}
                <button type="button" onclick="toggleReviewExpand('${t.id}')" class="text-[11px] text-indigo-400 hover:underline">${expanded ? 'Show less' : 'Show full'}</button>
              </div>
              ${actions}
            </div>`;
          }).join('')
        : '<div class="p-4 rounded-xl bg-[#131620] border border-white/[0.07] text-slate-400">No matching review items.</div>';

      document.getElementById('reviews-pager').innerHTML = filtered.length > PAGE_SIZE
        ? `<span>Showing ${( _reviewPage - 1 ) * PAGE_SIZE + 1}–${Math.min(_reviewPage * PAGE_SIZE, filtered.length)} of ${filtered.length}</span>
           <div class="flex gap-1.5">
             <button type="button" onclick="renderReviewsPage(${_reviewPage - 1})" ${_reviewPage <= 1 ? 'disabled' : ''} class="px-2.5 py-1 rounded bg-[#1a1e2c] hover:bg-slate-700 disabled:opacity-30 text-slate-200 border border-white/[0.08]">Prev</button>
             <button type="button" onclick="renderReviewsPage(${_reviewPage + 1})" ${_reviewPage >= totalPages ? 'disabled' : ''} class="px-2.5 py-1 rounded bg-[#1a1e2c] hover:bg-slate-700 disabled:opacity-30 text-slate-200 border border-white/[0.08]">Next</button>
           </div>`
        : `<span>${filtered.length} item${filtered.length === 1 ? '' : 's'}</span>`;
    }

    async function resolveReview(id, action, overrideLabel = null) {
      const r = await fetch(`/reviews/${id}/resolve`, {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ action, override_label: overrideLabel }),
      });
      if (r.ok) {
        toast(action === 'approve' ? 'Approved & saved to Eval Samples' : `Overridden → ${overrideLabel}`);
        refreshReviews();
      }
    }

    async function refreshEval() {
      const r = await fetch('/eval/samples?limit=50', { headers: apiHeaders() });
      const rows = r.ok ? await r.json() : [];
      document.getElementById('eval-list').innerHTML = rows.length
        ? `<table class="w-full text-left"><thead class="bg-slate-800/60 text-slate-300"><tr><th class="p-2.5">Dataset</th><th class="p-2.5">Split</th><th class="p-2.5">Ground Truth</th><th class="p-2.5">Model</th></tr></thead><tbody>${rows.map(e => `<tr class="border-t border-slate-800"><td class="p-2.5">${escapeHtml(e.dataset_name)}</td><td class="p-2.5">${escapeHtml(e.split)}</td><td class="p-2.5 font-mono">${escapeHtml(JSON.stringify(e.ground_truth))}</td><td class="p-2.5 text-slate-400">${escapeHtml(e.model || '')}</td></tr>`).join('')}</tbody></table>`
        : '<div class="p-4 text-slate-400">No eval samples yet.</div>';
    }

    document.addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        e.preventDefault();
        runDecision('/predict');
      }
    });

    document.addEventListener('click', (e) => {
      const pop = document.getElementById('api-key-popover');
      const btn = document.getElementById('api-key-btn');
      if (!pop.classList.contains('hidden') && !pop.contains(e.target) && !btn.contains(e.target)) {
        pop.classList.add('hidden');
      }
    });

    function initSplitResizer(containerId, leftId, rightId, resizerId, storageKey) {
      const container = document.getElementById(containerId);
      const left = document.getElementById(leftId);
      const right = document.getElementById(rightId);
      const handle = document.getElementById(resizerId);
      if (!container || !left || !right || !handle) return;

      const applyPct = (pct) => {
        const clamped = Math.min(75, Math.max(25, pct));
        left.style.flexBasis = clamped + '%';
        right.style.flexBasis = (100 - clamped) + '%';
        localStorage.setItem(storageKey, String(clamped));
      };

      const saved = parseFloat(localStorage.getItem(storageKey));
      if (!Number.isNaN(saved)) applyPct(saved);

      handle.addEventListener('mousedown', (e) => {
        e.preventDefault();
        document.body.style.cursor = 'col-resize';
        document.body.classList.add('select-none');
        const onMove = (ev) => {
          const rect = container.getBoundingClientRect();
          if (rect.width <= 0) return;
          applyPct(((ev.clientX - rect.left) / rect.width) * 100);
        };
        const onUp = () => {
          document.body.style.cursor = '';
          document.body.classList.remove('select-none');
          window.removeEventListener('mousemove', onMove);
          window.removeEventListener('mouseup', onUp);
        };
        window.addEventListener('mousemove', onMove);
        window.addEventListener('mouseup', onUp);
      });
    }

    initSplitResizer('tab-playground', 'pg-left', 'pg-right', 'pg-resizer', 'de_split_pg');
    initSplitResizer('tab-cascades', 'cs-left', 'cs-right', 'cs-resizer', 'de_split_cs');

    updateApiKeyDot();
    updateStateBadge();
    renderQuestionsBuilder();
    checkHealth();
    refreshRegistry();

    const IP_CASCADE_PRESET = {
      name: 'ip_triage_cascade',
      version: 1,
      entry: 'extract_ip',
      nodes: [
        { id: 'extract_ip', type: 'extract', extractors: [{ target: 'ip', kind: 'ipv4' }] },
        {
          id: 'pick_tool',
          type: 'decision',
          questions: {
            tool: {
              type: 'choice',
              instructions: 'Which enrichment tool should run for this security event?',
              criteria: {
                ip_reputation: 'Look up IP reputation and Tor exit status.',
                noop: 'No enrichment needed.',
              },
            },
          },
        },
        {
          id: 'enrich',
          type: 'tool',
          tool_from: 'decisions.pick_tool.tool.decision',
          params: { ip: 'extracted.ip' },
        },
        {
          id: 'final_action',
          type: 'decision',
          questions: {
            block_session: { type: 'noul', instructions: 'Based on the IP reputation tool output, should we block this session?' },
            severity: {
              type: 'choice',
              instructions: 'What is the incident severity?',
              criteria: { low: 'Benign activity.', medium: 'Needs monitoring.', high: 'Confirmed high-risk / Tor exit node.' },
            },
          },
        },
      ],
      edges: [
        { source: 'extract_ip', target: 'pick_tool', when: [{ path: 'extracted.ip', op: 'exists', value: true }] },
        { source: 'pick_tool', target: 'enrich', when: [{ path: 'decisions.pick_tool.tool.decision', op: '!=', value: 'noop' }] },
        { source: 'enrich', target: 'final_action', when: [] },
      ],
    };

    let cascadeGraphState = JSON.parse(JSON.stringify(IP_CASCADE_PRESET));

    function syncCascadeToJson() {
      if (cascadeGraphState && cascadeGraphState.nodes && cascadeGraphState.nodes.length > 0) {
        cascadeGraphState.entry = cascadeGraphState.nodes[0].id;
      }
    }

    function syncCascadeFromJson() {
      try {
        const parsed = JSON.parse(document.getElementById('cascade-graph-json').value);
        if (parsed && Array.isArray(parsed.nodes)) {
          cascadeGraphState = parsed;
          renderCascadeSteps(cascadeGraphState);
        }
      } catch {}
    }

    function rebuildCascadeLinearEdges() {
      const oldMap = new Map((cascadeGraphState.edges || []).map(e => [`${e.source}->${e.target}`, e.when || []]));
      const edges = [];
      for (let i = 0; i < cascadeGraphState.nodes.length - 1; i++) {
        const src = cascadeGraphState.nodes[i].id;
        const tgt = cascadeGraphState.nodes[i + 1].id;
        edges.push({ source: src, target: tgt, when: oldMap.get(`${src}->${tgt}`) || [] });
      }
      cascadeGraphState.edges = edges;
    }

    function _findOrCreateEdge(src, tgt) {
      cascadeGraphState.edges = cascadeGraphState.edges || [];
      let edge = cascadeGraphState.edges.find(e => e.source === src && e.target === tgt);
      if (!edge) {
        edge = { source: src, target: tgt, when: [] };
        cascadeGraphState.edges.push(edge);
      }
      edge.when = edge.when || [];
      return edge;
    }

    function addEdgeFilter(src, tgt) {
      const edge = _findOrCreateEdge(src, tgt);
      const srcNode = (cascadeGraphState.nodes || []).find(n => n.id === src);
      let defaultPath = `decisions.${src}.flag`;
      let defaultOp = '==';
      let defaultVal = 'yes';
      if (srcNode && srcNode.type === 'decision') {
        const firstQ = Object.keys(srcNode.questions || {})[0] || 'flag';
        defaultPath = `decisions.${src}.${firstQ}`;
      } else if (srcNode && srcNode.type === 'extract') {
        const firstEx = (srcNode.extractors || [])[0]?.target || 'value';
        defaultPath = `extracted.${firstEx}`;
        defaultOp = 'exists';
        defaultVal = '';
      }
      edge.when.push({ path: defaultPath, op: defaultOp, value: defaultVal === '' ? null : defaultVal });
      renderCascadeSteps(cascadeGraphState);
    }

    function updateEdgeFilter(src, tgt, ci, field, rawVal) {
      const edge = _findOrCreateEdge(src, tgt);
      const cond = edge.when[ci];
      if (!cond) return;
      if (field === 'value') {
        if (rawVal === '') cond.value = null;
        else if (!isNaN(Number(rawVal)) && rawVal.trim() !== '') cond.value = Number(rawVal);
        else cond.value = rawVal;
      } else {
        cond[field] = rawVal;
      }
      syncCascadeToJson();
    }

    function removeEdgeFilter(src, tgt, ci) {
      const edge = _findOrCreateEdge(src, tgt);
      edge.when.splice(ci, 1);
      renderCascadeSteps(cascadeGraphState);
    }

    async function compileDslToPipeline() {
      const dsl = (document.getElementById('cascade-dsl-input')?.value || '').trim();
      if (!dsl) { toast('Paste a .de pipeline first'); return; }
      const r = await fetch('/pipelines/compile-dsl', {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ dsl }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        toast(`DSL compile error: ${data.detail || r.status}`);
        return;
      }
      cascadeGraphState = data;
      const nameEl = document.getElementById('pipeline-name-input');
      if (nameEl) nameEl.value = data.name || '';
      renderCascadeSteps(cascadeGraphState);
      toast(`Compiled .de pipeline "${data.name}"`);
    }

    function addCascadeNode(type) {
      const idx = cascadeGraphState.nodes.length + 1;
      if (type === 'extract') {
        cascadeGraphState.nodes.push({ id: `extract_${idx}`, type: 'extract', extractors: [{ target: 'entity', kind: 'ipv4' }] });
      } else if (type === 'tool') {
        cascadeGraphState.nodes.push({ id: `tool_${idx}`, type: 'tool', tool: 'ip_reputation', params: { ip: 'extracted.ip' } });
      } else if (type === 'review') {
        cascadeGraphState.nodes.push({ id: `review_${idx}`, type: 'review', queue: 'default', reason: 'Escalate for human review' });
      } else if (type === 'stop') {
        cascadeGraphState.nodes.push({ id: `stop_${idx}`, type: 'stop', reason: 'Early exit' });
      } else {
        cascadeGraphState.nodes.push({
          id: `decision_${idx}`,
          type: 'decision',
          questions: { flag: { type: 'noul', instructions: 'Does this condition hold?' } },
        });
      }
      rebuildCascadeLinearEdges();
      renderCascadeSteps(cascadeGraphState);
    }

    function removeCascadeNode(ni) {
      cascadeGraphState.nodes.splice(ni, 1);
      rebuildCascadeLinearEdges();
      renderCascadeSteps(cascadeGraphState);
    }

    function moveCascadeNode(ni, delta) {
      const target = ni + delta;
      if (target < 0 || target >= cascadeGraphState.nodes.length) return;
      const nodes = cascadeGraphState.nodes;
      [nodes[ni], nodes[target]] = [nodes[target], nodes[ni]];
      rebuildCascadeLinearEdges();
      renderCascadeSteps(cascadeGraphState);
    }

    function addCascadeQuestion(ni, qtype) {
      const node = cascadeGraphState.nodes[ni];
      const idx = Object.keys(node.questions || {}).length + 1;
      if (qtype === 'noul') {
        node.questions[`flag_${idx}`] = { type: 'noul', instructions: 'Does this apply?' };
      } else if (qtype === 'score') {
        node.questions[`score_${idx}`] = { type: 'score', instructions: 'Rate 0-2.', criteria: ['Low', 'Medium', 'High'] };
      } else {
        node.questions[`choice_${idx}`] = { type: 'choice', instructions: 'Pick one.', criteria: { a: 'Option A', b: 'Option B' } };
      }
      renderCascadeSteps(cascadeGraphState);
    }

    function renameCascadeQuestion(ni, oldKey, newKey) {
      const trimmed = newKey.trim();
      if (!trimmed || trimmed === oldKey) return;
      const qs = cascadeGraphState.nodes[ni].questions;
      const rebuilt = {};
      for (const [k, v] of Object.entries(qs)) {
        rebuilt[k === oldKey ? trimmed : k] = v;
      }
      cascadeGraphState.nodes[ni].questions = rebuilt;
      syncCascadeToJson();
    }

    function addCascadeChoiceOption(ni, qk) {
      const q = cascadeGraphState.nodes[ni].questions[qk];
      if (!q.criteria || typeof q.criteria !== 'object') q.criteria = {};
      const n = Object.keys(q.criteria).length + 1;
      q.criteria[`option_${n}`] = '';
      renderCascadeSteps(cascadeGraphState);
    }

    function renameCascadeChoiceOption(ni, qk, oldOpt, newOpt) {
      const trimmed = newOpt.trim();
      if (!trimmed || trimmed === oldOpt) return;
      const crit = cascadeGraphState.nodes[ni].questions[qk].criteria;
      const rebuilt = {};
      for (const [k, v] of Object.entries(crit)) {
        rebuilt[k === oldOpt ? trimmed : k] = v;
      }
      cascadeGraphState.nodes[ni].questions[qk].criteria = rebuilt;
      syncCascadeToJson();
    }

    function removeCascadeChoiceOption(ni, qk, opt) {
      delete cascadeGraphState.nodes[ni].questions[qk].criteria[opt];
      renderCascadeSteps(cascadeGraphState);
    }

    function setCascadeNoulDesc(ni, qk, side, val) {
      const q = cascadeGraphState.nodes[ni].questions[qk];
      const crit = {
        yes: (q.criteria && (q.criteria.yes ?? q.criteria.true)) || '',
        no: (q.criteria && (q.criteria.no ?? q.criteria.false)) || '',
      };
      crit[side] = val;
      if (crit.yes.trim() || crit.no.trim()) {
        q.criteria = {
          yes: crit.yes.trim() || 'The answer is yes.',
          no: crit.no.trim() || 'The answer is no.',
        };
      } else {
        delete q.criteria;
      }
      syncCascadeToJson();
    }

    function removeCascadeQuestion(ni, key) {
      delete cascadeGraphState.nodes[ni].questions[key];
      renderCascadeSteps(cascadeGraphState);
    }

    function renderCascadeSteps(graph) {
      const colors = {
        extract: 'border-l-cyan-500 text-cyan-300',
        decision: 'border-l-indigo-500 text-indigo-300',
        tool: 'border-l-amber-500 text-amber-300',
        review: 'border-l-rose-500 text-rose-300',
        stop: 'border-l-slate-500 text-slate-300',
      };
      document.getElementById('cascade-steps-view').innerHTML = (graph.nodes || []).map((n, ni) => {
        const cls = colors[n.type] || 'border-l-slate-500 text-slate-300';
        let body = '';
        if (n.type === 'extract') {
          body = (n.extractors || []).map((ex, ei) => `
            <div class="flex items-center gap-1.5">
              <input value="${escapeHtml(ex.target)}" oninput="cascadeGraphState.nodes[${ni}].extractors[${ei}].target=this.value; syncCascadeToJson()" placeholder="target" class="w-28 bg-[#0f1523] border border-white/[0.08] rounded px-2 py-1 text-xs font-mono text-slate-100" />
              <select onchange="cascadeGraphState.nodes[${ni}].extractors[${ei}].kind=this.value; renderCascadeSteps(cascadeGraphState)" class="bg-[#0f1523] border border-white/[0.08] rounded px-2 py-1 text-xs text-slate-100">
                ${['ipv4', 'email', 'url', 'regex', 'path'].map(k => `<option value="${k}" ${ex.kind === k ? 'selected' : ''}>${k}</option>`).join('')}
              </select>
              ${(ex.kind === 'regex' || ex.kind === 'path') ? `<input value="${escapeHtml(ex.pattern || '')}" oninput="cascadeGraphState.nodes[${ni}].extractors[${ei}].pattern=this.value || null; syncCascadeToJson()" placeholder="pattern (${ex.kind})" class="flex-1 bg-[#0f1523] border border-white/[0.08] rounded px-2 py-1 text-xs font-mono text-slate-200" />` : '<span class="text-[11px] text-slate-400 italic">built-in pattern</span>'}
            </div>`).join('');
        } else if (n.type === 'tool') {
          const isDynamic = Boolean(n.tool_from);
          const paramRows = Object.entries(n.params || {}).map(([pk, pv]) => `
            <div class="flex items-center gap-1.5">
              <span class="text-[11px] font-mono text-slate-300 w-16 truncate">${escapeHtml(pk)}</span>
              <span class="text-slate-500 text-xs">←</span>
              <input value="${escapeHtml(pv)}" oninput="cascadeGraphState.nodes[${ni}].params['${escapeHtml(pk)}']=this.value; syncCascadeToJson()" class="flex-1 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs font-mono text-slate-100" />
            </div>`).join('');
          body = `
            <div class="flex items-center gap-1.5">
              <span class="text-[11px] text-slate-400 shrink-0">${isDynamic ? 'Tool from' : 'Tool'}</span>
              <input value="${escapeHtml(isDynamic ? n.tool_from : (n.tool || ''))}"
                     oninput="if (${isDynamic}) { cascadeGraphState.nodes[${ni}].tool_from=this.value; } else { cascadeGraphState.nodes[${ni}].tool=this.value; } syncCascadeToJson()"
                     class="flex-1 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs font-mono text-amber-200" />
            </div>
            ${paramRows}`;
        } else if (n.type === 'stop' || n.type === 'review') {
          const extra = n.type === 'review' ? `
            <div class="flex items-center gap-1.5">
              <span class="text-[11px] text-slate-400 w-14 shrink-0">Queue</span>
              <input value="${escapeHtml(n.queue || 'default')}" oninput="cascadeGraphState.nodes[${ni}].queue=this.value || 'default'; syncCascadeToJson()" class="flex-1 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs font-mono text-rose-200" />
            </div>` : '';
          body = `
            <div class="flex items-center gap-1.5">
              <span class="text-[11px] text-slate-400 w-14 shrink-0">Reason</span>
              <input value="${escapeHtml(n.reason || '')}" oninput="cascadeGraphState.nodes[${ni}].reason=this.value; syncCascadeToJson()" placeholder="Reason" class="flex-1 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-slate-200" />
            </div>${extra}`;
        } else {
          const qCards = Object.entries(n.questions || {}).map(([qk, qv]) => {
            let critHtml = '';
            if (qv.type === 'noul') {
              const yv = (qv.criteria && (qv.criteria.yes ?? qv.criteria.true)) || '';
              const nv = (qv.criteria && (qv.criteria.no ?? qv.criteria.false)) || '';
              critHtml = `<div class="space-y-1 pl-2 border-l border-slate-800">
                <div class="flex items-center gap-1.5">
                  <span class="w-10 text-[11px] font-mono text-indigo-300">yes</span>
                  <input value="${escapeHtml(yv)}" oninput="setCascadeNoulDesc(${ni}, '${escapeHtml(qk)}', 'yes', this.value)" placeholder="Optional 'yes' description" class="flex-1 bg-slate-900 border border-slate-800 rounded px-2 py-0.5 text-[11px] text-slate-200" />
                </div>
                <div class="flex items-center gap-1.5">
                  <span class="w-10 text-[11px] font-mono text-slate-400">no</span>
                  <input value="${escapeHtml(nv)}" oninput="setCascadeNoulDesc(${ni}, '${escapeHtml(qk)}', 'no', this.value)" placeholder="Optional 'no' description" class="flex-1 bg-slate-900 border border-slate-800 rounded px-2 py-0.5 text-[11px] text-slate-200" />
                </div>
              </div>`;
            } else if (qv.type === 'choice' && qv.criteria) {
              critHtml = `<div class="space-y-1 pl-2 border-l border-slate-800">
                ${Object.entries(qv.criteria).map(([ok, ov]) => `
                  <div class="flex items-center gap-1.5">
                    <input value="${escapeHtml(ok)}" onchange="renameCascadeChoiceOption(${ni}, '${escapeHtml(qk)}', '${escapeHtml(ok)}', this.value)" class="w-40 min-w-[160px] shrink-0 bg-[#0f1523] border border-white/[0.08] rounded px-2 py-1 text-[11px] font-mono text-emerald-300" />
                    <input value="${escapeHtml(ov)}" oninput="cascadeGraphState.nodes[${ni}].questions['${escapeHtml(qk)}'].criteria['${escapeHtml(ok)}']=this.value; syncCascadeToJson()" placeholder="description" class="flex-1 min-w-0 bg-[#1a1e2c] border border-white/[0.06] rounded px-2 py-1 text-[11px] text-slate-200" />
                    <button type="button" onclick="removeCascadeChoiceOption(${ni}, '${escapeHtml(qk)}', '${escapeHtml(ok)}')" class="text-[11px] text-slate-400 hover:text-rose-400 px-1">×</button>
                  </div>`).join('')}
                <button type="button" onclick="addCascadeChoiceOption(${ni}, '${escapeHtml(qk)}')" class="text-[10px] text-emerald-400 hover:underline">+ Add choice</button>
              </div>`;
            }
            return `<div class="p-2 rounded bg-slate-900/70 border border-slate-800 space-y-1.5">
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-center gap-1.5">
                  <input value="${escapeHtml(qk)}" onchange="renameCascadeQuestion(${ni}, '${escapeHtml(qk)}', this.value)" class="w-32 bg-slate-950 border border-slate-700 rounded px-1.5 py-0.5 text-xs font-mono text-slate-100" />
                  ${typeBadge(qv.type)}
                </div>
                <button type="button" onclick="removeCascadeQuestion(${ni}, '${escapeHtml(qk)}')" class="text-[11px] text-slate-400 hover:text-rose-400">×</button>
              </div>
              <input value="${escapeHtml(qv.instructions || '')}" oninput="cascadeGraphState.nodes[${ni}].questions['${escapeHtml(qk)}'].instructions=this.value; syncCascadeToJson()" class="w-full bg-slate-950 border border-slate-800 rounded px-2 py-1 text-xs text-slate-200" />
              ${critHtml}
            </div>`;
          }).join('');
          body = `${qCards}
            <div class="flex items-center gap-1.5 pt-0.5">
              <button type="button" onclick="addCascadeQuestion(${ni}, 'noul')" class="text-[10px] text-indigo-300 hover:underline">+ Binary</button>
              <button type="button" onclick="addCascadeQuestion(${ni}, 'choice')" class="text-[10px] text-emerald-300 hover:underline">+ Choice</button>
              <button type="button" onclick="addCascadeQuestion(${ni}, 'score')" class="text-[10px] text-amber-300 hover:underline">+ Score</button>
            </div>`;
        }

        const outgoingEdges = (graph.edges || []).filter(e => e.source === n.id);
        const nextNode = (graph.nodes || [])[ni + 1];
        const edgesToRender = outgoingEdges.length
          ? outgoingEdges
          : ((nextNode && n.type !== 'stop' && n.type !== 'review') ? [{ source: n.id, target: nextNode.id, when: [] }] : []);
        const ops = ['==', '!=', '>=', '>', '<=', '<', 'exists', 'in'];
        const edgeHtml = edgesToRender.map(edge => {
          const conds = edge.when || [];
          const condRows = conds.map((c, ci) => `
            <div class="flex items-center gap-1.5">
              <input value="${escapeHtml(c.path || '')}" oninput="updateEdgeFilter('${escapeHtml(n.id)}','${escapeHtml(edge.target)}',${ci},'path',this.value)" placeholder="decisions.node.field" class="flex-1 min-w-0 bg-[#090d16] border border-white/[0.1] rounded px-2 py-0.5 text-[11px] font-mono text-amber-200" />
              <select onchange="updateEdgeFilter('${escapeHtml(n.id)}','${escapeHtml(edge.target)}',${ci},'op',this.value)" class="bg-[#090d16] border border-white/[0.1] rounded px-1.5 py-0.5 text-[11px] font-mono text-slate-200">
                ${ops.map(op => `<option value="${op}" ${c.op === op ? 'selected' : ''}>${op}</option>`).join('')}
              </select>
              <input value="${escapeHtml(c.value ?? '')}" oninput="updateEdgeFilter('${escapeHtml(n.id)}','${escapeHtml(edge.target)}',${ci},'value',this.value)" placeholder="value" class="w-24 bg-[#090d16] border border-white/[0.1] rounded px-2 py-0.5 text-[11px] font-mono text-slate-100" />
              <button type="button" onclick="removeEdgeFilter('${escapeHtml(n.id)}','${escapeHtml(edge.target)}',${ci})" class="text-slate-400 hover:text-rose-400 text-xs px-1">×</button>
            </div>`).join('');
          return `
            <div class="ml-4 pl-3 py-1.5 border-l-2 border-dashed border-slate-700/80 space-y-1.5">
              <div class="flex items-center justify-between text-[11px]">
                <span class="text-slate-400 font-mono">↓ ${escapeHtml(n.id)} → ${escapeHtml(edge.target)} ${conds.length ? `<span class="text-amber-300">(${conds.length} filter${conds.length > 1 ? 's' : ''})</span>` : '<span class="text-slate-500">(else / always)</span>'}</span>
                <button type="button" onclick="addEdgeFilter('${escapeHtml(n.id)}','${escapeHtml(edge.target)}')" class="text-[10px] px-2 py-0.5 rounded bg-amber-950/60 hover:bg-amber-900/60 text-amber-200 border border-amber-800/60">+ Add Filter (when)</button>
              </div>
              ${condRows}
            </div>`;
        }).join('');

        const isCollapsed = window._collapsedSteps && window._collapsedSteps.has(n.id);
        return `<div id="builder-step-${escapeHtml(n.id)}" class="p-3 rounded-lg bg-[#131620] border border-white/[0.06] border-l-[3px] ${cls.split(' ')[0]} space-y-2 transition-all">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2 min-w-0">
              <button type="button" onclick="toggleStepCollapse('${escapeHtml(n.id)}')" title="${isCollapsed ? 'Expand step' : 'Collapse step'}" class="text-slate-300 hover:text-white text-xs w-4 text-center">${isCollapsed ? '▸' : '▾'}</button>
              <span class="text-xs font-mono text-slate-400">${ni + 1}.</span>
              <input value="${escapeHtml(n.id)}" onchange="cascadeGraphState.nodes[${ni}].id=this.value.trim()||cascadeGraphState.nodes[${ni}].id; rebuildCascadeLinearEdges(); syncCascadeToJson()" class="bg-[#1a1e2c] border border-white/[0.08] rounded px-2 py-0.5 text-xs font-mono font-semibold text-slate-100 w-36" />
              <span class="text-[10px] uppercase font-semibold ${cls.split(' ')[1]}">${n.type}</span>
            </div>
            <div class="flex items-center gap-1.5 shrink-0">
              <button type="button" onclick="moveCascadeNode(${ni}, -1)" ${ni === 0 ? 'disabled' : ''} title="Move step up" class="px-1.5 py-0.5 rounded bg-[#1a1e2c] hover:bg-slate-700 disabled:opacity-30 text-xs text-slate-200">↑</button>
              <button type="button" onclick="moveCascadeNode(${ni}, 1)" ${ni === (graph.nodes.length - 1) ? 'disabled' : ''} title="Move step down" class="px-1.5 py-0.5 rounded bg-[#1a1e2c] hover:bg-slate-700 disabled:opacity-30 text-xs text-slate-200">↓</button>
              <button type="button" onclick="removeCascadeNode(${ni})" class="text-xs text-slate-300 hover:text-rose-400 ml-1">Remove</button>
            </div>
          </div>
          ${isCollapsed ? '' : body}
        </div>${edgeHtml}`;
      }).join('');
      syncCascadeToJson();
      renderDagCanvas();
    }

    let pipelineViewMode = 'canvas';
    let dagNodePos = {};
    let dagWireSource = null;
    let lastCascadeTrace = null;

    function setPipelineViewMode(mode) {
      pipelineViewMode = mode;
      document.getElementById('cascade-canvas-wrap').classList.toggle('hidden', mode !== 'canvas');
      document.getElementById('cascade-steps-view').classList.toggle('hidden', mode === 'canvas');
      document.getElementById('btn-mode-list').className = mode === 'list' ? 'px-2 py-0.5 rounded bg-indigo-600 text-white font-medium' : 'px-2 py-0.5 rounded text-slate-400 hover:text-white';
      document.getElementById('btn-mode-canvas').className = mode === 'canvas' ? 'px-2 py-0.5 rounded bg-indigo-600 text-white font-medium' : 'px-2 py-0.5 rounded text-slate-400 hover:text-white';
      if (mode === 'canvas') renderDagCanvas();
    }

    function autoLayoutCanvas() {
      const nodes = (cascadeGraphState && cascadeGraphState.nodes) || [];
      dagNodePos = {};
      nodes.forEach((n, idx) => {
        const col = idx % 3;
        const row = Math.floor(idx / 3);
        dagNodePos[n.id] = { x: 28 + col * 240, y: 28 + row * 130 };
      });
      renderDagCanvas();
    }

    function dagClickOutPort(nodeId, ev) {
      ev.stopPropagation();
      dagWireSource = dagWireSource === nodeId ? null : nodeId;
      document.getElementById('canvas-hint').textContent = dagWireSource
        ? `Wiring from "${dagWireSource}" — click an input port (left ●) on target node`
        : 'Drag nodes to position · Click output port (right ●) then input port (left ●) to wire an edge · Click edge label to remove';
      renderDagCanvas();
    }

    function dagClickInPort(targetId, ev) {
      ev.stopPropagation();
      if (!dagWireSource || dagWireSource === targetId) return;
      cascadeGraphState.edges = cascadeGraphState.edges || [];
      if (!cascadeGraphState.edges.some(e => e.source === dagWireSource && e.target === targetId)) {
        cascadeGraphState.edges.push({ source: dagWireSource, target: targetId, when: [] });
      }
      dagWireSource = null;
      document.getElementById('canvas-hint').textContent = 'Edge connected! Switch to List to edit node details or add when-filters.';
      renderDagCanvas();
    }

    function dagRemoveEdge(edgeIdx) {
      cascadeGraphState.edges.splice(edgeIdx, 1);
      renderDagCanvas();
    }

    function renderDagCanvas() {
      const nodesEl = document.getElementById('dag-nodes');
      const svgEl = document.getElementById('dag-svg');
      if (!nodesEl || !svgEl || !cascadeGraphState) return;
      const nodes = cascadeGraphState.nodes || [];
      const edges = cascadeGraphState.edges || [];
      nodes.forEach((n, idx) => {
        if (!dagNodePos[n.id]) {
          dagNodePos[n.id] = { x: 28 + (idx % 3) * 240, y: 28 + Math.floor(idx / 3) * 130 };
        }
      });

      const traceByNode = {};
      if (lastCascadeTrace && lastCascadeTrace.steps) {
        for (const s of lastCascadeTrace.steps) traceByNode[s.node_id] = s;
      }

      const typeStyles = {
        extract: 'border-cyan-500/70 bg-cyan-950/30 text-cyan-300',
        decision: 'border-indigo-500/70 bg-indigo-950/30 text-indigo-300',
        tool: 'border-amber-500/70 bg-amber-950/30 text-amber-300',
        review: 'border-rose-500/70 bg-rose-950/30 text-rose-300',
        stop: 'border-slate-500/70 bg-slate-900 text-slate-300',
      };

      const NODE_W = 190, NODE_H = 74;
      nodesEl.innerHTML = nodes.map((n) => {
        const pos = dagNodePos[n.id];
        const st = typeStyles[n.type] || typeStyles.decision;
        const ran = traceByNode[n.id];
        const ring = ran ? 'ring-2 ring-emerald-400/70' : '';
        const wireHighlight = dagWireSource === n.id ? 'ring-2 ring-amber-400' : '';
        const summary = n.type === 'decision'
          ? `${Object.keys(n.questions || {}).length} question(s)`
          : n.type === 'tool' ? (n.tool || n.tool_from || 'tool')
          : n.type === 'extract' ? (n.extractors || []).map(e => e.target).join(', ')
          : (n.reason || n.queue || n.type);
        return `<div data-node-id="${escapeHtml(n.id)}" style="left:${pos.x}px; top:${pos.y}px; width:${NODE_W}px; min-height:${NODE_H}px;" class="dag-node absolute rounded-lg border ${st} ${ring} ${wireHighlight} bg-[#161e2e] p-2.5 shadow-lg cursor-grab active:cursor-grabbing">
          <button type="button" onclick="dagClickInPort('${escapeHtml(n.id)}', event)" title="Input port" class="absolute -left-2 top-1/2 -translate-y-1/2 w-3.5 h-3.5 rounded-full bg-slate-700 hover:bg-indigo-400 border-2 border-[#090d16]"></button>
          <button type="button" onclick="dagClickOutPort('${escapeHtml(n.id)}', event)" title="Output port (click to wire)" class="absolute -right-2 top-1/2 -translate-y-1/2 w-3.5 h-3.5 rounded-full ${dagWireSource === n.id ? 'bg-amber-400' : 'bg-indigo-500 hover:bg-amber-400'} border-2 border-[#090d16]"></button>
          <div class="flex items-center justify-between text-[10px] uppercase tracking-wider font-semibold">
            <span>${escapeHtml(n.type)}</span>
            ${ran ? `<span class="text-emerald-300 font-mono">${ran.elapsed_ms.toFixed(0)}ms</span>` : ''}
          </div>
          <div class="font-mono text-xs font-semibold text-white truncate mt-0.5">${escapeHtml(n.id)}</div>
          <div class="text-[10px] text-slate-400 truncate mt-0.5">${escapeHtml(summary)}</div>
        </div>`;
      }).join('');

      // Render smooth Bezier edges
      const svgPaths = edges.map((e, ei) => {
        const a = dagNodePos[e.source], b = dagNodePos[e.target];
        if (!a || !b) return '';
        const x1 = a.x + NODE_W, y1 = a.y + NODE_H / 2;
        const x2 = b.x, y2 = b.y + NODE_H / 2;
        const dx = Math.max(40, Math.abs(x2 - x1) * 0.5);
        const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
        const label = e.is_else ? 'else' : ((e.when && e.when.length) ? `${e.when.length} filter(s)` : ((e.when_any && e.when_any.length) ? 'or-filter' : ''));
        const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
        return `<g>
          <path d="${d}" fill="none" stroke="${e.is_else ? '#f59e0b' : '#6366f1'}" stroke-width="2" marker-end="url(#dag-arrow)" />
          ${label ? `<text x="${mx}" y="${my - 6}" text-anchor="middle" fill="#cbd5e1" font-size="10" font-family="monospace" class="pointer-events-auto cursor-pointer" onclick="dagRemoveEdge(${ei})">${escapeHtml(label)} ×</text>` : ''}
        </g>`;
      }).join('');
      svgEl.innerHTML = `<defs><marker id="dag-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#818cf8"/></marker></defs>${svgPaths}`;

      // Wire pointer drag on node cards
      nodesEl.querySelectorAll('.dag-node').forEach(el => {
        el.onpointerdown = (ev) => {
          if (ev.target.tagName === 'BUTTON') return;
          const nid = el.getAttribute('data-node-id');
          const startX = ev.clientX, startY = ev.clientY;
          const orig = { ...dagNodePos[nid] };
          const onMove = (mev) => {
            dagNodePos[nid] = {
              x: Math.max(8, orig.x + (mev.clientX - startX)),
              y: Math.max(8, orig.y + (mev.clientY - startY)),
            };
            renderDagCanvas();
          };
          const onUp = () => {
            window.removeEventListener('pointermove', onMove);
            window.removeEventListener('pointerup', onUp);
          };
          window.addEventListener('pointermove', onMove);
          window.addEventListener('pointerup', onUp);
        };
      });
    }

    function loadIpCascadePreset() {
      cascadeGraphState = JSON.parse(JSON.stringify(IP_CASCADE_PRESET));
      const nameEl = document.getElementById('pipeline-name-input');
      if (nameEl) nameEl.value = cascadeGraphState.name || '';
      const stateEl = document.getElementById('cascade-state-input');
      if (stateEl) stateEl.value = 'Suspicious login attempt from 185.220.101.4 on admin account #4821.';
      renderCascadeSteps(cascadeGraphState);
      renderSelectedPipelineVersions(cascadeGraphState.name);
      renderPendingPipelinePreview(cascadeGraphState);
    }

    function newBlankPipeline() {
      cascadeGraphState = {
        name: 'new_pipeline',
        description: '1-node decision pipeline',
        nodes: [
          {
            id: 'decide',
            type: 'decision',
            questions: {
              should_proceed: {
                type: 'noul',
                instructions: 'Should this request proceed?',
              },
            },
          },
        ],
        edges: [],
      };
      const nameEl = document.getElementById('pipeline-name-input');
      if (nameEl) nameEl.value = cascadeGraphState.name;
      renderCascadeSteps(cascadeGraphState);
      renderSelectedPipelineVersions(cascadeGraphState.name);
      renderPendingPipelinePreview(cascadeGraphState);
      toast('Started new 1-node pipeline draft');
    }

    function updatePipelineName(val) {
      if (!cascadeGraphState) return;
      cascadeGraphState.name = val.trim() || 'unnamed_pipeline';
      syncCascadeToJson();
    }

    async function initCascadesTab() {
      const r = await fetch('/tools', { headers: apiHeaders() });
      if (r.ok) {
        const tools = await r.json();
        document.getElementById('cascade-tools-badge').textContent = `Tools: ${tools.join(', ') || 'none'}`;
      }
      await refreshSavedGraphs();
      if (!cascadeGraphState) loadIpCascadePreset();
    }

    async function refreshSavedGraphs(selectName = null, selectVersion = null) {
      const r = await fetch('/pipelines', { headers: apiHeaders() });
      const rows = r.ok ? await r.json() : [];
      window._savedGraphs = rows;

      const names = [...new Set(rows.map(g => g.name))];
      const picker = document.getElementById('pipeline-picker');
      if (picker) {
        const prev = selectName || picker.value || (names[0] || '');
        picker.innerHTML = names.length
          ? names.map(n => {
              const vs = rows.filter(g => g.name === n);
              const active = vs.find(g => g.status === 'active');
              const latest = vs[0];
              const badge = active ? `v${active.version} active` : `v${latest.version} ${latest.status}`;
              return `<option value="${escapeHtml(n)}" ${n === prev ? 'selected' : ''}>${escapeHtml(n)} (${badge})</option>`;
            }).join('')
          : '<option value="">No saved pipelines yet</option>';
        if (selectName && names.includes(selectName)) picker.value = selectName;
      }

      const activeName = selectName || (picker ? picker.value : '') || (cascadeGraphState?.name || '');
      renderSelectedPipelineVersions(activeName);
      if (selectName && selectVersion != null) {
        const idx = rows.findIndex(g => g.name === selectName && g.version === selectVersion);
        if (idx >= 0) loadSavedGraph(idx, true);
      } else if (activeName && (!cascadeGraphState || cascadeGraphState.name !== activeName)) {
        const idx = rows.findIndex(g => g.name === activeName && g.status === 'active');
        const fallbackIdx = idx >= 0 ? idx : rows.findIndex(g => g.name === activeName);
        if (fallbackIdx >= 0) loadSavedGraph(fallbackIdx, true);
      }
    }

    function onPipelinePickerChange() {
      const picker = document.getElementById('pipeline-picker');
      const name = picker ? picker.value : '';
      if (!name) return;
      const rows = window._savedGraphs || [];
      const idx = rows.findIndex(g => g.name === name && g.status === 'active');
      const fallbackIdx = idx >= 0 ? idx : rows.findIndex(g => g.name === name);
      if (fallbackIdx >= 0) loadSavedGraph(fallbackIdx);
      renderSelectedPipelineVersions(name);
    }

    function renderSelectedPipelineVersions(name) {
      const rows = (window._savedGraphs || [])
        .map((g, idx) => ({ g, idx }))
        .filter(({ g }) => !name || g.name === name);
      document.getElementById('cascade-versions-bar').innerHTML = rows.length
        ? rows.map(({ g, idx }) => `
          <div class="p-2 rounded-lg bg-[#090d16] border border-white/[0.07] flex items-center justify-between gap-2">
            <div class="font-mono text-slate-200 truncate">
              <span class="font-semibold">${escapeHtml(g.name)}</span>
              <span class="text-slate-400">v${g.version}</span>
              <span class="ml-1.5 text-[10px] px-1.5 py-0.5 rounded ${g.status === 'active' ? 'bg-emerald-950 text-emerald-300 border border-emerald-800' : 'bg-slate-800 text-slate-300'}">${escapeHtml(g.status)}</span>
            </div>
            <div class="flex items-center gap-1.5 shrink-0">
              ${(rows.length > 1 && g.status !== 'active') ? `<button type="button" onclick="loadSavedGraph(${idx})" class="px-2 py-0.5 rounded bg-[#1a1e2c] hover:bg-slate-700 text-slate-200 border border-white/[0.08]">Load</button>` : ''}
              <button type="button" onclick="runPipelineAutoTest('${escapeHtml(g.name)}', ${g.version})" class="px-2 py-0.5 rounded bg-[#1a1e2c] hover:bg-slate-700 text-slate-200 border border-white/[0.08]">Auto-Test</button>
              <button type="button" onclick="runShadowReplay('${escapeHtml(g.name)}', ${g.version})" class="px-2 py-0.5 rounded bg-[#1a1e2c] hover:bg-slate-700 text-slate-200 border border-white/[0.08]">Shadow Replay</button>
              ${g.status === 'active' ? '' : `<button type="button" onclick="promoteGraphVersion('${escapeHtml(g.name)}', ${g.version})" class="px-2 py-0.5 rounded bg-emerald-700 hover:bg-emerald-600 text-white">${g.status === 'archived' ? 'Rollback' : 'Promote'}</button>`}
            </div>
          </div>`).join('')
        : '<div class="text-[11px] text-slate-500">No saved versions for this pipeline yet — click Save New Version below.</div>';
    }

    function loadSavedGraph(idx, silent = false) {
      const g = (window._savedGraphs || [])[idx];
      if (!g) return;
      cascadeGraphState = JSON.parse(JSON.stringify(g.spec_json));
      cascadeGraphState.name = g.name;
      const nameEl = document.getElementById('pipeline-name-input');
      if (nameEl) nameEl.value = g.name;
      const picker = document.getElementById('pipeline-picker');
      if (picker) picker.value = g.name;
      const stateEl = document.getElementById('cascade-state-input');
      if (stateEl) {
        if (g.spec_json && g.spec_json.demo_state !== undefined && g.spec_json.demo_state !== null) {
          stateEl.value = typeof g.spec_json.demo_state === 'string'
            ? g.spec_json.demo_state
            : JSON.stringify(g.spec_json.demo_state, null, 2);
        } else {
          stateEl.value = '';
        }
      }
      const dslEl = document.getElementById('cascade-dsl-input');
      if (dslEl) dslEl.value = '';
      const teleEl = document.getElementById('cascade-telemetry');
      if (teleEl) teleEl.textContent = `${g.name} v${g.version} (${g.status}) · ready`;
      renderCascadeSteps(cascadeGraphState);
      renderSelectedPipelineVersions(g.name);
      renderPendingPipelinePreview(cascadeGraphState);
      if (!silent) toast(`Loaded ${g.name} v${g.version}`);
    }

    function renderPendingPipelinePreview(graph) {
      const traceEl = document.getElementById('cascade-trace-view');
      if (!traceEl || !graph || !(graph.nodes || []).length) return;
      const nodes = graph.nodes || [];
      const flowStrip = `<div class="p-3.5 rounded-xl bg-[#090d16] border border-white/[0.06] mb-3 opacity-60" style="background-image: radial-gradient(rgba(148,163,184,0.12) 1px, transparent 1px); background-size: 16px 16px;">
        <div class="text-[10px] uppercase tracking-wider text-slate-400 mb-2.5 flex items-center justify-between">
          <span>Pipeline Preview (Not Run Yet)</span>
          <span class="font-mono text-slate-400">${nodes.length} step${nodes.length === 1 ? '' : 's'} · click Run Pipeline</span>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          ${nodes.map((n, idx) => {
            const pill = n.type === 'extract' ? 'border-cyan-500/40 bg-cyan-950/20 text-cyan-200'
              : n.type === 'tool' ? 'border-amber-500/40 bg-amber-950/20 text-amber-200'
              : n.type === 'review' ? 'border-rose-500/40 bg-rose-950/20 text-rose-200'
              : n.type === 'stop' ? 'border-slate-500/40 bg-slate-800/50 text-slate-300'
              : 'border-indigo-500/40 bg-indigo-950/25 text-indigo-200';
            const arrow = idx < nodes.length - 1 ? '<span class="text-slate-600 font-mono text-xs">→</span>' : '';
            return `<button type="button" onclick="focusPipelineStep('${escapeHtml(n.id)}')" class="text-left px-3 py-2 rounded-lg border border-dashed ${pill} hover:opacity-100 transition min-w-[140px]">
              <div class="flex items-center justify-between gap-3 text-[10px] uppercase tracking-wider">
                <span class="flex items-center gap-1"><span class="w-1.5 h-1.5 rounded-full bg-slate-500"></span>${escapeHtml(n.type)}</span>
                <span class="font-mono text-slate-500">— ms</span>
              </div>
              <div class="font-mono text-xs font-semibold text-slate-200 mt-0.5">${escapeHtml(n.id)}</div>
            </button>${arrow}`;
          }).join('')}
        </div>
      </div>`;
      const cards = nodes.map((n, idx) => {
        const accent = n.type === 'extract' ? 'border-l-cyan-500/50' : n.type === 'tool' ? 'border-l-amber-500/50' : 'border-l-indigo-500/50';
        const hint = n.type === 'decision'
          ? Object.keys(n.questions || {}).map(k => `<span class="px-2 py-0.5 rounded bg-[#1a1e2c] text-slate-400 font-mono text-[11px]">${escapeHtml(k)}</span>`).join(' ')
          : n.type === 'tool' ? `<span class="font-mono text-[11px] text-slate-400">tool: ${escapeHtml(n.tool || n.tool_from || '')}</span>`
          : n.type === 'extract' ? `<span class="font-mono text-[11px] text-slate-400">extract: ${(n.extractors || []).map(e => escapeHtml(e.target)).join(', ')}</span>`
          : `<span class="font-mono text-[11px] text-slate-400">${escapeHtml(n.reason || n.type)}</span>`;
        return `<div id="trace-step-${escapeHtml(n.id)}" class="p-3.5 rounded-lg bg-[#131620] border border-dashed border-white/[0.06] border-l-[3px] ${accent} opacity-55 space-y-2">
          <div class="flex items-center justify-between text-xs">
            <span class="font-mono font-semibold text-slate-300">${idx + 1}. ${escapeHtml(n.id)} <span class="text-slate-500 font-normal">(${n.type})</span></span>
            <span class="font-mono text-slate-500">pending</span>
          </div>
          <div class="flex flex-wrap gap-1.5">${hint}</div>
        </div>`;
      }).join('');
      traceEl.innerHTML = flowStrip + cards;
    }

    async function promoteGraphVersion(name, version) {
      const r = await fetch(`/pipelines/${encodeURIComponent(name)}/${version}/promote`, {
        method: 'PATCH',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ target_status: 'active' }),
      });
      if (r.ok) {
        toast(`Promoted ${name} v${version} to active`);
        refreshSavedGraphs();
      }
    }

    async function showGraphMermaid(name, version) {
      const r = await fetch(`/pipelines/${encodeURIComponent(name)}/${version}/mermaid`, { headers: apiHeaders() });
      const txt = await r.text();
      document.getElementById('cascade-telemetry').textContent = `Mermaid · ${name} v${version}`;
      const el = document.getElementById('cascade-trace-view');
      el.innerHTML = `<div class="space-y-3">
        <div id="mermaid-render-box" class="p-4 rounded-lg bg-[#090d16] border border-white/[0.08] overflow-auto flex justify-center"></div>
        <details><summary class="text-xs text-slate-400 cursor-pointer">Raw Mermaid Source</summary><pre class="mt-2 p-3 rounded-lg bg-[#090d16] border border-white/[0.08] text-xs font-mono text-cyan-200 overflow-auto">${escapeHtml(txt)}</pre></details>
      </div>`;
      if (window.mermaid) {
        try {
          mermaid.initialize({ startOnLoad: false, theme: 'dark' });
          const { svg } = await mermaid.render(`m_${Date.now()}`, txt);
          document.getElementById('mermaid-render-box').innerHTML = svg;
        } catch {
          document.getElementById('mermaid-render-box').innerHTML = `<pre class="text-xs font-mono text-cyan-200">${escapeHtml(txt)}</pre>`;
        }
      } else {
        document.getElementById('mermaid-render-box').innerHTML = `<pre class="text-xs font-mono text-cyan-200">${escapeHtml(txt)}</pre>`;
      }
    }

    async function runPipelineAutoTest(name, version, autoPromote = false) {
      const traceEl = document.getElementById('cascade-trace-view');
      traceEl.innerHTML = '<div class="p-3 rounded-lg bg-[#161e2e] text-cyan-300 animate-pulse text-xs">Running automated golden-set eval...</div>';
      const r = await fetch(`/pipelines/${encodeURIComponent(name)}/${version}/autotest`, {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ limit: 50, min_accuracy: 0.8, auto_promote: autoPromote }),
      });
      const d = await r.json();
      if (!r.ok) {
        traceEl.innerHTML = `<div class="p-3 rounded-lg bg-rose-950 text-rose-200 text-xs">HTTP ${r.status}: ${escapeHtml(d.detail || JSON.stringify(d))}</div>`;
        return;
      }
      const badge = d.passed
        ? '<span class="px-2 py-0.5 rounded bg-emerald-950 text-emerald-300 border border-emerald-700 font-semibold">PASS</span>'
        : '<span class="px-2 py-0.5 rounded bg-rose-950 text-rose-300 border border-rose-700 font-semibold">FAIL</span>';
      document.getElementById('cascade-telemetry').textContent = `Auto-Test · ${d.passed ? 'PASS' : 'FAIL'} · ${(d.accuracy * 100).toFixed(1)}% (${d.correct_fields}/${d.total_fields})`;
      const regHtml = d.regressions.length
        ? d.regressions.map(rg => `<div class="p-2 rounded bg-[#090d16] border border-white/[0.06] font-mono text-[11px] flex justify-between"><span>${escapeHtml(rg.field)}</span><span>expected <b class="text-emerald-300">${escapeHtml(rg.expected)}</b> · got <b class="text-rose-300">${escapeHtml(rg.got)}</b></span></div>`).join('')
        : '<div class="text-xs text-emerald-300">0 regressions across all golden samples.</div>';
      traceEl.innerHTML = `<div class="p-4 rounded-lg bg-[#161e2e] border border-white/[0.08] space-y-3 text-xs">
        <div class="flex items-center justify-between">
          <div class="font-semibold text-white">Auto-Test: ${escapeHtml(name)} v${version} ${badge}</div>
          ${d.passed && !d.auto_promoted ? `<button type="button" onclick="promoteGraphVersion('${escapeHtml(name)}', ${version})" class="px-2.5 py-1 rounded bg-emerald-700 hover:bg-emerald-600 text-white text-[11px]">Promote Now</button>` : ''}
        </div>
        <div class="grid grid-cols-3 gap-2 font-mono tabular-nums">
          <div class="p-2 rounded bg-[#090d16]"><div class="text-slate-400 text-[10px]">Accuracy</div><div class="text-sm ${d.passed ? 'text-emerald-300' : 'text-rose-300'}">${(d.accuracy * 100).toFixed(1)}%</div></div>
          <div class="p-2 rounded bg-[#090d16]"><div class="text-slate-400 text-[10px]">Fields</div><div class="text-sm text-white">${d.correct_fields}/${d.total_fields}</div></div>
          <div class="p-2 rounded bg-[#090d16]"><div class="text-slate-400 text-[10px]">Avg Latency</div><div class="text-sm text-indigo-300">${d.avg_latency_ms} ms</div></div>
        </div>
        <div class="space-y-1.5">${regHtml}</div>
      </div>`;
      if (d.auto_promoted) {
        toast(`Auto-Test passed & promoted ${name} v${version}`);
        refreshSavedGraphs(name, version);
      }
    }

    async function runShadowReplay(name, version) {
      const traceEl = document.getElementById('cascade-trace-view');
      traceEl.innerHTML = '<div class="p-3 rounded-lg bg-[#161e2e] text-indigo-300 animate-pulse text-xs">Running offline shadow replay...</div>';
      const r = await fetch(`/pipelines/${encodeURIComponent(name)}/${version}/replay`, {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ limit: 50, replay_recorded_tools: true }),
      });
      const data = await r.json();
      if (!r.ok) {
        traceEl.innerHTML = `<div class="p-3 rounded-lg bg-rose-950 text-rose-200 text-xs">HTTP ${r.status}: ${escapeHtml(data.detail || JSON.stringify(data))}</div>`;
        return;
      }
      document.getElementById('cascade-telemetry').textContent = `Shadow Replay · ${data.replayed_runs} runs · ${(data.agreement_rate * 100).toFixed(1)}% agreement`;
      const diffsHtml = data.diffs.length
        ? data.diffs.map(d => `<div class="p-2 rounded bg-[#090d16] border border-white/[0.06] font-mono text-[11px] flex justify-between"><span>${escapeHtml(d.node_id)}.${escapeHtml(d.field)}</span><span>${escapeHtml(d.baseline_decision)} → <b class="text-amber-300">${escapeHtml(d.candidate_decision)}</b></span></div>`).join('')
        : '<div class="text-xs text-emerald-300">100% agreement across all replayed decisions (0 diffs).</div>';
      traceEl.innerHTML = `<div class="p-4 rounded-lg bg-[#161e2e] border border-white/[0.08] space-y-3 text-xs">
        <div class="font-semibold text-white">Offline Shadow Replay: ${escapeHtml(name)} v${version}</div>
        <div class="grid grid-cols-3 gap-2 font-mono tabular-nums">
          <div class="p-2 rounded bg-[#090d16]"><div class="text-slate-400 text-[10px]">Runs</div><div class="text-sm text-white">${data.replayed_runs}</div></div>
          <div class="p-2 rounded bg-[#090d16]"><div class="text-slate-400 text-[10px]">Agreement</div><div class="text-sm text-emerald-300">${(data.agreement_rate * 100).toFixed(1)}%</div></div>
          <div class="p-2 rounded bg-[#090d16]"><div class="text-slate-400 text-[10px]">Avg Latency</div><div class="text-sm text-indigo-300">${data.avg_candidate_ms} ms</div></div>
        </div>
        <div class="space-y-1.5">${diffsHtml}</div>
      </div>`;
    }

    async function runRecalibration(apply) {
      const box = document.getElementById('recal-result');
      box.classList.remove('hidden');
      box.textContent = 'Fitting temperature T...';
      const r = await fetch('/eval/recalibrate', {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ apply_to_active_model: apply }),
      });
      const d = await r.json();
      if (!r.ok) {
        box.innerHTML = `<span class="text-rose-300">HTTP ${r.status}: ${escapeHtml(d.detail || JSON.stringify(d))}</span>`;
        return;
      }
      box.innerHTML = `<div class="space-y-1 text-slate-200">
        <div>Fitted over <b>${d.num_fields}</b> fields: T = <b>${d.current_temperature}</b> → <b class="text-emerald-300">${d.fitted_temperature}</b> ${d.applied_model ? `<span class="text-emerald-400">(applied to ${escapeHtml(d.applied_model)})</span>` : ''}</div>
        <div class="text-slate-400">Before: NLL=${d.before.nll} · Brier=${d.before.brier} · ECE=${d.before.ece}</div>
        <div class="text-emerald-300">After:  NLL=${d.after.nll} · Brier=${d.after.brier} · ECE=${d.after.ece}</div>
      </div>`;
    }

    async function saveCascadeGraph() {
      const graph = JSON.parse(JSON.stringify(cascadeGraphState || {}));
      const nameInput = document.getElementById('pipeline-name-input');
      if (nameInput && nameInput.value.trim()) {
        graph.name = nameInput.value.trim();
      }
      const stateEl = document.getElementById('cascade-state-input');
      if (stateEl && stateEl.value.trim()) {
        const raw = stateEl.value.trim();
        try { graph.demo_state = JSON.parse(raw); } catch { graph.demo_state = raw; }
      }
      const r = await fetch('/pipelines', {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify(graph),
      });
      if (!r.ok) {
        const err = await r.json().catch(() => ({}));
        toast(`Save failed (${r.status}): ${err.detail || 'unknown error'}`);
        return;
      }
      const saved = await r.json();
      toast(`Saved ${saved.name} v${saved.version}`);
      await refreshSavedGraphs(saved.name, saved.version);
    }

    async function runCascade() {
      const traceEl = document.getElementById('cascade-trace-view');
      traceEl.innerHTML = '<div class="p-3 rounded-lg bg-slate-950 border border-slate-800 text-indigo-300 animate-pulse text-xs">Executing pipeline...</div>';
      const graph = JSON.parse(JSON.stringify(cascadeGraphState || {}));
      renderCascadeSteps(graph);
      const rawState = document.getElementById('cascade-state-input').value.trim();
      let state = rawState;
      try { state = JSON.parse(rawState); } catch {}
      const r = await fetch('/pipelines/run', {
        method: 'POST',
        headers: apiHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ graph, state }),
      });
      const data = await r.json();
      if (!r.ok) {
        traceEl.innerHTML = `<div class="p-3 rounded-lg bg-rose-950 border border-rose-800 text-rose-200 text-xs">HTTP ${r.status}: ${escapeHtml(data.detail || JSON.stringify(data))}</div>`;
        return;
      }
      document.getElementById('cascade-telemetry').textContent = `${data.steps.length} steps · ${data.total_ms.toFixed(1)} ms`;
      const flowStrip = `<div class="p-3.5 rounded-xl bg-[#090d16] border border-white/[0.08] mb-3" style="background-image: radial-gradient(rgba(148,163,184,0.14) 1px, transparent 1px); background-size: 16px 16px;">
        <div class="text-[10px] uppercase tracking-wider text-slate-400 mb-2.5 flex items-center justify-between">
          <span>Live Execution Flow</span>
          <span class="font-mono text-emerald-400">${data.steps.length} hop${data.steps.length === 1 ? '' : 's'} · ${data.total_ms.toFixed(1)} ms</span>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          ${data.steps.map((s, idx) => {
            const pill = s.node_type === 'extract' ? 'border-cyan-500/60 bg-cyan-950/40 text-cyan-200'
              : s.node_type === 'tool' ? 'border-amber-500/60 bg-amber-950/40 text-amber-200'
              : s.node_type === 'review' ? 'border-rose-500/60 bg-rose-950/40 text-rose-200'
              : s.node_type === 'stop' ? 'border-slate-500/60 bg-slate-800 text-slate-200'
              : 'border-indigo-500/60 bg-indigo-950/50 text-indigo-200';
            let summaryLines = [];
            if (s.node_type === 'decision') {
              summaryLines = Object.entries(s.output || {}).map(([k, v]) => `${k}=${v.decision}`);
            } else if (s.node_type === 'extract') {
              summaryLines = Object.entries(s.output || {}).map(([k, v]) => `${k}=${v}`);
            } else if (s.node_type === 'tool') {
              summaryLines = ['tool output'];
            }
            const summaryHtml = summaryLines.map(line => `<div class="text-[11px] text-slate-200 font-mono leading-snug">${escapeHtml(line)}</div>`).join('');
            const arrow = idx < data.steps.length - 1 ? '<span class="text-slate-400 font-mono text-xs">→</span>' : '';
            return `<button type="button" onclick="focusPipelineStep('${escapeHtml(s.node_id)}')" class="text-left px-3 py-2 rounded-lg border ${pill} hover:brightness-110 transition shadow-md min-w-[150px]">
              <div class="flex items-center justify-between gap-3 text-[10px] uppercase tracking-wider">
                <span class="flex items-center gap-1 font-semibold"><span class="w-1.5 h-1.5 rounded-full bg-emerald-400"></span>${escapeHtml(s.node_type)}</span>
                <span class="font-mono text-slate-300">${s.elapsed_ms.toFixed(0)}ms</span>
              </div>
              <div class="font-mono text-xs font-semibold text-white mt-0.5">${escapeHtml(s.node_id)}</div>
              ${summaryHtml ? `<div class="mt-1 space-y-0.5">${summaryHtml}</div>` : ''}
            </button>${arrow}`;
          }).join('')}
        </div>
      </div>`;
      traceEl.innerHTML = flowStrip + data.steps.map((s, idx) => {
        const accent = s.node_type === 'extract' ? 'border-l-cyan-500' : s.node_type === 'tool' ? 'border-l-amber-500' : 'border-l-indigo-500';
        let bodyHtml = '';
        if (s.node_type === 'decision') {
          bodyHtml = Object.entries(s.output || {}).map(([field, ans]) => {
            let entries = Object.entries(ans.probabilities || {});
            if (ans.type === 'noul' && entries.length === 2 && entries[0][0] === 'no' && entries[1][0] === 'yes') {
              entries = [entries[1], entries[0]];
            }
            const bars = entries.map(([opt, p]) => {
              const pct = (p * 100).toFixed(1);
              const isTop = String(opt) === String(ans.decision);
              return `<div class="space-y-0.5">
                <div class="flex justify-between text-[11px]"><span class="${isTop ? 'text-indigo-300 font-semibold' : 'text-slate-300'}">${escapeHtml(opt)}</span><span class="font-mono text-slate-400">${pct}%</span></div>
                <div class="h-1.5 bg-slate-800 rounded-full overflow-hidden"><div class="h-full ${isTop ? 'bg-indigo-500' : 'bg-slate-600'}" style="width:${pct}%"></div></div>
              </div>`;
            }).join('');
            const topProb = ans.probabilities ? (ans.probabilities[ans.decision] ?? Math.max(...Object.values(ans.probabilities))) : 0;
            return `<div class="p-2.5 rounded-lg bg-slate-900/70 border border-slate-800 space-y-2">
              <div class="flex items-center justify-between text-xs">
                <span class="text-slate-100 font-medium">${escapeHtml(field)}</span>
                <span class="px-2 py-0.5 rounded bg-indigo-950 text-indigo-300 border border-indigo-800 font-mono">${escapeHtml(ans.decision)} (${(topProb * 100).toFixed(1)}%)</span>
              </div>
              <div class="space-y-1.5">${bars}</div>
            </div>`;
          }).join('');
        } else {
          bodyHtml = `<pre class="text-[11px] font-mono leading-relaxed overflow-x-auto">${highlightJson(s.output)}</pre>`;
        }
        return `<div id="trace-step-${escapeHtml(s.node_id)}" class="p-3.5 rounded-lg bg-[#131620] border border-white/[0.07] border-l-[3px] ${accent} space-y-2 transition-all">
          <div class="flex items-center justify-between text-xs">
            <span class="font-mono font-semibold text-slate-100">${idx + 1}. ${escapeHtml(s.node_id)} <span class="text-slate-400 font-normal">(${s.node_type})</span></span>
            <span class="font-mono text-slate-300">${s.elapsed_ms.toFixed(1)} ms</span>
          </div>
          ${bodyHtml}
        </div>`;
      }).join('');
    }

    window._collapsedSteps = new Set();
    function toggleStepCollapse(nodeId) {
      if (window._collapsedSteps.has(nodeId)) window._collapsedSteps.delete(nodeId);
      else window._collapsedSteps.add(nodeId);
      renderCascadeSteps(cascadeGraphState);
    }

    function focusPipelineStep(nodeId) {
      const scrollWithin = (el) => {
        if (!el) return;
        const scroller = el.closest('.overflow-y-auto');
        if (scroller) {
          const top = el.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop - 16;
          scroller.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
        } else {
          el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
        el.classList.add('ring-2', 'ring-indigo-400');
        setTimeout(() => el.classList.remove('ring-2', 'ring-indigo-400'), 1400);
      };
      scrollWithin(document.getElementById(`trace-step-${nodeId}`));
      scrollWithin(document.getElementById(`builder-step-${nodeId}`));
    }

    function highlightJson(obj) {
      const json = escapeHtml(JSON.stringify(obj, null, 2));
      return json.replace(
        /("(\\\\u[a-zA-Z0-9]{4}|\\\\[^u]|[^\\\\"])*"(\\s*:)?|\\b(true|false|null)\\b|-?\\d+(?:\\.\\d*)?(?:[eE][+\\-]?\\d+)?)/g,
        (m) => {
          if (m.startsWith('"')) {
            return m.endsWith(':')
              ? `<span class="text-cyan-300">${m}</span>`
              : `<span class="text-emerald-300">${m}</span>`;
          }
          if (m === 'true' || m === 'false') return `<span class="text-rose-300 font-semibold">${m}</span>`;
          if (m === 'null') return `<span class="text-slate-500">${m}</span>`;
          return `<span class="text-amber-300">${m}</span>`;
        }
      );
    }
    initCascadesTab();
  </script>
</body>
</html>
"""


@router.get("/ui/workbench.css")
def workbench_css() -> Response:
    return Response(
        content=_WORKBENCH_CSS,
        media_type="text/css",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/ui", response_class=HTMLResponse)
def workbench_ui() -> HTMLResponse:
    return HTMLResponse(content=WORKBENCH_HTML)
