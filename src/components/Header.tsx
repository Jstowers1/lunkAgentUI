import { useState } from "react";
import { colorFor, type SessionRow, type Usage } from "../api";
import { APP_VERSION } from "../update";

type Props = {
  phase: string;
  title: string;
  sessions: SessionRow[];
  sessionId: string;
  cwd: string;
  usage: Usage | null;
  limits: Record<string, number>;
  onPickSession: (id: string) => void;
  onNewChat: () => void;
  onRail: (side: "planner" | "coder") => void;
  onOrchestrator: () => void;
  onVault: () => void;
  onWorkspace: () => void;
  onModels: () => void;
  onWebuiSettings: () => void;
  onCheckUpdates: () => void;
  onSettings: () => void;
};

/** Short label for a provider id.*/
export function shortName(provider: string): string {
  const p = provider.toLowerCase();
  if (p.includes("electronhub")) return "EH";
  if (p.includes("deeprelay")) return "DR";
  if (p.includes("google") || p.includes("gemini")) return "GG";
  if (p.startsWith("custom:")) return provider.slice(7);
  if (p === "custom") return "custom";
  return p.length > 8 ? p.slice(0, 8) : p;
}

function Icon({ d, size = 18 }: { d: string; size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d={d} />
    </svg>
  );
}

const ICONS = {
  menu: "M4 7h16M4 12h16M4 17h16",
  robot: "M9 3v3M15 3v3M6 6h12a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2zM9 11v2M15 11v2M4 12H2M22 12h-2",
  chevron: "M6 9l6 6 6-6",
  plus: "M12 5v14M5 12h14",
  planner: "M4 6h16M4 12h10M4 18h13",
  coder: "M9 6L3 12l6 6M15 6l6 6-6 6",
  vault: "M4 5h7l2 2h7v12H4z",
  workspace: "M4 5h5l2 2h9v12H4zM8 11h8M8 15h5",
  models: "M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3zM4 7.5l8 4.5 8-4.5M12 12v9",
  gear: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12a7 7 0 0 0-.1-1l2-1.5-2-3.4-2.3 1a7 7 0 0 0-1.7-1L14.6 3h-4l-.3 2.6a7 7 0 0 0-1.7 1l-2.3-1-2 3.4L6 11a7 7 0 0 0 0 2l-2 1.5 2 3.4 2.3-1a7 7 0 0 0 1.7 1l.3 2.6h4l.3-2.6a7 7 0 0 0 1.7-1l2.3 1 2-3.4-2-1.5c.1-.3.1-.7.1-1z",
  sliders: "M4 7h9M17 7h3M4 17h3M11 17h9M7 4v6M17 14v6",
};

function Dot({ color, pulse }: { color: string; pulse?: boolean }) {
  return (
    <span
      className={"h-2 w-2 shrink-0 rounded-full " + (pulse ? "pulse" : "")}
      style={{ background: color, boxShadow: `0 0 8px ${color}` }}
    />
  );
}

function Bar({ used, cap }: { used: number; cap: number }) {
  const pct = cap > 0 ? Math.min(100, (used / cap) * 100) : 0;
  const color = pct > 90 ? "#f87171" : pct > 70 ? "#fbbf24" : "#5b8cff";
  return (
    <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-white/10">
      <div className="h-full rounded-full" style={{ width: `${pct}%`, background: color }} />
    </div>
  );
}

function compact(n: number): string {
  if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
  if (n >= 1e6) return (n / 1e6).toFixed(1) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
  return String(n);
}

