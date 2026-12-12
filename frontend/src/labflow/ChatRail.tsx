import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import type { Chat, TurnOutput } from "./api";
import "./chatRail.css";

function excerpt(text: string) {
  return text.slice(0, 300).replace(/[*#`]/g, "").replace(/\s+/g, " ").trim();
}

function markers(chat: Chat) {
  const items: TurnOutput[] = [...chat.messages];
  if (chat.state === "running") {
    if (chat.output) items.push(...chat.output);
    else if (chat.preview)
      items.push({ role: "assistant", text: chat.preview });
  }
  let turn = 0,
    question = "";
  return items.map((item, index) => {
    const { text } = item;
    const user = item.role === "user";
    const guide = user && (item.guidance || index >= chat.messages.length);
    if (user && !guide) {
      turn++;
      question = text;
    }
    const label = user
      ? guide
        ? "追加引导"
        : "YOU"
      : item.role === "executor"
        ? "Executor"
        : "Planner";
    return { role: item.role, label, turn, text, question };
  });
}

type Props = {
  chat: Chat;
  container: RefObject<HTMLDivElement | null>;
  onJump: () => void;
};

export function ChatRail({ chat, container, onJump }: Props) {
  const entries = useMemo(() => markers(chat), [chat]);
  const rail = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(0);
  const [current, setCurrent] = useState(0);
  const [tip, setTip] = useState<{ index: number; y: number }>();
  const nodes = useRef<HTMLElement[]>([]);
  const count = entries.length;

  // The scroll container is a following sibling. On a direct history load
  // its ref becomes available after this component's layout effects.
  useEffect(() => {
    const box = container.current;
    if (!box) return;
    nodes.current = Array.from(
      box.querySelectorAll<HTMLElement>(".lf-user, article.lf-agent"),
    );
    let frame = 0;
    function update() {
      frame = 0;
      if (!box) return;
      const h = box.clientHeight;
      setHeight(h);
      let lo = 0,
        hi = nodes.current.length;
      const line = box.getBoundingClientRect().top + Math.min(110, h * 0.24);
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (nodes.current[mid].getBoundingClientRect().top <= line)
          lo = mid + 1;
        else hi = mid;
      }
      const bottom =
        box.scrollTop > 0 && box.scrollHeight - box.scrollTop <= h + 2;
      setCurrent(Math.max(0, (bottom ? nodes.current.length : lo) - 1));
    }
    const queue = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    update();
    const observer = new ResizeObserver(queue);
    observer.observe(box);
    if (box.firstElementChild) observer.observe(box.firstElementChild);
    box.addEventListener("scroll", queue, { passive: true });
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      box.removeEventListener("scroll", queue);
    };
  }, [container, count, chat.messages.length, chat.state]);

  useLayoutEffect(() => {
    const list = rail.current;
    const mark = list?.children[current] as HTMLElement | undefined;
    if (!list || !mark || list.matches(":hover, :focus-within")) return;
    if (
      mark.offsetTop < list.scrollTop ||
      mark.offsetTop + mark.offsetHeight > list.scrollTop + list.clientHeight
    )
      list.scrollTop = mark.offsetTop - list.clientHeight / 2;
  }, [current, height, count]);

  function jump(index: number) {
    const box = container.current,
      element = nodes.current[index];
    if (!box || !element) return;
    setTip(undefined);
    const top =
      box.scrollTop +
      element.getBoundingClientRect().top -
      box.getBoundingClientRect().top -
      18;
    const reduced = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    if (box.scrollHeight - box.clientHeight > top + 2) onJump();
    box.scrollTo({
      top: Math.max(0, top),
      behavior: reduced || chat.state === "running" ? "auto" : "smooth",
    });
    if (!reduced)
      element.animate(
        [
          { outline: "2px solid currentColor", outlineOffset: "3px" },
          { outline: "2px solid transparent", outlineOffset: "3px" },
        ],
        { duration: 950 },
      );
  }

  function preview(index: number, button: HTMLButtonElement) {
    const r = button.getBoundingClientRect();
    const y =
      r.top + r.height / 2 - container.current!.getBoundingClientRect().top;
    setTip({ index, y: Math.max(73, Math.min(height - 73, y)) });
  }

  if (count < 2 || height < 145) return null;
  const selected = tip && entries[tip.index];
  const next = tip && entries[tip.index + 1];
  const reply =
    selected?.role === "user" && next && next.role !== "user" ? next : null;
  return (
    <nav className="lf-rail" aria-label="对话快速定位" style={{ height }}>
      <div
        className="lf-rail-list"
        ref={rail}
        onMouseLeave={() => setTip(undefined)}
        onBlur={() => setTip(undefined)}
        onScroll={(e) => {
          const list = e.currentTarget;
          const focus = document.activeElement;
          if (
            focus instanceof HTMLButtonElement &&
            list.contains(focus) &&
            focus.matches(":focus-visible")
          ) {
            preview(Array.from(list.children).indexOf(focus), focus);
          } else setTip(undefined);
        }}
      >
        {entries.map(({ turn, label, role }, i) => (
          <button
            key={i}
            type="button"
            data-role={role}
            aria-label={"定位第 " + turn + " 轮 " + label}
            aria-current={i === current ? "location" : undefined}
            tabIndex={i === current ? 0 : -1}
            onMouseEnter={(e) => preview(i, e.currentTarget)}
            onFocus={(e) => preview(i, e.currentTarget)}
            onClick={() => jump(i)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setTip(undefined);
                return;
              }
              const next = {
                ArrowUp: i - 1,
                ArrowDown: i + 1,
                Home: 0,
                End: count - 1,
              }[e.key];
              if (next === undefined) return;
              e.preventDefault();
              const target = rail.current?.children[next] as
                | HTMLButtonElement
                | undefined;
              if (target) {
                target.focus({ preventScroll: true });
                target.scrollIntoView({ block: "nearest" });
                preview(next, target);
              }
            }}
          />
        ))}
      </div>
      {tip && selected && (
        <div
          role="tooltip"
          className="lf-rail-tip"
          data-role={selected.role}
          style={{ top: tip.y }}
        >
          <b>
            {String(selected.turn).padStart(2, "0")} · {selected.label}
          </b>
          {reply ? (
            <>
              <strong>{excerpt(selected.text)}</strong>
              <span>
                {reply.label} · {excerpt(reply.text)}
              </span>
            </>
          ) : (
            <>
              {selected.question && selected.text !== selected.question && (
                <strong>{excerpt(selected.question)}</strong>
              )}
              <span>{excerpt(selected.text)}</span>
            </>
          )}
        </div>
      )}
    </nav>
  );
}
