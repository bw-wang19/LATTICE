import { useEffect, useState } from "react";
import { LoaderCircle, ShieldCheck } from "lucide-react";
import { effortLabel, modelLabel } from "./api";
import type { Chat, Profile } from "./api";

const pad = (value: number) => String(value).padStart(2, "0");

function Elapsed({
  started,
  elapsedMs,
}: {
  started: string;
  elapsedMs?: number;
}) {
  // Anchor once per turn. A server duration also works when the browser and
  // server clocks differ, without waiting for the next progress response.
  const [origin] = useState(() => {
    if (elapsedMs != null) return Date.now() - elapsedMs;
    const timestamp = Date.parse(started);
    return Number.isFinite(timestamp) ? timestamp : Date.now();
  });
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor((now - origin) / 1000));
  const hours = Math.floor(seconds / 3600);
  return (
    <time role="timer" aria-label="本轮耗时" dateTime={`PT${seconds}S`}>
      {hours > 0 && `${hours}:`}
      {pad(Math.floor(seconds / 60) % 60)}:{pad(seconds % 60)}
    </time>
  );
}

export function TurnStatus({
  chat,
  profiles,
}: {
  chat: Chat;
  profiles: Profile[];
}) {
  const role = chat.active_role ?? "planner";
  const profile = profiles.find((p) => p.id === chat.config[role]);
  const model =
    chat.active_model || chat.config[`${role}_model`] || profile?.default_model;
  const name = modelLabel(profile, model);
  const effort = chat.active_effort || chat.config[`${role}_effort`];
  const started = chat.started || chat.updated;
  return (
    <div className={`lf-progress ${role}`}>
      <div role="status" aria-label="本轮状态">
        <div className="lf-progress-stage">
          {chat.approval ? (
            <ShieldCheck size={15} aria-hidden />
          ) : (
            <LoaderCircle size={15} className="lf-spin" aria-hidden />
          )}
          <strong>{role === "planner" ? "Planner" : "Executor"}</strong>
          <span>
            {chat.stage}
            {!chat.output && chat.preview ? " · 回复预览" : ""}
          </span>
        </div>
        <div className="lf-progress-detail">
          <span title={model}>
            {name || `${profile?.label ?? chat.config[role]} · 模型 运行时默认`}
          </span>
          <span title={effort}>
            推理强度 {effort ? effortLabel(effort) : "运行时默认"}
          </span>
        </div>
      </div>
      <Elapsed
        key={chat.id + started}
        started={started}
        elapsedMs={chat.elapsed_ms}
      />
    </div>
  );
}
