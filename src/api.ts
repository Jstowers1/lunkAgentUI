/*Every HTTP call lives here. Components never build a URL.

The app talks to one address: the LunkAgent service. It proxies the Hermes
WebUI under /webui/, so the webview never hits a cross-origin wall.*/

export type Msg = { role: string; content: string };
/*A long chat is megabytes from the WebUI. The service sends this tail instead.*/
export const MESSAGE_TAIL = 300;
export type SessionRow = {
  session_id: string;
  title?: string;
  last_message_at?: number;
  model_provider?: string;
};
export type Plan = {
  summary: string;
  tasks: { title: string; brief: string }[];
  verify?: string[];
};
export type Agent = {
  index: number;
  status: string;
  model: string;
  branch: string;
  log_tail: string;
  title?: string;
  brief?: string;
  lines?: string[];
};
export type Job = {
  id: string;
  prompt: string;
  mode: string;
  cwd: string;
  session_id?: string;
  running: boolean;
  reason?: string;
};
export type OrchState = {
  phase: string;
  job: Job | null;
  plan: Plan | null;
  agents: Agent[];
  last_event_id: number;
};
export type Transcript = {
  ok: boolean;
  reason?: string;
  job?: Job;
  planner?: string[];
  notes?: string[];
  agents?: Agent[];
  planner_model?: string;
  worker_model?: string;
};
export type UsageRow = { provider: string; input: number; output: number; chats: number };
export type Usage = { ok: boolean; reason?: string; providers?: UsageRow[] };

/** One entry in the Hermes model picker.*/
export type ModelOption = { id: string; label?: string };
/** Models are grouped by provider in the Hermes API.*/
export type ModelGroup = {
  provider?: string;
  provider_id?: string;
  models?: ModelOption[];
  extra_models?: ModelOption[];
};
export type ModelCatalog = {
  active_provider?: string;
  default_model?: string;
  groups?: ModelGroup[];
  /** Ids the planner harness accepts; they are not WebUI catalog ids.*/
  planner_models?: ModelOption[];
  aliases?: Record<string, string>;
  configured_model_badges?: Record<string, unknown>;
};
/** Settings are open ended; the panel renders whatever Hermes returns.*/
export type WebUISettings = Record<string, unknown>;
export type WorkspaceTree = {
  ok: boolean;
  files?: string[];
  root?: string;
  reason?: string;
};
export type WorkspaceFile = { ok: boolean; text?: string; reason?: string };

export type Config = {
  /** The one address the app talks to: the LunkAgent service. */
  server: string;
  cwd: string;
  /** Monthly token cap per provider, keyed by provider id. 0 means no cap. */
  limits: Record<string, number>;
};

const CONFIG_KEY = "lunkagent.config";
export const SMART_KEY = "lunkagent.smart";

export function trimBase(url: string): string {
  let u = url.trim();
  if (!u) return "";
  if (!/^https?:\/\//.test(u)) u = "http://" + u;
  //The WebUI port answers 404 to every path the app calls: repair it here.
  try {
    const p = new URL(u);
    if (p.port === "8787") p.port = "8788";
    return p.toString().replace(/\/+$/, "");
  } catch {
    return u.replace(/\/+$/, "");
  }
}

function blank(): Config {
  return { server: "", cwd: "", limits: {} };
}

/** Config from the URL, so a link can open a known server.*/
export function configFromUrl(): Config | null {
  const q = new URLSearchParams(location.search);
  const server = q.get("server") || q.get("webui");
  if (!server) return null;
  //A URL only overrides the address; stored settings such as limits stay
  return { ...loadConfig(), server: trimBase(server), cwd: q.get("cwd") || loadConfig().cwd };
}

export function loadConfig(): Config {
  try {
    const raw = localStorage.getItem(CONFIG_KEY);
    if (raw) {
      const cfg = { ...blank(), ...JSON.parse(raw) } as Config;
      //A stored address from an older setup may point at the WebUI port.
      cfg.server = trimBase(cfg.server);
      return cfg;
    }
  } catch {
    /* a broken value falls back to the setup screen */
  }
  return blank();
}

export function saveConfig(cfg: Config): void {
  localStorage.setItem(CONFIG_KEY, JSON.stringify(cfg));
}

export function smartOn(): boolean {
  return localStorage.getItem(SMART_KEY) === "1";
}

export function setSmart(on: boolean): void {
  localStorage.setItem(SMART_KEY, on ? "1" : "0");
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: { Accept: "application/json", ...(init?.headers || {}) },
  });
  //The URL never reaches the screen: it names hosts the user does not need
  if (!res.ok) {
    if (res.status === 404) {
      throw new Error("the server answered 404: that address is not the LunkAgent service (use port 8788)");
    }
    throw new Error(`the server answered ${res.status}`);
  }
  return (await res.json()) as T;
}

