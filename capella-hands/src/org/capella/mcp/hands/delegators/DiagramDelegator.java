package org.capella.mcp.hands.delegators;

import org.capella.mcp.hands.diagram.DiagramDescriptionResolver;
import org.capella.mcp.hands.diagram.LabDiagramBuilder;
import org.capella.mcp.hands.diagram.SabDiagramBuilder;
import org.capella.mcp.hands.diagram.PabDiagramBuilder;
import org.capella.mcp.hands.utils.DiagramHelper;
import org.capella.mcp.hands.utils.DiagramServices;
import org.capella.mcp.hands.utils.ExecutionHelper;
import org.capella.mcp.hands.utils.MetricsAccumulator;
import org.capella.mcp.hands.utils.ModelHelper;
import org.capella.mcp.hands.utils.SessionHelper;
import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.viewpoint.description.RepresentationDescription;
import org.eclipse.ui.PlatformUI;

/**
 * Thin coordinator for all diagram-related MCP tools.
 *
 * <p>Each public method validates preconditions, resolves the Sirius description
 * via {@link DiagramDescriptionResolver}, then delegates all population logic to
 * the appropriate Builder class ({@link LabDiagramBuilder}, {@link SabDiagramBuilder},
 * {@link PabDiagramBuilder}).</p>
 *
 * <p>No diagram-population logic lives here — this class is intentionally kept
 * short so that adding a new diagram type only requires a new Builder, not
 * changes to this file.</p>
 */
public class DiagramDelegator {

    // ── Refresh ───────────────────────────────────────────────────────────────

    /** Refreshes all open diagrams, auto-healing any PAB diagrams first. */
    public String refreshOpenDiagrams() {
        Session session = SessionHelper.getActiveSession();
        if (session == null) return "ERROR: No active session.";

        try {
            // Auto-heal PAB diagrams so they nest behaviours into nodes even if
            // the user created the PAB before all deployments were defined.
            for (org.eclipse.sirius.viewpoint.DRepresentation rep :
                    org.eclipse.sirius.business.api.dialect.DialectManager.INSTANCE
                        .getAllRepresentations(session)) {
                if (rep != null && rep.getName() != null && rep.getName().contains("PAB")) {
                    createPabDiagram(rep.getName(), "");
                }
            }
        } catch (Exception ignored) { }

        DiagramHelper.refreshAll(session);
        return "SUCCESS: Refresh triggered.";
    }

    // ── LAB ───────────────────────────────────────────────────────────────────

    /** Convenience overload — creates a LAB with automatic component discovery. */
    public String createLogicalArchitectureBlank(String diagramName) {
        return createLabDiagram(diagramName, "");
    }

    /** Creates (or re-populates) a Logical Architecture Blank diagram. */
    public String createLabDiagram(String diagramName, String targetComponentNames) {
        try {
            Session session = SessionHelper.getActiveSession();
            if (session == null) return "ERROR: No active session.";

            final String[] result = new String[1];
            ExecutionHelper.runSafe(() -> {
                try {
                    org.polarsys.capella.core.data.capellamodeller.Project project =
                        ModelHelper.findProject(session);
                    org.polarsys.capella.core.data.la.LogicalArchitecture la =
                        ModelHelper.findLogicalArchitecture(project);

                    DiagramDescriptionResolver.Result rd =
                        DiagramDescriptionResolver.resolveForLab(session, la);
                    if (rd.isError()) { result[0] = rd.error; return; }

                    result[0] = new LabDiagramBuilder(
                        session, la, rd.root, rd.description, diagramName, targetComponentNames
                    ).build();
                } catch (Exception e) {
                    e.printStackTrace();
                    result[0] = "ERROR: " + e.getMessage();
                }
            });
            return result[0];
        } catch (Exception e) {
            return "ERROR: " + e.getMessage();
        }
    }

    // ── SAB ───────────────────────────────────────────────────────────────────

