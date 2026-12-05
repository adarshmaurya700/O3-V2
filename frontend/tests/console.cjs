const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function run() {
  const target = process.argv[2] || "";
  assert.ok(/^[1-9]\d{0,4}$/.test(target) && Number(target) <= 65535,
    "Pass the numeric loopback port opened by O3 V2 browser_check.py.");
  const origin = new URL("http://127.0.0.1:" + target);
  const username = process.env.O3V2_BROWSER_USER;
  const password = process.env.O3V2_BROWSER_PASSWORD;
  const browser = await chromium.launch({
    ...(process.env.O3V2_CHROME ? { executablePath: process.env.O3V2_CHROME } : { channel: "chrome" }),
    args: ["--no-proxy-server"],
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1440, height: 960 },
      baseURL: origin.origin,
    });
    page.setDefaultTimeout(45000);
    const health = await page.request.get("/healthz", { maxRedirects: 0 });
    assert.equal(health.status(), 200, "Expected an O3 V2 health response.");
    assert.equal((await health.json()).project, "O3-V2", "Target must identify itself as O3 V2.");
    const errors = [];
    const authorizationChecks = [];
    const challenges = [];
    page.on("pageerror", (error) => errors.push(error.message));
    if (username && password) {
      const credentials = Buffer.from(username + ":" + password).toString("base64");
      const signIn = await page.request.get("/", {
        headers: { Authorization: "Basic " + credentials },
        maxRedirects: 0,
      }).catch(() => {
        throw new Error("Could not reach the evaluator sign-in endpoint.");
      });
      assert.equal(signIn.status(), 200, "The initial Basic sign-in must succeed.");
      const snapshot = await page.request.get("/api/snapshot");
      assert.equal(snapshot.status(), 200, "The session cookie must authorize the next API request.");

      page.on("request", (request) => {
        if (new URL(request.url()).origin === origin.origin) {
          authorizationChecks.push(request.headerValue("authorization").then(
            (header) => header === null,
            () => false,
          ));
        }
      });
      page.on("response", (response) => {
        const url = new URL(response.url());
        if (url.origin === origin.origin && response.status() === 401) {
          challenges.push(url.pathname);
        }
      });
    }
    await page.goto("/", {
      waitUntil: "domcontentloaded",
    });
    const logo = page.getByRole("link", { name: "O3 overview" }).locator("img");
    await logo.evaluate((image) => image.decode());
    assert.notEqual(await logo.evaluate((image) => image.naturalWidth), 0);
    assert.equal(
      await page.locator('link[rel="icon"]').getAttribute("href"),
      "/o3-logo.png",
    );

    const click = (name) =>
      page.getByRole("button", { name, exact: true }).click();
    const go = async (name) => {
      const menu = page.getByRole("button", { name: "Menu", exact: true });
      if (
        (await menu.isVisible()) &&
        (await menu.getAttribute("aria-expanded")) === "false"
      ) {
        await menu.click();
      }
      await page
        .getByRole("navigation")
        .getByRole("link", { name, exact: true })
        .click();
    };
    const select = (name, value) =>
      page.getByRole("combobox", { name, exact: true }).selectOption(value);
    const status = (text) =>
      page.getByRole("status").filter({ hasText: text }).waitFor();

    const sse = page.evaluate(() => new Promise((resolve, reject) => {
      const connection = new EventSource("/api/events");
      const timer = setTimeout(() => {
        connection.close();
        reject(new Error("No advancing SSE snapshots"));
      }, 45000);
      const ticks = [];
      connection.addEventListener("snapshot", (event) => {
        const run = JSON.parse(event.data).run;
        if (!run.running || ticks.at(-1) === run.tick) return;
        ticks.push(run.tick);
        if (ticks.length < 2) return;
        clearTimeout(timer);
        connection.close();
        resolve(ticks);
      });
    }));
    await click("Start stream");
    const ticks = await sse;
    assert.ok(ticks[1] > ticks[0], "Live SSE ticks must advance");
    console.log("Verified advancing browser SSE ticks:", ticks.join(", "));
    await page.locator(".recharts-wrapper").waitFor();
    await click("Pause stream");
    const preview = page.getByRole("region", {
      name: "Network overview",
      exact: true,
    });
    await preview
      .getByRole("button", { name: "Dependencies", exact: true })
      .click();
    await preview
      .getByRole("combobox", { name: "Selected asset" })
      .selectOption("sensor");
    await preview
      .getByRole("button", { name: "Medical monitoring", exact: true })
      .waitFor();
    await go("Simulation lab");
    await click("Create fresh run");
    await status("Command recorded");
    await click("Inject scenario");
    await status("contained");
    await page.getByRole("heading", { name: "Execution timeline" }).waitFor();
    await go("Investigation");
    await page.getByText("probe readback", { exact: true }).waitFor();
    await go("Response safety");
    await page.getByRole("cell", { name: "isolate", exact: true }).waitFor();
    await page.getByText(/of 1,000 service beacons delivered/).waitFor();
    await click("Calculate joint forecast");
    await page.locator(".foresight-summary").waitFor({ timeout: 120000 });
    assert.match(await page.locator(".foresight-summary").innerText(), /o3-foresight-rf-1\.0/);
    await go("Network topology");
    await page.locator(".react-flow__node").first().waitFor();
    assert.equal(await page.locator(".react-flow__node").count(), 17);
    const graphSearch = page.getByRole("textbox", { name: "Search topology" });
    await graphSearch.fill("camera");
    const camera = page.getByRole("button", { name: /^CCTV camera,/ });
    await camera.press("Enter");
    await page
      .getByRole("region", { name: "Selected asset" })
      .getByRole("heading", { name: "CCTV camera" })
      .waitFor();
    await go("Playbooks");
    await click("Roll back");
    await status("rolled back");

    await go("Simulation lab");
    await select("Scenario", "integrity");
    await click("Inject scenario");
    await status("human review");
    await go("Incidents");
    await select("State", "human_review");
    assert.equal(await page.locator("tbody tr").count(), 1);
    await click("Open investigation");
    await page.getByRole("heading", { name: "Incident timeline" }).waitFor();
    await go("ML analytics");
    await page
      .getByRole("cell", { name: "dependency aware", exact: true })
      .waitFor();

    await go("Simulation lab");
    await click("Create fresh run");
    await status("Command recorded");
    await select("Scenario", "unexpected");
    await click("Inject scenario");
    await status("contained");
    await select("Scenario", "normal");
    await go("Playbooks");
    await click("Record simulated remediation");
    await status("contained");
    await go("Simulation lab");
    await select("Scenario", "normal");
    let cleanWindows = 0;
    let latestRecoverySamples = [];
    for (let attempt = 0; attempt < 20 && cleanWindows < 3; attempt += 1) {
      const injection = page.waitForResponse(
        (response) => response.url().includes("/api/inject") && response.request().method() === "POST",
      );
      await click("Inject scenario");
      const recorded = await injection;
      assert.equal(recorded.status(), 200, "The clean recovery sample must be stored.");
      const recoveryState = await page.evaluate(async () => {
        const rows = await fetch("/api/telemetry?device=sensor&limit=500").then((r) => r.json());
        const latest = rows.slice(-3);
        return {
          clean: latest.length === 3 && latest.every((row) => row.flagged === false),
          rows: latest.map((row) => ({ id: row.id, device: row.device, tick: row.tick, flagged: row.flagged, replayed_from: row.replayed_from })),
        };
      });
      latestRecoverySamples = recoveryState.rows;
      cleanWindows = recoveryState.clean ? 3 : 0;
    }
    assert.equal(cleanWindows, 3, "Recovery needs three new, consecutive clean samples: " + JSON.stringify(latestRecoverySamples));
    await go("Playbooks");
    await click("Recover");
    await status("recovered");

    await go("Simulation lab");
    await click("Run Arena suite");
    await page.waitForFunction(
      () => document.querySelector(".arena-panel .lv-pill")?.textContent === "complete",
      null,
      { timeout: 240000 },
    );
    const arenaJob = await page.evaluate(async () =>
      fetch("/api/arena/jobs/latest").then((response) => response.json()),
    );
    assert.equal(arenaJob.result.cases[0].family, "simultaneous_gateway_incidents");
    assert.deepEqual(
      arenaJob.result.cases[0].scenario.events.map((event) => event.device),
      ["gateway", "standby"],
    );
    assert.ok(arenaJob.result.failure_count > 0, "The Arena report should retain measured failures.");
    const failedScenario = arenaJob.result.cases.find((scenario) =>
      Object.values(scenario.strategies).some((strategy) => strategy.failures.length > 0),
    );
    assert.ok(failedScenario, "The quick suite should expose a replayable failure case.");
    await page.locator(".arena-failures summary").click();
    const replayStarted = page.waitForResponse(
      (response) => response.url().endsWith("/replay") && response.request().method() === "POST",
    );
    await page.locator(".arena-case").filter({ hasText: failedScenario.scenario_id })
      .getByRole("button", { name: "Replay exact seed" }).click();
    const replayStartResponse = await replayStarted;
    assert.equal(replayStartResponse.status(), 200);
    const replayStart = await replayStartResponse.json();
    let replayJob;
    const replayDeadline = Date.now() + 120000;
    do {
      const response = await page.request.get(
        "/api/arena/jobs/" + replayStart.id,
        { headers: { "Cache-Control": "no-cache" } },
      );
      replayJob = await response.json();
      if (
        replayJob.status === "complete" &&
        Array.isArray(replayJob.result?.cases) &&
        replayJob.result.cases.length === 1
      ) break;
      await new Promise((resolve) => setTimeout(resolve, 250));
    } while (Date.now() < replayDeadline);
    assert.ok(replayJob.result?.cases?.length === 1, "Replay job did not retain its single scenario: " + JSON.stringify({ id: replayJob.id, status: replayJob.status, suite: replayJob.suite, error: replayJob.error }));
    assert.equal(replayJob.result.cases[0].scenario_sha256, failedScenario.scenario_sha256);

    await page.setViewportSize({ width: 390, height: 844 });
    await go("Overview");
    await page
      .getByRole("heading", { name: "Security Operations Centre" })
      .waitFor();
    const diagram = page.getByRole("region", { name: "Network diagram" });
    assert.ok(
      await diagram.evaluate(
        (element) => element.scrollWidth <= element.clientWidth + 2,
      ),
      "The compact network diagram must fit within the mobile panel.",
    );
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth + 2,
      ),
      "The overview must fit within the mobile viewport.",
    );
    await go("Response safety");
    await page
      .getByRole("heading", { name: "Response engine", exact: true })
      .waitFor();
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth + 2,
      ),
      "The candidate response table must stay within its scroll container.",
    );
    assert.deepEqual(errors, []);
    if (username && password) {
      const checks = await Promise.all(authorizationChecks);
      assert.ok(
        checks.length > 0 && checks.every(Boolean),
        "Browser requests must use the session without an Authorization header.",
      );
      assert.deepEqual(challenges, [], "The browser must receive no further sign-in challenges.");
    }
    console.log(
      "Passed desktop and mobile console checks, including rollback, escalation and recovery.",
    );
  } finally {
    await browser.close();
  }
}

run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
