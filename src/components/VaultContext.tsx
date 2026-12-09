import {
  type VaultContext,
  vaultContextLabel,
  vaultContextTitle,
} from "../vault";

type Props = {
  context: VaultContext | null;
  compact?: boolean;
  onOpenPage?: (path: string) => void;
};

export function VaultContextBadge({
  context,
  compact = false,
}: {
  context: VaultContext | null;
  compact?: boolean;
}) {
  const label = vaultContextLabel(context);
  return (
    <span
      className={
        "inline-flex min-w-0 items-center gap-1 truncate " +
        (compact ? "text-[10px]" : "text-[11px]")
      }
      title={vaultContextTitle(context)}
    >
      <span aria-hidden="true">◈</span>
      <span className="truncate">{label}</span>
    </span>
  );
}

/**Shows exactly which vault pages the orchestrator prepends to the planner.*/
export default function VaultContextPanel({
  context,
  compact = false,
  onOpenPage,
}: Props) {
  if (!context) {
    return (
      <p className="rounded-lg bg-black/25 p-2 text-[11px] text-mute">
        Reading the vault context…
      </p>
    );
  }

  if (!context.ok) {
    return (
      <p className="rounded-lg bg-black/25 p-2 text-[11px] text-mute">
        {context.reason || "The vault is not configured on the service."}
      </p>
    );
  }

  if (!context.pages.length) {
    return (
      <div className="rounded-lg bg-black/25 p-2">
        <p className="text-[11px] text-mute">
          {context.project
            ? `No vault page matches “${context.project}”. The orchestrator sends no vault note.`
            : "No project folder is known yet, so no vault note is sent."}
        </p>
        {!!context.candidates.length && !compact && (
          <p className="mt-1 truncate text-[10px] text-mute/60" title={context.candidates.join(" · ")}>
            looked for {context.candidates.join(" or ")}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="rounded-lg bg-black/25 p-2">
      <p className="text-[10px] uppercase tracking-wide text-mute/80">
        {context.sent.length
          ? "Sent in the planner context"
          : "Matching vault pages"}
      </p>
      <div className="mt-1 flex flex-wrap gap-1">
        {context.pages.map((page) => {
          const sent = context.sent.includes(page);
          return (
            <button
              key={page}
              type="button"
              onClick={() => onOpenPage?.(page)}
              disabled={!onOpenPage}
              title={sent ? "This page is sent to the planner" : "This page exists but is not sent"}
              className={
                "max-w-full truncate rounded-md border px-1.5 py-0.5 text-[10px] " +
                (sent
                  ? "border-accent/60 bg-accent/15 text-accent"
                  : "border-white/10 text-mute") +
                (onOpenPage ? " hover:bg-white/10" : "")
              }
            >
              {page}
              {sent ? " · sent" : ""}
            </button>
          );
        })}
      </div>
      {!!context.root && !compact && (
        <p className="mt-1 truncate text-[10px] text-mute/60" title={context.root}>
          vault root: {context.root}
        </p>
      )}
    </div>
  );
}
