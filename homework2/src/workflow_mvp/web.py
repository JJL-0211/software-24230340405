"""FastAPI Live SSE Visual Workflow UI, OpenAI-Compatible API (/v1/*), Webhook, Resume & Dify DSL Export."""

from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from .config import SUPPORTED_MODELS, WorkflowConfig
from .engine import WorkflowEngine, WorkflowExecutionError
from .languages import (
    SUPPORTED_LANGUAGES,
    get_language_spec,
    list_language_options,
    normalize_language,
)
from .llm import QwenWorkflowLLM, WorkflowLLMProtocol
from .state import WorkflowState
from .workflows import (
    build_code_quality_workflow,
    build_review_fix_workflow,
    export_dify_workflow_dsl,
)

HTML_UI = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Simple Workflow MVP · 通义千问多 Agent 编排平台</title>
  <style>
    :root {
      --bg: #0b1120;
      --panel: #111c33;
      --card: #172540;
      --card-hover: #203357;
      --border: #26395d;
      --text: #e2e8f0;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --ok: #22c55e;
      --warn: #f59e0b;
      --err: #ef4444;
    }
    * { box-sizing: border-box; }
    *::-webkit-scrollbar { width: 7px; height: 7px; }
    *::-webkit-scrollbar-track { background: #0a1120; }
    *::-webkit-scrollbar-thumb { background: #2c436e; border-radius: 999px; }
    *::-webkit-scrollbar-thumb:hover { background: #3d5d96; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      display: flex;
      flex-direction: column;
    }
    header {
      padding: 10px 22px;
      border-bottom: 1px solid var(--border);
      background: var(--panel);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    header h1 { margin: 0; font-size: 16px; color: var(--accent); display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .pill { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: rgba(56,189,248,.15); color: var(--accent); border: 1px solid rgba(56,189,248,.35); }
    .header-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .container {
      display: grid;
      grid-template-columns: 350px 1fr;
      gap: 14px;
      padding: 14px;
      flex: 1;
    }
    .panel {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 15px;
      display: flex;
      flex-direction: column;
      gap: 11px;
      min-width: 0;
    }
    label { font-size: 12px; color: var(--muted); display: block; margin-bottom: 4px; }
    select, input, textarea {
      width: 100%;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      color: var(--text);
      padding: 8px 10px;
      font-family: inherit;
      font-size: 13px;
      outline: none;
    }
    select:focus, input:focus, textarea:focus { border-color: var(--accent); }
    textarea.code { font-family: ui-monospace, Consolas, monospace; min-height: 150px; font-size: 12px; }
    button {
      background: var(--accent);
      color: #082f49;
      border: none;
      border-radius: 8px;
      padding: 9px 14px;
      font-weight: 700;
      cursor: pointer;
    }
    button.ghost {
      background: var(--card);
      color: var(--text);
      border: 1px solid var(--border);
      font-weight: 500;
      font-size: 12px;
      padding: 6px 10px;
    }
    button.ghost:hover { border-color: var(--accent); background: var(--card-hover); }
    button:disabled { opacity: 0.5; cursor: not-allowed; }
    .preset-row { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
    .graph-box {
      background: #080e1a;
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 10px;
      overflow-x: auto;
    }
    @keyframes pulseStroke {
      0%, 100% { stroke-opacity: 1; }
      50% { stroke-opacity: 0.35; }
    }
    .node-running rect {
      fill: #0c314d !important;
      stroke: #38bdf8 !important;
      stroke-width: 3px !important;
      animation: pulseStroke 1s infinite;
    }
    .node-done rect {
      fill: #0f2e22 !important;
      stroke: #22c55e !important;
      stroke-width: 2.5px !important;
    }
    .node-err rect {
      fill: #3b1219 !important;
      stroke: #ef4444 !important;
    }
    .live-banner {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 8px 12px;
      border-radius: 8px;
      background: #0a1426;
      border: 1px solid var(--border);
      font-size: 13px;
      gap: 12px;
    }
    .tabs { display: flex; gap: 6px; border-bottom: 1px solid var(--border); padding-bottom: 8px; flex-wrap: wrap; }
    .tab {
      background: var(--card);
      color: var(--muted);
      border: 1px solid var(--border);
      padding: 6px 11px;
      border-radius: 6px;
      font-size: 12px;
      cursor: pointer;
      font-weight: 600;
    }
    .tab.active { background: var(--accent); color: #082f49; border-color: var(--accent); }
    pre {
      background: #080e1a;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px;
      overflow: auto;
      font-size: 12.5px;
      line-height: 1.55;
      white-space: pre-wrap;
      margin: 0;
    }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 9px 12px;
      margin-bottom: 8px;
      font-size: 13px;
    }
    .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }
    .badge.ok { background: rgba(34,197,94,.2); color: var(--ok); }
    .badge.err { background: rgba(239,68,68,.2); color: var(--err); }
    .badge.warn { background: rgba(245,158,11,.2); color: var(--warn); }
    .badge.run { background: rgba(56,189,248,.2); color: var(--accent); }
    .ver-bar { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; flex-wrap: wrap; }
    .ver-pills { display: flex; gap: 6px; flex-wrap: wrap; }
    .ver-pill {
      background: var(--card);
      color: var(--muted);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 4px 10px;
      font-size: 12px;
      cursor: pointer;
    }
    .ver-pill.active { background: var(--accent); color: #082f49; border-color: var(--accent); font-weight: 700; }

    /* Markdown rendering for Documentation tab */
    .md-doc { background: #0a1222; border: 1px solid var(--border); border-radius: 10px; padding: 16px 20px; line-height: 1.65; font-size: 14px; }
    .md-doc h1 { font-size: 19px; margin: 6px 0 10px; color: #f8fafc; border-bottom: 1px solid var(--border); padding-bottom: 6px; }
    .md-doc h2 { font-size: 16px; margin: 14px 0 6px; color: #7dd3fc; }
    .md-doc h3 { font-size: 14.5px; margin: 12px 0 5px; color: #e2e8f0; }
    .md-doc p { margin: 6px 0; }
    .md-doc ul, .md-doc ol { margin: 6px 0 10px; padding-left: 22px; }
    .md-doc code { background: #13203a; padding: 2px 6px; border-radius: 4px; font-family: ui-monospace, Consolas, monospace; font-size: 12.5px; color: #7dd3fc; }
    .md-doc table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 13px; }
    .md-doc th, .md-doc td { border: 1px solid var(--border); padding: 6px 10px; text-align: left; }
    .md-doc th { background: #172540; color: #f8fafc; }
    .code-wrap { margin: 10px 0; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; background: #070d19; }
    .code-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 5px 12px;
      background: #13203a;
      border-bottom: 1px solid var(--border);
      font-size: 11px;
      color: var(--muted);
      font-family: ui-monospace, Consolas, monospace;
    }
    .copy-btn {
      background: transparent;
      color: var(--accent);
      border: 1px solid rgba(56,189,248,.35);
      border-radius: 5px;
      padding: 2px 8px;
      font-size: 11px;
      cursor: pointer;
      font-weight: 600;
    }
    .copy-btn:hover { background: rgba(56,189,248,.15); }
    .code-wrap pre { border: none; border-radius: 0; }
    .code-wrap pre code { background: transparent; padding: 0; color: #e2e8f0; }

    .modal-bg {
      display: none;
      position: fixed;
      inset: 0;
      background: rgba(0,0,0,.65);
      align-items: center;
      justify-content: center;
      z-index: 100;
    }
    .modal-bg.open { display: flex; }
    .modal {
      width: min(760px, 92vw);
      max-height: 86vh;
      overflow-y: auto;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px;
    }
    .modal h2 { margin-top: 0; font-size: 17px; color: var(--accent); }
  </style>
</head>
<body>
  <header>
    <h1>
      Simple Workflow MVP
      <span class="pill">通义千问 Qwen</span>
      <span class="pill">多语言真跑验证</span>
      <span class="pill">SSE 实时进度</span>
      <span class="pill">兼容 /v1 接口</span>
      <span class="pill">Dify DSL 导出</span>
    </h1>
    <div class="header-actions">
      <select id="model-select" style="width:auto;" title="切换通义千问模型">
        <option value="qwen-flash">qwen-flash（极速推荐）</option>
        <option value="qwen-plus">qwen-plus（均衡）</option>
        <option value="qwen-max">qwen-max（强推理）</option>
      </select>
      <button class="ghost" onclick="downloadDifyDSL()">导出 Dify DSL</button>
      <button class="ghost" onclick="toggleModal(true)">对接主流平台</button>
      <span id="status-pill" class="badge ok">Ready</span>
    </div>
  </header>

  <div class="container">
    <div class="panel">
      <div>
        <label>一键演示（推荐直接点）</label>
        <div class="preset-row">
          <button class="ghost" id="preset-fix-btn" onclick="runBugFixDemo()">🐞 Bug 修复循环</button>
          <button class="ghost" id="preset-se-btn" onclick="runFullSeDemo()">🚀 从零研发全流</button>
        </div>
      </div>
      <div>
        <label>目标编程语言（支持开放生成与多语言测试）</label>
        <select id="language" onchange="onLanguageChange()">
          <option value="python">Python（pytest 真跑验证）</option>
          <option value="javascript">JavaScript / Node.js（node --test 真跑验证）</option>
          <option value="java">Java（JDK 25 真实编译运行）</option>
          <option value="cpp">C++（静态审查 + 单元测试生成）</option>
          <option value="go">Go（静态审查 + go test 生成）</option>
        </select>
      </div>
      <div>
        <label>工作流模式</label>
        <select id="mode" onchange="toggleMode()">
          <option value="code_quality">完整研发流：编码 → 审查 ⇄ 修复 → 并行(测试+文档)</option>
          <option value="review_fix">已有代码修复流：审查 ⇄ 修复 → 并行(测试+文档)</option>
        </select>
      </div>
      <div>
        <label>模块名（用于 pytest 导入与导出文件名）</label>
        <input id="module-name" value="inventory_manager" />
      </div>
      <div>
        <label>最大审查修复循环轮数</label>
        <input id="max-rounds" type="number" min="1" max="4" value="2" />
      </div>
      <div>
        <label>需求描述</label>
        <textarea id="requirement" rows="4">实现一个简洁的库存管理类 InventoryManager，支持 add_stock、remove_stock、get_stock，非法数量抛出 ValueError，无可变默认参数等缺陷。</textarea>
      </div>
      <div id="code-section" style="display:none;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">
          <label style="margin:0;">待审查的初始 Python 代码</label>
          <button class="ghost" onclick="loadSample()">加载内置 Bug 示例</button>
        </div>
        <textarea id="initial-code" class="code" placeholder="粘贴 Python 代码..."></textarea>
      </div>
      <button id="run-btn" onclick="runWorkflowStream()">▶ 实时运行多 Agent Workflow</button>
      <div style="display:flex; gap:6px; flex-wrap:wrap;" id="export-actions">
        <button class="ghost" onclick="downloadArtifact('code')" id="dl-code" disabled>下载源码</button>
        <button class="ghost" onclick="downloadArtifact('test')" id="dl-test" disabled>下载测试</button>
        <button class="ghost" onclick="downloadArtifact('doc')" id="dl-doc" disabled>下载文档 .md</button>
      </div>
    </div>

    <div class="panel">
      <div class="graph-box">
        <svg id="wf-svg" width="820" height="175" viewBox="0 0 820 175">
          <defs>
            <marker id="arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
              <path d="M0,0 L0,6 L7,3 z" fill="#64748b" />
            </marker>
          </defs>
          <line x1="145" y1="65" x2="215" y2="65" stroke="#64748b" stroke-width="2" marker-end="url(#arrow)" />
          <line x1="365" y1="65" x2="455" y2="65" stroke="#22c55e" stroke-width="2" marker-end="url(#arrow)" />
          <text x="380" y="55" fill="#22c55e" font-size="11">approved</text>
          <path d="M 290 95 L 290 135 L 350 135" fill="none" stroke="#f59e0b" stroke-width="2" marker-end="url(#arrow)" />
          <text x="235" y="128" fill="#f59e0b" font-size="11">issues</text>
          <path d="M 480 135 L 505 135 L 505 110 L 320 110 L 320 97" fill="none" stroke="#f59e0b" stroke-width="2" stroke-dasharray="4 3" marker-end="url(#arrow)" />
          <path d="M 590 65 L 625 40 L 650 40" fill="none" stroke="#38bdf8" stroke-width="2" marker-end="url(#arrow)" />
          <path d="M 590 65 L 625 100 L 650 100" fill="none" stroke="#38bdf8" stroke-width="2" marker-end="url(#arrow)" />

          <g id="node-coder">
            <rect x="20" y="38" width="125" height="54" rx="10" fill="#172540" stroke="#334155" stroke-width="2" />
            <text x="82" y="61" text-anchor="middle" fill="#e2e8f0" font-size="13" font-weight="bold">CoderAgent</text>
            <text x="82" y="79" text-anchor="middle" fill="#94a3b8" font-size="11">编码生成</text>
          </g>
          <g id="node-reviewer">
            <rect x="220" y="38" width="145" height="54" rx="10" fill="#172540" stroke="#334155" stroke-width="2" />
            <text x="292" y="61" text-anchor="middle" fill="#e2e8f0" font-size="13" font-weight="bold">ReviewerAgent</text>
            <text x="292" y="79" text-anchor="middle" fill="#94a3b8" font-size="11">静态分析 + Qwen 审查</text>
          </g>
          <g id="node-fixer">
            <rect x="355" y="112" width="125" height="46" rx="10" fill="#172540" stroke="#334155" stroke-width="2" />
            <text x="417" y="133" text-anchor="middle" fill="#e2e8f0" font-size="13" font-weight="bold">FixerAgent</text>
            <text x="417" y="149" text-anchor="middle" fill="#94a3b8" font-size="11">缺陷自动修复</text>
          </g>
          <g id="node-parallel_finalize">
            <rect x="460" y="38" width="130" height="54" rx="10" fill="#172540" stroke="#334155" stroke-width="2" />
            <text x="525" y="61" text-anchor="middle" fill="#e2e8f0" font-size="12" font-weight="bold">Parallel Fork</text>
            <text x="525" y="79" text-anchor="middle" fill="#94a3b8" font-size="11">并行执行汇聚</text>
          </g>
          <g id="node-tester">
            <rect x="655" y="14" width="145" height="48" rx="10" fill="#172540" stroke="#334155" stroke-width="2" />
            <text x="727" y="35" text-anchor="middle" fill="#e2e8f0" font-size="12" font-weight="bold">TesterAgent</text>
            <text x="727" y="51" text-anchor="middle" fill="#94a3b8" font-size="10">自动生成并运行测试</text>
          </g>
          <g id="node-doc_writer">
            <rect x="655" y="76" width="145" height="48" rx="10" fill="#172540" stroke="#334155" stroke-width="2" />
            <text x="727" y="97" text-anchor="middle" fill="#e2e8f0" font-size="12" font-weight="bold">DocWriterAgent</text>
            <text x="727" y="113" text-anchor="middle" fill="#94a3b8" font-size="10">生成 Markdown 文档</text>
          </g>
        </svg>
      </div>

      <div class="live-banner">
        <span id="live-text">就绪：点击左侧「🐞 Bug 修复循环」可直接演示条件分支 + FixerAgent 循环修复 + 并行测试与文档。</span>
        <span id="elapsed-timer" style="color:#38bdf8; font-family:monospace;">0.0s</span>
      </div>

      <div class="tabs">
        <button class="tab active" onclick="showTab('live', this)">实时进度流</button>
        <button class="tab" onclick="showTab('logs', this)">节点统计</button>
        <button class="tab" onclick="showTab('messages', this)">Agent 通信</button>
        <button class="tab" onclick="showTab('reviews', this)">审查报告</button>
        <button class="tab" onclick="showTab('code', this)">代码演化</button>
        <button class="tab" onclick="showTab('tests', this)">自动测试验证</button>
        <button class="tab" onclick="showTab('docs', this)">技术文档</button>
      </div>
      <div id="tab-content" style="flex:1; min-height:240px;">
        <div class="card">等待运行...</div>
      </div>
    </div>
  </div>

  <div class="modal-bg" id="interop-modal" onclick="if(event.target===this)toggleModal(false)">
    <div class="modal">
      <h2>对接市面上主流 AI 产品（底层均由通义千问 Qwen 驱动）</h2>
      <p style="font-size:13px; color:#94a3b8;">本多 Agent 工作流对外暴露标准 /v1 接口、Webhook 触发接口与 Dify DSL 导出，可直接对接：</p>
      <h3>1. Cherry Studio / Open WebUI / Chatbox / LobeChat / LangChain</h3>
      <pre>Base URL: http://127.0.0.1:8002/v1
API Key : local-workflow（任意非空字符串）
Model   : workflow-code-quality（需求→编码→审查→修复→测试+文档）
       或 workflow-review-fix（直接贴入代码→审查→修复→测试+文档）</pre>
      <h3>2. Dify / Coze / n8n Webhook 外部触发</h3>
      <pre>POST http://127.0.0.1:8002/api/webhook/trigger
Content-Type: application/json
{"mode": "code_quality", "module_name": "demo", "requirement": "实现一个计算器类"}</pre>
      <h3>3. Checkpoint 故障断点恢复接口 & Dify DSL 导出</h3>
      <pre>POST http://127.0.0.1:8002/api/workflows/resume  {"checkpoint_path": "runs/.../checkpoint.json"}
GET  http://127.0.0.1:8002/api/workflows/dify-dsl?mode=code_quality</pre>
      <div style="text-align:right; margin-top:12px;">
        <button onclick="toggleModal(false)">知道了</button>
      </div>
    </div>
  </div>

  <script>
    let lastData = null;
    let liveEvents = [];
    let currentTab = 'live';
    let selectedRevIdx = -1;
    let timerHandle = null;
    let runStartMs = 0;

    function escapeHtml(s) {
      return (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }
    function copyFromBtn(btn) {
      const code = btn.closest('.code-wrap').querySelector('code').textContent;
      navigator.clipboard.writeText(code).then(() => {
        const old = btn.textContent;
        btn.textContent = '已复制';
        setTimeout(() => btn.textContent = old, 1200);
      });
    }
    function renderMarkdown(raw) {
      const text = (raw || '').replace(/\r\n/g, '\n');
      const lines = text.split('\n');
      let out = [];
      let inCode = false;
      let codeLang = '';
      let codeBuf = [];
      let inUl = false;
      let inOl = false;

      const closeLists = () => {
        if (inUl) { out.push('</ul>'); inUl = false; }
        if (inOl) { out.push('</ol>'); inOl = false; }
      };
      const inlineFmt = (str) => {
        let s = escapeHtml(str);
        s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
        s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
        return s;
      };

      for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        const fenceMatch = line.match(/^\s*```([a-zA-Z0-9_+-]*)\s*$/);
        if (fenceMatch) {
          if (!inCode) {
            closeLists();
            inCode = true;
            codeLang = fenceMatch[1] || 'code';
            codeBuf = [];
          } else {
            out.push(`<div class="code-wrap"><div class="code-head"><span>${escapeHtml(codeLang)}</span><button class="copy-btn" onclick="copyFromBtn(this)">复制</button></div><pre><code>${escapeHtml(codeBuf.join('\n'))}</code></pre></div>`);
            inCode = false;
            codeLang = '';
            codeBuf = [];
          }
          continue;
        }
        if (inCode) { codeBuf.push(line); continue; }

        if (line.trim().startsWith('|') && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
          closeLists();
          const splitRow = (r) => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
          const headers = splitRow(line);
          i += 2;
          const rows = [];
          while (i < lines.length && lines[i].trim().startsWith('|')) { rows.push(splitRow(lines[i])); i++; }
          i--;
          out.push('<table><thead><tr>' + headers.map(h => `<th>${inlineFmt(h)}</th>`).join('') + '</tr></thead><tbody>' + rows.map(r => '<tr>' + r.map(c => `<td>${inlineFmt(c)}</td>`).join('') + '</tr>').join('') + '</tbody></table>');
          continue;
        }

        const hMatch = line.match(/^(#{1,3})\s+(.+)$/);
        if (hMatch) { closeLists(); out.push(`<h${hMatch[1].length}>${inlineFmt(hMatch[2])}</h${hMatch[1].length}>`); continue; }
        const ulMatch = line.match(/^\s*[-*]\s+(.+)$/);
        if (ulMatch) { if (inOl) { out.push('</ol>'); inOl = false; } if (!inUl) { out.push('<ul>'); inUl = true; } out.push(`<li>${inlineFmt(ulMatch[1])}</li>`); continue; }
        const olMatch = line.match(/^\s*\d+\.\s+(.+)$/);
        if (olMatch) { if (inUl) { out.push('</ul>'); inUl = false; } if (!inOl) { out.push('<ol>'); inOl = true; } out.push(`<li>${inlineFmt(olMatch[1])}</li>`); continue; }
        closeLists();
        if (line.trim() !== '') out.push(`<p>${inlineFmt(line)}</p>`);
      }
      if (inCode) out.push(`<div class="code-wrap"><div class="code-head"><span>${escapeHtml(codeLang)}</span><button class="copy-btn" onclick="copyFromBtn(this)">复制</button></div><pre><code>${escapeHtml(codeBuf.join('\n'))}</code></pre></div>`);
      closeLists();
      return out.join('');
    }

    const LANG_META = {
      python: { ext: '.py', testPrefix: 'test_', testSuffix: '.py', defaultMod: 'inventory_manager', runner: 'pytest' },
      javascript: { ext: '.js', testPrefix: '', testSuffix: '.test.js', defaultMod: 'inventory_manager', runner: 'node --test' },
      java: { ext: '.java', testPrefix: '', testSuffix: 'Test.java', defaultMod: 'InventoryManager', runner: 'javac + java' },
      cpp: { ext: '.cpp', testPrefix: 'test_', testSuffix: '.cpp', defaultMod: 'inventory_manager', runner: 'g++ / assert' },
      go: { ext: '.go', testPrefix: '', testSuffix: '_test.go', defaultMod: 'inventory_manager', runner: 'go test' }
    };
    function getLangMeta(lang) { return LANG_META[lang] || LANG_META.python; }

    function toggleModal(open) { document.getElementById('interop-modal').classList.toggle('open', open); }
    function onLanguageChange() {
      const lang = document.getElementById('language').value;
      const meta = getLangMeta(lang);
      document.getElementById('module-name').value = meta.defaultMod;
      if (document.getElementById('mode').value === 'review_fix') loadSample();
    }
    function toggleMode() {
      const mode = document.getElementById('mode').value;
      document.getElementById('code-section').style.display = mode === 'review_fix' ? 'block' : 'none';
      if (mode === 'review_fix') loadSample();
    }
    async function loadSample() {
      const lang = document.getElementById('language').value;
      const res = await fetch('/api/sample-code?language=' + encodeURIComponent(lang));
      const data = await res.json();
      document.getElementById('initial-code').value = data.code;
      document.getElementById('module-name').value = data.module_name;
    }
    async function runBugFixDemo() {
      const lang = document.getElementById('language').value;
      document.getElementById('mode').value = 'review_fix';
      document.getElementById('code-section').style.display = 'block';
      document.getElementById('requirement').value = `修复给定 ${lang} 代码中的全部安全漏洞、空异常捕获、边界条件与代码坏味道，确保测试全部通过。`;
      await loadSample();
      runWorkflowStream();
    }
    function runFullSeDemo() {
      const lang = document.getElementById('language').value;
      const meta = getLangMeta(lang);
      document.getElementById('mode').value = 'code_quality';
      document.getElementById('code-section').style.display = 'none';
      document.getElementById('module-name').value = meta.defaultMod;
      document.getElementById('requirement').value = '实现一个简洁的库存管理类 InventoryManager，支持 addStock/add_stock、removeStock/remove_stock、getStock/get_stock，非法数量抛出异常。';
      runWorkflowStream();
    }
    function resetSvgNodes() {
      ['coder','reviewer','fixer','parallel_finalize','tester','doc_writer'].forEach(id => {
        const g = document.getElementById('node-' + id);
        if (g) g.setAttribute('class', '');
      });
    }
    function setNodeState(id, cls) {
      const g = document.getElementById('node-' + id);
      if (g) g.setAttribute('class', cls);
    }
    function showTab(name, el) {
      currentTab = name;
      document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
      if (el) el.classList.add('active');
      renderTab();
    }
    function selectRevision(idx) {
      selectedRevIdx = idx;
      renderTab();
    }

    function renderTab() {
      const box = document.getElementById('tab-content');
      if (currentTab === 'live') {
        box.innerHTML = liveEvents.length
          ? liveEvents.map(e => `<div class="card"><span class="badge ${e.badge}">${e.tag}</span> ${escapeHtml(e.text)}</div>`).join('')
          : '<div class="card">等待运行...</div>';
        return;
      }
      if (!lastData) { box.innerHTML = '<div class="card">流程完成后将在此展示详细结果（可先查看「实时进度流」）。</div>'; return; }
      const st = lastData.state;
      const msgs = lastData.messages || [];

      if (currentTab === 'logs') {
        box.innerHTML = st.execution_logs.map(l => `
          <div class="card">
            <span class="badge ${l.status === 'completed' ? 'ok' : 'err'}">${l.status}</span>
            <strong>${l.node_id}</strong> (${l.agent_name}) · ${(l.duration_ms/1000).toFixed(2)}s · ${l.tokens_used} tokens
            <div style="margin-top:4px; color:#cbd5e1;">${escapeHtml(l.summary || l.error || '')}</div>
          </div>
        `).join('') + `<div class="card">Run ID: <code>${st.run_id}</code> · Total Tokens: <strong>${st.total_tokens}</strong> · Checkpoint: <code>${lastData.checkpoint_path || '-'}</code></div>`;
      } else if (currentTab === 'messages') {
        box.innerHTML = msgs.map(m => `
          <div class="card">
            <span class="badge warn">${escapeHtml(m.msg_type)}</span>
            <strong>${escapeHtml(m.sender)}</strong> → <strong>${escapeHtml(m.receiver)}</strong>
            <div style="margin-top:4px;">${escapeHtml(m.content)}</div>
          </div>
        `).join('');
      } else if (currentTab === 'reviews') {
        box.innerHTML = st.review_reports.map(r => `
          <div class="card">
            <span class="badge ${r.approved ? 'ok' : 'err'}">${r.approved ? 'APPROVED' : 'CHANGES REQUESTED'}</span>
            <strong>Round ${r.round_index}</strong> · Score: <strong>${r.score}/100</strong> · AST Issues: ${r.ast_issue_count}
            <p style="margin:6px 0;">${escapeHtml(r.summary)}</p>
            ${r.issues.map(i => `<div style="font-size:12px; color:#fca5a5;">• [${i.severity}] L${i.line} (${i.rule}): ${escapeHtml(i.description)}</div>`).join('')}
          </div>
        `).join('');
      } else if (currentTab === 'code') {
        const meta = getLangMeta(st.language);
        const revs = st.code_revisions || [];
        const idx = selectedRevIdx >= 0 && selectedRevIdx < revs.length ? selectedRevIdx : Math.max(0, revs.length - 1);
        const rev = revs[idx] || {version: 1, author: '-', summary: '', code: st.current_code};
        const pills = revs.map((r, i) =>
          `<button class="ver-pill ${i === idx ? 'active' : ''}" onclick="selectRevision(${i})">v${r.version} (${escapeHtml(r.author)})</button>`
        ).join('');
        box.innerHTML = `
          <div class="ver-bar">
            <div class="ver-pills">${pills}</div>
            <span style="font-size:12px;color:#94a3b8;">[${escapeHtml(st.language || 'python')}] ${escapeHtml(rev.summary)}</span>
          </div>
          <div class="code-wrap">
            <div class="code-head"><span>${escapeHtml(st.module_name)}${meta.ext} · v${rev.version}</span><button class="copy-btn" onclick="copyFromBtn(this)">复制代码</button></div>
            <pre><code>${escapeHtml(rev.code)}</code></pre>
          </div>
        `;
      } else if (currentTab === 'tests') {
        const meta = getLangMeta(st.language);
        const tr = st.test_result;
        if (!tr) { box.innerHTML = '<div class="card">暂无测试结果</div>'; return; }
        box.innerHTML = `
          <div class="card">${escapeHtml(meta.runner)} 运行结果：<span class="badge ${tr.passed ? 'ok' : 'err'}">${tr.passed ? 'PASSED' : 'FAILED'}</span></div>
          <pre>${escapeHtml(tr.stdout + (tr.stderr ? '\n' + tr.stderr : ''))}</pre>
          <div class="code-wrap" style="margin-top:10px;">
            <div class="code-head"><span>${meta.testPrefix}${escapeHtml(st.module_name)}${meta.testSuffix}</span><button class="copy-btn" onclick="copyFromBtn(this)">复制测试</button></div>
            <pre><code>${escapeHtml(tr.test_code)}</code></pre>
          </div>
        `;
      } else if (currentTab === 'docs') {
        box.innerHTML = `<div class="md-doc">${renderMarkdown(st.documentation || '暂无文档')}</div>`;
      }
    }

    function pushLive(tag, badge, text) {
      liveEvents.push({tag, badge, text});
      document.getElementById('live-text').textContent = `[${tag}] ${text}`;
      if (currentTab === 'live') renderTab();
    }

    async function runWorkflowStream() {
      const btn = document.getElementById('run-btn');
      const p1 = document.getElementById('preset-fix-btn');
      const p2 = document.getElementById('preset-se-btn');
      const pill = document.getElementById('status-pill');
      btn.disabled = p1.disabled = p2.disabled = true;
      ['dl-code','dl-test','dl-doc'].forEach(id => document.getElementById(id).disabled = true);
      lastData = null;
      selectedRevIdx = -1;
      liveEvents = [];
      resetSvgNodes();
      showTab('live', document.querySelector('.tab'));

      pill.className = 'badge run';
      pill.textContent = 'Running...';
      runStartMs = performance.now();
      clearInterval(timerHandle);
      timerHandle = setInterval(() => {
        document.getElementById('elapsed-timer').textContent = ((performance.now() - runStartMs) / 1000).toFixed(1) + 's';
      }, 100);

      try {
        const payload = {
          mode: document.getElementById('mode').value,
          language: document.getElementById('language').value,
          module_name: document.getElementById('module-name').value.trim() || 'solution',
          max_rounds: parseInt(document.getElementById('max-rounds').value || '2', 10),
          requirement: document.getElementById('requirement').value.trim(),
          initial_code: document.getElementById('initial-code').value,
          model: document.getElementById('model-select').value
        };

        const res = await fetch('/api/workflows/stream', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(payload)
        });
        if (!res.ok) throw new Error('HTTP ' + res.status);

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (true) {
          const {value, done} = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, {stream: true});
          const frames = buffer.split('\n\n');
          buffer = frames.pop();

          for (const frame of frames) {
            const line = frame.split('\n').find(l => l.startsWith('data: '));
            if (!line) continue;
            const evt = JSON.parse(line.slice(6));

            if (evt.event === 'workflow_started') {
              pushLive('START', 'run', `工作流启动（Run ID: ${evt.run_id}，起点: ${evt.start_node}）`);
            } else if (evt.event === 'node_started') {
              setNodeState(evt.node_id, 'node-running');
              if (evt.node_id === 'parallel_finalize') {
                setNodeState('tester', 'node-running');
                setNodeState('doc_writer', 'node-running');
                pushLive('PARALLEL', 'run', '同时并行运行 TesterAgent（跑 pytest）与 DocWriterAgent（写文档）...');
              } else {
                pushLive('RUNNING', 'run', `节点 ${evt.node_id} 正在执行...`);
              }
            } else if (evt.event === 'parallel_branch_completed') {
              setNodeState(evt.branch_id, 'node-done');
              pushLive('DONE', 'ok', `并行分支 ${evt.branch_id} 完成：${evt.summary}`);
            } else if (evt.event === 'node_completed') {
              setNodeState(evt.node_id, 'node-done');
              pushLive('NEXT', 'ok', `节点 ${evt.node_id} 完成 → 下一跳：${evt.next_node}`);
            } else if (evt.event === 'node_error') {
              setNodeState(evt.node_id, 'node-err');
              pushLive('RETRY', 'err', `节点 ${evt.node_id} 异常：${evt.error}`);
            } else if (evt.event === 'final_result') {
              lastData = evt;
              pill.className = 'badge ok';
              pill.textContent = `完成 · ${evt.state.total_tokens} tokens`;
              pushLive('COMPLETED', 'ok', `全部完成！总耗时 ${((performance.now()-runStartMs)/1000).toFixed(1)}s，Pytest=${evt.state.test_result && evt.state.test_result.passed ? 'PASSED' : 'CHECK'}`);
              ['dl-code','dl-test','dl-doc'].forEach(id => document.getElementById(id).disabled = false);
            } else if (evt.event === 'error') {
              throw new Error(evt.detail || 'Workflow error');
            }
          }
        }
      } catch (err) {
        pill.className = 'badge err';
        pill.textContent = 'Failed';
        pushLive('ERROR', 'err', err.message);
      } finally {
        clearInterval(timerHandle);
        btn.disabled = p1.disabled = p2.disabled = false;
      }
    }

    function downloadText(filename, content) {
      const blob = new Blob([content], {type: 'text/plain;charset=utf-8'});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = filename; a.click();
      URL.revokeObjectURL(url);
    }
    function downloadArtifact(kind) {
      if (!lastData) return;
      const st = lastData.state;
      const mod = st.module_name || 'solution';
      const meta = getLangMeta(st.language);
      if (kind === 'code') downloadText(`${mod}${meta.ext}`, st.current_code || '');
      if (kind === 'test') downloadText(`${meta.testPrefix}${mod}${meta.testSuffix}`, (st.test_result && st.test_result.test_code) || '');
      if (kind === 'doc') downloadText(`${mod}_README.md`, st.documentation || '');
    }
    async function downloadDifyDSL() {
      const mode = document.getElementById('mode').value;
      const res = await fetch('/api/workflows/dify-dsl?mode=' + encodeURIComponent(mode));
      const data = await res.json();
      downloadText(`dify_workflow_${mode}.json`, JSON.stringify(data, null, 2));
    }
  </script>
</body>
</html>
"""


class RunWorkflowRequest(BaseModel):
    mode: str = Field(default="code_quality", pattern="^(code_quality|review_fix)$")
    language: str = Field(default="python")
    requirement: str = Field(default="")
    module_name: str = Field(default="solution")
    initial_code: Optional[str] = None
    max_rounds: int = Field(default=2, ge=1, le=5)
    model: Optional[str] = None


class ResumeRequest(BaseModel):
    checkpoint_path: str
    model: Optional[str] = None


class OpenAIMessage(BaseModel):
    role: str
    content: Any


class OpenAIChatRequest(BaseModel):
    model: str = "workflow-code-quality"
    messages: List[OpenAIMessage]
    stream: bool = False


def create_app(
    config: Optional[WorkflowConfig] = None,
    llm_client: Optional[WorkflowLLMProtocol] = None,
) -> FastAPI:
    app_config = config or WorkflowConfig.from_env()
    app = FastAPI(
        title="Homework 2 - Simple Workflow MVP API (Qwen · /v1 & Dify Compatible)",
        version="1.2.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    examples_dir = Path(__file__).resolve().parents[2] / "examples"

    def _get_llm(model_override: Optional[str] = None) -> WorkflowLLMProtocol:
        if llm_client is not None:
            return llm_client
        cfg = WorkflowConfig(
            api_key=app_config.api_key,
            base_url=app_config.base_url,
            model=model_override if model_override in SUPPORTED_MODELS else app_config.model,
            temperature=app_config.temperature,
            timeout_seconds=app_config.timeout_seconds,
            llm_max_retries=app_config.llm_max_retries,
            retry_base_delay=app_config.retry_base_delay,
            max_review_rounds=app_config.max_review_rounds,
            node_retries=app_config.node_retries,
            runs_dir=app_config.runs_dir,
        )
        return QwenWorkflowLLM(cfg)

    def _prepare(req: RunWorkflowRequest) -> tuple[WorkflowEngine, WorkflowState]:
        llm = _get_llm(req.model)
        lang = normalize_language(req.language)
        if req.mode == "review_fix":
            if not req.initial_code or not req.initial_code.strip():
                raise HTTPException(status_code=400, detail="review_fix mode requires initial_code.")
            graph = build_review_fix_workflow(llm, node_retries=app_config.node_retries)
            state = WorkflowState(
                language=lang,
                requirement=req.requirement or f"审查并修复给定 {lang} 代码中的所有缺陷。",
                module_name=req.module_name,
                max_review_rounds=req.max_rounds,
            )
            state.add_code_revision("user", req.initial_code, "Submitted via API")
        else:
            if not req.requirement.strip():
                raise HTTPException(status_code=400, detail="code_quality mode requires requirement.")
            graph = build_code_quality_workflow(llm, node_retries=app_config.node_retries)
            state = WorkflowState(
                language=lang,
                requirement=req.requirement,
                module_name=req.module_name,
                max_review_rounds=req.max_rounds,
            )
        engine = WorkflowEngine(graph=graph, runs_dir=app_config.runs_dir)
        return engine, state

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(content=HTML_UI, headers={"Cache-Control": "no-store"})

    @app.get("/api/health")
    def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "model": app_config.model,
            "supported_models": SUPPORTED_MODELS,
            "supported_languages": list_language_options(),
        }

    @app.get("/api/topology")
    def topology() -> Dict[str, Any]:
        llm = _get_llm()
        return {
            "code_quality": build_code_quality_workflow(llm).describe_topology(),
            "review_fix": build_review_fix_workflow(llm).describe_topology(),
        }

    @app.get("/api/sample-code")
    def sample_code(language: str = "python") -> Dict[str, str]:
        lang = normalize_language(language)
        if lang == "javascript":
            p = examples_dir / "buggy_inventory.js"
            return {"language": lang, "module_name": "buggy_inventory", "code": p.read_text(encoding="utf-8") if p.exists() else ""}
        if lang == "java":
            p = examples_dir / "BuggyInventory.java"
            return {"language": lang, "module_name": "BuggyInventory", "code": p.read_text(encoding="utf-8") if p.exists() else ""}
        if lang == "cpp":
            return {
                "language": lang,
                "module_name": "inventory_manager",
                "code": (
                    "#include <cstring>\n#include <iostream>\n\n"
                    "void copy_sku(char* dst, const char* src) {\n"
                    "    strcpy(dst, src);\n"
                    "}\n\n"
                    "int divide_stock(int total, int buckets) {\n"
                    "    return total / buckets;\n"
                    "}\n"
                ),
            }
        if lang == "go":
            return {
                "language": lang,
                "module_name": "inventory_manager",
                "code": (
                    "package solution\n\n"
                    "func DivideStock(total int, buckets int) int {\n"
                    "    if buckets == 0 {\n"
                    "        panic(\"zero buckets\")\n"
                    "    }\n"
                    "    return total / buckets\n"
                    "}\n"
                ),
            }
        p = examples_dir / "buggy_inventory.py"
        return {"language": "python", "module_name": "buggy_inventory", "code": p.read_text(encoding="utf-8") if p.exists() else ""}

    @app.get("/api/workflows/dify-dsl")
    def dify_dsl(mode: str = "code_quality") -> Dict[str, Any]:
        return export_dify_workflow_dsl(mode=mode)

    @app.post("/api/workflows/run")
    def run_workflow(req: RunWorkflowRequest) -> Dict[str, Any]:
        engine, state = _prepare(req)
        try:
            final_state, bus = engine.run(state)
        except WorkflowExecutionError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        cp = engine.get_checkpoint_path(final_state.run_id)
        return {
            "state": final_state.to_dict(),
            "messages": bus.to_list(),
            "checkpoint_path": str(cp) if cp else None,
        }

    @app.post("/api/workflows/resume")
    def resume_workflow(req: ResumeRequest) -> Dict[str, Any]:
        cp_path = Path(req.checkpoint_path)
        if not cp_path.exists():
            raise HTTPException(status_code=404, detail=f"Checkpoint not found: {cp_path}")
        raw = json.loads(cp_path.read_text(encoding="utf-8"))
        wf_name = raw.get("state", {}).get("workflow_name", "code_quality_workflow")
        llm = _get_llm(req.model)
        graph = (
            build_review_fix_workflow(llm, node_retries=app_config.node_retries)
            if wf_name == "review_fix_workflow"
            else build_code_quality_workflow(llm, node_retries=app_config.node_retries)
        )
        engine = WorkflowEngine(graph=graph, runs_dir=app_config.runs_dir)
        try:
            final_state, bus = engine.resume(cp_path)
        except WorkflowExecutionError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {
            "state": final_state.to_dict(),
            "messages": bus.to_list(),
            "checkpoint_path": str(cp_path),
        }

    @app.post("/api/webhook/trigger")
    def webhook_trigger(req: RunWorkflowRequest) -> Dict[str, Any]:
        """Webhook endpoint for Dify / Coze / n8n / GitHub Actions automation."""
        return run_workflow(req)

    @app.post("/api/workflows/stream")
    def stream_workflow(req: RunWorkflowRequest) -> StreamingResponse:
        engine, state = _prepare(req)
        evt_queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()

        def worker() -> None:
            try:
                final_state, bus = engine.run(state, on_event=lambda e: evt_queue.put(e))
                cp = engine.get_checkpoint_path(final_state.run_id)
                evt_queue.put(
                    {
                        "event": "final_result",
                        "state": final_state.to_dict(),
                        "messages": bus.to_list(),
                        "checkpoint_path": str(cp) if cp else None,
                    }
                )
            except Exception as exc:
                evt_queue.put({"event": "error", "detail": str(exc)})
            finally:
                evt_queue.put(None)

        threading.Thread(target=worker, daemon=True).start()

        def event_gen() -> Iterator[str]:
            while True:
                item = evt_queue.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    # --- Industry Interop: /v1/models & /v1/chat/completions ---
    @app.get("/v1/models")
    def list_openai_models() -> Dict[str, Any]:
        now = int(time.time())
        return {
            "object": "list",
            "data": [
                {"id": mid, "object": "model", "created": now, "owned_by": "workflow-mvp"}
                for mid in ["workflow-code-quality", "workflow-review-fix"]
            ],
        }

    @app.post("/v1/chat/completions")
    def openai_chat_completions(req: OpenAIChatRequest) -> Any:
        user_text = ""
        for m in reversed(req.messages):
            if m.role == "user":
                user_text = m.content if isinstance(m.content, str) else json.dumps(m.content, ensure_ascii=False)
                break
        if not user_text:
            raise HTTPException(status_code=400, detail="No user message provided.")

        mode = "review_fix" if req.model == "workflow-review-fix" else "code_quality"
        wf_req = RunWorkflowRequest(
            mode=mode,
            requirement=user_text if mode == "code_quality" else "审查并修复给定代码中的所有缺陷。",
            initial_code=user_text if mode == "review_fix" else None,
            module_name="solution",
            max_rounds=2,
        )
        engine, state = _prepare(wf_req)
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        created = int(time.time())

        def _format_markdown(st: WorkflowState) -> str:
            test_badge = (
                "PASSED" if (st.test_result and st.test_result.passed) else "FAILED"
            )
            return (
                f"## 最终代码（`{st.module_name}.py`）\n\n"
                f"```python\n{st.current_code}\n```\n\n"
                f"## Pytest 真实运行结果：{test_badge}\n\n"
                f"```\n{(st.test_result.stdout if st.test_result else '')[:1200]}\n```\n\n"
                f"## 技术文档\n\n{st.documentation}\n"
            )

        if not req.stream:
            final_state, _ = engine.run(state)
            return {
                "id": completion_id,
                "object": "chat.completion",
                "created": created,
                "model": req.model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": _format_markdown(final_state)},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": final_state.total_tokens,
                },
            }

        evt_queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()

        def worker() -> None:
            try:
                final_state, _ = engine.run(state, on_event=lambda e: evt_queue.put(e))
                evt_queue.put({"event": "done_state", "state": final_state})
            except Exception as exc:
                evt_queue.put({"event": "error", "detail": str(exc)})
            finally:
                evt_queue.put(None)

        threading.Thread(target=worker, daemon=True).start()

        def openai_sse() -> Iterator[str]:
            def _chunk(text: str, finish: Optional[str] = None) -> str:
                body = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": req.model,
                    "choices": [{"index": 0, "delta": ({"content": text} if text else {}), "finish_reason": finish}],
                }
                return f"data: {json.dumps(body, ensure_ascii=False)}\n\n"

            while True:
                item = evt_queue.get()
                if item is None:
                    break
                ev = item.get("event")
                if ev == "node_started":
                    yield _chunk(f"> ▶ 正在运行节点：`{item['node_id']}`...\n")
                elif ev == "parallel_branch_completed":
                    yield _chunk(f"> ✅ 并行分支 `{item['branch_id']}` 完成：{item.get('summary', '')}\n")
                elif ev == "node_completed":
                    yield _chunk(f"> ✔ 节点 `{item['node_id']}` 完成 → 下一跳：`{item.get('next_node')}`\n")
                elif ev == "done_state":
                    yield _chunk("\n" + _format_markdown(item["state"]))
                elif ev == "error":
                    yield _chunk(f"\n❌ 执行出错：{item.get('detail')}\n")

            yield _chunk("", finish="stop")
            yield "data: [DONE]\n\n"

        return StreamingResponse(openai_sse(), media_type="text/event-stream")

    return app


def main() -> None:
    app = create_app()
    uvicorn.run(app, host="127.0.0.1", port=8002)


if __name__ == "__main__":
    main()
