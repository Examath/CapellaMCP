"""
MCP Server for Capella Integration
This exposes Capella functionality to Claude Desktop
"""

from mcp.server import Server
from mcp.types import Tool, TextContent
from py4j.java_gateway import JavaGateway, GatewayParameters
import mcp.server.stdio
import asyncio
import sys
import os
import json
import time

# ── SAFETY: REDIRECT ALL PRINTS TO STDERR ───────────────────────────────────
# In MCP, stdout is RESERVED for JSON-RPC. Any library call or stray print
# that hits stdout will crash the server. We force all prints to stderr.
_original_print = print
def print(*args, **kwargs):
    if 'file' not in kwargs:
        kwargs['file'] = sys.stderr
    _original_print(*args, **kwargs)

# Add dashboard directory to path to import tracker
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "dashboard")))

try:
    from performance_tracker import tracker
except ImportError:
    # Optional dashboard not deployed alongside python-brain, use dummy tracker
    class DummyTracker:
        def transaction(self, *args, **kwargs):
            import contextlib
            @contextlib.contextmanager
            def _dummy_ctx():
                yield
            return _dummy_ctx()
        def __getattr__(self, name):
            def _dummy(*args, **kwargs):
                pass
            return _dummy
    tracker = DummyTracker()

# Optional: Validation Dashboard DB (writes history for every validate_model call)
try:
    sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "validation_dashboard")))
    from db import init_db as _init_val_db, insert_run as _insert_val_run
    _init_val_db()
    _validation_db_ok = True
except Exception:
    _validation_db_ok = False

# Force UTF-8 output encoding on Windows (PowerShell defaults to cp1252/cp1256
# which cannot encode emoji characters returned by Capella Java methods).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from control_layer.engine import ControlLayerEngine

# Initialize MCP Server
app = Server("capella-mcp")

# Connect to Java Gateway (will be initialized in main)
gateway = None
hands = None
control_layer = None

