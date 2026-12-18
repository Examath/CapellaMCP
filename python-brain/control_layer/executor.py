from typing import Dict, Any, List
from .rules import ExecutionPlan, ExecutionStrategy, TransactionStatus


class ExecutionResult:
    """Structured result returned from the Executor."""
    def __init__(self, status: TransactionStatus, message: str, failing_step: int = -1):
        self.status       = status
        self.message      = message
        self.failing_step = failing_step  # -1 means N/A

    def __str__(self):
        if self.status == TransactionStatus.FAILED:
            step_info = f" (at step {self.failing_step})" if self.failing_step >= 0 else ""
            return f"TRANSACTION FAILED{step_info}: {self.message}"
        return self.message


class Executor:
    """
    Hardened dispatch layer.
    Strictly routes ExecutionPlans to Py4J calls.
    Implements FAIL-FAST policy: if any step in a batch fails, execution
    stops immediately and the transaction is marked FAILED.
    """

    def __init__(self, hands_gateway):
        self.hands = hands_gateway

    @staticmethod
    def _extract_arg(args: Dict[str, Any], key: str) -> Any:
        """
        Type-safe argument extractor.
        - Boolean params (skip_refresh) default to False, not "".
        - All other params default to "" (safe for Java String).
        - Numbers and booleans in other params become text, since every Java entry
          method takes Strings (e.g. limit=50, include_exchanges=false).
          (2026-12-18, Claude Opus 5.5)
        """
        _BOOLEAN_KEYS = {"skip_refresh"}
        val = args.get(key)
        if val is None:
            return False if key in _BOOLEAN_KEYS else ""
        if key not in _BOOLEAN_KEYS:
            if isinstance(val, bool):
                return "true" if val else "false"
            if isinstance(val, (int, float)):
                return str(val)
        return val

    async def execute(self, plan: ExecutionPlan) -> str:
        if plan.type == ExecutionStrategy.ATOMIC:
            return self._execute_atomic(plan.selected_tool, plan.operations[0].get("args", {}))
        elif plan.type == ExecutionStrategy.BATCH:
            return self._execute_batch(plan.operations, plan.skip_refresh)
        elif plan.type == ExecutionStrategy.WORKFLOW:
            return self._execute_workflow(plan.selected_tool, plan.operations[0].get("args", {}))
        else:
            raise ValueError(f"CRITICAL: Unknown execution strategy '{plan.type}'")

    # ── ATOMIC ────────────────────────────────────────────────────────────────

    def _execute_atomic(self, tool: str, args: Dict[str, Any]) -> str:
        from .executor_mapper import TOOL_TO_JAVA_METHOD
        if tool not in TOOL_TO_JAVA_METHOD:
            raise ValueError(f"Executor Error: No Java mapping for tool '{tool}'.")
        java_method_name, arg_keys = TOOL_TO_JAVA_METHOD[tool]
        method   = getattr(self.hands, java_method_name)
        pos_args = [self._extract_arg(args, k) for k in arg_keys]
        
        raw_result = str(method(*pos_args))
        
        # Performance Instrumentation check
        if raw_result.startswith("{") and "\"result\":" in raw_result:
            import json
            try:
                data = json.loads(raw_result)
                inner_res = data.get("result", "")
                if inner_res.startswith("ERROR") or inner_res.startswith("FATAL"):
                    raise RuntimeError(inner_res)
                return raw_result # Success: return original JSON for tracker
            except json.JSONDecodeError:
                # L3 FIX: log malformed JSON so it is visible in stderr rather
                # than silently falling through to the plain-text path.
                import sys
                print(
                    f"[EXECUTOR] WARNING: atomic tool '{tool}' returned malformed JSON. "
                    f"Falling back to plain-text handling. Raw: {raw_result[:200]}",
                    file=sys.stderr,
                )
        
        # Fallback for plain text tools
        if raw_result.startswith("ERROR") or raw_result.startswith("FATAL"):
            raise RuntimeError(raw_result)
        return raw_result

    # ── BATCH (FAIL-FAST) ─────────────────────────────────────────────────────

    def _execute_batch(self, operations: List[Dict[str, Any]], skip_refresh: bool) -> str:
        from .executor_mapper import TOOL_TO_JAVA_METHOD
        method_names: List[str] = []
        method_args:  List[List] = []

        for i, op in enumerate(operations):
            tool_name = op.get("tool")
            tool_args = op.get("args", {})
            if tool_name not in TOOL_TO_JAVA_METHOD:
                raise ValueError(f"Executor Error: No Java mapping for batch tool '{tool_name}' at step {i}.")
            java_method, arg_keys = TOOL_TO_JAVA_METHOD[tool_name]
            method_names.append(java_method)
            method_args.append([self._extract_arg(tool_args, k) for k in arg_keys])

        # C3 FIX: Build properly-typed Java collections.
        #
        # Previous code called converter.convert() on already-converted inner lists,
        # producing a List<ArrayList> instead of List<List<String>>, which could
        # trigger a ClassCastException inside executeBatchCalls on the Java side.
        #
        # Correct approach: use a single ListConverter pass for each inner args list,
        # then collect the Java lists into a Python list and convert the outer list
        # once. Py4J converts each Python str -> java.lang.String automatically when
        # the inner list is converted, giving executeBatchCalls a proper
        # List<List<Object>> (erased to List<List<String>> at runtime).
        from py4j.java_collections import ListConverter
        gw_client = self.hands._gateway_client
        converter = ListConverter()

        java_method_names = converter.convert(method_names, gw_client)
        # Convert each per-step argument list independently, then wrap in a list
        # and convert that outer list exactly once.
        java_arg_lists = [
            converter.convert(args_list, gw_client) for args_list in method_args
        ]
        java_method_args = converter.convert(java_arg_lists, gw_client)

        raw_result = str(self.hands.executeBatchCalls(java_method_names, java_method_args, skip_refresh))

        # Failure check (JSON aware)
        if raw_result.startswith("["):
            import json
            try:
                batch_data = json.loads(raw_result)
                for i, step in enumerate(batch_data):
                    inner_res = step.get("result", "")
                    if inner_res.startswith("ERROR") or inner_res.startswith("FATAL"):
                        return (
                            f"TRANSACTION FAILED at step {i} ({method_names[i]}): "
                            f"Execution stopped. No further operations were applied.\n"
                            f"Detail: {inner_res}"
                        )
                return raw_result # Success: Return JSON list for tracker
            except json.JSONDecodeError:
                # L3 FIX: surface malformed batch JSON in stderr instead of silently
                # falling through to the legacy log-line parser.
                import sys
                print(
                    f"[EXECUTOR] WARNING: executeBatchCalls returned malformed JSON. "
                    f"Falling back to legacy log parser. Raw (first 300): {raw_result[:300]}",
                    file=sys.stderr,
                )

        # Fallback for old multi-line log format
        failing_step = self._detect_failure(raw_result, method_names)
        if failing_step >= 0:
            op_name = method_names[failing_step] if failing_step < len(method_names) else "unknown"
            return (
                f"TRANSACTION FAILED at step {failing_step} ({op_name}): "
                f"Execution stopped. No further operations were applied.\n"
                f"--- Batch Log ---\n{raw_result}"
            )
        return raw_result

    @staticmethod
    def _detect_failure(log: str, method_names: List[str]) -> int:
        """
        Scans the Java soft-transaction log for error markers.
        Returns the index of the first failing step, or -1 if all passed.
        """
        for line in log.splitlines():
            stripped = line.strip()
            if stripped.startswith("[ERROR]"):
                # Try to infer step index from log position
                for i, name in enumerate(method_names):
                    if name in stripped:
                        return i
                return 0  # Unknown step, but still a failure
        return -1

    # ── WORKFLOW ──────────────────────────────────────────────────────────────

    def _execute_workflow(self, tool: str, args: Dict[str, Any]) -> str:
        if tool == "setup_sa_layer":
            result = str(self.hands.setupSaLayer(
                args.get("actors", ""),
                args.get("functions", ""),
                args.get("exchanges", "")
            ))
            if result.startswith("ERROR"):
                return f"TRANSACTION FAILED: Workflow '{tool}' returned: {result}"
            return result
        return f"EXECUTION ERROR: Workflow '{tool}' handler not implemented."
