import { useEffect, useMemo, useState } from "react";
import { orch, type WorkspaceTree } from "../api";

type Props = {
  server: string;
  cwd: string;
  onBack: () => void;
};

type TreeNode = {
  name: string;
  path: string;
  dir: boolean;
  children: TreeNode[];
};

function buildTree(files: string[]): TreeNode[] {
  const root: TreeNode = { name: "", path: "", dir: true, children: [] };
  for (const file of files) {
    const parts = file.split("/").filter(Boolean);
    let node = root;
    parts.forEach((part, i) => {
      const last = i === parts.length - 1;
      const path = parts.slice(0, i + 1).join("/");
      let child = node.children.find((c) => c.name === part && c.dir === !last);
      if (!child) {
        child = { name: part, path, dir: !last, children: [] };
        node.children.push(child);
      }
      node = child;
    });
  }
  const sort = (nodes: TreeNode[]): TreeNode[] => {
    nodes.sort((a, b) =>
      a.dir === b.dir ? a.name.localeCompare(b.name) : a.dir ? -1 : 1,
    );
    nodes.forEach((n) => sort(n.children));
    return nodes;
  };
  return sort(root.children);
}

function dirPaths(nodes: TreeNode[], out: string[] = []): string[] {
  for (const node of nodes) {
    if (node.dir) {
      out.push(node.path);
      dirPaths(node.children, out);
    }
  }
  return out;
}

function TreeRow({
  node,
  depth,
  expanded,
  active,
  onToggle,
  onOpen,
}: {
  node: TreeNode;
  depth: number;
  expanded: Set<string>;
  active: string;
  onToggle: (path: string) => void;
  onOpen: (path: string) => void;
}) {
  const pad = 8 + depth * 12;
  if (node.dir) {
    const open = expanded.has(node.path);
    return (
      <div>
        <button
          onClick={() => onToggle(node.path)}
          className="flex w-full items-center gap-1.5 rounded-md py-1 pr-2 text-left text-[11px] text-fg/80 hover:bg-white/10"
          style={{ paddingLeft: pad }}
          title={node.path}
        >
          <span className="w-3 shrink-0 text-mute">{open ? "▾" : "▸"}</span>
          <span className="truncate">{node.name}</span>
        </button>
        {open &&
          node.children.map((child) => (
            <TreeRow
              key={child.path}
              node={child}
              depth={depth + 1}
              expanded={expanded}
              active={active}
              onToggle={onToggle}
              onOpen={onOpen}
            />
          ))}
      </div>
    );
  }
  return (
    <button
      onClick={() => onOpen(node.path)}
      className={
        "block w-full truncate rounded-md py-1 pr-2 text-left text-[11px] hover:bg-white/10 " +
        (node.path === active ? "bg-white/10 text-fg" : "text-fg/70")
      }
      style={{ paddingLeft: pad }}
      title={node.path}
    >
      {node.name}
    </button>
  );
}

export default function Workspace({ server, cwd, onBack }: Props) {
  const [tree, setTree] = useState<WorkspaceTree | null>(null);
  const [files, setFiles] = useState<string[]>([]);
  const [path, setPath] = useState("");
  const [text, setText] = useState("");
  const [filter, setFilter] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(false);

  const nodes = useMemo(() => buildTree(files), [files]);
  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return needle ? files.filter((f) => f.toLowerCase().includes(needle)) : [];
  }, [files, filter]);

  async function loadTree() {
    setNote("");
    try {
      const r = await orch.files(server, cwd);
      setTree(r);
      setFiles(r.files || []);
      setExpanded(new Set(dirPaths(buildTree(r.files || []))));
      if (!r.ok) setNote(r.reason || "The service did not return a workspace.");
    } catch (e) {
      setTree(null);
      setFiles([]);
      setNote(String(e));
    }
  }

  useEffect(() => {
    setPath("");
    setText("");
    setFilter("");
    void loadTree();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [server, cwd]);

  async function open(next: string) {
    setPath(next);
    setText("");
    setNote("");
    setLoading(true);
    try {
      const r = await orch.file(server, cwd, next);
      if (!r.ok) throw new Error(r.reason || "That file is not text.");
      setText(r.text || "");
    } catch (e) {
      setNote(String(e));
    } finally {
      setLoading(false);
    }
  }

  function toggle(dir: string) {
    setExpanded((old) => {
      const next = new Set(old);
      if (next.has(dir)) next.delete(dir);
      else next.add(dir);
      return next;
    });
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
          <p className="text-[11px] uppercase tracking-[0.16em] text-mute">Workspace</p>
          <p className="truncate text-[10px] text-mute/70" title={tree?.root || cwd}>
            {tree?.root || cwd || "the service workspace"}
          </p>
        </div>
        <button
          onClick={() => void loadTree()}
          className="ml-auto rounded-lg border border-white/10 px-2 py-1 text-[11px] text-mute hover:bg-white/10 hover:text-fg"
        >
          Refresh
        </button>
      </div>

      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <div className="flex max-h-48 shrink-0 flex-col border-b border-white/10 md:max-h-none md:w-72 md:border-b-0 md:border-r">
          <div className="m-2 flex gap-1">
            <input
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter files"
              className="min-w-0 flex-1 rounded-lg bg-black/30 px-2 py-1.5 text-[12px] text-fg outline-none focus:ring-1 focus:ring-accent"
            />
            {filter && (
              <button
                onClick={() => setFilter("")}
                title="Clear filter"
                className="rounded-lg px-2 text-[12px] text-mute hover:bg-white/10 hover:text-fg"
              >
                ×
              </button>
            )}
          </div>
          <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-1 pb-2">
            {filter
              ? shown.slice(0, 500).map((f) => (
                  <button
                    key={f}
                    onClick={() => void open(f)}
                    className={
                      "block w-full truncate rounded-md px-2 py-1 text-left text-[11px] hover:bg-white/10 " +
                      (f === path ? "bg-white/10 text-fg" : "text-fg/70")
                    }
                    title={f}
                  >
                    {f}
                  </button>
                ))
              : nodes.map((node) => (
                  <TreeRow
                    key={node.path}
                    node={node}
                    depth={0}
                    expanded={expanded}
                    active={path}
                    onToggle={toggle}
                    onOpen={(p) => void open(p)}
                  />
                ))}
            {!files.length && (
              <p className="px-2 py-1 text-[11px] text-mute">
                {note || tree?.reason || "No files in this workspace."}
              </p>
            )}
            {!!files.length && filter && !shown.length && (
              <p className="px-2 py-1 text-[11px] text-mute">No matching files.</p>
            )}
          </div>
        </div>

        <div className="flex min-h-0 flex-1 flex-col">
          <div className="flex shrink-0 items-center gap-2 border-b border-white/10 px-3 py-1.5">
            <span className="truncate text-[11px] text-mute">
              {path || "Pick a file to view it"}
            </span>
            {!!files.length && (
              <span className="ml-auto shrink-0 text-[10px] text-mute/60">
                {files.length} files
              </span>
            )}
          </div>
          {note && <p className="px-3 py-1 text-[11px] text-accent">{note}</p>}
          {loading ? (
            <p className="px-3 py-3 text-[12px] text-mute">Reading file…</p>
          ) : (
            <pre className="scroll-thin min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words px-3 py-3 text-[12px] leading-relaxed text-fg/85">
              {text || (path ? "This file is empty." : "Open a file on the left.")}
            </pre>
          )}
        </div>
      </div>
    </div>
  );
}
