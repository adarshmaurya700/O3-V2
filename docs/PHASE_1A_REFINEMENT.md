# Phase 1A.1 Network Explorer refinement

6 December 2026 · O3 V2

The Overview now shows a compact gateway and backbone preview. The Assets & Network Topology workspace keeps the React Flow map and adds zoom, pan, fit, fullscreen, asset filters, and a contextual evidence inspector. The inspector sits beside the graph on desktop and stacks below it on mobile.

## Map modes and data

- **Topology** shows nine devices and the logical campus backbone in expandable functional zones. Both East and West gateway paths come from the `redundant` edges returned by `/api/topology`. The zones organize assets by function. Physical link discovery and traffic flows are unavailable in the campus model.
- **Service Dependencies** shows all 17 model nodes. Arrows run from providers to the services that rely on them. Dashed edges retain the alternative inputs supplied by the model, including the gateway pair and the climate inputs. Selection emphasizes the actual upstream and downstream paths without drawing shortcut edges.
- **Response Impact** overlays an explicitly captured Horizon preview or an available recorded Horizon result. The 15-, 30-, and 60-second projections use the engine’s predicted values, nominal intervals, and service floors. The inspector labels current simulator health separately and includes independent 60-second readback when the recorded response has one. The captured preview stays in the open console session for its originating run. If no result is available, the view links back to Horizon.
- **Asset evidence** combines modeled asset metadata and current state with alert summaries, related incidents, and paged device telemetry. Samples show simulated event time and actual receipt time separately. Services link to their upstream devices for stored observations. Alert summaries still follow the incident records.

The explorer reads the existing topology, snapshots, telemetry and Horizon output. Approval, response execution, verification and rollback continue through the existing Horizon and Playbooks workflows.

## Design references

- Expandable groups, a navigable canvas, and contextual graph details informed the layout. [Nozomi Networks Guardian graph](https://technicaldocs.nozominetworks.com/guardian/latest/products/n2os/topics/graph/c_n2os_graph.html)
- A compact device inventory, zone filters, and a right-hand asset inspector informed the investigation workflow. [Microsoft Defender for IoT device maps](https://learn.microsoft.com/en-us/azure/defender-for-iot/organizations/how-to-work-with-the-sensor-device-map)
- Directed relationships and a selected service’s upstream and downstream paths informed the dependency view. [Datadog Service Map](https://docs.datadoghq.com/tracing/services/services_map/)

## Screenshots

Chrome captured the comparison against the same isolated analyst-mode SQLite fixture at seed 2027. Desktop captures use 1440 × 960 and mobile captures use 390 × 844. The response image shows an actual Horizon preview for the fixture’s camera case.

**Previous workspace**

![Phase 1A original network workspace](phase-1a-refinement/before-network-workspace.png)

**Zone-based topology**

![Network core with redundant East and West gateway paths and expandable functional zones](phase-1a-refinement/after-topology.png)

**Response Impact**

![Horizon prediction alongside current Video monitoring health and the model interval](phase-1a-refinement/after-response-impact.png)

Additional captures show the other views and the mobile inspector. [Service Dependencies](phase-1a-refinement/after-service-dependencies.png) · [Asset telemetry](phase-1a-refinement/after-asset-telemetry.png) · [Compact Overview](phase-1a-refinement/after-compact-overview.png) · [Mobile topology](phase-1a-refinement/after-mobile-topology.png) · [Mobile dark inspector](phase-1a-refinement/after-mobile-asset-inspector.png)

## Files and verification

- Graph modes, filters and canvas in [topology.tsx](../frontend/app/topology.tsx) and [topology.css](../frontend/app/topology.css).
- Model interpretation and evidence presentation in [network-model.ts](../frontend/app/network-model.ts) and [network-inspector.tsx](../frontend/app/network-inspector.tsx).
- Overview preview in [network-overview.tsx](../frontend/app/network-overview.tsx), [network-overview.css](../frontend/app/network-overview.css) and [overview.tsx](../frontend/app/overview.tsx).
- Route, inventory and forecast integration in [page.tsx](../frontend/app/page.tsx), [operations-views.tsx](../frontend/app/operations-views.tsx), [horizon.tsx](../frontend/app/horizon.tsx), [types.ts](../frontend/app/types.ts) and [enterprise.css](../frontend/app/enterprise.css).
- Browser regression coverage in [console.cjs](../frontend/tests/console.cjs) and [analyst.cjs](../frontend/tests/analyst.cjs).

Run from the V2 repository root using the existing local environment.

```powershell
$env:NEXT_TELEMETRY_DISABLED = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run typecheck
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe browser_check.py
.\.venv\Scripts\python.exe browser_check.py --protected
.\.venv\Scripts\python.exe browser_check.py --analyst
```

- **Build and TypeScript checks passed.** FastAPI served the updated static export on the existing O3-V2 loopback server. [Open Network Explorer](http://127.0.0.1:8027/#network-topology)
- **Backend regression passed, 54 of 54.** The backend source diff is empty.
- **All three Chrome suites passed.** Plain and protected checks covered the two modeled gateway paths, zone expansion, search and filtering, model edge counts, upstream and downstream highlights, alert and telemetry inspection, keyboard selection, zoom, pan, fit and fullscreen. The analyst check compared all three displayed forecast values directly with the engine response, opened a recorded verification readback, and exercised the existing approval and rollback workflow.
- **Visual inspection passed on desktop and mobile.** The mobile check verifies that the React Flow canvas is rendered, a gateway is inside the visible map, and the asset details shortcut moves focus to the inspector. Dark theme was inspected on mobile. The full mobile map uses fit-to-view, with zoom and filtering available for individual devices.

All work stayed in the local O3-V2 checkout.
