import { useEffect, useMemo, useState } from "react";
import { webui, type WebUISettings } from "../api";

type Props = { server: string; onBack: () => void };

const READ_ONLY = new Set([
  "password_hash",
  "persisted_speech_keys",
  "password_env_var",
  "auth_enabled",
  "password_auth_enabled",
  "passkeys_enabled",
  "passwordless_enabled",
  "logged_in",
  "auth_just_enabled",
  "webui_version",
  "agent_version",
  "update_channel_version",
  "default_model",
  "default_model_provider",
  "max_tokens_effective",
  "max_tokens_fallback",
  "gateway_chat",
  "gateway_lifecycle",
  "approval_bridge",
  "onboarding_completed",
  "auth_disabled_acknowledged",
]);

const OPTIONS: Record<string, string[]> = {
  theme: ["dark", "light", "system"],
  skin: [
    "default", "ares", "mono", "graphite", "slate", "poseidon",
    "sisyphus", "charizard", "sienna", "catppuccin", "nous",
  ],
  font_size: ["small", "default", "large", "xlarge"],
  send_key: ["enter", "ctrl+enter", "shift+enter"],
  sidebar_density: ["compact", "detailed"],
  quota_chip_window: ["most_constrained", "shortest", "longest"],
  update_channel: ["stable", "experimental"],
  auto_title_refresh_every: ["0", "5", "10", "20"],
  default_message_mode: ["queue", "interrupt", "steer"],
  chat_activity_display_mode: ["compact_worklog", "transparent_stream", "hide_all_activity"],
  structured_code_default_view: ["auto", "on", "off"],
};

const LABELS: Record<string, string> = {
  theme: "Theme",
  skin: "Accent skin",
  font_size: "Font size",
  sidebar_density: "Sidebar density",
  bot_name: "Assistant name",
  rtl: "Right-to-left layout",
  send_key: "Send key",
  show_thinking: "Show thinking blocks",
  show_token_usage: "Show token usage",
  show_tps: "Show tokens per second",
  show_quota_chip: "Show quota chip",
  show_conversation_outline: "Show conversation outline",
  show_busy_placeholder_hint: "Show busy placeholder hint",
  show_titlebar_profile: "Show profile in titlebar",
  hide_empty_state_suggestions: "Hide empty-state suggestions",
  hide_empty_state_panel: "Hide empty-state panel",
  session_jump_buttons: "Session jump buttons",
  render_user_markdown: "Render markdown in prompts",
  large_text_paste_as_attachment: "Large paste as attachment",
  session_endless_scroll: "Endless transcript scroll",
  auto_scroll_follow: "Follow streaming output",
  chat_activity_display_mode: "Activity display",
  structured_code_default_view: "Structured code view",
  structured_code_auto_tree_lines: "Auto tree threshold",
  default_message_mode: "Send while running",
  new_chat_on_workspace_switch: "New chat on workspace switch",
  workspace_todos_tab: "Workspace todos tab",
  sync_to_insights: "Sync usage to insights",
  pinned_sessions_limit: "Pinned session limit",
  default_workspace: "Default workspace",
  sound_enabled: "Notification sound",
  notifications_enabled: "Browser notifications",
  tts_enabled: "Text to speech",
  tts_auto_read: "Auto-read replies",
  tts_engine: "Speech engine",
  tts_voice: "Speech voice",
  tts_rate: "Speech rate",
  tts_pitch: "Speech pitch",
  voice_mode_button: "Voice mode button",
  voice_continuous: "Continuous voice",
  voice_silence_ms: "Voice silence (ms)",
  raw_audio_mode: "Raw audio mode",
  check_for_updates: "Check for updates",
  update_channel: "Update channel",
  ignore_agent_updates: "Ignore agent updates",
  whats_new_summary_enabled: "What's-new summary",
  api_redact_enabled: "Redact secrets in API responses",
  virtualize_transcript: "Virtualize long transcripts",
  show_cli_sessions: "Show CLI sessions",
  show_claude_code_sessions: "Show Claude Code sessions",
  show_cron_sessions: "Show cron sessions",
  show_webhook_sessions: "Show webhook sessions",
  show_kanban_sessions: "Show kanban sessions",
  show_previous_messaging_sessions: "Show older messaging sessions",
  hide_composer_attach: "Hide attach button",
  hide_composer_saved_prompts: "Hide saved prompts",
  hide_composer_mic: "Hide microphone",
  hide_composer_voice_mode: "Hide voice mode",
  hide_composer_yolo: "Hide YOLO chip",
  hide_composer_profile: "Hide profile chip",
  hide_composer_workspace: "Hide workspace control",
  hide_composer_mobile_config: "Hide mobile config",
  hide_composer_model: "Hide model chip",
  hide_composer_quota_chip: "Hide quota chip",
  hide_composer_reasoning: "Hide reasoning chip",
  hide_composer_toolsets: "Hide toolsets chip",
  hide_composer_status: "Hide status text",
  hide_composer_context: "Hide context indicator",
  hide_composer_bg_badge: "Hide background badge",
  composer_control_order: "Composer control order",
  hidden_tabs: "Hidden tabs",
  tab_order: "Tab order",
  dashboard_plugins: "Dashboard plugins",
  run_journal_retention_ttl_days: "Run journal TTL (days)",
  run_journal_retention_max_runs_per_session: "Run journal max runs",
  run_journal_retention_max_bytes_per_session: "Run journal max bytes",
  run_journal_archive_ttl_days: "Run journal archive TTL (days)",
  inflight_state_max_sessions: "Recovery max sessions",
  inflight_state_max_messages: "Recovery max messages",
  inflight_state_max_tool_calls: "Recovery max tool calls",
  inflight_state_max_string_chars: "Recovery max string chars",
  inflight_state_max_json_chars: "Recovery max JSON chars",
  max_tokens: "Max tokens",
};

