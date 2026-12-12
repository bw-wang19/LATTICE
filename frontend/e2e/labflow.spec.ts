import { test, expect } from "@playwright/test";
import type { Meta } from "../src/labflow/api";

test.beforeEach(async ({ request }) => {
  test.skip(
    (
      await request.get("/api/labflow/meta", { headers: { "X-LabFlow": "1" } })
    ).status() === 404,
    "Standalone LATTICE install",
  );
});

test("concurrent chats keep their own progress, drafts and stop buttons", async ({
  page,
}) => {
  await page.goto("/#labflow");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  const stop = page.getByRole("button", { name: "停止本轮" });
  const planner = page.getByRole("button", { name: /Planner 运行时/ });
  const start = page.getByRole("button", { name: "新建对话" });
  const first = page.getByRole("button", { name: /请等待，分析第一组数据/ });
  const second = page.getByRole("button", { name: /讨论第二组数据/ });
  const progress = page.getByRole("status", { name: "本轮状态" });
  const timer = page.getByRole("timer", { name: "本轮耗时" });
  async function setPlanner(model: string, effort: string) {
    await planner.click();
    const picker = page.getByRole("dialog", { name: "选择 Planner" });
    await picker
      .getByRole("combobox", { name: "模型", exact: true })
      .selectOption(model);
    await picker
      .getByRole("combobox", { name: "推理强度" })
      .selectOption(effort);
    await page.keyboard.press("Escape");
  }
  await setPlanner("sonnet", "high");
  await input.fill("请等待，分析第一组数据");
  await input.press("Enter");
  await expect(first).toContainText("运行中");
  await expect(progress).toContainText("Planner");
  await expect(progress).toContainText("思考");
  await expect(progress).toContainText("Claude Sonnet");
  await expect(progress).toContainText("推理强度 高");
  await expect(planner).toBeDisabled();
  await expect(timer).toHaveText(/^\d\d:\d\d$/);
  await expect(timer).not.toHaveText(await timer.innerText());
  await page.reload();
  expect(await timer.innerText()).not.toBe("00:00");
  await expect(start).toBeEnabled();
  await start.click();
  await expect(timer).toHaveCount(0);
  await expect(input).toHaveValue("");
  await expect(page.getByText("1 个对话在后台运行")).toBeVisible();
  await page.reload();
  await expect(page.getByText("今天想研究什么？")).toBeVisible();
  await setPlanner("haiku", "low");
  await input.fill("讨论第二组数据");
  await input.press("Enter");
  await expect(page.getByRole("article")).toContainText("讨论第二组数据");
  await page.reload();
  await expect(page.getByRole("article")).toContainText("讨论第二组数据");
  await expect(first).toContainText("运行中");
  await expect(second).toHaveAttribute("aria-current", "page");

  await input.fill("请等待，继续处理第二组");
  await input.press("Enter");
  await expect(stop).toBeEnabled();
  await expect(progress).toContainText("Claude Haiku");
  await expect(progress).toContainText("推理强度 低");
  await input.fill("第二组草稿");
  await first.click();
  await expect(first).toHaveAttribute("aria-current", "page");
  await expect(progress).toContainText("Claude Sonnet");
  expect(await timer.innerText()).not.toBe("00:00");
  await expect(input).toHaveValue("");
  await input.fill("第一组草稿");
  await second.click();
  await expect(input).toHaveValue("第二组草稿");
  await first.click();
  await expect(input).toHaveValue("第一组草稿");
  await stop.click();
  await expect(first).toContainText("已停止");
  await expect(timer).toHaveCount(0);
  await expect(second).toContainText("运行中");
  await setPlanner("opus", "medium");
  await expect(planner).toContainText("Claude Opus");
  await second.click();
  await expect(progress).toContainText("Claude Haiku");
  await expect(input).toHaveValue("第二组草稿");
  await expect(stop).toBeEnabled();
  await stop.click();
  await expect(second).toContainText("已停止");
});

