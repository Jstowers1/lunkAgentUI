import { useState } from "react";
import { trimBase, type Config } from "../api";

type Props = { cfg: Config; onSave: (cfg: Config) => void };

export default function Setup({ cfg, onSave }: Props) {
  const [server, setServer] = useState(cfg.server);
  const [cwd, setCwd] = useState(cfg.cwd);

  function submit() {
    const base = trimBase(server);
    if (!base) return;
    onSave({ server: base, cwd: cwd.trim(), limits: cfg.limits || {} });
  }

  return (
    <div className="safe-t safe-b flex h-full items-center justify-center px-6">
      <div className="w-full max-w-[440px]">
        <h1 className="text-2xl font-bold text-white">LunkAgent</h1>
        <p className="mt-1 text-[13px] text-mute">
          Connect to the LunkAgent service on your Hermes host.
        </p>

        <label className="mt-6 block text-[11px] uppercase tracking-wide text-mute">
          Service address
        </label>
        <input
          value={server}
          onChange={(e) => setServer(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && submit()}
          placeholder="http://100.x.y.z:8788"
          autoCapitalize="off"
          autoCorrect="off"
          spellCheck={false}
          className="mt-1 w-full rounded-lg border border-line bg-raise px-3 py-2 text-[13px] text-fg outline-none focus:border-accent"
        />
        <p className="mt-1 text-[11px] text-mute">
          Port 8788. Chat is proxied through it, so one address is enough.
        </p>

        <label className="mt-4 block text-[11px] uppercase tracking-wide text-mute">
          Project folder on the host
        </label>
        <input
          value={cwd}
          onChange={(e) => setCwd(e.target.value)}
          placeholder="/home/you/code/project"
          autoCapitalize="off"
          autoCorrect="off"
          spellCheck={false}
          className="mt-1 w-full rounded-lg border border-line bg-raise px-3 py-2 text-[13px] text-fg outline-none focus:border-accent"
        />

        <button
          onClick={submit}
          disabled={!trimBase(server)}
          className="mt-6 w-full rounded-lg bg-accent py-2 text-sm font-semibold text-white disabled:opacity-40"
        >
          Connect
        </button>
        {cfg.server && (
          <button
            onClick={() => onSave({ server: "", cwd: cfg.cwd, limits: cfg.limits || {} })}
            className="mt-2 w-full rounded-lg py-2 text-[12px] text-mute hover:text-fg"
          >
            Forget this server
          </button>
        )}
      </div>
    </div>
  );
}
