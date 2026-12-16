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
  type SessionRow,
  type Transcript,
  type Usage,
} from "./api";
import Chat from "./components/Chat";
import Header from "./components/Header";
import Rail from "./components/Rail";
import Models from "./components/Models";
import Settings from "./components/Settings";
import Setup from "./components/Setup";
import UpdatePopup from "./components/UpdatePopup";
import { AgentView, OrchestratorView, PlannerView, VaultView } from "./components/Views";
import WebUISettings from "./components/WebUISettings";
import Workspace from "./components/Workspace";
import {
  APP_VERSION,
  REPO_URL,
  UPDATE_URL,
  checkForUpdate,
  dismissUpdate,
  updateIsDismissed,
  type AvailableUpdate,
} from "./update";
import { vaultContextFor, type VaultContext } from "./vault";

const SESSION_KEY = "lunkagent.session";
//Long chats paint slowly past a few hundred rows, so keep the tail
const MESSAGE_LIMIT = 300;

type View =
  | { kind: "chat" }
  | { kind: "planner" }
  | { kind: "orchestrator" }
  | { kind: "agent"; index: number }
  | { kind: "vault" }
  | { kind: "workspace" }
  | { kind: "models" }
  | { kind: "webui-settings" };

const PLANNER_MODEL_KEY = "lunkagent.plannerModel";
const WORKER_MODEL_KEY = "lunkagent.workerModel";

