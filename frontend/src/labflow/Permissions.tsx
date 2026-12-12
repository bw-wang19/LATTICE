import { useState } from "react";
import { ShieldCheck, X } from "lucide-react";
import { Popover } from "./Popover";
import { request, type Approval, type Config } from "./api";

const modes = [
  {
    value: "auto",
    label: "自动派工",
    detail: "Planner 可以直接派工、答疑和要求补交。",
  },
  {
    value: "ask",
    label: "每次确认",
    detail: "每次派工、答疑后继续或补交前，都等你确认。",
  },
  {
    value: "read-only",
    label: "仅讨论",
    detail: "可查阅记录，禁止派工和记录研究决策。",
  },
] as const;

export function permissionLabel(mode: Config["permission"]) {
  return modes.find((item) => item.value === mode)?.label;
}

export function Permissions({
  config,
  supported,
  open,
  disabled,
  toggle,
  onChange,
}: {
  config: Config;
  supported: boolean;
  open: boolean;
  disabled: boolean;
  toggle: () => void;
  onChange: (permission: Config["permission"]) => void;
}) {
  const label = permissionLabel(config.permission);
  return (
    <>
      <button
        className="lf-config lf-permissions"
        onClick={toggle}
        aria-label="权限设置"
        aria-description={label}
        aria-expanded={open}
        title={"权限设置 · " + label}
        disabled={disabled}
      >
        <ShieldCheck size={15} />
        {label}
      </button>
      {open && (
        <Popover label="权限设置">
          <div className="lf-pop-title">
            <ShieldCheck size={16} />
            权限设置
            <button
              className="lf-icon"
              aria-label="关闭权限设置"
              onClick={toggle}
            >
              <X size={15} />
            </button>
          </div>
          <div
            className="lf-permission-options"
            role="radiogroup"
            aria-label="派工权限"
          >
            {modes.map(({ label, value, detail }) => (
              <label
                key={value}
                className={
                  "lf-option" + (config.permission === value ? " selected" : "")
                }
              >
                <input
                  type="radio"
                  name="permission"
                  aria-label={label}
                  aria-description={detail}
                  checked={config.permission === value}
                  disabled={!supported && value !== "auto"}
                  onChange={() => onChange(value)}
                />
                <span>
                  <b>{label}</b>
                  <small>{detail}</small>
                </span>
              </label>
            ))}
          </div>
          {!supported && (
            <p role="alert">
              当前服务仅支持自动派工，更新并重启 LabFlow 后可切换权限。
            </p>
          )}
          <p>
            控制 LabFlow 派工，保留本机运行时的权限限制。
            {config.executor === "codex"
              ? "Codex 可在工作区内读写文件、运行命令。"
              : "当前 Executor 仅可读写项目文件。"}
          </p>
        </Popover>
      )}
    </>
  );
}

export function ApprovalRequest({
  path,
  approval,
  executor,
  project,
}: {
  path: string;
  approval: Approval;
  executor: string;
  project: string;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function decide(allow: boolean) {
    if (pending) return;
    setPending(true);
    setError("");
    try {
      await request(path + "/approval", { id: approval.id, allow });
      // The server clears this exact request or publishes a new ID.
      // Leave both buttons disabled until that update arrives.
    } catch (e) {
      setPending(false);
      setError(e instanceof Error ? e.message : "提交失败，请核对任务状态。");
    }
  }
  return (
    <section className="lf-approval" aria-label="派工确认">
      <h3>
        <ShieldCheck size={16} />
        {approval.title}
      </h3>
      <small>
        Executor · {executor} · {project}
      </small>
      <div className="lf-approval-task" tabIndex={0}>
        {approval.task}
      </div>
      {error && (
        <div role="alert" className="lf-error">
          {error}
        </div>
      )}
      <div className="lf-approval-actions">
        <button
          disabled={pending}
          className="lf-action"
          onClick={() => void decide(false)}
        >
          拒绝
        </button>
        <button
          disabled={pending}
          className="lf-send"
          onClick={() => void decide(true)}
        >
          允许一次
        </button>
      </div>
    </section>
  );
}
