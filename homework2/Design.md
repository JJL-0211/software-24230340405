# Design.md — Homework 2：多 Agent 代码协作工作流设计文档

这篇文档用通俗清晰的方式，介绍这套 **多 Agent Workflow 引擎** 的核心设计、协作原理以及如何扩展它。

---

## 1. 为什么要做多 Agent 协作？

如果把“写代码 + 审查 + 修 Bug + 写测试 + 写文档”全塞进一次提示词里，大模型很容易顾此失彼：写了功能忘了校验边界、改了 Bug 又引入新问题，而且没法确定代码能不能真正跑通。

**拆分角色 + 流程编排**就像真实软件公司的流水线：
- 每个 Agent 只专注做好自己那一件事（提示词更短、目标更专一、输出更稳）。
- 审查员（`ReviewerAgent`）引入确定性的 **静态 AST 检查**（复用项目 1 的核心工具），把住了质量底线。
- 测试员（`TesterAgent`）真的把 `pytest` 跑起来，用运行结果说话，而不是靠大模型“口头保证代码没错”。

---

## 2. 流程图与整体架构

### 2.1 工作流执行流程图

```mermaid
flowchart LR
    Start((开始)) --> Coder["CoderAgent\n写第一版代码"]
    Coder -->|提交代码| Reviewer["ReviewerAgent\nAST 体检 + 千问审查"]
    Reviewer --> Gate{"审查通过？\n或达到最大轮数？"}
    Gate -->|未通过：发缺陷清单| Fixer["FixerAgent\n按清单修 Bug"]
    Fixer -->|提交新版代码| Reviewer
    Gate -->|通过：进入收尾| Fork["ParallelNode\n同时派发两个任务"]
    Fork --> Tester["TesterAgent\n写测试并真实运行 pytest"]
    Fork --> Doc["DocWriterAgent\n写中文技术文档"]
    Tester --> Join((汇总完成))
    Doc --> Join
```

### 2.2 核心模块关系图

```mermaid
classDiagram
    class WorkflowGraph {
        <<流程蓝图>>
        +add_node() 添加单个Agent
        +add_parallel_node() 添加并行任务组
        +add_edge() 添加顺序连线
        +add_conditional_edge() 添加条件分叉
        +describe_topology() 导出前端绘图数据
    }

    class WorkflowEngine {
        <<总调度引擎>>
        +run() 从头运行流程
        +resume() 从断点存档继续跑
    }

    class WorkflowState {
        <<团队共享白板>>
        +current_code 最新代码
        +code_revisions 历代代码版本
        +review_reports 历轮审查报告
        +test_result pytest真实运行结果
        +documentation 最终技术文档
        +execution_logs 每步耗时与Token
    }

    class MessageBus {
        <<团队工作群>>
        +send() 发一条交接消息
        +get_inbox() 查看发给自己的消息
        +get_all() 查看全部沟通记录
    }

    class BaseAgent {
        <<统一员工接口>>
        +run(state, bus) 干活并更新白板和发消息
    }

    WorkflowEngine --> WorkflowGraph
    WorkflowEngine --> WorkflowState
    WorkflowEngine --> MessageBus
    WorkflowGraph --> BaseAgent
    BaseAgent <|-- CoderAgent
    BaseAgent <|-- ReviewerAgent
    BaseAgent <|-- FixerAgent
    BaseAgent <|-- TesterAgent
    BaseAgent <|-- DocWriterAgent
```

---

## 3. Agent 之间怎么沟通？（共享状态 + 消息总线）

本项目同时采用了两种协作机制，各司其职：

1. **共享白板（`WorkflowState`）**：存放结构化成果物（代码版本列表、审查报告、测试结果、文档）。任何 Agent 都能直接拿到最新、格式统一的数据，也能一键存成 JSON 存档。
2. **工作群消息（`MessageBus`）**：记录显式的交接通知（谁 → 谁、消息类型、摘要内容），带线程锁保护，即使在并行阶段多个 Agent 同时发言也不会乱。

