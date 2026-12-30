# Homework 2：多 Agent 代码协作工作流（Simple Workflow MVP）

这是一个基于 **通义千问（Qwen）** 搭建的 **5 个 AI 员工分工协作流水线**。  
如果说 Homework 1 是“一个全能程序员单打独斗”，那么 Homework 2 就是**一个小型软件研发团队**：有人负责写代码、有人负责挑刺审查、有人负责改 Bug、审查通过后还有两个人**同时开工**——一个写自动化测试并真的跑起来验证，另一个同步写好技术文档。

---

## 1. 一键运行（最简单的方式）

在 Windows 下，直接**双击根目录的 `run.bat`**，在弹出的中文菜单里选一个数字即可：

- 按 `1`：**打开可视化流程图网页界面**（推荐，自动打开 `http://127.0.0.1:8002`）。页面顶部有彩色 SVG 流程图，跑完后哪几个 Agent 干过活会直接亮绿灯，下方可以切换查看执行日志、Agent 间对话记录、审查报告、最终代码、真实 `pytest` 测试结果和技术文档。
- 按 `2`：**一键演示“老代码修 Bug 流水线”**——自动对内置的 `examples/buggy_inventory.py` 做审查 → 修复 → 复审 → 并行跑测试与写文档。
- 按 `3`：**一键演示“从零开发全流程”**——输入一句需求（或直接回车用默认的银行账户需求），看 5 个 Agent 自动配合完成写代码、审查、修 Bug、跑测试和写文档。
- 按 `4`：**一键运行全部测试**（单元测试 + 真实通义千问多 Agent 联网测试）。
- 按 `5`：**自动安装依赖**（首次运行如果缺少依赖包，先按 5）。

> 也支持命令行直跑：`run.bat web`、`run.bat demo-fix`、`run.bat demo-se`、`run.bat test`。

---

## 2. 团队里的 5 位 Agent 怎么配合？

```text
你的需求
   │
   ▼
[1] CoderAgent（写代码）
   │
   ▼
[2] ReviewerAgent（代码审查：复用项目 1 静态 AST 体检 + 通义千问深度审查）
   │
   ├── 发现问题且没超过最大轮数 ──► [3] FixerAgent（改 Bug）──┐
   │                                                          │ 改完送回复审（循环）
   │                                       ◄──────────────────┘
   │
   └── 审查通过（或达到轮数上限）──► 并行同时干活（省一半时间！）
                                       ├── [4] TesterAgent（写 pytest 用例并真实运行验证）
                                       └── [5] DocWriterAgent（写中文 Markdown 使用文档）
```

### 这个项目涵盖的全部核心能力
- **顺序执行**：写完代码交给审查员。
- **条件分支**：审查通过就去收尾，没通过就打回给修复员。
- **循环改错**：修复完会自动送回重新审查，直到通过（带最大轮数上限，绝不死循环）。
- **真正并行**：测试员和文档员用多线程同时工作，不用互相干等。
- **团队沟通 + 共享白板**：
  - `WorkflowState` 像一块“团队白板”，大家都能看到最新一版代码、历次审查打分和测试结果。
  - `MessageBus` 像“工作群消息”，每次交接工作（谁发给谁、说了什么）都留有清晰记录。
- **日志留档 + 断电续跑（Checkpoint）**：每跑完一步都会把进度保存到 `runs/<运行编号>/checkpoint.json`。万一中途断网或某一步报错，修好后用 `--resume` 可以**直接从出错那一步接着跑**，前面干完的活不用重做。
- **极易扩展**：想加第 6 个 Agent（比如安全扫描、代码格式化），只需写一个小类挂进流程图，引擎代码一行不用改。
- **极速流畅 + 实时动画（告别卡顿）**：默认采用 `qwen-flash` 极速模型（网页顶部可随时切换 `qwen-plus` / `qwen-max`），网页端采用 **SSE 实时推流**：运行到哪个节点，上方 SVG 流程图就实时闪烁高亮哪一个，并行阶段两个节点会同时亮起，不再傻等几十秒白屏。
- **多语言开放生成 + 真实编译运行验证**：支持 **Python（`pytest` 真跑）**、**JavaScript / Node.js（`node --test` 真跑）**、**Java（JDK `javac`/`java` 真实编译运行）**、**C++** 与 **Go**。网页端可下拉一键切换语言，CLI 支持 `--language` 参数或根据 `--file` 后缀自动识别语言。
- **一键导出成果物**：跑完后可直接下载对应语言的源码（`.py`/`.js`/`.java`/`.cpp`/`.go`）、测试文件、`.md` 文档，以及 **Dify Workflow DSL** 蓝图。
- **无缝对接市面上主流 AI 产品**：
  - **OpenAI 兼容接口（`/v1/chat/completions`）**：在 **Cherry Studio / Open WebUI / Chatbox / LobeChat / LangChain** 中填入 `Base URL: http://127.0.0.1:8002/v1`、模型选 `workflow-code-quality` 或 `workflow-review-fix`，即可在主流客户端里直接触发整条多 Agent 流水线并实时看到每步进度。
  - **Dify / Coze / n8n 对接**：支持 `POST /api/webhook/trigger` 外部触发，以及 `GET /api/workflows/dify-dsl` 导出 Dify 工作流蓝图。