test("mobile progress follows the active runtime without restarting the turn clock", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  // Exercise the snapshot fallback used when a proxy closes the event stream.
  await page.route("**/api/labflow/*/chats/*/events?*", (route) =>
    route.fulfill({ status: 404 }),
  );
  // Simulate a long turn and a delegated job without waiting an hour or
  // depending on how quickly the fixture executes a real delegation.
  await page.route("**/api/labflow/*/messages", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        elapsed_ms: 3723000,
        active_model: "",
        active_effort: "",
      },
    });
  });
  const longModel = "local/" + "custom".repeat(16);
  let delegated = false;
  await page.route("**/api/labflow/*/chats/*?progress=1", async (route) => {
    const response = await route.fetch();
    const row = await response.json();
    await route.fulfill({
      response,
      json: delegated
        ? {
            ...row,
            active_role: "executor",
            active_model: longModel,
            active_effort: "xhigh",
            stage: "正在运行实验",
          }
        : { ...row, active_model: "", active_effort: "" },
    });
  });
  await page.goto("/#labflow");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await input.fill("请等待，检查模型切换");
  await input.press("Enter");
  const progress = page.getByRole("status", { name: "本轮状态" });
  await expect(progress).toContainText("运行时默认");
  delegated = true;
  await expect(progress).toContainText("Executor");
  await expect(progress).toContainText("正在运行实验");
  await expect(progress).toContainText(longModel);
  await expect(progress).toContainText("推理强度 极高");
  const timer = page.getByRole("timer", { name: "本轮耗时" });
  await expect(timer).toHaveText(/^1:02:\d\d$/);
  await expect(timer).toBeInViewport({ ratio: 1 });
  await expect(progress).toBeInViewport({ ratio: 1 });
  await page.getByRole("button", { name: "停止本轮" }).click();
  await expect(timer).toHaveCount(0);
});

test("approval gates work and live role output stays ordered across reloads", async ({
  page,
}) => {
  await page.goto("/#labflow");
  const permission = page.getByRole("button", {
    name: "权限设置",
    exact: true,
  });
  await expect(permission).toContainText("自动派工");
  await permission.click();
  await page.getByRole("radio", { name: "每次确认" }).click();
  await expect(permission).toContainText("每次确认");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  const approval = page.getByRole("region", { name: "派工确认" });
  const output = page.locator("article.lf-agent");
  const executor = page.locator('article.lf-agent[data-role="executor"]');
  const events = page.waitForResponse((r) =>
    r.url().includes("/events?started="),
  );
  await input.fill("流式运行示例");
  await input.press("Enter");
  expect((await events).headers()["content-type"]).toContain(
    "application/x-ndjson",
  );
  await expect(approval).toContainText("将样例计数写入 result.csv");
  await expect(approval).toContainText("保留样例原始数据");
  await expect(output.locator("strong")).toHaveText("核对输入");
  await expect(executor).toHaveCount(0);
  await page.reload();
  await expect(approval).toBeVisible();
  await approval.getByRole("button", { name: "允许一次" }).click();
  await expect(approval).toBeHidden();
  await expect(executor.locator("strong")).toHaveText("统计样例");
  await expect(executor).toContainText("中间输出");
  await expect(page.getByRole("button", { name: "停止本轮" })).toBeVisible();
  await expect(output.last()).toContainText("运行编号");
  await expect(page.getByRole("button", { name: "停止本轮" })).toBeHidden();
  async function checkOutput() {
    await expect(output).toHaveCount(3);
    await expect(output).toHaveText([
      /Planner.*我先核对输入/s,
      /Executor.*统计样例.*已生成样例计数表/s,
      /Planner.*运行编号/s,
    ]);
    await expect(page.locator("body")).not.toContainText("offline-private");
  }
  await checkOutput();
  await page.reload();
  await checkOutput();
});

test("a denied request launches no worker and queued guidance resumes the same chat", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto("/#labflow");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  const approval = page.getByRole("region", { name: "派工确认" });
  const queue = page.getByRole("region", { name: "排队中的引导" });
  await page.getByRole("button", { name: "权限设置", exact: true }).click();
  await page.getByRole("radio", { name: "每次确认" }).click();
  await input.fill("运行示例前确认");
  await input.press("Enter");
  await expect(approval).toBeVisible();
  await input.fill("接下来只报告计数");
  const guide = page.getByRole("button", { name: "追加引导" });
  await expect(guide).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole("button", { name: "停止本轮" })).toBeInViewport({
    ratio: 1,
  });
  await guide.click();
  await expect(input).toHaveValue("");
  await expect(queue).toContainText("接下来只报告计数");
  await page.reload();
  await expect(queue).toContainText("接下来只报告计数");
  await approval.getByRole("button", { name: "拒绝" }).click();
  await expect(approval).toBeHidden();
  const answers = page.locator('article[data-role="assistant"]');
  await expect(answers.first()).toContainText("用户拒绝，未启动执行端");
  await expect(answers.last()).toContainText(/已续接.*接下来只报告计数/s);
  await expect(page.locator('article[data-role="executor"]')).toHaveCount(0);
  await expect(queue).toHaveCount(0);
  await expect(page.getByRole("button", { name: "发送消息" })).toBeVisible();
});

