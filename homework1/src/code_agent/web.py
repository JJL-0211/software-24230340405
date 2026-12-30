"""FastAPI Streaming Web UI, OpenAI-Compatible API (/v1/*), and MCP JSON-RPC Server (/mcp)."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from .agent import CodeAgent
from .config import SUPPORTED_MODELS, AgentConfig
from .mcp_server import handle_mcp_request

MODE_PREFIXES: Dict[str, str] = {
    "review": "【模式：代码审查】请优先读取源码并调用 analyze_code 多语言静态分析，按严重程度列出 Bug、安全风险与修复代码。\n\n",
    "generate": "【模式：代码生成】请根据需求编写目标语言（Python/JS/Java/C++/Go 等）的规范高质量代码。若用户未指定工作区里的特定文件，无需浏览工作区目录，直接生成代码；若是 Python/JavaScript/Java，可在 1 次简短的 run_code_snippet 调用中合并验证后输出最终答案。\n\n",
    "explain": "【模式：代码解释】请读取目标代码，用通俗易懂的语言拆解核心逻辑、执行流程，并给出关键行注释说明。\n\n",
    "test": "【模式：测试生成】请读取目标代码，生成覆盖正常/边界/异常路径的单元测试；若是 Python/JavaScript/Java，请调用 run_code_snippet 现场验证断言通过。\n\n",
    "refactor": "【模式：重构建议】请结合 analyze_code 静态分析指标，识别代码坏味道，推荐合适的设计模式并给出重构前后对比代码。\n\n",
}

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Code Agent · 通义千问智能代码助手</title>
  <style>
    :root {
      --bg: #0b1120;
      --panel: #111c33;
      --card: #182644;
      --card-hover: #21345c;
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
      height: 100vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    header {
      padding: 10px 20px;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      background: var(--panel);
      flex-shrink: 0;
    }
    header h1 { margin: 0; font-size: 16px; color: var(--accent); display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .pill { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: rgba(56,189,248,.14); color: var(--accent); border: 1px solid rgba(56,189,248,.35); }
    .header-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    select, input {
      background: var(--card);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 6px 10px;
      font-size: 12px;
      outline: none;
    }
    select:focus, input:focus, textarea:focus { border-color: var(--accent); }
    .layout {
      flex: 1;
      display: grid;
      grid-template-columns: 310px 1fr;
      min-height: 0;
    }
    aside {
      border-right: 1px solid var(--border);
      padding: 14px;
      overflow-y: auto;
      background: var(--panel);
      display: flex;
      flex-direction: column;
      gap: 14px;
      min-height: 0;
    }
    .aside-section { display: flex; flex-direction: column; gap: 6px; flex-shrink: 0; }
    .section-title { font-size: 11px; letter-spacing: .04em; text-transform: uppercase; color: var(--muted); font-weight: 600; }
    .ws-box { display: flex; gap: 6px; }
    .ws-box input { flex: 1; min-width: 0; }
    .file-list {
      max-height: 210px;
      overflow-y: auto;
      display: block;
      background: #0a1222;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 5px;
    }
    .file-item {
      display: flex;
      align-items: center;
      gap: 6px;
      width: 100%;
      text-align: left;
      background: transparent;
      border: 1px solid transparent;
      border-radius: 6px;
      padding: 6px 8px;
      margin-bottom: 2px;
      color: #cbd5e1;
      font-family: ui-monospace, Consolas, monospace;
      font-size: 12px;
      line-height: 1.35;
      cursor: pointer;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .file-item:hover { background: var(--card-hover); border-color: rgba(56,189,248,.4); color: #fff; }
    .file-item .tag {
      font-size: 10px;
      padding: 1px 5px;
      border-radius: 4px;
      background: rgba(56,189,248,.16);
      color: #7dd3fc;
      flex-shrink: 0;
    }
    .file-item .fname { overflow: hidden; text-overflow: ellipsis; flex: 1; }
    .file-item .act, .file-item .preview-act {
      font-size: 11px;
      padding: 1px 6px;
      border-radius: 4px;
      flex-shrink: 0;
      opacity: .78;
    }
    .file-item .preview-act {
      background: rgba(148,163,184,.14);
      color: #cbd5e1;
    }
    .file-item .preview-act:hover { opacity: 1; background: #334155; color: #fff; }
    .file-item .act {
      background: rgba(56,189,248,.12);
      color: var(--accent);
    }
    .file-item:hover .act { opacity: 1; background: var(--accent); color: #082f49; font-weight: 700; }
    .preset-btn {
      display: block;
      width: 100%;
      text-align: left;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 8px 10px;
      margin-bottom: 6px;
      color: var(--text);
      font-size: 12px;
      line-height: 1.4;
      cursor: pointer;
      transition: border-color .15s, background .15s;
    }
    .preset-btn:hover { border-color: var(--accent); background: var(--card-hover); }
    .tool-chips { display: flex; flex-wrap: wrap; gap: 5px; }
    .tool-chip {
      font-size: 11px;
      padding: 3px 8px;
      border-radius: 6px;
      background: var(--card);
      border: 1px solid var(--border);
      color: #cbd5e1;
      font-family: ui-monospace, Consolas, monospace;
    }
    main { display: flex; flex-direction: column; min-height: 0; min-width: 0; }
    .mode-bar {
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 8px 20px;
      border-bottom: 1px solid var(--border);
      background: #0e172a;
      flex-wrap: wrap;
      flex-shrink: 0;
    }
    .mode-bar span { font-size: 12px; color: var(--muted); margin-right: 4px; }
    .mode-pill {
      background: var(--card);
      color: #cbd5e1;
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 4px 12px;
      font-size: 12px;
      cursor: pointer;
      transition: all .15s;
    }
    .mode-pill:hover { border-color: var(--accent); }
    .mode-pill.active { background: var(--accent); color: #082f49; border-color: var(--accent); font-weight: 700; }
    #messages {
      flex: 1;
      overflow-y: auto;
      padding: 18px 24px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      min-height: 0;
    }
    .msg {
      max-width: 960px;
      padding: 14px 18px;
      border-radius: 12px;
      line-height: 1.65;
      font-size: 14px;
      word-break: break-word;
    }
    .msg.user { align-self: flex-end; background: #0284c7; color: #fff; white-space: pre-wrap; }
    .msg.agent { align-self: flex-start; background: var(--panel); border: 1px solid var(--border); width: 100%; }
    .tool-trace { display: flex; flex-direction: column; gap: 6px; margin-bottom: 12px; }
    .tool-step {
      background: #0a1222;
      border: 1px solid var(--border);
      border-left: 3px solid var(--accent);
      border-radius: 7px;
      padding: 7px 11px;
      font-family: ui-monospace, Consolas, monospace;
      font-size: 12px;
    }
    .tool-step.running { border-left-color: var(--warn); }
    .tool-step.ok { border-left-color: var(--ok); }
    .tool-step.err { border-left-color: var(--err); }
    .tool-step details { margin-top: 4px; }
    .tool-step pre { margin: 6px 0 0; max-height: 190px; overflow: auto; white-space: pre-wrap; color: #94a3b8; font-size: 11.5px; }
    .status-line { font-size: 12px; color: var(--muted); margin-top: 10px; display: flex; gap: 12px; align-items: center; }

    /* Clean Markdown Styling */
    .md-body h1 { font-size: 19px; margin: 14px 0 8px; color: #f8fafc; border-bottom: 1px solid var(--border); padding-bottom: 4px; }
    .md-body h2 { font-size: 16px; margin: 14px 0 6px; color: #7dd3fc; }
    .md-body h3 { font-size: 14.5px; margin: 12px 0 5px; color: #e2e8f0; }
    .md-body p { margin: 6px 0; }
    .md-body ul, .md-body ol { margin: 6px 0 10px; padding-left: 22px; }
    .md-body li { margin: 3px 0; }
    .md-body code { background: #0a1222; padding: 2px 6px; border-radius: 4px; font-family: ui-monospace, Consolas, monospace; font-size: 12.5px; color: #7dd3fc; }
    .md-body table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 13px; }
    .md-body th, .md-body td { border: 1px solid var(--border); padding: 6px 10px; text-align: left; }
    .md-body th { background: #182644; color: #f8fafc; }
    .code-wrap { margin: 10px 0; border: 1px solid var(--border); border-radius: 9px; overflow: hidden; background: #070d19; }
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
    }
    .copy-btn:hover { background: rgba(56,189,248,.15); }
    .code-wrap pre { margin: 0; padding: 12px; overflow-x: auto; font-family: ui-monospace, Consolas, monospace; font-size: 12.5px; line-height: 1.55; color: #e2e8f0; }
    .code-wrap pre code { background: transparent; padding: 0; color: inherit; font-size: inherit; }

    .composer {
      padding: 12px 20px;
      border-top: 1px solid var(--border);
      display: flex;
      gap: 10px;
      background: var(--panel);
      flex-shrink: 0;
    }
    textarea {
      flex: 1;
      resize: none;
      height: 52px;
      padding: 10px 12px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--card);
      color: var(--text);
      font-family: inherit;
      font-size: 14px;
    }
    button.primary { background: var(--accent); color: #082f49; border: none; border-radius: 8px; padding: 0 18px; font-weight: 700; cursor: pointer; }
    button.secondary { background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 7px; padding: 6px 11px; font-size: 12px; cursor: pointer; }
    button.secondary:hover { border-color: var(--accent); }
    button:disabled { opacity: 0.5; cursor: not-allowed; }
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
    .modal pre { background: #070d19; border: 1px solid var(--border); border-radius: 8px; padding: 10px; font-size: 12px; overflow-x: auto; }
  </style>
</head>
<body>
  <header>
    <h1>
      Code Agent
      <span class="pill">通义千问 Qwen</span>
      <span class="pill">多语言支持</span>
      <span class="pill">SSE 流式输出</span>
      <span class="pill">兼容 /v1 接口</span>
      <span class="pill">MCP Server</span>
    </h1>
    <div class="header-actions">
      <select id="model-select" title="切换通义千问模型">
        <option value="qwen-flash">qwen-flash（极速推荐 ~0.35s）</option>
        <option value="qwen-plus">qwen-plus（均衡）</option>
        <option value="qwen-max">qwen-max（深度推理）</option>
      </select>
      <button class="secondary" onclick="exportReport()">导出报告 .md</button>
      <button class="secondary" onclick="toggleModal(true)">对接主流平台</button>
      <button class="secondary" onclick="resetSession()">清空记忆</button>
    </div>
  </header>

  <div class="layout">
    <aside>
      <div class="aside-section">
        <div class="section-title">本地工作区（可切换任意项目目录）</div>
        <div class="ws-box">
          <input id="ws-input" placeholder="输入本地目录路径..." />
          <button class="secondary" onclick="switchWorkspace()">切换</button>
        </div>
      </div>

      <div class="aside-section">
        <div class="section-title">项目文件浏览器（点击一键分析）</div>
        <input id="file-filter" placeholder="搜索文件名（如 .py）..." oninput="renderFiles()" />
        <div class="file-list" id="file-list"></div>
      </div>

      <div class="aside-section">
        <div class="section-title">多语言一键体验</div>
        <button class="preset-btn" onclick="sendPreset('请审查 examples/buggy_calculator.py 中的所有 Bug 与安全隐患，并给出修复代码。')">
          🐍 审查 Python (buggy_calculator.py)
        </button>
        <button class="preset-btn" onclick="sendPreset('请审查 examples/buggy_service.js 中的所有安全漏洞与代码缺陷，并用 run_code_snippet 验证修复后的 JS 代码。')">
          🟨 审查 JavaScript (buggy_service.js)
        </button>
        <button class="preset-btn" onclick="sendPreset('请审查 examples/BuggyAccount.java 中的所有 Bug 与设计缺陷，给出修复后的 Java 代码。')">
          ☕ 审查 Java (BuggyAccount.java)
        </button>
        <button class="preset-btn" onclick="sendPreset('请用 git_diff 检查当前仓库的改动与提交状态并做一次审查。')">
          🌿 审查本地 Git 变更 (git_diff)
        </button>
      </div>

      <div class="aside-section">
        <div class="section-title">已接入工具（同步暴露给 MCP）</div>
        <div class="tool-chips" id="tools-list"></div>
      </div>
    </aside>

    <main>
      <div class="mode-bar">
        <span>任务模式：</span>
        <button class="mode-pill active" data-mode="review" onclick="selectMode('review', this)">代码审查</button>
        <button class="mode-pill" data-mode="generate" onclick="selectMode('generate', this)">代码生成</button>
        <button class="mode-pill" data-mode="explain" onclick="selectMode('explain', this)">代码解释</button>
        <button class="mode-pill" data-mode="test" onclick="selectMode('test', this)">测试生成</button>
        <button class="mode-pill" data-mode="refactor" onclick="selectMode('refactor', this)">重构建议</button>
      </div>

      <div id="messages">
        <div class="msg agent">
          你好！我是极速流式 <strong>Code Agent</strong>（默认 <code>qwen-flash</code>，首字响应约 0.35 秒）。<br/>
          上方可自由切换 <strong>代码审查 / 代码生成 / 代码解释 / 测试生成 / 重构建议</strong> 五种专业模式；左侧可直接点击任意代码文件一键分析，或点击右上角 <strong>「对接主流平台」</strong> 接入 Cherry Studio、Cursor、Open WebUI、Dify 或 LangChain。
        </div>
      </div>

      <div class="composer">
        <textarea id="input" placeholder="输入你的代码问题或需求（Enter 发送，Shift+Enter 换行）..."></textarea>
        <button class="primary" id="send-btn" onclick="sendMessage()">发送</button>
      </div>
    </main>
  </div>

  <div class="modal-bg" id="preview-modal" onclick="if(event.target===this)closePreview()">
    <div class="modal" style="width:min(860px, 94vw);">
      <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:10px;">
        <h2 id="preview-title" style="margin:0; font-size:15px;">源码预览</h2>
        <div style="display:flex; gap:8px;">
          <button class="primary" style="padding:6px 12px; font-size:12px;" onclick="analyzePreviewedFile()">交给 Code Agent 分析</button>
          <button class="secondary" onclick="closePreview()">关闭</button>
        </div>
      </div>
      <pre id="preview-code" style="max-height:68vh; overflow:auto; margin:0; line-height:1.5;"></pre>
    </div>
  </div>

  <div class="modal-bg" id="interop-modal" onclick="if(event.target===this)toggleModal(false)">
    <div class="modal">
      <h2>对接市面上主流 AI 产品（已实时开启）</h2>
      <p style="font-size:13px; color:#94a3b8;">本服务原生兼容 OpenAI Chat API 与 MCP（Model Context Protocol），可直接接入以下主流工具：</p>
      <h3>1. Cherry Studio / Open WebUI / Chatbox / LobeChat / Continue (VS Code)</h3>
      <pre>Base URL: http://127.0.0.1:8001/v1
API Key : local-code-agent（任意非空字符串）
Model   : code-agent（或 qwen-flash / qwen-plus）</pre>
      <h3>2. Cursor / Claude Desktop / Cline（MCP 工具直连）</h3>
      <pre>{
  "mcpServers": {
    "code-agent-tools": {
      "command": "python",
      "args": ["-m", "code_agent.mcp_server"],
      "env": { "PYTHONPATH": "<span id="mcp-src-path"></span>" }
    }
  }
}</pre>
      <h3>3. Dify / Coze 自定义工具插件（OpenAPI Schema）</h3>
      <pre>OpenAPI Schema URL: http://127.0.0.1:8001/openapi.json
MCP HTTP Endpoint : POST http://127.0.0.1:8001/mcp</pre>
      <div style="text-align:right; margin-top:12px;">
        <button class="primary" style="padding:8px 16px;" onclick="toggleModal(false)">知道了</button>
      </div>
    </div>
  </div>

  <script>
    let sessionId = crypto.randomUUID ? crypto.randomUUID() : String(Date.now());
    let activeMode = 'review';
    let allFiles = [];
    let transcript = [];

    function escapeHtml(s) {
      return (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }

    function copyCode(btn) {
      const code = btn.closest('.code-wrap').querySelector('code').textContent;
      navigator.clipboard.writeText(code).then(() => {
        const old = btn.textContent;
        btn.textContent = '已复制';
        setTimeout(() => btn.textContent = old, 1200);
      });
    }

    // Rock-solid Markdown renderer supporting fenced code blocks (even unclosed during streaming), tables, lists & inline styles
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
        s = s.replace(/\*([^*]+)\*/g, '<em>$1</em>');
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
            out.push(
              `<div class="code-wrap"><div class="code-head"><span>${escapeHtml(codeLang)}</span><button class="copy-btn" onclick="copyCode(this)">复制</button></div><pre><code>${escapeHtml(codeBuf.join('\n'))}</code></pre></div>`
            );
            inCode = false;
            codeLang = '';
            codeBuf = [];
          }
          continue;
        }
        if (inCode) {
          codeBuf.push(line);
          continue;
        }

        // Markdown pipe table support
        if (
          line.trim().startsWith('|') &&
          i + 1 < lines.length &&
          /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])
        ) {
          closeLists();
          const splitRow = (r) => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
          const headers = splitRow(line);
          i += 2;
          const rows = [];
          while (i < lines.length && lines[i].trim().startsWith('|')) {
            rows.push(splitRow(lines[i]));
            i++;
          }
          i--;
          out.push(
            '<table><thead><tr>' +
            headers.map(h => `<th>${inlineFmt(h)}</th>`).join('') +
            '</tr></thead><tbody>' +
            rows.map(r => '<tr>' + r.map(c => `<td>${inlineFmt(c)}</td>`).join('') + '</tr>').join('') +
            '</tbody></table>'
          );
          continue;
        }

        const hMatch = line.match(/^(#{1,3})\s+(.+)$/);
        if (hMatch) {
          closeLists();
          const lvl = hMatch[1].length;
          out.push(`<h${lvl}>${inlineFmt(hMatch[2])}</h${lvl}>`);
          continue;
        }

        const ulMatch = line.match(/^\s*[-*]\s+(.+)$/);
        if (ulMatch) {
          if (inOl) { out.push('</ol>'); inOl = false; }
          if (!inUl) { out.push('<ul>'); inUl = true; }
          out.push(`<li>${inlineFmt(ulMatch[1])}</li>`);
          continue;
        }

        const olMatch = line.match(/^\s*\d+\.\s+(.+)$/);
        if (olMatch) {
          if (inUl) { out.push('</ul>'); inUl = false; }
          if (!inOl) { out.push('<ol>'); inOl = true; }
          out.push(`<li>${inlineFmt(olMatch[1])}</li>`);
          continue;
        }

        closeLists();
        if (line.trim() === '') {
          out.push('<div style="height:4px;"></div>');
        } else {
          out.push(`<p>${inlineFmt(line)}</p>`);
        }
      }

      if (inCode) {
        out.push(
          `<div class="code-wrap"><div class="code-head"><span>${escapeHtml(codeLang)}（生成中...）</span><button class="copy-btn" onclick="copyCode(this)">复制</button></div><pre><code>${escapeHtml(codeBuf.join('\n'))}</code></pre></div>`
        );
      }
      closeLists();
      return out.join('');
    }

    function selectMode(mode, el) {
      activeMode = mode;
      document.querySelectorAll('.mode-pill').forEach(p => p.classList.remove('active'));
      if (el) el.classList.add('active');
    }

    function toggleModal(open) {
      document.getElementById('interop-modal').classList.toggle('open', open);
    }

    function fileExtTag(path) {
      const idx = path.lastIndexOf('.');
      if (idx === -1) return 'FILE';
      return path.slice(idx + 1).toUpperCase().slice(0, 4);
    }

    function renderFiles() {
      const kw = (document.getElementById('file-filter').value || '').trim().toLowerCase();
      const filtered = kw ? allFiles.filter(f => f.toLowerCase().includes(kw)) : allFiles;
      // Put source code files (.py/.js/.ts/.java/.cpp/.c/.go/.rs) first so code files are immediately visible
      const isCode = (f) => /\.(py|js|ts|tsx|java|cpp|cc|c|h|hpp|go|rs)$/i.test(f);
      const sorted = [...filtered].sort((a, b) => {
        const aCode = isCode(a) ? 0 : 1;
        const bCode = isCode(b) ? 0 : 1;
        return aCode !== bCode ? aCode - bCode : a.localeCompare(b);
      });
      const box = document.getElementById('file-list');
      box.innerHTML = sorted.slice(0, 80).map(f => {
        const safePath = f.replace(/\\/g, '/');
        return `<button type="button" class="file-item" data-path="${escapeHtml(safePath)}" title="点击一键分析 ${escapeHtml(safePath)}"><span class="tag">${escapeHtml(fileExtTag(safePath))}</span><span class="fname">${escapeHtml(safePath)}</span><span class="preview-act" data-action="preview" title="预览源码">预览</span><span class="act" data-action="analyze">分析</span></button>`;
      }).join('') || '<div style="font-size:12px;color:#94a3b8;padding:8px;">没有匹配的文件</div>';
    }

    let previewingPath = '';
    async function openPreview(path) {
      previewingPath = path;
      document.getElementById('preview-title').textContent = '源码预览 · ' + path;
      document.getElementById('preview-code').textContent = '加载中...';
      document.getElementById('preview-modal').classList.add('open');
      const res = await fetch('/api/file?path=' + encodeURIComponent(path));
      const data = await res.json();
      document.getElementById('preview-code').textContent = res.ok ? data.content : ('读取失败：' + (data.detail || '未知错误'));
    }
    function closePreview() {
      document.getElementById('preview-modal').classList.remove('open');
    }
    function analyzePreviewedFile() {
      const p = previewingPath;
      closePreview();
      if (p) clickFile(p);
    }

    document.getElementById('file-list').addEventListener('click', (e) => {
      const btn = e.target.closest('.file-item');
      if (!btn) return;
      const path = btn.dataset.path;
      if (!path) return;
      if (e.target.dataset && e.target.dataset.action === 'preview') {
        openPreview(path);
      } else {
        clickFile(path);
      }
    });

    function clickFile(path) {
      const prompts = {
        review: `请读取并审查 ${path}，指出潜在 Bug、安全隐患与修复建议。`,
        generate: `请参考 ${path} 的代码风格，帮我扩展一个配套工具函数并验证。`,
        explain: `请读取并通俗地解释 ${path} 的整体结构与核心函数逻辑。`,
        test: `请读取 ${path}，为其编写关键 pytest 单元测试并用工具验证。`,
        refactor: `请分析 ${path} 的代码坏味道与复杂度，给出重构建议和示例。`
      };
      sendPreset(prompts[activeMode] || prompts.review);
    }

    async function loadMeta() {
      const res = await fetch('/api/info');
      const data = await res.json();
      document.getElementById('model-select').value = data.model;
      document.getElementById('ws-input').value = data.workspace_root;
      document.getElementById('mcp-src-path').textContent = data.src_path;
      document.getElementById('tools-list').innerHTML = data.tools.map(t =>
        `<span class="tool-chip" title="${escapeHtml(t.description)}">${t.name}</span>`
      ).join('');
      await loadFiles();
    }

    async function loadFiles() {
      const res = await fetch('/api/files');
      const data = await res.json();
      allFiles = data.files || [];
      renderFiles();
    }

    async function switchWorkspace() {
      const path = document.getElementById('ws-input').value.trim();
      if (!path) return;
      const res = await fetch('/api/workspace', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({session_id: sessionId, path})
      });
      const data = await res.json();
      if (!res.ok) { alert('切换失败: ' + (data.detail || '路径无效')); return; }
      await loadFiles();
    }

    function sendPreset(text) {
      document.getElementById('input').value = text;
      sendMessage();
    }

    async function sendMessage() {
      const input = document.getElementById('input');
      const btn = document.getElementById('send-btn');
      const text = input.value.trim();
      if (!text) return;

      const box = document.getElementById('messages');
      const uDiv = document.createElement('div');
      uDiv.className = 'msg user';
      uDiv.textContent = text;
      box.appendChild(uDiv);

      const aDiv = document.createElement('div');
      aDiv.className = 'msg agent';
      const traceDiv = document.createElement('div');
      traceDiv.className = 'tool-trace';
      const bodyDiv = document.createElement('div');
      bodyDiv.className = 'md-body';
      bodyDiv.innerHTML = '<p style="color:#94a3b8;">正在思考...</p>';
      const statusDiv = document.createElement('div');
      statusDiv.className = 'status-line';
      aDiv.appendChild(traceDiv);
      aDiv.appendChild(bodyDiv);
      aDiv.appendChild(statusDiv);
      box.appendChild(aDiv);
      box.scrollTop = box.scrollHeight;

      input.value = '';
      btn.disabled = true;

      let accText = '';
      const activeSteps = {};

      try {
        const res = await fetch('/api/chat/stream', {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({
            session_id: sessionId,
            message: text,
            mode: activeMode,
            model: document.getElementById('model-select').value
          })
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

            if (evt.type === 'thinking') {
              statusDiv.textContent = `Step ${evt.step} · ${evt.model} 推理中...`;
            } else if (evt.type === 'tool_start') {
              const el = document.createElement('div');
              el.className = 'tool-step running';
              el.innerHTML = `⏳ [Step ${evt.step}] 调用 <strong>${escapeHtml(evt.tool_name)}</strong>(${escapeHtml(JSON.stringify(evt.arguments))}) ...`;
              traceDiv.appendChild(el);
              activeSteps[evt.step + ':' + evt.tool_name] = el;
              box.scrollTop = box.scrollHeight;
            } else if (evt.type === 'tool_end') {
              const rec = evt.record;
              const key = evt.step + ':' + rec.tool_name;
              const el = activeSteps[key] || document.createElement('div');
              el.className = 'tool-step ' + (rec.success ? 'ok' : 'err');
              const icon = rec.success ? '✅' : '❌';
              el.innerHTML = `${icon} [Step ${evt.step}] <strong>${escapeHtml(rec.tool_name)}</strong> (${rec.duration_ms}ms)
                <details><summary style="cursor:pointer;color:#94a3b8;">查看工具输出</summary><pre>${escapeHtml(rec.output || rec.error || '')}</pre></details>`;
              if (!el.parentNode) traceDiv.appendChild(el);
              box.scrollTop = box.scrollHeight;
            } else if (evt.type === 'token') {
              accText += evt.text;
              bodyDiv.innerHTML = renderMarkdown(accText);
              box.scrollTop = box.scrollHeight;
            } else if (evt.type === 'done') {
              const r = evt.result;
              const finalAns = accText || r.answer || '';
              bodyDiv.innerHTML = renderMarkdown(finalAns);
              transcript.push({role: 'user', content: text}, {role: 'assistant', content: finalAns});
              statusDiv.textContent = `完成 · ${(r.duration_ms / 1000).toFixed(2)}s · ${r.total_tokens} tokens · ${r.steps.length} step(s)`;
            }
          }
        }
      } catch (err) {
        bodyDiv.textContent = '请求出错：' + err.message;
      } finally {
        btn.disabled = false;
        box.scrollTop = box.scrollHeight;
      }
    }

    function exportReport() {
      if (!transcript.length) { alert('当前还没有对话记录可导出'); return; }
      const md = transcript.map(m =>
        m.role === 'user' ? `## 提问\n\n${m.content}\n` : `## Code Agent 分析报告\n\n${m.content}\n`
      ).join('\n---\n\n');
      const blob = new Blob([md], {type: 'text/markdown;charset=utf-8'});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = 'code_agent_report.md'; a.click();
      URL.revokeObjectURL(url);
    }

    async function resetSession() {
      await fetch('/api/reset', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({session_id: sessionId})
      });
      transcript = [];
      document.getElementById('messages').innerHTML =
        '<div class="msg agent">会话记忆已清空，请开始新的对话。</div>';
    }

    document.getElementById('input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    });
    loadMeta();
  </script>
</body>
</html>
"""


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    session_id: Optional[str] = None
    model: Optional[str] = None
    mode: Optional[str] = None


