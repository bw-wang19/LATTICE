import { memo } from "react";
import { modelLabel, type Profile, type Usage, type UsageEntry } from "./api";

const roles = { planner: "Planner", executor: "Executor" } as const;
const keys = ["planner", "executor"] as const;
const integer = new Intl.NumberFormat("zh-CN");

function formatCount({
  tokens,
  partial,
}: Pick<UsageEntry, "tokens" | "partial">) {
  if (tokens == null) return "未上报";
  return (partial ? "≥" : "") + integer.format(tokens) + " tokens";
}

function details(entry: UsageEntry) {
  return [
    entry.model,
    entry.input != null && "输入 " + integer.format(entry.input),
    entry.output != null && "输出 " + integer.format(entry.output),
    entry.partial && "仅包含已上报用量",
  ]
    .filter(Boolean)
    .join(" · ");
}

function total(entries: UsageEntry[]) {
  if (!entries.length) return "未调用";
  // Unknown usage is different from a measured zero. Only count reported models.
  const known = entries.flatMap(({ tokens }) =>
    tokens == null ? [] : [tokens],
  );
  return formatCount({
    tokens: known.length
      ? known.reduce((sum, tokens) => sum + tokens, 0)
      : null,
    partial:
      known.length < entries.length || entries.some((entry) => entry.partial),
  });
}

export const ChatUsage = memo(function ChatUsage({
  totals,
}: {
  totals?: Usage;
}) {
  if (!totals) return null;
  return (
    <span
      className="lf-chat-usage"
      role="group"
      aria-label="对话累计 token 用量"
    >
      {keys.map((role) => {
        const count = total(totals[role]);
        return (
          <span
            key={role}
            data-usage-role={role}
            title={
              roles[role] +
              " 累计 · " +
              count +
              (count.startsWith("≥") ? "（仅包含已上报用量）" : "")
            }
          >
            <b>{roles[role]}</b> {count}
          </span>
        );
      })}
    </span>
  );
});

export const TurnUsage = memo(function TurnUsage({
  usage,
  profiles,
}: {
  usage?: Usage;
  profiles: Profile[];
}) {
  return (
    <span className="lf-turn-usage" role="group" aria-label="本轮 token 用量">
      {usage
        ? keys.map((role) => (
            <span data-usage-role={role} key={role}>
              <b>{roles[role]}</b>{" "}
              {usage[role].length
                ? usage[role].map((entry, i) => {
                    const profile = profiles.find((p) =>
                      p.models?.some((m) => m.id === entry.model),
                    );
                    const label = modelLabel(profile, entry.model);
                    return (
                      <span
                        className="lf-model-cost"
                        key={i}
                        title={details(entry)}
                      >
                        {label && <span>{label}</span>}{" "}
                        <span>{formatCount(entry)}</span>
                      </span>
                    );
                  })
                : "未调用"}
            </span>
          ))
        : "本轮用量未记录"}
    </span>
  );
});
