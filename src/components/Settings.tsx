import { useState } from "react";
import { trimBase, type Config } from "../api";

type Props = { cfg: Config; onSave: (cfg: Config) => void; onClose: () => void };

const FIELD =
  "w-full rounded-lg border border-white/10 bg-black/30 px-2.5 py-1.5 text-[12px] text-fg outline-none focus:border-accent";

export default function Settings({ cfg, onSave, onClose }: Props) {
  const [server, setServer] = useState(cfg.server);
  const [cwd, setCwd] = useState(cfg.cwd);
  const [eh, setEh] = useState(String(cfg.limits?.EH || ""));
  const [dr, setDr] = useState(String(cfg.limits?.DR || ""));

  function save() {
    const limits: Record<string, number> = {};
    const parse = (v: string) => {
      const n = Number(v.replace(/[,\s]/g, ""));
      return Number.isFinite(n) && n > 0 ? Math.round(n) : 0;
    };
    if (parse(eh)) limits.EH = parse(eh);
    if (parse(dr)) limits.DR = parse(dr);
    onSave({ server: trimBase(server), cwd: cwd.trim(), limits });
    onClose();
  }

  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center bg-black/60 p-3 pt-16 backdrop-blur-sm">
      <div className="glass w-[min(96vw,520px)] rounded-2xl p-4 shadow-2xl">
        <div className="flex items-center justify-between">
          <h2 className="text-[13px] font-bold uppercase tracking-[0.18em] text-fg">Settings</h2>
          <button onClick={onClose} className="rounded-md px-2 py-1 text-[12px] text-mute hover:bg-white/10">
            Close
          </button>
        </div>

        <label className="mt-4 block text-[10px] uppercase tracking-widest text-mute">
          Backend server
        </label>
        <input value={server} onChange={(e) => setServer(e.target.value)} className={FIELD} />

        <label className="mt-3 block text-[10px] uppercase tracking-widest text-mute">
          Working directory (blank uses the service folder)
        </label>
        <input value={cwd} onChange={(e) => setCwd(e.target.value)} className={FIELD} />

        <label className="mt-3 block text-[10px] uppercase tracking-widest text-mute">
          Monthly token caps
        </label>
        <div className="mt-1 grid grid-cols-2 gap-2">
          <div>
            <p className="mb-1 text-[11px] text-mute">EH</p>
            <input
              value={eh}
              onChange={(e) => setEh(e.target.value)}
              placeholder="e.g. 20000000"
              className={FIELD}
            />
          </div>
          <div>
            <p className="mb-1 text-[11px] text-mute">DR</p>
            <input
              value={dr}
              onChange={(e) => setDr(e.target.value)}
              placeholder="e.g. 5000000"
              className={FIELD}
            />
          </div>
        </div>
        <p className="mt-1 text-[10px] leading-snug text-mute/70">
          Used tokens come from your Hermes sessions. Leave a cap empty for no bar.
        </p>

        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} className="rounded-lg px-3 py-1.5 text-[12px] text-mute hover:text-fg">
            Cancel
          </button>
          <button
            onClick={save}
            className="rounded-lg bg-accent px-3 py-1.5 text-[12px] font-semibold text-white"
          >
            Save
          </button>
        </div>
      </div>
    </div>
  );
}
