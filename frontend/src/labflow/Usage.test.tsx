import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { date } from "./Records";
import { ChatUsage, TurnUsage } from "./Usage";
import type { Profile } from "./api";

test("turn times use Beijing time and roll over at midnight", () => {
  expect(date("2026-12-12T16:04:05Z")).toBe("12月13日 00:04");
  expect(date("2026-12-12T08:04:05-08:00")).toBe("12月13日 00:04");
  expect(date("invalid")).toBe("");
});

test("a turn shows each model's reported tokens, preserving unknown models", () => {
  const profile: Profile = {
    id: "gemini",
    label: "Gemini",
    engine: "claude",
    auth: "api",
    problem: "",
    models: [{ id: "model-id", label: "Gemini Pro", efforts: [] }],
    efforts: [],
  };
  const row = renderToStaticMarkup(
    <TurnUsage
      profiles={[profile]}
      usage={{
        planner: [
          { model: "model-id", tokens: 1023, input: 1000, output: 23 },
          { model: "custom", tokens: 0 },
        ],
        executor: [{ model: "codex", tokens: null }],
      }}
    />,
  );
  expect(row).toContain("model-id · 输入 1,000 · 输出 23");
  expect(row).toContain("Gemini Pro");
  expect(row).toContain("1,023 tokens");
  expect(row).toContain("custom");
  expect(row).toContain("0 tokens");
  expect(row).toContain("codex");
  expect(row).toContain("未上报");
});

test("sidebar sums models separately by role and shows lower bounds for incomplete data", () => {
  const sidebar = renderToStaticMarkup(
    <ChatUsage
      totals={{
        planner: [
          { model: "a", tokens: 20 },
          { model: "b", tokens: 1000 },
          { model: "c", tokens: null },
        ],
        executor: [{ model: "a", tokens: 430, partial: true }],
      }}
    />,
  );
  expect(sidebar).toContain("Planner</b> ≥1,020 tokens");
  expect(sidebar).toContain("Executor</b> ≥430 tokens");
});

test("unrecorded history, unreported tokens, and unused roles are distinct", () => {
  const legacy = renderToStaticMarkup(<TurnUsage profiles={[]} />);
  expect(legacy).toContain("本轮用量未记录");
  const sidebar = renderToStaticMarkup(
    <ChatUsage
      totals={{
        planner: [{ model: "", tokens: null, partial: true }],
        executor: [],
      }}
    />,
  );
  expect(sidebar).toContain("Planner</b> 未上报");
  expect(sidebar).toContain("Executor</b> 未调用");
  expect(sidebar).not.toContain("0 tokens");
});
