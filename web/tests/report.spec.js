import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";
const ready = async (page) => {
  await expect(page.locator(".kpis")).toBeVisible();
  await expect(page.locator("[aria-busy=false]")).toBeVisible();
};
const checkWidth = async (page) =>
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(page.viewportSize().width + 1);
test("snapshot, navigation, stress test, reports and themes", async ({
  page,
}, testInfo) => {
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const response = page.waitForResponse(
    (r) => r.url().includes("/api/v1/replay") && r.ok(),
  );
  await page.goto("/");
  const result = await (await response).json();
  await ready(page);
  await expect(page.locator(".detail .marks")).toBeVisible();
  await expect(page.getByText("Loading profile…")).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready);
  await checkWidth(page);
  await page.screenshot({
    path: process.env.CAPTURE
      ? "../docs/overview.png"
      : testInfo.outputPath("overview.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: /Use .* theme/ }).click();
  await page.screenshot({
    path: testInfo.outputPath("alternate.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: /Use .* theme/ }).click();
  const graph = page.locator(".history .plot");
  await graph.hover();
  await expect(graph.locator(".tooltip")).toBeVisible();
  await graph.click();
  await page.getByRole("button", { name: "Show baseline" }).click();
  await expect(
    page.getByRole("button", { name: "Hide baseline" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Records" }).click();
  await expect(page.locator("tbody tr")).toHaveCount(
    Math.min(12, result.rows.length),
  );
  await page.locator("th button").nth(1).click();
  await page.locator("tbody tr button").first().click();
  await ready(page);
  await page.getByRole("button", { name: "Method", exact: true }).click();
  await expect(page.getByText("Forecast check")).toBeVisible();
  await page.locator("nav button").first().click();
  const level = page.locator("#level"),
    old = await level.inputValue();
  const changed = page.waitForResponse(
    (r) => r.url().includes("/api/v1/replay") && r.ok(),
  );
  await level.press("ArrowRight");
  const scenario = await (await changed).json();
  await ready(page);
  expect(await level.inputValue()).not.toEqual(old);
  expect(scenario.level ?? scenario.capacity_mw).toBe(
    Number(await level.inputValue()),
  );
  const last = scenario.rows.at(-1).date,
    first = scenario.rows.at(-5).date;
  await page.getByRole("button", { name: "Date range" }).click();
  await page.getByLabel("From", { exact: true }).fill(first);
  await page.getByLabel("Through", { exact: true }).fill(last);
  const filtered = page.waitForResponse(
    (r) => r.url().includes("/api/v1/replay") && r.ok(),
  );
  await page.getByRole("button", { name: "Apply dates" }).click();
  const slice = await (await filtered).json();
  expect(slice.rows).toHaveLength(5);
  await ready(page);
  for (const ext of ["csv", "pdf"]) {
    await page.getByRole("button", { name: "Export", exact: true }).click();
    const dl = page.waitForEvent("download");
    await page
      .getByText(ext === "csv" ? "Filtered CSV" : "PDF brief", { exact: true })
      .click();
    const file = await dl;
    const path = testInfo.outputPath("selection." + ext);
    await file.saveAs(path);
    const bytes = await readFile(path);
    if (ext === "pdf") {
      expect(bytes.toString("ascii", 0, 4)).toBe("%PDF");
      expect(bytes.length).toBeGreaterThan(1400);
    } else {
      const lines = bytes.toString().trim().split(/\r?\n/);
      expect(lines.length).toBe(6);
      for (let i = 0; i < 5; i++) {
        expect(lines[i + 1]).toContain(slice.rows[i].date);
        expect(lines[i + 1]).toContain(
          String(slice.rows[i].actual ?? slice.rows[i].actual_mw),
        );
      }
    }
  }
  await page.getByRole("button", { name: "Reset", exact: true }).click();
  await ready(page);
  await expect(page.locator(".toast")).toHaveCount(0);
  for (const width of [390, 820, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await page.waitForTimeout(180);
    await checkWidth(page);
    if (width === 390)
      await page.screenshot({
        path: process.env.CAPTURE
          ? "../docs/mobile.png"
          : testInfo.outputPath("mobile.png"),
        fullPage: true,
      });
  }
  expect(errors).toEqual([]);
});
test("recovers from a failed replay", async ({ page }) => {
  await page.route(
    "**/api/v1/replay*",
    (route) => route.fulfill({ status: 503, body: "unavailable" }),
    { times: 1 },
  );
  await page.goto("/");
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByRole("button", { name: "Retry" }).click();
  await ready(page);
});
test("matches release paths, warning reversals and forecast data", async ({
  page,
}) => {
  const pending = page.waitForResponse(
    (r) => r.url().includes("/api/v1/replay") && r.ok(),
  );
  await page.goto("/");
  const d = await (await pending).json();
  await ready(page);
  const cases = page.locator(".cases button");
  const frame = await page.locator(".slope").boundingBox();
  const line = await page.locator(".slope polyline").boundingBox();
  expect(line.width).toBeGreaterThan(frame.width * 0.65);
  expect(line.height).toBeGreaterThan(frame.height * 0.6);
  await expect(cases).toHaveCount(d.summary.flips);
  const selected = d.rows.filter((r) => r.flipped)[0];
  await cases.first().click();
  await expect(page.getByLabel("Selected observation")).toHaveValue(
    selected.date,
  );
  await expect(page.locator(".pathKey b")).toHaveText(
    selected.third < d.level ? "Warning added" : "Warning lifted",
  );
  await page.locator(".dot").last().focus();
  await expect(page.getByRole("tooltip")).toContainText(
    Math.abs(selected.third).toFixed(4),
  );
  await page.locator(".dot").last().press("Escape");
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await page.setViewportSize({ width: 320, height: 780 });
  await page.locator(".dot").first().focus();
  await checkWidth(page);
  await expect(page.getByRole("tooltip")).toContainText(
    Math.abs(selected.actual).toFixed(4),
  );
  const req = page.waitForResponse(
    (r) => r.url().includes("/api/v1/replay") && r.ok(),
  );
  await page.locator("#level").press("Home");
  const change = await (await req).json();
  await ready(page);
  await expect(cases).toHaveCount(change.summary.flips);
  expect(change.rows.map((r) => r.forecast)).toEqual(
    d.rows.map((r) => r.forecast),
  );
  const gdp = page.waitForResponse(
    (r) => r.url().includes("/api/v1/replay") && r.ok(),
  );
  const era = page.getByRole("button", { name: "GDP era only" });
  await era.click();
  const filtered = await (await gdp).json();
  await ready(page);
  expect(filtered.rows).toEqual(
    change.rows.filter((r) => r.date >= "1991-12-31"),
  );
  await expect(era).toHaveAttribute("aria-pressed", "true");
  await checkWidth(page);
});

test("checks all KPI values, keyboard navigation and a single observation against the API", async ({
  page,
}) => {
  const replay = () =>
    page
      .waitForResponse((r) => r.url().includes("/api/v1/replay") && r.ok())
      .then((r) => r.json());
  const num = (x, n = 0) =>
    x.toLocaleString("en-US", {
      minimumFractionDigits: n,
      maximumFractionDigits: n,
    });
  const cards = (d) => {
    const s = d.summary,
      coverage = num(s.coverage * 100, 1) + "%";
    return [
      num(s.flips) + " / " + num(s.n),
      num(s.mean_abs_revision, 2) + " pp",
      num(s.mae, 2) + " pp",
      coverage,
    ];
  };
  const verify = async (d) => {
    await ready(page);
    await expect(page.locator(".stat strong")).toHaveText(cards(d));
    await expect(page.locator(".detail .marks")).toBeVisible();
    expect(await page.locator("main").innerText()).not.toMatch(
      /NaN|undefined|Infinity/,
    );
  };
  const start = replay();
  await page.goto("/");
  const initial = await start;
  await verify(initial);
  const graph = page.locator(".history .plot");
  const picker = page.getByLabel("Selected observation", { exact: true });
  await picker.selectOption(initial.rows[0].date);
  await graph.focus();
  await graph.press("ArrowRight");
  await graph.press("Enter");
  await expect(picker).toHaveValue(initial.rows[1].date);

  const end = replay();
  await page.locator("#level").press("End");
  const response = await end;
  await verify(response);

  const target = response.rows.at(-1);
  await page.getByRole("button", { name: "Date range" }).click();
  await page.getByLabel("Range start", { exact: true }).press("End");
  await expect(page.getByLabel("From", { exact: true })).toHaveValue(
    await page.getByLabel("Through", { exact: true }).inputValue(),
  );
  await page.getByLabel("From", { exact: true }).fill(target.date);
  await page.getByLabel("Through", { exact: true }).fill(target.date);
  const single = replay();
  await page.getByRole("button", { name: "Apply dates" }).click();
  const result = await single;
  expect(result.rows).toHaveLength(1);
  await verify(result);

  await expect(
    page.getByRole("button", { name: "Next observation" }),
  ).toBeDisabled();
  await expect(
    page.getByRole("button", { name: "Previous observation" }),
  ).toBeDisabled();
  await graph.focus();
  await graph.press("ArrowLeft");
  await expect(graph.locator(".tooltip")).toBeVisible();
  await page.getByRole("button", { name: "Records" }).click();
  await expect(page.locator("tbody tr")).toHaveCount(1);
});
