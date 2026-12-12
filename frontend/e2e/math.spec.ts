import { test, expect } from "@playwright/test";

test("LabFlow renders inline and display math, keeping literal code after reload", async ({
  page,
  request,
}) => {
  test.skip(
    (
      await request.get("/api/labflow/meta", { headers: { "X-LabFlow": "1" } })
    ).status() === 404,
    "Standalone LATTICE install",
  );
  await page.goto("/#labflow");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await input.fill(
    "实测要点\n\n- **专才自身准确率**：10/16 任务 $\\ge 0.80$，`$x$`\n\n\\[x^2+y^2=z^2\\]",
  );
  await input.press("Enter");
  const answer = page.locator("article.lf-agent");
  await expect(answer.locator("li .katex-html")).toContainText("≥");
  await expect(answer.locator(".katex-display")).toBeVisible();
  await expect(answer.locator("code")).toHaveText("$x$");
  await page.reload();
  await expect(answer.locator(".katex")).toHaveCount(2);
  await expect(answer.locator(".katex-error")).toHaveCount(0);
});
