import { useLayoutEffect, useRef, type ReactNode } from "react";

// Anchor the panel to its control in either the full canvas or the compact chat.
export function Popover({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = panel.current!;
    const trigger = el.previousElementSibling as HTMLElement;
    function place() {
      const anchor = trigger.getBoundingClientRect();
      const gap = 10;
      const below = window.innerHeight - anchor.bottom;
      const above = anchor.top;
      const down = below >= el.offsetHeight + 2 * gap || below >= above;
      const left = Math.min(
        window.innerWidth - el.offsetWidth - gap,
        Math.max(gap, anchor.left + anchor.width / 2 - el.offsetWidth / 2),
      );
      const top = Math.max(
        gap,
        Math.min(
          window.innerHeight - el.offsetHeight - gap,
          down ? anchor.bottom + gap : anchor.top - el.offsetHeight - gap,
        ),
      );
      el.style.left = left + "px";
      el.style.top = top + "px";
    }
    const observer = new ResizeObserver(place);
    observer.observe(el);
    observer.observe(trigger);
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, []);
  return (
    <div className="lf-pop" ref={panel} role="dialog" aria-label={label}>
      {children}
    </div>
  );
}
