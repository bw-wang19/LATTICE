import { afterEach, expect, test, vi } from "vitest";
import { defaultConfig, type Chat } from "./api";
import { followProgress, mergeProgress, streamProgress } from "./progress";

const chat: Chat = {
  id: "chat",
  state: "running",
  config: defaultConfig,
  title: "",
  updated: "",
  messages: [{ role: "user", text: "执行实验" }],
  stage: "",
  preview: "",
  error: "",
};

afterEach(() => {
  vi.unstubAllGlobals();
});

test("progress retains history and merges only contiguous deltas from one agent", () => {
  const planner = mergeProgress(chat, {
    append: { role: "assistant", text: "开始" },
  });
  let next = mergeProgress(planner, {
    append: { role: "assistant", text: "实验" },
  });
  next = mergeProgress(next, {
    append: { role: "executor", text: "统计完成" },
  });
  next = mergeProgress(next, { append: { role: "user", text: "注意分组" } });
  next = mergeProgress(next, { append: { role: "user", text: "还有权重" } });
  next = mergeProgress(next, { append: { role: "assistant", text: "已记录" } });
  expect(next.output).toEqual([
    { role: "assistant", text: "开始实验" },
    { role: "executor", text: "统计完成" },
    { role: "user", text: "注意分组" },
    { role: "user", text: "还有权重" },
    { role: "assistant", text: "已记录" },
  ]);
  expect(next.messages).toBe(chat.messages);
  expect(planner.output![0].text).toBe("开始");
});

test("a fresh snapshot replaces stale text, approval and queued guidance", () => {
  const previous = mergeProgress(chat, {
    output: [{ role: "assistant", text: "旧回答" }],
    approval: { id: "approve", title: "运行", task: "统计样例" },
    guidance: [{ id: "guide", text: "明确类别" }],
  });
  const current = mergeProgress(previous, {
    output: [{ role: "executor", text: "新回答" }],
    approval: null,
    guidance: [],
  });
  expect(current.output).toEqual([{ role: "executor", text: "新回答" }]);
  expect(current.approval).toBeNull();
  expect(current.guidance).toEqual([]);
});

test("NDJSON handles split UTF-8 characters, line boundaries, and a missing final newline", async () => {
  const rows = [
    { state: "running", output: [{ role: "assistant", text: "开始📐" }] },
    { append: { role: "executor", text: "分析中\n新行" } },
    { state: "idle" },
  ];
  const bytes = new TextEncoder().encode(
    rows.map((row) => JSON.stringify(row)).join("\r\n\n"),
  );
  const body = new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    },
  });
  const fetch = vi.fn().mockResolvedValue(new Response(body));
  vi.stubGlobal("fetch", fetch);
  const signal = new AbortController().signal;
  const actual = [];
  for await (const patch of streamProgress("project/chats/chat", "a+b", signal))
    actual.push(patch);
  expect(actual).toEqual(rows);
  expect(fetch).toHaveBeenCalledWith(
    "/api/labflow/project/chats/chat/events?started=a%2Bb",
    expect.objectContaining({
      signal,
      headers: expect.objectContaining({ "X-LabFlow": "1" }),
    }),
  );
});

test("an end event fetches the full chat before following a queued turn", async () => {
  vi.stubGlobal("window", globalThis);
  const next = {
    ...chat,
    started: "second",
    messages: [...chat.messages, { role: "user", text: "补充问题" }],
  };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(new Response('{"state":"idle"}\n'))
    .mockResolvedValueOnce(Response.json(next));
  vi.stubGlobal("fetch", fetch);
  const update = vi.fn();
  const failure = vi.fn();
  const unsubscribe = followProgress(
    "project/chats/chat",
    { ...chat, started: "first" },
    true,
    update,
    failure,
  );
  try {
    await vi.waitFor(() => expect(update).toHaveBeenLastCalledWith(next));
    expect(fetch.mock.calls[1][0]).toBe("/api/labflow/project/chats/chat");
    expect(failure).not.toHaveBeenCalled();
  } finally {
    unsubscribe();
  }
});

test("switching chats aborts the stream without polling or updating the old selection", async () => {
  vi.stubGlobal("window", globalThis);
  const fetch = vi
    .fn()
    .mockResolvedValue(
      new Response('{"append":{"role":"assistant","text":"旧回复"}}\n'),
    );
  vi.stubGlobal("fetch", fetch);
  const update = vi.fn();
  const failure = vi.fn();
  const unsubscribe = followProgress(
    "project/chats/chat",
    { ...chat, started: "first" },
    true,
    update,
    failure,
  );
  unsubscribe();
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(fetch).toHaveBeenCalledOnce();
  expect(update).not.toHaveBeenCalled();
  expect(failure).not.toHaveBeenCalled();
});