test("stopping a turn marks queued guidance unsent and supports manual recovery", async ({
  page,
}) => {
  await page.goto("/#labflow");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await input.fill("请等待，稍后追加细节");
  await input.press("Enter");
  await expect(page.getByRole("button", { name: "停止本轮" })).toBeEnabled();
  await input.fill("改用较小的样本");
  await input.press("Enter");
  await expect(
    page.getByRole("region", { name: "排队中的引导" }),
  ).toContainText("改用较小的样本");
  await page.getByRole("button", { name: "停止本轮" }).click();
  const stopped = page.locator(".lf-guidance");
  await expect(stopped).toContainText("引导未送达");
  await stopped.getByRole("button", { name: "放回输入框" }).click();
  await expect(input).toHaveValue("改用较小的样本");
});

test("discussion only exposes journal history and persists without launching an executor", async ({
  page,
}) => {
  await page.goto("/#labflow");
  const permission = page.getByRole("button", {
    name: "权限设置",
    exact: true,
  });
  await permission.click();
  await page.getByRole("radio", { name: "仅讨论" }).click();
  await page.reload();
  await expect(permission).toContainText("仅讨论");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await input.fill("运行示例试试");
  await input.press("Enter");
  await expect(page.locator("article.lf-agent")).toContainText(
    "已查阅记录，仅开放 history",
  );
  await expect(page.locator('article[data-role="executor"]')).toHaveCount(0);
});

test("legacy servers cannot silently accept unsupported permission modes", async ({
  page,
}) => {
  await page.route("**/api/labflow/meta", async (route) => {
    const response = await route.fetch();
    const meta: Meta = await response.json();
    delete meta.streaming;
    await route.fulfill({ response, json: meta });
  });
  await page.goto("/#labflow");
  await page.getByRole("button", { name: "权限设置", exact: true }).click();
  await expect(page.getByRole("radio", { name: "每次确认" })).toBeDisabled();
  await expect(page.getByRole("radio", { name: "仅讨论" })).toBeDisabled();
});

test("LabFlow switches workspaces without routing turns to the graph", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  const graph: string[] = [];
  page.on("request", (r) => {
    if (/\/api\/(chat|conversations)/.test(r.url())) graph.push(r.url());
  });
  await page.goto("/#labflow");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await expect(input).toBeVisible();
  await page.screenshot({ path: "test-results/labflow.png" });
  await page.getByRole("button", { name: /Planner 运行时/ }).click();
  await page.screenshot({ path: "test-results/labflow-picker.png" });
  await page.getByRole("button", { name: /Codex 本机配置/ }).click();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /Executor 运行时/ }).click();
  await page.getByRole("button", { name: /Claude Code · API/ }).click();
  await page.keyboard.press("Escape");
  await input.fill("讨论研究方向");
  await input.press("Enter");
  await expect(page.getByText(/Codex 已回复/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(/Codex 已回复/)).toBeVisible();
  await page.getByRole("button", { name: /Executor 运行时/ }).click();
  await page.getByRole("button", { name: /Codex 文件/ }).click();
  await page.keyboard.press("Escape");
  await input.fill("继续讨论");
  await input.press("Enter");
  await expect(page.getByText(/已续接/)).toBeVisible();
  await expect(page.getByRole("button", { name: "交换角色" })).toBeDisabled();
  await page.getByRole("button", { name: "新建对话" }).click();
  await page.getByRole("button", { name: /Planner 运行时/ }).click();
  await page.getByRole("button", { name: /Claude Code · API/ }).click();
  await page.keyboard.press("Escape");
  await input.fill("运行示例");
  await input.press("Enter");
  await expect(page.locator("article").getByText(/运行编号/)).toBeVisible();
  await page.getByRole("button", { name: "运行记录", exact: true }).click();
  await page
    .getByRole("button", { name: /离线示例/ })
    .first()
    .click();
  await expect(page.getByText("result.csv", { exact: true })).toBeVisible();
  await expect(page.getByText("已核对样例计数")).toBeVisible();
  await page.screenshot({ path: "test-results/labflow-log.png" });
  await page.getByRole("button", { name: "关闭记录", exact: true }).click();
  await input.fill("请等待");
  await input.press("Enter");
  await page.getByRole("button", { name: "停止本轮" }).click();
  await expect(page.getByText(/已停止本轮/)).toBeVisible();
  await page.getByRole("button", { name: "离线实验示例" }).click();
  await expect(
    page.getByRole("dialog", { name: "离线实验结果" }),
  ).toContainText("75%");
  await page.getByRole("button", { name: "关闭示例" }).click();
  await input.fill("未发送的独立草稿");
  expect(graph).toEqual([]);
  await page.getByRole("link", { name: "对话图谱" }).click();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
  await page.getByRole("link", { name: "LabFlow" }).click();
  await expect(input).toBeVisible();
  await expect(input).toHaveValue("未发送的独立草稿");
  expect(errors).toEqual([]);
});

