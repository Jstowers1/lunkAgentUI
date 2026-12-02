import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  configFromUrl,
  loadConfig,
  saveConfig,
  smartOn,
  setSmart,
  orch as orchApi,
  webui,
  type Config,
  type Msg,
  type OrchState,
} from "./api";
import Chat from "./components/Chat";
import Header from "./components/Header";
import PhaseBar from "./components/PhaseBar";
import Rail from "./components/Rail";
import Setup from "./components/Setup";

const SESSION_KEY = "lunkagent.session";

/** Opens a URL in the system browser. Falls back when not under Tauri.*/
async function openExternal(url: string) {
  try {
    const { openUrl } = await import("@tauri-apps/plugin-opener");
    await openUrl(url);
  } catch {
    window.open(url, "_blank");
  }
}

export default function App() {
  const [cfg, setCfg] = useState<Config>(() => configFromUrl() || loadConfig());
  const [state, setState] = useState<OrchState | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [streaming, setStreaming] = useState("");
  const [busy, setBusy] = useState(false);
  const [smart, setSmartState] = useState(smartOn);
  const [model, setModel] = useState("");
  const [error, setError] = useState("");
  const [sessionId, setSessionId] = useState(
    () => localStorage.getItem(SESSION_KEY) || "",
  );
  const [plannerWide, setPlannerWide] = useState(true);
  const [coderWide, setCoderWide] = useState(true);
  const [centerRail, setCenterRail] = useState<"planner" | "coder" | null>(null);
  const [drawer, setDrawer] = useState<"planner" | "coder" | null>(null);
  const [narrow, setNarrow] = useState(
    () => typeof window !== "undefined" && window.innerWidth < 768,
  );
  const esRef = useRef<EventSource | null>(null);

  useEffect(() => {
    const onResize = () => setNarrow(window.innerWidth < 768);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const running = useMemo(
    () => ["orchestrator", "worker", "validator"].includes(state?.phase || ""),
    [state],
  );

  /*Poll the pipeline. One second while it works, five when idle.*/
  useEffect(() => {
    if (!cfg.server) return;
    let alive = true;
    let timer: number | undefined;

    const tick = async () => {
      try {
        const next = await orchApi.state(cfg.server);
        if (!alive) return;
        setState(next);
        const active = ["orchestrator", "worker", "validator"].includes(next.phase);
        timer = window.setTimeout(tick, active ? 1000 : 5000);
      } catch {
        if (alive) timer = window.setTimeout(tick, 5000);
      }
    };
    tick();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [cfg.server]);

  /*Load the saved session, or the newest one, or a fresh one.*/
  useEffect(() => {
    if (!cfg.server) return;
    let alive = true;
    (async () => {
      try {
        const list = await webui.sessions(cfg.server);
        const rows = list.sessions || [];
        //Trust the saved session; only pick or make one when it is gone
        let id = sessionId || rows[0]?.session_id || "";
        if (!id) id = (await webui.create(cfg.server, cfg.cwd)).session_id;
        let detail;
        try {
          detail = await webui.session(cfg.server, id);
        } catch {
          id = rows[0]?.session_id || (await webui.create(cfg.server, cfg.cwd)).session_id;
          detail = await webui.session(cfg.server, id);
        }
        if (!alive || !id) return;
        setSessionId(id);
        localStorage.setItem(SESSION_KEY, id);
        if (detail.session?.model) setModel(detail.session.model);
        setMessages(normalize(detail.session?.messages || []));
      } catch (e) {
        if (alive) setError(String(e));
      }
    })();
    return () => {
      alive = false;
    };
    //A new server means a new session list
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cfg.server]);

  const send = useCallback(
    async (text: string) => {
      if (!cfg.server) return;
      setError("");
      setMessages((m) => [...m, { role: "user", content: text }]);

      if (smart) {
        //The pipeline reports progress through the rails, not the chat
        try {
          const res = await orchApi.send(cfg.server, text, cfg.cwd);
          if (!res.ok) setError(res.reason || "the pipeline is busy");
        } catch (e) {
          setError(String(e));
        }
        return;
      }

      setBusy(true);
      setStreaming("");
      try {
        const started = await webui.start(cfg.server, {
          session_id: sessionId,
          message: text,
          workspace: cfg.cwd || undefined,
        });
        if (started.effective_model) setModel(started.effective_model);
        const es = new EventSource(webui.streamUrl(cfg.server, started.stream_id));
        esRef.current = es;
        let answer = "";

        es.addEventListener("token", (ev) => {
          try {
            answer += JSON.parse((ev as MessageEvent).data).text || "";
            setStreaming(answer);
          } catch {
            /* a malformed chunk is skipped, not fatal */
          }
        });

        const finish = async () => {
          es.close();
          esRef.current = null;
          setBusy(false);
          setStreaming("");
          try {
            const detail = await webui.session(cfg.server, sessionId);
            setMessages(normalize(detail.session?.messages || []));
          } catch {
            if (answer) setMessages((m) => [...m, { role: "assistant", content: answer }]);
          }
        };

        es.addEventListener("done", finish);
        es.addEventListener("stream_end", finish);
        es.addEventListener("apperror", (ev) => {
          try {
            setError(JSON.parse((ev as MessageEvent).data).message || "stream error");
          } catch {
            setError("stream error");
          }
          void finish();
        });
        es.onerror = () => void finish();
      } catch (e) {
        setBusy(false);
        setError(String(e));
      }
    },
    [cfg, smart, sessionId],
  );

  const stop = useCallback(async () => {
    esRef.current?.close();
    esRef.current = null;
    if (cfg.server) {
      try {
        await orchApi.stop(cfg.server);
      } catch {
        /* stopping an idle pipeline is not an error */
      }
    }
    setBusy(false);
    setStreaming("");
  }, [cfg]);

  const cwd = state?.job?.cwd || cfg.cwd;

  const pipelineLines = useMemo(() => {
    if (!state || state.phase === "idle") return [] as string[];
    const out: string[] = [];
    if (state.phase === "orchestrator") out.push("Thinking with AGY");
    if (state.plan) out.push("Here is the plan");
    if (state.agents.length) out.push(`Sending ${state.agents.length} agents`);
    if (state.phase === "validator") out.push("Validating and merging");
    if (state.phase === "done") out.push("Done");
    if (state.phase === "failed") out.push("Failed, check the coder rail");
    return out;
  }, [state]);

  if (!cfg.server) {
    return (
      <Setup
        cfg={cfg}
        onSave={(next) => {
          saveConfig(next);
          setCfg(next);
        }}
      />
    );
  }

  const rail = (side: "planner" | "coder", wide: boolean, toggle: () => void) => (
    <Rail
      side={side}
      state={state}
      wide={wide}
      onToggle={toggle}
      onExpand={() => {
        setCenterRail(side);
        setDrawer(null);
      }}
    />
  );

  return (
    <div className="flex h-full flex-col">
      <Header
        cfg={cfg}
        state={state}
        compact={narrow}
        onCwd={(next) => {
          const nextCfg = { ...cfg, cwd: next };
          saveConfig(nextCfg);
          setCfg(nextCfg);
        }}
        onOpenWebui={() => void openExternal(`${cfg.server}/webui/`)}
        onToggle={(side) => {
          if (narrow) setDrawer((d) => (d === side ? null : side));
          else if (side === "planner") setPlannerWide((v) => !v);
          else setCoderWide((v) => !v);
        }}
      />

      <div className="relative flex min-h-0 flex-1">
        {!narrow && rail("planner", plannerWide, () => setPlannerWide((v) => !v))}
        <main className="flex min-w-0 flex-1 flex-col">
          <PhaseBar state={state} />
          {centerRail ? (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="flex items-center gap-3 border-b border-line px-3 py-1.5">
                <button
                  onClick={() => setCenterRail(null)}
                  className="rounded px-2 py-0.5 text-[12px] text-accent hover:bg-raise"
                >
                  ‹ Back
                </button>
                <span className="text-[12px] uppercase tracking-wide text-mute">
                  {centerRail}
                </span>
              </div>
              <div className="flex min-h-0 flex-1">
                {rail(centerRail, true, () => setCenterRail(null))}
              </div>
            </div>
          ) : (
            <Chat
              messages={messages}
              streaming={streaming}
              busy={busy || running}
              smart={smart}
              onSmart={(on) => {
                setSmart(on);
                setSmartState(on);
              }}
              onSend={(t) => void send(t)}
              onStop={() => void stop()}
              model={model}
              cwd={cwd}
              error={error}
              lines={pipelineLines}
            />
          )}
        </main>
        {!narrow && rail("coder", coderWide, () => setCoderWide((v) => !v))}

        {narrow && drawer && (
          <div className="absolute inset-0 z-20 flex bg-black/60">
            <div className="max-h-full overflow-y-auto">
              {rail(drawer, true, () => setDrawer(null))}
            </div>
            <div className="flex-1" onClick={() => setDrawer(null)} />
          </div>
        )}
      </div>
    </div>
  );
}

/** Keeps only user and assistant rows with text.*/
function normalize(rows: Msg[]): Msg[] {
  return rows
    .filter((m) => m && (m.role === "user" || m.role === "assistant"))
    .map((m) => ({ role: m.role, content: String(m.content ?? "") }))
    .filter((m) => m.content.trim().length > 0);
}