export default function App() {
  const [cfg, setCfg] = useState<Config>(() => configFromUrl() || loadConfig());
  const [sessions, setSessions] = useState<SessionRow[]>([]);
  const [sessionId, setSessionId] = useState(
    () => localStorage.getItem(SESSION_KEY) || "",
  );
  const [messages, setMessages] = useState<Msg[]>([]);
  const [streaming, setStreaming] = useState("");
  const [busy, setBusy] = useState(false);
  const [smart, setSmartState] = useState(smartOn);
  const [model, setModel] = useState("");
  const [plannerModel, setPlannerModel] = useState(
    () => localStorage.getItem(PLANNER_MODEL_KEY) || "",
  );
  const [workerModel, setWorkerModel] = useState(
    () => localStorage.getItem(WORKER_MODEL_KEY) || "",
  );
  /*The folder comes from the service, so the user never types a path.*/
  const [cwd, setCwd] = useState("");
  const [error, setError] = useState("");
  const [state, setState] = useState<OrchState | null>(null);
  const [transcript, setTranscript] = useState<Transcript | null>(null);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [vaultContext, setVaultContext] = useState<VaultContext | null>(null);
  const [vaultRefresh, setVaultRefresh] = useState(0);
  const [vaultTarget, setVaultTarget] = useState("");
  const [update, setUpdate] = useState<AvailableUpdate | null>(null);
  const [updateBusy, setUpdateBusy] = useState(false);
  const [updateStatus, setUpdateStatus] = useState("");
  const [updateError, setUpdateError] = useState("");
  const [notice, setNotice] = useState("");
  const updateCheck = useRef(0);
  //Wide screens hold both rails; a tall narrow one opens them on demand
  const wide = () => typeof window !== "undefined" && window.innerWidth >= 1100;
  const [rail, setRail] = useState<{ planner: boolean; coder: boolean }>(() => ({
    planner: wide(),
    coder: wide(),
  }));
  const [view, setView] = useState<View>({ kind: "chat" });
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [narrow, setNarrow] = useState(
    () => typeof window !== "undefined" && window.innerWidth < 1100,
  );
  const esRef = useRef<EventSource | null>(null);
  const streamIdRef = useRef("");
  const prevPhase = useRef("");
  const seenEvent = useRef(-1);
  const touched = useRef(false);

  useEffect(() => {
    const onResize = () => {
      const nowWide = window.innerWidth >= 1100;
      setNarrow(!nowWide);
      //A window that paints narrow first must still open its rails once it grows
      if (nowWide && !touched.current) setRail({ planner: true, coder: true });
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const running = useMemo(
    () => ["orchestrator", "worker", "validator"].includes(state?.phase || ""),
    [state],
  );

  const refreshSessions = useCallback(async () => {
    if (!cfg.server) return;
    try {
      const list = await webui.sessions(cfg.server);
      setSessions(list.sessions || []);
    } catch {
      /* an offline server keeps the old list */
    }
  }, [cfg.server]);

  /*Poll the pipeline for the open chat only.*/
  useEffect(() => {
    if (!cfg.server || !sessionId) return;
    let alive = true;
    let timer: number | undefined;
    const tick = async () => {
      try {
        const next = await orchApi.state(cfg.server, sessionId);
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
  }, [cfg.server, sessionId]);

  /*Usage is cheap and slow changing.*/
  useEffect(() => {
    if (!cfg.server) return;
    let alive = true;
    const load = async () => {
      try {
        const next = await orchApi.usage(cfg.server);
        if (alive) setUsage(next);
      } catch {
        /* keep the last numbers */
      }
    };
    load();
    const id = window.setInterval(load, 60000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [cfg.server]);

  /*The planner prompt gets one vault note; show exactly which page.*/
  const activeCwd = state?.job?.cwd || cwd;
  useEffect(() => {
    if (!cfg.server) {
      setVaultContext(null);
      return;
    }
    let alive = true;
    orchApi
      .vaultTree(cfg.server)
      .then((result) => {
        if (!alive) return;
        setVaultContext(
          vaultContextFor(
            result.files,
            activeCwd,
            result.root,
            result.ok ? undefined : result.reason,
          ),
        );
      })
      .catch((e) => {
        if (alive) setVaultContext(vaultContextFor(undefined, activeCwd, undefined, String(e)));
      });
    return () => {
      alive = false;
    };
  }, [cfg.server, activeCwd, vaultRefresh]);

  /*Ask the service first: it compares commits, so an unchanged package
    version does not mean there is nothing to pull. Fall back to the
    published package when no service is set.*/
  const checkUpdates = useCallback(async (manual = false) => {
    const now = Date.now();
    if (!manual && now - updateCheck.current < 5 * 60 * 1000) return;
    updateCheck.current = now;
    const live = cfg.server
      ? await orchApi.version(cfg.server).catch(() => null)
      : null;
    try {
      const found: AvailableUpdate | null = live?.update_available
        ? {
            version: String(live.latest_sha || live.latest_version || "new").slice(0, 7),
            currentVersion: String(live.current_sha || live.current_version || "").slice(0, 7),
            url: UPDATE_URL,
            checkedAt: Date.now(),
            notes: live.reason,
          }
        : await checkForUpdate();
      if (found && !updateIsDismissed(found.version)) {
        setUpdate(found);
        setUpdateStatus("");
        setUpdateError("");
        if (manual) setNotice("");
      } else {
        setUpdate(null);
        if (manual) {
          const at = live?.ok
            ? String(live.current_sha || live.current_version || APP_VERSION).slice(0, 7)
            : APP_VERSION;
          setNotice(`LunkAgent is up to date (${at}).`);
        }
      }
    } catch {
      if (manual) setNotice("Could not reach the update server.");
    }
  }, [cfg.server]);

  useEffect(() => {
    const timer = window.setTimeout(() => void checkUpdates(false), 1200);
    const interval = window.setInterval(() => void checkUpdates(false), 6 * 60 * 60 * 1000);
    const onFocus = () => {
      if (document.visibilityState === "visible") void checkUpdates(false);
    };
    window.addEventListener("focus", onFocus);
    return () => {
      window.clearTimeout(timer);
      window.clearInterval(interval);
      window.removeEventListener("focus", onFocus);
    };
  }, [checkUpdates]);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(""), 5000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  /*Load the open chat: messages, then the session list.*/
  useEffect(() => {
    if (!cfg.server) return;
    let alive = true;
    (async () => {
      try {
        //The service knows its own project folder; ask once per server
        const home = await orchApi.config(cfg.server).catch(() => null);
        if (!alive) return;
        const ws = home?.cwd || "";
        setCwd(ws);
        let id = sessionId;
        if (!id) {
          id = (await webui.create(cfg.server, ws)).session_id;
        }
        const detail = await webui.session(cfg.server, id);
        if (!alive) return;
        //Resolve the model before the id lands, or this effect re-runs and
        //the continuation is cancelled
        let label = detail.session?.model || "";
        if (!label) {
          const list = await webui.models(cfg.server).catch(() => null);
          label = list?.default_model || "";
        }
        if (!alive) return;
        if (label) setModel(label);
        setSessionId(id);
        localStorage.setItem(SESSION_KEY, id);
        setMessages(normalize(detail.session?.messages || []).slice(-MESSAGE_LIMIT));
        void refreshSessions();
      } catch (e) {
        if (alive) setError(String(e));
      }
    })();
    return () => {
      alive = false;
    };
  }, [cfg.server, sessionId, refreshSessions]);

  /*Keep the full transcript fresh while a job runs, even when no rail is open.
    The rails and agent cards read their live thinking lines from it.*/
  useEffect(() => {
    if (!cfg.server || !sessionId) return;
    const stamp = state?.last_event_id ?? 0;
    if (stamp === seenEvent.current) return;
    seenEvent.current = stamp;
    orchApi
      .job(cfg.server, sessionId)
      .then(setTranscript)
      .catch(() => {
        /* no job for this chat yet */
      });
  }, [cfg.server, sessionId, state?.last_event_id]);

  /*A finished smart run leaves a short report in the chat.*/
  useEffect(() => {
    if (!state) return;
    const prev = prevPhase.current;
    prevPhase.current = state.phase;
    const finished = state.phase === "done" || state.phase === "failed";
    const wasRunning = ["orchestrator", "worker", "validator"].includes(prev);
    if (!finished || !wasRunning) return;
    const plan = state.plan;
    const parts = [
      `Smart run ${state.phase}.${state.job?.reason ? " " + state.job.reason : ""}`,
      plan?.summary ? plan.summary : "",
      ...state.agents.map(
        (a) => `- ${a.title || `agent ${a.index + 1}`}: ${a.status}`,
      ),
    ].filter(Boolean);
    setMessages((m) => [...m, { role: "assistant", content: parts.join("\n") }]);
    void refreshSessions();
  }, [state, refreshSessions]);

  const steer = useCallback(
    async (note: string) => {
      if (!cfg.server) return;
      try {
        const res = await orchApi.steer(cfg.server, sessionId, note);
        if (!res.ok) setError(res.reason || "the note did not reach a task");
      } catch (e) {
        setError(String(e));
      }
    },
    [cfg.server, sessionId],
  );

  const dismissUpdatePopup = useCallback(() => {
    if (update) dismissUpdate(update.version);
    setUpdate(null);
    setUpdateBusy(false);
    setUpdateStatus("");
    setUpdateError("");
  }, [update]);

  const runUpdate = useCallback(async () => {
    if (!update) return;
    setUpdateBusy(true);
    setUpdateStatus("");
    setUpdateError("");
    try {
      //A host that exposes an update endpoint can pull and restart for us.
      const result = cfg.server
        ? await orchApi.update(cfg.server, {
            version: update.version,
            current_version: update.currentVersion,
          }).catch(() => null)
        : null;
      if (result?.ok) {
        setUpdateStatus(
          result.restart === false
            ? "Update pulled and built. Reload when you are ready."
            : "Host updated: pulled, rebuilt, restarting. This app reloads shortly.",
        );
        if (result.restart !== false) {
          window.setTimeout(() => window.location.reload(), 6000);
        }
        return;
      }
      if (result && !result.ok) {
        setUpdateError(result.reason || "The service refused the update.");
        return;
      }

      //Browser installs cannot pull a git checkout. Open the installer page.
      const url = result?.url || update.url || REPO_URL;
      let opened = false;
      try {
        const opener = await import("@tauri-apps/plugin-opener");
        await opener.openUrl(url);
        opened = true;
      } catch {
        /* not in Tauri, or the opener is unavailable */
      }
      if (!opened) opened = !!window.open(url, "_blank", "noopener,noreferrer");
      setUpdateStatus(
        opened
          ? "Opened the update page. Run the installer, then reload this app."
          : `Update page: ${url}`,
      );
    } catch (e) {
      setUpdateError(String(e));
    } finally {
      setUpdateBusy(false);
    }
  }, [cfg.server, update]);

  const openVaultPage = useCallback((path: string) => {
    setVaultTarget(path);
    setView({ kind: "vault" });
  }, []);

  const send = useCallback(
    async (text: string): Promise<boolean> => {
      if (!cfg.server) return false;
      setError("");
      const runCwd = state?.job?.cwd || cwd;

      if (smart) {
        try {
          const res = await orchApi.send(cfg.server, {
            prompt: text,
            cwd: runCwd,
            session_id: sessionId,
            planner_model: plannerModel || undefined,
            worker_model: workerModel || undefined,
          });
          if (!res.ok) {
            setError(res.reason || "the pipeline is busy");
            return false;
          }
          setMessages((m) => [
            ...m,
            { role: "user", content: res.queued ? `${text}  (queued ${res.queued})` : text },
          ]);
          return true;
        } catch (e) {
          setError(String(e));
          return false;
        }
      }

      setBusy(true);
      setStreaming("");
      setMessages((m) => [...m, { role: "user", content: text }]);
      try {
        const started = await webui.start(cfg.server, {
          session_id: sessionId,
          message: text,
          workspace: cwd || undefined,
        });
        streamIdRef.current = started.stream_id;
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
            setMessages(normalize(detail.session?.messages || []).slice(-MESSAGE_LIMIT));
          } catch {
            if (answer) setMessages((m) => [...m, { role: "assistant", content: answer }]);
          }
          void refreshSessions();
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
        return true;
      } catch (e) {
        setBusy(false);
        setError(String(e));
        return false;
      }
    },
    [cfg, smart, sessionId, state, refreshSessions, plannerModel, workerModel],
  );

  const stop = useCallback(async () => {
    esRef.current?.close();
    esRef.current = null;
    if (cfg.server) {
      if (streamIdRef.current) {
        //Tell the server too, or it keeps generating into nothing
        void webui.cancel(cfg.server, streamIdRef.current).catch(() => {});
        streamIdRef.current = "";
      }
      try {
        await orchApi.stop(cfg.server);
      } catch {
        /* stopping an idle pipeline is not an error */
      }
    }
    setBusy(false);
    setStreaming("");
  }, [cfg]);

  const pickSession = useCallback((id: string) => {
    esRef.current?.close();
    esRef.current = null;
    prevPhase.current = "";
    seenEvent.current = -1;
    setSessionId(id);
    localStorage.setItem(SESSION_KEY, id);
    setStreaming("");
    setBusy(false);
    setState(null);
    setTranscript(null);
    setView({ kind: "chat" });
  }, []);

  const newChat = useCallback(async () => {
    if (!cfg.server) return;
    try {
      const made = await webui.create(cfg.server, cwd);
      if (!made.session_id) throw new Error("the service made no session");
      pickSession(made.session_id);
      void refreshSessions();
    } catch (e) {
      setError(String(e));
      setNotice(String(e));
    }
  }, [cfg, pickSession, refreshSessions]);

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

  const title =
    sessions.find((s) => s.session_id === sessionId)?.title || "New chat";
  const agent =
    view.kind === "agent" ? (state?.agents || []).find((a) => a.index === view.index) || null : null;

  const railEl = (side: "planner" | "coder") => (
    <Rail
      side={side}
      state={state}
      transcript={transcript}
      vaultContext={vaultContext}
      onClose={() => setRail((r) => ({ ...r, [side]: false }))}
      onOpenAgent={(index) => setView({ kind: "agent", index })}
      onMaximize={() => setView(side === "planner" ? { kind: "planner" } : { kind: "chat" })}
      onSteer={side === "planner" ? steer : undefined}
    />
  );

  return (
    <div className="flex h-full flex-col">
      <Header
        phase={state?.phase || "idle"}
        title={title}
        sessions={sessions}
        sessionId={sessionId}
        cwd={state?.job?.cwd || cwd}
        usage={usage}
        limits={cfg.limits || {}}
        onPickSession={pickSession}
        onNewChat={() => void newChat()}
        onRail={(side) => {
          touched.current = true;
          setRail((r) => ({ ...r, [side]: !r[side] }));
          setView({ kind: "chat" });
        }}
        onOrchestrator={() => setView({ kind: "orchestrator" })}
        onVault={() => {
          setVaultTarget("");
          setView({ kind: "vault" });
        }}
        onWorkspace={() => setView({ kind: "workspace" })}
        onModels={() => setView({ kind: "models" })}
        onWebuiSettings={() => setView({ kind: "webui-settings" })}
        onCheckUpdates={() => void checkUpdates(true)}
        onSettings={() => setSettingsOpen(true)}
      />

      <div className="relative flex min-h-0 flex-1">
        {rail.planner && !narrow && <aside className="shrink-0">{railEl("planner")}</aside>}

        <main className="flex min-h-0 min-w-0 flex-1 flex-col">
          {view.kind === "chat" && (
            <Chat
              messages={messages}
              streaming={streaming}
              busy={busy || running}
              smart={smart}
              onSmart={(on) => {
                setSmart(on);
                setSmartState(on);
              }}
              onSend={send}
              onStop={() => void stop()}
              model={model}
              cwd={state?.job?.cwd || cwd}
              vaultContext={vaultContext}
              error={error}
            />
          )}
          {view.kind === "planner" && (
            <PlannerView
              transcript={transcript}
              state={state}
              vaultContext={vaultContext}
              onOpenVaultPage={openVaultPage}
              onBack={() => setView({ kind: "chat" })}
            />
          )}
          {view.kind === "orchestrator" && (
            <OrchestratorView
              state={state}
              transcript={transcript}
              vaultContext={vaultContext}
              onOpenVaultPage={openVaultPage}
              onBack={() => setView({ kind: "chat" })}
            />
          )}
          {view.kind === "agent" && (
            <AgentView
              agent={agent}
              transcript={transcript}
              vaultContext={vaultContext}
              onOpenVaultPage={openVaultPage}
              onBack={() => setView({ kind: "chat" })}
            />
          )}
          {view.kind === "vault" && (
            <VaultView
              server={cfg.server}
              initialPath={vaultTarget}
              onChanged={() => setVaultRefresh((value) => value + 1)}
              onBack={() => setView({ kind: "chat" })}
            />
          )}
          {view.kind === "workspace" && (
            <Workspace
              server={cfg.server}
              cwd={state?.job?.cwd || cwd}
              onBack={() => setView({ kind: "chat" })}
            />
          )}
          {view.kind === "models" && (
            <Models
              server={cfg.server}
              sessionId={sessionId}
              model={model}
              plannerModel={plannerModel}
              workerModel={workerModel}
              onChatModel={(next) => setModel(next)}
              onPlannerModel={(next) => {
                setPlannerModel(next);
                localStorage.setItem(PLANNER_MODEL_KEY, next);
              }}
              onWorkerModel={(next) => {
                setWorkerModel(next);
                localStorage.setItem(WORKER_MODEL_KEY, next);
              }}
              onBack={() => setView({ kind: "chat" })}
            />
          )}
          {view.kind === "webui-settings" && (
            <WebUISettings server={cfg.server} onBack={() => setView({ kind: "chat" })} />
          )}
        </main>

        {rail.coder && !narrow && <aside className="shrink-0">{railEl("coder")}</aside>}

        {narrow && (rail.planner || rail.coder) && (
          <div className="absolute inset-0 z-20 flex bg-black/60 backdrop-blur-sm">
            <div className="h-full max-w-[85vw]">
              {railEl(rail.planner ? "planner" : "coder")}
            </div>
            <div
              className="flex-1"
              onClick={() => setRail({ planner: false, coder: false })}
            />
          </div>
        )}
      </div>

      {settingsOpen && (
        <Settings
          cfg={cfg}
          onClose={() => setSettingsOpen(false)}
          onSave={(next) => {
            saveConfig(next);
            setCfg(next);
          }}
        />
      )}

      {update && (
        <UpdatePopup
          update={update}
          busy={updateBusy}
          status={updateStatus}
          error={updateError}
          onDismiss={dismissUpdatePopup}
          onUpdate={() => void runUpdate()}
        />
      )}

      {notice && (
        <div
          role="status"
          className="glass fixed bottom-3 left-1/2 z-50 -translate-x-1/2 rounded-xl px-3 py-2 text-[11px] text-fg shadow-2xl"
        >
          {notice}
        </div>
      )}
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