@app.list_tools()
async def list_tools() -> list[Tool]:
    """List available Capella tools with dynamic rule injection"""
    tools = [
        # ── PRIORITY 0: CONNECTION CHECK ─────────────────────────────────────────
        Tool(
            name="ping",
            description="[CALL FIRST — ALWAYS] Test the connection to Capella. Call this before any other tool to verify the Java bridge is alive.",
            inputSchema={"type": "object", "properties": {}}
        ),
        # ── PRIORITY 1: CONNECTION & SESSION SETUP ──────────────────────────────
        Tool(
            name="create_project",
            description="[CALL SECOND if building a new model] Create a new Capella project with default settings.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] The name of the new project to create."}
                }
            }
        ),
        Tool(
            name="open_session",
            description="[CALL SECOND if opening an existing model] Open a specific Capella project (session) by name.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] The name of the project in the Capella Project Explorer"}
                }
            }
        ),
        Tool(
            name="close_session",
            description="[SESSION MANAGEMENT] Close a specific Capella project (session) by name.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] The name of the project to close in Capella."}
                }
            }
        ),
        Tool(
            name="list_sessions",
            description="[SESSION MANAGEMENT] List all currently open Capella project sessions.",
            inputSchema={"type": "object", "properties": {}}
        ),

        # ── PRIORITY 2: CORE MODELLING TOOLS ────────────────────────────────────
        Tool(
            name="create_logical_component",
            description="Create a new logical component in the active Capella model (LAB layer)",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the logical component to create"}
                }
            }
        ),

        Tool(
            name="create_physical_actor",
            description="Create a proper Physical Actor in PA, optionally realize a Logical Actor.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the Physical Actor to create"},
                    "logical_actor_name": {"type": "string", "description": "Optional Logical Actor to realize"},
                    "diagram_name": {"type": "string", "description": "Optional PAB diagram name for visualization"}
                }
            }
        ),
        Tool(
            name="refresh_diagrams",
            description="Force refresh all open diagrams in Capella to show recent changes",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="create_lab_diagram",
            description="Create a new Logical Architecture Blank (LAB) diagram.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the new diagram"},
                    "target_component_names": {"type": "string", "description": "Comma-separated names of Logical Components"}
                }
            },
        ),
        Tool(
            name="validate_model",
            description="Run Capella model validation rules. Optionally scope to a specific layer (SA, LA, PA).",
            inputSchema={
                "type": "object",
                "properties": {
                    "layer": {
                        "type": "string",
                        "description": "Optional: Scope validation to a layer ('SA', 'LA', 'PA' or 'WHOLE'). Default is WHOLE.",
                        "enum": ["SA", "LA", "PA", "WHOLE"]
                    }
                }
            }
        ),
        Tool(
            name="create_pab_diagram",
            description="Create a new Physical Architecture Blank (PAB) diagram.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the new PAB diagram"},
                    "target_node_names": {"type": "string", "description": "Optional Node PC names."}
                }
            }
        ),
        Tool(
            name="create_node_pc",
            description="Create a new Node PC (Physical Component with NODE nature).",
            inputSchema={
                "type": "object",
                "properties": {
                    "diagram_name": {"type": "string", "description": "[REQUIRED] Name of the PAB diagram"},
                    "parent_node_name": {"type": "string", "description": "Optional parent Node."},
                    "name": {"type": "string", "description": "[REQUIRED] Name of the new Node PC"}
                }
            }
        ),
        Tool(
            name="create_behaviour_node_pc",
            description="Create a new Behaviour Node PC. [WARNING] Do NOT use this if you ran transition_entire_layer(LA_TO_PA). Transitioning brings your Logical Components down as Behaviour PCs automatically. Instead of creating new ones here, use deploy_behavior_pc with the names of your translated Logical Components.",
            inputSchema={
                "type": "object",
                "properties": {
                    "diagram_name": {"type": "string", "description": "[REQUIRED] Name of the PAB diagram"},
                    "parent_node_name": {"type": "string", "description": "[REQUIRED] Parent Node PC name"},
                    "name": {"type": "string", "description": "[REQUIRED] Name of the new Behaviour Node PC"}
                }
            }
        ),
        Tool(
            name="get_model_info",
            description="Get information about the current Capella model.",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="get_model_elements",
            description="[KNOWLEDGE] Get a JSON dictionary of all existing actors, components, and functions across the System Analysis (SA), Logical Architecture (LA), and Physical Architecture (PA) layers. ALWAYS use this to check for existing elements before creating new ones to avoid duplicates and ensure you reuse components properly.",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="mock_testing_python_testbench",
            description="Mock tool for testbench validation.",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="create_system_actor",
            description="Create a new System Actor (SA layer).",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the system actor"}
                }
            }
        ),
        Tool(
            name="create_system_function",
            description="Create a new System Function (SA layer).",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the system function"}
                }
            }
        ),
        Tool(
            name="allocate_system_function",
            description="Allocate a System Function to a System Component (SA layer).",
            inputSchema={
                "type": "object",
                "properties": {
                    "function_name": {"type": "string", "description": "[REQUIRED] Name of the system function"},
                    "component_name": {"type": "string", "description": "[REQUIRED] Name of the system component"}
                }
            }
        ),
        Tool(
            name="create_sab_diagram",
            description="Create a new System Architecture Blank (SAB) diagram.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the new SAB diagram"},
                    "target_component_names": {"type": "string", "description": "Optional component names."}
                }
            },
        ),
        Tool(
            name="transition_system_function",
            description="Perform ARCADIA transition: System Function to Logical Function.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the System Function"}
                }
            }
        ),
        Tool(
            name="transition_system_actor",
            description="Perform ARCADIA transition: System Actor to Logical Actor.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the System Actor"}
                }
            }
        ),
        Tool(
            name="transition_logical_actor_to_physical",
            description="Perform ARCADIA transition: Logical Actor to Physical Actor.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the Logical Actor"}
                }
            }
        ),
        Tool(
            name="refresh_diagram",
            description="Force-refresh a specific diagram by name.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Exact name of the diagram"}
                }
            }
        ),
        Tool(
            name="list_logical_functions",
            description="Lists all Logical Functions in the LA layer.",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="allocate_logical_function",
            description="Allocate a Logical Function to a Logical Component (LA layer).",
            inputSchema={
                "type": "object",
                "properties": {
                    "function_name": {"type": "string", "description": "[REQUIRED] Name of the Logical Function"},
                    "component_name": {"type": "string", "description": "[REQUIRED] Name of the Logical Component"}
                }
            }
        ),
        Tool(
            name="create_functional_exchange",
            description="Create a Functional Exchange between two functions.",
            inputSchema={
                "type": "object",
                "properties": {
                    "source_function_name": {"type": "string", "description": "[REQUIRED] Source function name"},
                    "target_function_name": {"type": "string", "description": "[REQUIRED] Target function name"},
                    "name": {"type": "string", "description": "[REQUIRED] Exchange display name"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA"], "description": "Optional: layer to look both functions up in (names or ids; must be unique there). Use it once transitions have copied function names into several layers. Default searches SA, then LA, then PA by exact name."}
                }
            }
        ),
        Tool(
            name="create_component_exchange",
            description="Create a Component Exchange between two components.",
            inputSchema={
                "type": "object",
                "properties": {
                    "source_component_name": {"type": "string", "description": "[REQUIRED] Source component name"},
                    "target_component_name": {"type": "string", "description": "[REQUIRED] Target component name"},
                    "name": {"type": "string", "description": "[REQUIRED] Exchange name"},
                    "layer": {"type": "string", "enum": ["SA", "LA", "PA"], "description": "Optional: layer to look both components up in. Use SA for system-level exchanges between the system and actors (needed once SA names also exist in LA). Default searches LA, then SA, then PA."}
                }
            }
        ),
        Tool(
            name="create_capability",
            description="[VALIDATION] Create a System Analysis Capability.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Capability name"}
                }
            }
        ),
        Tool(
            name="involve_actor_in_capability",
            description="[VALIDATION] Involve a System Actor in a Capability.",
            inputSchema={
                "type": "object",
                "properties": {
                    "capability_name": {"type": "string", "description": "[REQUIRED] Name of the Capability"},
                    "actor_name": {"type": "string", "description": "[REQUIRED] Name of the Actor to involve"}
                }
            }
        ),
        Tool(
            name="create_mission",
            description="[VALIDATION] Create a Mission and triple-lock it to a Capability.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Mission name"},
                    "capabilityName": {"type": "string", "description": "[REQUIRED] Target Capability name"}
                }
            }
        ),
        Tool(
            name="create_scenario",
            description=(
                "Create an empty scenario under a capability (SA Capability, OA Operational Capability or LA/PA "
                "Capability Realization). Then add_lifeline, add_message, and create_scenario_diagram to show it."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "capabilityName": {"type": "string", "description": "[REQUIRED] Capability name or id"},
                    "scenarioName": {"type": "string", "description": "[REQUIRED] Scenario name"},
                    "kind": {"type": "string", "enum": ["exchange", "functional", "interface", "interaction"], "description": "exchange (default; Capella [ES]: actors/components exchanging component or functional exchanges), functional ([FS]: functions exchanging functional exchanges), interface ([IS]), interaction (OA; default in OA)"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA"], "description": "Optional layer to find the capability in"}
                }
            }
        ),
        Tool(
            name="set_component_exchange_kind",
            description="[VALIDATION] Set a Component Exchange kind (e.g. 'FLOW').",
            inputSchema={
                "type": "object",
                "properties": {
                    "exchange_name": {"type": "string", "description": "[REQUIRED] Name of the ComponentExchange"},
                    "kind_literal": {"type": "string", "description": "[REQUIRED] Kind literal"}
                }
            }
        ),
        Tool(
            name="create_physical_link",
            description="Create a Physical Link (hardware wire) between two Node PCs.",
            inputSchema={
                "type": "object",
                "properties": {
                    "source_node_name": {"type": "string", "description": "[REQUIRED] Source Node PC"},
                    "target_node_name": {"type": "string", "description": "[REQUIRED] Target Node PC"},
                    "name": {"type": "string", "description": "[REQUIRED] Physical link name"}
                }
            }
        ),
        Tool(
            name="transition_entire_layer",
            description="Bulk ARCADIA transition between layers (e.g. SA_TO_LA).",
            inputSchema={
                "type": "object",
                "properties": {
                    "direction": {"type": "string", "enum": ["SA_TO_LA", "LA_TO_PA"], "description": "[REQUIRED] Direction"}
                }
            }
        ),
        Tool(
            name="allocate_functional_exchange",
            description="Allocate a Functional Exchange to a Component Exchange.",
            inputSchema={
                "type": "object",
                "properties": {
                    "functional_exchange_name": {"type": "string", "description": "[REQUIRED] Name of the Functional Exchange"},
                    "component_exchange_name": {"type": "string", "description": "[REQUIRED] Name of the Component Exchange"}
                }
            }
        ),
        Tool(
            name="deploy_behavior_pc",
            description="Deploy a Behavior PC (software) onto a Node PC (hardware). If you used transition_entire_layer(LA_TO_PA), your Logical Components were translated into Behavior PCs. Use those exact names here.",
            inputSchema={
                "type": "object",
                "properties": {
                    "behavior_pc_name": {"type": "string", "description": "[REQUIRED] Name of the software component"},
                    "node_pc_name": {"type": "string", "description": "[REQUIRED] Name of the hardware board"}
                }
            }
        ),
        Tool(
            name="create_physical_function",
            description="Create a new Physical Function.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Name of the new Physical Function"}
                }
            }
        ),
        Tool(
            name="allocate_physical_function",
            description="Allocate a Physical Function to a Behaviour PC.",
            inputSchema={
                "type": "object",
                "properties": {
                    "function_name": {"type": "string", "description": "[REQUIRED] Name of the Physical Function"},
                    "component_name": {"type": "string", "description": "[REQUIRED] Name of the Behaviour PC"}
                }
            }
        ),
        Tool(
            name="realize_logical_component",
            description="Realize a Logical Component into a Physical Component (PA layer). This is essential for clean ARCADIA validation to link hardware/software nodes to their logical definitions.",
            inputSchema={
                "type": "object",
                "properties": {
                    "physical_component_name": {"type": "string", "description": "[REQUIRED] Name of the Physical Component (Node or Behaviour PC)"},
                    "logical_component_name": {"type": "string", "description": "[REQUIRED] Name of the Logical Component to realize"}
                },
                "required": ["physical_component_name", "logical_component_name"]
            }
        ),
        Tool(
            name="list_physical_functions",
            description="Lists all Physical Functions in the PA layer.",
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="list_physical_components",
            description="Lists all Physical Components (Node/Behaviour PCs).",
            inputSchema={"type": "object", "properties": {}}
        ),
        # ── BATCH ACCUMULATION TOOLS ──────────────────────────────────────
        Tool(
            name="begin_batch",
            description=(
                "[BATCH MODE] Start accumulation mode. All subsequent tool calls will be "
                "buffered (not executed) until end_batch is called. Use this for complex "
                "multi-step operations that need to be validated and executed as one "
                "atomic transaction in a single Py4J round-trip."
            ),
            inputSchema={"type": "object", "properties": {}}
        ),
        Tool(
            name="end_batch",
            description=(
                "[BATCH MODE] Flush all buffered operations as a single validated batch "
                "transaction. Must be called after begin_batch. All buffered ops are checked "
                "for prerequisites, ordering, and layer isolation, then executed atomically "
                "in one round-trip to Java."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "skip_refresh": {
                        "type": "boolean",
                        "description": "If true, skip UI diagram refresh after execution (faster)."
                    }
                }
            }
        ),
        Tool(
            name="force_end_batch",
            description=(
                "[BATCH MODE - EMERGENCY] Discard all buffered operations without executing "
                "them and reset batch state. Use only if you need to cancel a batch or "
                "recover from a stuck accumulation state."
            ),
            inputSchema={"type": "object", "properties": {}}
        ),
        # ── PERFORMANCE: MERGED TOOLS ──────────────────────────────────────
        Tool(
            name="create_and_allocate_physical_function",
            description="[MERGED] Create and allocate a Physical Function in one call.",
            inputSchema={
                "type": "object",
                "properties": {
                    "function_name": {"type": "string", "description": "[REQUIRED] Name of function"},
                    "component_name": {"type": "string", "description": "[REQUIRED] Name of Behaviour PC"}
                },
                "required": ["function_name", "component_name"]
            }
        ),

        Tool(
            name="setup_sa_layer",
            description="[WORKFLOW] Setup multiple actors and functions in 1 round-trip.",
            inputSchema={
                "type": "object",
                "properties": {
                    "actors": {"type": "string", "description": "CSV of actors"},
                    "functions": {"type": "string", "description": "CSV of 'Fn:Actor'"},
                    "exchanges": {"type": "string", "description": "Optional exchanges"}
                }
            }
        ),
        # ── SECURITY-SCOPED MODEL CLEANUP ─────────────────────────────────
        Tool(
            name="delete_orphaned_element",
            description=(
                "[CLEANUP - RESTRICTED] Permanently deletes a named element ONLY if it is a "
                "true orphan (zero functional exchanges, component exchanges, allocations, or "
                "realizations). The Java backend enforces this — you cannot override it. "
                "PREFER mark_as_deprecated when uncertain. Works across SA, LA, and PA layers."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "element_name": {"type": "string", "description": "[REQUIRED] Exact name of the orphaned element to delete"}
                },
                "required": ["element_name"]
            }
        ),
        Tool(
            name="mark_as_deprecated",
            description=(
                "[CLEANUP - SAFE] Soft-deletes an element by renaming it with a [DEPRECATED] "
                "prefix and moving it to a 'Deprecated' sub-package inside its layer. "
                "Nothing is permanently deleted — a human engineer can review and restore or "
                "hard-delete from that folder. ALWAYS prefer this over delete_orphaned_element "
                "when in doubt. Works across SA, LA, and PA layers."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "element_name": {"type": "string", "description": "[REQUIRED] Exact name of the element to mark as deprecated"}
                },
                "required": ["element_name"]
            }
        ),
        # ── GENERIC ELEMENT ACCESS (added 2026-12-14, Claude Opus 5.5) ──
        # Elements are found by exact name or by id. Parts are skipped unless type="Part".
        # If a name matches several elements, the error lists them with ids; pass layer/type or the id.
        Tool(
            name="find_elements",
            description=(
                "[READ-ONLY] Search the model by partial name (case-insensitive) and/or element type. "
                "Returns name, type, layer, id and owner for up to 100 matches. Type matches the class or any "
                "supertype, e.g. 'AbstractFunction', 'Component', 'State', 'Scenario', 'Requirement'."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Part of the name to search for"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA", "EPBS", "WHOLE"], "description": "Optional layer to search; default whole model"},
                    "type": {"type": "string", "description": "Optional element type (class name or supertype)"}
                }
            }
        ),
        Tool(
            name="get_element",
            description=(
                "[READ-ONLY] Full detail of one element: type, layer, id, owner path, set attributes "
                "(incl. description), references (incl. derived ones like incoming/outgoing exchanges, "
                "allocations, realizations), owned children, and the elements that reference it."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "element_name": {"type": "string", "description": "[REQUIRED] Exact name or id"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA", "EPBS", "WHOLE"], "description": "Optional layer, to disambiguate"},
                    "type": {"type": "string", "description": "Optional type, to disambiguate"}
                },
                "required": ["element_name"]
            }
        ),
        Tool(
            name="rename_element",
            description="Rename any element. Renaming a component also renames its Parts that had the same name.",
            inputSchema={
                "type": "object",
                "properties": {
                    "element_name": {"type": "string", "description": "[REQUIRED] Current exact name or id"},
                    "new_name": {"type": "string", "description": "[REQUIRED] New name"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA", "EPBS", "WHOLE"], "description": "Optional layer, to disambiguate"},
                    "type": {"type": "string", "description": "Optional type, to disambiguate"}
                },
                "required": ["element_name", "new_name"]
            }
        ),
        Tool(
            name="set_property",
            description=(
                "Set any editable property of an element. Attributes take text: booleans (true/false), numbers and "
                "enum literals are converted; 'description' takes HTML or plain text, 'summary' plain text. "
                "Non-containment references take the target's name or id. operation: set (default), add or remove "
                "(for multi-valued properties), clear. The error for an unknown property lists the valid ones. "
                "Owned children cannot be set here; use create_element."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "element_name": {"type": "string", "description": "[REQUIRED] Exact name or id"},
                    "property": {"type": "string", "description": "[REQUIRED] Property name, e.g. description, summary, kind, visibleInDoc"},
                    "value": {"type": "string", "description": "New value (text, or target name/id for references)"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA", "EPBS", "WHOLE"], "description": "Optional layer, to disambiguate the element"},
                    "operation": {"type": "string", "enum": ["set", "add", "remove", "clear"], "description": "Default set"}
                },
                "required": ["element_name", "property"]
            }
        ),
        Tool(
            name="create_element",
            description=(
                "[GENERIC - USE WHEN NO SPECIFIC TOOL EXISTS] Create an element of any Capella type (EClass name, "
                "e.g. OperationalEntity, OperationalActivity, OperationalCapability, StateMachine, Region, State, Mode, "
                "StateTransition, ExchangeItem, Class, Requirement). Prefer the specific create_* tools where they exist: "
                "they also add diagram views and Arcadia links. Components get a Part automatically. "
                "Unknown or ambiguous types return suggestions (use 'prefix:Type' to disambiguate). "
                "The element is not added to diagrams; links between elements are set with set_property. "
                "Names repeat across a model (every project has a 'Default Region' in the System State Machine), so "
                "pass ids from find_elements/get_element as parent when in doubt. With no parent, generic catch-all "
                "slots are never used."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "type": {"type": "string", "description": "[REQUIRED] Element type (EClass name)"},
                    "name": {"type": "string", "description": "Name of the new element"},
                    "parent": {"type": "string", "description": "Owner's exact name or id. If blank, the first suitable owner in 'layer' is used"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA", "EPBS", "WHOLE"], "description": "Layer for the parent lookup / default owner"},
                    "feature": {"type": "string", "description": "Owner's containment property, only if the owner has several slots for this type"}
                },
                "required": ["type"]
            }
        ),
        # ── READING DIAGRAMS, CAPABILITIES, REQUIREMENTS, STATES, SCENARIOS (added 2026-12-18) ──
        Tool(
            name="list_diagrams",
            description=(
                "[READ-ONLY] List the model's diagrams with their type code (SDFB, SAB, ES, FS, MSM, MCB...), "
                "layer and owning element. Filter by layer, type (code or part of the type name) and owner."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA", "EPBS"], "description": "Optional layer"},
                    "type": {"type": "string", "description": "Optional diagram code or part of the type name, e.g. SDFB, ES, 'State Machine'"},
                    "target": {"type": "string", "description": "Optional: only diagrams owned by this element (name or id)"}
                }
            }
        ),
        Tool(
            name="read_diagram",
            description=(
                "[READ-ONLY] What a diagram shows: each element (with the container it is drawn in, and whether "
                "it is hidden) and each edge (exchange, link) with its two ends. For scenario diagrams use "
                "read_scenario instead, for the order of messages."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "[REQUIRED] Diagram name (exact, or a unique part of it)"}
                },
                "required": ["name"]
            }
        ),
        Tool(
            name="read_capability",
            description=(
                "[READ-ONLY] A capability with everything linked to it: description, pre/post-conditions, missions, "
                "involved actors, involved functions, functional chains (functions and exchanges), scenarios, "
                "include/extend/generalisation links, available-in states, realizations, traced requirements and "
                "diagrams. With no name, lists all capabilities."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Capability name or id; blank lists all"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA"], "description": "Optional layer"}
                }
            }
        ),
        Tool(
            name="read_mission",
            description="[READ-ONLY] A mission with its capabilities (and their actors and scenarios), actors, requirements and diagrams. With no name, lists all missions.",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Mission name or id; blank lists all"}
                }
            }
        ),
        Tool(
            name="read_requirements",
            description=(
                "[READ-ONLY] Requirements (Requirements VP, and legacy Capella requirements) with id, title, text, "
                "type, module path, attributes and trace links to model elements and other requirements. "
                "Filter by text, by traced element, and by module. Returns up to 100 by default."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Text to find in the requirement id, title or text"},
                    "element": {"type": "string", "description": "Only requirements traced to this element (name or id)"},
                    "module": {"type": "string", "description": "Part of the module/folder path"},
                    "limit": {"type": "string", "description": "Maximum number returned (default 100, at most 500)"}
                }
            }
        ),
        Tool(
            name="read_state_machine",
            description=(
                "[READ-ONLY] A state machine: regions, states and modes (entry/do/exit, available functions, "
                "invariant, nested regions) and transitions (from, to, triggers, guard, effects). Name the state "
                "machine or the component that owns it. With no name, lists all state machines."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "State machine or owning component name or id; blank lists all"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA"], "description": "Optional layer"}
                }
            }
        ),
        Tool(
            name="read_scenario",
            description=(
                "[READ-ONLY] A scenario: kind, lifelines and what they represent, then every step in order, "
                "numbered: messages (from, to, exchange invoked, exchange items), alt/opt/loop/par blocks with their "
                "operands, guards and end, states/modes/functions on lifelines, and references to other scenarios. "
                "The scenario editing tools take these step numbers. With no name, lists all scenarios."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Scenario name or id; blank lists all"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA"], "description": "Optional layer"}
                }
            }
        ),
        # ── DATA FLOW DIAGRAMS AND SCENARIO EDITING (added 2026-12-18) ──
        Tool(
            name="create_data_flow_diagram",
            description=(
                "Create a data flow diagram: System Data Flow Blank [SDFB] in SA, or LDFB/PDFB/OAIB in LA/PA/OA, "
                "showing the given functions and the functional exchanges between them, inserted with Capella's own "
                "tools (ports, nesting and styles as by hand). Give the name of an existing data flow diagram to add to "
                "it: its own owner and layer are used, the layout is kept, and with no functions given only the "
                "missing exchanges are added. New views may land away from the others; arrange them in Capella. "
                "On a capability's diagram, the shown functions are also involved in the capability."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Diagram name; default '[SDFB] <owner name>'"},
                    "functions": {"type": "string", "description": "Function names or ids, comma-separated. Default for a new diagram: the capability's involved functions, or all leaf functions under the owner; for an existing diagram: none (adds missing exchanges only)"},
                    "target": {"type": "string", "description": "Owner of a new diagram: a function or a capability (name or id). Default: the layer's root function. Ignored when adding to an existing diagram"},
                    "layer": {"type": "string", "enum": ["OA", "SA", "LA", "PA"], "description": "Default SA"},
                    "include_exchanges": {"type": "string", "enum": ["true", "false"], "description": "Show the functional exchanges between shown functions (default true)"}
                }
            }
        ),
        Tool(
            name="add_lifeline",
            description=(
                "Add a lifeline to a scenario, to the right of the existing ones: an actor or component (exchange "
                "and interface scenarios), or a function (functional scenarios). It is also involved in the "
                "scenario's capability if it was not."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "scenario": {"type": "string", "description": "[REQUIRED] Scenario name or id"},
                    "element": {"type": "string", "description": "[REQUIRED] Actor, component or function name or id, in the scenario's layer"}
                },
                "required": ["scenario", "element"]
            }
        ),
        Tool(
            name="add_message",
            description=(
                "Add a message between two lifelines of a scenario, at the end or before a given step (numbers as "
                "read_scenario shows them; before a block's 'end' step puts it inside the block). Give the exchange "
                "it carries (component exchange, functional exchange) and the message takes its name; warns if the "
                "exchange runs the other way. Refused if it would cross a block border. Scenario diagrams update "
                "automatically."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "scenario": {"type": "string", "description": "[REQUIRED] Scenario name or id"},
                    "from": {"type": "string", "description": "[REQUIRED] Sending lifeline (its name or the represented element's name)"},
                    "to": {"type": "string", "description": "[REQUIRED] Receiving lifeline"},
                    "exchange": {"type": "string", "description": "Exchange to invoke (name or id). Strongly preferred"},
                    "name": {"type": "string", "description": "Message name; required if no exchange is given"},
                    "kind": {"type": "string", "enum": ["async", "sync"], "description": "async (default) or sync (with a return message)"},
                    "before_step": {"type": "string", "description": "Insert before this step number (from read_scenario); default at the end"}
                },
                "required": ["scenario", "from", "to"]
            }
        ),
        Tool(
            name="create_scenario_diagram",
            description=(
                "Create the diagram for a scenario ([ES], [FS], [IS] or OA scenario, by the scenario's kind), or "
                "refresh and open it if it exists. Scenario diagrams always show all of the scenario's lifelines "
                "and messages."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "scenario": {"type": "string", "description": "[REQUIRED] Scenario name or id"},
                    "name": {"type": "string", "description": "Diagram name; default '[ES] <scenario name>'"}
                },
                "required": ["scenario"]
            }
        ),
        # ── SCENARIO STEP EDITING AND DIAGRAM REMOVAL (added 2026-12-18) ──
        Tool(
            name="add_state_or_function",
            description=(
                "Put a state or mode, or a function, on a scenario lifeline at a point in the scenario (Capella's "
                "State/Mode and Allocated Function tools). A function must be allocated to the lifeline's component."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "scenario": {"type": "string", "description": "[REQUIRED] Scenario name or id"},
                    "lifeline": {"type": "string", "description": "[REQUIRED] Lifeline (its name or the represented element's name)"},
                    "element": {"type": "string", "description": "[REQUIRED] State, mode or function name or id"},
                    "before_step": {"type": "string", "description": "Insert before this step number; default at the end"}
                },
                "required": ["scenario", "lifeline", "element"]
            }
        ),
        Tool(
            name="add_block",
            description=(
                "Wrap scenario steps first_step..last_step in a combined fragment (alt, opt, loop, par...), with one "
                "operand per branch and a guard on each. With no steps, adds an empty block at the end; fill it with "
                "before_step = its end step. Refused if a message or activation would cross the block's border."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "scenario": {"type": "string", "description": "[REQUIRED] Scenario name or id"},
                    "operator": {"type": "string", "enum": ["alt", "opt", "loop", "par", "critical", "neg", "assert", "strict", "seq", "ignore", "consider"], "description": "[REQUIRED] Block kind"},
                    "first_step": {"type": "string", "description": "First step inside the block"},
                    "last_step": {"type": "string", "description": "Last step inside the block (default first_step)"},
                    "guards": {"type": "string", "description": "Operand guards in order, separated by |, e.g. 'HV Success | HV Fail'"},
                    "operand_starts": {"type": "string", "description": "Step numbers where the 2nd, 3rd... operands start, comma-separated"},
                    "lifelines": {"type": "string", "description": "Lifelines to cover, comma-separated; default the span of lifelines used inside"}
                },
                "required": ["scenario", "operator"]
            }
        ),
        Tool(
            name="delete_scenario_step",
            description=(
                "Delete one step of a scenario (number from read_scenario), using Capella's delete. A message goes "
                "with its activation (a sync call with its return); deleting a block keeps its steps; deleting an "
                "operand (not the first) joins its steps to the operand before it. Later steps are renumbered."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "scenario": {"type": "string", "description": "[REQUIRED] Scenario name or id"},
                    "step": {"type": "string", "description": "[REQUIRED] Step number"}
                },
                "required": ["scenario", "step"]
            }
        ),
        Tool(
            name="move_scenario_step",
            description=(
                "Move a scenario step to just before another step. A message moves with its activation and return; "
                "a block with its contents. Moving a block's 'end' step, or an operand step, moves only that border, "
                "to grow or shrink the block or operand. Refused if it would break nesting."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "scenario": {"type": "string", "description": "[REQUIRED] Scenario name or id"},
                    "step": {"type": "string", "description": "[REQUIRED] Step number to move"},
                    "before_step": {"type": "string", "description": "Step number to move it before; default the end"}
                },
                "required": ["scenario", "step"]
            }
        ),
        Tool(
            name="remove_from_diagram",
            description=(
                "Take elements off a diagram without changing the model: remove (default; functions and functional "
                "exchanges via Capella's own Insert/Remove services, other elements with their attached edges), "
                "hide, or show (reveal hidden ones). Not for scenario diagrams, which always show the whole scenario."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "diagram": {"type": "string", "description": "[REQUIRED] Diagram name (exact, or a unique part)"},
                    "elements": {"type": "string", "description": "[REQUIRED] Element names or ids on the diagram, comma-separated"},
                    "mode": {"type": "string", "enum": ["remove", "hide", "show"], "description": "Default remove"}
                },
                "required": ["diagram", "elements"]
            }
        ),
        # ── STANDARDS & GUIDELINES ──────────────────────────────────────
        Tool(
            name="get_modeling_standards",
            description="[MANDATORY CHECK] Returns the full text of the MODERN_CAPELLA_STANDARDS.md file. Use this to ensure all your actions follow the Arcadia methodology and MCP safety limits.",
            inputSchema={"type": "object", "properties": {}}
        )
    ]
    return inject_standards_notice(tools)

