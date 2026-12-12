import { memo, useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  CornerDownLeft,
  ChevronRight,
  ChartNoAxesCombined,
  ArrowRightLeft,
  Check,
  CircleAlert,
  Folder,
  FolderOpen,
  History,
  Lightbulb,
  LoaderCircle,
  Menu,
  MessageSquare,
  PanelLeft,
  Search,
  SendHorizontal,
  ShieldCheck,
  SlidersHorizontal,
  Square,
  X,
  FileSearch,
  ListChecks,
  Play,
  Clock3,
} from "lucide-react";
import { ResearchMarkdown } from "../components/ResearchMarkdown";
import {
  NewConversation,
  WorkspaceBrand,
  WorkspaceSwitch,
  FlowMark,
} from "../WorkspaceSwitch";
import { ChatRail } from "./ChatRail";
import {
  ChatBackdrop,
  CharacterPicker,
  initialArtwork,
} from "./CharacterPicker";
import meter from "./portraits/meter.webp";
import { RoleMark } from "./RoleMark";
import { Popover } from "./Popover";
import { Records, date } from "./Records";
import { RuntimePicker } from "./RuntimePicker";
import { TurnStatus } from "./TurnStatus";
import { ChatUsage, TurnUsage } from "./Usage";
import { ApprovalRequest, permissionLabel, Permissions } from "./Permissions";
import { followProgress } from "./progress";
import {
  defaultConfig,
  effortsFor,
  empty,
  recall,
  remember,
  request,
} from "./api";
import type {
  Chat,
  Config,
  Meta,
  Overview,
  Project,
  Run,
  TurnOutput,
} from "./api";
import "./labflow.css";

const suggestions = [
  {
    icon: Lightbulb,
    label: "讨论研究思路",
    text: "先只讨论。帮我梳理以下研究想法，找出关键假设和最有力的反例。\n",
  },
  {
    icon: ListChecks,
    label: "设计对照实验",
    text: "请帮我设计一个能区分两种解释的最小对照实验，先不要运行。\n",
  },
  {
    icon: FileSearch,
    label: "检查实验进度",
    text: "请检查项目的实验记录和现有产物，告诉我已经完成了什么、还缺什么。不要修改文件或启动新实验。",
  },
];
function errorText(e: unknown) {
  return e instanceof Error ? e.message : "无法连接工作台";
}
type Panel =
  | "planner"
  | "executor"
  | "settings"
  | "permissions"
  | "records"
  | null;
function initialConfig(project: string, meta: Meta) {
  const cfg = {
    ...defaultConfig,
    planner: meta.default_planner || defaultConfig.planner,
  };
  try {
    Object.assign(cfg, JSON.parse(recall(project + ".config") || "{}"));
  } catch {
    /* Use defaults */
  }
  for (const key of ["planner", "executor"] as const) {
    // A missing key or launcher must not silently reroute the user's prompts.
    const profile = meta.profiles.find((p) => p.id === cfg[key]);
    const effort = `${key}_effort` as const;
    const model = `${key}_model` as const;
    if (!profile) {
      cfg[key] =
        key === "planner" && meta.default_planner
          ? meta.default_planner
          : defaultConfig[key];
      cfg[model] = "";
      cfg[effort] = "";
    } else if (!effortsFor(profile, cfg[model]).includes(cfg[effort])) {
      cfg[effort] = "";
    }
  }
  return cfg;
}

export default function LabFlow() {
  const [meta, setMeta] = useState<Meta>();
  const [project, setProject] = useState<Project>();
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    request<Meta>("meta")
      .then((data) => {
        if (active) {
          setMeta(data);
          setProject(
            data.projects.find((p) => p.id === recall("project")) ||
              data.projects[0],
          );
        }
      })
      .catch((e) => {
        if (active) setError(errorText(e));
      });
    return () => {
      active = false;
    };
  }, []);
  if (!meta)
    return (
      <div className="lf lf-loading">
        <FlowMark size={32} />
        {error || "正在连接 LabFlow…"}
        <a href="#lattice">返回 LATTICE</a>
      </div>
    );
  return (
    <Workspace
      key={project?.id}
      meta={meta}
      project={project}
      choose={(p) => {
        setProject(p);
        remember("project", p.id);
      }}
    />
  );
}

