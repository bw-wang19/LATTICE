export type Profile = {
  id: string;
  label: string;
  engine: string;
  auth: string;
  problem: string;
  default_model?: string;
  models: { id: string; label: string; efforts: string[] }[];
  efforts: string[];
};
export function modelLabel(profile: Profile | undefined, model?: string) {
  return profile?.models?.find((m) => m.id === model)?.label || model || "";
}
export function effortsFor(profile: Profile | undefined, model: string) {
  return (
    profile?.models?.find((m) => m.id === (model || profile.default_model))
      ?.efforts ??
    profile?.efforts ??
    []
  );
}

const effortLabels: Record<string, string> = {
  auto: "自动",
  none: "关闭",
  minimal: "极低",
  low: "低",
  medium: "中",
  high: "高",
  xhigh: "极高",
  max: "最高",
  ultra: "超高",
  persistent: "持续",
};
export const effortLabel = (level: string) => effortLabels[level] ?? level;

export type Project = { id: string; name: string; path: string };
export type Meta = {
  projects: Project[];
  profiles: Profile[];
  default_planner?: string;
  streaming?: boolean;
  standalone: boolean;
};
export type Config = {
  planner: string;
  executor: string;
  planner_model: string;
  executor_model: string;
  planner_effort: string;
  executor_effort: string;
  native: boolean;
  permission: "auto" | "ask" | "read-only";
  minutes: number;
  rounds: number;
};
export const defaultConfig: Config = {
  planner: "claude",
  executor: "codex",
  planner_model: "",
  executor_model: "",
  planner_effort: "",
  executor_effort: "",
  native: true,
  permission: "auto",
  minutes: 60,
  rounds: 3,
};
export type UsageEntry = {
  model: string;
  tokens: number | null;
  input?: number;
  output?: number;
  partial?: boolean;
};
export type Usage = { planner: UsageEntry[]; executor: UsageEntry[] };
export type Summary = {
  id: string;
  title: string;
  updated: string;
  config: Config;
  state: string;
  pending_approval?: boolean;
  totals?: Usage;
};
export type AgentOutput = {
  role: "assistant" | "executor";
  text: string;
  name?: string;
  intermediate?: boolean;
};
export type Guidance = { id: string; text: string };
export type TurnOutput =
  | AgentOutput
  | {
      role: "user";
      text: string;
      guidance?: boolean;
      error?: string;
      started?: string;
      usage?: Usage;
    };
export type Approval = { id: string; title: string; task: string };
export type Chat = Summary & {
  messages: TurnOutput[];
  usage?: Usage;
  output?: TurnOutput[];
  approval?: Approval | null;
  guidance?: Guidance[];
  preview: string;
  stage: string;
  started?: string;
  elapsed_ms?: number;
  active_role?: "planner" | "executor";
  active_model?: string;
  active_effort?: string;
  error: string;
};
export type Run = {
  run_id: string;
  title: string;
  summary: string;
  status: string;
  started: string;
  executor?: string;
  model?: string;
  effort?: string;
  evidence?: string[];
  blockers?: string[];
  artifacts?: string[];
  reproduce?: string[];
  questions?: { question: string; options: string[] }[];
  review?: { feedback: string; decision: string };
};
export type Overview = {
  chats: Summary[];
  runs: Run[];
  decisions: { decision: string; time: string }[];
};
export const empty: Overview = { chats: [], runs: [], decisions: [] };

export async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch("/api/labflow/" + path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "X-LabFlow": "1", "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => null);
    if (path === "meta" && response.status === 404)
      throw new Error(
        "请先在仓库根目录运行 pip install -e ./labflow，然后重启后端。",
      );
    throw new Error(detail?.detail || "无法连接 LabFlow，请检查本地服务。");
  }
  return response.json();
}

export function recall(key: string) {
  try {
    return localStorage.getItem("labflow." + key) || "";
  } catch {
    return "";
  }
}
export function remember(key: string, value: string) {
  try {
    localStorage.setItem("labflow." + key, value);
  } catch {
    /* Private browser session. */
  }
}
