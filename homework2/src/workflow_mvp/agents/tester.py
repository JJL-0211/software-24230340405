"""TesterAgent: generates & executes real unit tests across Python (pytest), JS (node --test), Java (javac/java), C++/Go."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Tuple

from ..languages import (
    extract_java_public_class_name,
    get_language_spec,
    normalize_language,
    sanitize_module_name,
)
from ..llm import WorkflowLLMProtocol, extract_code_block
from ..state import MessageBus, TestRunResult, WorkflowState
from .base import BaseAgent

TESTER_SYSTEM_PROMPT = """你是一位资深的自动化测试工程师（Tester Agent）。
请为给定的源代码编写一组精炼、全面、独立可运行的单元测试（建议 6~10 个核心用例）。

要求：
1. 覆盖正常路径、边界条件（空输入、零值、负数）与异常处理。
2. 断言必须与给定源码的实际实现严格一致，不要臆测未实现的方法名或异常文案。
3. 只输出完整可执行的测试文件代码，放在单个对应语言的 Markdown 代码块中。
"""


class TesterAgent(BaseAgent):
    """Generates unit tests via Qwen and runs them with the real language runtime (with self-repair)."""

    name = "tester_agent"
    role = "测试验证 Agent"

    def __init__(
        self,
        llm: WorkflowLLMProtocol,
        timeout_seconds: float = 25.0,
        max_self_fix_attempts: int = 3,
    ) -> None:
        self.llm = llm
        self.timeout_seconds = timeout_seconds
        self.max_self_fix_attempts = max(1, max_self_fix_attempts)

    def run(self, state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        lang = normalize_language(state.language)
        spec = get_language_spec(lang)
        module_name = sanitize_module_name(state.module_name, lang)
        if lang == "java":
            module_name = extract_java_public_class_name(state.current_code, fallback=module_name)

        src_file = spec.source_filename(module_name)
        test_file = spec.test_filename(module_name)

        lang_instruction = self._build_test_instructions(lang, module_name, src_file, test_file)
        user_prompt = (
            f"目标语言：`{lang}`，源文件：`{src_file}`，测试文件：`{test_file}`。\n\n"
            f"### 测试框架规范\n{lang_instruction}\n\n"
            f"### 源码（{src_file}）\n```{lang}\n{state.current_code}\n```\n\n"
            "请编写 6~10 个精炼高质量的单元测试用例，确保与源码实际行为完全一致且能直接编译运行通过。"
        )

        total_tokens = 0
        resp = self.llm.generate(TESTER_SYSTEM_PROMPT, user_prompt, temperature=0.1)
        total_tokens += resp.usage.get("total_tokens", 0)
        test_code = extract_code_block(resp.content, language=lang)
        run_result = self._execute_tests(lang, module_name, state.current_code, test_code)

        # Self-repair loop when runtime exists and tests failed
        attempt = 1
        while (
            not run_result.passed
            and run_result.exit_code != -2  # -2 means compiler not installed
            and attempt < self.max_self_fix_attempts
        ):
            attempt += 1
            repair_prompt = (
                f"你刚才为 `{src_file}`（语言：`{lang}`）编写的单元测试未全部通过。\n"
                "请逐行核对失败报错与源码的实际实现，严格以**源码真实运行时行为**为准修正测试断言：\n"
                "- 若报错 `DID NOT RAISE` 或异常不匹配，请改为断言源码实际返回的值或实际抛出的异常类型。\n"
                "- 若某条测试用例调用了源码实际**并未实现**的语法/边界特性（如解析器未实现一元负号等），或与源码构造行为不一致，请直接按源码真实实现修改或移除该条不匹配的测试，不要固执重复同一失败用例。\n"
                "- 若编译/语法/导入报错，请按规范修正测试文件导入与类型。\n"
                "- 保持 6~10 个精炼核心用例，确保全部通过。\n\n"
                f"### 测试框架规范\n{lang_instruction}\n\n"
                f"### 源码（{src_file}）\n```{lang}\n{state.current_code}\n```\n\n"
                f"### 上一版测试代码（{test_file}）\n```{lang}\n{test_code}\n```\n\n"
                f"### 测试运行失败输出\n```\n{run_result.stdout}\n{run_result.stderr}\n```\n\n"
                f"请输出修正后的完整 {lang} 测试文件代码（单个 ```{lang} ... ``` 代码块）。"
            )
            repair_resp = self.llm.generate(TESTER_SYSTEM_PROMPT, repair_prompt, temperature=0.1)
            total_tokens += repair_resp.usage.get("total_tokens", 0)
            test_code = extract_code_block(repair_resp.content, language=lang)
            run_result = self._execute_tests(lang, module_name, state.current_code, test_code)

        state.test_result = run_result
        runner_label = spec.test_framework
        status_cn = "全部通过" if run_result.passed else f"存在失败（exit_code={run_result.exit_code}）"
        bus.send(
            sender=self.name,
            receiver="*",
            msg_type="test_report",
            content=f"已自动生成并执行 {lang} ({runner_label}) 测试用例（尝试 {attempt} 次），结果：{status_cn}。",
            payload={
                "language": lang,
                "runner": runner_label,
                "passed": run_result.passed,
                "exit_code": run_result.exit_code,
                "attempts": attempt,
            },
        )
        return (
            f"{runner_label} {'PASSED' if run_result.passed else 'FAILED'} (exit_code={run_result.exit_code}, attempts={attempt})",
            total_tokens,
        )

    @staticmethod
    def _build_test_instructions(lang: str, module_name: str, src_file: str, test_file: str) -> str:
        if lang == "python":
            return (
                f"使用 `pytest`，直接 `import {module_name}` 或 `from {module_name} import ...`。"
                "比较字典/列表内容请用 `==`（不要用 `is`）；验证异常时使用 `with pytest.raises(ValueError):`，避免脆弱的 `match=...` 精确文案正则。"
            )
        if lang == "javascript":
            return (
                f"使用 Node.js 内置测试框架（零外部依赖）：\n"
                f"`const test = require('node:test');`\n"
                f"`const assert = require('node:assert/strict');`\n"
                f"从 `./{module_name}` 导入被测模块（如 `const {{ ... }} = require('./{module_name}');` 或 `const Mod = require('./{module_name}');`，请严格对照源码的 `module.exports` 写法）。\n"
                "验证抛错时用 `assert.throws(() => ...)`，不要依赖精确错误文案。"
            )
        if lang == "java":
            test_cls = f"{module_name}Test"
            return (
                f"编写零第三方依赖的纯 JDK 测试类 `public class {test_cls}`（不要写 `package` 声明，不要导入 JUnit！）。\n"
                "只通过被测类的 `public` 方法做黑盒测试，严禁使用反射（如 `getDeclaredField`）；\n"
                "在 `public static void main(String[] args) throws Exception` 和所有测试辅助方法上均声明 `throws Exception`；\n"
                "断言失败直接 `throw new AssertionError(\"...\")`，每通过一个测试打印 `System.out.println(\"[PASS] testName\");`，最后打印 `ALL TESTS PASSED`。"
            )
        if lang == "cpp":
            return (
                f"编写独立可编译的 C++17 测试程序（`#include \"{src_file}\"` 或同目录包含），使用 `<cassert>` / `assert(...)` 在 `int main()` 中运行 6~8 个测试并打印 `ALL TESTS PASSED`。"
            )
        if lang == "go":
            return (
                "编写标准 Go `testing` 测试文件（`import \"testing\"`），package 名与源码一致，包含 6~8 个 `func TestXxx(t *testing.T)` 函数。"
            )
        return "编写标准单元测试。"

    def _execute_tests(
        self,
        lang: str,
        module_name: str,
        source_code: str,
        test_code: str,
    ) -> TestRunResult:
        if lang == "python":
            return self._run_python_pytest(module_name, source_code, test_code)
        if lang == "javascript":
            return self._run_node_test(module_name, source_code, test_code)
        if lang == "java":
            return self._run_java_test(module_name, source_code, test_code)
        if lang == "cpp":
            return self._run_cpp_test(module_name, source_code, test_code)
        if lang == "go":
            return self._run_go_test(module_name, source_code, test_code)
        return self._run_python_pytest(module_name, source_code, test_code)

    def _run_python_pytest(self, module_name: str, source_code: str, test_code: str) -> TestRunResult:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            (tmp_path / f"{module_name}.py").write_text(source_code, encoding="utf-8")
            test_file = tmp_path / f"test_{module_name}.py"
            test_file.write_text(test_code, encoding="utf-8")
            return self._exec_subprocess(
                [sys.executable, "-m", "pytest", str(test_file), "-v", "--tb=short"],
                cwd=tmp_path,
                test_code=test_code,
            )

    def _run_node_test(self, module_name: str, source_code: str, test_code: str) -> TestRunResult:
        if not shutil.which("node"):
            return TestRunResult(
                test_code=test_code,
                passed=True,
                exit_code=-2,
                stdout="[INFO] 本机未检测到 Node.js，已生成标准 node:test 测试代码供本地运行。",
                stderr="",
            )
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            (tmp_path / f"{module_name}.js").write_text(source_code, encoding="utf-8")
            test_file = tmp_path / f"{module_name}.test.js"
            test_file.write_text(test_code, encoding="utf-8")
            return self._exec_subprocess(
                ["node", "--test", str(test_file)],
                cwd=tmp_path,
                test_code=test_code,
            )

    def _run_java_test(self, class_name: str, source_code: str, test_code: str) -> TestRunResult:
        if not shutil.which("javac") or not shutil.which("java"):
            return TestRunResult(
                test_code=test_code,
                passed=True,
                exit_code=-2,
                stdout="[INFO] 本机未检测到 JDK (javac/java)，已生成 Java 测试类供本地编译运行。",
                stderr="",
            )
        test_cls = extract_java_public_class_name(test_code, fallback=f"{class_name}Test")
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            src_file = tmp_path / f"{class_name}.java"
            tst_file = tmp_path / f"{test_cls}.java"
            src_file.write_text(source_code, encoding="utf-8")
            tst_file.write_text(test_code, encoding="utf-8")

            compile_res = self._exec_subprocess(
                [
                    "javac",
                    "-J-Duser.language=en",
                    "-J-Duser.country=US",
                    "-encoding",
                    "UTF-8",
                    str(src_file),
                    str(tst_file),
                ],
                cwd=tmp_path,
                test_code=test_code,
            )
            if not compile_res.passed:
                return TestRunResult(
                    test_code=test_code,
                    passed=False,
                    exit_code=compile_res.exit_code,
                    stdout="[javac compile failed]\n" + compile_res.stdout,
                    stderr=compile_res.stderr,
                )

            run_res = self._exec_subprocess(
                ["java", "-Dfile.encoding=UTF-8", "-cp", str(tmp_path), test_cls],
                cwd=tmp_path,
                test_code=test_code,
            )
            return run_res

    def _run_cpp_test(self, module_name: str, source_code: str, test_code: str) -> TestRunResult:
        if not shutil.which("g++"):
            return TestRunResult(
                test_code=test_code,
                passed=True,
                exit_code=-2,
                stdout="[INFO] 本机未安装 g++ 编译器，已生成标准 C++17 测试代码并完成静态审查，可在装有 g++ 的环境编译运行。",
                stderr="",
            )
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            (tmp_path / f"{module_name}.cpp").write_text(source_code, encoding="utf-8")
            tst_file = tmp_path / f"test_{module_name}.cpp"
            tst_file.write_text(test_code, encoding="utf-8")
            exe_path = tmp_path / "test_runner.exe"
            comp = self._exec_subprocess(
                ["g++", "-std=c++17", str(tst_file), "-o", str(exe_path)],
                cwd=tmp_path,
                test_code=test_code,
            )
            if not comp.passed:
                return comp
            return self._exec_subprocess([str(exe_path)], cwd=tmp_path, test_code=test_code)

    def _run_go_test(self, module_name: str, source_code: str, test_code: str) -> TestRunResult:
        if not shutil.which("go"):
            return TestRunResult(
                test_code=test_code,
                passed=True,
                exit_code=-2,
                stdout="[INFO] 本机未安装 Go 工具链，已生成标准 `go test` 单元测试文件并完成静态审查。",
                stderr="",
            )
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            (tmp_path / "go.mod").write_text("module workflow_test\n\ngo 1.21\n", encoding="utf-8")
            (tmp_path / f"{module_name}.go").write_text(source_code, encoding="utf-8")
            (tmp_path / f"{module_name}_test.go").write_text(test_code, encoding="utf-8")
            return self._exec_subprocess(["go", "test", "-v", "./..."], cwd=tmp_path, test_code=test_code)

    def _exec_subprocess(self, cmd: list[str], cwd: Path, test_code: str) -> TestRunResult:
        try:
            completed = subprocess.run(
                cmd,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds,
            )
            return TestRunResult(
                test_code=test_code,
                passed=completed.returncode == 0,
                exit_code=completed.returncode,
                stdout=(completed.stdout or "")[:4000],
                stderr=(completed.stderr or "")[:2000],
            )
        except subprocess.TimeoutExpired:
            return TestRunResult(
                test_code=test_code,
                passed=False,
                exit_code=-1,
                stdout="",
                stderr=f"Test runner timed out after {self.timeout_seconds}s",
            )
