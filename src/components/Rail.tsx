import { colorFor, type OrchState } from "../api";

type Side = "planner" | "coder";
type Props = {
  side: Side;
  state: OrchState | null;
  wide: boolean;
  onToggle: () => void;
  onExpand: () => void;
};

function plannerStatus(s: OrchState | null): string {
  if (!s) return "not_started";
  if (s.phase === "orchestrator") return "running";
  if (!s.plan) return "not_started";
  if (s.phase === "failed") return "failed";
  if (s.phase === "done") return "done";
  return "running";
}

function coderStatus(s: OrchState | null): string {
  const agents = s?.agents || [];
  if (!agents.length) return s?.phase === "failed" ? "failed" : "not_started";
  if (agents.some((a) => a.status === "failed")) return "failed";
  if (agents.some((a) => a.status === "running")) return "running";
  if (agents.every((a) => a.status === "done")) return "done";
  return "not_started";
}

function Dot({ color, pulse }: { color: string; pulse?: boolean }) {
  return (
    <span
      className={"h-2.5 w-2.5 shrink-0 rounded-full " + (pulse ? "pulse" : "")}
      style={{ background: color }}
    />
  );
}

function Row({
  dot,
  title,
  note,
  pulse,
}: {
  dot: string;
  title: string;
  note?: string;
  pulse?: boolean;
}) {
  return (
    <div className="flex gap-2 rounded-md border border-line/60 bg-panel/60 px-2 py-1.5">
      <Dot color={dot} pulse={pulse} />
      <div className="min-w-0 flex-1">
        <p className="truncate text-[12px] text-fg" title={title}>
          {title}
        </p>
        {note && <p className="truncate text-[11px] text-mute">{note}</p>}
      </div>
    </div>
  );
}

function Chevron({ dir }: { dir: "left" | "right" }) {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2">
      <path d={dir === "left" ? "M15 6l-6 6 6 6" : "M9 6l6 6-6 6"} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export default function Rail({ side, state, wide, onToggle, onExpand }: Props) {
  const label = side === "planner" ? "Planner" : "Coder";
  const status = side === "planner" ? plannerStatus(state) : coderStatus(state);
  const agents = state?.agents || [];
  const plan = state?.plan;

  if (!wide) {
    return (
      <aside className="flex w-[46px] shrink-0 flex-col items-center gap-3 border-line bg-panel/40 py-3 md:border-x">
        <Dot color={colorFor(status)} pulse={status === "running"} />
        <button
          onClick={onToggle}
          className="rounded p-1 text-mute hover:bg-raise hover:text-fg"
          title={`Open ${label}`}
        >
          <Chevron dir={side === "planner" ? "right" : "left"} />
        </button>
        <div className="flex flex-1 items-center justify-center">
          <span className="rail-letters text-mute">{label}</span>
        </div>
        {side === "coder" && agents.length > 0 && (
          <span className="text-[10px] text-mute">{agents.length}</span>
        )}
        <button
          onClick={onExpand}
          className="rounded p-1 text-mute hover:bg-raise hover:text-fg"
          title={`Show ${label} in the main pane`}
        >
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2">
            <path d="M4 9V4h5M20 15v5h-5M15 4h5v5M9 20H4v-5" strokeLinecap="round" />
          </svg>
        </button>
      </aside>
    );
  }

  return (
    <aside className="flex w-[300px] shrink-0 flex-col border-line bg-panel/40 md:border-x">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <Dot color={colorFor(status)} pulse={status === "running"} />
        <span className="text-[12px] font-semibold uppercase tracking-wide text-fg">{label}</span>
        <button
          onClick={onToggle}
          className="ml-auto rounded p-1 text-mute hover:bg-raise hover:text-fg"
          title={`Collapse ${label}`}
        >
          <Chevron dir={side === "planner" ? "left" : "right"} />
        </button>
      </div>

      <div className="scroll-thin flex-1 space-y-2 overflow-y-auto p-2">
        {side === "planner" && (
          <>
            <p className="px-1 text-[11px] uppercase tracking-wide text-mute">Plan</p>
            {plan ? (
              <>
                <p className="rounded-md border border-line/60 bg-panel/60 px-2 py-1.5 text-[12px] leading-snug text-fg">
                  {plan.summary || "No summary"}
                </p>
                {plan.tasks.map((t, i) => {
                  const agent = agents[i];
                  return (
                    <Row
                      key={i}
                      dot={colorFor(agent ? agent.status : "not_started")}
                      pulse={agent?.status === "running"}
                      title={`${i + 1}. ${t.title}`}
                      note={t.brief}
                    />
                  );
                })}
                {(plan.verify || []).length > 0 && (
                  <div className="space-y-1 px-1 pt-1">
                    <p className="text-[11px] uppercase tracking-wide text-mute">Verify</p>
                    {(plan.verify || []).map((v, i) => (
                      <p key={i} className="truncate text-[11px] text-mute">
                        $ {v}
                      </p>
                    ))}
                  </div>
                )}
              </>
            ) : (
              <p className="px-1 text-[12px] text-mute">
                Waiting for a prompt. Send one with Smart on.
              </p>
            )}
          </>
        )}

        {side === "coder" && (
          <>
            <div className="flex items-baseline justify-between px-1">
              <p className="text-[11px] uppercase tracking-wide text-mute">Agents</p>
              <span className="text-[11px] text-fg">{agents.length}</span>
            </div>
            {agents.length === 0 && (
              <p className="px-1 text-[12px] text-mute">No worker started yet.</p>
            )}
            {agents.map((a) => (
              <div
                key={a.index}
                className="rounded-md border border-line/60 bg-panel/60 px-2 py-1.5"
              >
                <div className="flex items-center gap-2">
                  <Dot color={colorFor(a.status)} pulse={a.status === "running"} />
                  <span className="text-[12px] text-fg">Agent {a.index + 1}</span>
                  <span className="ml-auto text-[10px] uppercase text-mute">{a.status}</span>
                </div>
                <p className="mt-1 truncate text-[11px] text-mute" title={a.branch}>
                  {a.branch}
                </p>
                {a.log_tail && (
                  <p className="mt-0.5 line-clamp-2 text-[11px] leading-snug text-mute/80">
                    {a.log_tail}
                  </p>
                )}
              </div>
            ))}
            {agents.length > 0 && (
              <p className="px-1 pt-1 text-[11px] text-mute">
                {agents[0].model || "model"} workers
              </p>
            )}
          </>
        )}
      </div>
    </aside>
  );
}