# ── DYNAMIC RULES INJECTION & LIVE RELOAD ──────────────────────────────────
MODELING_STANDARDS = None
RULES_FILE_PATH = None
LAST_MOD_TIME = 0

def reload_standards_if_changed():
    """Reloads the rules file if its modification time has changed"""
    global MODELING_STANDARDS, LAST_MOD_TIME
    if not RULES_FILE_PATH or not os.path.exists(RULES_FILE_PATH):
        return
    
    try:
        current_mod_time = os.path.getmtime(RULES_FILE_PATH)
        if current_mod_time > LAST_MOD_TIME:
            with open(RULES_FILE_PATH, "r", encoding="utf-8") as f:
                MODELING_STANDARDS = f.read()
            LAST_MOD_TIME = current_mod_time
            print(f"[MCP SERVER] Standards reloaded from {RULES_FILE_PATH}", file=sys.stderr)
    except Exception as e:
        print(f"[MCP SERVER] Live reload failed: {e}", file=sys.stderr)

def inject_standards_notice(tools_list: list[Tool]) -> list[Tool]:
    """Appends a mandatory check notice to every tool description if rules are active"""
    reload_standards_if_changed()
    if not MODELING_STANDARDS:
        return tools_list
    
    notice = "\n[MANDATORY: Follow standards in get_modeling_standards]"
    for tool in tools_list:
        if tool.name != "get_modeling_standards":
            # Avoid duplicate notices if list_tools is called multiple times
            if notice not in tool.description:
                tool.description += notice
    return tools_list


