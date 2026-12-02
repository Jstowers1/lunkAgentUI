import { useEffect, useRef, useState } from "react";
import type { Msg } from "../api";

type Props = {
  messages: Msg[];
  streaming: string;
  busy: boolean;
  smart: boolean;
  onSmart: (on: boolean) => void;
  onSend: (text: string) => void;
  onStop: () => void;
  model: string;
  cwd: string;
  error: string;
  lines: string[];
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
  error,
  lines,
}: Props) {
  const [text, setText] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const boxRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length, streaming]);

  function submit() {
    const value = text.trim();
    if (!value) return;
    onSend(value);
    setText("");
    requestAnimationFrame(() => boxRef.current?.focus());
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="scroll-thin flex-1 overflow-y-auto px-3 py-4">
        <div className="mx-auto flex max-w-3xl flex-col gap-3">
          {messages.length === 0 && !streaming && (
            <div className="mt-10 text-center">
              <p className="text-sm text-mute">Ask for something.</p>
              <p className="mt-1 text-[12px] text-mute/70">
                Smart sends it to the planner, the swarm and the validator.
              </p>
            </div>
          )}
          {lines.map((l, i) => (
            <div key={`l${i}`} className="flex items-center gap-2 text-[12px] text-mute">
              <span className="pulse h-1.5 w-1.5 rounded-full bg-accent" />
              {l}
            </div>
          ))}
          {messages.map((m, i) => (
            <div
              key={i}
              className={
                m.role === "user"
                  ? "self-end max-w-[85%] rounded-2xl rounded-br-sm bg-accent/15 px-3 py-2 text-[13px] leading-relaxed text-fg"
                  : "self-start max-w-full whitespace-pre-wrap break-words text-[13px] leading-relaxed text-fg/90"
              }
            >
              {m.content}
            </div>
          ))}
          {streaming && (
            <div className="self-start max-w-full whitespace-pre-wrap break-words text-[13px] leading-relaxed text-fg/90">
              {streaming}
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

      <div className="safe-b shrink-0 border-t border-line bg-panel/70 px-3 py-2">
        <div className="mx-auto max-w-3xl">
          <div className="flex items-end gap-2 rounded-2xl border border-line bg-raise px-3 py-2 focus-within:border-accent">
            <textarea
              ref={boxRef}
              rows={1}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  submit();
                }
              }}
              placeholder="What should we build next?"
              className="max-h-40 flex-1 resize-none bg-transparent text-[13px] leading-relaxed text-fg outline-none placeholder:text-mute/70"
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
                onClick={submit}
                disabled={!text.trim()}
                title="Send"
                className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-accent text-white disabled:opacity-40"
              >
                <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2">
                  <path d="M12 19V5M5 12l7-7 7 7" strokeLinecap="round" strokeLinejoin="round" />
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
                  : "border-line text-mute hover:text-fg")
              }
            >
              SMART
            </button>
            <span className="truncate">{model || "no model"}</span>
            <span className="truncate opacity-70" title={cwd}>
              {cwd || "no cwd"}
            </span>
            <span className="ml-auto hidden sm:inline opacity-60">
              Enter sends, Shift+Enter newline
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
