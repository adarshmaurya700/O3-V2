const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { chromium } = require("playwright-core");

const analystNote = "Compare the traffic surge with the camera baseline.";
const handoffNote = "Lead review requested before changing camera access.";
const rejectionNote = "Check the affected service before containment.";
const approvalNote = "Evidence and service impact reviewed.";
const resolutionNote = "Checked the simulated response and recorded closure.";

async function read(page, path) {
  const response = await page.request.get(path);
  assert.equal(response.status(), 200, "Expected an authenticated GET " + path);
  return response.json();
}

async function go(page, name) {
  const link = page.getByRole("navigation").getByRole("link", { name, exact: true });
  await link.click();
  await link.and(page.locator('[aria-current="page"]')).waitFor();
}

async function clickCommand(page, path, name) {
  const [response] = await Promise.all([
    page.waitForResponse(
      (candidate) =>
        new URL(candidate.url()).pathname === path && candidate.request().method() === "POST",
      { timeout: 120000 },
    ),
    page.getByRole("button", { name, exact: true }).click(),
  ]);
  const result = await response.json();
  assert.equal(response.status(), 200, path + " failed: " + JSON.stringify(result.detail ?? ""));
  return result;
}

async function requestCommand(page, origin, path, data, status = 200) {
  const response = await page.request.post(path, {
    headers: { Origin: origin.origin, "Idempotency-Key": randomUUID() },
    data,
  });
  assert.equal(response.status(), status, path + " returned an unexpected status.");
  return response.json();
}

function selectValue(page, panelName, value) {
  const panel = page.locator("section").filter({
    has: page.getByRole("heading", { name: panelName, exact: true }),
  });
  return panel.getByRole("combobox").filter({
    has: page.locator(`option[value="${value}"]`),
  }).selectOption(value);
}

async function signIn(browser, origin, role, username, password) {
  assert.ok(username && password, "Set the Analyst and Lead test credentials in the environment.");
  const page = await browser.newPage({
    baseURL: origin.origin,
    viewport: { width: 1440, height: 960 },
  });
  page.setDefaultTimeout(30000);
  const health = await page.request.get("/healthz", { maxRedirects: 0 });
  assert.equal(health.status(), 200, "Expected an O3 V2 health response.");
  assert.equal((await health.json()).project, "O3-V2", "Target must identify itself as O3 V2.");
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  assert.equal((await page.request.get("/api/session")).status(), 401);
  const authorization = "Basic " + Buffer.from(username + ":" + password).toString("base64");
  const signIn = await page.request
    .get("/", { headers: { Authorization: authorization }, maxRedirects: 0 })
    .catch(() => {
      throw new Error("Could not reach the isolated " + role + " sign-in.");
    });
  assert.equal(signIn.status(), 200, "Expected the " + role + " account to sign in.");
  assert.deepEqual(await read(page, "/api/session"), {
    mode: "analyst",
    actor: { role, username },
  });
  await page.goto("/", { waitUntil: "domcontentloaded" });
  await page.getByText(username, { exact: true }).waitFor();
  await page.getByRole("button", { name: "Start stream", exact: true }).waitFor();
  return { page, errors };
}

function checkHistory(events, entries) {
  for (const [event, actor, note] of entries) {
    const row = events.find((item) => item.event === event);
    assert.ok(row, "Missing " + event + " in the shared history.");
    assert.equal(row.details.actor, actor);
    if (note) assert.equal(row.details.note, note);
    assert.match(row.occurred_at, /^\d{4}-\d{2}-\d{2}T.*(?:\+00:00|Z)$/);
    assert.ok(Number.isFinite(Date.parse(row.occurred_at)), "Invalid recorded action time.");
  }
}

