import { useEffect, useMemo, useState } from "react";
import {
  colorFor,
  orch,
  type Agent,
  type OrchState,
  type Transcript,
} from "../api";
import type { VaultContext } from "../vault";
import { buildVaultGraph, layoutVaultGraph } from "../vaultGraph";
import { cuteFor } from "./Rail";
import Thinking from "./Thinking";
import VaultContextPanel from "./VaultContext";
import VaultGraphView from "./VaultGraph";

function Back({ onBack, label }: { onBack: () => void; label: string }) {
  return (
    <div className="flex shrink-0 items-center gap-3 border-b border-white/10 px-3 py-2">
      <button
        onClick={onBack}
        className="rounded-lg px-2 py-1 text-[12px] text-accent hover:bg-white/10"
      >
        ‹ Back
      </button>
      <span className="text-[11px] uppercase tracking-[0.16em] text-mute">{label}</span>
    </div>
  );
}

type PlannerTab = "sent" | "out" | "orchestrator" | "notes";

export function PlannerView({
  transcript,
  state,
  vaultContext,
  onBack,
  onOpenVaultPage,
}: {
  transcript: Transcript | null;
  state?: OrchState | null;
  vaultContext?: VaultContext | null;
  onBack: () => void;
  onOpenVaultPage?: (path: string) => void;
}) {
  const [tab, setTab] = useState<PlannerTab>("out");
  const notes = transcript?.notes || [];
  const live = ["orchestrator", "worker", "validator"].includes(state?.phase || "");
  const body =
    tab === "sent"
      ? transcript?.job?.prompt || ""
      : tab === "out"
        ? (transcript?.planner || []).join("\n")
        : (transcript?.notes || []).join("\n");

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Back onBack={onBack} label={`Planner · ${transcript?.planner_model || "agy"}`} />
      <div className="flex shrink-0 flex-wrap gap-1 px-3 pt-2">
        {(["sent", "out", "orchestrator", "notes"] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={
              "rounded-lg px-2 py-1 text-[11px] uppercase tracking-wide " +
              (tab === t ? "bg-white/15 text-fg" : "text-mute hover:bg-white/10")
            }
          >
            {t === "sent"
              ? "What Hermes sent"
              : t === "out"
                ? "Planner thinking"
                : t === "orchestrator"
                  ? "Orchestrator"
                  : "Notes"}
          </button>
        ))}
      </div>
      <div className="scroll-thin min-h-0 flex-1 space-y-2 overflow-y-auto px-3 py-3">
        {tab === "sent" ? (
          <>
            <pre className="whitespace-pre-wrap break-words rounded-xl bg-black/30 p-3 text-[12px] leading-relaxed text-fg/85">
              {body || "Nothing sent yet."}
            </pre>
            <VaultContextPanel context={vaultContext ?? null} onOpenPage={onOpenVaultPage} />
          </>
        ) : tab === "out" ? (
          <Thinking
            title={`${transcript?.planner_model || "Planner"} thinking process`}
            lines={transcript?.planner || []}
            live={state?.phase === "orchestrator"}
            defaultOpen
            empty="No planner output yet."
          />
        ) : tab === "orchestrator" ? (
          <>
            <div className="grid gap-2 sm:grid-cols-2">
              <div className="rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2">
                <p className="text-[10px] uppercase tracking-widest text-mute">Phase</p>
                <p className="mt-1 text-[12px] text-fg">{state?.phase || "idle"}</p>
              </div>
              <div className="rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2">
                <p className="text-[10px] uppercase tracking-widest text-mute">Job</p>
                <p className="mt-1 truncate text-[12px] text-fg">{state?.job?.id || "none"}</p>
              </div>
            </div>
            <VaultContextPanel context={vaultContext ?? null} onOpenPage={onOpenVaultPage} />
            <Thinking
              title="Orchestrator thinking"
              lines={notes}
              live={live}
              defaultOpen
              empty="No orchestrator notes yet."
            />
            {!!state?.plan?.summary && (
              <p className="rounded-xl bg-black/25 p-3 text-[12px] leading-relaxed text-fg/80">
                {state.plan.summary}
              </p>
            )}
          </>
        ) : (
          <pre className="whitespace-pre-wrap break-words rounded-xl bg-black/30 p-3 text-[12px] leading-relaxed text-fg/85">
            {body || "Nothing yet."}
          </pre>
        )}
      </div>
    </div>
  );
}

