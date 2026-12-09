import { useEffect } from "react";
import { type AvailableUpdate } from "../update";

type Props = {
  update: AvailableUpdate;
  busy: boolean;
  status: string;
  error: string;
  onDismiss: () => void;
  onUpdate: () => void;
};

/**A small modal that cannot be clipped by the rails or the chat scroller.*/
export default function UpdatePopup({
  update,
  busy,
  status,
  error,
  onDismiss,
  onUpdate,
}: Props) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onDismiss();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onDismiss]);

  return (
    <div
      className="fixed inset-0 z-[60] flex items-start justify-center bg-black/55 px-4 pt-20 backdrop-blur-sm"
      onClick={() => {
        if (!busy) onDismiss();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="update-title"
        data-update-popup="true"
        className="glass w-[min(94vw,440px)] rounded-2xl p-4 shadow-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-start gap-3">
          <span
            className="mt-0.5 grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-accent/20 text-accent"
            aria-hidden="true"
          >
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 19V5M5 12l7-7 7 7" />
            </svg>
          </span>
          <div className="min-w-0 flex-1">
            <h2 id="update-title" className="text-[14px] font-bold text-fg">
              Update available
            </h2>
            <p className="mt-0.5 text-[12px] leading-snug text-mute">
              Version {update.version} is ready. You have {update.currentVersion}.
            </p>
          </div>
          <button
            type="button"
            onClick={onDismiss}
            disabled={busy}
            aria-label="Dismiss update"
            title="Dismiss update"
            className="rounded-md p-1 text-mute hover:bg-white/10 hover:text-fg disabled:opacity-40"
          >
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        {update.notes && (
          <p className="scroll-thin mt-3 max-h-32 overflow-y-auto whitespace-pre-wrap rounded-lg bg-black/25 p-2 text-[11px] leading-relaxed text-fg/75">
            {update.notes}
          </p>
        )}
        {status && (
          <p role="status" className="mt-3 rounded-lg bg-accent/10 px-2 py-1.5 text-[11px] leading-snug text-accent">
            {status}
          </p>
        )}
        {error && (
          <p role="alert" className="mt-3 rounded-lg bg-fail/10 px-2 py-1.5 text-[11px] leading-snug text-fail">
            {error}
          </p>
        )}

        <div className="mt-4 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onDismiss}
            disabled={busy}
            className="rounded-lg px-3 py-1.5 text-[12px] text-mute hover:bg-white/10 hover:text-fg disabled:opacity-40"
          >
            Dismiss
          </button>
          <button
            type="button"
            onClick={onUpdate}
            disabled={busy}
            className="rounded-lg bg-accent px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-accent/90 disabled:opacity-50"
          >
            {busy ? "Updating…" : "Update"}
          </button>
        </div>
      </div>
    </div>
  );
}