// Unsent text stays in this tab, separate from either runtime's history.
const drafts = new Map<string, string>();

function Workspace({
  meta,
  project,
  choose,
}: {
  meta: Meta;
  project?: Project;
  choose: (p: Project) => void;
}) {
  const pid = project?.id || "";
  const [config, setConfig] = useState(() => initialConfig(pid, meta));
  const [artwork, setArtwork] = useState(initialArtwork);
  const [panel, setPanel] = useState<Panel>(null);
  const [collapsed, setCollapsed] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const [error, setError] = useState("");
  const [search, setSearch] = useState(false);
  const [query, setQuery] = useState("");
  const [list, setList] = useState<Overview>(empty);
  const [chat, setChat] = useState<Chat>();
  const [loading, setLoading] = useState(!!pid);
  const draftKey = pid + "/" + (chat?.id || "new");
  const [draft, updateDraft] = useState(() => drafts.get(pid + "/new") || "");
  function setDraft(value: string) {
    if (value) drafts.set(draftKey, value);
    else drafts.delete(draftKey);
    updateDraft(value);
  }
  const [busy, setBusy] = useState(false);
  const [submitting, setSubmitting] = useState<Set<string>>(new Set());
  const guiding = submitting.has(draftKey);
  const [demo, setDemo] = useState<Run>();
  const navigation = useRef(0);
  const listing = useRef(0);
  const input = useRef<HTMLTextAreaElement>(null);
  const composer = useRef<HTMLDivElement>(null);
  const messages = useRef<HTMLDivElement>(null);
  const sticky = useRef(true);
  const active = chat?.state === "running";
  const pending = active || busy;
  const navigating = busy || loading;
  const background = list.chats.filter(
    (c) => c.state === "running" && c.id !== chat?.id,
  ).length;
  const label = (id: string) => meta.profiles.find((p) => p.id === id)?.label;
  const canSend =
    !!pid &&
    !!draft.trim() &&
    !pending &&
    !loading &&
    !guiding &&
    (meta.streaming || config.permission === "auto") &&
    !meta.profiles.some(
      (p) =>
        (config.planner === p.id ||
          (config.permission !== "read-only" && config.executor === p.id)) &&
        p.problem,
    );
  const visible = list.chats
    .filter((c) => c.title.toLowerCase().includes(query.trim().toLowerCase()))
    .map((c) =>
      chat && c.id === chat.id
        ? { ...chat, pending_approval: !!chat.approval }
        : c,
    );
  const refresh = useCallback(async () => {
    if (!pid) return empty;
    const ticket = ++listing.current;
    const items = await request<Overview>(pid + "/workspace");
    if (listing.current === ticket) setList(items);
    return items;
  }, [pid]);
  const open = useCallback(
    async (id: string) => {
      const ticket = ++navigation.current;
      setError("");
      setPanel(null);
      setNavOpen(false);
      setDemo(undefined);
      setLoading(true);
      try {
        const row = id ? await request<Chat>(pid + "/chats/" + id) : undefined;
        if (navigation.current !== ticket) return;
        setChat(row);
        setConfig(
          row ? { ...defaultConfig, ...row.config } : initialConfig(pid, meta),
        );
        updateDraft(drafts.get(pid + "/" + (id || "new")) || "");
        sticky.current = true;
        remember(pid + ".last", id);
      } catch (e) {
        if (navigation.current === ticket) setError(errorText(e));
      } finally {
        if (navigation.current === ticket) setLoading(false);
      }
    },
    [pid, meta],
  );
  useEffect(() => {
    if (!pid) return;
    let active = true;
    refresh()
      .then((items) => {
        if (!active) return;
        const last = recall(pid + ".last");
        const current = items.chats.find((c) => c.id === last);
        if (current) void open(current.id);
        else setLoading(false);
      })
      .catch((e) => {
        if (active) {
          setError(errorText(e));
          setLoading(false);
        }
      });
    return () => {
      active = false;
      navigation.current++;
      listing.current++;
    };
  }, [pid, refresh, open]);
  useEffect(() => {
    // Background chats only need a summary. Never let their progress replace
    // the selected chat, change the current draft or move the scroll position.
    if (!background || navigating) return;
    let alive = true;
    const poll = async () => {
      try {
        await refresh();
      } catch {
        // Retry quietly without hiding a foreground error or interrupting input.
      }
      if (alive) timeout = window.setTimeout(poll, 2500);
    };
    let timeout = window.setTimeout(poll, 2500);
    return () => {
      alive = false;
      clearTimeout(timeout);
    };
  }, [background, navigating, refresh]);
  useEffect(() => {
    if (!active || !chat || navigating) return;
    const ticket = navigation.current;
    return followProgress(
      pid + "/chats/" + chat.id,
      chat,
      !!meta.streaming,
      (row) => {
        if (navigation.current !== ticket) return;
        setChat(row);
        if (row.state !== "running" || row.started !== chat.started) {
          void refresh().catch((e) => {
            if (navigation.current === ticket) setError(errorText(e));
          });
        }
      },
      (e) => {
        if (navigation.current === ticket) setError(errorText(e));
      },
    );
  }, [
    active,
    chat?.id,
    chat?.started,
    meta.streaming,
    navigating,
    pid,
    refresh,
  ]);
  useEffect(() => {
    const close = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setDemo(undefined);
        setPanel(null);
        setNavOpen(false);
      }
    };
    const outside = (e: PointerEvent) => {
      if (panel !== "records" && !composer.current?.contains(e.target as Node))
        setPanel(null);
    };
    window.addEventListener("keydown", close);
    document.addEventListener("pointerdown", outside);
    return () => {
      window.removeEventListener("keydown", close);
      document.removeEventListener("pointerdown", outside);
    };
  }, [panel]);
  useEffect(() => {
    const box = messages.current;
    if (box && sticky.current) box.scrollTop = box.scrollHeight;
  }, [
    chat?.id,
    chat?.messages.length,
    chat?.stage,
    chat?.preview,
    chat?.output,
    chat?.usage,
    chat?.guidance,
    chat?.approval,
    pending,
    demo,
  ]);
  useEffect(() => {
    const field = input.current;
    if (field) {
      field.style.height = "auto";
      field.style.height = Math.min(180, field.scrollHeight) + "px";
    }
  }, [draft, chat?.id, loading]);
  function change(c: Config) {
    setConfig(c);
    remember(pid + ".config", JSON.stringify(c));
  }
  function toggle(key: Panel) {
    setPanel((prev) => (prev === key ? null : key));
  }
  async function send() {
    if (!canSend) return;
    const ticket = ++navigation.current;
    setBusy(true);
    setError("");
    setPanel(null);
    sticky.current = true;
    try {
      // A still-running pre-0.4 server rejects the two new options.
      const legacy = !meta.profiles[0]?.models;
      const row = await request<Chat>(pid + "/messages", {
        ...config,
        permission: meta.streaming ? config.permission : undefined,
        planner_effort: legacy ? undefined : config.planner_effort,
        executor_effort: legacy ? undefined : config.executor_effort,
        text: draft,
        chat_id: chat?.id ?? null,
      });
      if (navigation.current !== ticket) return;
      setChat(row);
      drafts.delete(draftKey);
      updateDraft("");
      remember(pid + ".last", row.id);
      await refresh();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  async function guide() {
    if (
      !active ||
      !chat?.started ||
      !meta.streaming ||
      navigating ||
      guiding ||
      !draft.trim()
    )
      return;
    const ticket = navigation.current;
    setSubmitting((prev) => new Set(prev).add(draftKey));
    setError("");
    setPanel(null);
    sticky.current = true;
    try {
      await request(pid + "/chats/" + chat.id + "/guidance", {
        started: chat.started,
        text: draft,
      });
      if (drafts.get(draftKey) === draft) {
        drafts.delete(draftKey);
        if (navigation.current === ticket) updateDraft("");
      }
    } catch (e) {
      if (navigation.current === ticket) setError(errorText(e));
    } finally {
      setSubmitting((prev) => {
        const next = new Set(prev);
        next.delete(draftKey);
        return next;
      });
    }
  }
  async function stop() {
    if (!active || !chat || navigating) return;
    ++navigation.current;
    setBusy(true);
    try {
      setChat(await request<Chat>(pid + "/chats/" + chat.id + "/stop", {}));
      await refresh();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  async function preview() {
    setBusy(true);
    setPanel(null);
    setNavOpen(false);
    setError("");
    try {
      setDemo(await request<Run>("demo", {}));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  const noHistory = !chat && !loading;
  const turns =
    chat?.messages.filter((m) => m.role === "user" && !m.guidance).length || 0;
  const guideable = active && meta.streaming && !!chat.started;
  let turn = 0;
  function message(m: TurnOutput, i: number, live = false) {
    if (m.role === "user") {
      const guidance = live || m.guidance;
      if (!guidance) turn++;
      const latest = turn === turns;
      // Older chats only have a timestamp for the most recent turn.
      const started = m.started ?? (latest ? chat?.started : undefined);
      const when = started && date(started);
      const usage = (latest && active ? chat?.usage : undefined) ?? m.usage;
      return (
        <div
          className={"lf-user" + (guidance ? " lf-guidance" : "")}
          key={i}
          data-role="user"
        >
          <div className="lf-turn-label">
            {guidance ? (
              "YOU · 追加引导"
            ) : (
              <>
                <span className="lf-turn-number">
                  {String(turn).padStart(2, "0")}
                </span>
                YOU
                {when && (
                  <time className="lf-turn-time" dateTime={started}>
                    {when} 北京时间
                  </time>
                )}
                <TurnUsage usage={usage} profiles={meta.profiles} />
              </>
            )}
          </div>
          <div className="lf-question">{m.text}</div>
          {m.error && (
            <small>
              {m.error}
              {!active && !navigating && !draft && (
                <button
                  className="lf-restore"
                  onClick={() => {
                    setDraft(m.text);
                    input.current?.focus();
                  }}
                >
                  放回输入框
                </button>
              )}
            </small>
          )}
        </div>
      );
    }
    const runtime = (chat?.config ?? config)[
      m.role === "assistant" ? "planner" : "executor"
    ];
    return (
      <Answer
        key={i}
        text={m.text}
        role={m.role}
        name={m.name || label(runtime) || runtime}
        intermediate={m.intermediate}
      />
    );
  }
  return (
    <div className={"lf" + (collapsed ? " lf-collapsed" : "")}>
      {navOpen && (
        <button
          className="sidebar-backdrop"
          aria-label="关闭导航"
          onClick={() => setNavOpen(false)}
        />
      )}
      <aside
        className={"sidebar" + (navOpen ? " is-open" : "")}
        aria-label="LabFlow 导航"
      >
        <div className="brand">
          <WorkspaceBrand solo={meta.standalone} />
        </div>
        {!meta.standalone && <WorkspaceSwitch lab />}
        <NewConversation
          disabled={!pid || navigating}
          onClick={() => {
            void open("");
            setQuery("");
            setTimeout(() => input.current?.focus(), 0);
          }}
        />
        <div className="nav-section-label">
          项目<span>{meta.projects.length}</span>
        </div>
        <div className="lf-projects">
          {meta.projects.map((p) => (
            <button
              title={p.path}
              className={"lf-link" + (pid === p.id ? " current" : "")}
              aria-current={pid === p.id ? "true" : undefined}
              disabled={navigating}
              key={p.id}
              onClick={() => {
                setNavOpen(false);
                choose(p);
              }}
            >
              {p.id === pid ? <FolderOpen size={17} /> : <Folder size={17} />}
              <span>{p.name}</span>
              {p.id === pid && <Check size={14} />}
            </button>
          ))}
          {!pid && <span className="history-empty">暂未连接项目</span>}
        </div>
        <div className="nav-section-label lf-chat-section">
          对话
          {background > 0 && (
            <span role="status">{background} 个对话在后台运行</span>
          )}
          <button
            className="lf-icon"
            aria-label="搜索 LabFlow 对话"
            disabled={!pid}
            onClick={() => {
              setQuery("");
              setSearch(!search);
            }}
          >
            <Search size={15} />
          </button>
        </div>
        {search && (
          <input
            className="lf-search"
            placeholder="搜索标题"
            value={query}
            autoFocus
            onChange={(e) => setQuery(e.target.value)}
          />
        )}
        <div className="lf-history">
          {visible.map((row) => (
            <button
              key={row.id}
              className={
                "conversation-nav" + (row.id === chat?.id ? " is-active" : "")
              }
              aria-current={row.id === chat?.id ? "page" : undefined}
              disabled={navigating}
              onClick={() => void open(row.id)}
              title={row.title}
            >
              {row.pending_approval ? (
                <ShieldCheck size={15} />
              ) : row.state === "running" ? (
                <LoaderCircle size={15} className="lf-spin" aria-hidden />
              ) : (
                <MessageSquare size={15} />
              )}
              <span>
                <strong>{row.title}</strong>
                <small>
                  {label(row.config.planner)} ·{" "}
                  {row.pending_approval
                    ? "待确认"
                    : row.state === "running"
                      ? "运行中"
                      : row.state === "stopped"
                        ? "已停止"
                        : row.state === "error"
                          ? "出错"
                          : date(row.updated)}
                </small>
                <ChatUsage totals={row.totals} />
              </span>
              {row.id === chat?.id && <span className="active-dot" />}
            </button>
          ))}
          {!visible.length && (
            <div className="history-empty">
              {query ? "没有匹配的对话" : "还没有对话"}
            </div>
          )}
        </div>
        <div className="lf-side-end">
          <button
            className="lf-link"
            onClick={() => void preview()}
            disabled={pending || loading}
          >
            <Play size={15} />
            离线实验示例
          </button>
          {pid && (
            <button
              className="lf-link"
              onClick={() => {
                setNavOpen(false);
                setPanel("settings");
              }}
              disabled={pending}
            >
              <SlidersHorizontal size={16} />
              工作流设置
            </button>
          )}
        </div>
      </aside>
      <main className="lf-main">
        {!noHistory && artwork && <ChatBackdrop artwork={artwork} />}
        <header className="lf-head">
          <button
            className="lf-icon lf-mobile-menu"
            aria-label="打开导航"
            aria-description={
              background ? `${background} 个对话在后台运行` : undefined
            }
            onClick={() => setNavOpen(true)}
          >
            <Menu size={18} />
            {background > 0 && <span className="active-dot" aria-hidden />}
          </button>
          <button
            className="lf-icon lf-collapse"
            aria-label={collapsed ? "打开导航" : "收起导航"}
            aria-description={
              background ? `${background} 个对话在后台运行` : undefined
            }
            onClick={() => setCollapsed(!collapsed)}
          >
            <PanelLeft size={16} />
            {collapsed && background > 0 && (
              <span className="active-dot" aria-hidden />
            )}
          </button>
          <b>LabFlow</b>
          <ChevronRight size={13} />
          <span title={project?.path}>
            {chat?.title || project?.name || "离线体验"}
          </span>
          <div className="lf-spacer" />
          {noHistory && artwork && (
            <img
              className="lf-meter"
              src={meter}
              alt="1.048596"
              title="世界线变动率 · 1.048596"
            />
          )}
          {!!turns && (
            <span className="lf-count">
              {String(turns).padStart(2, "0")} <small>TURNS</small>
            </span>
          )}
          <button
            className="lf-action"
            onClick={() => {
              toggle("records");
              void refresh().catch((e) => setError(errorText(e)));
            }}
            disabled={!pid}
          >
            <History size={16} />
            运行记录
          </button>
        </header>
        <div className={"lf-content" + (noHistory ? " fresh" : "")}>
          {!loading && chat && (
            <ChatRail
              key={chat.id}
              chat={chat}
              container={messages}
              onJump={() => {
                sticky.current = false;
              }}
            />
          )}
          {loading ? (
            <div className="lf-wait">
              <LoaderCircle className="lf-spin" size={18} />
              正在读取项目…
            </div>
          ) : !chat ? (
            <div
              className={
                "lf-column lf-intro" + (artwork ? " lf-illustrated" : "")
              }
            >
              <CharacterPicker current={artwork} onChange={setArtwork} />
              <h1>{pid ? "今天想研究什么？" : "从一次对照实验开始"}</h1>
              <p>
                {pid ? (
                  <>
                    先和 Planner 推敲想法，
                    <wbr />
                    <span className="lf-handoff">
                      需要实验时再交给 Executor。
                    </span>
                  </>
                ) : (
                  "用一组本地合成数据，观察阈值如何影响误报和召回。"
                )}
              </p>
            </div>
          ) : (
            <div
              className="lf-messages"
              ref={messages}
              onScroll={(e) => {
                const b = e.currentTarget;
                sticky.current =
                  b.scrollHeight - b.scrollTop - b.clientHeight < 90;
              }}
            >
              <div className="lf-column">
                {chat.messages.map((m, i) => message(m, i))}
                {active && (
                  <div className="lf-current">
                    {chat.output
                      ? chat.output.map((m, i) => message(m, i, true))
                      : chat.preview && (
                          <Answer
                            text={chat.preview}
                            role="assistant"
                            name={label(chat.config.planner)}
                          />
                        )}
                    <TurnStatus chat={chat} profiles={meta.profiles} />
                    {chat.approval && (
                      <ApprovalRequest
                        key={chat.approval.id}
                        path={pid + "/chats/" + chat.id}
                        approval={chat.approval}
                        executor={
                          label(chat.config.executor) || chat.config.executor
                        }
                        project={project?.path || ""}
                      />
                    )}
                    {!!chat.guidance?.length && (
                      <section className="lf-queue" aria-label="排队中的引导">
                        <strong>引导已排队 · 等待转交 Planner</strong>
                        {chat.guidance.map((item) => (
                          <div key={item.id}>{item.text}</div>
                        ))}
                      </section>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}
          {!loading && (
            <div className="lf-column lf-input-area">
              {error && (
                <div role="alert" className="lf-error">
                  <CircleAlert size={16} />
                  {error}
                  <button
                    className="lf-icon"
                    aria-label="关闭提示"
                    onClick={() => setError("")}
                  >
                    <X size={15} />
                  </button>
                </div>
              )}
              {!!pid ? (
                <div className="lf-composer" ref={composer}>
                  <div className="lf-controls">
                    <RuntimePicker
                      role="planner"
                      profiles={meta.profiles}
                      config={config}
                      open={panel === "planner"}
                      onToggle={() => toggle("planner")}
                      onChange={change}
                      fixedRuntime={!!chat}
                      disabled={pending}
                    />
                    <div className="lf-bridge">
                      <button
                        className="lf-icon lf-swap"
                        title={chat ? "新建对话可交换角色" : "交换角色"}
                        aria-label="交换角色"
                        disabled={pending || !!chat}
                        onClick={() => {
                          setPanel(null);
                          change({
                            ...config,
                            planner: config.executor,
                            executor: config.planner,
                            executor_model: config.planner_model,
                            planner_model: config.executor_model,
                            executor_effort: config.planner_effort,
                            planner_effort: config.executor_effort,
                          });
                        }}
                      >
                        <ArrowRightLeft size={15} />
                      </button>
                    </div>
                    <RuntimePicker
                      role="executor"
                      profiles={meta.profiles}
                      config={config}
                      open={panel === "executor"}
                      onToggle={() => toggle("executor")}
                      onChange={change}
                      disabled={pending}
                    />
                  </div>
                  <div className="lf-editor">
                    <textarea
                      ref={input}
                      readOnly={busy || guiding}
                      aria-label="发送给 Planner 的消息"
                      rows={noHistory ? 3 : 2}
                      placeholder={
                        guideable
                          ? "补充要求，按 Enter 追加引导给 Planner…"
                          : active
                            ? "本轮仍在进行，可以先写下一个问题…"
                            : noHistory
                              ? "写下研究问题、假设，或一项想验证的实验…"
                              : "继续和 Planner 讨论…"
                      }
                      maxLength={40000}
                      value={draft}
                      onFocus={() => setPanel(null)}
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (
                          e.key === "Enter" &&
                          !e.shiftKey &&
                          !e.nativeEvent.isComposing
                        ) {
                          e.preventDefault();
                          if (guideable) void guide();
                          else void send();
                        }
                      }}
                    />
                    <div className="lf-tools">
                      <Permissions
                        config={config}
                        open={panel === "permissions"}
                        disabled={pending}
                        supported={!!meta.streaming}
                        toggle={() => toggle("permissions")}
                        onChange={(permission) => {
                          change({ ...config, permission });
                          setPanel(null);
                        }}
                      />
                      <button
                        className="lf-config"
                        onClick={() => toggle("settings")}
                        aria-label="设置轮数和时限"
                        aria-description={`单次派工最多 ${config.rounds} 轮，共 ${config.minutes} 分钟`}
                        title="单次派工的总预算，点击查看说明或调整"
                        aria-expanded={panel === "settings"}
                        disabled={pending}
                      >
                        <SlidersHorizontal size={15} />
                        {config.rounds} 轮 <span>·</span> {config.minutes} 分钟
                      </button>
                      {panel === "settings" && (
                        <Popover label="工作流设置">
                          <div className="lf-pop-title">
                            <Clock3 size={16} />
                            单次派工总预算
                            <button
                              className="lf-icon"
                              aria-label="关闭设置"
                              onClick={() => setPanel(null)}
                            >
                              <X size={15} />
                            </button>
                          </div>
                          <button
                            className="lf-option"
                            onClick={() => setPanel("permissions")}
                          >
                            <ShieldCheck size={15} />
                            权限设置 · {permissionLabel(config.permission)}
                            <ChevronRight size={15} />
                          </button>
                          <label className="lf-field">
                            沟通轮数
                            <input
                              type="number"
                              aria-describedby="lf-budget-description"
                              min="1"
                              max="20"
                              value={config.rounds || ""}
                              onChange={(e) =>
                                change({
                                  ...config,
                                  rounds: Math.min(
                                    20,
                                    Math.trunc(+e.target.value),
                                  ),
                                })
                              }
                              onBlur={() =>
                                change({
                                  ...config,
                                  rounds: Math.max(1, config.rounds),
                                })
                              }
                            />
                          </label>
                          <label className="lf-field">
                            总时限（分钟）
                            <input
                              type="number"
                              aria-describedby="lf-budget-description"
                              min="1"
                              max="1440"
                              value={config.minutes || ""}
                              onChange={(e) =>
                                change({
                                  ...config,
                                  minutes: Math.min(
                                    1440,
                                    Math.trunc(+e.target.value),
                                  ),
                                })
                              }
                              onBlur={() =>
                                change({
                                  ...config,
                                  minutes: Math.max(1, config.minutes),
                                })
                              }
                            />
                          </label>
                          <p id="lf-budget-description">
                            首次执行、每次答疑和补交各计一轮，等待答复也计时。预算只用于本次派工，与你和
                            Planner 的对话次数无关。
                          </p>
                          {config.executor === "codex" && (
                            <>
                              <label className="lf-field">
                                Codex 原生问答
                                <input
                                  type="checkbox"
                                  aria-describedby="lf-native-description"
                                  checked={config.native}
                                  onChange={(e) =>
                                    change({
                                      ...config,
                                      native: e.target.checked,
                                    })
                                  }
                                />
                              </label>
                              <p id="lf-native-description">
                                开启后，Codex
                                可在执行中提出带选项的问题，Planner
                                可直接回答。关闭后，Codex 将问题写进报告，由
                                Planner 复核时答复。
                              </p>
                            </>
                          )}
                        </Popover>
                      )}
                      {config.executor === "codex" ? (
                        <button
                          className="lf-transport"
                          onClick={() => toggle("settings")}
                          aria-expanded={panel === "settings"}
                          title="查看 Codex 问答方式"
                          disabled={pending}
                        >
                          {config.native ? "原生问答" : "报告式问答"}
                        </button>
                      ) : (
                        <span className="lf-transport">执行端仅可读写文件</span>
                      )}
                      <div className="lf-spacer" />
                      {guideable && !!draft.trim() ? (
                        <button
                          className="lf-config lf-guide"
                          aria-label="追加引导"
                          onClick={() => void guide()}
                          disabled={navigating || guiding}
                          title="转交 Planner。运行时不支持中途引导时，当前回复结束后自动续发。"
                        >
                          {guiding ? (
                            <LoaderCircle size={15} className="lf-spin" />
                          ) : (
                            <SendHorizontal size={15} />
                          )}
                          追加引导
                        </button>
                      ) : (
                        <span className="lf-hint">Shift + Enter 换行</span>
                      )}
                      {active ? (
                        <button
                          className="lf-send"
                          aria-label="停止本轮"
                          onClick={() => void stop()}
                          disabled={busy}
                        >
                          停止 <Square size={13} fill="currentColor" />
                        </button>
                      ) : (
                        <button
                          className="lf-send"
                          aria-label="发送消息"
                          disabled={!canSend}
                          onClick={() => void send()}
                        >
                          {busy ? (
                            <LoaderCircle className="lf-spin" size={18} />
                          ) : (
                            <>
                              发送 <CornerDownLeft size={15} />
                            </>
                          )}
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="lf-onboard">
                  <button
                    className="lf-action"
                    disabled={busy}
                    onClick={() => void preview()}
                  >
                    <Play size={15} />
                    {busy ? "正在执行…" : "运行离线示例"}
                  </button>
                  <p>在后端启动时指定课题目录，即可开启真实对话。</p>
                  <code>lattice serve --labflow-project /path/to/project</code>
                </div>
              )}
              {noHistory && pid && (
                <div className="lf-prompts">
                  {suggestions.map((s) => (
                    <button
                      key={s.label}
                      disabled={busy}
                      onClick={() => {
                        setDraft(s.text);
                        input.current?.focus();
                      }}
                    >
                      <s.icon size={15} />
                      {s.label}
                      <ArrowUpRight size={13} />
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </main>
      {panel === "records" && (
        <Records project={pid} overview={list} close={() => setPanel(null)} />
      )}
      {demo && (
        <>
          <button
            className="lf-scrim"
            aria-label="返回对话"
            onClick={() => setDemo(undefined)}
          />
          <article className="lf-demo" role="dialog" aria-label="离线实验结果">
            <div className="lf-pop-title">
              <ChartNoAxesCombined size={18} />
              离线实验结果
              <button
                className="lf-icon"
                aria-label="关闭示例"
                onClick={() => setDemo(undefined)}
              >
                <X size={16} />
              </button>
            </div>
            <h2>提高阈值能减少误报吗？</h2>
            <p>{demo.summary}</p>
            {demo.evidence?.map((s) => (
              <div key={s} className="lf-evidence">
                {s}
              </div>
            ))}
            <small>本机合成数据 · 真实 MCP 和 Python 计算 · 未调用模型</small>
          </article>
        </>
      )}
    </div>
  );
}

const Answer = memo(function Answer({
  text,
  name,
  role,
  intermediate,
}: {
  text: string;
  name?: string;
  role: "assistant" | "executor";
  intermediate?: boolean;
}) {
  const executor = role === "executor";
  return (
    <article className="lf-agent" data-role={role}>
      <h3>
        <RoleMark role={executor ? "executor" : "planner"} size={18} />
        {executor ? "Executor" : "Planner"}
        <span>{name}</span>
        {executor ? (
          <span>中间输出 · 未验收</span>
        ) : (
          intermediate && <span>中间输出</span>
        )}
      </h3>
      <ResearchMarkdown
        disallowedElements={["img"]}
        components={{
          table: ({ children }) => (
            <div className="lf-table">
              <table>{children}</table>
            </div>
          ),
          a: (props) => (
            <a href={props.href} rel="noreferrer" target="_blank">
              {props.children}
            </a>
          ),
        }}
      >
        {text}
      </ResearchMarkdown>
    </article>
  );
});