test("compact LabFlow swaps runtimes with their models without sending the draft", async ({
  page,
}) => {
  await page.setViewportSize({ width: 850, height: 660 });
  const turns: string[] = [];
  page.on("request", (r) => {
    if (r.url().endsWith("/messages")) turns.push(r.url());
  });
  await page.goto("/#labflow");
  await page.getByRole("button", { name: /设计对照实验/ }).click();
  const draft = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await expect(draft).toHaveValue(/对照实验/);
  const text = await draft.inputValue();

  async function checkModel(
    role: string,
    runtime: string,
    value: string,
    editing = false,
  ) {
    const button = page.getByRole("button", {
      name: `${role} 运行时 ${runtime}`,
      exact: true,
    });
    await expect(button).toBeInViewport({ ratio: 1 });
    await button.click();
    const picker = page.getByRole("dialog", { name: "选择 " + role });
    await expect(picker).toBeInViewport({ ratio: 1 });
    const model = picker.getByRole("combobox", { name: "模型", exact: true });
    if (editing) await model.selectOption({ label: "自定义模型 ID…" });
    const field = picker.getByRole("textbox", { name: "自定义模型 ID" });
    if (editing) await field.fill(value);
    await expect(field).toHaveValue(value);
    await page.keyboard.press("Escape");
  }

  await checkModel("Planner", "Claude Code", "claude-test", true);
  await checkModel("Executor", "Codex", "codex-test", true);
  await page.getByRole("button", { name: "交换角色" }).click();
  await checkModel("Planner", "Codex", "codex-test");
  await checkModel("Executor", "Claude Code", "claude-test");
  await expect(draft).toHaveValue(text);
  expect(turns).toEqual([]);
});

