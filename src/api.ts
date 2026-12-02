/*Every HTTP call lives here. Components never build a URL.

The app talks to one address: the LunkAgent service. It proxies the Hermes
WebUI under /webui/, so the webview never hits a cross-origin wall.*/

export type Msg = { role: string; content: string };
export type SessionRow = {
  session_id: string;
  title?: string;
  last_message_at?: number;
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
};
export type Job = {
  id: string;
  prompt: string;
  mode: string;
  cwd: string;
  running: boolean;
};
export type OrchState = {
  phase: string;
  job: Job | null;
  plan: Plan | null;
  agents: Agent[];
  last_event_id: number;
};

export type Config = {
  /** The one address the app talks to: the LunkAgent service. */
  server: string;
  cwd: string;
};

const CONFIG_KEY = "lunkagent.config";
export const SMART_KEY = "lunkagent.smart";

export function trimBase(url: string): string {
  let u = url.trim();
  if (!u) return "";
  if (!/^https?:\/\//.test(u)) u = "http://" + u;
  return u.replace(/\/+$/, "");
}

function blank(): Config {
  return { server: "", cwd: "" };
}

/** Config from the URL, so a link can open a known server.*/
export function configFromUrl(): Config | null {
  const q = new URLSearchParams(location.search);
  const server = q.get("server") || q.get("webui");
  if (!server) return null;
  return { server: trimBase(server), cwd: q.get("cwd") || "" };
}

export function loadConfig(): Config {
  try {
    const raw = localStorage.getItem(CONFIG_KEY);
    if (raw) return { ...blank(), ...JSON.parse(raw) };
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
  if (!res.ok) throw new Error(`${res.status} ${url}`);
  return (await res.json()) as T;
}

export const webui = {
  sessions(base: string): Promise<{ sessions: SessionRow[] }> {
    return req(`${base}/webui/api/sessions?limit=100&include_archived=0`);
  },
  session(base: string, id: string): Promise<{
    session: { messages?: Msg[]; model?: string };
  }> {
    return req(`${base}/webui/api/session?session_id=${encodeURIComponent(id)}`);
  },
  create(base: string, workspace: string): Promise<{ session_id: string }> {
    return req(`${base}/webui/api/session/new`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ workspace: workspace || undefined }),
    });
  },
  start(
    base: string,
    body: { session_id: string; message: string; workspace?: string },
  ): Promise<{ stream_id: string; effective_model?: string; title?: string }> {
    return req(`${base}/webui/api/chat/start`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  },
  cancel(base: string, streamId: string): Promise<unknown> {
    return req(
      `${base}/webui/api/chat/cancel?stream_id=${encodeURIComponent(streamId)}`,
      { method: "POST" },
    );
  },
  streamUrl(base: string, streamId: string): string {
    return `${base}/webui/api/chat/stream?stream_id=${encodeURIComponent(streamId)}`;
  },
};

export const orch = {
  state(base: string): Promise<OrchState> {
    return req(`${base}/api/v1/state`);
  },
  send(
    base: string,
    prompt: string,
    cwd: string,
  ): Promise<{ ok: boolean; job_id?: string; reason?: string }> {
    return req(`${base}/api/v1/chat/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt, mode: "smart", cwd, action: "queue" }),
    });
  },
  stop(base: string): Promise<{ ok: boolean }> {
    return req(`${base}/api/v1/stop`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
  },
};

export const COLORS: Record<string, string> = {
  done: "#22c55e",
  running: "#3b82f6",
  in_progress: "#3b82f6",
  not_started: "#6b7280",
  idle: "#6b7280",
  failed: "#ef4444",
  orchestrator: "#3b82f6",
  worker: "#3b82f6",
  validator: "#3b82f6",
};

export function colorFor(key?: string): string {
  return COLORS[String(key || "").toLowerCase()] || COLORS.idle;
}