    /** Creates (or re-populates) a System Architecture Blank diagram. */
    public String createSabDiagram(String diagramName, String targetComponentName) {
        try {
            Session session = SessionHelper.getActiveSession();
            if (session == null) return "ERROR: No active session.";

            final String[] result = new String[1];
            ExecutionHelper.runSafe(() -> {
                try {
                    org.polarsys.capella.core.data.capellamodeller.Project project =
                        ModelHelper.findProject(session);
                    org.polarsys.capella.core.data.ctx.SystemAnalysis sa =
                        ModelHelper.findSystemAnalysis(project);

                    DiagramDescriptionResolver.Result rd =
                        DiagramDescriptionResolver.resolveForSab(session, sa, project);
                    if (rd.isError()) { result[0] = rd.error; return; }

                    result[0] = new SabDiagramBuilder(
                        session, sa, rd.root, rd.description, diagramName, targetComponentName
                    ).build();
                } catch (Exception e) {
                    result[0] = "ERROR: " + e.getMessage();
                }
            });
            return result[0];
        } catch (Exception e) {
            return "ERROR: " + e.getMessage();
        }
    }

    // ── PAB ───────────────────────────────────────────────────────────────────

    /** Creates (or re-populates) a Physical Architecture Blank diagram. */
    public String createPabDiagram(String diagramName, String targetNodeNames) {
        try {
            Session session = SessionHelper.getActiveSession();
            if (session == null) return "ERROR: No active session.";

            final String[] result = new String[1];
            ExecutionHelper.runSafe(() -> {
                try {
                    org.polarsys.capella.core.data.capellamodeller.Project project =
                        ModelHelper.findProject(session);
                    org.polarsys.capella.core.data.pa.PhysicalArchitecture pa =
                        ModelHelper.findPhysicalArchitecture(project);

                    DiagramDescriptionResolver.Result rd =
                        DiagramDescriptionResolver.resolveForPab(session, pa, project);
                    if (rd.isError()) { result[0] = rd.error; return; }

                    result[0] = new PabDiagramBuilder(
                        session, pa, rd.root, rd.description, diagramName, targetNodeNames
                    ).build();
                } catch (Exception e) {
                    e.printStackTrace();
                    result[0] = "ERROR: " + e.getMessage();
                }
            });
            return result[0];
        } catch (Exception e) {
            return "ERROR: " + e.getMessage();
        }
    }

    // ── Generic diagram creation ───────────────────────────────────────────────

    /** Creates a bare diagram shell for any viewpoint/representation name. */
    public String createDiagram(String diagramName, String viewpointName, String representationName) {
        try {
            Session session = SessionHelper.getActiveSession();
            if (session == null) return "ERROR: No active session.";

            final String[] result = new String[1];
            ExecutionHelper.runSafe(() -> {
                try {
                    org.polarsys.capella.core.data.capellamodeller.Project project =
                        ModelHelper.findProject(session);
                    EObject targetRoot = resolveGenericRoot(project, viewpointName);

                    RepresentationDescription desc =
                        DiagramHelper.findDescription(session, targetRoot, representationName);
                    if (desc == null) {
                        SessionHelper.activateViewpoint(session, viewpointName);
                        desc = DiagramHelper.findDescription(session, targetRoot, representationName);
                    }
                    if (desc == null) {
                        result[0] = "ERROR: Could not find " + representationName + " description.";
                        return;
                    }

                    final RepresentationDescription finalDesc = desc;
                    final EObject finalRoot = targetRoot;
                    org.polarsys.capella.common.ef.ExecutionManagerRegistry.getInstance()
                        .getExecutionManager(session.getTransactionalEditingDomain())
                        .execute(new org.polarsys.capella.common.ef.command.AbstractCommand() {
                            @Override public void run() {
                                DiagramHelper.createDiagram(session, finalRoot, finalDesc, diagramName);
                                try {
                                    if (!ExecutionHelper.isDeferSave()) session.save(new NullProgressMonitor());
                                } catch (Exception ignored) { }
                            }
                            @Override public boolean isReadOnly() { return false; }
                        });
                    result[0] = "SUCCESS: Created diagram '" + diagramName + "'";
                } catch (Exception e) {
                    result[0] = "ERROR: " + e.getMessage();
                }
            });
            return result[0];
        } catch (Exception e) {
            return "ERROR: " + e.getMessage();
        }
    }

