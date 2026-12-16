import { useEffect, useMemo, useState } from "react";
import { webui, type ModelCatalog, type ModelGroup, type ModelOption } from "../api";

type Props = {
  server: string;
  sessionId: string;
  model: string;
  plannerModel: string;
  workerModel: string;
  onChatModel: (model: string) => void;
  onPlannerModel: (model: string) => void;
  onWorkerModel: (model: string) => void;
  onBack: () => void;
};

type Choice = { option: ModelOption; group: ModelGroup };

function choicesFor(catalog: ModelCatalog | null): Choice[] {
  const out: Choice[] = [];
  for (const group of catalog?.groups || []) {
    for (const option of [...(group.models || []), ...(group.extra_models || [])]) {
      if (option?.id) out.push({ option, group });
    }
  }
  return out;
}

function groupName(group?: ModelGroup): string {
  return group?.provider || group?.provider_id || "Models";
}

function providerFor(group?: ModelGroup): string {
  //The id is what the API routes on; the display name is not.
  const p = String(group?.provider_id || "").trim();
  return !p || /^default$/i.test(p) ? "" : p;
}

export default function Models({
  server,
  sessionId,
  model,
  plannerModel,
  workerModel,
  onChatModel,
  onPlannerModel,
  onWorkerModel,
  onBack,
}: Props) {
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null);
  const [selected, setSelected] = useState(model);
  const [defaultModel, setDefaultModel] = useState("");
  const [filter, setFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [status, setStatus] = useState("");
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    setSelected(model);
  }, [model]);

  useEffect(() => {
    let alive = true;
    setNote("");
    webui
      .models(server)
      .then((next) => {
        if (!alive) return;
        setCatalog(next);
        setDefaultModel(next.default_model || "");
      })
      .catch((e) => {
        if (alive) setNote(String(e));
      });
    return () => {
      alive = false;
    };
  }, [server, reloadKey]);

  const choices = useMemo(() => choicesFor(catalog), [catalog]);
  /*The planner is a different harness with its own model ids.*/
  const planners = catalog?.planner_models || [];
  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    if (!needle) return choices;
    return choices.filter((c) =>
      `${c.option.label || ""} ${c.option.id} ${groupName(c.group)}`
        .toLowerCase()
        .includes(needle),
    );
  }, [choices, filter]);
  const selectedChoice =
    choices.find((c) => c.option.id === selected) ||
    choices.find((c) => c.option.label === selected) ||
    null;

  async function useInChat() {
    if (!selectedChoice) return;
    if (!sessionId) {
      setNote("Open a chat before swapping its model.");
      return;
    }
    setBusy(true);
    setStatus("");
    setNote("");
    try {
      const provider = providerFor(selectedChoice.group) || undefined;
      await webui.setSessionModel(server, sessionId, selectedChoice.option.id, provider);
      onChatModel(selectedChoice.option.id);
      setStatus(`This chat now uses ${selectedChoice.option.label || selectedChoice.option.id}.`);
    } catch (e) {
      setNote(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function makeDefault() {
    if (!selectedChoice) return;
    setBusy(true);
    setStatus("");
    setNote("");
    try {
      const provider = providerFor(selectedChoice.group) || undefined;
      await webui.setDefaultModel(server, selectedChoice.option.id, provider);
      setDefaultModel(selectedChoice.option.id);
      setStatus(`New chats will use ${selectedChoice.option.label || selectedChoice.option.id}.`);
    } catch (e) {
      setNote(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-white/10 px-3 py-2">
        <button
          onClick={onBack}
          className="rounded-lg px-2 py-1 text-[12px] text-accent hover:bg-white/10"
        >
          ‹ Back
        </button>
        <div className="min-w-0">
          <p className="text-[11px] uppercase tracking-[0.16em] text-mute">Models</p>
          <p className="truncate text-[10px] text-mute/70">
            {catalog?.active_provider ? `active provider: ${catalog.active_provider}` : "view and swap models"}
          </p>
        </div>
        <button
          onClick={() => {
            setCatalog(null);
            setReloadKey((n) => n + 1);
          }}
          className="ml-auto rounded-lg border border-white/10 px-2 py-1 text-[11px] text-mute hover:bg-white/10 hover:text-fg"
          title="Reload the model catalog"
        >
          Refresh
        </button>
      </div>

      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-3 py-3">
        <div className="grid gap-2 sm:grid-cols-3">
          <div className="rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2">
            <p className="text-[10px] uppercase tracking-widest text-mute">This chat</p>
            <p className="mt-1 truncate text-[12px] text-fg" title={model}>
              {model || "provider default"}
            </p>
          </div>
          <div className="rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2">
            <p className="text-[10px] uppercase tracking-widest text-mute">Default for new chats</p>
            <p className="mt-1 truncate text-[12px] text-fg" title={defaultModel}>
              {defaultModel || "not reported"}
            </p>
          </div>
          <div className="rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2">
            <p className="text-[10px] uppercase tracking-widest text-mute">Catalog</p>
            <p className="mt-1 truncate text-[12px] text-fg">
              {choices.length} models{filter ? ` · ${shown.length} shown` : ""}
            </p>
          </div>
        </div>

        <div className="mt-3 grid gap-2 sm:grid-cols-2">
          <label className="block">
            <span className="text-[10px] uppercase tracking-widest text-mute">Smart planner</span>
            <select
              value={plannerModel}
              onChange={(e) => onPlannerModel(e.target.value)}
              className="mt-1 w-full rounded-lg border border-white/10 bg-black/30 px-2.5 py-1.5 text-[12px] text-fg outline-none focus:border-accent"
            >
              <option value="">Service default</option>
              {(planners.length ? planners : choices.map((c) => c.option)).map((m) => (
                <option key={`planner-${m.id}`} value={m.id}>
                  {m.label || m.id}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="text-[10px] uppercase tracking-widest text-mute">Smart workers</span>
            <select
              value={workerModel}
              onChange={(e) => onWorkerModel(e.target.value)}
              className="mt-1 w-full rounded-lg border border-white/10 bg-black/30 px-2.5 py-1.5 text-[12px] text-fg outline-none focus:border-accent"
            >
              <option value="">Service default</option>
              {choices.map((c, i) => (
                <option key={`worker-${c.group.provider_id || c.group.provider}-${c.option.id}-${i}`} value={c.option.id}>
                  {groupName(c.group)} · {c.option.label || c.option.id}
                </option>
              ))}
            </select>
          </label>
        </div>
        <p className="mt-1 text-[10px] text-mute/60">
          Planner and worker picks apply to the next Smart run.
        </p>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          <input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Filter models"
            className="min-w-[160px] flex-1 rounded-lg bg-black/30 px-2 py-1.5 text-[12px] text-fg outline-none focus:ring-1 focus:ring-accent"
          />
          <button
            onClick={() => {
              setCatalog(null);
              setReloadKey((n) => n + 1);
            }}
            className="rounded-lg border border-white/10 px-2.5 py-1.5 text-[11px] text-mute hover:bg-white/10 hover:text-fg"
          >
            Refresh
          </button>
        </div>

        {note && <p className="mt-2 text-[11px] text-accent">{note}</p>}
        {status && <p className="mt-2 text-[11px] text-done">{status}</p>}

        <div className="mt-3 space-y-3">
          {(filter ? shown : choices).length === 0 && (
            <p className="text-[12px] text-mute">
              {catalog ? "No models returned." : "Loading models…"}
            </p>
          )}
          {groupModels(filter ? shown : choices).map(([provider, rows]) => (
            <section key={provider}>
              <p className="mb-1 text-[10px] uppercase tracking-[0.16em] text-mute/80">{provider}</p>
              <div className="grid gap-1 sm:grid-cols-2">
                {rows.map((c) => {
                  const id = c.option.id;
                  const active = id === selected;
                  const current = id === model;
                  const fallback = id === defaultModel;
                  return (
                    <button
                      key={`${provider}-${id}-${c.option.label || ""}`}
                      onClick={() => setSelected(id)}
                      className={
                        "flex min-w-0 items-center gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors " +
                        (active
                          ? "border-accent/70 bg-accent/15"
                          : "border-white/10 bg-white/[0.03] hover:border-accent/40 hover:bg-white/[0.07]")
                      }
                      title={id}
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12px] text-fg">
                          {c.option.label || id}
                        </span>
                        <span className="block truncate text-[10px] text-mute">{id}</span>
                      </span>
                      <span className="flex shrink-0 flex-col items-end gap-0.5 text-[9px] uppercase tracking-wide">
                        {current && <span className="text-accent">chat</span>}
                        {fallback && <span className="text-done">default</span>}
                      </span>
                    </button>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-2 border-t border-white/10 px-3 py-2">
        <span className="min-w-0 flex-1 truncate text-[11px] text-mute">
          {selectedChoice
            ? `Selected: ${selectedChoice.option.label || selectedChoice.option.id}`
            : "Pick a model"}
        </span>
        <button
          onClick={() => void makeDefault()}
          disabled={!selectedChoice || busy}
          className="rounded-lg border border-white/15 px-2.5 py-1.5 text-[11px] text-fg hover:bg-white/10 disabled:opacity-40"
        >
          Set as default
        </button>
        <button
          onClick={() => void useInChat()}
          disabled={!selectedChoice || busy || !sessionId}
          className="rounded-lg bg-accent px-2.5 py-1.5 text-[11px] font-semibold text-white disabled:opacity-40"
        >
          Use in this chat
        </button>
      </div>
    </div>
  );
}

function groupModels(choices: Choice[]): [string, Choice[]][] {
  const rows = new Map<string, Choice[]>();
  for (const choice of choices) {
    const key = groupName(choice.group);
    const list = rows.get(key) || [];
    list.push(choice);
    rows.set(key, list);
  }
  return [...rows.entries()];
}