@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    """Execute Capella operations with performance tracking"""
    global gateway, hands, control_layer
    start_time = time.time()

    if name == "ping":
        try:
            if hands is None:
                gateway = JavaGateway(gateway_parameters=GatewayParameters(port=25333))
                hands = gateway.entry_point
                control_layer = None  # rebuild against the new gateway (e.g. after Capella restart)
            result = hands.ping()
            total_ms = (time.time() - start_time) * 1000
            dummy_java = {"duration_ms": 1, "lock_ms": 0, "logic_ms": 1, "refresh_ms": 0}
            tracker.log_tool_execution("ping", total_ms, dummy_java, "SUCCESS", result)
            return [TextContent(type="text", text=f"{result}")]
        except Exception as e:
            hands = None
            total_ms = (time.time() - start_time) * 1000
            tracker.log_tool_execution("ping", total_ms, {"duration_ms": 0}, "ERROR", str(e))
            return [TextContent(type="text", text=f"Connection failed: {str(e)}")]

    if name == "mock_testing_python_testbench":
        return [TextContent(type="text", text="SUCCESS: mock_testing_python_testbench")]

    if hands is None:
        return [TextContent(type="text", text="ERROR: Not connected to Capella.")]

    if control_layer is None:
        control_layer = ControlLayerEngine(hands)

    if name == "get_modeling_standards":
        reload_standards_if_changed()
        if MODELING_STANDARDS:
            return [TextContent(type="text", text=MODELING_STANDARDS)]
        return [TextContent(type="text", text="ERROR: Modeling standards not loaded. Start server with --rules flag.")]

    # 🚀 INSTRUMENTED EXECUTION via Control Layer
    try:
        raw_result = await control_layer.execute_request(name, arguments)
        total_ms = (time.time() - start_time) * 1000
        
        # Scenario A: Result is a Batch JSON Array
        if raw_result.startswith("["):
            batch_data = json.loads(raw_result)
            for step in batch_data:
                res_msg = step.get("result", "")
                status = "ERROR" if res_msg.startswith("ERROR") else "SUCCESS"
                tracker.log_tool_execution(step.get("tool", "batch_step"), total_ms / len(batch_data), step, status, res_msg)
            return [TextContent(type="text", text=raw_result)]

        # Scenario B: Result is an Atomic JSON object
        if raw_result.startswith("{") and "\"result\":" in raw_result:
            data = json.loads(raw_result)
            res_msg = data.get("result", "")
            status = "ERROR" if res_msg.startswith("ERROR") else "SUCCESS"
            tracker.log_tool_execution(name, total_ms, data, status, res_msg)

            # Write to Validation Dashboard DB when validate_model succeeds
            if name == "validate_model" and _validation_db_ok and status == "SUCCESS":
                try:
                    from datetime import datetime
                    v = json.loads(res_msg)
                    _insert_val_run(
                        timestamp   = datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        status      = v.get("status", "UNKNOWN"),
                        total       = v.get("total", 0),
                        errors      = v.get("errors", 0),
                        warnings    = v.get("warnings", 0),
                        issues_json = v.get("issues", []),
                        source      = "mcp",
                    )
                except Exception:
                    pass  # Never let DB write break the MCP response

            return [TextContent(type="text", text=res_msg)]

        # Scenario C: Plain text (Buffered or Special tools)
        status = "ERROR" if raw_result.startswith("ERROR") or raw_result.startswith("TRANSACTION FAILED") else "SUCCESS"
        tracker.log_tool_execution(name, total_ms, {"duration_ms": 0}, status, raw_result)
        return [TextContent(type="text", text=raw_result)]

    except Exception as e:
        total_ms = (time.time() - start_time) * 1000
        tracker.log_tool_execution(name, total_ms, {"duration_ms": 0}, "ERROR", str(e))
        return [TextContent(type="text", text=f"ERROR: {str(e)}")]

