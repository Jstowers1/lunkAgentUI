import { useEffect, useRef, useState } from "react";
import type { Msg } from "../api";
import type { VaultContext } from "../vault";
import Markdown from "./Markdown";
import { VaultContextBadge } from "./VaultContext";

type Props = {
  messages: Msg[];
  streaming: string;
  busy: boolean;
  smart: boolean;
  onSmart: (on: boolean) => void;
  onSend: (text: string) => Promise<boolean>;
  onStop: () => void;
  model: string;
  cwd: string;
  vaultContext?: VaultContext | null;
  error: string;
};

export default function Chat({
  messages,
  streaming,
  busy,
  smart,
  onSmart,
  onSend,
  onStop,
  model,
  cwd,
  vaultContext,
  error,
}: Props) {
  const [text, setText] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const boxRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length, streaming]);

  async function submit() {
    const value = text.trim();
    if (!value) return;
    //A refused send keeps the text, so nothing is lost to a busy pipeline
    const ok = await onSend(value);
    if (!ok) return;
    setText("");
    requestAnimationFrame(() => boxRef.current?.focus());
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="scroll-thin flex-1 overflow-y-auto px-3 py-4">
        <div className="mx-auto flex max-w-3xl flex-col gap-3">
          {messages.length === 0 && !streaming && (
            <div className="my-auto py-16 text-center">
              <p className="text-[13px] text-fg/80">Ask for something.</p>
              <p className="mt-1 text-[12px] text-mute">
                Smart sends it to the planner, the swarm and the validator.
              </p>
            </div>
          )}
          {messages.map((m, i) => (
            <div
              key={i}
              className={
                m.role === "user"
                  ? "self-end max-w-[85%] break-words rounded-2xl rounded-br-sm bg-gradient-to-br from-accent/30 to-violet/25 px-3.5 py-2 text-[13px] leading-relaxed text-fg"
                  : "self-start max-w-full break-words text-[13px] leading-relaxed text-fg/85"
              }
            >
              <Markdown text={m.content} />
            </div>
          ))}
          {streaming && (
            <div className="self-start max-w-full break-words text-[13px] leading-relaxed text-fg/85">
              <Markdown text={streaming} />
              <span className="ml-0.5 inline-block h-3 w-1 animate-pulse bg-accent align-middle" />
            </div>
          )}
          {busy && !streaming && (
            <p className="text-[12px] text-mute">
              <span className="pulse">Working</span>
              {smart ? " - plan, swarm, validate" : ""}
            </p>
          )}
          {error && <p className="text-[12px] text-fail">{error}</p>}
          <div ref={endRef} />
        </div>
      </div>

      <div className="safe-b shrink-0 px-3 pb-2 pt-1">
        <div className="mx-auto max-w-3xl">
          <div className="glass flex items-end gap-2 rounded-2xl px-3 py-2 focus-within:border-accent/60">
            <textarea
              ref={boxRef}
              rows={1}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void submit();
                }
              }}
              placeholder="What should we build next?"
              className="max-h-40 min-w-0 flex-1 resize-none overflow-x-hidden whitespace-pre-wrap [overflow-wrap:anywhere] bg-transparent text-[13px] leading-relaxed text-fg outline-none placeholder:text-mute/70 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
            />
            {busy ? (
              <button
                onClick={onStop}
                title="Stop the running job"
                className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-fail/90 text-white"
              >
                <span className="h-2.5 w-2.5 rounded-[2px] bg-white" />
              </button>
            ) : (
              <button
                onClick={() => void submit()}
                disabled={!text.trim()}
                title="Send"
                className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-gradient-to-br from-accent to-violet text-white shadow-lg shadow-accent/30 disabled:opacity-40"
              >
                <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
                  strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M12 19V5M5 12l7-7 7 7" />
                </svg>
              </button>
            )}
          </div>

          <div className="mt-1.5 flex flex-wrap items-center gap-2 px-1 text-[11px] text-mute">
            <button
              onClick={() => onSmart(!smart)}
              title="Smart mode: plan, swarm, validate"
              className={
                "rounded-full border px-2 py-0.5 font-semibold tracking-wide transition-colors " +
                (smart
                  ? "border-accent bg-accent/20 text-accent"
                  : "border-white/15 text-mute hover:text-fg")
              }
            >
              SMART
            </button>
            {model && <span className="truncate">{model}</span>}
            <span className="truncate opacity-70" title={cwd}>
              {cwd || "no cwd"}
            </span>
            <VaultContextBadge context={vaultContext ?? null} compact />
            <span className="ml-auto hidden opacity-60 sm:inline">
              Enter sends, Shift+Enter newline
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
