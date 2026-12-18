package org.capella.mcp.hands.delegators;

import org.capella.mcp.hands.utils.*;

import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.ecore.EEnum;
import org.eclipse.emf.ecore.EEnumLiteral;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.ui.PlatformUI;

public class InterconnectivityDelegator {

    private static void setDefaultComponentExchangeKind(org.polarsys.capella.core.data.fa.ComponentExchange ce) {
        try {
            EStructuralFeature kindF = ce.eClass().getEStructuralFeature("kind");
            if (kindF == null || !(kindF.getEType() instanceof EEnum)) return;
            Object current = ce.eGet(kindF);
            if (current != null && !"UNSET".equals(String.valueOf(current))) return;
            EEnum kindEnum = (EEnum) kindF.getEType();
            String[] preferred = new String[] { "FLOW", "DATA_FLOW", "OPERATION" };
            for (String p : preferred) {
                EEnumLiteral lit = kindEnum.getEEnumLiteral(p);
                if (lit != null) {
                    ce.eSet(kindF, lit.getInstance());
                    return;
                }
            }
            // Fallback: first non-UNSET literal.
            for (EEnumLiteral lit : kindEnum.getELiterals()) {
                if (!"UNSET".equalsIgnoreCase(lit.getName())) {
                    ce.eSet(kindF, lit.getInstance());
                    return;
                }
            }
        } catch (Exception ignored) {
        }
    }


    public String createFunctionalExchange(final String sourceFunctionName,
            final String targetFunctionName, final String exchangeName) {
        return createFunctionalExchange(sourceFunctionName, targetFunctionName, exchangeName, "");
    }

