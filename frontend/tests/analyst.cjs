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
    await Promise.all([go(analyst.page, "Simulation lab"), go(lead.page, "Investigation")]);
    await analyst.page.getByRole("heading", { name: "Select scenario", exact: true }).waitFor();
    await selectValue(analyst.page, "Select scenario", "camera");
    await selectValue(analyst.page, "Select scenario", "surge");
    const injection = await clickCommand(analyst.page, "/api/inject", "Inject scenario");
    assert.ok(injection.incident?.id, "The synthetic camera scenario must raise a case.");
    const id = injection.incident.id;
    const casePath = "/api/incidents/" + id + "/case";
    const incidentPath = "/api/incidents/" + id;
    assert.equal(Boolean(injection.incident.lease_active), false, "Detection must not apply a control.");
    await go(analyst.page, "Investigation");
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
    await go(lead.page, "Response safety");
    const preview = await clickCommand(lead.page, "/api/foresight/plan", "Preview response");
    assert.ok(preview.plan_id && preview.selected, "The seed-2027 scenario must have a feasible response.");

    const denied = await analyst.page.request.post("/api/foresight/apply", {
      headers: { Origin: origin.origin, "Idempotency-Key": randomUUID() },
      data: { incident_ids: [id], plan_id: preview.plan_id, note: "Unauthorised test approval." },
    });
    assert.equal(denied.status(), 403, "The Analyst must not be able to approve the escalated case.");

    const reason = lead.page.getByRole("textbox", { name: "Decision reason", exact: true });
    await reason.fill(rejectionNote);
    await clickCommand(lead.page, "/api/foresight/reject", "Reject response");
    await reason.waitFor({ state: "hidden" });
    current = (await read(lead.page, incidentPath)).incident;
    assert.equal(Boolean(current.lease_active), false, "A rejected response must not apply a control.");
    await clickCommand(lead.page, "/api/foresight/plan", "Preview response");
    await reason.fill(approvalNote);
    const approval = await clickCommand(lead.page, "/api/foresight/apply", "Approve response");
    assert.equal(typeof approval.verification?.verified, "boolean", "Approval must produce a verification result.");

    const postApproval = (await read(lead.page, incidentPath)).incident;
    if (postApproval.lease_active) {
      await go(lead.page, "Playbooks");
      await clickCommand(lead.page, incidentPath + "/rollback", "Roll back");
    }
    await go(lead.page, "Investigation");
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
    assert.deepEqual([...analyst.errors, ...lead.errors], []);
    console.log("Passed Analyst-to-Lead browser handoff, response decisions, resolution, and shared audit history.");
  } finally {
    await browser.close();
  }
}

run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
