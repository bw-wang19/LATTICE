import { Check, ChevronDown, X } from "lucide-react";
import { useState } from "react";
import { Popover } from "./Popover";
import { RoleMark } from "./RoleMark";
import { effortLabel, effortsFor, modelLabel } from "./api";
import type { Config, Profile } from "./api";

type Role = "planner" | "executor";

function ModelField({
  profile,
  value,
  onChange,
}: {
  profile?: Profile;
  value: string;
  onChange: (model: string) => void;
}) {
  // A user can open the custom field before typing an ID. Never send the
  // sentinel to a runtime or save it to project preferences.
  const [editing, setEditing] = useState(false);
  const models = profile?.models ?? [];
  const defaultName = modelLabel(profile, profile?.default_model);
  const custom =
    editing || (value !== "" && !models.some((m) => m.id === value));
  return (
    <>
      <label className="lf-model-field">
        模型
        <select
          aria-label="模型"
          value={custom ? ":custom:" : value}
          title={value || profile?.default_model || "运行时默认"}
          onChange={(event) => {
            const next = event.target.value;
            setEditing(next === ":custom:");
            onChange(next === ":custom:" ? "" : next);
          }}
        >
          <option value="">
            {defaultName ? `${defaultName}（默认）` : "运行时默认"}
          </option>
          {models.map((m) => (
            <option key={m.id} value={m.id} title={m.id}>
              {m.label}
            </option>
          ))}
          <option value=":custom:">自定义模型 ID…</option>
        </select>
        <ChevronDown size={14} aria-hidden />
      </label>
      {custom && (
        <input
          className="lf-custom-model"
          aria-label="自定义模型 ID"
          placeholder="输入模型 ID"
          autoFocus={editing}
          value={value}
          maxLength={120}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </>
  );
}

export function RuntimePicker({
  role,
  config,
  profiles,
  open,
  onToggle,
  onChange,
  fixedRuntime = false,
  disabled,
}: {
  role: Role;
  config: Config;
  profiles: Profile[];
  open: boolean;
  onToggle: () => void;
  onChange: (c: Config) => void;
  fixedRuntime?: boolean;
  disabled: boolean;
}) {
  const label = role === "planner" ? "Planner" : "Executor";
  const purpose = role === "planner" ? "讨论与验收" : "实现与验证";
  const selected = profiles.find((p) => p.id === config[role]);
  const modelKey = `${role}_model` as const;
  const effortKey = `${role}_effort` as const;
  const model = config[modelKey];
  const effort = config[effortKey];
  const efforts = effortsFor(selected, model);
  const displayModel = model || selected?.default_model;
  const modelName = modelLabel(selected, displayModel);
  const showNameOnly =
    selected?.label && modelName.startsWith(selected.label + " ");
  const detail = [
    selected?.auth,
    displayModel,
    effort && "推理强度 " + effortLabel(effort),
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className={"lf-picker " + role}>
      <button
        className="lf-select"
        aria-label={label + " 运行时 " + selected?.label}
        aria-expanded={open}
        onClick={onToggle}
        disabled={disabled}
        aria-description={detail}
        title={detail}
      >
        <span className="lf-role-mark">
          <RoleMark role={role} />
        </span>
        <span className="lf-node-text">
          <span className="lf-node-label">
            {label}
            <small>{purpose}</small>
          </span>
          <span className="lf-node-config">
            <b>
              {showNameOnly ? modelName : selected?.label || "选择"}
              {!showNameOnly && modelName && <span> / {modelName}</span>}
            </b>
            {effort && <em>{effortLabel(effort)}</em>}
          </span>
        </span>
        <ChevronDown size={16} />
      </button>
      {open && !disabled && (
        <Popover label={"选择 " + label}>
          <div className="lf-pop-title">
            <RoleMark role={role} size={18} />
            {label} · {purpose}
            <button
              className="lf-icon"
              onClick={onToggle}
              aria-label="关闭选择"
            >
              <X size={15} />
            </button>
          </div>
          {profiles.map((p) => {
            const active = config[role] === p.id;
            return (
              <button
                key={p.id}
                className={"lf-option" + (active ? " selected" : "")}
                aria-pressed={active}
                disabled={!!p.problem || (fixedRuntime && !active)}
                onClick={() => {
                  if (!active)
                    onChange({
                      ...config,
                      [role]: p.id,
                      [modelKey]: "",
                      [effortKey]: "",
                    });
                }}
              >
                <span>
                  <b>{p.label}</b>
                  <small>
                    {p.problem ||
                      (role === "executor"
                        ? (p.engine === "codex"
                            ? "文件、命令和实验"
                            : "限项目文件读写") + " · "
                        : "") + p.auth}
                  </small>
                </span>
                {active && <Check size={16} />}
              </button>
            );
          })}
          <div className="lf-model-settings">
            <ModelField
              key={config[role]}
              profile={selected}
              value={model}
              onChange={(next) =>
                onChange({
                  ...config,
                  [modelKey]: next,
                  [effortKey]: effortsFor(selected, next).includes(effort)
                    ? effort
                    : "",
                })
              }
            />
            <label className="lf-model-field">
              推理强度
              <select
                aria-label="推理强度"
                disabled={!efforts.length}
                value={effort}
                onChange={(event) =>
                  onChange({ ...config, [effortKey]: event.target.value })
                }
              >
                <option value="">运行时默认</option>
                {efforts.map((level) => (
                  <option key={level} value={level}>
                    {effortLabel(level) === level
                      ? level
                      : `${effortLabel(level)} · ${level}`}
                  </option>
                ))}
              </select>
              <ChevronDown size={14} aria-hidden />
            </label>
          </div>
          {fixedRuntime && (
            <p>
              模型和推理强度从下一条消息起生效，会话继续。切换 Planner
              运行时需新建对话。
            </p>
          )}
        </Popover>
      )}
    </div>
  );
}
