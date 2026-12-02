import { useState } from "react";
import { colorFor, type Config, type OrchState } from "../api";

type Props = {
  cfg: Config;
  state: OrchState | null;
  onCwd: (cwd: string) => void;
  onOpenWebui: () => void;
  onToggle: (side: "planner" | "coder") => void;
  compact: boolean;
};

function projectName(cwd: string): string {
  const parts = cwd.replace(/\/+$/, "").split("/");
  return parts[parts.length - 1] || cwd || "No project";
}

export default function Header({
  cfg,
  state,
  onCwd,
  onOpenWebui,
  onToggle,
  compact,
}: Props) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(cfg.cwd);
  const phase = state?.phase || "idle";
  const cwd = state?.job?.cwd || cfg.cwd;

  return (
    <header className="safe-t shrink-0 border-b border-line bg-panel">
      <div className="flex h-12 items-center gap-2 px-2">
        <button
          onClick={onOpenWebui}
          title="Open the full Hermes WebUI"
          className="grid h-9 w-9 place-items-center rounded-lg bg-raise text-sm font-bold text-white hover:bg-line"
        >
          H
        </button>

        <button
          onClick={() => onToggle("planner")}
          title="Planner"
          className="grid h-9 w-9 place-items-center rounded-lg text-mute hover:bg-raise hover:text-fg md:hidden"
        >
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7">
            <path d="M4 6h16M4 12h10M4 18h13" strokeLinecap="round" />
          </svg>
        </button>

        <div className="relative min-w-0 flex-1">
          <button
            onClick={() => {
              setDraft(cwd);
              setOpen((v) => !v);
            }}
            className="mx-auto flex max-w-[420px] items-center gap-2 truncate rounded-lg border border-dashed border-line px-3 py-1.5 text-sm text-fg hover:border-accent"
            title="Current workspace. Click to swap."
          >
            <span className="truncate">{projectName(cwd)}</span>
            <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M6 9l6 6 6-6" strokeLinecap="round" />
            </svg>
          </button>

          {open && (
            <div className="absolute left-1/2 top-11 z-30 w-[min(92vw,420px)] -translate-x-1/2 rounded-lg border border-line bg-raise p-2 shadow-2xl">
              <p className="px-1 pb-2 text-[11px] uppercase tracking-wide text-mute">
                Working directory
              </p>
              <input
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    onCwd(draft.trim());
                    setOpen(false);
                  }
                }}
                placeholder="/home/you/code/project"
                className="w-full rounded-md border border-line bg-panel px-2 py-1.5 text-sm text-fg outline-none focus:border-accent"
              />
              <div className="mt-2 flex justify-end gap-2">
                <button
                  onClick={() => setOpen(false)}
                  className="rounded-md px-3 py-1 text-xs text-mute hover:text-fg"
                >
                  Cancel
                </button>
                <button
                  onClick={() => {
                    onCwd(draft.trim());
                    setOpen(false);
                  }}
                  className="rounded-md bg-accent px-3 py-1 text-xs font-semibold text-white"
                >
                  Use
                </button>
              </div>
            </div>
          )}
        </div>

        {!compact && (
          <div className="flex items-center gap-2 rounded-lg border border-line px-2 py-1">
            <span
              className={"h-2 w-2 rounded-full " + (phase === "idle" ? "pulse" : "")}
              style={{ background: colorFor(phase) }}
            />
            <span className="text-[11px] uppercase tracking-wide text-mute">{phase}</span>
          </div>
        )}

        <button
          onClick={() => onToggle("coder")}
          title="Coder"
          className="grid h-9 w-9 place-items-center rounded-lg text-mute hover:bg-raise hover:text-fg md:hidden"
        >
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7">
            <path d="M9 6L3 12l6 6M15 6l6 6-6 6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      </div>
    </header>
  );
}
