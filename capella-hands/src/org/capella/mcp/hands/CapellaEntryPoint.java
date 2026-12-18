package org.capella.mcp.hands;

import org.capella.mcp.hands.delegators.*;
import org.capella.mcp.hands.utils.*;
import java.util.List;
import java.util.ArrayList;

public class CapellaEntryPoint {

    private final SystemEngineeringDelegator systemEngineeringDelegator = new SystemEngineeringDelegator();
    private final LogicalArchitectureDelegator logicalArchitectureDelegator = new LogicalArchitectureDelegator();
    private final PhysicalArchitectureDelegator physicalArchitectureDelegator = new PhysicalArchitectureDelegator();
    private final InterconnectivityDelegator interconnectivityDelegator = new InterconnectivityDelegator();
    private final TransitionDelegator transitionDelegator = new TransitionDelegator();
    private final DiagramDelegator diagramDelegator = new DiagramDelegator();
    private final TraceabilityDelegator traceabilityDelegator = new TraceabilityDelegator();
    private final ValidationDelegator validationDelegator = new ValidationDelegator();
    private final ModelCleanupDelegator modelCleanupDelegator = new ModelCleanupDelegator();
    private final ElementDelegator elementDelegator = new ElementDelegator();
    private final DiagramReadDelegator diagramReadDelegator = new DiagramReadDelegator();
    private final ModelReadDelegator modelReadDelegator = new ModelReadDelegator();
    private final ScenarioDelegator scenarioDelegator = new ScenarioDelegator();
    private final DiagramEditDelegator diagramEditDelegator = new DiagramEditDelegator();

    private interface DelegatorCall {
        String call();
    }

