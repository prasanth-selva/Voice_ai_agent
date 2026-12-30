const { chromium } = require("playwright"),
  { default: Axe } = require("@axe-core/playwright"),
  fs = require("fs");
const url = process.env.REPAIRFLOW_BROWSER_URL ?? "http://127.0.0.1:15141",
  phase = process.argv[2],
  dir = "../docs/evidence/" + phase;
fs.mkdirSync(dir, { recursive: true });
(async () => {
  const b = await chromium.launch({
    executablePath: process.env.REPAIRFLOW_CHROMIUM,
  });
  for (const [user, paths] of Object.entries({
    public: ["/", "/login", "/register"],
    customer02: [
      "/app",
      ...[
        "assistant",
        "appointments",
        "profile",
        "waitlist",
        "notifications",
      ].map((x) => "/app/" + x),
    ],
    technician1: [
      "/tech",
      "/tech/schedule",
      "/tech/profile",
      "/tech/notifications",
    ],
    admin: [
      "/admin",
      ...[
        "alerts",
        "appointments",
        "calls",
        "handoffs",
        "knowledge",
        "technicians",
        "system",
        "notifications",
        "settings",
        "analytics",
        "scenarios",
        "waitlist",
      ].map((x) => "/admin/" + x),
    ],
  })) {
    const context = await b.newContext({
      baseURL: url,
      reducedMotion: "reduce",
    });
    const p = await context.newPage();
    p.on("pageerror", (e) => console.log("ERROR", e.message));
    if (user != "public") {
      let token = (
        await (
          await p.request.post("/api/auth/login", {
            data: {
              email: user + "@repairflow.dev",
              password: "RepairFlow@123",
            },
          })
        ).json()
      ).access_token;
      await p.addInitScript((t) => localStorage.setItem("rf_token", t), token);
      if (user == "customer02") {
        let a = await (
          await p.request.get("/api/appointments", {
            headers: { Authorization: "Bearer " + token },
          })
        ).json();
        paths.push("/app/appointments/" + a.items[0].id);
      }
    }
    for (let path of paths) {
      let name = path.split("/").slice(1, 3).join("-") || "landing";
      if (path.startsWith("/app/appointments/")) name = "tracking";
      await p.setViewportSize({ width: 1440, height: 900 });
      await p.goto(path, { waitUntil: "domcontentloaded" });
      await p.waitForSelector("h1", { timeout: 8000 });
      await p
        .locator("main")
        .getByText("Loading…", { exact: true })
        .first()
        .waitFor({ state: "hidden", timeout: 8000 });
      await p.waitForTimeout(450);
      for (const width of phase == "before"
        ? [1440, 390]
        : [1920, 1440, 1280, 1024, 768, 430, 390, 360]) {
        await p.setViewportSize({ width, height: 900 });
        await p.waitForTimeout(80);
        let over = await p.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        );
        let issues = [];
        if (phase != "before" && [1440, 390].includes(width))
          issues = (await new Axe({ page: p }).analyze()).violations.map(
            (v) => [v.id, v.nodes[0].target],
          );
        console.log(
          name,
          width,
          over,
          JSON.stringify(issues),
          await p.locator("h1").first().textContent(),
        );
        await p.screenshot({
          path: dir + "/" + name + "-" + width + ".png",
          fullPage: true,
        });
      }
    }
    await context.close();
  }
  await b.close();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