export default function Header(p: Props) {
  const [menu, setMenu] = useState(false);
  const [usageOpen, setUsageOpen] = useState(false);
  const [picker, setPicker] = useState(false);
  //EH and DR are the two keys the app is set up for, so both always show
  const rows = [...(p.usage?.providers || [])];
  if (!rows.some((r) => /deep/i.test(r.provider))) {
    rows.push({ provider: "deeprelay", input: 0, output: 0, chats: 0 });
  }

  const item = (label: string, icon: string, onClick: () => void) => (
    <button
      key={label}
      onClick={() => {
        setMenu(false);
        onClick();
      }}
      className="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-[12px] text-fg/90 hover:bg-white/10"
    >
      <span className="text-mute">
        <Icon d={icon} size={15} />
      </span>
      {label}
    </button>
  );

  return (
    <header className="safe-t sticky top-0 z-30 shrink-0">
      <div className="glass flex h-13 min-w-0 items-center gap-1.5 border-x-0 border-t-0 px-2 py-2">
        <div className="relative shrink-0">
          <button
            onClick={() => setMenu((v) => !v)}
            title="Menu"
            className="grid h-9 w-9 place-items-center rounded-xl text-mute hover:bg-white/10 hover:text-fg"
          >
            <Icon d={ICONS.menu} />
          </button>
          {menu && (
            <>
              <div className="fixed inset-0 z-10" onClick={() => setMenu(false)} />
              <div className="glass absolute left-0 top-11 z-20 w-56 rounded-xl p-1.5 shadow-2xl">
                {item("Planner", ICONS.planner, () => p.onRail("planner"))}
                {item("Coders", ICONS.coder, () => p.onRail("coder"))}
                {item("Orchestrator", ICONS.robot, p.onOrchestrator)}
                {item("Vault", ICONS.vault, p.onVault)}
                {item("Workspace", ICONS.workspace, p.onWorkspace)}
                {item("Models", ICONS.models, p.onModels)}
                {item("Hermes settings", ICONS.sliders, p.onWebuiSettings)}
                <div className="my-1 h-px bg-white/10" />
                {item("Check for updates", ICONS.plus, p.onCheckUpdates)}
                {item("Settings", ICONS.gear, p.onSettings)}
                <p className="px-2 pb-1 pt-1.5 text-[10px] text-mute/60">LunkAgent v{APP_VERSION}</p>
              </div>
            </>
          )}
        </div>

        <div className="relative shrink-0">
          <button
            onClick={() => setUsageOpen((v) => !v)}
            title="API usage"
            className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-accent/30 to-violet/30 text-fg hover:from-accent/50 hover:to-violet/50"
          >
            <Icon d={ICONS.robot} />
          </button>
          {usageOpen && (
            <>
              <div className="fixed inset-0 z-10" onClick={() => setUsageOpen(false)} />
              <div className="glass absolute left-0 top-11 z-20 w-72 rounded-xl p-3 shadow-2xl">
                <p className="text-[11px] uppercase tracking-widest text-mute">API usage</p>
                {!p.usage?.ok && (
                  <p className="mt-2 text-[12px] text-mute">
                    {p.usage?.reason || "No usage data."}
                  </p>
                )}
                {rows.map((r) => {
                  const used = r.input + r.output;
                  const cap = p.limits[shortName(r.provider)] || 0;
                  return (
                    <div key={r.provider} className="mt-2.5">
                      <div className="flex items-baseline justify-between text-[12px]">
                        <span className="font-semibold text-fg">{shortName(r.provider)}</span>
                        <span className="text-mute">
                          {compact(used)}
                          {cap ? ` / ${compact(cap)}` : " tokens"}
                        </span>
                      </div>
                      {cap > 0 ? (
                        <Bar used={used} cap={cap} />
                      ) : (
                        <p className="text-[11px] text-mute/70">
                          no cap set, add one in Settings
                        </p>
                      )}
                      <p className="mt-0.5 text-[10px] text-mute/60">
                        {r.chats
                          ? `${compact(r.input)} in / ${compact(r.output)} out, ${r.chats} chats`
                          : "no usage recorded"}
                      </p>
                    </div>
                  );
                })}
                <p className="mt-3 text-[10px] text-mute/60">
                  Tokens are counted from your Hermes sessions.
                </p>
              </div>
            </>
          )}
        </div>

        <div className="relative min-w-0 flex-1 overflow-hidden">
          <button
            onClick={() => setPicker((v) => !v)}
            className="mx-auto flex w-full max-w-[440px] min-w-0 items-center gap-1.5 rounded-xl px-3 py-1.5 text-[13px] font-semibold text-fg hover:bg-white/10"
            title={p.title || "Switch chat"}
          >
            <span className="truncate">{p.title || "New chat"}</span>
            <span className="text-mute">
              <Icon d={ICONS.chevron} size={13} />
            </span>
          </button>
          {picker && (
            <>
              <div className="fixed inset-0 z-10" onClick={() => setPicker(false)} />
              <div className="glass absolute left-1/2 top-11 z-20 w-[min(92vw,460px)] -translate-x-1/2 rounded-xl p-1.5 shadow-2xl">
                <button
                  onClick={() => {
                    setPicker(false);
                    p.onNewChat();
                  }}
                  className="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-[12px] text-accent hover:bg-white/10"
                >
                  <Icon d={ICONS.plus} size={14} /> New chat
                </button>
                <div className="my-1 h-px bg-white/10" />
                <div className="scroll-thin max-h-[60vh] overflow-y-auto">
                  {p.sessions.map((s) => (
                    <button
                      key={s.session_id}
                      onClick={() => {
                        setPicker(false);
                        p.onPickSession(s.session_id);
                      }}
                      className={
                        "block w-full truncate rounded-lg px-2 py-2 text-left text-[12px] hover:bg-white/10 " +
                        (s.session_id === p.sessionId ? "bg-white/10 text-fg" : "text-fg/80")
                      }
                      title={s.title || s.session_id}
                    >
                      {s.title || s.session_id}
                    </button>
                  ))}
                </div>
              </div>
            </>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5 rounded-xl bg-white/5 px-2 py-1.5">
          <Dot color={colorFor(p.phase)} pulse={p.phase === "idle"} />
          <span className="text-[10px] uppercase tracking-widest text-mute">{p.phase}</span>
        </div>
      </div>
    </header>
  );
}
