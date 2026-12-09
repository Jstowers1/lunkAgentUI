import { useState } from "react";
import { colorFor, type Agent, type OrchState, type Transcript } from "../api";
import type { VaultContext } from "../vault";
import Thinking, { latestLine } from "./Thinking";
import VaultContextPanel from "./VaultContext";

type Side = "planner" | "coder";

type Props = {
  side: Side;
  state: OrchState | null;
  transcript: Transcript | null;
  vaultContext?: VaultContext | null;
  onClose: () => void;
  onOpenAgent: (index: number) => void;
  onMaximize: () => void;
  onSteer?: (note: string) => void;
};

const CUTE = ["🛠️", "🧩", "🔮", "🚀", "🍀", "🐝", "🧠", "⚙️", "🦊", "🌱"];

export function cuteFor(index: number): string {
  return CUTE[index % CUTE.length];
}

export function plannerStatus(s: OrchState | null): string {
  if (!s) return "not_started";
  if (s.phase === "orchestrator") return "running";
  if (!s.plan) return "not_started";
  if (s.phase === "failed") return "failed";
  if (s.phase === "done") return "done";
  return "running";
}

export function coderStatus(s: OrchState | null): string {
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
      style={{ background: color, boxShadow: `0 0 10px ${color}` }}
    />
  );
}

function Chevron({ dir }: { dir: "left" | "right" }) {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d={dir === "left" ? "M15 6l-6 6 6 6" : "M9 6l6 6-6 6"} />
    </svg>
  );
}

/** Status light sits above the panel title, as asked.*/
function PanelHead({
  status,
  title,
  note,
  side,
  onClose,
  onMaximize,
  onCollapse,
}: {
  status: string;
  title: string;
  note?: string;
  side: Side;
  onClose: () => void;
  onMaximize: () => void;
  onCollapse: () => void;
}) {
  return (
    <div className="shrink-0 border-b border-white/10 px-3 pb-2 pt-3">
      <div className="flex items-center justify-between">
        <Dot color={colorFor(status)} pulse={status === "running"} />
        <div className="flex items-center gap-1">
          <button
            onClick={onCollapse}
            title={`Collapse ${title} rail`}
            aria-label={`Collapse ${title} rail`}
            aria-expanded={true}
            className="rail-toggle rounded-md p-1 text-mute hover:bg-white/10 hover:text-fg"
          >
            <Chevron dir={side === "planner" ? "left" : "right"} />
          </button>
          <button
            onClick={onMaximize}
            title="Open in the main pane"
            className="rounded-md p-1 text-mute hover:bg-white/10 hover:text-fg"
          >
            <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round">
              <path d="M4 9V4h5M20 15v5h-5M15 4h5v5M9 20H4v-5" />
            </svg>
          </button>
          <button
            onClick={onClose}
            title="Close"
            className="rounded-md p-1 text-mute hover:bg-white/10 hover:text-fg"
          >
            <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>
      </div>
      <h2 className="mt-1.5 text-[12px] font-bold uppercase tracking-[0.18em] text-fg">
        {title}
      </h2>
      {note && <p className="text-[11px] text-mute">{note}</p>}
    </div>
  );
}

function Section({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="mt-3">
      <p className="mb-1 text-[10px] uppercase tracking-[0.16em] text-mute/80">{label}</p>
      {children}
    </div>
  );
}

function AgentCard({
  agent,
  lines,
  onClick,
}: {
  agent: Agent;
  lines: string[];
  onClick: () => void;
}) {
  const output = lines.length ? lines : agent.log_tail ? [agent.log_tail] : [];
  const preview = latestLine(output);
  return (
    <div
      data-agent={agent.index}
      className="rounded-xl border border-white/10 bg-white/[0.04] p-2.5 transition-colors hover:border-accent/50 hover:bg-white/[0.08]"
    >
      <button onClick={onClick} className="w-full text-left">
        <div className="flex items-start gap-2">
          <span className="text-base leading-none">{cuteFor(agent.index)}</span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[12px] font-semibold text-fg" title={agent.title}>
              {agent.title || `Agent ${agent.index + 1}`}
            </p>
            <p className="truncate text-[10px] text-mute">{agent.branch}</p>
          </div>
          <Dot color={colorFor(agent.status)} pulse={agent.status === "running"} />
        </div>
        <div className="mt-2 flex items-center gap-2 text-[10px] text-mute">
          <span className="rounded-full bg-white/10 px-1.5 py-0.5 uppercase tracking-wide">
            {agent.status}
          </span>
          <span className="truncate">model {agent.model}</span>
        </div>
        {preview && (
          <p className="mt-1.5 line-clamp-2 break-words text-[10px] leading-snug text-fg/55" title={preview}>
            {preview}
          </p>
        )}
      </button>
      <div className="mt-2">
        <Thinking
          title={`Agent ${agent.index + 1} thinking`}
          lines={output}
          live={agent.status === "running"}
          empty="No output yet."
          compact
        />
      </div>
    </div>
  );
}

