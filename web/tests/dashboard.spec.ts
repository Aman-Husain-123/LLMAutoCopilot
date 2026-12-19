import { expect, test } from "@playwright/test";

test("real inference, audit details, and reviewed feedback", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Routing overview" }),
  ).toBeVisible();
  await expect(page.getByText("Ollama connected")).toBeVisible();
  await page.getByRole("button", { name: "New request" }).click();
  await page.getByLabel("Prompt").fill("Extract the city: I live in Paris.");
  await page.getByLabel("Required fields").fill("city");
  const responsePromise = page.waitForResponse((response) =>
    response.url().endsWith("/v1/completions"),
  );
  await page.getByRole("button", { name: "Run request" }).click();
  const result = await (await responsePromise).json();
  expect(JSON.parse(result.content).city).toBe("Paris");
  await expect(
    page.locator(".result pre").filter({ hasText: "Paris" }),
  ).toBeVisible({ timeout: 120_000 });
  await page.getByRole("button", { name: "Inspect request" }).click();
  const detail = page.getByRole("dialog");
  await expect(
    detail.getByRole("heading", { name: "Inference attempts" }),
  ).toBeVisible();
  await detail.getByLabel("Reviewer").fill("Internal browser test");
  await detail.getByLabel("Suggested tier").selectOption("moderate");
  await detail
    .getByLabel("Reason")
    .fill("Reviewed route and checked the reference response.");
  await detail.getByRole("button", { name: "Save reviewed feedback" }).click();
  await expect(detail.getByText("Reviewed feedback saved.")).toBeVisible();
  const feedback = await (
    await request.get("/api/v1/feedback?approved=true")
  ).json();
  expect(
    feedback.feedback.some(
      (item: { request_id: string }) => item.request_id === result.request_id,
    ),
  ).toBeTruthy();
  await detail.getByRole("button", { name: "Close details" }).click();
  await page.getByRole("button", { name: "Request log" }).click();
  await page.getByLabel("Task filter").selectOption("extraction");
  await expect(
    page.getByRole("button", { name: result.request_id.slice(0, 8) }),
  ).toBeVisible();
});

test("registry, atomic policy editing, and benchmark navigation", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Models", exact: true }).click();
  await expect(page.getByRole("heading", { name: "qwen3:4b" })).toBeVisible();
  await expect(page.getByText("Quality reference")).toBeVisible();
  await page.getByRole("button", { name: "Routing policy" }).click();
  const editor = page.getByLabel("Policy JSON");
  await expect(editor).toBeVisible();
  const base = await (await request.get("/api/v1/routing-config")).json();
  await editor.fill(
    JSON.stringify({ ...base.config, sample_rate: 1 }, null, 2),
  );
  await page.getByRole("button", { name: "Save policy" }).click();
  await expect(
    page.getByText("Policy v" + (base.version + 1), { exact: true }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Playground", exact: true }).click();
  await page.getByLabel("Verification").selectOption("background");
  await page
    .getByLabel("Prompt")
    .fill("Extract the city: The office is in Paris.");
  await page.getByLabel("Required fields").fill("city");
  await page.getByRole("button", { name: "Run request" }).click();
  await page
    .getByRole("button", { name: "Inspect request" })
    .click({ timeout: 120_000 });
  await expect(
    page
      .getByRole("dialog")
      .getByText(/passed|failed|inconclusive|not applicable/),
  ).toBeVisible({ timeout: 120_000 });
  await page.getByRole("button", { name: "Close details" }).click();
  await page.getByRole("button", { name: "Benchmarks", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Live accounting" }),
  ).toBeVisible();
  const benchmark = await (await request.get("/api/v1/benchmark")).json();
  if (benchmark.report) {
    await page.getByLabel("Benchmark policy").selectOption("ML routing");
    const reduction = benchmark.report.reduction_pct;
    if (reduction !== null) {
      await expect(
        page.getByText(reduction.toFixed(1) + "%", { exact: true }),
      ).toBeVisible();
    }
  }
});

test("mobile navigation fits a narrow viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: "Toggle menu" }).click();
  await page.getByRole("button", { name: "Playground", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Routing playground" }),
  ).toBeVisible();
  const fits = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  );
  expect(fits).toBeTruthy();
});