    // ── Data flow diagrams (added 2026-12-18, Claude Opus 5.5) ─────────────────

    /** Data flow diagram description per layer. */
    private static final java.util.Map<String, String> DATA_FLOW_DESCRIPTIONS = new java.util.HashMap<>();
    static {
        DATA_FLOW_DESCRIPTIONS.put("OA", "Operational Activity Interaction Blank");
        DATA_FLOW_DESCRIPTIONS.put("SA", "System Data Flow Blank");
        DATA_FLOW_DESCRIPTIONS.put("LA", "Logical Data Flow Blank");
        DATA_FLOW_DESCRIPTIONS.put("PA", "Physical Data Flow Blank");
    }

    /**
     * Creates a data flow diagram (SDFB in SA; LDFB, PDFB or OAIB in the other layers) showing the
     * given functions and the functional exchanges between them, or adds to an existing one.
     *
     * <p>If a diagram with the given name exists, it is extended: its own owner and layer are used
     * (so functions added to a capability's diagram are involved in that capability, as Capella's
     * Insert tool does), the existing layout is kept, and with no functions given only the missing
     * exchanges between the functions already shown are added.</p>
     *
     * @param diagramName      diagram name; blank gives "[SDFB] &lt;owner name&gt;"
     * @param functionNames    function names or ids, separated by commas or new lines. Blank: for a new
     *                         diagram, the capability's involved functions or all leaf functions under the
     *                         owner; for an existing diagram, none (exchanges only)
     * @param targetName       owner of a new diagram: a function or capability name/id; blank uses the
     *                         layer's root function. Ignored for an existing diagram
     * @param layer            OA, SA (default), LA or PA; for an existing diagram, taken from the diagram
     * @param includeExchanges "false" to leave exchanges out; anything else shows them
     * @return SUCCESS/ERROR text
     */
    public String createDataFlowDiagram(String diagramName, String functionNames, String targetName,
            String layer, String includeExchanges) {
        Session session = SessionHelper.getActiveSession();
        if (session == null) return "ERROR: No active session.";
        final String[] result = new String[1];
        ExecutionHelper.runSafe(() -> {
            try {
                org.polarsys.capella.core.data.capellamodeller.Project project = ModelHelper.findProject(session);
                String note = "";

                // ── An existing diagram decides its own owner and layer ──
                org.eclipse.sirius.diagram.DDiagram existing = ElementDelegator.isBlank(diagramName) ? null
                        : org.capella.mcp.hands.utils.DiagramServices.getAbstractDDiagram(session, diagramName.trim());
                String lyr;
                EObject target;
                if (existing != null) {
                    String existingDesc = DiagramReadDelegator.descriptionName(existing.getDescription());
                    lyr = null;
                    for (java.util.Map.Entry<String, String> e : DATA_FLOW_DESCRIPTIONS.entrySet()) {
                        if (e.getValue().equals(existingDesc)) lyr = e.getKey();
                    }
                    if (lyr == null) {
                        result[0] = "ERROR: '" + diagramName.trim() + "' is a " + existingDesc
                                + ", not a data flow diagram. This tool only creates or adds to data flow diagrams.";
                        return;
                    }
                    target = existing instanceof org.eclipse.sirius.diagram.DSemanticDiagram
                            ? ((org.eclipse.sirius.diagram.DSemanticDiagram) existing).getTarget() : null;
                    if (target == null) { result[0] = "ERROR: '" + diagramName.trim() + "' has no owner."; return; }
                    if (!ElementDelegator.isBlank(targetName) && !targetName.trim().equals(ModelQuery.name(target))
                            && !targetName.trim().equals(ElementDelegator.idOf(target))) {
                        note = " (The diagram belongs to " + ElementDelegator.label(target) + "; target was ignored.)";
                    }
                } else {
                    lyr = ElementDelegator.isBlank(layer) ? "SA" : layer.trim().toUpperCase();
                    if (!DATA_FLOW_DESCRIPTIONS.containsKey(lyr)) { result[0] = "ERROR: layer must be OA, SA, LA or PA."; return; }
                    EObject layerRoot = ElementDelegator.layerRoot(project, lyr);
                    if (layerRoot == null) { result[0] = "ERROR: Layer " + lyr + " not found."; return; }
                    if (ElementDelegator.isBlank(targetName)) {
                        target = rootFunction(layerRoot);
                        if (target == null) { result[0] = "ERROR: No root function in " + lyr + "."; return; }
                    } else {
                        EObject[] found = new EObject[1];
                        String err = ElementDelegator.resolveOne(project, targetName.trim(), lyr, "", found);
                        if (err != null) { result[0] = err; return; }
                        target = found[0];
                        if (!ElementDelegator.isOfType(target, "AbstractFunction")
                                && !ElementDelegator.isOfType(target, "AbstractCapability")) {
                            result[0] = "ERROR: A data flow diagram belongs to a function or a capability, not a "
                                    + target.eClass().getName() + ".";
                            return;
                        }
                    }
                }
                String descName = DATA_FLOW_DESCRIPTIONS.get(lyr);

                // ── Functions to show ──
                java.util.List<EObject> functions = new java.util.ArrayList<>();
                if (ElementDelegator.isBlank(functionNames)) {
                    if (existing == null) {
                        if (ElementDelegator.isOfType(target, "AbstractCapability")) {
                            functions.addAll(ModelQuery.refs(target, "involvedAbstractFunctions"));
                        } else {
                            for (EObject o : ElementDelegator.iterate(target)) {
                                if (o != target && ElementDelegator.isOfType(o, "AbstractFunction")
                                        && ModelQuery.refs(o, "ownedFunctions").isEmpty()) functions.add(o);
                            }
                        }
                        if (functions.isEmpty()) {
                            result[0] = "ERROR: No functions to show. Pass function names.";
                            return;
                        }
                    }
                } else {
                    java.util.List<String> errors = new java.util.ArrayList<>();
                    for (String n : functionNames.split("[,\\n]")) {
                        if (n.trim().isEmpty()) continue;
                        EObject[] found = new EObject[1];
                        String err = ElementDelegator.resolveOne(project, n.trim(), lyr, "AbstractFunction", found);
                        if (err != null) errors.add(err.replaceFirst("^ERROR: ", ""));
                        else if (!ElementDelegator.isOfType(found[0], "AbstractFunction"))
                            errors.add(ElementDelegator.label(found[0]) + " is not a function");
                        else if (!functions.contains(found[0])) functions.add(found[0]);
                    }
                    if (!errors.isEmpty()) { result[0] = "ERROR: " + String.join(" | ", errors); return; }
                }

                RepresentationDescription desc = existing != null ? existing.getDescription()
                        : DiagramHelper.findDescription(session, target, descName);
                if (desc == null) {
                    result[0] = "ERROR: '" + descName + "' is not available on " + ElementDelegator.label(target)
                            + ". Check the viewpoint is active.";
                    return;
                }
                String name = ElementDelegator.isBlank(diagramName)
                        ? "[" + DiagramReadDelegator.code(descName) + "] " + ModelQuery.name(target)
                        : diagramName.trim();
                boolean exchanges = !"false".equalsIgnoreCase(includeExchanges == null ? "" : includeExchanges.trim());
                result[0] = new org.capella.mcp.hands.diagram.DataFlowDiagramBuilder(
                        session, target, desc, name, functions, exchanges).build() + note;
            } catch (Exception e) {
                e.printStackTrace();
                result[0] = "ERROR: " + ElementDelegator.msg(e);
            }
        });
        return result[0];
    }

