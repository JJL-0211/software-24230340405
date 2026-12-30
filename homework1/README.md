# Homework 1：智能代码审查助手（Code Agent）

这是一个基于 **通义千问（Qwen）** 开发的 **代码助手 Agent**。  
如果把普通聊天大模型比作“只能靠嘴回答问题的顾问”，那么 **Code Agent** 就是“配齐了工具箱的程序员”——你只要告诉它想看哪个文件，它会**自己去找文件、读源码、做静态体检、跑验证代码**，最后给你一份有理有据的审查报告和修改方案。

---

## 1. 一键运行（最简单的方式）

在 Windows 下，直接**双击根目录的 `run.bat`**，就能看到中文菜单：

- 按 `1`：**打开网页版界面**（推荐，自动弹出浏览器 `http://127.0.0.1:8001`，点一下左侧示例按钮就能体验）。
- 按 `2`：**进入命令行聊天模式**，像聊天一样多轮追问代码问题。
- 按 `3`：**一键演示**，自动帮内置的“带 Bug 示例文件”找茬并给出修复方法。
- 按 `4`：**一键跑完所有测试**（验证本地逻辑 + 真实通义千问联网效果）。
- 按 `5`：**自动安装依赖**（如果你的电脑还没装过依赖包，先按一次 5 即可）。

> 也可以在终端里直接传参数启动：`run.bat web`、`run.bat cli`、`run.bat demo`、`run.bat test`。

---

## 2. 它能做什么？（全面支持多语言）

给它配了 **8 个本地“手脚”工具**（支持 Python / JavaScript / TypeScript / Java / C++ / Go 等主流语言），大模型会根据你的问题自己决定用哪几个：

| 工具名 | 通俗说明 | 什么时候会用到 |
| --- | --- | --- |
| `list_files` | 看看文件夹里有哪些文件 | 你问“项目里有哪些示例文件”时 |
| `read_file` | 打开任意语言的代码文件并带上行号 | 你让它审查某个具体文件时 |
| `search_code` | 在整个项目里搜关键词 | 你问“哪些地方写了 `except` 或 `catch`”时 |
| `analyze_code` | **多语言静态代码体检**（Python AST / Node 语法检查 / JDK `javac` 编译检查 / C++ & Go 安全规则） | 审查 Python / JS / TS / Java / C++ / Go 代码时自动发现语法与安全隐患 |
| `analyze_python_ast` | Python 深度 AST 体检（含圈复杂度与函数长度） | 深度分析 Python 文件复杂度与代码坏味道时 |
| `run_code_snippet` | **多语言受限代码沙箱**（支持 **Python / JavaScript(Node.js) / Java(JDK)** 真实运行验证） | 需要现场复现 Bug 或验证多语言修复代码运行结果时（带超时和危险调用拦截） |
| `run_python_snippet` | Python 快捷验证沙箱 | 快捷验证 Python 代码片段时 |
| `git_diff` | 查看本地 Git 未提交改动与最近提交 | 提交代码前让 Agent 自动做一次 PR 审查 |

此外，它还具备：
- **极速流式响应（不再卡顿）**：默认采用 `qwen-flash`（首字响应约 0.35 秒），网页端通过 SSE 实时弹出每一步工具调用卡片并逐字输出回答，顶部也可一键切换 `qwen-plus` / `qwen-max`。
- **任意本地项目浏览**：网页左侧可直接输入电脑上的任意项目文件夹路径，点击文件树里的代码一键审查。
- **无缝对接市面上主流 AI 产品**：
  - **OpenAI 兼容接口（`/v1/chat/completions`）**：在 **Cherry Studio / Open WebUI / Chatbox / LobeChat / Continue (VS Code) / LangChain** 中填写 `Base URL: http://127.0.0.1:8001/v1`、模型填 `code-agent`，即可直接调用本助手。
  - **MCP Server（Model Context Protocol）**：支持 HTTP `POST /mcp` 与命令行 `python -m code_agent.mcp_server`，可直接接入 **Cursor / Claude Desktop / Cline / Cherry Studio**，让主流 AI IDE 直接使用本项目的 AST 体检与代码分析工具。
  - **Dify / Coze 插件接入**：直接导入 `http://127.0.0.1:8001/openapi.json` 即可作为自定义工具使用。
- **多轮记忆与出错自动重试**：记住上下文对话；网络波动自动指数退避重试；屏蔽 `.env` 密钥与越界路径访问。

---

## 3. 目录里都有什么文件？

```text
homework1/
├── run.bat                      # 【一键启动脚本】双击即可使用网页版/命令行/演示/测试
├── .env.example                 # API Key 配置模板
├── requirements.txt             # 依赖清单
├── README.md                    # 本说明文档
├── Design.md                    # 设计原理文档（含流程图）
├── examples/                    # 内置的 4 个“故意藏了 Bug 的示例代码”，方便立刻演示多语言审查
│   ├── buggy_calculator.py      # Python：含 eval 注入、裸 except、可变默认参数、除零 Bug
│   ├── order_service.py         # Python：含折扣叠加超 100%、未校验负数价格、圈复杂度偏高等问题
│   ├── buggy_service.js         # JavaScript：含 eval 注入、空 catch、字符串比较等缺陷
│   └── BuggyAccount.java        # Java：含 == 比较字符串、裸 catch、余额校验缺失等缺陷
├── src/code_agent/              # 核心源码
│   ├── config.py                # 读取 .env 里的通义千问 API 配置
│   ├── llm.py                   # 调用通义千问接口 + 网络异常自动重试
│   ├── memory.py                # 多轮聊天记忆管理（自动裁剪过长历史）
│   ├── prompts.py               # 告诉大模型“你是代码审查专家”的角色设定
│   ├── agent.py                 # 核心大脑：思考 -> 调工具 -> 看结果 -> 回答
│   ├── cli.py                   # 命令行界面
│   ├── web.py                   # 网页界面（FastAPI）
│   └── tools/                   # 8 个工具的具体实现
└── tests/                       # 自动化测试（单元测试 + 真实联网测试）
```

---

## 4. API Key 配置说明

程序通过项目根目录的 `.env` 文件读取通义千问配置：

```env
DASHSCOPE_API_KEY=你的通义千问API_Key
DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
QWEN_MODEL=qwen-flash
```

> 默认使用极速 `qwen-flash`，也可按需切换为 `qwen-plus` 或 `qwen-max`。

> **提交作业小提醒**：`.gitignore` 已经排除了 `.env`。如果你要把代码上传到 GitHub / Gitee 或打包发给别人，记得不要把包含个人密钥的 `.env` 发出去（保留 `.env.example` 就够了）。

---

## 5. 测试验证情况

运行 `run.bat test`（或 `python -m pytest -v`）可验证全部 **13 项测试**：
- **9 项单元测试**：检查文件读取安全隔离、多语言（Python/JS/Java/C++/Go）静态缺陷扫描、Python/Node.js/JDK Java 沙箱真跑与危险调用拦截、聊天记忆裁剪、Agent 工具调用与容错、超时重试、MCP 与 Web 接口。
- **4 项真实联网测试**：真实调用通义千问，验证它能自主调用工具审查 **Python (`buggy_calculator.py`)、JavaScript (`buggy_service.js`)、Java (`BuggyAccount.java`)**，支持流式输出并在多轮对话中记住上下文。