export function OrchestratorView({
  state,
  transcript,
  vaultContext,
  onBack,
  onOpenVaultPage,
}: {
  state: OrchState | null;
  transcript: Transcript | null;
  vaultContext?: VaultContext | null;
  onBack: () => void;
  onOpenVaultPage?: (path: string) => void;
}) {
  const live = ["orchestrator", "worker", "validator"].includes(state?.phase || "");
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Back onBack={onBack} label="Orchestrator" />
      <div className="scroll-thin min-h-0 flex-1 space-y-2 overflow-y-auto px-3 py-3">
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <Info label="Phase" value={state?.phase || "idle"} color={colorFor(state?.phase || "idle")} />
          <Info label="Job" value={state?.job?.id || "none"} />
          <Info label="Planner model" value={transcript?.planner_model || "service default"} />
          <Info label="Worker model" value={transcript?.worker_model || "service default"} />
        </div>

        <section className="rounded-xl border border-white/10 bg-white/[0.03] p-3">
          <p className="text-[10px] uppercase tracking-[0.16em] text-mute">
            Vault context sent to the planner
          </p>
          <div className="mt-2">
            <VaultContextPanel context={vaultContext ?? null} onOpenPage={onOpenVaultPage} />
          </div>
        </section>

        <section className="rounded-xl border border-white/10 bg-white/[0.03] p-3">
          <p className="text-[10px] uppercase tracking-[0.16em] text-mute">Prompt</p>
          <pre className="mt-2 whitespace-pre-wrap break-words rounded-lg bg-black/25 p-2 text-[11px] leading-relaxed text-fg/80">
            {transcript?.job?.prompt || "No prompt yet."}
          </pre>
        </section>

        <Thinking
          title="Orchestrator thinking process"
          lines={transcript?.notes || []}
          live={live}
          defaultOpen
          empty="The orchestrator has not emitted any notes yet."
        />

        {!!state?.plan?.tasks.length && (
          <section className="rounded-xl border border-white/10 bg-white/[0.03] p-3">
            <p className="text-[10px] uppercase tracking-[0.16em] text-mute">Plan</p>
            <div className="mt-2 space-y-1.5">
              {state.plan.tasks.map((task, index) => {
                const agent = state.agents.find((row) => row.index === index);
                return (
                  <div key={`${task.title}-${index}`} className="flex gap-2 rounded-lg bg-black/25 px-2 py-1.5">
                    <span
                      className="mt-1 h-2 w-2 shrink-0 rounded-full"
                      style={{ background: colorFor(agent?.status || "not_started") }}
                    />
                    <div className="min-w-0">
                      <p className="truncate text-[11px] text-fg">{task.title}</p>
                      <p className="line-clamp-2 text-[10px] text-mute">{task.brief}</p>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

function Info({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <div className="rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2">
      <p className="text-[10px] uppercase tracking-widest text-mute">{label}</p>
      <p className="mt-1 flex items-center gap-1.5 truncate text-[12px] text-fg" title={value}>
        {color && <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />}
        <span className="truncate">{value}</span>
      </p>
    </div>
  );
}

export function AgentView({
  agent,
  transcript,
  vaultContext,
  onBack,
  onOpenVaultPage,
}: {
  agent: Agent | null;
  transcript: Transcript | null;
  vaultContext?: VaultContext | null;
  onBack: () => void;
  onOpenVaultPage?: (path: string) => void;
}) {
  if (!agent) {
    return (
      <div className="flex min-h-0 flex-1 flex-col">
        <Back onBack={onBack} label="Agent" />
        <p className="p-4 text-[12px] text-mute">That agent is gone.</p>
      </div>
    );
  }
  //Lines live in the transcript; the state snapshot only has the tail
  const full = transcript?.agents?.find((a) => a.index === agent.index);
  const lines = full?.lines?.length
    ? full.lines
    : agent.lines?.length
      ? agent.lines
      : agent.log_tail
        ? [agent.log_tail]
        : [];
  const live = agent.status === "running";

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Back onBack={onBack} label={`Agent ${agent.index + 1}`} />
      <div className="shrink-0 border-b border-white/10 px-4 py-3">
        <div className="flex items-start gap-2">
          <span className="text-xl leading-none">{cuteFor(agent.index)}</span>
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-[14px] font-bold text-fg">{agent.title}</h2>
            <p className="text-[11px] text-mute">
              {agent.model} · {agent.branch}
            </p>
          </div>
          <span
            className="rounded-full px-2 py-0.5 text-[10px] uppercase tracking-wide"
            style={{ background: colorFor(agent.status) + "22", color: colorFor(agent.status) }}
          >
            {agent.status}
          </span>
        </div>
      </div>

      <div className="scroll-thin min-h-0 flex-1 space-y-2 overflow-y-auto px-4 py-3">
        <div className="ml-auto max-w-[88%] rounded-2xl rounded-br-sm bg-accent/15 px-3 py-2">
          <p className="text-[10px] uppercase tracking-widest text-accent/80">Orchestrator</p>
          <p className="whitespace-pre-wrap text-[12px] leading-relaxed text-fg/90">
            {agent.brief || transcript?.job?.prompt || ""}
          </p>
          <div className="mt-2 text-mute">
            <VaultContextPanel
              context={vaultContext ?? null}
              compact
              onOpenPage={onOpenVaultPage}
            />
          </div>
        </div>
        <Thinking
          title="Thought process"
          lines={lines}
          live={live}
          defaultOpen
          empty="No output captured for this agent yet."
        />
      </div>
    </div>
  );
}

type VaultMode = "notes" | "graph";

export function VaultView({
  server,
  initialPath,
  onBack,
  onOpenPage,
  onChanged,
}: {
  server: string;
  initialPath?: string;
  onBack: () => void;
  onOpenPage?: (path: string) => void;
  onChanged?: () => void;
}) {
  const [files, setFiles] = useState<string[]>([]);
  const [root, setRoot] = useState("");
  const [path, setPath] = useState("");
  const [text, setText] = useState("");
  const [dirty, setDirty] = useState(false);
  const [note, setNote] = useState("");
  const [filter, setFilter] = useState("");
  const [mode, setMode] = useState<VaultMode>("notes");
  const [treeKey, setTreeKey] = useState(0);
  const [graphKey, setGraphKey] = useState("");
  const [graphBusy, setGraphBusy] = useState(false);
  const [graphDone, setGraphDone] = useState(0);
  const [graphTotal, setGraphTotal] = useState(0);
  const [graph, setGraph] = useState<ReturnType<typeof layoutVaultGraph> | null>(null);

  useEffect(() => {
    let alive = true;
    setNote("");
    orch
      .vaultTree(server)
      .then((r) => {
        if (!alive) return;
        setFiles(r.files || []);
        setRoot(r.root || "");
        if (!r.ok) setNote(r.reason || "No vault configured on the backend.");
      })
      .catch((e) => {
        if (alive) setNote(String(e));
      });
    return () => {
      alive = false;
    };
  }, [server, treeKey]);

  useEffect(() => {
    if (!initialPath) return;
    setMode("notes");
    void open(initialPath);
    //Opening the same target again is intentionally a one-shot from the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialPath]);

  async function open(next: string) {
    setPath(next);
    setDirty(false);
    setNote("");
    try {
      const r = await orch.vaultFile(server, next);
      setText(r.text || "");
    } catch (e) {
      setNote(String(e));
    }
  }

  async function save() {
    try {
      await orch.vaultSave(server, path, text);
      setDirty(false);
      setNote("Saved on the backend.");
      onChanged?.();
      setGraphKey("");
      setGraph(null);
      setTreeKey((key) => key + 1);
    } catch (e) {
      setNote(String(e));
    }
  }

  const treeSignature = useMemo(() => files.join("\n"), [files]);

  useEffect(() => {
    if (mode !== "graph" || !files.length) return;
    if (graphKey === treeSignature) return;
    let alive = true;
    setGraphBusy(true);
    setGraphDone(0);
    setGraphTotal(files.length);
    setGraph(null);
    (async () => {
      const contents: Record<string, string> = {};
      let done = 0;
      for (let i = 0; i < files.length; i += 8) {
        const batch = files.slice(i, i + 8);
        const rows = await Promise.all(
          batch.map(async (file) => {
            try {
              const result = await orch.vaultFile(server, file);
              return [file, result.text || ""] as const;
            } catch {
              return [file, ""] as const;
            }
          }),
        );
        if (!alive) return;
        for (const [file, body] of rows) contents[file] = body;
        done += batch.length;
        setGraphDone(done);
      }
      if (!alive) return;
      setGraph(layoutVaultGraph(buildVaultGraph(files, contents)));
      setGraphKey(treeSignature);
      setGraphBusy(false);
    })();
    return () => {
      alive = false;
    };
  }, [mode, files, server, graphKey, treeSignature]);

  const shown = files.filter((f) => f.toLowerCase().includes(filter.toLowerCase()));

  function openPage(next: string) {
    setMode("notes");
    void open(next);
    onOpenPage?.(next);
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-white/10 px-3 py-2">
        <button
          onClick={onBack}
          className="rounded-lg px-2 py-1 text-[12px] text-accent hover:bg-white/10"
        >
          ‹ Back
        </button>
        <div className="flex rounded-lg bg-white/5 p-0.5">
          {(["notes", "graph"] as const).map((value) => (
            <button
              key={value}
              type="button"
              onClick={() => setMode(value)}
              className={
                "rounded-md px-2 py-1 text-[11px] capitalize " +
                (mode === value ? "bg-white/15 text-fg" : "text-mute hover:text-fg")
              }
            >
              {value}
            </button>
          ))}
        </div>
        <span className="min-w-0 truncate text-[10px] text-mute" title={root}>
          {files.length} pages{root ? ` · ${root}` : ""}
        </span>
        <button
          type="button"
          onClick={() => {
            setGraphKey("");
            setGraph(null);
            setTreeKey((key) => key + 1);
          }}
          className="ml-auto rounded-lg border border-white/10 px-2 py-1 text-[11px] text-mute hover:bg-white/10 hover:text-fg"
        >
          Refresh
        </button>
      </div>

      {mode === "notes" ? (
        <div className="flex min-h-0 flex-1 flex-col md:flex-row">
          <div className="flex max-h-40 shrink-0 flex-col border-b border-white/10 md:max-h-none md:w-64 md:border-b-0 md:border-r">
            <input
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter notes"
              className="m-2 rounded-lg bg-black/30 px-2 py-1.5 text-[12px] text-fg outline-none focus:ring-1 focus:ring-accent"
            />
            <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-1 pb-2">
              {shown.slice(0, 200).map((f) => (
                <button
                  key={f}
                  onClick={() => void open(f)}
                  className={
                    "block w-full truncate rounded-md px-2 py-1 text-left text-[11px] hover:bg-white/10 " +
                    (f === path ? "bg-white/10 text-fg" : "text-fg/70")
                  }
                  title={f}
                >
                  {f}
                </button>
              ))}
              {!shown.length && (
                <p className="px-2 py-1 text-[11px] text-mute">{root || "no notes"}</p>
              )}
            </div>
          </div>

          <div className="flex min-h-0 flex-1 flex-col">
            <div className="flex shrink-0 items-center gap-2 border-b border-white/10 px-3 py-1.5">
              <span className="truncate text-[11px] text-mute">{path || "Pick a note"}</span>
              <button
                onClick={() => void save()}
                disabled={!path || !dirty}
                className="ml-auto rounded-lg bg-accent px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-40"
              >
                Save
              </button>
            </div>
            {note && <p className="px-3 py-1 text-[11px] text-accent">{note}</p>}
            <textarea
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                setDirty(true);
              }}
              spellCheck={false}
              className="scroll-thin min-h-0 flex-1 resize-none bg-transparent px-3 py-3 text-[12px] leading-relaxed text-fg outline-none"
              placeholder="Open a note on the left."
            />
          </div>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col">
          {note && <p className="px-3 py-1 text-[11px] text-accent">{note}</p>}
          {graphBusy && (
            <div className="flex shrink-0 items-center gap-2 border-b border-white/10 px-3 py-1.5 text-[11px] text-mute">
              <span className="pulse h-2 w-2 rounded-full bg-accent" />
              Reading {graphDone}/{graphTotal} pages to build the graph…
            </div>
          )}
          {!files.length && !graphBusy ? (
            <p className="p-4 text-[12px] text-mute">
              {note || "No vault pages to graph."}
            </p>
          ) : graph ? (
            <VaultGraphView graph={graph} onOpenNote={openPage} />
          ) : (
            <p className="p-4 text-[12px] text-mute">Preparing the vault graph…</p>
          )}
        </div>
      )}
    </div>
  );
}