async def main():
    """Main entry point with argparse for rules injection"""
    global gateway, hands, control_layer, MODELING_STANDARDS, RULES_FILE_PATH
    
    import argparse
    parser = argparse.ArgumentParser(description="Capella MCP Server")
    parser.add_argument("--rules", type=str, help="Path to methodology standards file (e.g. MODERN_CAPELLA_STANDARDS.md)")
    args, unknown = parser.parse_known_args()

    if args.rules:
        RULES_FILE_PATH = args.rules
        print(f"[MCP SERVER] Attempting to load rules from: {args.rules}", file=sys.stderr)
    else:
        # 🛡️ FAIL-SAFE FALLBACK: If IDE fails to pass the flag, look in the project root
        DEFAULT_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "MODERN_CAPELLA_STANDARDS.md"))
        print(f"[MCP SERVER] No --rules flag. Falling back to default: {DEFAULT_PATH}", file=sys.stderr)
        RULES_FILE_PATH = DEFAULT_PATH

    try:
        if not os.path.exists(RULES_FILE_PATH):
            print(f"[MCP SERVER] ERROR: Rules file not found at {RULES_FILE_PATH}", file=sys.stderr)
        else:
            with open(RULES_FILE_PATH, "r", encoding="utf-8") as f:
                MODELING_STANDARDS = f.read()
            # Initialize modification time for live reload
            LAST_MOD_TIME = os.path.getmtime(RULES_FILE_PATH)
            print(f"[MCP SERVER] SUCCESS: {len(MODELING_STANDARDS)} bytes loaded.", file=sys.stderr)
    except Exception as e:
        print(f"[MCP SERVER] FATAL: Failed to read rules: {e}", file=sys.stderr)

    print("[MCP SERVER] Starting...", file=sys.stderr)
    try:
        gateway = JavaGateway(gateway_parameters=GatewayParameters(port=25333))
        hands = gateway.entry_point
        control_layer = ControlLayerEngine(hands)
        
        # ── JVM WARM-UP ──────────────────────────────────────────────────────
        # Fire rapid pings to force JIT compilation of the Py4J serialization
        # pipeline and Java reflection paths. This eliminates the cold-start
        # penalty (~3-4s) that would otherwise hit the first real tool call.
        print("[MCP SERVER] Warming up JVM (3 pings)...", file=sys.stderr)
        for i in range(3):
            try:
                t0 = time.time()
                result = hands.ping()
                elapsed = (time.time() - t0) * 1000
                clean_result = str(result).replace("🎯", "").strip()
                print(f"  Ping {i+1}/3: {elapsed:.0f}ms -> {clean_result}", file=sys.stderr)
            except Exception as e:
                print(f"  Ping {i+1}/3: FAILED -> {e}", file=sys.stderr)
        print("[MCP SERVER] Warm-up complete. Ready for Claude.", file=sys.stderr)

        async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
            await app.run(read_stream, write_stream, app.create_initialization_options())
    except Exception as e:
        print(f"[MCP SERVER] FATAL: {e}", file=sys.stderr)

if __name__ == "__main__":
    asyncio.run(main())
