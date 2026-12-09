/**Version checks for the update popup.

The desktop build cannot inspect its own git checkout from the webview, so the
running package version is compiled into the bundle. The published package.json
is the source of truth for the latest version. A no-store fetch plus a manual
check in the menu keeps this working when a new release lands while the app is
open.*/

export const APP_VERSION =
  typeof __APP_VERSION__ === "string" ? __APP_VERSION__ : "0.0.0";
export const BUILD_TIME =
  typeof __BUILD_TIME__ === "string" ? __BUILD_TIME__ : "";

export const REPO_URL = "https://github.com/Jstowers1/lunkAgent";
export const UPDATE_URL = `${REPO_URL}#install`;
export const REMOTE_PACKAGE_URL =
  "https://raw.githubusercontent.com/Jstowers1/lunkAgent/main/package.json";

const DISMISS_KEY = "lunkagent.update.dismissed";

export type AvailableUpdate = {
  version: string;
  currentVersion: string;
  url: string;
  checkedAt: number;
  notes?: string;
};

/**Numeric semver-ish compare. Missing parts are zero, suffixes are ignored.*/
export function compareVersions(a: string, b: string): number {
  const clean = (v: string) =>
    String(v || "")
      .trim()
      .replace(/^v/i, "")
      .split(/[+-]/)[0]
      .split(".")
      .map((part) => {
        const n = Number.parseInt(part, 10);
        return Number.isFinite(n) ? n : 0;
      });
  const left = clean(a);
  const right = clean(b);
  const length = Math.max(left.length, right.length);
  for (let i = 0; i < length; i += 1) {
    const l = left[i] || 0;
    const r = right[i] || 0;
    if (l !== r) return l > r ? 1 : -1;
  }
  return 0;
}

function dismissedVersion(): string {
  try {
    return localStorage.getItem(DISMISS_KEY) || "";
  } catch {
    return "";
  }
}

/**A dismissal only hides that exact version; a newer release shows again.*/
export function updateIsDismissed(version: string): boolean {
  const seen = dismissedVersion();
  return !!seen && compareVersions(version, seen) <= 0;
}

export function dismissUpdate(version: string): void {
  try {
    localStorage.setItem(DISMISS_KEY, String(version || ""));
  } catch {
    /* private mode still lets the current popup close */
  }
}

export function clearUpdateDismissal(): void {
  try {
    localStorage.removeItem(DISMISS_KEY);
  } catch {
    /* nothing to clear */
  }
}

function versionFromPayload(data: unknown): string {
  if (!data) return "";
  if (typeof data === "string") return data.trim();
  if (typeof data !== "object") return "";
  const row = data as Record<string, unknown>;
  for (const key of ["version", "latest", "latest_version", "latestVersion"]) {
    if (typeof row[key] === "string" && row[key]) return row[key] as string;
  }
  // A GitHub contents response wraps the package.json as base64 content.
  if (typeof row.content === "string" && row.content) {
    try {
      const decoded =
        typeof atob === "function" ? atob(row.content.replace(/\s/g, "")) : "";
      const parsed = decoded ? JSON.parse(decoded) : null;
      if (parsed && typeof parsed.version === "string") return parsed.version;
    } catch {
      /* not a wrapped package.json */
    }
  }
  if (row.package && typeof row.package === "object") {
    return versionFromPayload(row.package);
  }
  return "";
}

/**Fetch the latest published version. Returns null for offline or bad data.*/
export async function checkForUpdate(
  signal?: AbortSignal,
): Promise<AvailableUpdate | null> {
  const res = await fetch(REMOTE_PACKAGE_URL, {
    cache: "no-store",
    headers: { Accept: "application/json" },
    signal,
  });
  if (!res.ok) return null;
  const raw = await res.text();
  let data: unknown = raw;
  try {
    data = JSON.parse(raw);
  } catch {
    /* a plain version string is also accepted */
  }
  const latest = versionFromPayload(data);
  if (!latest) return null;
  if (compareVersions(latest, APP_VERSION) <= 0) return null;
  return {
    version: latest,
    currentVersion: APP_VERSION,
    url: UPDATE_URL,
    checkedAt: Date.now(),
  };
}