test("saved chats allow a new model and effort on the same Planner session", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 720 });
  // The offline server normally runs an external Gemini launcher. Simulate
  // the bundled launcher's known default while keeping the CLI stub.
  await page.route("**/api/labflow/meta", async (route) => {
    const response = await route.fetch();
    const meta: Meta = await response.json();
    meta.profiles.find(
      (profile) => profile.id === "claude-gemini",
    )!.default_model = "gemini-4-hydrogen";
    await route.fulfill({ response, json: meta });
  });
  await page.goto("/#labflow");
  const picker = page.getByRole("dialog", { name: /选择 (Planner|Executor)/ });
  const model = picker.getByRole("combobox", { name: "模型", exact: true });
  const effort = picker.getByRole("combobox", { name: "推理强度" });
  const planner = page.getByRole("button", { name: /Planner 运行时/ });
  const executor = page.getByRole("button", { name: /Executor 运行时/ });
  await planner.click();
  await picker.getByRole("button", { name: /Gemini/ }).click();
  await expect(picker).toBeInViewport({ ratio: 1 });
  await expect(model).toHaveValue("");
  await expect(model.locator("option:checked")).toHaveText(
    "Gemini 4 Hydrogen（默认）",
  );
  await expect(planner).toContainText("Gemini 4 Hydrogen");
  await expect(effort).toHaveValue("");
  await model.selectOption("gemini-4-hydrogen");
  await effort.selectOption("xhigh");
  await model.selectOption("gemini-4-carbon");
  await expect(effort).toHaveValue("");
  await expect(effort.locator('option[value="xhigh"]')).toHaveCount(0);
  await effort.selectOption("high");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "交换角色" }).click();
  await page.reload();
  await executor.click();
  await expect(model).toHaveValue("gemini-4-carbon");
  await expect(effort).toHaveValue("high");
  await picker.getByRole("button", { name: /Codex/ }).click();
  await expect(model).toHaveValue("");
  await expect(effort).toHaveValue("");
  expect(await model.locator("option").count()).toBeGreaterThan(2);
  await page.keyboard.press("Escape");

  await planner.click();
  await picker.getByRole("button", { name: /Gemini/ }).click();
  await model.selectOption("gemini-4-hydrogen");
  await effort.selectOption("high");
  await page.keyboard.press("Escape");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await input.fill("只讨论模型设置");
  const sending = page.waitForResponse((r) => r.url().endsWith("/messages"));
  await input.press("Enter");
  const first = await sending;
  const { id } = await first.json();
  expect(first.request().postDataJSON()).toMatchObject({
    planner_model: "gemini-4-hydrogen",
    planner_effort: "high",
    executor_model: "",
    executor_effort: "",
  });
  await expect(page.getByText(/Claude 已回复/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(/Claude 已回复/)).toBeVisible();
  await planner.click();
  await expect(model).toHaveValue("gemini-4-hydrogen");
  await expect(effort).toHaveValue("high");
  await expect(picker.getByRole("button", { name: /Codex/ })).toBeDisabled();
  await expect(picker).toContainText(/下一条消息.*运行时需新建对话/);
  await model.selectOption("gemini-4-carbon");
  await effort.selectOption("medium");
  await page.keyboard.press("Escape");
  await expect(planner).toContainText("Gemini 4 Carbon");
  await input.fill("继续原来的讨论");
  const resuming = page.waitForRequest((r) => r.url().endsWith("/messages"));
  await input.press("Enter");
  expect((await resuming).postDataJSON()).toMatchObject({
    chat_id: id,
    planner: "claude-gemini",
    planner_model: "gemini-4-carbon",
    planner_effort: "medium",
  });
  await expect(page.getByText(/已续接/)).toBeVisible();
  await expect(page.getByRole("article")).toHaveCount(2);
  await page.reload();
  await expect(page.getByRole("article")).toHaveCount(2);
  await planner.click();
  await expect(model).toHaveValue("gemini-4-carbon");
  await expect(effort).toHaveValue("medium");
  await model.selectOption({ label: "自定义模型 ID…" });
  await picker
    .getByRole("textbox", { name: "自定义模型 ID" })
    .fill("custom-gemini");
  await expect(planner).toContainText("custom-gemini");
  await page.keyboard.press("Escape");
  await executor.click();
  await expect(model).toBeEnabled();
  await expect(effort).toBeEnabled();
});