    private String timedExecute(String toolName, DelegatorCall delegator) {
        // Reset accumulators before each tool call
        MetricsAccumulator.reset();

        long start = System.currentTimeMillis();
        String result;
        try {
            result = delegator.call();
        } catch (Exception e) {
            result = "ERROR: " + e.getMessage();
        }
        long totalDuration = System.currentTimeMillis() - start;
        
        // Read REAL measurements from the accumulator (nanoTime-based)
        long lockMs  = Math.round(MetricsAccumulator.getLockMs());
        long refreshMs = Math.round(MetricsAccumulator.getRefreshMs());
        long logicMs = Math.round(MetricsAccumulator.getLogicMs());

        // Ensure result is not null to avoid NPE during replacement
        String safeResult = (result != null) ? result : "SUCCESS";

        // Return a structured JSON string
        return String.format("{\"tool\": \"%s\", \"duration_ms\": %d, \"lock_ms\": %d, \"logic_ms\": %d, \"refresh_ms\": %d, \"result\": \"%s\"}", 
            toolName, totalDuration, lockMs, logicMs, refreshMs, safeResult.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"));
    }

    // ── BATCH MODE ────────────────────────────────────────────────────────────
    public String beginBatch() {
        ExecutionHelper.beginBatch();
        return "SUCCESS: BATCH_BEGIN";
    }

    public String endBatch() {
        return ExecutionHelper.endBatch(false);
    }

    public String endBatch(boolean skipRefresh) {
        return ExecutionHelper.endBatch(skipRefresh);
    }

    private static final java.util.Map<String, java.lang.reflect.Method> METHOD_CACHE = new java.util.concurrent.ConcurrentHashMap<>();

    private java.lang.reflect.Method getCachedMethod(String name, Class<?>[] argTypes) throws Exception {
        String key = name + java.util.Arrays.toString(argTypes);
        java.lang.reflect.Method m = METHOD_CACHE.get(key);
        if (m == null) {
            m = this.getClass().getMethod(name, argTypes);
            METHOD_CACHE.put(key, m);
        }
        return m;
    }

    @SuppressWarnings("rawtypes")
    public String executeBatchCalls(java.util.List methodNames, java.util.List allArgs, boolean skipRefresh) {
        List<String> resultsMetadata = new ArrayList<>();
        ExecutionHelper.beginBatch();
        try {
            for (int i = 0; i < methodNames.size(); i++) {
                String methodName = (String) methodNames.get(i);
                java.util.List rawArgs = (java.util.List) allArgs.get(i);
                
                Object[] invokeArgs = new Object[rawArgs.size()];
                Class<?>[] argTypes = new Class<?>[rawArgs.size()];
                for (int j = 0; j < rawArgs.size(); j++) {
                    invokeArgs[j] = rawArgs.get(j) != null ? rawArgs.get(j).toString() : null;
                    argTypes[j] = String.class;
                }
                
                String meta;
                try {
                    java.lang.reflect.Method m = getCachedMethod(methodName, argTypes);
                    Object res = m.invoke(this, invokeArgs);
                    meta = res != null ? res.toString() : "";
                } catch (Exception e) {
                    String errMessage = e.getCause() != null ? e.getCause().getMessage() : e.getMessage();
                    if (errMessage == null) errMessage = "Unknown error";
                    meta = String.format("{\"tool\": \"%s\", \"duration_ms\": 0, \"lock_ms\": 0, \"logic_ms\": 0, \"refresh_ms\": 0, \"result\": \"ERROR: %s\"}",
                            methodName, errMessage.replace("\"", "\\\"").replace("\n", "\\n"));
                }
                resultsMetadata.add(meta);
                
                // Fail-fast if result inside JSON is an error
                if (meta.contains("\"result\": \"ERROR") || meta.contains("\"result\": \"FATAL")) {
                    break;
                }
            }
            // Join JSON array manually to avoid deps
            return "[" + String.join(",", resultsMetadata) + "]";
        } finally {
            ExecutionHelper.endBatch(skipRefresh);
        }
    }

    public String forceEndBatch() {
        return ExecutionHelper.forceEndBatch();
    }

    public String ping() {
        return "Pong from modular Capella Hands! \ud83c\udfaf";
    }

    public String mock_testing_python_testbench() {
        return "SUCCESS: mock_testing_python_testbench";
    }

    public String getModelInfo() {
        org.eclipse.sirius.business.api.session.Session session = SessionHelper.getActiveSession();
        if (session == null)
            return "STATUS: No managed sessions found.\n" + SessionHelper.listOpenSessions();
        return "STATUS: Active session found: " + session.getID() + "\n" + SessionHelper.listOpenSessions();
    }
    
    public String getModelElements() {
        return timedExecute("get_model_elements", () -> {
            java.util.Collection<org.eclipse.sirius.business.api.session.Session> sessions = org.eclipse.sirius.business.api.session.SessionManager.INSTANCE.getSessions();
            if (sessions == null || sessions.isEmpty()) return "ERROR: No active session.";
            org.eclipse.sirius.business.api.session.Session session = sessions.iterator().next();
            
            org.polarsys.capella.core.data.capellamodeller.Project project = ModelHelper.findProject(session);
            if (project == null) return "ERROR: Project not found.";
            
            // Collect SA
            java.util.List<String> saActors = new java.util.ArrayList<>();
            java.util.List<String> saComps = new java.util.ArrayList<>();
            java.util.List<String> saFuncs = new java.util.ArrayList<>();
            java.util.List<String> saFx = new java.util.ArrayList<>();
            java.util.List<String> saCx = new java.util.ArrayList<>();
            java.util.List<String> saAlloc = new java.util.ArrayList<>();
            org.polarsys.capella.core.data.ctx.SystemAnalysis sa = ModelHelper.findSystemAnalysis(project);
            if (sa != null) {
                org.eclipse.emf.common.util.TreeIterator<org.eclipse.emf.ecore.EObject> it = sa.eAllContents();
                while (it.hasNext()) {
                    org.eclipse.emf.ecore.EObject obj = it.next();
                    if (obj instanceof org.polarsys.capella.core.data.ctx.SystemComponent) {
                        org.polarsys.capella.core.data.ctx.SystemComponent sc = (org.polarsys.capella.core.data.ctx.SystemComponent) obj;
                        if (sc.isActor()) saActors.add("\"" + sc.getName() + "\"");
                        else saComps.add("\"" + sc.getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.ctx.SystemFunction) {
                        saFuncs.add("\"" + ((org.polarsys.capella.core.data.ctx.SystemFunction)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.fa.FunctionalExchange) {
                        saFx.add("\"" + ((org.polarsys.capella.core.data.fa.FunctionalExchange)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.fa.ComponentExchange) {
                        saCx.add("\"" + ((org.polarsys.capella.core.data.fa.ComponentExchange)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation) {
                        org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation a = (org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation) obj;
                        if (a.getTargetElement() instanceof org.polarsys.capella.core.data.capellacore.NamedElement && a.getSourceElement() instanceof org.polarsys.capella.core.data.capellacore.NamedElement) {
                            saAlloc.add("\"" + ((org.polarsys.capella.core.data.capellacore.NamedElement)a.getTargetElement()).getName() + "->" + ((org.polarsys.capella.core.data.capellacore.NamedElement)a.getSourceElement()).getName() + "\"");
                        }
                    }
                }
            }
            
            // Collect LA
            java.util.List<String> laComps = new java.util.ArrayList<>();
            java.util.List<String> laFuncs = new java.util.ArrayList<>();
            java.util.List<String> laFx = new java.util.ArrayList<>();
            java.util.List<String> laCx = new java.util.ArrayList<>();
            java.util.List<String> laAlloc = new java.util.ArrayList<>();
            org.polarsys.capella.core.data.la.LogicalArchitecture la = ModelHelper.findLogicalArchitecture(project);
            if (la != null) {
                org.eclipse.emf.common.util.TreeIterator<org.eclipse.emf.ecore.EObject> it = la.eAllContents();
                while (it.hasNext()) {
                    org.eclipse.emf.ecore.EObject obj = it.next();
                    if (obj instanceof org.polarsys.capella.core.data.la.LogicalComponent) {
                        laComps.add("\"" + ((org.polarsys.capella.core.data.la.LogicalComponent)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.la.LogicalFunction) {
                        laFuncs.add("\"" + ((org.polarsys.capella.core.data.la.LogicalFunction)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.fa.FunctionalExchange) {
                        laFx.add("\"" + ((org.polarsys.capella.core.data.fa.FunctionalExchange)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.fa.ComponentExchange) {
                        laCx.add("\"" + ((org.polarsys.capella.core.data.fa.ComponentExchange)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation) {
                        org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation a = (org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation) obj;
                        if (a.getTargetElement() instanceof org.polarsys.capella.core.data.capellacore.NamedElement && a.getSourceElement() instanceof org.polarsys.capella.core.data.capellacore.NamedElement) {
                            laAlloc.add("\"" + ((org.polarsys.capella.core.data.capellacore.NamedElement)a.getTargetElement()).getName() + "->" + ((org.polarsys.capella.core.data.capellacore.NamedElement)a.getSourceElement()).getName() + "\"");
                        }
                    }
                }
            }
            
            // Collect PA
            java.util.List<String> paNodeComps = new java.util.ArrayList<>();
            java.util.List<String> paBehavComps = new java.util.ArrayList<>();
            java.util.List<String> paFuncs = new java.util.ArrayList<>();
            java.util.List<String> paFx = new java.util.ArrayList<>();
            java.util.List<String> paCx = new java.util.ArrayList<>();
            java.util.List<String> paLinks = new java.util.ArrayList<>();
            java.util.List<String> paAlloc = new java.util.ArrayList<>();
            org.polarsys.capella.core.data.pa.PhysicalArchitecture pa = ModelHelper.findPhysicalArchitecture(project);
            if (pa != null) {
                org.eclipse.emf.common.util.TreeIterator<org.eclipse.emf.ecore.EObject> it = pa.eAllContents();
                while (it.hasNext()) {
                    org.eclipse.emf.ecore.EObject obj = it.next();
                    if (obj instanceof org.polarsys.capella.core.data.pa.PhysicalComponent) {
                        org.polarsys.capella.core.data.pa.PhysicalComponent pc = (org.polarsys.capella.core.data.pa.PhysicalComponent) obj;
                        if (pc.getNature() == org.polarsys.capella.core.data.pa.PhysicalComponentNature.NODE) {
                            paNodeComps.add("\"" + pc.getName() + "\"");
                        } else if (pc.getNature() == org.polarsys.capella.core.data.pa.PhysicalComponentNature.BEHAVIOR) {
                            paBehavComps.add("\"" + pc.getName() + "\"");
                        }
                    } else if (obj instanceof org.polarsys.capella.core.data.pa.PhysicalFunction) {
                        paFuncs.add("\"" + ((org.polarsys.capella.core.data.pa.PhysicalFunction)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.fa.FunctionalExchange) {
                        paFx.add("\"" + ((org.polarsys.capella.core.data.fa.FunctionalExchange)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.fa.ComponentExchange) {
                        paCx.add("\"" + ((org.polarsys.capella.core.data.fa.ComponentExchange)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.cs.PhysicalLink) {
                        paLinks.add("\"" + ((org.polarsys.capella.core.data.cs.PhysicalLink)obj).getName() + "\"");
                    } else if (obj instanceof org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation) {
                        org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation a = (org.polarsys.capella.core.data.fa.ComponentFunctionalAllocation) obj;
                        if (a.getTargetElement() instanceof org.polarsys.capella.core.data.capellacore.NamedElement && a.getSourceElement() instanceof org.polarsys.capella.core.data.capellacore.NamedElement) {
                            paAlloc.add("\"" + ((org.polarsys.capella.core.data.capellacore.NamedElement)a.getTargetElement()).getName() + "->" + ((org.polarsys.capella.core.data.capellacore.NamedElement)a.getSourceElement()).getName() + "\"");
                        }
                    }
                }
            }

            // Collect Diagrams
            java.util.List<String> saDiagrams = new java.util.ArrayList<>();
            java.util.List<String> laDiagrams = new java.util.ArrayList<>();
            java.util.List<String> paDiagrams = new java.util.ArrayList<>();
            
            java.util.Collection<org.eclipse.sirius.viewpoint.DRepresentation> representations = org.eclipse.sirius.business.api.dialect.DialectManager.INSTANCE.getAllRepresentations(session);
            for (org.eclipse.sirius.viewpoint.DRepresentation rep : representations) {
                if (rep instanceof org.eclipse.sirius.diagram.DSemanticDiagram) {
                    org.eclipse.sirius.diagram.DSemanticDiagram diagram = (org.eclipse.sirius.diagram.DSemanticDiagram) rep;
                    String dName = diagram.getName();
                    String dType = diagram.getDescription().getName();
                    
                    java.util.List<String> elements = new java.util.ArrayList<>();
                    for (org.eclipse.sirius.diagram.DDiagramElement de : diagram.getDiagramElements()) {
                        if (de.isVisible() && de.getTarget() instanceof org.polarsys.capella.core.data.capellacore.NamedElement) {
                            String targetName = ((org.polarsys.capella.core.data.capellacore.NamedElement) de.getTarget()).getName();
                            if (targetName != null && !targetName.isEmpty() && !elements.contains("\"" + targetName + "\"")) {
                                elements.add("\"" + targetName + "\"");
                            }
                        }
                    }
                    String diagJson = "{" +
                        "\"name\": \"" + dName + "\"," +
                        "\"type\": \"" + dType + "\"," +
                        "\"elements\": [" + String.join(",", elements) + "]" +
                    "}";
                    
                    if (dType.contains("System Architecture Blank") || dType.contains("System Data Flow Blank")) {
                        saDiagrams.add(diagJson);
                    } else if (dType.contains("Logical Architecture Blank") || dType.contains("Logical Data Flow Blank")) {
                        laDiagrams.add(diagJson);
                    } else if (dType.contains("Physical Architecture Blank") || dType.contains("Physical Data Flow Blank")) {
                        paDiagrams.add(diagJson);
                    }
                }
            }

            return "{" +
                "\"SA\": {" +
                    "\"actors\": [" + String.join(",", saActors) + "]," +
                    "\"components\": [" + String.join(",", saComps) + "]," +
                    "\"functions\": [" + String.join(",", saFuncs) + "]," +
                    "\"functional_exchanges\": [" + String.join(",", saFx) + "]," +
                    "\"component_exchanges\": [" + String.join(",", saCx) + "]," +
                    "\"allocations\": [" + String.join(",", saAlloc) + "]," +
                    "\"diagrams\": [" + String.join(",", saDiagrams) + "]" +
                "}," +
                "\"LA\": {" +
                    "\"components\": [" + String.join(",", laComps) + "]," +
                    "\"functions\": [" + String.join(",", laFuncs) + "]," +
                    "\"functional_exchanges\": [" + String.join(",", laFx) + "]," +
                    "\"component_exchanges\": [" + String.join(",", laCx) + "]," +
                    "\"allocations\": [" + String.join(",", laAlloc) + "]," +
                    "\"diagrams\": [" + String.join(",", laDiagrams) + "]" +
                "}," +
                "\"PA\": {" +
                    "\"node_components\": [" + String.join(",", paNodeComps) + "]," +
                    "\"behavior_components\": [" + String.join(",", paBehavComps) + "]," +
                    "\"functions\": [" + String.join(",", paFuncs) + "]," +
                    "\"functional_exchanges\": [" + String.join(",", paFx) + "]," +
                    "\"component_exchanges\": [" + String.join(",", paCx) + "]," +
                    "\"physical_links\": [" + String.join(",", paLinks) + "]," +
                    "\"allocations\": [" + String.join(",", paAlloc) + "]," +
                    "\"diagrams\": [" + String.join(",", paDiagrams) + "]" +
                "}" +
            "}";
        });
    }
    
    public String listOpenSessions() {
        return SessionHelper.listOpenSessions();
    }

    public String openSession(String projectName) {
        return timedExecute("open_session", () -> {
            try {
                SessionHelper.openSession(projectName);
                return "SUCCESS: Session opened for " + projectName;
            } catch (Exception e) {
                return "ERROR: " + e.getMessage();
            }
        });
    }

    public String closeSession(String projectName) {
        return timedExecute("close_session", () -> {
            try {
                SessionHelper.closeSession(projectName);
                return "SUCCESS: Session closed for " + projectName;
            } catch (Exception e) {
                return "ERROR: " + e.getMessage();
            }
        });
    }

    public String createCapellaProject(String projectName) {
        return timedExecute("create_project", () -> {
            final String[] result = new String[1];
            ExecutionHelper.runSafe(() -> {
                try {
                    org.polarsys.capella.core.platform.sirius.ui.project.operations.ProjectSessionCreationHelper helper = new org.polarsys.capella.core.platform.sirius.ui.project.operations.ProjectSessionCreationHelper(
                            true, true);
                    helper.createFullProject(projectName, null, java.util.Collections.emptyList(),
                            org.eclipse.sirius.ui.business.api.viewpoint.ViewpointSelection.getViewpoints("capella"),
                            new org.eclipse.core.runtime.NullProgressMonitor());
                    SessionHelper.setActiveProjectName(projectName);
                    result[0] = "SUCCESS: Project '" + projectName + "' created.";
                    // NOTE: refreshWorkspace() removed — open_session triggers its own refresh,
                    // and createFullProject already writes files to disk synchronously.
                } catch (Exception e) {
                    result[0] = "ERROR: " + e.getMessage();
                }
            });
            return result[0];
        });
    }

    // --- System Engineering ---
    public String createSystemActor(String name) {
        return timedExecute("create_system_actor", () -> systemEngineeringDelegator.createSystemActor(name));
    }

    public String createSystemComponent(String name) {
        return systemEngineeringDelegator.createSystemComponent(name);
    }

    public String createSystemFunction(String name) {
        return timedExecute("create_system_function", () -> systemEngineeringDelegator.createSystemFunction(name));
    }

    public String allocateSystemFunctionToSystemComponent(String functionName, String componentName) {
        return timedExecute("allocate_system_function", () -> systemEngineeringDelegator.allocateSystemFunctionToSystemComponent(functionName, componentName));
    }

    // --- Logical Architecture ---
    public String createLogicalComponent(String name) {
        return timedExecute("create_logical_component", () -> logicalArchitectureDelegator.createLogicalComponent(name));
    }

    public String listLogicalFunctions() {
        return timedExecute("list_logical_functions", () -> logicalArchitectureDelegator.listLogicalFunctions());
    }

    public String allocateLogicalFunctionToLogicalComponent(String functionName, String componentName) {
        return timedExecute("allocate_logical_function", () -> logicalArchitectureDelegator.allocateLogicalFunctionToLogicalComponent(functionName, componentName));
    }

    // --- Physical Architecture ---
    public String createPhysicalComponent(String name) {
        return timedExecute("create_physical_component", () -> physicalArchitectureDelegator.createPhysicalComponent(name));
    }

    public String createPhysicalActor(String name, String logicalActorName, String diagramName) {
        return timedExecute("create_physical_actor", () -> physicalArchitectureDelegator.createPhysicalActor(name, logicalActorName, diagramName));
    }

    public String createNodePC(String diagramName, String parentNodeName, String name) {
        return timedExecute("create_node_pc", () -> physicalArchitectureDelegator.createNodePC(diagramName, parentNodeName, name));
    }

    public String createBehaviourNodePC(String diagramName, String parentNodeName, String name) {
        return timedExecute("create_behaviour_node_pc", () -> physicalArchitectureDelegator.createBehaviourNodePC(diagramName, parentNodeName, name));
    }

    public String deployBehaviorPcToNodePc(String behaviorNodeName, String nodePcName) {
        return timedExecute("deploy_behavior_pc_to_node_pc", () -> physicalArchitectureDelegator.deployBehaviorPcToNodePc(behaviorNodeName, nodePcName));
    }

    public String createPhysicalFunction(String name) {
        return timedExecute("create_physical_function", () -> physicalArchitectureDelegator.createPhysicalFunction(name));
    }

    public String allocatePhysicalFunction(String functionName, String componentName) {
        return timedExecute("allocate_physical_function", () -> physicalArchitectureDelegator.allocatePhysicalFunction(functionName, componentName));
    }

    public String createAndAllocatePhysicalFunction(String functionName, String componentName) {
        return timedExecute("create_and_allocate_physical_function", () -> physicalArchitectureDelegator.createAndAllocatePhysicalFunction(functionName, componentName));
    }

    public String createPaHardwareModule(String diagramName, String nodeName, String behaviourName, String parentNodeName) {
        return timedExecute("create_pa_hardware_module", () -> physicalArchitectureDelegator.createPaHardwareModule(diagramName, nodeName, behaviourName, parentNodeName));
    }

    public String listPhysicalFunctions() {
        return timedExecute("list_physical_functions", () -> physicalArchitectureDelegator.listPhysicalFunctions());
    }

    public String listPhysicalComponents() {
        return timedExecute("list_physical_components", () -> physicalArchitectureDelegator.listPhysicalComponents());
    }

    public String realizeLogicalComponent(String physicalComponentName, String logicalComponentName) {
        return timedExecute("realize_logical_component", () -> physicalArchitectureDelegator.realizeLogicalComponent(physicalComponentName, logicalComponentName));
    }

    // --- Interconnectivity ---
    public String createFunctionalExchange(String sourceFunctionName, String targetFunctionName, String exchangeName) {
        return timedExecute("create_functional_exchange", () -> interconnectivityDelegator.createFunctionalExchange(sourceFunctionName, targetFunctionName, exchangeName));
    }

    public String createComponentExchange(String sourceComponentName, String targetComponentName, String exchangeName) {
        return timedExecute("create_component_exchange", () -> interconnectivityDelegator.createComponentExchange(sourceComponentName, targetComponentName, exchangeName));
    }

    /** layer: SA, LA or PA picks which layer both endpoints are looked up in; blank keeps the old LA-first search. */
    public String createComponentExchange(String sourceComponentName, String targetComponentName, String exchangeName, String layer) {
        return timedExecute("create_component_exchange", () -> interconnectivityDelegator.createComponentExchange(sourceComponentName, targetComponentName, exchangeName, layer));
    }

    public String createPhysicalLink(String sourceNodeName, String targetNodeName, String linkName) {
        return timedExecute("create_physical_link", () -> interconnectivityDelegator.createPhysicalLink(sourceNodeName, targetNodeName, linkName));
    }

    public String allocateFunctionalExchangeToComponentExchange(String functionalExchangeName, String componentExchangeName) {
        return timedExecute("allocate_fx_to_cx", () -> interconnectivityDelegator.allocateFunctionalExchangeToComponentExchange(functionalExchangeName, componentExchangeName));
    }

    // --- Transitions ---
    public String transitionSystemFunctionToLogical(String systemFunctionName) {
        return timedExecute("transition_system_function", () -> transitionDelegator.transitionSystemFunctionToLogical(systemFunctionName));
    }

    public String transitionSystemActorToLogical(String actorName) {
        return timedExecute("transition_system_actor", () -> transitionDelegator.transitionSystemActorToLogical(actorName));
    }

    public String transitionEntireLayer(String direction) {
        return timedExecute("transition_entire_layer", () -> transitionDelegator.transitionEntireLayer(direction));
    }

    public String transitionLogicalActorToPhysical(String actorName) {
        return timedExecute("transition_logical_actor_to_physical", () -> transitionDelegator.transitionLogicalActorToPhysical(actorName));
    }

    // --- Diagrams ---
    public String refreshOpenDiagrams() {
        return timedExecute("refresh_diagrams", () -> diagramDelegator.refreshOpenDiagrams());
    }

    public String createLogicalArchitectureBlank(String diagramName) {
        return timedExecute("create_lab_blank", () -> diagramDelegator.createLogicalArchitectureBlank(diagramName));
    }

    public String createLabDiagram(String diagramName, String targetComponentNames) {
        return timedExecute("create_lab_diagram", () -> diagramDelegator.createLabDiagram(diagramName, targetComponentNames));
    }

    public String createSabDiagram(String diagramName, String targetComponentName) {
        return timedExecute("create_sab_diagram", () -> diagramDelegator.createSabDiagram(diagramName, targetComponentName));
    }

    public String createPabDiagram(String diagramName, String targetNodeNames) {
        return timedExecute("create_pab_diagram", () -> diagramDelegator.createPabDiagram(diagramName, targetNodeNames));
    }

    public String createDiagram(String diagramName, String viewpointName, String representationName) {
        return timedExecute("create_diagram", () -> diagramDelegator.createDiagram(diagramName, viewpointName, representationName));
    }

    public String refreshDiagram(String diagramName) {
        return timedExecute("refresh_diagram", () -> diagramDelegator.refreshDiagram(diagramName));
    }

    public String createPhysicalArchitectureBlank(String diagramName) {
        return timedExecute("create_pab_blank", () -> diagramDelegator.createPabDiagram(diagramName, ""));
    }

    // --- Traceability (validation hygiene) ---
    public String createCapability(String name) {
        return timedExecute("create_capability", () -> traceabilityDelegator.createCapability(name));
    }

    public String involveActorInCapability(String capabilityName, String actorName) {
        return timedExecute("involve_actor_in_capability", () -> traceabilityDelegator.involve_actor_in_capability(capabilityName, actorName));
    }

    public String setComponentExchangeKind(String exchangeName, String kindLiteral) {
        return timedExecute("set_component_exchange_kind", () -> traceabilityDelegator.set_component_exchange_kind(exchangeName, kindLiteral));
    }

    public String createMission(String name, String capabilityName) {
        return timedExecute("create_mission", () -> traceabilityDelegator.create_mission(name, capabilityName));
    }

    /**
     * Original two-argument form, kept for existing callers. Now creates an exchange scenario
     * through {@link ScenarioDelegator} (the old implementation used a factory method that does
     * not exist and a scenario kind the ES diagram rejects).
     */
    public String createScenario(String capabilityName, String scenarioName) {
        return createScenario(capabilityName, scenarioName, "", "");
    }

    // --- High-level workflows ---
    public String setupSaLayer(String actors, String functions, String exchanges) {
        return timedExecute("setup_sa_layer", () -> systemEngineeringDelegator.setupSaLayer(actors, functions, exchanges));
    }

    public String validateModel() {
        return validateModel("");
    }

    public String validateModel(String layer) {
        return timedExecute("validate_model", () -> validationDelegator.validateModel(layer));
    }

    // ── Model Cleanup (Security-Scoped) ───────────────────────────────────────

    /**
     * Permanently deletes an element ONLY if it is an orphan (zero connections).
     * The Java backend enforces this rule — the LLM cannot override it.
     */
    public String deleteOrphanedElement(String elementName) {
        return timedExecute("delete_orphaned_element",
            () -> modelCleanupDelegator.deleteOrphanedElement(elementName));
    }

    /**
     * Soft-deletes an element by renaming it with a [DEPRECATED] prefix and
     * moving it to a "Deprecated" sub-package. Never permanently destructive.
     */
    public String markAsDeprecated(String elementName) {
        return timedExecute("mark_as_deprecated",
            () -> modelCleanupDelegator.markAsDeprecated(elementName));
    }

    // ── Generic element access (added 2026-12-14, Claude Opus 5.5) ─────────────

    public String getElement(String key, String layer, String type) {
        return timedExecute("get_element", () -> elementDelegator.getElement(key, layer, type));
    }

    public String findElements(String query, String layer, String type) {
        return timedExecute("find_elements", () -> elementDelegator.findElements(query, layer, type));
    }

    public String renameElement(String key, String newName, String layer, String type) {
        return timedExecute("rename_element", () -> elementDelegator.renameElement(key, newName, layer, type));
    }

    public String setProperty(String key, String property, String value, String layer, String operation) {
        return timedExecute("set_property", () -> elementDelegator.setProperty(key, property, value, layer, operation));
    }

    public String createElement(String type, String name, String parent, String layer, String feature) {
        return timedExecute("create_element", () -> elementDelegator.createElement(type, name, parent, layer, feature));
    }

    // --- Diagram, model and scenario reading/editing (added 2026-12-18, Claude Opus 5.5) ---

    /** Lists diagrams, filtered by layer, diagram type/code and owner. */
    public String listDiagrams(String layer, String type, String target) {
        return timedExecute("list_diagrams", () -> diagramReadDelegator.listDiagrams(layer, type, target));
    }

    /** Reads which elements and edges a diagram shows. */
    public String readDiagram(String name) {
        return timedExecute("read_diagram", () -> diagramReadDelegator.readDiagram(name));
    }

    /** Reads a capability with its missions, actors, functions, chains, scenarios and requirements. */
    public String readCapability(String name, String layer) {
        return timedExecute("read_capability", () -> modelReadDelegator.readCapability(name, layer));
    }

    /** Reads a mission with its capabilities and actors. */
    public String readMission(String name) {
        return timedExecute("read_mission", () -> modelReadDelegator.readMission(name));
    }

    /** Reads requirements with their attributes and trace links. */
    public String readRequirements(String query, String element, String module, String limit) {
        return timedExecute("read_requirements", () -> modelReadDelegator.readRequirements(query, element, module, limit));
    }

    /** Reads a state machine's regions, states/modes and transitions. */
    public String readStateMachine(String name, String layer) {
        return timedExecute("read_state_machine", () -> modelReadDelegator.readStateMachine(name, layer));
    }

    /** Reads a scenario's lifelines and ordered steps. */
    public String readScenario(String name, String layer) {
        return timedExecute("read_scenario", () -> modelReadDelegator.readScenario(name, layer));
    }

    /** Creates a functional exchange, looking the functions up in one layer. */
    public String createFunctionalExchange(String sourceFunctionName, String targetFunctionName, String exchangeName,
            String layer) {
        return timedExecute("create_functional_exchange", () -> interconnectivityDelegator
                .createFunctionalExchange(sourceFunctionName, targetFunctionName, exchangeName, layer));
    }

    /** Creates or extends a data flow diagram (SDFB/LDFB/PDFB/OAIB). */
    public String createDataFlowDiagram(String name, String functions, String target, String layer,
            String includeExchanges) {
        return timedExecute("create_data_flow_diagram", () -> diagramDelegator
                .createDataFlowDiagram(name, functions, target, layer, includeExchanges));
    }

    /** Creates a scenario of a given kind under a capability. */
    public String createScenario(String capability, String name, String kind, String layer) {
        return timedExecute("create_scenario", () -> scenarioDelegator.createScenario(capability, name, kind, layer));
    }

    /** Adds a lifeline to a scenario. */
    public String addLifeline(String scenario, String element) {
        return timedExecute("add_lifeline", () -> scenarioDelegator.addLifeline(scenario, element));
    }

    /** Adds a message between two lifelines of a scenario. */
    public String addMessage(String scenario, String from, String to, String exchange, String name, String kind,
            String beforeStep) {
        return timedExecute("add_message", () -> scenarioDelegator.addMessage(scenario, from, to, exchange, name, kind,
                beforeStep));
    }

    /** Puts a state/mode or function on a scenario lifeline. */
    public String addStateOrFunction(String scenario, String lifeline, String element, String beforeStep) {
        return timedExecute("add_state_or_function",
                () -> scenarioDelegator.addStateOrFunction(scenario, lifeline, element, beforeStep));
    }

    /** Wraps scenario steps in an alt/opt/loop/par... block. */
    public String addBlock(String scenario, String operator, String firstStep, String lastStep, String guards,
            String operandStarts, String lifelines) {
        return timedExecute("add_block", () -> scenarioDelegator.addBlock(scenario, operator, firstStep, lastStep,
                guards, operandStarts, lifelines));
    }

    /** Deletes one step from a scenario. */
    public String deleteScenarioStep(String scenario, String step) {
        return timedExecute("delete_scenario_step", () -> scenarioDelegator.deleteScenarioStep(scenario, step));
    }

    /** Moves a scenario step before another step. */
    public String moveScenarioStep(String scenario, String step, String beforeStep) {
        return timedExecute("move_scenario_step", () -> scenarioDelegator.moveScenarioStep(scenario, step, beforeStep));
    }

    /** Removes, hides or reveals elements on a diagram without changing the model. */
    public String removeFromDiagram(String diagram, String elements, String mode) {
        return timedExecute("remove_from_diagram", () -> diagramEditDelegator.removeFromDiagram(diagram, elements, mode));
    }

    /** Creates (or refreshes and opens) a scenario's diagram. */
    public String createScenarioDiagram(String scenario, String name) {
        return timedExecute("create_scenario_diagram", () -> scenarioDelegator.createScenarioDiagram(scenario, name));
    }
}