    /** The layer's root function: the first function in its function package. */
    private static EObject rootFunction(EObject layerRoot) {
        EObject pkg = ModelQuery.ref(layerRoot, "ownedFunctionPkg");
        if (pkg == null) return null;
        for (EObject c : pkg.eContents()) {
            if (ElementDelegator.isOfType(c, "AbstractFunction")) return c;
        }
        return null;
    }

    // ── Refresh a named diagram ────────────────────────────────────────────────

    /** Forces a refresh of a specific diagram by name. */
    public String refreshDiagram(String diagramName) {
        try {
            Session session = SessionHelper.getActiveSession();
            if (session == null) return "ERROR: No active session.";

            final String[] result = new String[1];
            PlatformUI.getWorkbench().getDisplay().syncExec(() -> {
                try {
                    org.eclipse.sirius.diagram.DDiagram diagram =
                        DiagramServices.getAbstractDDiagram(session, diagramName);
                    if (diagram == null) {
                        result[0] = "ERROR: Diagram '" + diagramName + "' not found.";
                        return;
                    }

                    // UNIVERSAL SMART REFRESH: If this is an ARCADIA blank diagram, 
                    // use the dedicated builders to perform an incremental update.
                    if (diagram.getDescription() != null) {
                        String descName = diagram.getDescription().getName();
                        if ("Logical Architecture Blank".equals(descName)) {
                            result[0] = createLabDiagram(diagramName, "");
                            return;
                        } else if ("System Architecture Blank".equals(descName)) {
                            result[0] = createSabDiagram(diagramName, "");
                            return;
                        } else if ("Physical Architecture Blank".equals(descName)) {
                            result[0] = createPabDiagram(diagramName, "");
                            return;
                        }
                    }

                    // Fallback for generic diagrams or simple refresh
                    org.polarsys.capella.common.ef.ExecutionManagerRegistry.getInstance()
                        .getExecutionManager(session.getTransactionalEditingDomain())
                        .execute(new org.polarsys.capella.common.ef.command.AbstractCommand() {
                            @Override public void run() {
                                long t0 = System.nanoTime();
                                org.eclipse.sirius.business.api.dialect.DialectManager.INSTANCE
                                    .refresh(diagram, new NullProgressMonitor());
                                MetricsAccumulator.addRefreshNanos(System.nanoTime() - t0);
                                DiagramServices.visualizeExistingExchanges(session, diagramName);
                                try {
                                    if (!ExecutionHelper.isDeferSave()) session.save(new NullProgressMonitor());
                                } catch (Exception ignored) { }
                            }
                            @Override public boolean isReadOnly() { return false; }
                        });
                    result[0] = "SUCCESS: Refreshed diagram '" + diagramName + "'.";
                } catch (Exception e) {
                    result[0] = "ERROR: " + e.getMessage();
                }
            });
            return result[0];
        } catch (Exception e) {
            return "ERROR: " + e.getMessage();
        }
    }

    // ── Private helpers ───────────────────────────────────────────────────────

    /** Returns the correct model root for a generic diagram creation request. */
    private EObject resolveGenericRoot(
            org.polarsys.capella.core.data.capellamodeller.Project project,
            String viewpointName) {
        if ("Logical Architecture".equals(viewpointName)) {
            return ModelHelper.getOrCreateLogicalPkg(ModelHelper.findLogicalArchitecture(project));
        }
        return ModelHelper.getOrCreatePhysicalPkg(ModelHelper.findPhysicalArchitecture(project));
    }
}
