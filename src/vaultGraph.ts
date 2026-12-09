/**Build an interactive note graph from markdown wiki links and .md links.*/

export type GraphNode = {
  id: string;
  label: string;
  group: string;
  missing: boolean;
  x: number;
  y: number;
  vx: number;
  vy: number;
  degree: number;
};

export type GraphEdge = {
  id: string;
  source: string;
  target: string;
  label?: string;
};

export type VaultGraph = {
  nodes: GraphNode[];
  edges: GraphEdge[];
};

function clean(path: string): string {
  return String(path || "")
    .replace(/\\/g, "/")
    .replace(/^\.?\//, "")
    .replace(/\/+/g, "/")
    .trim();
}

function withoutExtension(path: string): string {
  return clean(path).replace(/\.md$/i, "");
}

function labelFor(path: string): string {
  const parts = clean(path).split("/");
  return (parts[parts.length - 1] || path).replace(/\.md$/i, "");
}

function groupFor(path: string): string {
  const parts = clean(path).split("/");
  return parts.length > 1 ? parts[0] : "Root";
}

function hash(text: string): number {
  let n = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    n ^= text.charCodeAt(i);
    n = Math.imul(n, 16777619);
  }
  return Math.abs(n);
}

function linksIn(text: string): { target: string; label?: string }[] {
  const out: { target: string; label?: string }[] = [];
  // [[Note]], [[Note|label]], [[Note#heading]], and embed links.
  const wiki = /!?\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]/g;
  for (const match of text.matchAll(wiki)) {
    const target = clean(match[1] || "");
    if (target) out.push({ target, label: match[2]?.trim() || undefined });
  }
  // [label](Note.md) and [label](folder/Note.md#heading)
  const markdown = /\[[^\]]*\]\(([^)]+?\.md(?:#[^)]*)?)\)/gi;
  for (const match of text.matchAll(markdown)) {
    const target = clean(String(match[1] || "").split("#")[0]);
    if (target && !/^[a-z]+:/i.test(target)) out.push({ target });
  }
  return out;
}

export function buildVaultGraph(
  files: string[],
  contents: Record<string, string>,
): VaultGraph {
  const canonical = new Map<string, string>();
  const byNoExtension = new Map<string, string>();
  const byBase = new Map<string, string | null>();
  for (const file of files) {
    const path = clean(file);
    if (!path) continue;
    canonical.set(path.toLowerCase(), path);
    byNoExtension.set(withoutExtension(path).toLowerCase(), path);
    const base = labelFor(path).toLowerCase();
    if (byBase.has(base) && byBase.get(base) !== path) byBase.set(base, null);
    else byBase.set(base, path);
  }

  const resolve = (target: string): string | null => {
    const raw = clean(target);
    if (!raw) return null;
    const withMd = /\.md$/i.test(raw) ? raw : `${raw}.md`;
    return (
      canonical.get(raw.toLowerCase()) ||
      canonical.get(withMd.toLowerCase()) ||
      byNoExtension.get(withoutExtension(raw).toLowerCase()) ||
      byBase.get(labelFor(raw).toLowerCase()) ||
      null
    );
  };

  const nodeMap = new Map<string, GraphNode>();
  const addNode = (path: string, missing = false): GraphNode => {
    const key = missing ? `missing:${path.toLowerCase()}` : path;
    const exists = nodeMap.get(key);
    if (exists) return exists;
    const node: GraphNode = {
      id: key,
      label: labelFor(path),
      group: missing ? "Unresolved" : groupFor(path),
      missing,
      x: 0,
      y: 0,
      vx: 0,
      vy: 0,
      degree: 0,
    };
    nodeMap.set(key, node);
    return node;
  };

  for (const file of files) addNode(clean(file));

  const edgeMap = new Map<string, GraphEdge>();
  for (const file of files) {
    const sourcePath = clean(file);
    const sourceNode = addNode(sourcePath);
    const text = contents[file] ?? contents[sourcePath] ?? "";
    for (const link of linksIn(text)) {
      const targetPath = resolve(link.target);
      const targetNode = targetPath
        ? addNode(targetPath)
        : addNode(clean(link.target), true);
      if (sourceNode.id === targetNode.id) continue;
      const key = `${sourceNode.id}\u0000${targetNode.id}`;
      if (edgeMap.has(key)) continue;
      edgeMap.set(key, {
        id: key,
        source: sourceNode.id,
        target: targetNode.id,
        label: link.label,
      });
      sourceNode.degree += 1;
      targetNode.degree += 1;
    }
  }

  return { nodes: [...nodeMap.values()], edges: [...edgeMap.values()] };
}

/**A deterministic, small force layout. Enough for a readable vault graph.*/
export function layoutVaultGraph(
  graph: VaultGraph,
  width = 1200,
  height = 780,
): VaultGraph {
  const nodes = graph.nodes.map((node) => ({ ...node }));
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const count = nodes.length;
  if (!count) return { nodes, edges: graph.edges };
  const spread = Math.min(width, height) * 0.34;
  nodes.forEach((node, i) => {
    const h = hash(node.id);
    const angle = (i / count) * Math.PI * 2 + (h % 31) / 31;
    const ring = spread * (0.35 + ((h % 100) / 100) * 0.85);
    node.x = width / 2 + Math.cos(angle) * ring;
    node.y = height / 2 + Math.sin(angle) * ring;
    node.vx = 0;
    node.vy = 0;
  });

  const area = width * height;
  const k = Math.sqrt(area / Math.max(count, 1)) * 0.72;
  const iterations = count > 320 ? 70 : count > 160 ? 100 : 150;
  for (let step = 0; step < iterations; step += 1) {
    const cooling = 1 - step / iterations;
    for (let i = 0; i < count; i += 1) {
      const a = nodes[i];
      for (let j = i + 1; j < count; j += 1) {
        const b = nodes[j];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 0.01) {
          dx = (hash(a.id) % 7) - 3 || 1;
          dy = (hash(b.id) % 7) - 3 || 1;
          d2 = dx * dx + dy * dy;
        }
        const force = (k * k) / d2;
        const d = Math.sqrt(d2);
        a.vx += (dx / d) * force;
        a.vy += (dy / d) * force;
        b.vx -= (dx / d) * force;
        b.vy -= (dy / d) * force;
      }
    }
    for (const edge of graph.edges) {
      const a = byId.get(edge.source);
      const b = byId.get(edge.target);
      if (!a || !b) continue;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const d = Math.sqrt(dx * dx + dy * dy) || 1;
      const force = (d - k * 0.95) * 0.012;
      a.vx += (dx / d) * force;
      a.vy += (dy / d) * force;
      b.vx -= (dx / d) * force;
      b.vy -= (dy / d) * force;
    }
    for (const node of nodes) {
      node.vx += (width / 2 - node.x) * 0.0025;
      node.vy += (height / 2 - node.y) * 0.0025;
      const speed = Math.sqrt(node.vx * node.vx + node.vy * node.vy) || 1;
      const limit = 26 * cooling;
      const scale = speed > limit ? limit / speed : 1;
      node.x += node.vx * scale;
      node.y += node.vy * scale;
      node.vx *= 0.72;
      node.vy *= 0.72;
    }
  }

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const node of nodes) {
    minX = Math.min(minX, node.x);
    minY = Math.min(minY, node.y);
    maxX = Math.max(maxX, node.x);
    maxY = Math.max(maxY, node.y);
  }
  const pad = 55;
  const scaleX = (width - pad * 2) / Math.max(maxX - minX, 1);
  const scaleY = (height - pad * 2) / Math.max(maxY - minY, 1);
  const scale = Math.min(scaleX, scaleY, 1.35);
  for (const node of nodes) {
    node.x = pad + (node.x - minX) * scale;
    node.y = pad + (node.y - minY) * scale;
  }
  return { nodes, edges: graph.edges };
}
