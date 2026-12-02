import { colorFor, type OrchState } from "../api";

type Props = { state: OrchState | null };

const PHASES = ["orchestrator", "worker", "validator"] as const;

export default function PhaseBar({ state }: Props) {
  const phase = state?.phase || "idle";
  const running = ["orchestrator", "worker", "validator"].includes(phase);

  return (
    <div className="flex shrink-0 items-center gap-3 border-b border-line bg-panel/60 px-4 py-2">
      <h1 className="truncate text-sm font-semibold text-white">
        Hermes <span className="text-mute">-</span> Orchestrator
      </h1>
      <div className="ml-auto flex items-center gap-3">
        <div className="hidden items-center gap-1 sm:flex">
          {PHASES.map((p) => (
            <span
              key={p}
              title={p}
              className="h-1.5 w-6 rounded-full transition-colors"
              style={{
                background:
                  phase === p ? colorFor(p) : PHASES.indexOf(p) < PHASES.indexOf(phase as never) ? "#374151" : "#1f2937",
              }}
            />
          ))}
        </div>
        <span
          className={"h-2.5 w-2.5 rounded-full " + (running ? "pulse" : "")}
          style={{ background: colorFor(phase) }}
        />
        <span className="w-20 text-[11px] uppercase tracking-wide text-mute">{phase}</span>
      </div>
    </div>
  );
}
