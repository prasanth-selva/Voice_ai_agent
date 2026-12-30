const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.REPAIRFLOW_CHROMIUM,
  });
  try {
    const baseURL = "http://127.0.0.1:15142";
    for (const path of ["/", "/admin", "/admin/appointments"]) {
      const page = await browser.newPage({
        baseURL,
        viewport: { width: 1440, height: 900 },
      });
      if (path != "/") {
        const login = await page.request.post("/api/auth/login", {
          data: { email: "admin@repairflow.dev", password: "RepairFlow@123" },
        });
        await page.addInitScript(
          (token) => localStorage.setItem("rf_token", token),
          (await login.json()).access_token,
        );
      }
      await page.addInitScript(() => {
        window.shift = 0;
        window.blocked = 0;
        new PerformanceObserver((l) =>
          l.getEntries().forEach((e) => {
            if (!e.hadRecentInput) window.shift += e.value;
          }),
        ).observe({ type: "layout-shift", buffered: true });
        new PerformanceObserver((l) =>
          l
            .getEntries()
            .forEach((e) => (window.blocked += Math.max(0, e.duration - 50))),
        ).observe({ type: "longtask", buffered: true });
      });
      const calls = {};
      page.on("request", (r) => {
        const u = new URL(r.url()).pathname;
        if (u.startsWith("/api/")) calls[u] = (calls[u] || 0) + 1;
      });
      await page.goto(path);
      await page.waitForSelector("h1");
      await page.waitForTimeout(2000);
      console.log(
        path,
        await page.evaluate(() => ({
          heading: document.querySelector("h1").innerText,
          dclMs:
            performance.getEntriesByType("navigation")[0]
              .domContentLoadedEventEnd,
          fcpMs: performance.getEntriesByName("first-contentful-paint")[0]
            ?.startTime,
          layoutShiftSum: window.shift,
          longTaskExcessMs: window.blocked,
        })),
        calls,
      );
      await page.close();
    }
  } finally {
    await browser.close();
  }
})();
