/**Helpers shared by the vault editor, graph, and context badges.*/

export type VaultContext = {
  ok: boolean;
  reason?: string;
  root?: string;
  project: string;
  candidates: string[];
  /**Every candidate that exists in the vault tree.*/
  pages: string[];
  /**The one note the orchestrator actually prepends to the planner prompt.*/
  sent: string[];
};

export function normalizeVaultPath(path: string): string {
  return String(path || "")
    .replace(/\\/g, "/")
    .replace(/^\.?\//, "")
    .replace(/\/+/g, "/");
}

export function projectName(cwd: string): string {
  const clean = String(cwd || "").replace(/[\\/]+$/, "");
  const parts = clean.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] || "";
}

/**Mirror orchestrator.vault_note: Projects/<name>.md first, then <name>.md.*/
export function vaultContextFor(
  files: string[] | undefined,
  cwd: string,
  root?: string,
  reason?: string,
): VaultContext {
  const project = projectName(cwd);
  const candidates = project
    ? [`Projects/${project}.md`, `${project}.md`]
    : [];
  if (files === undefined) {
    return {
      ok: false,
      reason: reason || "The vault tree is unavailable.",
      root,
      project,
      candidates,
      pages: [],
      sent: [],
    };
  }
  const known = new Map(
    files.map((file) => [normalizeVaultPath(file).toLowerCase(), normalizeVaultPath(file)]),
  );
  const pages = candidates
    .map((candidate) => known.get(candidate.toLowerCase()))
    .filter((page): page is string => !!page);
  return {
    ok: true,
    root,
    project,
    candidates,
    pages,
    //The backend stops at the first hit in candidate order.
    sent: pages.slice(0, 1),
  };
}

export function vaultContextLabel(context: VaultContext | null | undefined): string {
  if (!context) return "vault: checking…";
  if (!context.ok) return "vault: unavailable";
  if (context.sent.length) return `vault: ${context.sent.join(", ")}`;
  return context.project
    ? `vault: no page for ${context.project}`
    : "vault: no project page";
}

export function vaultContextTitle(context: VaultContext | null | undefined): string {
  if (!context) return "Reading the vault tree";
  if (!context.ok) return context.reason || "Vault unavailable";
  if (context.sent.length) {
    return `Sent in the planner context: ${context.sent.join(", ")}`;
  }
  const wanted = context.candidates.length
    ? context.candidates.join(" or ")
    : "a project note";
  return `No vault page matches ${wanted}. The planner gets no vault note.`;
}