class ResetRequest(BaseModel):
    session_id: str


class WorkspaceRequest(BaseModel):
    path: str
    session_id: Optional[str] = None


class OpenAIMessage(BaseModel):
    role: str
    content: Any


class OpenAIChatRequest(BaseModel):
    model: str = "code-agent"
    messages: List[OpenAIMessage]
    stream: bool = False
    temperature: Optional[float] = None


def create_app(config: Optional[AgentConfig] = None) -> FastAPI:
    """Create FastAPI app with Streaming UI, OpenAI-compatible /v1 API, and MCP /mcp endpoint."""
    app_config = config or AgentConfig.from_env()
    app = FastAPI(
        title="Homework 1 - Code Agent API (OpenAI & MCP Compatible)",
        version="1.2.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    sessions: Dict[str, CodeAgent] = {}

    def get_agent(session_id: str, model: Optional[str] = None) -> CodeAgent:
        if session_id not in sessions:
            cfg = AgentConfig(
                api_key=app_config.api_key,
                base_url=app_config.base_url,
                model=model or app_config.model,
                temperature=app_config.temperature,
                max_steps=app_config.max_steps,
                memory_window=app_config.memory_window,
                timeout_seconds=app_config.timeout_seconds,
                max_retries=app_config.max_retries,
                retry_base_delay=app_config.retry_base_delay,
                workspace_root=app_config.workspace_root,
            )
            sessions[session_id] = CodeAgent(config=cfg)
        elif model and model in SUPPORTED_MODELS:
            sessions[session_id].set_model(model)
        return sessions[session_id]

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(content=HTML_PAGE, headers={"Cache-Control": "no-store"})

    @app.get("/api/health")
    def health() -> Dict[str, str]:
        return {"status": "ok", "model": app_config.model}

    @app.get("/api/info")
    def info() -> Dict[str, Any]:
        sample_agent = get_agent("_default_info")
        tools = [
            {"name": t.name, "description": t.description}
            for t in sample_agent.tools.list_tools()
        ]
        return {
            "model": app_config.model,
            "supported_models": SUPPORTED_MODELS,
            "workspace_root": str(app_config.workspace_root),
            "src_path": str(Path(__file__).resolve().parents[1]),
            "tools": tools,
        }

    @app.get("/api/files")
    def list_workspace_files() -> Dict[str, Any]:
        sample_agent = get_agent("_default_info")
        res = sample_agent.tools.execute("list_files", {"directory": ".", "max_depth": 3})
        files = [line for line in res.output.splitlines() if line and line != "(empty directory)"]
        return {"workspace_root": str(app_config.workspace_root), "files": files}

    @app.get("/api/file")
    def preview_workspace_file(path: str) -> Dict[str, Any]:
        sample_agent = get_agent("_default_info")
        res = sample_agent.tools.execute("read_file", {"path": path})
        if not res.success:
            raise HTTPException(status_code=400, detail=res.error or "Cannot read file")
        return {"path": path, "content": res.output, "metadata": res.metadata}

    @app.post("/api/workspace")
    def set_workspace(req: WorkspaceRequest) -> Dict[str, str]:
        target = Path(req.path).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            raise HTTPException(status_code=400, detail=f"Directory not found: {target}")
        app_config.workspace_root = target
        for agent in sessions.values():
            agent.set_workspace(target)
        return {"status": "ok", "workspace_root": str(target)}

    @app.post("/api/chat")
    def chat(req: ChatRequest) -> Dict[str, Any]:
        sid = req.session_id or str(uuid.uuid4())
        agent = get_agent(sid, model=req.model)
        prefix = MODE_PREFIXES.get(req.mode or "", "")
        result = agent.run(prefix + req.message)
        if result.error and not result.answer:
            raise HTTPException(status_code=500, detail=result.error)
        payload = result.to_dict()
        payload["session_id"] = sid
        return payload

    @app.post("/api/chat/stream")
    def chat_stream(req: ChatRequest) -> StreamingResponse:
        sid = req.session_id or str(uuid.uuid4())
        agent = get_agent(sid, model=req.model)
        prefix = MODE_PREFIXES.get(req.mode or "", "")

        def event_gen() -> Iterator[str]:
            for event in agent.run_stream(prefix + req.message):
                if event["type"] == "step_done":
                    continue
                if event["type"] == "done":
                    payload = {"type": "done", "result": event["result"].to_dict(), "session_id": sid}
                else:
                    payload = event
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    @app.post("/api/reset")
    def reset(req: ResetRequest) -> Dict[str, str]:
        if req.session_id in sessions:
            sessions[req.session_id].reset_memory()
        return {"status": "reset", "session_id": req.session_id}

    # --- Industry Interop 1: OpenAI-Compatible API (/v1/models, /v1/chat/completions) ---
    @app.get("/v1/models")
    def list_openai_models() -> Dict[str, Any]:
        now = int(time.time())
        model_ids = ["code-agent"] + SUPPORTED_MODELS
        return {
            "object": "list",
            "data": [
                {"id": mid, "object": "model", "created": now, "owned_by": "code-agent"}
                for mid in model_ids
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

        model_override = req.model if req.model in SUPPORTED_MODELS else app_config.model
        agent = get_agent(f"openai-{uuid.uuid4().hex[:8]}", model=model_override)
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        created = int(time.time())

        if not req.stream:
            result = agent.run(user_text)
            return {
                "id": completion_id,
                "object": "chat.completion",
                "created": created,
                "model": req.model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": result.answer},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": result.total_tokens,
                },
            }

        def openai_sse() -> Iterator[str]:
            for event in agent.run_stream(user_text):
                delta_text = ""
                if event["type"] == "tool_start":
                    delta_text = f"\n> 🔧 调用工具 `{event['tool_name']}`...\n"
                elif event["type"] == "token":
                    delta_text = event["text"]
                if delta_text:
                    chunk = {
                        "id": completion_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": req.model,
                        "choices": [
                            {"index": 0, "delta": {"content": delta_text}, "finish_reason": None}
                        ],
                    }
                    yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"

            final_chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": req.model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            yield f"data: {json.dumps(final_chunk, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(openai_sse(), media_type="text/event-stream")

    # --- Industry Interop 2: MCP (Model Context Protocol) JSON-RPC 2.0 HTTP Endpoint ---
    @app.post("/mcp")
    def mcp_endpoint(payload: Dict[str, Any]) -> Dict[str, Any]:
        sample_agent = get_agent("_default_info")
        resp = handle_mcp_request(payload, sample_agent.tools)
        return resp or {"jsonrpc": "2.0", "result": {"ok": True}}

    return app


def main() -> None:
    app = create_app()
    uvicorn.run(app, host="127.0.0.1", port=8001)


if __name__ == "__main__":
    main()
