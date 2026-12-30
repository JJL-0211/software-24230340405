# Design.md — Homework 1：智能代码审查助手设计文档

这篇文档用尽量直白的语言，讲清楚 **Code Agent 是怎么思考、怎么调用工具、怎么避免出错** 的。

---

## 1. 设计思路：为什么不直接把代码贴给大模型？

直接把代码复制给普通聊天框有三个痛点：
1. **看不到全貌**：每次都要人工复制粘贴，容易漏掉关联文件。
2. **容易“眼花”或胡编**：大模型纯靠“看”可能会漏掉某些静态语法陷阱，或者没运行过就拍脑袋说没问题。
3. **没有过程记录**：不知道结论是怎么查出来的。

因此我们采用 **ReAct（边想边做）+ Function Calling（函数调用）** 架构：给大模型接上 5 个可靠工具，让它像真正的工程师一样**先查、再测、最后下结论**。

---

## 2. 整体架构图

```mermaid
flowchart TD
    User["用户（网页界面 / 命令行）"] --> Agent["CodeAgent 核心循环\n负责调度思考与工具"]
    Agent --> Memory["ConversationMemory\n聊天记忆本"]
    Agent --> LLM["QwenLLMClient\n通义千问接口 + 自动重试"]
    Agent --> Registry["ToolRegistry\n工具箱总管"]

    Registry --> T1["list_files / read_file / search_code\n全语言文件读写与检索"]
    Registry --> T2["analyze_code & analyze_python_ast\n多语言静态体检 (Py/JS/Java/C++/Go)"]
    Registry --> T3["run_code_snippet & run_python_snippet\n多语言受限沙箱 (Python / Node / JDK)"]
    Registry --> T4["git_diff\nGit 改动与提交审查"]

    LLM <--> Qwen["通义千问云端模型\n(qwen-flash / qwen-plus / qwen-max)"]
```

此外，服务层对外同时暴露 **SSE 实时流式网页界面**、**标准 `/v1/chat/completions` 接口**（对接 Cherry Studio / Open WebUI / Continue / LangChain）以及 **MCP Server**（HTTP `/mcp` 与 stdio，对接 Cursor / Claude Desktop / Cline）。

---

## 3. 一次完整提问是怎么跑完的？

假设用户问：“请帮我审查 `examples/buggy_calculator.py`”。整个流程就像一场接力赛：

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as CodeAgent 大脑
    participant M as 记忆本 Memory
    participant L as 通义千问 LLM
    participant R as 工具箱 Tools

    U->>A: 提问：审查 buggy_calculator.py
    A->>M: 记下用户的话
    loop 最多循环 8 轮（防止死循环）
        A->>L: 把聊天记录 + 工具说明书发给千问
        L-->>A: 返回决策：要不要调工具？
        alt 不需要工具了（心里有答案了）
            A->>M: 记下最终回答
            A-->>U: 返回完整审查报告 + 工具调用轨迹
        else 需要调工具（例如先读文件、再做 AST 体检）
            A->>M: 记下模型想调用哪些工具
            A->>R: 真正执行工具（读源码 / AST 扫描 / 跑代码）
            R-->>A: 返回工具的真实执行结果
            A->>M: 把工具结果喂回记忆本，进入下一轮思考
        end
    end
```

---

## 4. 四个核心模块通俗拆解

### 4.1 大脑循环（`src/code_agent/agent.py`）
- 负责把“提问 → 思考 → 调工具 → 看结果 → 再思考 → 回答”串成一个闭环。
- **防死循环保护**：默认最多允许 8 轮工具调用（`max_steps=8`）。万一模型一直不停查资料，到达上限后会收走工具，请它根据手头已有信息直接总结回答。
- **全过程留痕**：每一步调了什么工具、传了什么参数、耗时几毫秒、成功还是报错，都会记录在 `AgentResult` 里，方便网页界面和命令行直接展示。

### 4.2 工具箱与安全防护（`src/code_agent/tools/`）
- 所有工具都遵守同一套模板（`BaseTool`），想加新工具只需写一个新类并注册进 `ToolRegistry`，不用改核心代码。
- **三道安全锁**：
  1. **不准出圈**：读写文件前会检查路径，阻止 `../../` 这种跳出项目目录的操作。
  2. **不碰密钥**：自动屏蔽 `.env` 文件，防止 API Key 被模型读走。
  3. **代码执行限时限权**：`run_python_snippet` 在临时子进程里运行，超过 5 秒自动掐断，并提前拦截 `os.system`、`subprocess`、`shutil.rmtree`、`requests` 等高危操作。
- **静态 AST 体检（`ast_analyzer.py`）**：利用 Python 自带的 `ast` 模块把代码拆成语法树，精准揪出：
  - 语法错误（`SyntaxError`）
  - 可变默认参数（如 `def foo(items=[]):`）
  - 裸 `except:`（会把 Ctrl+C 也吞掉）
  - 危险的 `eval()` / `exec()`
  - 圈复杂度太高的函数、没用到的 `import`、用 `== None` 而不是 `is None`

### 4.3 聊天记忆本（`src/code_agent/memory.py`）
- 记住最近 20 条消息，这样你才能连续追问。
- **贴心细节**：当对话太长需要删掉最早的旧记录时，不会把“模型请求工具”和“工具返回结果”从中间腰斩，而是自动对齐到下一句用户的提问开头，避免接口报错。

### 4.4 通义千问客户端与自动重试（`src/code_agent/llm.py`）
- 通过阿里云 DashScope 的兼容接口调用通义千问，默认采用极速 `qwen-flash`（首字响应约 0.35 秒），支持网页顶部一键切换 `qwen-plus` / `qwen-max`，并实现 `chat_stream()` 实时流式输出。
- 如果遇到网络超时、服务器繁忙或限流，会自动按 `1秒 → 2秒 → 4秒` 重试最多 3 次；如果是 API Key 填错这类确定性错误，会立刻给出明确报错；若模型偶尔输出截断/畸形的工具 JSON 参数，Agent 会自动将其规范序列化后存入记忆并反馈给模型自纠正，避免触发接口 400 错误。

---

## 5. 测试是怎么设计的？

- **单元测试（`tests/test_unit.py`）**：用模拟大模型（不花钱、秒级跑完），专门测边界情况——比如越界读文件、读 `.env`、代码死循环超时、网络超时重试、模型输出坏 JSON 参数时的自我恢复。
- **真实联网测试（`tests/test_integration_live.py`）**：真正连上通义千问 API，测两件事：① 能不能自己调工具查出真实 Bug；② 第二轮追问时能不能准确回答上一轮文件的细节。
