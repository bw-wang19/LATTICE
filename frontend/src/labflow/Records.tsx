import {
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  ChartNoAxesCombined,
  X,
} from "lucide-react";
import { useState } from "react";
import type { Overview, Run } from "./api";
import { effortLabel, request } from "./api";
const beijingTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  hourCycle: "h23",
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
export function date(time: string) {
  const timestamp = Date.parse(time);
  return Number.isFinite(timestamp) ? beijingTime.format(timestamp) : "";
}
const statuses: Record<string, string> = {
  running: "运行中",
  completed: "已交付",
  cancelled: "已取消",
  interrupted: "中断",
  needs_input: "待回答",
  partial: "部分完成",
  blocked: "受阻",
  failed: "失败",
};

export function Records({
  project,
  overview,
  close,
}: {
  project: string;
  overview: Overview;
  close: () => void;
}) {
  const [run, setRun] = useState<Run>();
  const [error, setError] = useState("");
  async function pick(id: string) {
    try {
      setRun(await request<Run>(project + "/runs/" + id));
    } catch (e) {
      setError(String(e));
    }
  }
  return (
    <>
      <button className="lf-scrim" aria-label="关闭记录侧栏" onClick={close} />
      <aside className="lf-records" role="dialog" aria-label="项目运行记录">
        <div className="lf-bar">
          {run ? (
            <button className="lf-action" onClick={() => setRun(undefined)}>
              <ChevronLeft size={15} />
              全部记录
            </button>
          ) : (
            <strong>项目运行记录</strong>
          )}
          <button className="lf-icon" aria-label="关闭记录" onClick={close}>
            <X size={17} />
          </button>
        </div>
        {error && <p role="alert">{error}</p>}
        <div className="lf-log">
          {run ? (
            <article>
              <small>
                {run.run_id} · {statuses[run.status]} · {date(run.started)}
              </small>
              <h2>{run.title}</h2>
              {(run.model || run.effort) && (
                <small>
                  执行模型 · {run.model || "运行时默认"}
                  {run.effort && ` · 推理强度 ${effortLabel(run.effort)}`}
                </small>
              )}
              <p>{run.summary}</p>
              {(
                ["evidence", "artifacts", "reproduce", "blockers"] as const
              ).map((key, i) =>
                run[key]?.length ? (
                  <section key={key}>
                    <h3>{["实验证据", "产物路径", "复现命令", "待解决"][i]}</h3>
                    {run[key]?.map((s, j) => (
                      <div className="lf-evidence" key={j}>
                        {s}
                      </div>
                    ))}
                  </section>
                ) : null,
              )}
              {run.questions?.map((q, i) => (
                <p key={i}>
                  {q.question}
                  <br />
                  {q.options.join(" / ")}
                </p>
              ))}
              {run.review && (
                <section>
                  <h3>Planner 复核</h3>
                  <p>{run.review.feedback}</p>
                </section>
              )}
            </article>
          ) : (
            <>
              <h3>
                <ChartNoAxesCombined size={15} />
                最近运行
              </h3>
              {overview.runs.map((r) => (
                <button
                  key={r.run_id}
                  className="lf-run"
                  onClick={() => void pick(r.run_id)}
                >
                  <span>
                    <b>{r.title}</b>
                    <small>
                      {date(r.started)} · {statuses[r.status] || r.status}
                    </small>
                  </span>
                  <ChevronRight size={15} />
                </button>
              ))}
              {!overview.runs.length && (
                <p>派工后，这里会显示项目的实验结果和复现步骤。</p>
              )}
              <h3>
                <ClipboardList size={15} />
                研究决策
              </h3>
              {overview.decisions.map((d, i) => (
                <div className="lf-evidence" key={i}>
                  <small>{date(d.time)}</small>
                  {d.decision}
                </div>
              ))}
              {!overview.decisions.length && <p>还没有记录决策。</p>}
            </>
          )}
        </div>
      </aside>
    </>
  );
}
