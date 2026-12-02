import { useEffect, useState } from "react";
import { colorFor, orch, type Agent, type Transcript } from "../api";
import { cuteFor } from "./Rail";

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

export function PlannerView({
  transcript,
  onBack,
}: {
  transcript: Transcript | null;
  onBack: () => void;
}) {
  const [tab, setTab] = useState<"sent" | "out" | "notes">("out");
  const body =
    tab === "sent"
      ? transcript?.job?.prompt || ""
      : tab === "out"
        ? (transcript?.planner || []).join("\n")
        : (transcript?.notes || []).join("\n");

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Back onBack={onBack} label={`Planner · ${transcript?.planner_model || "agy"}`} />
      <div className="flex shrink-0 gap-1 px-3 pt-2">
        {(["sent", "out", "notes"] as const).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={
              "rounded-lg px-2 py-1 text-[11px] uppercase tracking-wide " +
              (tab === t ? "bg-white/15 text-fg" : "text-mute hover:bg-white/10")
            }
          >
            {t === "sent" ? "What Hermes sent" : t === "out" ? "Planner output" : "Notes"}
          </button>
        ))}
      </div>
      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-3 py-3">
        <pre className="whitespace-pre-wrap break-words rounded-xl bg-black/30 p-3 text-[12px] leading-relaxed text-fg/85">
          {body || "Nothing yet."}
        </pre>
      </div>
    </div>
  );
}

export function AgentView({
  agent,
  transcript,
  onBack,
}: {
  agent: Agent | null;
  transcript: Transcript | null;
  onBack: () => void;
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
  const lines = full?.lines?.length ? full.lines : agent.lines || [];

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
        </div>
        <div className="max-w-full rounded-2xl rounded-bl-sm bg-white/[0.05] px-3 py-2">
          <p className="text-[10px] uppercase tracking-widest text-mute">Thought process</p>
          <pre className="scroll-thin max-h-none whitespace-pre-wrap break-words text-[12px] leading-relaxed text-fg/80">
            {lines.join("\n") || "No output captured."}
          </pre>
        </div>
      </div>
    </div>
  );
}

export function VaultView({
  server,
  onBack,
}: {
  server: string;
  onBack: () => void;
}) {
  const [files, setFiles] = useState<string[]>([]);
  const [root, setRoot] = useState("");
  const [path, setPath] = useState("");
  const [text, setText] = useState("");
  const [dirty, setDirty] = useState(false);
  const [note, setNote] = useState("");
  const [filter, setFilter] = useState("");

  useEffect(() => {
    orch
      .vaultTree(server)
      .then((r) => {
        setFiles(r.files || []);
        setRoot(r.root || "");
        if (!r.ok) setNote("No vault configured on the backend.");
      })
      .catch((e) => setNote(String(e)));
  }, [server]);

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
    } catch (e) {
      setNote(String(e));
    }
  }

  const shown = files.filter((f) => f.toLowerCase().includes(filter.toLowerCase()));

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Back onBack={onBack} label="Vault" />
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
    </div>
  );
}
