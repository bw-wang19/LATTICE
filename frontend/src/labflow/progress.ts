import { request, type Chat, type TurnOutput } from "./api";

type Progress = Partial<Chat> & { append?: TurnOutput };

// A snapshot replaces any partial text already received (including on reconnect).
// Consecutive deltas from a role belong to one Markdown document.
export function mergeProgress(chat: Chat, patch: Progress): Chat {
  const { append, ...fields } = patch;
  if (append?.text) {
    const output = [...(fields.output ?? chat.output ?? [])];
    const last = output.at(-1);
    if (append.role !== "user" && last?.role === append.role)
      output[output.length - 1] = { ...last, text: last.text + append.text };
    else output.push(append);
    fields.output = output;
  }
  return { ...chat, ...fields };
}

export async function* streamProgress(
  path: string,
  started: string,
  signal: AbortSignal,
): AsyncGenerator<Progress> {
  const response = await fetch(
    "/api/labflow/" + path + "/events?started=" + encodeURIComponent(started),
    {
      headers: { "X-LabFlow": "1", Accept: "application/x-ndjson" },
      signal,
      cache: "no-store",
    },
  );
  if (!response.ok || !response.body) throw new Error("无法连接进度流");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const lines = (rest + value).split("\n");
      rest = lines.pop()!;
      for (const line of lines) if (line.trim()) yield JSON.parse(line);
    }
    if (rest.trim()) yield JSON.parse(rest);
  } finally {
    await reader.cancel().catch(() => {});
  }
}

// Observe only the selected turn. A different started timestamp on the same
// chat means the runtime has moved on to process a queued instruction.
export function followProgress(
  path: string,
  initial: Chat,
  streaming: boolean,
  update: (row: Chat) => void,
  onError: (error: unknown) => void,
) {
  const controller = new AbortController();
  let alive = true;
  let timeout = 0;
  let frame = 0;
  let row = initial;
  const finished = (patch: Progress) =>
    (patch.state && patch.state !== "running") ||
    (patch.started && patch.started !== initial.started);
  const flush = () => {
    frame = 0;
    if (alive) update(row);
  };
  const poll = async (reload = false) => {
    try {
      const next = await request<Chat>(path + (reload ? "" : "?progress=1"));
      if (!alive) return;
      if (finished(next)) {
        const full = next.messages ? next : await request<Chat>(path);
        if (alive) update(full);
        return;
      }
      row = mergeProgress(row, next);
      flush();
    } catch (e) {
      if (alive) onError(e);
    }
    if (alive) timeout = window.setTimeout(poll, 1100);
  };
  const stream = async (started: string) => {
    // The server sends a heartbeat every second. Proxies can buffer a stream
    // indefinitely, including the very approval needed to finish a turn.
    const stalled = () => controller.abort();
    timeout = window.setTimeout(stalled, 6000);
    let reload = false;
    try {
      for await (const patch of streamProgress(
        path,
        started,
        controller.signal,
      )) {
        if (!alive) return;
        if (finished(patch)) {
          reload = true;
          break;
        }
        clearTimeout(timeout);
        timeout = window.setTimeout(stalled, 6000);
        if (patch.elapsed_ms != null && Object.keys(patch).length === 1)
          continue;
        row = mergeProgress(row, patch);
        // Batch fragments. Completed Markdown blocks are memoized separately.
        if (!frame) frame = window.setTimeout(flush, 70);
      }
    } catch {
      // A broken stream needs a fresh snapshot before continuing.
    }
    if (alive) {
      clearTimeout(timeout);
      clearTimeout(frame);
      flush();
      void poll(reload);
    }
  };
  if (streaming && initial.started) void stream(initial.started);
  else timeout = window.setTimeout(poll, 450);
  return () => {
    alive = false;
    controller.abort();
    clearTimeout(frame);
    clearTimeout(timeout);
  };
}