---

## 3. 目录结构一览

```text
homework2/
├── run.bat                      # 【一键启动脚本】双击打开菜单，支持网页/演示/测试
├── .env.example                 # API Key 配置模板
├── requirements.txt             # 依赖清单
├── README.md                    # 本说明文档
├── Design.md                    # 架构与详细设计文档（含 Mermaid 流程图）
├── examples/
│   ├── buggy_inventory.py       # Python：带 Bug 库存管理示例（eval / 裸 except / 可变默认参数等）
│   ├── buggy_inventory.js       # JavaScript：带 Bug 库存管理示例（eval / 空 catch 等）
│   └── BuggyInventory.java      # Java：带 Bug 库存管理示例（== 比较字符串等）
├── src/workflow_mvp/
│   ├── config.py                # 读取 .env 中的通义千问配置
│   ├── llm.py                   # 通义千问接口封装（含重试、JSON/代码块提取）
│   ├── state.py                 # 团队白板(WorkflowState) + 工作群消息(MessageBus)
│   ├── static_analyzer.py       # 复用自项目 1 并扩展的多语言静态体检工具
│   ├── languages.py             # 多语言规范与测试运行器（Python/JS/Java/C++/Go）
│   ├── engine.py                # 流程调度引擎（顺序/分支/循环/并行/断点续跑）
│   ├── workflows.py             # 两条内置流水线（全流程开发 / 已有代码审查修复）
│   ├── cli.py                   # 命令行入口（支持 --task / --file / --language / --resume）
│   ├── web.py                   # 可视化流程图网页界面（FastAPI）
│   └── agents/                  # 5 位 Agent 员工的代码
│       ├── base.py              # 统一员工接口模板 BaseAgent
│       ├── coder.py             # 编码 Agent
│       ├── reviewer.py          # 审查 Agent
│       ├── fixer.py             # 修复 Agent
│       ├── tester.py            # 测试验证 Agent（真跑 pytest / node --test / javac，失败还能自修测试）
│       └── doc_writer.py        # 文档生成 Agent
└── tests/
    ├── test_unit.py             # 引擎功能、并发、断点恢复、扩展性、Web 接口测试
    └── test_integration_live.py # 真实通义千问多 Agent 端到端联网测试
```

---

## 4. 断点续跑怎么用？

如果某次命令行运行在中途因网络问题失败了，控制台会提示类似 `runs/abc1234567/checkpoint.json` 的存档路径，重新执行下面命令即可从断点继续：

```powershell
$env:PYTHONPATH="src"; python -m workflow_mvp.cli --resume runs/<运行编号>/checkpoint.json
```

---

## 5. 测试验证情况

运行 `run.bat test`（或 `python -m pytest -v`）可验证全部 **12 项测试**：
- **8 项单元测试**：验证顺序/条件分支/循环/并行逻辑、真实并发加速、中途故障后断点续跑、自定义新 Agent 扩展、多代码块提取、多语言（JS/Java/C++/Go）静态检查与 Web 接口。
- **4 项真实通义千问联网测试**：分别跑通 **Python Bug 修复流（`pytest` 真跑通过）**、**Python 需求全流程**、**JavaScript Bug 修复流（Node.js `node --test` 真跑通过）** 以及 **Java 需求全流程（JDK `javac` 编译 + `java` 运行通过）**。
