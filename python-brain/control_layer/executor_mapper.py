"""
Central mapping of tool names to Java method names and their expected argument keys.
Maintaining this here ensures the Executor remains clean and deterministic.
"""

TOOL_TO_JAVA_METHOD = {
    # Session Management
    "ping": ("ping", []),
    "create_project": ("createCapellaProject", ["name"]),
    "open_session": ("openSession", ["name"]),
    "close_session": ("closeSession", ["name"]),
    "list_sessions": ("listOpenSessions", []),
    "get_model_info": ("getModelInfo", []),
    "get_model_elements": ("getModelElements", []),
    "refresh_diagrams": ("refreshOpenDiagrams", []),
    
    # SA Layer
    "create_system_actor": ("createSystemActor", ["name"]),
    "create_system_function": ("createSystemFunction", ["name"]),
    "allocate_system_function": ("allocateSystemFunctionToSystemComponent", ["function_name", "component_name"]),
    "create_sab_diagram": ("createSabDiagram", ["name", "target_component_names"]),
    "create_capability": ("createCapability", ["name"]),
    "involve_actor_in_capability": ("involveActorInCapability", ["capability_name", "actor_name"]),
    "create_mission": ("createMission", ["name", "capabilityName"]),
    "create_scenario": ("createScenario", ["capabilityName", "scenarioName", "kind", "layer"]),
    
    # LA Layer
    "create_logical_component": ("createLogicalComponent", ["name"]),
    "list_logical_functions": ("listLogicalFunctions", []),
    "list_physical_functions": ("listPhysicalFunctions", []),
    "list_physical_components": ("listPhysicalComponents", []),
    "allocate_logical_function": ("allocateLogicalFunctionToLogicalComponent", ["function_name", "component_name"]),
    "create_lab_diagram": ("createLabDiagram", ["name", "target_component_names"]),
    "transition_system_function": ("transitionSystemFunctionToLogical", ["name"]),
    "transition_system_actor": ("transitionSystemActorToLogical", ["name"]),
    
    # PA Layer
    "create_physical_component": ("createPhysicalComponent", ["name"]),
    "create_physical_actor": ("createPhysicalActor", ["name", "logical_actor_name", "diagram_name"]),
    "create_node_pc": ("createNodePC", ["diagram_name", "parent_node_name", "name"]),
    "create_behaviour_node_pc": ("createBehaviourNodePC", ["diagram_name", "parent_node_name", "name"]),
    "deploy_behavior_pc": ("deployBehaviorPcToNodePc", ["behavior_pc_name", "node_pc_name"]),
    "create_physical_function": ("createPhysicalFunction", ["name"]),
    "allocate_physical_function": ("allocatePhysicalFunction", ["function_name", "component_name"]),
    "create_pab_diagram": ("createPabDiagram", ["name", "target_node_names"]),
    "create_physical_link": ("createPhysicalLink", ["source_node_name", "target_node_name", "name"]),
    "create_and_allocate_physical_function": ("createAndAllocatePhysicalFunction", ["function_name", "component_name"]),
    "create_pa_hardware_module": ("createPaHardwareModule", ["diagram_name", "node_name", "behaviour_name", "parent_node_name"]),
    "realize_logical_component": ("realizeLogicalComponent", ["physical_component_name", "logical_component_name"]),
    
    # Cross cutting
    "create_functional_exchange": ("createFunctionalExchange", ["source_function_name", "target_function_name", "name", "layer"]),
    "create_component_exchange": ("createComponentExchange", ["source_component_name", "target_component_name", "name", "layer"]),
    "set_component_exchange_kind": ("setComponentExchangeKind", ["exchange_name", "kind_literal"]),
    "transition_entire_layer": ("transitionEntireLayer", ["direction"]),
    "allocate_functional_exchange": ("allocateFunctionalExchangeToComponentExchange", ["functional_exchange_name", "component_exchange_name"]),
    "transition_logical_actor_to_physical": ("transitionLogicalActorToPhysical", ["name"]),
    "refresh_diagram": ("refreshDiagram", ["name"]),
    "validate_model": ("validateModel", ["layer"]),

    # Security-Scoped Model Cleanup
    "delete_orphaned_element": ("deleteOrphanedElement", ["element_name"]),
    "mark_as_deprecated":      ("markAsDeprecated",      ["element_name"]),

    # Generic element access (added 2026-12-14, Claude Opus 5.5)
    "find_elements":  ("findElements",  ["query", "layer", "type"]),
    "get_element":    ("getElement",    ["element_name", "layer", "type"]),
    "rename_element": ("renameElement", ["element_name", "new_name", "layer", "type"]),
    "set_property":   ("setProperty",   ["element_name", "property", "value", "layer", "operation"]),
    "create_element": ("createElement", ["type", "name", "parent", "layer", "feature"]),

    # Reading diagrams, capabilities, requirements, states, scenarios (added 2026-12-18, Claude Opus 5.5)
    "list_diagrams":      ("listDiagrams",     ["layer", "type", "target"]),
    "read_diagram":       ("readDiagram",      ["name"]),
    "read_capability":    ("readCapability",   ["name", "layer"]),
    "read_mission":       ("readMission",      ["name"]),
    "read_requirements":  ("readRequirements", ["query", "element", "module", "limit"]),
    "read_state_machine": ("readStateMachine", ["name", "layer"]),
    "read_scenario":      ("readScenario",     ["name", "layer"]),

    # Data flow diagrams and scenario editing (added 2026-12-18, Claude Opus 5.5)
    "create_data_flow_diagram": ("createDataFlowDiagram", ["name", "functions", "target", "layer", "include_exchanges"]),
    "add_lifeline":             ("addLifeline",           ["scenario", "element"]),
    "add_message":              ("addMessage",            ["scenario", "from", "to", "exchange", "name", "kind", "before_step"]),
    "add_state_or_function":    ("addStateOrFunction",    ["scenario", "lifeline", "element", "before_step"]),
    "add_block":                ("addBlock",              ["scenario", "operator", "first_step", "last_step", "guards", "operand_starts", "lifelines"]),
    "delete_scenario_step":     ("deleteScenarioStep",    ["scenario", "step"]),
    "move_scenario_step":       ("moveScenarioStep",      ["scenario", "step", "before_step"]),
    "remove_from_diagram":      ("removeFromDiagram",     ["diagram", "elements", "mode"]),
    "create_scenario_diagram":  ("createScenarioDiagram", ["scenario", "name"]),

    # NOTE: begin_batch, end_batch, force_end_batch are intercepted by the
    # ControlLayerEngine BEFORE reaching the Executor. No Java mapping needed.
}
