import { useEffect, useRef, useState } from "react";

type Props = {
  title?: string;
  lines: string[];
  live?: boolean;
  empty?: string;
  defaultOpen?: boolean;
  compact?: boolean;
};

export function latestLine(lines: string[]): string {
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    if (lines[i]?.trim()) return lines[i];
  }
  return "";
}

/**A live, collapsible output pane shared by planner, orchestrator and agents.*/
export default function Thinking({
  title = "Thinking process",
  lines,
  live,
  empty = "No output captured yet.",
  defaultOpen = false,
  compact = false,
}: Props) {
  const [open, setOpen] = useState(defaultOpen);
  const [full, setFull] = useState(false);
  const bodyRef = useRef<HTMLPreElement>(null);
  const count = lines.length;

  useEffect(() => {
    if (open && live && bodyRef.current) {
      bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
    }
  }, [count, open, live]);

  return (
    <section
      data-thinking="true"
      className="rounded-xl border border-white/10 bg-white/[0.03]"
    >
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-2.5 py-2 text-left"
      >
        <span className="w-3 shrink-0 text-[10px] text-mute">{open ? "▾" : "▸"}</span>
        <span className="min-w-0 flex-1 truncate text-[11px] font-semibold text-fg/85">
          {title}
        </span>
        {live && (
          <span className="shrink-0 rounded-full bg-accent/15 px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-accent">
            live
          </span>
        )}
        <span className="shrink-0 text-[10px] text-mute">
          {count} line{count === 1 ? "" : "s"}
        </span>
      </button>

      {open && (
        <div className="border-t border-white/[0.07] px-2.5 pb-2 pt-1.5">
          {count ? (
            <pre
              ref={bodyRef}
              className={
                "scroll-thin whitespace-pre-wrap break-words rounded-lg bg-black/25 p-2 text-[11px] leading-relaxed text-fg/75 " +
                (compact || !full ? "max-h-56" : "max-h-[60vh]") +
                " overflow-y-auto"
              }
            >
              {lines.join("\n")}
            </pre>
          ) : (
            <p className="px-1 py-1 text-[11px] text-mute">
              {live ? "Waiting for output…" : empty}
            </p>
          )}
          {count > 10 && (
            <button
              type="button"
              onClick={() => setFull((value) => !value)}
              className="mt-1.5 rounded-md px-1.5 py-0.5 text-[10px] text-accent hover:bg-white/10"
            >
              {full ? "Show less" : "Show all output"}
            </button>
          )}
        </div>
      )}
    </section>
  );
}