| 交接环节 | 发送方 → 接收方 | 交接内容 |
| --- | --- | --- |
| 初版完成 | `coder_agent` → `reviewer_agent` | 通知代码 v1 已生成，请审查 |
| 审查打回 | `reviewer_agent` → `fixer_agent` | 附上评分、具体 Bug 清单和修改建议 |
| 修复重提 | `fixer_agent` → `reviewer_agent` | 通知已按意见生成新版代码，请复审 |
| 并行收尾 | `tester_agent` / `doc_writer_agent` → 全体 (`*`) | 广播 pytest 真实运行结果与文档生成结果 |

---

## 4. 可靠性设计：怎么防死循环、防报错、支持断电续跑？

1. **审查硬门禁（复用项目 1 AST 检查）**：如果静态 AST 检查发现代码有语法错误、`eval/exec`、裸 `except:` 或可变默认参数等高危问题，就算大模型一时疏忽给了“通过”，程序也会强行拦截为“未通过”，逼着 `FixerAgent` 真正改掉。
2. **双保险防死循环**：修复循环受 `max_review_rounds` 限制，同时引擎层面还有全局最大跳转次数上限（`max_transitions=25`）。
3. **测试员自我纠错**：`TesterAgent` 写完 pytest 后会立即在临时目录里真实运行；万一某个测试断言写得不够准确导致失败，它会把报错信息看一遍并自动修正测试代码重新运行（最多尝试 3 次）。
4. **节点重试 + Checkpoint 断点续跑**：
   - 每个节点支持独立配置失败自动重试。
   - 每进入一个节点和跑完一个节点，引擎都会把白板状态和聊天记录存入 `runs/<run_id>/checkpoint.json`，并把流水日志追加到 `events.jsonl`。
   - 调用 `engine.resume(checkpoint_path)` 时，引擎会自动跳过已经跑完的节点，直接从中断处接着往下跑。

---

## 5. 可扩展性：如何轻松新增一个 Agent？

整套框架把“流程编排引擎”和“具体业务 Agent”完全解耦。如果想加一个“自动添加开源协议头”的新 Agent，只需要 10 行代码：

```python
class LicenseHeaderAgent(BaseAgent):
    name = "license_agent"
    role = "版权头检查 Agent"

    def run(self, state: WorkflowState, bus: MessageBus):
        header = "# SPDX-License-Identifier: MIT\n"
        if not state.current_code.startswith(header):
            state.add_code_revision(self.name, header + state.current_code, "添加 MIT 协议头")
        bus.send(self.name, "*", "license_checked", "已检查协议头")
        return "License header checked", 0

# 直接挂到任意流程节点之间
graph.add_node("license", agent.name, agent.run)
graph.add_edge("coder", "license")
graph.add_edge("license", "reviewer")
```

---

## 6. 多语言支持与自动化测试覆盖一览

引擎通过 `src/workflow_mvp/languages.py` 统一管理目标语言规范与测试运行器：
- **Python**：Python `ast` 静态检查（复用作业 1）+ `python -m pytest` 真实执行
- **JavaScript / Node.js**：`node --check` 真实语法校验 + 安全规则 + `node --test` 真实执行
- **Java**：`javac` 真实编译检查 + 安全规则 + `javac` / `java` 零依赖黑盒测试真实执行
- **C++ / Go**：静态安全规则检查 + 测试代码生成（若本机装有 `g++` / `go` 则自动真跑）

- **单元测试（`tests/test_unit.py`，8 项）**：覆盖顺序/分支/循环/并行、并发耗时验证、节点失败后断点恢复、自定义 Agent 扩展、多语言静态分析与多语言 Web/SSE/Resume/Dify DSL/`/v1` 接口。
- **真实联网端到端测试（`tests/test_integration_live.py`，4 项）**：真实调用通义千问，分别跑通 Python 修复流、Python 全流程、JavaScript（`node --test` 真跑）与 Java（`javac`/`java` 真跑）端到端工作流，全部通过。