function post<T>(url: string, body: unknown): Promise<T> {
  return req<T>(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export const webui = {
  sessions(base: string): Promise<{ sessions: SessionRow[] }> {
    return req(`${base}/webui/api/sessions?limit=100&include_archived=0`);
  },
  session(base: string, id: string): Promise<{
    session: { messages?: Msg[]; model?: string; title?: string };
  }> {
    type Out = { session: { messages?: Msg[]; model?: string; title?: string } };
    //An empty id is the moment before a new chat lands, not an error
    if (!id) return Promise.resolve({ session: {} });
    //Our own tail endpoint keeps a long chat small; the WebUI fallback sends all
    return req<{ ok?: boolean; session?: Out["session"] }>(
      `${base}/api/v1/messages?session_id=${encodeURIComponent(id)}&limit=${MESSAGE_TAIL}`,
    )
      .then((d) => (d && d.session ? { session: d.session } : this.sessionFull(base, id)))
      .catch(() => this.sessionFull(base, id));
  },
  sessionFull(base: string, id: string): Promise<{
    session: { messages?: Msg[]; model?: string; title?: string };
  }> {
    type Out = { session: { messages?: Msg[]; model?: string; title?: string } };
    //A chat that is not on disk yet is an empty chat, not a red error
    return req<Out>(`${base}/webui/api/session?session_id=${encodeURIComponent(id)}`)
      .catch((e): Out => {
        if (String(e).includes("404")) return { session: {} };
        throw e;
      });
  },
  /*The service answers {"session": {"session_id": ...}}; unwrap it here.*/
  create(base: string, workspace: string): Promise<{ session_id: string }> {
    return post<{ session?: { session_id?: string }; session_id?: string }>(
      `${base}/webui/api/session/new`,
      { workspace: workspace || undefined },
    ).then((r) => ({ session_id: r.session?.session_id || r.session_id || "" }));
  },
  /*A fresh chat has no model yet; the default is what it will use.*/
  models(base: string): Promise<ModelCatalog> {
    return req(`${base}/webui/api/models`);
  },
  /*All Hermes WebUI options, read through the same gateway.*/
  settings(base: string): Promise<WebUISettings> {
    return req(`${base}/webui/api/settings`);
  },
  saveSettings(base: string, patch: WebUISettings): Promise<WebUISettings> {
    return post(`${base}/webui/api/settings`, patch);
  },
  /*Swap the model for one conversation.*/
  setSessionModel(
    base: string,
    sessionId: string,
    model: string,
    provider?: string,
  ): Promise<unknown> {
    return post(`${base}/webui/api/session/update`, {
      session_id: sessionId,
      model,
      ...(provider ? { model_provider: provider } : {}),
    });
  },
  /*Swap the default model for new conversations.*/
  async setDefaultModel(base: string, model: string, provider?: string): Promise<unknown> {
    const body = {
      scope: "main",
      model,
      provider: provider || "auto",
    };
    try {
      return await post(`${base}/webui/api/default-model`, {
        model,
        provider: provider || undefined,
      });
    } catch (e) {
      //Older and newer WebUI builds expose the same action under both names.
      if (!String(e).includes("404")) throw e;
      return post(`${base}/webui/api/model/set`, body);
    }
  },
  start(
    base: string,
    body: { session_id: string; message: string; workspace?: string },
  ): Promise<{ stream_id: string; effective_model?: string; title?: string }> {
    return post(`${base}/webui/api/chat/start`, body);
  },
  cancel(base: string, streamId: string): Promise<unknown> {
    return post(
      `${base}/webui/api/chat/cancel?stream_id=${encodeURIComponent(streamId)}`,
      {},
    );
  },
  streamUrl(base: string, streamId: string): string {
    return `${base}/webui/api/chat/stream?stream_id=${encodeURIComponent(streamId)}`;
  },
};

export const orch = {
  version(base: string): Promise<{
    ok: boolean;
    update_available?: boolean;
    reason?: string;
    latest_version?: string;
    current_version?: string;
    current_sha?: string;
    latest_sha?: string;
  }> {
    return req(`${base}/api/v1/version`);
  },
  config(base: string): Promise<{ ok: boolean; cwd: string }> {
    return req(`${base}/api/v1/config`);
  },
  state(base: string, sid: string): Promise<OrchState> {
    return req(`${base}/api/v1/state?session_id=${encodeURIComponent(sid)}`);
  },
  send(
    base: string,
    body: {
      prompt: string;
      cwd: string;
      session_id: string;
      planner_model?: string;
      worker_model?: string;
    },
  ): Promise<{ ok: boolean; job_id?: string; reason?: string; queued?: number }> {
    return post(`${base}/api/v1/chat/send`, { ...body, mode: "smart", action: "queue" });
  },
  job(base: string, sid: string): Promise<Transcript> {
    return req(`${base}/api/v1/job?session_id=${encodeURIComponent(sid)}`);
  },
  usage(base: string): Promise<Usage> {
    return req(`${base}/api/v1/usage`);
  },
  files(base: string, cwd: string): Promise<WorkspaceTree> {
    const q = cwd ? `?cwd=${encodeURIComponent(cwd)}` : "";
    return req(`${base}/api/v1/files${q}`);
  },
  file(base: string, cwd: string, path: string): Promise<WorkspaceFile> {
    const q = new URLSearchParams();
    if (cwd) q.set("cwd", cwd);
    q.set("path", path);
    return req(`${base}/api/v1/files/read?${q.toString()}`);
  },
  vaultTree(base: string): Promise<{
    ok: boolean;
    files?: string[];
    root?: string;
    reason?: string;
  }> {
    return req(`${base}/api/v1/vault`);
  },
  vaultFile(base: string, path: string): Promise<{ ok: boolean; text?: string }> {
    return req(`${base}/api/v1/vault/file?path=${encodeURIComponent(path)}`);
  },
  vaultSave(base: string, path: string, text: string): Promise<{ ok: boolean }> {
    return post(`${base}/api/v1/vault/file`, { path, text });
  },
  stop(base: string): Promise<{ ok: boolean }> {
    return post(`${base}/api/v1/stop`, {});
  },
  steer(base: string, sid: string, note: string): Promise<{ ok: boolean; reason?: string }> {
    return post(`${base}/api/v1/steer`, { session_id: sid, note });
  },
  /*Optional host updater. Browsers fall back to the installer page.*/
  update(
    base: string,
    body: { version: string; current_version: string },
  ): Promise<{
    ok: boolean;
    reason?: string;
    restart?: boolean;
    url?: string;
  }> {
    return post(`${base}/api/v1/update`, body);
  },
};

export const COLORS: Record<string, string> = {
  done: "#34d399",
  running: "#5b8cff",
  in_progress: "#5b8cff",
  not_started: "#64748b",
  idle: "#64748b",
  failed: "#f87171",
  orchestrator: "#5b8cff",
  worker: "#5b8cff",
  validator: "#5b8cff",
};

export function colorFor(key?: string): string {
  return COLORS[String(key || "").toLowerCase()] || COLORS.idle;
}