async function run() {
  const target = process.argv[2] ?? "";
  assert.ok(/^[1-9]\d{0,4}$/.test(target) && Number(target) <= 65535,
    "Pass the numeric loopback port opened by O3 V2 browser_check.py.");
  const origin = new URL("http://127.0.0.1:" + target);
  const analystUser = process.env.O3V2_ANALYST_USER;
  const leadUser = process.env.O3V2_LEAD_USER;
  const browser = await chromium.launch({
    ...(process.env.O3V2_CHROME ? { executablePath: process.env.O3V2_CHROME } : { channel: "chrome" }),
    args: ["--no-proxy-server"],
  });
  try {
    const [analyst, lead] = await Promise.all([
      signIn(browser, origin, "analyst", analystUser, process.env.O3V2_ANALYST_PASSWORD),
      signIn(browser, origin, "lead", leadUser, process.env.O3V2_LEAD_PASSWORD),
    ]);
    const initial = await read(analyst.page, "/api/snapshot");
    assert.equal(initial.run.seed, 2027, "Use a fresh, isolated run with seed 2027.");
    assert.equal(initial.incidents.length, 0, "Use an isolated run without existing incidents.");
    assert.equal(Boolean(initial.run.running), false, "Start from a paused simulation.");
    await go(analyst.page, "Simulation lab");
    await analyst.page.getByRole("heading", { name: "Select scenario", exact: true }).waitFor();
    await selectValue(analyst.page, "Select scenario", "camera");
    await selectValue(analyst.page, "Select scenario", "surge");
    const injection = await clickCommand(analyst.page, "/api/inject", "Inject scenario");
    assert.ok(injection.incident?.id, "The synthetic camera scenario must raise a case.");
    const id = injection.incident.id;
    const casePath = "/api/incidents/" + id + "/case";
    const incidentPath = "/api/incidents/" + id;
    assert.equal(Boolean(injection.incident.lease_active), false, "Detection must not apply a control.");
    await go(analyst.page, "Incidents");
    await analyst.page.getByRole("button", { name: "Open investigation", exact: true }).click();
    await analyst.page.waitForURL("**/#investigation?incident=" + id + "&run=" + initial.run.id);
    const sharedUrl = analyst.page.url();
    await lead.page.goto(sharedUrl);
    await analyst.page.getByRole("heading", { name: "Case workflow", exact: true }).waitFor();
    await clickCommand(analyst.page, casePath, "Claim case");
    await selectValue(analyst.page, "Case workflow", "threat");
    await clickCommand(analyst.page, casePath, "Save classification");
    const note = analyst.page.getByRole("textbox", { name: "Case note", exact: true });
    await note.fill(analystNote);
    await clickCommand(analyst.page, casePath, "Add note");
    await analyst.page.waitForFunction(
      () => document.querySelector(".case-workflow textarea")?.value === "",
    );
    await note.fill(handoffNote);
    await clickCommand(analyst.page, casePath, "Escalate to lead");

    await lead.page.getByRole("heading", { name: "Case workflow", exact: true }).waitFor();
    await lead.page.getByText(/^escalated$/i).first().waitFor();
    let current = (await read(lead.page, incidentPath)).incident;
    assert.equal(current.case.assignee, leadUser);
    assert.equal(current.case.classification, "threat");
    assert.equal(Boolean(current.lease_active), false, "Escalation must not apply a control.");
    await go(lead.page, "Horizon");
    const preview = await clickCommand(lead.page, "/api/foresight/plan", "Preview response");
    assert.ok(preview.plan_id && preview.selected, "The seed-2027 scenario must have a feasible response.");

    const denied = await analyst.page.request.post("/api/foresight/apply", {
      headers: { Origin: origin.origin, "Idempotency-Key": randomUUID() },
      data: { incident_ids: [id], plan_id: preview.plan_id, note: "Unauthorised test approval." },
    });
    assert.equal(denied.status(), 403, "The Analyst must not be able to approve the escalated case.");

    const reason = lead.page.getByRole("textbox", { name: "Decision reason", exact: true });
    await reason.waitFor();
    await requestCommand(lead.page, origin, "/api/condition", { device: "temp", capacity: 0.99 });
    await reason.waitFor({ state: "hidden" });
    const stale = await requestCommand(lead.page, origin, "/api/foresight/apply", {
      incident_ids: [id], plan_id: preview.plan_id, note: "Stale preview regression check.",
    }, 409);
    assert.match(stale.detail, /response context changed/i);
    assert.equal(stale.interlock.outcome, "blocked");
    assert.equal(stale.interlock.plan_id, preview.plan_id);
    assert.equal(Boolean((await read(lead.page, incidentPath)).incident.lease_active), false);
    await clickCommand(lead.page, "/api/foresight/plan", "Preview response");
    await reason.fill(rejectionNote);
    await clickCommand(lead.page, "/api/foresight/reject", "Reject response");
    await reason.waitFor({ state: "hidden" });
    current = (await read(lead.page, incidentPath)).incident;
    assert.equal(Boolean(current.lease_active), false, "A rejected response must not apply a control.");
    const approvedPreview = await clickCommand(lead.page, "/api/foresight/plan", "Preview response");
    assert.notEqual(approvedPreview.plan_id, preview.plan_id);
    await reason.fill(approvalNote);
    const approval = await clickCommand(lead.page, "/api/foresight/apply", "Approve response");
    assert.equal(typeof approval.verification?.verified, "boolean", "Approval must produce a verification result.");

    const postApproval = (await read(lead.page, incidentPath)).incident;
    if (postApproval.lease_active) {
      await go(lead.page, "Playbooks");
      await clickCommand(lead.page, incidentPath + "/rollback", "Roll back");
    }
    await lead.page.goto(sharedUrl);
    await lead.page.getByRole("textbox", { name: "Case note", exact: true }).fill(resolutionNote);
    await clickCommand(lead.page, casePath, "Resolve case");
    await analyst.page.getByText(/^resolved$/i).first().waitFor();
    const [analystHistory, leadHistory] = await Promise.all([
      read(analyst.page, incidentPath),
      read(lead.page, incidentPath),
    ]);
    assert.deepEqual(analystHistory, leadHistory, "Both accounts must see the same case and history.");
    checkHistory(leadHistory.events, [
      ["case_claimed", analystUser],
      ["case_classified", analystUser],
      ["case_note_added", analystUser, analystNote],
      ["case_escalated", analystUser, handoffNote],
      ["response_rejected", leadUser, rejectionNote],
      ["response_approved", leadUser, approvalNote],
      ["case_resolved", leadUser, resolutionNote],
    ]);
    assert.equal(leadHistory.incident.case.status, "resolved");
    assert.equal(Boolean(leadHistory.incident.lease_active), false);
    const resolvedAt = leadHistory.events.find((event) => event.event === "case_resolved").occurred_at;
    for (const { page } of [analyst, lead]) {
      await page.getByRole("button", { name: "Timeline", exact: true }).click();
      const blocked = page.getByRole("listitem").filter({
        has: page.getByText("Interlock preflight", { exact: true }),
      }).filter({ hasText: /blocked/i });
      await blocked.getByText("Deciding check", { exact: true }).waitFor();
      const verified = page.getByRole("listitem").filter({
        has: page.getByText("Interlock verification", { exact: true }),
      });
      await verified.getByText("Independent verification", { exact: true }).waitFor();
      const entry = page.getByRole("listitem").filter({
        has: page.getByText("case resolved", { exact: true }),
      });
      await entry.getByText(resolutionNote, { exact: true }).waitFor();
      assert.match(await entry.innerText(), /Recorded action time/);
      assert.equal(await entry.locator("time").getAttribute("datetime"), resolvedAt);
    }
    await lead.page.setViewportSize({ width: 390, height: 844 });
    assert.ok(
      await lead.page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 2),
      "The resolved analyst case must fit in the mobile viewport.",
    );
    await lead.page.setViewportSize({ width: 1440, height: 960 });
    await requestCommand(lead.page, origin, "/api/reset", { seed: 2027 });
    const jointCases = [];
    for (const [device, scenario] of [["camera", "surge"], ["light", "failures"]]) {
      const { incident } = await requestCommand(lead.page, origin, "/api/inject", { device, scenario });
      assert.ok(incident?.id);
      const path = "/api/incidents/" + incident.id + "/case";
      const claimed = await requestCommand(lead.page, origin, path, { action: "claim", version: incident.case.version });
      await requestCommand(lead.page, origin, path, {
        action: "classify", version: claimed.case.version, classification: "threat",
      });
      jointCases.push(incident.id);
    }
    const [camera, light] = jointCases;
    await lead.page.goto(new URL("/#horizon?incident=" + camera, origin).href);
    await lead.page.getByRole("checkbox", { name: new RegExp(light) }).check();
    const jointPreview = await clickCommand(lead.page, "/api/foresight/plan", "Preview response");
    assert.equal(jointPreview.evaluated_combinations, 25);
    assert.ok(jointPreview.selected, "The seeded pair must have a feasible plan.");
    for (const seconds of [15, 30, 60]) {
      await lead.page.getByRole("columnheader", { name: seconds + " simulated seconds", exact: true }).first().waitFor();
    }
    await lead.page.getByRole("button", { name: "View response impact", exact: true }).click();
    const explorer = lead.page.getByRole("region", { name: "Network Explorer" });
    const selectedAsset = explorer.getByRole("region", { name: "Selected asset" });
    await explorer.getByRole("button", { name: /^Video monitoring,/ }).click();
    for (const seconds of [15, 30, 60]) {
      await explorer.getByRole("button", { name: seconds + " s", exact: true }).click();
      const evidence = selectedAsset.getByRole("region", { name: "Horizon forecast evidence" });
      await evidence.getByRole("heading", { name: "Horizon · " + seconds + " simulated seconds" }).waitFor();
      const forecastValue = jointPreview.selected.predicted[seconds].services.video_monitor.predicted;
      assert.equal(await evidence.locator(".nx-predicted dd").innerText(), (forecastValue * 100).toFixed(1) + "%");
      await evidence.getByText("Current simulator health", { exact: true }).waitFor();
    }
    const inspection = await read(lead.page, "/api/snapshot");
    assert.ok(inspection.incidents.every((row) => !row.lease_active), "Network inspection must not apply a control.");
    await explorer.getByRole("button", { name: "Open Horizon", exact: true }).click();
    await lead.page.getByRole("checkbox", { name: new RegExp(light) }).check();
    await clickCommand(lead.page, "/api/foresight/plan", "Preview response");
    await reason.fill(approvalNote);
    const joint = await clickCommand(lead.page, "/api/foresight/apply", "Approve response");
    assert.deepEqual(Object.keys(joint.actions).sort(), [...jointCases].sort());
    assert.equal(typeof joint.verification?.verified, "boolean");
    if (joint.verification.verified) {
      await go(lead.page, "Assets & Topology");
      await explorer.getByRole("button", { name: "Response Impact", exact: true }).click();
      const savedForecast = explorer.getByRole("combobox", { name: "Horizon result" });
      await savedForecast.selectOption(joint.group_id);
      await savedForecast.locator("option:checked").filter({ hasText: /^Recorded/ }).waitFor({ state: "attached" });
      await explorer.getByRole("button", { name: "60 s", exact: true }).click();
      await explorer.getByRole("button", { name: /^Video monitoring,/ }).click();
      const recorded = selectedAsset.getByRole("region", { name: "Horizon forecast evidence" });
      await recorded.getByRole("heading", { name: "Horizon · 60 simulated seconds" }).waitFor();
      const readback = recorded.locator("dl > div").filter({ hasText: "Independent 60 s readback" });
      assert.equal(await readback.locator("dd").innerText(),
        (joint.verification.observed_mean_services_60s.video_monitor * 100).toFixed(1) + "%");
      await lead.page.goto(new URL("/#horizon?incident=" + camera, origin).href);
      const rollback = await clickCommand(lead.page, "/api/foresight/groups/" + joint.group_id + "/rollback", "Roll back joint group");
      assert.equal(rollback.rollback.lease_set_restored, true);
    }
    const restored = await read(lead.page, "/api/snapshot");
    assert.ok(restored.incidents.every((incident) => !incident.lease_active), "The joint workflow must leave no test control active.");

    const archivedRun = (await requestCommand(lead.page, origin, "/api/reset", { seed: 2027 })).id;
    const observation = { device: "camera", scenario: "surge" };
    const firstAlertSource = await requestCommand(lead.page, origin, "/api/inject", observation);
    const secondAlertSource = await requestCommand(lead.page, origin, "/api/inject", observation);
    const caseId = firstAlertSource.incident.id;
    assert.equal(secondAlertSource.incident.id, caseId);
    const alerts = await read(lead.page, "/api/alerts");
    assert.equal(alerts.length, 2);
    assert.notEqual(alerts[0].id, alerts[1].id);
    await go(lead.page, "Alerts");
    for (const [index, alert] of alerts.entries()) {
      const queueRow = lead.page.getByRole("row").filter({ hasText: alert.id });
      await queueRow.getByRole("button", { name: caseId, exact: true }).waitFor();
      await queueRow.getByRole("button", { name: "Abnormal traffic volume", exact: true }).click();
      const drawer = lead.page.getByRole("dialog");
      await drawer.getByText("Alert review status", { exact: true }).waitFor();
      await drawer.getByRole("button", { name: "Stored telemetry", exact: true }).click();
      await drawer.getByRole("heading", { name: "Synthetic observation · Window " + (index + 1), exact: true }).waitFor();
      const sample = index ? secondAlertSource.sample : firstAlertSource.sample;
      assert.equal(alert.sample_id, sample);
      const facts = drawer.locator(".soc-facts > div").filter({ hasText: "Sample ID" });
      assert.equal(await facts.locator("dd").innerText(), String(sample));
      if (index === 0) await lead.page.keyboard.press("Escape");
      else await drawer.getByRole("button", { name: "Open related incident" }).click();
      await drawer.waitFor({ state: "hidden" });
    }
    const caseHash = "#investigation?incident=" + caseId + "&run=" + archivedRun;
    await lead.page.waitForURL("**/" + caseHash);
    await lead.page.getByRole("button", { name: "Evidence", exact: true }).click();
    await lead.page.getByRole("link", { name: alerts[0].id, exact: true }).click();
    await lead.page.getByRole("dialog").getByText(alerts[0].id, { exact: false }).waitFor();

    const pagingPage = lead.page;
    await pagingPage.keyboard.press("Escape");
    const archivedCasePath = "/api/incidents/" + caseId;
    const claim = await requestCommand(pagingPage, origin, archivedCasePath + "/case", { action: "claim", version: 0 });
    const archiveNote = "Historical paging marker for the camera case";
    await requestCommand(pagingPage, origin, archivedCasePath + "/case", {
      action: "note", version: claim.case.version, note: archiveNote,
    });
    let flaggedCount = alerts.length;
    for (let attempt = 0; flaggedCount < 27 && attempt < 40; attempt++) {
      const recorded = await requestCommand(pagingPage, origin, "/api/inject", observation);
      if (recorded.incident) flaggedCount++;
    }
    const pastAlerts = await read(pagingPage, "/api/alerts?run=" + archivedRun);
    const target = pastAlerts.at(-1);
    assert.equal(pastAlerts.length, 27);
    const targetSource = await read(pagingPage, "/api/alerts/" + target.id + "?run=" + archivedRun);
    const currentRun = (await requestCommand(pagingPage, origin, "/api/reset", { seed: 2028 })).id;
    await pagingPage.goto("/#alerts");
    const selector = pagingPage.getByRole("combobox", { name: "Investigation run" });
    await selector.locator("option:checked").filter({ hasText: "Current run " + currentRun }).waitFor({ state: "attached" });
    await selector.selectOption(String(archivedRun));
    await pagingPage.getByText("Archived run " + archivedRun + " · Read-only", { exact: true }).waitFor();
    await pagingPage.getByText(pastAlerts[0].id, { exact: true }).waitFor();
    const targetRow = pagingPage.getByRole("row").filter({ hasText: target.id });
    assert.equal(await targetRow.count(), 0);
    await pagingPage.getByRole("button", { name: "Next alert page", exact: true }).click();
    await targetRow.waitFor();
    assert.equal(await pagingPage.getByText(pastAlerts[24].id, { exact: true }).count(), 0);
    await pagingPage.getByRole("button", { name: "Previous alert page", exact: true }).click();
    await pagingPage.getByText(pastAlerts[0].id, { exact: true }).waitFor();
    await pagingPage.getByRole("searchbox", { name: "Search alerts" }).fill(target.id);
    await targetRow.getByRole("button", { name: "Abnormal traffic volume", exact: true }).click();
    const alertHash = "#alerts?alert=" + target.id + "&run=" + archivedRun;
    await pagingPage.waitForURL("**/" + alertHash);
    await pagingPage.reload();
    const historicalDrawer = pagingPage.getByRole("dialog");
    await historicalDrawer.getByRole("button", { name: "Stored telemetry", exact: true }).click();
    await historicalDrawer.getByRole("heading", { name: "Synthetic observation · Window " + targetSource.sample.tick, exact: true }).waitFor();
    await historicalDrawer.getByRole("button", { name: "Open related incident", exact: true }).click();
    await pagingPage.waitForURL("**/" + caseHash);
    await pagingPage.reload();
    await pagingPage.getByRole("heading", { name: "Abnormal traffic volume", exact: true }).waitFor();
    await pagingPage.getByText("Archived run " + archivedRun + " · Read-only", { exact: true }).waitFor();
    for (const name of ["Claim case", "Add note"]) {
      assert.equal(await pagingPage.getByRole("button", { name, exact: true }).count(), 0);
    }
    await pagingPage.getByRole("button", { name: /^Analyst notes\b/ }).click();
    await pagingPage.getByText(archiveNote, { exact: true }).waitFor();
    await pagingPage.getByRole("button", { name: "Response", exact: true }).click();
    await pagingPage.getByRole("heading", { name: "Recorded response", exact: true }).waitFor();
    for (const name of ["Open Horizon", "Open recovery controls"]) {
      assert.equal(await pagingPage.getByRole("button", { name, exact: true }).count(), 0);
    }
    await requestCommand(pagingPage, origin, archivedCasePath + "/case", { action: "note", version: 2, note: "Must stay rejected" }, 404);
    for (const name of ["Incidents", "Log Explorer", "Audit History"]) {
      await go(pagingPage, name);
      await selector.locator("option:checked").filter({ hasText: "Archived run " + archivedRun }).waitFor({ state: "attached" });
    }
    await pagingPage.getByRole("searchbox", { name: "Search audit history" }).fill(archiveNote);
    await pagingPage.getByRole("row").filter({ hasText: caseId }).getByRole("button", { name: caseId }).waitFor();

    await lead.page.goto(sharedUrl);
    await lead.page.getByRole("button", { name: "Timeline", exact: true }).click();
    await lead.page.getByRole("listitem").filter({ has: lead.page.getByText("response approved", { exact: true }) })
      .getByRole("button", { name: "View Horizon response evidence" }).click();
    await lead.page.getByRole("heading", { name: "Horizon response evidence", exact: true }).waitFor();
    await lead.page.getByText(approvedPreview.plan_id, { exact: true }).first().waitFor();
    await lead.page.getByText(/^Verification readback ·/).first().waitFor();
    await lead.page.getByText(/^Rollback evidence ·/).first().waitFor();

    for (const flagged of [false, true]) {
      const gatewayRun = (await requestCommand(lead.page, origin, "/api/reset", { seed: 2027 })).id;
      const gateway = await requestCommand(lead.page, origin, "/api/inject", { device: "gateway", scenario: "integrity" });
      const backup = await requestCommand(lead.page, origin, "/api/inject", {
        device: "standby", scenario: flagged ? "integrity" : "normal",
      });
      const gatewayId = gateway.incident.id;
      const path = "/api/incidents/" + gatewayId;
      await requestCommand(lead.page, origin, path + "/case", { action: "claim", version: 0 });
      await lead.page.goto(new URL("/#investigation?incident=" + gatewayId + "&run=" + gatewayRun, origin).href);
      const investigation = await clickCommand(lead.page, path + "/investigate", "Run read-only investigation");
      const expectedScope = flagged ? [gatewayId, backup.incident.id] : [gatewayId];
      assert.deepEqual(investigation.incident_ids, expectedScope);
      assert.deepEqual(investigation.preview.scenario_snapshot.incident_ids, expectedScope);
      assert.equal(investigation.preview.plan_id, undefined);
      await lead.page.getByRole("heading", { name: "Incident timeline", exact: true }).waitFor();
      await lead.page.getByText("Backup gateway observation", { exact: true }).first().waitFor();
      await lead.page.getByText("Horizon preview requested", { exact: true }).waitFor();
      if (flagged) {
        const [source] = await read(lead.page, "/api/alerts?run=" + gatewayRun + "&device=standby");
        const revised = lead.page.getByRole("listitem").filter({
          has: lead.page.getByText("Investigation plan revised", { exact: true }),
        });
        const link = revised.getByRole("link", { name: "Alert " + source.id, exact: true });
        assert.equal(await link.getAttribute("href"), "#alerts?alert=" + source.id + "&run=" + gatewayRun);
        await revised.getByText("Backup gateway · sample #" + backup.sample + " · Flagged", { exact: true }).waitFor();
      } else {
        assert.equal(await lead.page.getByText("Investigation plan revised", { exact: true }).count(), 0);
        await lead.page.getByText("Backup gateway · sample #" + backup.sample + " · Clear", { exact: true }).first().waitFor();
      }
      const after = await read(lead.page, "/api/snapshot");
      assert.ok(after.incidents.every((row) => !row.lease_active), "Read-only investigation must not apply a control.");
    }
    assert.deepEqual([...analyst.errors, ...lead.errors], []);
    console.log("Passed analyst handoff, archived response evidence, and both read-only gateway investigation paths.");
  } finally {
    await browser.close();
  }
}

run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