const GROUP_ORDER = [
  "Appearance",
  "Chat & transcript",
  "Composer",
  "Sessions & workspace",
  "Voice & notifications",
  "Updates & privacy",
  "Advanced",
  "Other",
];

function labelFor(key: string): string {
  if (LABELS[key]) return LABELS[key];
  return key
    .replace(/^hide_/, "Hide ")
    .replace(/^show_/, "Show ")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function groupFor(key: string): string {
  if (["theme", "skin", "font_size", "sidebar_density", "bot_name", "rtl"].includes(key)) {
    return "Appearance";
  }
  if (key.startsWith("hide_composer_") || key === "composer_control_order" || key === "max_tokens") {
    return "Composer";
  }
  if (key.startsWith("tts_") || key.startsWith("voice_") || key === "raw_audio_mode" ||
      key === "sound_enabled" || key === "notifications_enabled") {
    return "Voice & notifications";
  }
  if (key.startsWith("show_cli_") || key.startsWith("show_claude_") ||
      key.startsWith("show_cron_") || key.startsWith("show_webhook_") ||
      key.startsWith("show_kanban_") || key.startsWith("show_previous_") ||
      key.includes("workspace") || key === "pinned_sessions_limit" ||
      key === "new_chat_on_workspace_switch" || key === "sync_to_insights" ||
      key === "session_endless_scroll") {
    return "Sessions & workspace";
  }
  if (key.includes("update") || key === "check_for_updates" ||
      key === "ignore_agent_updates" || key === "whats_new_summary_enabled") {
    return "Updates & privacy";
  }
  if (key === "api_redact_enabled" || key.startsWith("virtualize_") ||
      key.startsWith("inflight_") || key.startsWith("run_journal_") ||
      key === "dashboard_plugins" || key === "hidden_tabs" || key === "tab_order") {
    return "Advanced";
  }
  if (key.startsWith("show_") || key.includes("transcript") || key.includes("chat") ||
      key === "send_key" || key.includes("message") || key.includes("code_") ||
      key === "render_user_markdown" || key === "large_text_paste_as_attachment" ||
      key === "auto_scroll_follow" || key === "session_jump_buttons") {
    return "Chat & transcript";
  }
  return "Other";
}

function isEditable(key: string, value: unknown): boolean {
  if (READ_ONLY.has(key) || key.startsWith("_") || value === null || value === undefined) {
    return false;
  }
  return ["boolean", "string", "number", "object"].includes(typeof value);
}

function JsonField({
  value,
  onChange,
}: {
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  const [text, setText] = useState(() => JSON.stringify(value, null, 2));
  const [bad, setBad] = useState(false);

  function commit() {
    try {
      onChange(JSON.parse(text));
      setBad(false);
    } catch {
      setBad(true);
    }
  }

  return (
    <div>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        rows={3}
        spellCheck={false}
        className="scroll-thin w-full resize-y rounded-lg border border-white/10 bg-black/30 px-2 py-1 font-mono text-[11px] text-fg outline-none focus:border-accent"
      />
      {bad && <p className="text-[10px] text-fail">Enter valid JSON to save this value.</p>}
    </div>
  );
}

function Field({
  name,
  value,
  onChange,
}: {
  name: string;
  value: unknown;
  onChange: (next: unknown) => void;
}) {
  if (typeof value === "boolean") {
    return (
      <button
        type="button"
        onClick={() => onChange(!value)}
        aria-pressed={value}
        className={
          "relative h-6 w-11 shrink-0 rounded-full border transition-colors " +
          (value ? "border-accent bg-accent/70" : "border-white/15 bg-white/10")
        }
        title={value ? "On" : "Off"}
      >
        <span
          className={
            "absolute top-1 h-4 w-4 rounded-full bg-white transition-all " +
            (value ? "left-6" : "left-1")
          }
        />
      </button>
    );
  }

  if (typeof value === "number") {
    return (
      <input
        type="number"
        value={String(value)}
        step="any"
        onChange={(e) => onChange(Number(e.target.value))}
        className="w-36 rounded-lg border border-white/10 bg-black/30 px-2 py-1 text-right text-[12px] text-fg outline-none focus:border-accent"
      />
    );
  }

  if (typeof value === "string" && OPTIONS[name]) {
    const values = OPTIONS[name].includes(value) ? OPTIONS[name] : [...OPTIONS[name], value];
    return (
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="w-48 rounded-lg border border-white/10 bg-black/30 px-2 py-1 text-[12px] text-fg outline-none focus:border-accent"
      >
        {values.map((v) => (
          <option key={v} value={v}>{v}</option>
        ))}
      </select>
    );
  }

  if (typeof value === "string") {
    return (
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="min-w-0 flex-1 rounded-lg border border-white/10 bg-black/30 px-2 py-1 text-[12px] text-fg outline-none focus:border-accent"
      />
    );
  }

  return <JsonField value={value} onChange={onChange} />;
}

export default function WebUISettings({ server, onBack }: Props) {
  const [baseline, setBaseline] = useState<WebUISettings>({});
  const [draft, setDraft] = useState<WebUISettings>({});
  const [changed, setChanged] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [status, setStatus] = useState("");

  async function load() {
    setBusy(true);
    setNote("");
    setStatus("");
    try {
      const next = await webui.settings(server);
      setBaseline(next);
      setDraft(next);
      setChanged(new Set());
    } catch (e) {
      setNote(String(e));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [server]);

  const grouped = useMemo(() => {
    const out = new Map<string, string[]>();
    for (const key of Object.keys(draft)) {
      if (!isEditable(key, draft[key])) continue;
      const group = groupFor(key);
      const keys = out.get(group) || [];
      keys.push(key);
      out.set(group, keys);
    }
    for (const keys of out.values()) keys.sort((a, b) => labelFor(a).localeCompare(labelFor(b)));
    return out;
  }, [draft]);

  function setField(key: string, value: unknown) {
    setDraft((old) => ({ ...old, [key]: value }));
    setChanged((old) => {
      const next = new Set(old);
      next.add(key);
      return next;
    });
    setStatus("");
  }

  function discard() {
    setDraft(baseline);
    setChanged(new Set());
    setNote("");
    setStatus("");
  }

  async function save() {
    if (!changed.size) return;
    const patch: WebUISettings = {};
    for (const key of changed) patch[key] = draft[key];
    setBusy(true);
    setNote("");
    setStatus("");
    try {
      const saved = await webui.saveSettings(server, patch);
      const merged = { ...draft, ...saved };
      setBaseline(merged);
      setDraft(merged);
      setChanged(new Set());
      setStatus("Hermes settings saved.");
    } catch (e) {
      setNote(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-white/10 px-3 py-2">
        <button
          onClick={onBack}
          className="rounded-lg px-2 py-1 text-[12px] text-accent hover:bg-white/10"
        >
          ‹ Back
        </button>
        <div className="min-w-0">
          <p className="text-[11px] uppercase tracking-[0.16em] text-mute">Hermes settings</p>
          <p className="truncate text-[10px] text-mute/70">
            WebUI options and preferences, saved through the LunkAgent service.
          </p>
        </div>
        <button
          onClick={() => void load()}
          disabled={busy}
          className="ml-auto rounded-lg border border-white/10 px-2 py-1 text-[11px] text-mute hover:bg-white/10 hover:text-fg disabled:opacity-40"
        >
          Reload
        </button>
      </div>

      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-3 py-3">
        {note && <p className="mb-2 text-[11px] text-accent">{note}</p>}
        {status && <p className="mb-2 text-[11px] text-done">{status}</p>}
        {!Object.keys(draft).length && !busy && (
          <p className="text-[12px] text-mute">No settings returned by the service.</p>
        )}
        {busy && !Object.keys(draft).length && (
          <p className="text-[12px] text-mute">Loading Hermes settings…</p>
        )}

        <div className="space-y-4">
          {GROUP_ORDER.map((group) => {
            const keys = grouped.get(group);
            if (!keys?.length) return null;
            return (
              <section key={group} className="rounded-xl border border-white/10 bg-white/[0.03]">
                <h3 className="border-b border-white/10 px-3 py-2 text-[10px] font-bold uppercase tracking-[0.18em] text-mute">
                  {group}
                </h3>
                <div className="divide-y divide-white/[0.06]">
                  {keys.map((key) => (
                    <div key={key} className="flex items-center gap-3 px-3 py-2">
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[12px] text-fg" title={key}>
                          {labelFor(key)}
                        </p>
                        <p className="truncate text-[10px] text-mute/60">{key}</p>
                      </div>
                      <Field
                        name={key}
                        value={draft[key]}
                        onChange={(value) => setField(key, value)}
                      />
                    </div>
                  ))}
                </div>
              </section>
            );
          })}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2 border-t border-white/10 px-3 py-2">
        <span className="text-[11px] text-mute">
          {changed.size ? `${changed.size} change${changed.size === 1 ? "" : "s"}` : "No changes"}
        </span>
        <button
          onClick={discard}
          disabled={!changed.size || busy}
          className="ml-auto rounded-lg px-2.5 py-1.5 text-[11px] text-mute hover:text-fg disabled:opacity-40"
        >
          Discard
        </button>
        <button
          onClick={() => void save()}
          disabled={!changed.size || busy}
          className="rounded-lg bg-accent px-3 py-1.5 text-[11px] font-semibold text-white disabled:opacity-40"
        >
          Save
        </button>
      </div>
    </div>
  );
}