    /**
     * Creates a functional exchange between two functions.
     * (layer option added 2026-12-18, Claude Opus 5.5)
     *
     * @param sourceFunctionName source function name or id
     * @param targetFunctionName target function name or id
     * @param exchangeName       exchange name
     * @param layer              "OA", "SA", "LA" or "PA" to look both functions up in that layer only
     *                           (needed once transitions have copied names into several layers);
     *                           blank keeps the original SA, then LA, then PA search by exact name
     * @return SUCCESS/ERROR text
     */
    public String createFunctionalExchange(final String sourceFunctionName,
            final String targetFunctionName, final String exchangeName, final String layer) {
        try {
            final org.eclipse.sirius.business.api.session.Session session = SessionHelper.getActiveSession();
            if (session == null)
                return "ERROR: No active session.";

            final String[] result = new String[1];
            PlatformUI.getWorkbench().getDisplay().syncExec(() -> {
                try {
                    org.eclipse.emf.transaction.TransactionalEditingDomain domain = session
                            .getTransactionalEditingDomain();
                    ExecutionHelper.executeWithMetrics(domain, "Create Functional Exchange", () -> {
                                    org.polarsys.capella.core.data.capellamodeller.Project project = ModelHelper
                                            .findProject(session);

                                    // Find source and target functions across SA and LA layers
                                    String[] lookupErr = new String[1];
                                    org.polarsys.capella.core.data.fa.AbstractFunction sourceFunc =
                                            findFunction(project, sourceFunctionName, layer, lookupErr);
                                    org.polarsys.capella.core.data.fa.AbstractFunction targetFunc =
                                            findFunction(project, targetFunctionName, layer, lookupErr);
                                    if (lookupErr[0] != null) {
                                        result[0] = lookupErr[0];
                                        return;
                                    }

                                    if (sourceFunc == null) {
                                        result[0] = "ERROR: Source function '" + sourceFunctionName + "' not found.";
                                        return;
                                    }
                                    if (targetFunc == null) {
                                        result[0] = "ERROR: Target function '" + targetFunctionName + "' not found.";
                                        return;
                                    }

                                    // Create output port on source, input port on target
                                    org.polarsys.capella.core.data.fa.FunctionOutputPort fop = ModelHelper
                                            .getOrCreateFunctionOutputPort(sourceFunc,
                                                    "out_" + sourceFunc.getName());
                                    org.polarsys.capella.core.data.fa.FunctionInputPort fip = ModelHelper
                                            .getOrCreateFunctionInputPort(targetFunc,
                                                    "in_" + targetFunc.getName());

                                    // Create the FunctionalExchange
                                    org.polarsys.capella.core.data.fa.FunctionalExchange fe = org.polarsys.capella.core.data.fa.FaFactory.eINSTANCE
                                            .createFunctionalExchange();
                                    fe.setName(exchangeName);
                                    fe.setSource(fop);
                                    fe.setTarget(fip); // Attach the exchange to a suitable parent function
                                    org.eclipse.emf.ecore.EObject parent = sourceFunc.eContainer();
                                    if (parent instanceof org.polarsys.capella.core.data.fa.AbstractFunction) {
                                        ((org.polarsys.capella.core.data.fa.AbstractFunction) parent)
                                                .getOwnedFunctionalExchanges().add(fe);
                                    } else {
                                        // Fallback to Architecture root function
                                        org.polarsys.capella.core.data.ctx.SystemAnalysis sa = ModelHelper
                                                .findSystemAnalysis(project);
                                        org.polarsys.capella.core.data.la.LogicalArchitecture la = ModelHelper
                                                .findLogicalArchitecture(project);
                                        org.polarsys.capella.core.data.pa.PhysicalArchitecture pa = ModelHelper
                                                .findPhysicalArchitecture(project);
                                        if (sourceFunc instanceof org.polarsys.capella.core.data.pa.PhysicalFunction
                                                && pa != null) {
                                            ModelHelper.getRootPhysicalFunction(pa).getOwnedFunctionalExchanges()
                                                    .add(fe);
                                        } else if (sourceFunc instanceof org.polarsys.capella.core.data.la.LogicalFunction
                                                && la != null) {
                                            org.polarsys.capella.core.data.la.LogicalFunctionPkg pkg = (org.polarsys.capella.core.data.la.LogicalFunctionPkg) la
                                                    .getOwnedFunctionPkg();
                                            if (pkg != null && !pkg.getOwnedLogicalFunctions().isEmpty()) {
                                                pkg.getOwnedLogicalFunctions().get(0).getOwnedFunctionalExchanges()
                                                        .add(fe);
                                            }
                                        } else if (sa != null) {
                                            ModelHelper.getRootSystemFunction(sa).getOwnedFunctionalExchanges().add(fe);
                                        }
                                    }

                                    // VISUALIZATION: Add the arrow to diagrams (SAB, LAB, PAB)
                                    // Cache the filtered list once — avoids N repeated AIRD full-scans.
                                    java.util.List<org.eclipse.sirius.diagram.DDiagram> targetDiagrams =
                                        new java.util.ArrayList<>();
                                    for (org.eclipse.sirius.viewpoint.DRepresentation rep :
                                            org.eclipse.sirius.business.api.dialect.DialectManager.INSTANCE
                                                .getAllRepresentations(session)) {
                                        if (rep instanceof org.eclipse.sirius.diagram.DDiagram) {
                                            String rn = rep.getName();
                                            if (rn.contains("SAB") || rn.contains("LAB") || rn.contains("PAB"))
                                                targetDiagrams.add((org.eclipse.sirius.diagram.DDiagram) rep);
                                        }
                                    }
                                    for (org.eclipse.sirius.diagram.DDiagram diag : targetDiagrams) {
                                        try {
                                            DiagramServices.createEdge(session, diag.getName(), fop, fip, fe,
                                                    "Functional Exchange");
                                        } catch (Exception ignored) {
                                        }
                                    }

                                    result[0] = "SUCCESS: Created FunctionalExchange '" + exchangeName
                                            + "' and added to diagrams.";
                    });
                    if (!ExecutionHelper.isDeferSave()) session.save(new org.eclipse.core.runtime.NullProgressMonitor());
                    ExecutionHelper.refreshWorkspace();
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

    public String createComponentExchange(final String sourceComponentName,
            final String targetComponentName, final String exchangeName) {
        return createComponentExchange(sourceComponentName, targetComponentName, exchangeName, "");
    }

    /**
     * @param layer "SA", "LA" or "PA" to look up both endpoints in that layer only
     *              (needed once transitions have copied the same names into several layers);
     *              blank keeps the original LA, then SA, then PA search order.
     */
    public String createComponentExchange(final String sourceComponentName,
            final String targetComponentName, final String exchangeName, final String layer) {
        final String forcedLayer = layer == null ? "" : layer.trim().toUpperCase();
        try {
            final org.eclipse.sirius.business.api.session.Session session = SessionHelper.getActiveSession();
            if (session == null)
                return "ERROR: No active session.";

            final String[] result = new String[1];
            PlatformUI.getWorkbench().getDisplay().syncExec(() -> {
                try {
                    org.eclipse.emf.transaction.TransactionalEditingDomain domain = session
                            .getTransactionalEditingDomain();
                    ExecutionHelper.executeWithMetrics(domain, "Create Component Exchange", () -> {
                                    org.polarsys.capella.core.data.capellamodeller.Project project = ModelHelper
                                            .findProject(session);

                                    // Try SA, LA, and PA layers
                                    org.polarsys.capella.core.data.ctx.SystemAnalysis sa = ModelHelper
                                            .findSystemAnalysis(project);
                                    org.polarsys.capella.core.data.la.LogicalArchitecture la = ModelHelper
                                            .findLogicalArchitecture(project);
                                    org.polarsys.capella.core.data.pa.PhysicalArchitecture pa = ModelHelper
                                            .findPhysicalArchitecture(project);

                                    org.polarsys.capella.core.data.cs.Component srcInSA = (sa == null) ? null
                                            : ModelHelper.findComponentInArchitecture(sa, sourceComponentName);
                                    org.polarsys.capella.core.data.cs.Component tgtInSA = (sa == null) ? null
                                            : ModelHelper.findComponentInArchitecture(sa, targetComponentName);
                                    org.polarsys.capella.core.data.cs.Component srcInLA = (la == null) ? null
                                            : ModelHelper.findComponentInArchitecture(la, sourceComponentName);
                                    org.polarsys.capella.core.data.cs.Component tgtInLA = (la == null) ? null
                                            : ModelHelper.findComponentInArchitecture(la, targetComponentName);
                                    org.polarsys.capella.core.data.cs.Component srcInPA = (pa == null) ? null
                                            : ModelHelper.findComponentInArchitecture(pa, sourceComponentName);
                                    org.polarsys.capella.core.data.cs.Component tgtInPA = (pa == null) ? null
                                            : ModelHelper.findComponentInArchitecture(pa, targetComponentName);

                                    // Choose one architecture layer for BOTH endpoints to avoid cross-layer links.
                                    org.polarsys.capella.core.data.cs.Component srcComp = null;
                                    org.polarsys.capella.core.data.cs.Component tgtComp = null;
                                    if (forcedLayer.equals("SA")) {
                                        srcComp = srcInSA;
                                        tgtComp = tgtInSA;
                                    } else if (forcedLayer.equals("LA")) {
                                        srcComp = srcInLA;
                                        tgtComp = tgtInLA;
                                    } else if (forcedLayer.equals("PA")) {
                                        srcComp = srcInPA;
                                        tgtComp = tgtInPA;
                                    } else if (srcInLA != null || tgtInLA != null) {
                                        srcComp = srcInLA;
                                        tgtComp = tgtInLA;
                                    } else if (srcInSA != null || tgtInSA != null) {
                                        srcComp = srcInSA;
                                        tgtComp = tgtInSA;
                                    } else if (srcInPA != null || tgtInPA != null) {
                                        srcComp = srcInPA;
                                        tgtComp = tgtInPA;
                                    } else {
                                        // Final fallback if nothing is found in architecture roots.
                                        srcComp = ModelHelper.findComponentInProject(project, sourceComponentName);
                                        tgtComp = ModelHelper.findComponentInProject(project, targetComponentName);
                                    }

                                    if (srcComp == null) {
                                        result[0] = "ERROR: Source component '" + sourceComponentName
                                                + "' not found in " + (forcedLayer.isEmpty() ? "selected architecture layer" : forcedLayer) + ".";
                                        return;
                                    }
                                    if (tgtComp == null) {
                                        result[0] = "ERROR: Target component '" + targetComponentName
                                                + "' not found in " + (forcedLayer.isEmpty() ? "selected architecture layer" : forcedLayer) + ".";
                                        return;
                                    }

                                    // Create ports (Use fa package for ComponentPort)
                                    org.polarsys.capella.core.data.fa.ComponentPort srcPort = ModelHelper
                                            .getOrCreateComponentPort(srcComp,
                                                    "port_out_" + sourceComponentName,
                                                    org.polarsys.capella.core.data.fa.ComponentPortKind.FLOW);
                                    org.polarsys.capella.core.data.fa.ComponentPort tgtPort = ModelHelper
                                            .getOrCreateComponentPort(tgtComp,
                                                    "port_in_" + targetComponentName,
                                                    org.polarsys.capella.core.data.fa.ComponentPortKind.FLOW);

                                    // Create ComponentExchange
                                    org.polarsys.capella.core.data.fa.ComponentExchange ce = org.polarsys.capella.core.data.fa.FaFactory.eINSTANCE
                                            .createComponentExchange();
                                    ce.setName(exchangeName);
                                    ce.setSource(srcPort);
                                    ce.setTarget(tgtPort);
                                    // Avoid the common validation warning: "ComponentExchange has an UNSET kind".
                                    setDefaultComponentExchangeKind(ce);

                                    // Attach exchange into a writable containment slot.
                                    boolean attached = ModelHelper.attachToWritableContainment(srcComp, ce);
                                    if (!attached) {
                                        attached = ModelHelper.attachToWritableContainment(tgtComp, ce);
                                    }
                                    if (!attached) {
                                        attached = ModelHelper.attachToWritableContainment(project, ce);
                                    }
                                    if (!attached) {
                                        result[0] = "ERROR: Could not attach ComponentExchange '" + exchangeName
                                                + "' to a writable containment reference.";
                                        return;
                                    }

                                    // VISUALIZATION: cache filtered diagram list once per call
                                    java.util.List<org.eclipse.sirius.diagram.DDiagram> targetDiagrams =
                                        new java.util.ArrayList<>();
                                    for (org.eclipse.sirius.viewpoint.DRepresentation rep :
                                            org.eclipse.sirius.business.api.dialect.DialectManager.INSTANCE
                                                .getAllRepresentations(session)) {
                                        if (rep instanceof org.eclipse.sirius.diagram.DDiagram) {
                                            String rn = rep.getName();
                                            if (rn.contains("SAB") || rn.contains("LAB") || rn.contains("PAB"))
                                                targetDiagrams.add((org.eclipse.sirius.diagram.DDiagram) rep);
                                        }
                                    }
                                    for (org.eclipse.sirius.diagram.DDiagram diag : targetDiagrams) {
                                        try {
                                            DiagramServices.createEdge(session, diag.getName(), srcPort, tgtPort, ce,
                                                    "Component Exchange");
                                        } catch (Exception ignored) {
                                        }
                                    }

                                    result[0] = "SUCCESS: Created ComponentExchange '" + exchangeName
                                            + "' and added to diagrams.";
                    });
                    if (!ExecutionHelper.isDeferSave()) session.save(new org.eclipse.core.runtime.NullProgressMonitor());
                    ExecutionHelper.refreshWorkspace();
                } catch (Exception e) {
                    e.printStackTrace();
                    String msg = e.getMessage();
                    if (msg == null || msg.trim().isEmpty()) {
                        msg = e.getClass().getSimpleName();
                    }
                    result[0] = "ERROR: " + msg;
                }
            });
            return result[0];
        } catch (Exception e) {
            String msg = e.getMessage();
            if (msg == null || msg.trim().isEmpty()) {
                msg = e.getClass().getSimpleName();
            }
            return "ERROR: " + msg;
        }
    }

    public String createPhysicalLink(final String sourceNodeName,
            final String targetNodeName, final String linkName) {
        try {
            final org.eclipse.sirius.business.api.session.Session session = SessionHelper.getActiveSession();
            if (session == null)
                return "ERROR: No active session.";

            final String[] result = new String[1];
            PlatformUI.getWorkbench().getDisplay().syncExec(() -> {
                try {
                    org.eclipse.emf.transaction.TransactionalEditingDomain domain = session
                            .getTransactionalEditingDomain();
                    ExecutionHelper.executeWithMetrics(domain, "Create Physical Link", () -> {
                                    org.polarsys.capella.core.data.capellamodeller.Project project = ModelHelper
                                            .findProject(session);
                                    org.polarsys.capella.core.data.pa.PhysicalArchitecture pa = ModelHelper
                                            .findPhysicalArchitecture(project);
                                    if (pa == null) {
                                        result[0] = "ERROR: Physical Architecture not found.";
                                        return;
                                    }

                                    org.polarsys.capella.core.data.pa.PhysicalComponent srcNode = ModelHelper
                                            .findPhysicalComponentByName(pa, sourceNodeName);
                                    org.polarsys.capella.core.data.pa.PhysicalComponent tgtNode = ModelHelper
                                            .findPhysicalComponentByName(pa, targetNodeName);

                                    if (srcNode == null) {
                                        result[0] = "ERROR: Source Node PC '" + sourceNodeName + "' not found.";
                                        return;
                                    }
                                    if (tgtNode == null) {
                                        result[0] = "ERROR: Target Node PC '" + targetNodeName + "' not found.";
                                        return;
                                    }

                                    // Create PhysicalPorts (implement AbstractPhysicalLinkEnd)
                                    org.polarsys.capella.core.data.cs.PhysicalPort srcPort = org.polarsys.capella.core.data.cs.CsFactory.eINSTANCE
                                            .createPhysicalPort();
                                    srcPort.setName("port_out_" + sourceNodeName + "_" + java.util.UUID.randomUUID().toString().substring(0, 5));
                                    srcNode.getOwnedFeatures().add(srcPort);

                                    org.polarsys.capella.core.data.cs.PhysicalPort tgtPort = org.polarsys.capella.core.data.cs.CsFactory.eINSTANCE
                                            .createPhysicalPort();
                                    tgtPort.setName("port_in_" + targetNodeName + "_" + java.util.UUID.randomUUID().toString().substring(0, 5));
                                    tgtNode.getOwnedFeatures().add(tgtPort);

                                    // Create the PhysicalLink (In Capella 6, PhysicalLink is in CS)
                                    org.polarsys.capella.core.data.cs.PhysicalLink link = org.polarsys.capella.core.data.cs.CsFactory.eINSTANCE
                                            .createPhysicalLink();
                                    link.setName(linkName);
                                    link.getLinkEnds().add(srcPort);
                                    link.getLinkEnds().add(tgtPort);

                                    // PhysicalLinks on a PhysicalComponent are owned at the component level
                                    srcNode.getOwnedPhysicalLinks().add(link);

                                    // VISUALIZATION: cache filtered PAB diagram list once
                                    java.util.List<org.eclipse.sirius.diagram.DDiagram> pabDiagrams =
                                        new java.util.ArrayList<>();
                                    for (org.eclipse.sirius.viewpoint.DRepresentation rep :
                                            org.eclipse.sirius.business.api.dialect.DialectManager.INSTANCE
                                                .getAllRepresentations(session)) {
                                        if (rep instanceof org.eclipse.sirius.diagram.DDiagram
                                                && rep.getName().contains("PAB"))
                                            pabDiagrams.add((org.eclipse.sirius.diagram.DDiagram) rep);
                                    }
                                    for (org.eclipse.sirius.diagram.DDiagram diag : pabDiagrams) {
                                        try {
                                            DiagramServices.createEdge(session, diag.getName(), srcPort, tgtPort,
                                                    link, "Physical Link");
                                        } catch (Exception ignored) {
                                        }
                                    }

                                    result[0] = "SUCCESS: Created PhysicalLink '" + linkName
                                            + "' and added to diagrams.";
                    });
                    if (!ExecutionHelper.isDeferSave()) session.save(new org.eclipse.core.runtime.NullProgressMonitor());
                    ExecutionHelper.refreshWorkspace();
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

    public String allocateFunctionalExchangeToComponentExchange(final String functionalExchangeName,
            final String componentExchangeName) {
        try {
            final org.eclipse.sirius.business.api.session.Session session = SessionHelper.getActiveSession();
            if (session == null)
                return "ERROR: No active session.";

            final String[] result = new String[1];
            PlatformUI.getWorkbench().getDisplay().syncExec(() -> {
                try {
                    org.eclipse.emf.transaction.TransactionalEditingDomain domain = session
                            .getTransactionalEditingDomain();
                    ExecutionHelper.executeWithMetrics(domain, "Allocate FE to CE", () -> {
                                    org.polarsys.capella.core.data.capellamodeller.Project project = ModelHelper
                                            .findProject(session);

                                    // Find the FunctionalExchange by name across all layers
                                    org.polarsys.capella.core.data.fa.FunctionalExchange fe = null;
                                    org.polarsys.capella.core.data.fa.ComponentExchange ce = null;

                                    org.eclipse.emf.common.util.TreeIterator<org.eclipse.emf.ecore.EObject> it = project
                                            .eAllContents();
                                    while (it.hasNext()) {
                                        org.eclipse.emf.ecore.EObject obj = it.next();
                                        if (obj instanceof org.polarsys.capella.core.data.fa.FunctionalExchange) {
                                            org.polarsys.capella.core.data.fa.FunctionalExchange candidate = (org.polarsys.capella.core.data.fa.FunctionalExchange) obj;
                                            if (functionalExchangeName.equals(candidate.getName()))
                                                fe = candidate;
                                        }
                                        if (obj instanceof org.polarsys.capella.core.data.fa.ComponentExchange) {
                                            org.polarsys.capella.core.data.fa.ComponentExchange candidate = (org.polarsys.capella.core.data.fa.ComponentExchange) obj;
                                            if (componentExchangeName.equals(candidate.getName()))
                                                ce = candidate;
                                        }
                                        if (fe != null && ce != null)
                                            break;
                                    }

                                    if (fe == null) {
                                        result[0] = "ERROR: FunctionalExchange '" + functionalExchangeName
                                                + "' not found.";
                                        return;
                                    }
                                    if (ce == null) {
                                        result[0] = "ERROR: ComponentExchange '" + componentExchangeName
                                                + "' not found.";
                                        return;
                                    }

                                    // Create the allocation link
                                    org.polarsys.capella.core.data.fa.ComponentExchangeFunctionalExchangeAllocation alloc = org.polarsys.capella.core.data.fa.FaFactory.eINSTANCE
                                            .createComponentExchangeFunctionalExchangeAllocation();
                                    alloc.setTargetElement(fe);
                                    alloc.setSourceElement(ce);
                                    ce.getOwnedComponentExchangeFunctionalExchangeAllocations().add(alloc);

                                    result[0] = "SUCCESS: Allocated FunctionalExchange '" + functionalExchangeName
                                            + "' to ComponentExchange '" + componentExchangeName + "'.";
                    });
                    if (!ExecutionHelper.isDeferSave()) session.save(new NullProgressMonitor());
                    ExecutionHelper.refreshWorkspace();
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

    /**
     * Finds a function by exact name (or id) for createFunctionalExchange.
     *
     * @param layer blank for the original whole-model search; otherwise only that layer, and the
     *              name must be unique there
     * @param err   receives an ambiguity error, if any
     */
    private static org.polarsys.capella.core.data.fa.AbstractFunction findFunction(
            org.polarsys.capella.core.data.capellamodeller.Project project, String name, String layer, String[] err) {
        if (layer == null || layer.trim().isEmpty()) {
            return ModelHelper.findAbstractFunctionInProject(project, name);
        }
        java.util.List<org.eclipse.emf.ecore.EObject> hits =
                ElementDelegator.find(project, name, layer.trim(), "AbstractFunction");
        if (hits.size() > 1 && err[0] == null) {
            err[0] = "ERROR: '" + name + "' matches several functions in " + layer + ". Pass the id: "
                    + ElementDelegator.listLabels(hits);
        }
        return hits.size() == 1 ? (org.polarsys.capella.core.data.fa.AbstractFunction) hits.get(0) : null;
    }
}
