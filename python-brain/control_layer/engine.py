import sys
import copy
from typing import Dict, Any, List, Optional, Set
from .analyzer import Analyzer
from .planner import Planner
from .validator import Validator, ValidationError
from .executor import Executor
from .rules import ExecutionPlan


class ControlLayerEngine:
    """
    Hardened orchestrator for the Capella MCP Control Layer.

    EXECUTION POLICY
    ────────────────
    1. Direct execute_batch call
       → full validated BATCH pipeline → 1 Py4J TCP call

    2. begin_batch / atomic ops / end_batch    ← manual accumulation
       → ops are buffered and executed atomically on end_batch → 1 Py4J TCP call

    3. Single atomic call (SA / LA / PA tools)
       → Approach C: Hybrid Fail-Fast + Next-Step Hints
         a) PREREQUISITE GUARD: if out-of-order, rejected with clear error + what to call instead
         b) NEXT-STEP HINT: every SUCCESS response tells the LLM exactly what to call next
         c) Session state resets on create_project / open_session

    Failure policy
    ──────────────
    Any failure at any stage immediately stops execution.
    The agent receives: TRANSACTION FAILED [step N]: <reason>
    """

    def __init__(self, hands_gateway):
        self.analyzer  = Analyzer()
        self.planner   = Planner()
        self.validator = Validator()
        self.executor  = Executor(hands_gateway)

        # ── Manual accumulation state (begin_batch / end_batch) ──────────────
        self._accumulating: bool = False
        self._op_buffer: List[Dict[str, Any]] = []
        self._skip_refresh_on_flush: bool = False

        # ── Approach C: Session State Tracker ────────────────────────────────
        # Tracks what elements have been created/allocated in this session.
        # Resets on create_project or open_session.
        self._session: Dict[str, Set[str]] = self._empty_session()

    # Read-only tools never count towards the 3-failure lockout: their errors
    # (not found, ambiguous name) are answers, not a runaway loop.
    _NO_LOCKOUT_TOOLS = frozenset({"find_elements", "get_element", "get_model_elements",
                                   "get_model_info", "list_sessions", "validate_model", "ping",
                                   "list_diagrams", "read_diagram", "read_capability", "read_mission",
                                   "read_requirements", "read_state_machine", "read_scenario"})

    # ── SESSION STATE HELPERS ─────────────────────────────────────────────────

    def _empty_session(self) -> Dict[str, Set[str]]:
        return {
            # ── SA ──────────────────────────────────────────────────────────
            "created_system_functions":      set(),
            "created_system_actors":         set(),
            "allocated_system_functions":    set(),
            "sa_work_started":               False,
            "sa_exchanges_created":          False,
            # ── LA ──────────────────────────────────────────────────────────
            "la_work_started":               False,   # True once SA→LA transition done
            "created_logical_components":    set(),
            "la_components_with_allocations": set(),
            "la_exchanges_created":          False,
            # ── PA ──────────────────────────────────────────────────────────
            "pa_work_started":               False,
            "pa_actors_transitioned":        False,
            "pa_links_created":              False,
            "la_to_pa_done":                 False,   # True once LA→PA transition done
            "created_node_pcs":              set(),
            "created_behaviour_pcs":         set(),
            "deployed_behaviour_pcs":        set(),
            "created_physical_functions":    set(),   # tracks PA functions to prevent duplicates
            "allocated_logical_functions":   set(),   # tracks LA function ownership
            "allocated_physical_functions":  set(),   # tracks PA function ownership
            "created_realizations":          set(),   # tracks Node -> LC realizations
            # ── Safety counters (Medium Priority) ───────────────────────────
            "tool_call_counts":              {},      # {tool_name: int} call frequency tracker
            "consecutive_failures":          {},      # {tool_name: int} retry budget tracker
        }

    def _reset_session(self):
        import time as _t
        self._session = self._empty_session()
        self._session["reset_at"] = _t.strftime("%H:%M:%S")
        print("[CONTROL LAYER] 🔄 Session state reset.", file=sys.stderr)

    def _track_call(self, tool_name: str, success: bool):
        """Medium Priority: Track call frequency and failure streaks for budget enforcement."""
        counts = self._session["tool_call_counts"]
        counts[tool_name] = counts.get(tool_name, 0) + 1

        failures = self._session["consecutive_failures"]
        if tool_name in self._NO_LOCKOUT_TOOLS:
            return
        if success:
            failures[tool_name] = 0   # reset streak on success
        else:
            failures[tool_name] = failures.get(tool_name, 0) + 1

    def _update_session(self, tool_name: str, arguments: dict, result: str):
        """Update session tracking after a SUCCESSFUL atomic tool execution."""
        failed = "ERROR" in result or "FAILED" in result or "PREREQUISITE NOT MET" in result
        self._track_call(tool_name, success=not failed)
        if failed:
            return  # Don't track failed operations as completed
        name = arguments.get("name", "")
        # ── SA tracking ───────────────────────────────────────────────────────
        if tool_name in ("create_system_actor", "create_system_function",
                         "allocate_system_function", "setup_sa_layer"):
            self._session["sa_work_started"] = True
        # M1 FIX: create_functional_exchange is CROSS_LAYER — only mark as SA exchange
        # when we are still in the SA phase (LA work has NOT started yet).
        if tool_name == "create_functional_exchange":
            if not self._session["la_work_started"]:
                self._session["sa_exchanges_created"] = True
        if tool_name == "create_system_function"  and name: self._session["created_system_functions"].add(name)
        if tool_name == "create_system_actor"     and name: self._session["created_system_actors"].add(name)
        if tool_name == "allocate_system_function":
            fn = arguments.get("function_name", "")
            if fn: self._session["allocated_system_functions"].add(fn)
        # M2 FIX: setup_sa_layer bulk-creates actors and functions; parse the CSV
        # arguments so duplicate guards and unallocated checks work correctly.
        if tool_name == "setup_sa_layer":
            actors_csv = arguments.get("actors", "")
            functions_csv = arguments.get("functions", "")
            if actors_csv:
                for actor_name in (a.strip() for a in actors_csv.split(",") if a.strip()):
                    self._session["created_system_actors"].add(actor_name)
            if functions_csv:
                # functions format is 'FnName:ActorName' — split on ':' to get name
                for entry in (f.strip() for f in functions_csv.split(",") if f.strip()):
                    fn_name = entry.split(":")[0].strip()
                    if fn_name:
                        self._session["created_system_functions"].add(fn_name)
                        self._session["allocated_system_functions"].add(fn_name)
        # ── LA tracking ───────────────────────────────────────────────────────
        if tool_name == "transition_entire_layer":
            direction = arguments.get("direction", "")
            if "SA_TO_LA" in direction or "sa_to_la" in direction.lower():
                # SA→LA: unlock LA layer
                self._session["la_work_started"] = True
            if "LA_TO_PA" in direction or "la_to_pa" in direction.lower():
                # LA→PA: all Logical Components automatically become Behaviour PCs.
                # CRITICAL: Physical Functions are also automatically created from Logical
                # Functions during this transition. Register them as already existing so
                # the AI cannot re-create them with create_physical_function.
                self._session["la_to_pa_done"] = True
                self._session["created_behaviour_pcs"].update(
                    self._session["created_logical_components"]
                )
                # Logical functions that were allocated also become PA functions.
                # Track them to block duplicate creation attempts.
                self._session["created_physical_functions"].update(
                    self._session["allocated_system_functions"]
                )
        if tool_name in ("create_physical_function", "create_and_allocate_physical_function"):
            fn = arguments.get("function_name") or arguments.get("name", "")
            if fn: self._session["created_physical_functions"].add(fn)
        if tool_name == "create_logical_component" and name: self._session["created_logical_components"].add(name)
        if tool_name == "create_component_exchange" and str(arguments.get("layer", "")).upper() not in ("SA", "PA"):
            self._session["la_exchanges_created"] = True
        if tool_name == "allocate_logical_function":
            comp = arguments.get("component_name", "")
            fn = arguments.get("function_name", "")
            if comp: self._session["la_components_with_allocations"].add(comp)
            if fn: self._session["allocated_logical_functions"].add(fn)

        # ── PA tracking ───────────────────────────────────────────────────────
        if tool_name in ("create_node_pc", "create_behaviour_node_pc",
                         "deploy_behavior_pc", "create_pa_hardware_module",
                         "create_physical_link"):
            self._session["pa_work_started"] = True
        if tool_name == "transition_logical_actor_to_physical":
            self._session["pa_actors_transitioned"] = True
        if tool_name == "create_physical_link":
            self._session["pa_links_created"] = True
        if tool_name == "create_node_pc"           and name: self._session["created_node_pcs"].add(name)
        if tool_name == "create_behaviour_node_pc" and name: self._session["created_behaviour_pcs"].add(name)
        if tool_name == "deploy_behavior_pc":
            bp = arguments.get("behavior_pc_name", "")
            if bp: self._session["deployed_behaviour_pcs"].add(bp)
        if tool_name in ("allocate_physical_function", "create_and_allocate_physical_function"):
            fn = arguments.get("function_name", "")
            if fn: self._session["allocated_physical_functions"].add(fn)
        if tool_name == "realize_logical_component":
            pc = arguments.get("physical_component_name", "")
            lc = arguments.get("logical_component_name", "")
            if pc and lc: self._session["created_realizations"].add(f"{pc}->{lc}")

    # ── BATCH VALIDATION HELPERS ─────────────────────────────────────────────

    def _preflight_batch(self, operations: list) -> Optional[str]:
        """
        Run prerequisite checks sequentially over a batch of operations.
        Uses a deep copy of session state to simulate each op succeeding,
        so that later ops can reference elements created by earlier ops.
        Returns an error string if any op fails validation, else None.
        """
        saved_session = copy.deepcopy(self._session)
        try:
            for i, op in enumerate(operations):
                tool = op.get("tool", "")
                args = op.get("args", {})
                error = self._check_prerequisites(tool, args)
                if error:
                    return f"BATCH REJECTED at step {i + 1} ('{tool}'): {error}"
                # Simulate this op succeeding so subsequent checks see its effects
                self._update_session(tool, args, "SUCCESS")
        finally:
            self._session = saved_session  # Always restore real state
        return None

    def _update_session_from_batch(self, result: str, operations: list):
        """
        Update session state after a batch execution completes.

        If the batch fully succeeded, all ops are tracked.
        If it failed at step N (fail-fast), ops 0..N-1 are tracked
        (they already committed in Java before the failure stopped execution).
        """
        if not operations:
            return

        # Determine how many ops succeeded
        if result.startswith("TRANSACTION FAILED"):
            import re
            # C2 FIX: Anchor to 'at step N' so we don't accidentally pick up
            # a step number embedded inside an error detail string.
            match = re.search(r'at step (\d+)', result)
            if match:
                succeeded_count = int(match.group(1))
            else:
                succeeded_count = 0  # Unknown failure point → track nothing
        elif result.startswith("BATCH REJECTED") or result.startswith("EMPTY_BATCH_COMPLETED"):
            return  # Nothing was executed
        else:
            succeeded_count = len(operations)

        for i in range(min(succeeded_count, len(operations))):
            op = operations[i]
            self._update_session(op.get("tool", ""), op.get("args", {}), "SUCCESS")

    # ── APPROACH C: PREREQUISITE GUARD ────────────────────────────────────────

    def _check_prerequisites(self, tool_name: str, arguments: dict) -> Optional[str]:
        """
        Returns an error string if prerequisites are not met, else None.
        Only applied to atomic calls (not batches).

        Priority order inside each guard:
          1. Cross-layer integrity (are you in the right layer?)
          2. Duplicate name detection
          3. Specific name existence
          4. Retry budget (has this tool failed too many times?)
          5. Layer-specific ordering rules
        """
        s = self._session
        name = arguments.get("name", "")

        # ══ MEDIUM PRIORITY: Retry budget (3 consecutive failures = ABORT) ══════
        failures = s["consecutive_failures"].get(tool_name, 0)
        if failures >= 3:
            return (
                f"ABORT: '{tool_name}' has failed {failures} times in a row. "
                f"Stop calling this tool. Re-evaluate your plan, check argument names, "
                f"and ensure all prerequisites are satisfied before trying again. "
                f"(Cleared by open_session or create_project; tracker last reset at "
                f"{s.get('reset_at', 'server start')}.)"
            )

        # ══ MEDIUM PRIORITY: Tool call limits (prevent infinite loops) ══════════
        MAX_CALLS = {
            "create_node_pc": 100,
            "create_behaviour_node_pc": 100,
            "create_physical_link": 100,
            "create_logical_component": 100,
            "create_system_function": 100,
            "deploy_behavior_pc": 100,
        }
        if tool_name in MAX_CALLS:
            call_count = s["tool_call_counts"].get(tool_name, 0)
            limit = MAX_CALLS[tool_name]
            if call_count >= limit:
                return (
                    f"ABORT: '{tool_name}' has been called {call_count} times, "
                    f"which exceeds the safety limit of {limit}. "
                    f"This likely indicates a planning loop. Stop and re-evaluate your architecture."
                )

        # ══ SA LAYER ════════════════════════════════════════════════════════════

        # High Priority: Duplicate SA names
        if tool_name == "create_system_function" and name and name in s["created_system_functions"]:
            return (
                f"PREREQUISITE NOT MET: System function '{name}' already exists in this session. "
                f"Use a unique name to avoid model corruption."
            )
        if tool_name == "create_system_actor" and name and name in s["created_system_actors"]:
            return (
                f"PREREQUISITE NOT MET: System actor '{name}' already exists in this session. "
                f"Use a unique name to avoid model corruption."
            )

        if tool_name == "allocate_system_function":
            fn = arguments.get("function_name", "")
            if fn and s["created_system_functions"] and fn not in s["created_system_functions"]:
                return (
                    f"PREREQUISITE NOT MET: System function '{fn}' was not created in this session. "
                    f"Call create_system_function(name='{fn}') before allocating it."
                )

        if tool_name == "create_sab_diagram":
            if not s["sa_work_started"]:
                return (
                    "PREREQUISITE NOT MET: No System Analysis elements created yet. "
                    "Create system actors, system functions, allocate them, and create "
                    "functional exchanges BEFORE creating the SAB diagram."
                )
            if not s["sa_exchanges_created"]:
                return (
                    "PREREQUISITE NOT MET: No functional exchanges created yet. "
                    "Call create_functional_exchange to define interactions between system functions "
                    "BEFORE creating the SAB diagram."
                )
            unallocated = s["created_system_functions"] - s["allocated_system_functions"]
            if unallocated:
                names_str = "', '".join(sorted(unallocated))
                return (
                    f"PREREQUISITE NOT MET: The following system functions were created but not yet allocated: "
                    f"['{names_str}']. Call allocate_system_function for each before creating the SAB diagram."
                )

        # ══ LA LAYER ════════════════════════════════════════════════════════════

        # Cross-layer integrity: must complete SA→LA transition before doing LA work.
        # NOTE: create_functional_exchange is intentionally excluded here — it is a
        # CROSS_LAYER tool valid in both SA phase (System Functions) and LA phase
        # (Logical Functions). Blocking it here would prevent SA-phase exchanges from
        # being created, which would cascade into create_sab_diagram being rejected.
        # The M1 fix in _update_session already handles phase-correct tracking.
        # SA-level component exchanges (layer="SA") are allowed before the transition.
        sa_exchange = (tool_name == "create_component_exchange"
                       and str(arguments.get("layer", "")).upper() == "SA")
        if tool_name in ("create_logical_component", "allocate_logical_function",
                         "create_component_exchange") and not sa_exchange:
            if not s["la_work_started"] and s["sa_work_started"]:
                return (
                    f"PREREQUISITE NOT MET: SA→LA transition has not been done yet. "
                    f"Call transition_entire_layer(direction='SA_TO_LA') BEFORE creating "
                    f"logical components or allocating logical functions."
                )

        # High Priority: Duplicate LA names
        if tool_name == "create_logical_component" and name and name in s["created_logical_components"]:
            return (
                f"PREREQUISITE NOT MET: Logical component '{name}' already exists in this session. "
                f"Use a unique name to avoid model corruption."
            )

        if tool_name == "allocate_logical_function":
            comp = arguments.get("component_name", "")
            fn = arguments.get("function_name", "")
            if fn and fn in s["allocated_logical_functions"]:
                return (
                    f"PREREQUISITE NOT MET: Logical function '{fn}' is already allocated to a component. "
                    f"Arcadia rules forbid double-allocation. If you need to move it, "
                    f"the existing allocation must be removed first."
                )
            if comp and s["created_logical_components"] and comp not in s["created_logical_components"]:
                return (
                    f"PREREQUISITE NOT MET: Logical component '{comp}' was not created in this session. "
                    f"Call create_logical_component(name='{comp}') before allocating functions to it."
                )

        if tool_name == "create_lab_diagram":
            if not s["la_exchanges_created"]:
                return (
                    "PREREQUISITE NOT MET: No component exchanges created yet. "
                    "Call create_component_exchange to define interactions between logical components "
                    "BEFORE creating the LAB diagram."
                )

        # ══ PA LAYER ════════════════════════════════════════════════════════════

        # Cross-layer integrity: LA layer must be complete before starting PA
        if tool_name == "transition_logical_actor_to_physical":
            if not s["la_exchanges_created"] and s["la_work_started"]:
                return (
                    "PREREQUISITE NOT MET: LA layer is incomplete. "
                    "You must create component exchanges with create_component_exchange "
                    "and create a LAB diagram with create_lab_diagram "
                    "BEFORE transitioning actors to Physical Architecture."
                )

        # Cross-layer integrity: LA_TO_PA transition requires complete LA work
        if tool_name == "transition_entire_layer":
            direction = arguments.get("direction", "")
            if ("LA_TO_PA" in direction or "la_to_pa" in direction.lower()):
                if not s["la_exchanges_created"] and s["la_work_started"]:
                    return (
                        "PREREQUISITE NOT MET: LA layer is incomplete. "
                        "Create component exchanges with create_component_exchange "
                        "and a LAB diagram with create_lab_diagram "
                        "BEFORE transitioning to Physical Architecture."
                    )

        # High Priority: Duplicate Node PC names
        if tool_name == "create_node_pc":
            # Must transition actors FIRST before creating hardware nodes
            if not s["pa_actors_transitioned"]:
                return (
                    "PREREQUISITE NOT MET: Logical actors have not been transitioned to Physical yet. "
                    "Call transition_logical_actor_to_physical for each logical actor "
                    "BEFORE creating Node PCs. This ensures actors appear in the PAB diagram."
                )
            # Duplicate name guard
            if name and name in s["created_node_pcs"]:
                return (
                    f"PREREQUISITE NOT MET: Node PC '{name}' already exists in this session. "
                    f"Use a unique name to avoid model corruption in Capella."
                )

        if tool_name == "create_behaviour_node_pc":
            # High Priority: Duplicate Behaviour PC names
            if name and name in s["created_behaviour_pcs"]:
                return (
                    f"PREREQUISITE NOT MET: Behaviour PC '{name}' already exists in this session. "
                    f"Use a unique name to avoid model corruption in Capella."
                )
            # Existing: parent must exist
            parent = arguments.get("parent_node_name", "")
            if parent and s["created_node_pcs"] and parent not in s["created_node_pcs"]:
                return (
                    f"PREREQUISITE NOT MET: Parent Node PC '{parent}' was not created in this session. "
                    f"Call create_node_pc(name='{parent}') before adding a Behaviour PC inside it."
                )

        if tool_name == "deploy_behavior_pc":
            bp = arguments.get("behavior_pc_name", "")
            np = arguments.get("node_pc_name", "")
            # Check double deployment FIRST (matches GitHub priority order)
            if bp and bp in s["deployed_behaviour_pcs"]:
                return (
                    f"PREREQUISITE NOT MET: Behaviour PC '{bp}' was already deployed in this session. "
                    f"Each Behaviour PC must be deployed exactly once. "
                    f"Create a separate Behaviour PC instance if you need it on multiple nodes."
                )
            # Then check if the specific name was created
            if bp and s["created_behaviour_pcs"] and bp not in s["created_behaviour_pcs"]:
                return (
                    f"PREREQUISITE NOT MET: Behaviour PC '{bp}' was not created in this session. "
                    f"Transition your Logical Components first with transition_entire_layer(direction='LA_TO_PA'), "
                    f"then call create_behaviour_node_pc(name='{bp}') if it is a new component."
                )
            if np and s["created_node_pcs"] and np not in s["created_node_pcs"]:
                return (
                    f"PREREQUISITE NOT MET: Node PC '{np}' was not created in this session. "
                    f"Call create_node_pc(name='{np}') before deploying onto it."
                )

        # High Priority: create_physical_link blocked if any software is undeployed
        if tool_name == "create_physical_link":
            undeployed = s["created_behaviour_pcs"] - s["deployed_behaviour_pcs"]
            if undeployed:
                names_str = "', '".join(sorted(undeployed))
                return (
                    f"PREREQUISITE NOT MET: Cannot create physical links yet. "
                    f"You must deploy ALL software components onto hardware nodes first. "
                    f"The following Behaviour PCs are not deployed: ['{names_str}']. "
                    f"Call deploy_behavior_pc for each BEFORE creating physical links."
                )

        if tool_name in ("create_physical_function", "create_and_allocate_physical_function"):
            fn = arguments.get("function_name") or arguments.get("name", "")
            if fn and fn in s["created_physical_functions"]:
                return (
                    f"PREREQUISITE NOT MET: Physical function '{fn}' already exists — "
                    f"it was {'created by the LA→PA transition' if s['la_to_pa_done'] else 'already created in this session'}. "
                    f"Do NOT re-create it. Use allocate_physical_function(function_name='{fn}', component_name='<BehaviourPC>') "
                    f"to assign it to a Behaviour PC instead."
                )

        if tool_name == "create_physical_component":
            if s["pa_work_started"] or s["pa_actors_transitioned"]:
                return (
                    "PREREQUISITE NOT MET: Do NOT use create_physical_component for hardware nodes. "
                    "Use create_node_pc for hardware infrastructure (ECUs, servers, boards) "
                    "and create_behaviour_node_pc for software inside a node. "
                    "Using create_physical_component here causes duplicate port name conflicts in Capella."
                )

        if tool_name == "realize_logical_component":
            pc = arguments.get("physical_component_name", "")
            lc = arguments.get("logical_component_name", "")
            if f"{pc}->{lc}" in s["created_realizations"]:
                return f"PREREQUISITE NOT MET: Realization '{pc} -> {lc}' already exists."
            if pc and s["created_node_pcs"] and s["created_behaviour_pcs"] and pc not in s["created_node_pcs"] and pc not in s["created_behaviour_pcs"]:
                return f"PREREQUISITE NOT MET: Physical component '{pc}' was not created in this session."
            if lc and s["created_logical_components"] and lc not in s["created_logical_components"]:
                return f"PREREQUISITE NOT MET: Logical component '{lc}' was not created in this session."

        if tool_name == "create_pab_diagram":
            if not s["pa_work_started"]:
                return (
                    "PREREQUISITE NOT MET: No Physical Architecture elements created yet. "
                    "Create Node PCs, deploy Behaviour PCs onto them, and create physical links "
                    "BEFORE creating the PAB diagram."
                )
            # Check deployment FIRST (higher priority than links)
            undeployed = s["created_behaviour_pcs"] - s["deployed_behaviour_pcs"]
            if undeployed:
                names_str = "', '".join(sorted(undeployed))
                return (
                    f"PREREQUISITE NOT MET: The following Behaviour PCs were created but not deployed: "
                    f"['{names_str}']. "
                    f"Call deploy_behavior_pc for each BEFORE creating the PAB diagram."
                )
            # Then check links
            if not s["pa_links_created"]:
                return (
                    "PREREQUISITE NOT MET: No physical links created yet. "
                    "Call create_physical_link to connect your Node PCs "
                    "BEFORE creating the PAB diagram."
                )

        return None  # All prerequisites satisfied

    # ── APPROACH C: NEXT STEP HINTS ───────────────────────────────────────────

    def _next_step_hint(self, tool_name: str, arguments: dict) -> str:
        """
        Returns a ⟶ NEXT STEP hint appended to SUCCESS responses.
        Tells the LLM exactly what to call next in the ARCADIA pipeline.
        """
        name = arguments.get("name", "")

        # ── SA LAYER ──────────────────────────────────────────────────────────
        if tool_name == "setup_sa_layer":
            return (
                "\n\u27b6 NEXT: SA actors and functions are set up. "
                "Now create functional exchanges between system functions with create_functional_exchange "
                "for each interaction, then call create_sab_diagram when all exchanges are done."
            )

        if tool_name == "create_system_actor":
            return (f"\n⟶ NEXT: Create all system functions with create_system_function, "
                    f"then allocate each with allocate_system_function.")

        if tool_name == "create_system_function":
            comp = "System"  # default SA target
            return (f"\n⟶ NEXT REQUIRED: allocate_system_function("
                    f"function_name='{name}', component_name='{comp}')")

        if tool_name == "allocate_system_function":
            unallocated = self._session["created_system_functions"] - self._session["allocated_system_functions"]
            if unallocated:
                remaining = "', '".join(sorted(unallocated))
                return (f"\n\u27b6 NEXT REQUIRED: Allocate remaining functions: ['{remaining}']. "
                        f"Call allocate_system_function for each.")
            return ("\n\u27b6 NEXT: All functions allocated. "
                    "Now create functional exchanges between system functions with create_functional_exchange, "
                    "then call create_sab_diagram when all exchanges are done.")

        if tool_name == "create_functional_exchange":
            return ("\n\u27b6 NEXT: Create more functional exchanges if needed, "
                    "then call create_sab_diagram when all interactions are complete.")

        if tool_name == "create_sab_diagram":
            return "\n⟶ NEXT: SA layer complete. Start LA layer with transition_entire_layer(direction='SA_TO_LA')."

        # ── LA LAYER ──────────────────────────────────────────────────────────
        if tool_name == "transition_entire_layer":
            direction = arguments.get("direction", "")
            if "SA_TO_LA" in direction or "sa_to_la" in direction.lower():
                return ("\n⟶ NEXT: Create logical components with create_logical_component, "
                        "then allocate functions to each with allocate_logical_function.")
            if "LA_TO_PA" in direction or "la_to_pa" in direction.lower():
                return (
                    "\n⟶ NEXT: Transition logical actors with transition_logical_actor_to_physical, "
                    "then create Node PCs with create_node_pc.\n"
                    "⚠️  CRITICAL — PA Functions: The LA→PA transition already created Physical Functions "
                    "from ALL your Logical Functions. Do NOT call create_physical_function or "
                    "create_and_allocate_physical_function for functions that existed in the LA layer. "
                    "Doing so will create DUPLICATE functions and cause Capella validation errors. "
                    "Instead, use allocate_physical_function(function_name='<name>', component_name='<BehaviourPC>') "
                    "to assign the already-existing PA functions to your Behaviour PCs."
                )

        if tool_name == "create_logical_component":
            return (f"\n⟶ NEXT REQUIRED: allocate_logical_function("
                    f"function_name='<logical_function_name>', component_name='{name}')")

        if tool_name == "allocate_logical_function":
            # Show which components still have zero allocations (correct namespace: both are component names)
            unallocated_comps = self._session["created_logical_components"] - self._session["la_components_with_allocations"]
            if unallocated_comps:
                remaining = "', '".join(sorted(unallocated_comps))
                return (f"\n\u27b6 NEXT: These components still have no allocations: ['{remaining}']. "
                        f"Call allocate_logical_function for each.")
            return ("\n\u27b6 NEXT: All components have allocations. "
                    "Now create component exchanges with create_component_exchange, "
                    "then call create_lab_diagram when all exchanges are done.")

        if tool_name == "create_component_exchange":
            return ("\n\u27b6 NEXT: Create more component exchanges if needed, "
                    "then call create_lab_diagram when all component interactions are complete.")

        if tool_name == "create_lab_diagram":
            return "\n⟶ NEXT: LA layer complete. Start PA layer with transition_entire_layer(direction='LA_TO_PA')."

        # ── PA LAYER ──────────────────────────────────────────────────────────
        if tool_name == "transition_logical_actor_to_physical":
            return ("\n⟶ NEXT: Create hardware nodes with create_node_pc, "
                    "then add software components with create_behaviour_node_pc.")

        if tool_name == "create_node_pc":
            # M3 FIX: After LA→PA transition, Logical Components are already Behaviour PCs.
            # The correct next step is deploy_behavior_pc, NOT create_behaviour_node_pc.
            if self._session["created_behaviour_pcs"]:
                undeployed = self._session["created_behaviour_pcs"] - self._session["deployed_behaviour_pcs"]
                if undeployed:
                    remaining = "', '".join(sorted(undeployed))
                    return (
                        f"\n⟶ NEXT REQUIRED: deploy_behavior_pc — your transitioned Behaviour PCs "
                        f"['{remaining}'] need to be deployed onto Node PCs. "
                        f"Do NOT call create_behaviour_node_pc for these (they already exist)."
                    )
            return (f"\n⟶ NEXT REQUIRED: create_behaviour_node_pc("
                    f"diagram_name='<pab_diagram>', parent_node_name='{name}', name='<behaviour_name>')")

        if tool_name == "create_behaviour_node_pc":
            parent = arguments.get("parent_node_name", "<node_pc_name>")
            return (f"\n⟶ NEXT REQUIRED: deploy_behavior_pc("
                    f"behavior_pc_name='{name}', node_pc_name='{parent}')")

        if tool_name == "deploy_behavior_pc":
            undeployed = self._session["created_behaviour_pcs"] - self._session["deployed_behaviour_pcs"]
            if undeployed:
                remaining = "', '".join(sorted(undeployed))
                return f"\n⟶ NEXT: Deploy remaining Behaviour PCs: ['{remaining}']."
            return "\n⟶ NEXT: All deployed. Create links with create_physical_link, then create_pab_diagram."

        if tool_name == "create_physical_link":
            return ("\n⟶ NEXT: Create more physical links if needed, "
                    "then call create_pab_diagram when all hardware connections are complete.")

        if tool_name == "create_pab_diagram":
            return ("\n⟶ NEXT: PA layer complete. Call refresh_diagram to finalize the PAB view "
                    "and make all deployed components visible.")

        if tool_name == "refresh_diagram":
            return "\n⟶ NEXT: Architecture is complete. All three ARCADIA layers (SA → LA → PA) are done."

        return ""  # No hint for general/cross-layer tools

    # ── PUBLIC ENTRY POINT ────────────────────────────────────────────────────

    async def execute_request(self, tool_name: str, arguments: dict) -> str:
        """
        Central entry point. Returns a plain string consumed by mcp_server.py.
        """

        # ── BATCH LIFECYCLE INTERCEPTION ──────────────────────────────────────
        if tool_name == "begin_batch":
            return self._begin_accumulation()

        if tool_name == "end_batch":
            skip = arguments.get("skip_refresh", False)
            return await self._flush_accumulation(skip_refresh=skip)

        if tool_name == "force_end_batch":
            return self._force_clear_accumulation()

        # ── SESSION RESET (create_project / open_session) ─────────────────────
        # C1 FIX: If we are in accumulation mode when a session-reset tool arrives,
        # force-clear the buffer first. Buffered ops against the old model must NOT
        # survive an open_session / create_project call.
        if tool_name in ("create_project", "open_session"):
            if self._accumulating:
                discarded = len(self._op_buffer)
                self._accumulating = False
                self._op_buffer.clear()
                print(
                    f"[CONTROL LAYER] ⚠️  '{tool_name}' received while accumulating — "
                    f"discarded {discarded} buffered op(s) to avoid cross-session contamination.",
                    file=sys.stderr,
                )
            self._reset_session()

        # ── ACCUMULATION MODE ─────────────────────────────────────────────────
        if self._accumulating:
            self._op_buffer.append({"tool": tool_name, "args": arguments})
            print(f"[CONTROL LAYER] 📦 Buffered ({len(self._op_buffer)}): '{tool_name}'", file=sys.stderr)
            return (f"BUFFERED [step {len(self._op_buffer)}]: "
                    f"'{tool_name}' queued. Call end_batch to execute all buffered ops.")

        # ── BATCH PRE-FLIGHT (direct execute_batch) ──────────────────────────
        if tool_name == "execute_batch":
            batch_error = self._preflight_batch(arguments.get("commands", []))
            if batch_error:
                return batch_error

        # ── APPROACH C: PREREQUISITE GUARD (atomic calls only) ────────────────
        prereq_error = self._check_prerequisites(tool_name, arguments)
        if prereq_error:
            print(f"[CONTROL LAYER] 🚫 Prerequisite guard blocked: '{tool_name}'", file=sys.stderr)
            # Count guard failures toward the retry budget (ABORT after 3 consecutive failures)
            # Skip ABORT-type messages themselves to avoid cascading
            if not prereq_error.startswith("ABORT"):
                self._track_call(tool_name, success=False)
            return prereq_error

        # ── NORMAL PIPELINE ───────────────────────────────────────────────────
        result = await self._run_pipeline(tool_name, arguments)

        # ── APPROACH C: UPDATE SESSION STATE + APPEND NEXT-STEP HINT ─────────
        self._update_session(tool_name, arguments, result)

        # For execute_batch: track each sub-operation in session state
        if tool_name == "execute_batch":
            self._update_session_from_batch(result, arguments.get("commands", []))

        # Never append hints to error results — it's misleading
        if (result.startswith("TRANSACTION FAILED") or result.startswith("EXECUTION ERROR")
                or result.startswith("PLANNING ERROR") or result.startswith("SYSTEM ERROR")
                or result.startswith("PREREQUISITE NOT MET")):
            return result

        hint = self._next_step_hint(tool_name, arguments)
        if not hint:
            return result

        # Safely inject hint into JSON results (Scenario A/B in mcp_server.py)
        if result.startswith("{") and "\"result\":" in result:
            import json
            try:
                data = json.loads(result)
                if isinstance(data, dict) and "result" in data:
                    data["result"] = str(data["result"]) + hint
                    return json.dumps(data)
            except:
                pass
        
        if result.startswith("["):
            import json
            try:
                data = json.loads(result)
                if isinstance(data, list) and len(data) > 0:
                    last = data[-1]
                    if isinstance(last, dict) and "result" in last:
                        last["result"] = str(last["result"]) + hint
                        return json.dumps(data)
            except:
                pass

        return result + hint


    # ── ACCUMULATION HELPERS ──────────────────────────────────────────────────

    def _begin_accumulation(self) -> str:
        if self._accumulating:
            return ("WARNING: Already in accumulation mode. "
                    "Call end_batch or force_end_batch before starting a new batch.")
        self._accumulating = True
        self._op_buffer = []
        print("[CONTROL LAYER] 📦 Accumulation mode STARTED — "
              "ops will be buffered and executed atomically on end_batch.", file=sys.stderr)
        return ("BATCH_STARTED: Accumulation mode active. "
                "All subsequent tool calls will be buffered until end_batch is called. "
                "They will then be sent as a single optimised execute_batch transaction.")

    async def _flush_accumulation(self, skip_refresh: bool = False) -> str:
        if not self._accumulating:
            return "WARNING: end_batch called but no batch was started. Nothing to flush."

        ops = self._op_buffer.copy()
        self._accumulating = False
        self._op_buffer.clear()

        if not ops:
            # Use a prefix that cannot be confused with Java output.
            return "EMPTY_BATCH_COMPLETED: Batch ended but no operations were buffered."

        # ── PRE-FLIGHT: prerequisite validation ───────────────────────────
        batch_error = self._preflight_batch(ops)
        if batch_error:
            return batch_error

        print(f"[CONTROL LAYER] 🚀 Flushing {len(ops)} buffered ops "
              f"as a single validated execute_batch call (skip_refresh={skip_refresh})", file=sys.stderr)

        result = await self._run_pipeline(
            "execute_batch",
            {"commands": ops, "skip_refresh": skip_refresh}
        )

        # ── POST-EXECUTION: track sub-operations in session state ─────────
        self._update_session_from_batch(result, ops)

        return result

    def _force_clear_accumulation(self) -> str:
        """
        Emergency recovery. Discards buffered ops and resets state.
        Also calls Java forceEndBatch() in case Java is stuck in batch mode.
        """
        discarded = len(self._op_buffer)
        self._accumulating = False
        self._op_buffer.clear()
        print("[CONTROL LAYER] ⚠️  force_end_batch: accumulation state cleared.", file=sys.stderr)
        try:
            result = str(self.executor.hands.forceEndBatch())
            return (f"FORCE_BATCH_CLEARED: {discarded} buffered op(s) discarded (not executed). "
                    f"Java batch state reset: {result}")
        except Exception as exc:
            return (f"FORCE_BATCH_CLEARED: {discarded} buffered op(s) discarded. "
                    f"Java forceEndBatch call failed: {exc}")

    # ── PIPELINE ──────────────────────────────────────────────────────────────

    async def _run_pipeline(self, tool_name: str, arguments: dict) -> str:
        """
        Full deterministic 4-stage pipeline.
        Used for both normal atomic calls and flushed accumulation batches.
        """

        # STAGE 1: Analyze
        analyzed = self.analyzer.analyze(tool_name, arguments)

        # STAGE 2: Plan
        try:
            plan: ExecutionPlan = self.planner.plan(analyzed)
        except Exception as exc:
            return f"PLANNING ERROR: {exc}"

        # STAGE 3: Hard Validation (fail-fast)
        try:
            self.validator.validate(plan)
        except ValidationError as exc:
            step_info = (f" [step {exc.failing_step}]"
                         if exc.failing_step is not None and exc.failing_step >= 0
                         else "")
            return f"TRANSACTION FAILED{step_info}: {exc}"
        except Exception as exc:
            return f"SYSTEM ERROR (Validation): {exc}"

        # STAGE 4: Execute
        try:
            return await self.executor.execute(plan)
        except RuntimeError as exc:
            return f"TRANSACTION FAILED: {exc}"
        except Exception as exc:
            return f"EXECUTION ERROR: {exc}"