test("LabFlow remembers the display character independently of the draft and runtimes", async ({
  page,
}) => {
  const turns: string[] = [];
  page.on("request", (r) => {
    if (new URL(r.url()).pathname.endsWith("/messages")) turns.push(r.url());
  });
  await page.goto("/#labflow");
  const chooser = page.getByRole("button", {
    name: "切换展示角色",
    exact: true,
  });
  const gallery = page.getByRole("dialog", { name: "选择展示角色" });
  async function expectPortrait(name: string, member?: string) {
    await expect(gallery).toBeHidden();
    await expect(chooser).toContainText(name);
    if (member) await expect(chooser).toContainText(`Labmem ${member}`);
    else await expect(chooser).not.toContainText(/Labmem/i);
    if (name !== "AMADEUS") await expect(chooser).not.toContainText(/AMADEUS/i);
    const portrait = page
      .getByAltText(name, { exact: true })
      .filter({ visible: true });
    await expect(portrait).toBeVisible();
    await expect(portrait).toHaveJSProperty("complete", true);
    await expect(portrait).not.toHaveJSProperty("naturalWidth", 0);
    return portrait.getAttribute("src");
  }

  const amadeus = await expectPortrait("AMADEUS");
  const draft = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await draft.fill("还没写完的研究假设");
  await page.getByRole("button", { name: "交换角色" }).click();
  await page.getByAltText("AMADEUS").click();
  const images = gallery.locator("img");
  await expect(images).toHaveCount(14);
  await images.evaluateAll((items) =>
    Promise.all(items.map((img) => (img as HTMLImageElement).decode())),
  );
  const option = (name: string) =>
    gallery.getByRole("button", { name, exact: true });
  await expect(option("AMADEUS")).toHaveAttribute("aria-pressed", "true");
  await option("Labmem 004 牧濑红莉栖").click();
  expect(await expectPortrait("牧濑红莉栖", "004")).not.toBe(amadeus);
  await chooser.click();
  await option("Labmem 001 冈部伦太郎").click();
  const okabe = await expectPortrait("冈部伦太郎", "001");
  await chooser.click();
  await option("Labmem 001 凤凰院凶真").click();
  const kyouma = await expectPortrait("凤凰院凶真", "001");
  expect(kyouma).not.toBe(okabe);
  await expect(draft).toHaveValue("还没写完的研究假设");
  await expect(
    page.getByRole("button", { name: "Planner 运行时 Codex" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Executor 运行时 Claude Code" }),
  ).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  expect(await expectPortrait("凤凰院凶真", "001")).toBe(kyouma);
  await chooser.click();
  await expect(gallery).toBeInViewport();
  await expect(option("Labmem 001 凤凰院凶真")).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await option("金属乌帕").click();
  await expectPortrait("金属乌帕");
  await chooser.click();
  await expect(gallery).toBeVisible();
  await page.keyboard.press("Escape");
  await expectPortrait("金属乌帕");
  await chooser.click();
  await gallery.getByRole("button", { name: "原版曲面" }).click();
  await page.reload();
  await expect(chooser).toContainText("原版曲面");
  await chooser.click();
  await option("Labmem 011 阿万音由季").click();
  await expectPortrait("阿万音由季", "011");
  expect(turns).toEqual([]);
});

test("mobile LabFlow keeps the composer and both role controls on screen", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/#labflow");
  await expect(page.getByText("今天想研究什么？")).toBeVisible();
  await page.screenshot({ path: "test-results/labflow-mobile.png" });
  const settings = page.getByRole("dialog", { name: "工作流设置" });
  await page.getByRole("button", { name: "设置轮数和时限" }).click();
  await expect(settings).toBeInViewport({ ratio: 1 });
  await expect(
    settings.getByRole("spinbutton", { name: "沟通轮数" }),
  ).toHaveAccessibleDescription(/等待答复也计时.*对话次数无关/);
  const native = settings.getByRole("checkbox", { name: "Codex 原生问答" });
  await expect(native).toHaveAccessibleDescription(/带选项的问题.*写进报告/);
  await native.uncheck();
  await expect(native).not.toBeChecked();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "交换角色" }).click();
  await expect(
    page.getByRole("button", { name: "Planner 运行时 Codex" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "设置轮数和时限" }).click();
  await expect(
    page.getByRole("dialog", { name: "工作流设置" }),
  ).toBeInViewport();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "打开导航" }).click();
  await page.getByRole("link", { name: "对话图谱" }).click();
  await page.getByRole("button", { name: "打开会话导航" }).click();
  await page.getByRole("link", { name: "LabFlow" }).click();
  await expect(page.getByRole("button", { name: "发送消息" })).toBeInViewport();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
});

test("a failed follow-up keeps the chat and can be edited without auto-retrying", async ({
  page,
}) => {
  await page.goto("/#labflow");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await input.fill("第一次讨论");
  await input.press("Enter");
  const answer = page.locator("article.lf-agent");
  await expect(answer).toContainText("第一次讨论");
  await input.fill("模拟限流");
  await input.press("Enter");
  await expect(page.locator(".lf-user small")).toContainText("限流");
  await expect(page.locator("body")).not.toContainText(
    "offline-only-sensitive",
  );
  await page.getByRole("button", { name: "放回输入框" }).click();
  await expect(input).toHaveValue("模拟限流");
  await expect(answer).toHaveCount(1);
  await input.fill("修改后的追问");
  await input.press("Enter");
  await expect(answer.last()).toContainText("已续接");
  await expect(answer.last()).toContainText("修改后的追问");
});