export default function Rail({
  side,
  state,
  transcript,
  vaultContext,
  onClose,
  onOpenAgent,
  onMaximize,
  onSteer,
}: Props) {
  const [note, setNote] = useState("");
  const [expanded, setExpanded] = useState(false);
  const agents = state?.agents || [];
  const plan = state?.plan;
  const active = agents.filter((a) => a.status === "running").length;
  const label = side === "planner" ? "Planner" : "Coders";
  const status = side === "planner" ? plannerStatus(state) : coderStatus(state);
  const count = side === "planner" ? plan?.tasks.length || 0 : agents.length;

  if (!expanded) {
    return (
      <div
        className="rail rail-compact glass flex h-full shrink-0 flex-col items-center overflow-hidden border-y-0 py-3"
        data-rail={side}
        data-expanded="false"
      >
        <Dot color={colorFor(status)} pulse={status === "running"} />
        <button
          onClick={() => setExpanded(true)}
          title={`Expand ${label} rail`}
          aria-label={`Expand ${label} rail`}
          aria-expanded={false}
          className="rail-toggle mt-2 rounded-md p-1 text-mute hover:bg-white/10 hover:text-fg"
        >
          <Chevron dir={side === "planner" ? "right" : "left"} />
        </button>
        <button
          onClick={() => setExpanded(true)}
          title={`Expand ${label} rail`}
          aria-label={`Expand ${label} rail`}
          className="rail-letters my-auto text-mute hover:text-fg"
        >
          {label}
        </button>
        {count > 0 && (
          <span
            className="mb-1 rounded-full bg-white/10 px-1.5 py-0.5 text-[10px] font-semibold text-mute"
            title={`${count} ${side === "planner" ? "tasks" : "agents"}`}
          >
            {count}
          </span>
        )}
        <button
          onClick={onMaximize}
          title={`Show ${label} in the main pane`}
          className="rounded-md p-1 text-mute hover:bg-white/10 hover:text-fg"
        >
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor"
            strokeWidth="2" strokeLinecap="round">
            <path d="M4 9V4h5M20 15v5h-5M15 4h5v5M9 20H4v-5" />
          </svg>
        </button>
        <button
          onClick={onClose}
          title="Close"
          className="rounded-md p-1 text-mute hover:bg-white/10 hover:text-fg"
        >
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor"
            strokeWidth="2" strokeLinecap="round">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </div>
    );
  }

  return (
    <div
      className="rail rail-wide glass flex h-full shrink-0 flex-col overflow-hidden border-y-0"
      data-rail={side}
      data-expanded="true"
    >
      {side === "planner" ? (
        <>
          <PanelHead
            status={status}
            title={label}
            note={transcript?.planner_model || "agy"}
            side={side}
            onClose={onClose}
            onMaximize={onMaximize}
            onCollapse={() => setExpanded(false)}
          />
          <div className="scroll-thin flex-1 space-y-1 overflow-y-auto px-3 pb-4">
            <Section label="Sent by Hermes">
              <p className="whitespace-pre-wrap rounded-lg bg-black/25 p-2 text-[11px] leading-snug text-fg/80">
                {transcript?.job?.prompt || "Nothing sent yet."}
              </p>
            </Section>
            <Section label="Vault context">
              <VaultContextPanel context={vaultContext ?? null} compact />
            </Section>
            <Section label={`${transcript?.planner_model || "agy"} thinking`}>
              <Thinking
                title="Planner thinking process"
                lines={transcript?.planner || []}
                live={state?.phase === "orchestrator"}
                defaultOpen
                empty="No planner output yet."
                compact
              />
            </Section>
            <Section label="Orchestrator thinking">
              <Thinking
                title="Orchestrator thinking process"
                lines={transcript?.notes || []}
                live={["orchestrator", "worker", "validator"].includes(state?.phase || "")}
                empty="No orchestrator notes yet."
                compact
              />
            </Section>
            {plan && (
              <Section label="Tasks">
                <div className="space-y-1.5">
                  {plan.tasks.map((t, i) => {
                    const a = agents[i];
                    return (
                      <div key={i} className="flex gap-2 rounded-lg bg-white/[0.04] px-2 py-1.5">
                        <Dot
                          color={colorFor(a ? a.status : "not_started")}
                          pulse={a?.status === "running"}
                        />
                        <div className="min-w-0">
                          <p className="truncate text-[11px] text-fg">{t.title}</p>
                          <p className="line-clamp-2 text-[10px] text-mute">{t.brief}</p>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </Section>
            )}
            {(plan?.verify || []).length > 0 && (
              <Section label="Verify">
                {(plan?.verify || []).map((v, i) => (
                  <p key={i} className="truncate text-[10px] text-mute">
                    $ {v}
                  </p>
                ))}
              </Section>
            )}
            {onSteer && state?.phase === "orchestrator" && (
              <Section label="Steer before the workers start">
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const text = note.trim();
                    if (!text) return;
                    setNote("");
                    onSteer(text);
                  }}
                  className="flex gap-1"
                >
                  <input
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder="Add a note to the plan"
                    className="min-w-0 flex-1 rounded-md border border-white/10 bg-black/30 px-2 py-1 text-[11px] text-fg outline-none focus:border-accent"
                  />
                  <button
                    type="submit"
                    className="rounded-md bg-white/10 px-2 text-[11px] text-fg hover:bg-white/20"
                  >
                    Add
                  </button>
                </form>
              </Section>
            )}
          </div>
        </>
      ) : (
        <>
          <PanelHead
            status={status}
            title={label}
            note={`${agents.length} agent${agents.length === 1 ? "" : "s"}, ${active} active`}
            side={side}
            onClose={onClose}
            onMaximize={onMaximize}
            onCollapse={() => setExpanded(false)}
          />
          <div className="scroll-thin flex-1 space-y-2 overflow-y-auto px-3 pb-4 pt-3">
            {agents.length === 0 && (
              <p className="text-[12px] text-mute">
                No worker started. Send a prompt with Smart on.
              </p>
            )}
            {agents.map((a) => {
              const full = transcript?.agents?.find((row) => row.index === a.index);
              return (
                <AgentCard
                  key={a.index}
                  agent={a}
                  lines={full?.lines || a.lines || []}
                  onClick={() => onOpenAgent(a.index)}
                />
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