test("turns retain Beijing timestamps and separate model usage after a reload", async ({
  page,
}) => {
  await page.goto("/#labflow");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  const turns = page.locator(".lf-turn-usage");
  const totals = page.locator(
    '.conversation-nav[aria-current="page"] .lf-chat-usage',
  );
  const dates = page.locator(".lf-turn-time");

  async function send(model: string, text: string) {
    await page.getByRole("button", { name: /Planner 运行时/ }).click();
    await page
      .getByRole("dialog", { name: "选择 Planner" })
      .getByRole("combobox", { name: "模型", exact: true })
      .selectOption(model);
    await page.keyboard.press("Escape");
    await input.fill(text);
    const sent = page.waitForResponse((r) => r.url().endsWith("/messages"));
    await input.press("Enter");
    const { started } = await (await sent).json();
    return started as string;
  }

  const first = await send("sonnet", "运行示例，分别记录用量");
  await expect(page.locator("article").last()).toContainText("运行编号");
  await expect(totals).toContainText("1,023 tokens");
  await expect(
    page.getByRole("button", { name: "定位第 1 轮 Executor" }),
  ).toBeVisible();
  const second = await send("haiku", "只讨论下一步");
  await expect(page.locator("article").last()).toContainText("已续接");

  async function verify() {
    await expect(turns).toHaveCount(2);
    await expect(turns.locator('[data-usage-role="planner"]')).toHaveText([
      "Planner Claude Sonnet 15 tokens",
      "Planner Claude Haiku 15 tokens",
    ]);
    await expect(turns.locator('[data-usage-role="executor"]')).toHaveText([
      "Executor offline-worker 1,023 tokens",
      "Executor 未调用",
    ]);
    await expect(totals.locator("[data-usage-role]")).toHaveText([
      "Planner 30 tokens",
      "Executor 1,023 tokens",
    ]);
    await expect(dates).toHaveCount(2);
    for (const [i, started] of [first, second].entries()) {
      const local = new Date(Date.parse(started) + 8 * 3600_000);
      const expected = `${local.getUTCMonth() + 1}月${local.getUTCDate()}日 ${local.toISOString().slice(11, 16)} 北京时间`;
      await expect(dates.nth(i)).toHaveAttribute("datetime", started);
      await expect(dates.nth(i)).toHaveText(expected);
    }
  }
  await verify();
  await page.reload();
  await verify();
  await expect(
    page.getByRole("button", { name: "定位第 2 轮 Planner" }),
  ).toBeVisible();
});

test("desktop chat keeps navigation visible and jumps to a previewed message", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.goto("/#labflow");
  const input = page.getByRole("textbox", { name: "发送给 Planner 的消息" });
  await input.fill("比较两个实验方案");
  await input.press("Enter");
  const firstAnswer = page.locator("article.lf-agent").first();
  const stop = page.getByRole("button", { name: "停止本轮" });
  await expect(firstAnswer).toContainText("Claude 已回复");
  await expect(stop).toBeHidden();
  await input.fill(
    "整理以下样例。" + "这是一段用于测试长对话定位的合成文字。".repeat(70),
  );
  await input.press("Enter");
  await expect(page.locator("article.lf-agent").last()).toContainText("已续接");
  await expect(stop).toBeHidden();
  await expect(firstAnswer).not.toBeInViewport();

  await expect(page.getByRole("button", { name: "新建对话" })).toBeInViewport();
  await expect(
    page.locator('.conversation-nav[aria-current="page"]'),
  ).toBeInViewport();
  const meter = page.locator(".lf-chat-meter");
  await expect(meter).toBeInViewport({ ratio: 1 });
  await expect(meter).not.toHaveJSProperty("naturalWidth", 0);
  const box = (await meter.boundingBox())!;
  expect(box.x).toBeGreaterThan(1600 * 0.75);
  expect(box.y).toBeGreaterThan(900 * 0.75);

  const rail = page.getByRole("navigation", { name: "对话快速定位" });
  const question = rail.getByRole("button", { name: "定位第 1 轮 YOU" });
  const answer = rail.getByRole("button", { name: "定位第 1 轮 Planner" });
  const tip = rail.getByRole("tooltip");
  await answer.hover();
  await expect(tip).toContainText("比较两个实验方案");
  await expect(tip).toContainText("Claude 已回复");
  await answer.click();
  await expect(firstAnswer).toBeInViewport({ ratio: 1 });
  await question.hover();
  await expect(tip).toContainText("比较两个实验方案");
  await expect(tip).toContainText("Planner · Claude 已回复");
  await question.click();
  await expect(page.locator(".lf-user").first()).toBeInViewport({ ratio: 1 });
  await question.press("End");
  const latest = rail.getByRole("button", { name: "定位第 2 轮 Planner" });
  await expect(latest).toBeFocused();
  await latest.press("Enter");
  await expect(page.locator("article.lf-agent").last()).toBeInViewport();
});
