import { useEffect, useMemo, useRef, useState } from "react";
import type { GraphNode, VaultGraph } from "../vaultGraph";

type Props = {
  graph: VaultGraph;
  onOpenNote: (path: string) => void;
};

type Point = { x: number; y: number };

const WIDTH = 1200;
const HEIGHT = 780;

function groupColor(group: string): string {
  let hash = 0;
  for (let i = 0; i < group.length; i += 1) {
    hash = (hash * 31 + group.charCodeAt(i)) % 360;
  }
  return `hsl(${hash} 72% 64%)`;
}

function graphPoint(
  event: React.PointerEvent<SVGSVGElement> | React.WheelEvent<SVGSVGElement>,
  view: { x: number; y: number; k: number },
): Point {
  const target = event.currentTarget as Element;
  const svg =
    target instanceof SVGSVGElement
      ? target
      : (target as SVGGElement).ownerSVGElement;
  const ctm = svg?.getScreenCTM();
  if (!svg || !ctm) return { x: 0, y: 0 };
  const point = svg.createSVGPoint();
  point.x = event.clientX;
  point.y = event.clientY;
  const local = point.matrixTransform(ctm.inverse());
  return { x: (local.x - view.x) / view.k, y: (local.y - view.y) / view.k };
}

export default function VaultGraphView({ graph, onOpenNote }: Props) {
  const [positions, setPositions] = useState<Record<string, Point>>(() =>
    Object.fromEntries(graph.nodes.map((node) => [node.id, { x: node.x, y: node.y }])),
  );
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const [selected, setSelected] = useState<string | null>(null);
  const [selectedEdge, setSelectedEdge] = useState<string | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [hoverEdge, setHoverEdge] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const drag = useRef<{ id: string; dx: number; dy: number } | null>(null);
  const pan = useRef<{ x: number; y: number; vx: number; vy: number } | null>(null);

  useEffect(() => {
    setPositions(
      Object.fromEntries(graph.nodes.map((node) => [node.id, { x: node.x, y: node.y }])),
    );
    setView({ x: 0, y: 0, k: 1 });
    setSelected(null);
    setSelectedEdge(null);
    setHover(null);
    setHoverEdge(null);
  }, [graph]);

  const byId = useMemo(
    () => new Map(graph.nodes.map((node) => [node.id, node])),
    [graph.nodes],
  );
  const selectedNode = selected ? byId.get(selected) || null : null;
  const selectedLink = selectedEdge
    ? graph.edges.find((edge) => edge.id === selectedEdge) || null
    : null;
  const active = hover || selected;
  const neighbors = useMemo(() => {
    const out = new Set<string>();
    if (!active) return out;
    for (const edge of graph.edges) {
      if (edge.source === active) out.add(edge.target);
      if (edge.target === active) out.add(edge.source);
    }
    return out;
  }, [active, graph.edges]);

  const needle = query.trim().toLowerCase();
  const matches = useMemo(() => {
    if (!needle) return new Set<string>();
    return new Set(
      graph.nodes
        .filter((node) =>
          `${node.label} ${node.group} ${node.id}`.toLowerCase().includes(needle),
        )
        .map((node) => node.id),
    );
  }, [graph.nodes, needle]);

  function updateNode(id: string, point: Point) {
    setPositions((old) => ({ ...old, [id]: point }));
  }

  function onPointerDown(event: React.PointerEvent<SVGSVGElement>) {
    const target = event.target as Element;
    if (target.closest("[data-vault-node]") || target.closest("[data-vault-edge]")) return;
    pan.current = {
      x: event.clientX,
      y: event.clientY,
      vx: view.x,
      vy: view.y,
    };
    setSelected(null);
    setSelectedEdge(null);
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function onPointerMove(event: React.PointerEvent<SVGSVGElement>) {
    if (drag.current) {
      const point = graphPoint(event, view);
      updateNode(drag.current.id, {
        x: point.x + drag.current.dx,
        y: point.y + drag.current.dy,
      });
      return;
    }
    if (pan.current) {
      const factor = WIDTH / Math.max(event.currentTarget.clientWidth, 1);
      setView((old) => ({
        ...old,
        x: pan.current ? pan.current.vx + (event.clientX - pan.current.x) * factor : old.x,
        y: pan.current ? pan.current.vy + (event.clientY - pan.current.y) * factor : old.y,
      }));
    }
  }

  function onPointerUp(event: React.PointerEvent<SVGSVGElement>) {
    drag.current = null;
    pan.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }

  function onWheel(event: React.WheelEvent<SVGSVGElement>) {
    event.preventDefault();
    const svg = event.currentTarget;
    const ctm = svg.getScreenCTM();
    if (!ctm) return;
    const point = svg.createSVGPoint();
    point.x = event.clientX;
    point.y = event.clientY;
    const local = point.matrixTransform(ctm.inverse());
    const wx = (local.x - view.x) / view.k;
    const wy = (local.y - view.y) / view.k;
    const nextK = Math.min(4, Math.max(0.25, view.k * (event.deltaY < 0 ? 1.14 : 0.88)));
    setView({
      k: nextK,
      x: local.x - wx * nextK,
      y: local.y - wy * nextK,
    });
  }

  const connected = (node: GraphNode) =>
    graph.edges.filter((edge) => edge.source === node.id || edge.target === node.id);

  return (
    <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
      <div className="relative flex min-h-[300px] flex-1 flex-col border-b border-white/10 lg:border-b-0 lg:border-r">
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-white/10 px-3 py-1.5">
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Highlight notes"
            className="min-w-[130px] flex-1 rounded-lg bg-black/30 px-2 py-1 text-[11px] text-fg outline-none focus:ring-1 focus:ring-accent"
          />
          <span className="text-[10px] text-mute">
            {graph.nodes.length} nodes · {graph.edges.length} links
          </span>
          <button
            type="button"
            onClick={() => {
              setView({ x: 0, y: 0, k: 1 });
              setQuery("");
              setSelected(null);
              setSelectedEdge(null);
            }}
            className="rounded-md border border-white/10 px-2 py-0.5 text-[10px] text-mute hover:bg-white/10 hover:text-fg"
          >
            Reset view
          </button>
        </div>
        <svg
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          preserveAspectRatio="xMidYMid meet"
          role="img"
          aria-label="Vault note graph"
          data-vault-graph="true"
          className="scroll-thin min-h-0 flex-1 touch-none select-none bg-[radial-gradient(circle_at_50%_45%,rgba(91,140,255,0.09),transparent_55%)]"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onWheel={onWheel}
        >
          <defs>
            <marker
              id="vault-arrow"
              viewBox="0 0 10 10"
              refX="17"
              refY="5"
              markerWidth="4"
              markerHeight="4"
              orient="auto-start-reverse"
            >
              <path d="M 0 0 L 10 5 L 0 10 z" fill="rgba(139,152,179,0.55)" />
            </marker>
          </defs>
          <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
            {graph.edges.map((edge) => {
              const a = positions[edge.source];
              const b = positions[edge.target];
              if (!a || !b) return null;
              const dim =
                !!needle &&
                !matches.has(edge.source) &&
                !matches.has(edge.target);
              const lit =
                edge.id === hoverEdge ||
                edge.id === selectedEdge ||
                (!!active && (edge.source === active || edge.target === active));
              return (
                <g key={edge.id} data-vault-edge={edge.id}>
                  <line
                    x1={a.x}
                    y1={a.y}
                    x2={b.x}
                    y2={b.y}
                    stroke={lit ? "#5b8cff" : "rgba(139,152,179,0.3)"}
                    strokeWidth={lit ? 2.4 : 1}
                    strokeDasharray={edge.source.startsWith("missing:") ? "5 4" : undefined}
                    markerEnd="url(#vault-arrow)"
                    opacity={dim ? 0.12 : 1}
                  />
                  <line
                    x1={a.x}
                    y1={a.y}
                    x2={b.x}
                    y2={b.y}
                    stroke="transparent"
                    strokeWidth="12"
                    className="cursor-pointer"
                    onPointerEnter={() => setHoverEdge(edge.id)}
                    onPointerLeave={() => setHoverEdge(null)}
                    onClick={(event) => {
                      event.stopPropagation();
                      setSelectedEdge(edge.id);
                      setSelected(null);
                    }}
                  >
                    <title>
                      {byId.get(edge.source)?.label} → {byId.get(edge.target)?.label}
                    </title>
                  </line>
                </g>
              );
            })}
            {graph.nodes.map((node) => {
              const point = positions[node.id] || { x: node.x, y: node.y };
              const dim =
                !!needle && !matches.has(node.id) && !neighbors.has(node.id);
              const isActive = node.id === active || node.id === selected;
              const isNeighbor = neighbors.has(node.id);
              const radius = 6 + Math.min(9, node.degree * 1.15);
              const showLabel =
                graph.nodes.length <= 90 ||
                node.degree > 0 ||
                isActive ||
                isNeighbor ||
                view.k > 1.35;
              return (
                <g
                  key={node.id}
                  data-vault-node={node.id}
                  transform={`translate(${point.x} ${point.y})`}
                  opacity={dim ? 0.16 : 1}
                  className="cursor-pointer"
                  onPointerEnter={() => setHover(node.id)}
                  onPointerLeave={() => setHover((old) => (old === node.id ? null : old))}
                  onPointerDown={(event) => {
                    if (event.button !== 0) return;
                    event.stopPropagation();
                    const target = graphPoint(
                      event as unknown as React.PointerEvent<SVGSVGElement>,
                      view,
                    );
                    drag.current = {
                      id: node.id,
                      dx: point.x - target.x,
                      dy: point.y - target.y,
                    };
                    setSelected(node.id);
                    setSelectedEdge(null);
                    event.currentTarget.ownerSVGElement?.setPointerCapture(event.pointerId);
                  }}
                  onClick={(event) => {
                    event.stopPropagation();
                    setSelected(node.id);
                    setSelectedEdge(null);
                  }}
                  onDoubleClick={(event) => {
                    event.stopPropagation();
                    if (!node.missing) onOpenNote(node.id);
                  }}
                >
                  <circle
                    r={radius + (isActive ? 4 : 0)}
                    fill={isActive ? "#5b8cff" : groupColor(node.group)}
                    fillOpacity={node.missing ? 0.12 : 0.9}
                    stroke={isActive ? "#dbe6ff" : node.missing ? "#8b98b3" : groupColor(node.group)}
                    strokeWidth={isActive ? 3 : 1.5}
                    strokeDasharray={node.missing ? "4 3" : undefined}
                  />
                  {node.missing && (
                    <text
                      textAnchor="middle"
                      dominantBaseline="central"
                      fontSize="10"
                      fill="#8b98b3"
                    >
                      ?
                    </text>
                  )}
                  {showLabel && (
                    <text
                      x={radius + 6}
                      y={1}
                      fontSize={isActive ? 13 : 11}
                      fill={isActive ? "#e8edf7" : "rgba(232,237,247,0.72)"}
                      stroke="#070a12"
                      strokeWidth="3"
                      paintOrder="stroke"
                      className="pointer-events-none"
                    >
                      {node.label}
                    </text>
                  )}
                  <title>
                    {node.missing
                      ? `Unresolved link: ${node.label}`
                      : `${node.id} · ${connected(node).length} links (double-click to open)`}
                  </title>
                </g>
              );
            })}
          </g>
        </svg>
        <p className="pointer-events-none absolute bottom-2 left-3 text-[10px] text-mute/60">
          Drag nodes · drag background to pan · scroll to zoom · double-click to open
        </p>
      </div>

      <aside className="scroll-thin max-h-56 w-full shrink-0 overflow-y-auto px-3 py-2 lg:max-h-none lg:w-72">
        <p className="text-[10px] uppercase tracking-[0.16em] text-mute">Graph details</p>
        {selectedLink ? (
          <div className="mt-2 rounded-xl border border-white/10 bg-white/[0.04] p-2.5">
            <p className="text-[11px] font-semibold text-fg">Link</p>
            <p className="mt-1 break-words text-[11px] text-fg/80">
              {byId.get(selectedLink.source)?.label} → {byId.get(selectedLink.target)?.label}
            </p>
            {selectedLink.label && (
              <p className="mt-1 text-[10px] text-mute">alias: {selectedLink.label}</p>
            )}
            <div className="mt-2 flex flex-wrap gap-1">
              {[selectedLink.source, selectedLink.target].map((id) => {
                const node = byId.get(id);
                if (!node || node.missing) return null;
                return (
                  <button
                    key={id}
                    type="button"
                    onClick={() => onOpenNote(id)}
                    className="rounded-md border border-white/10 px-1.5 py-0.5 text-[10px] text-accent hover:bg-white/10"
                  >
                    open {node.label}
                  </button>
                );
              })}
            </div>
          </div>
        ) : selectedNode ? (
          <div className="mt-2 rounded-xl border border-white/10 bg-white/[0.04] p-2.5">
            <div className="flex items-start gap-2">
              <span
                className="mt-1 h-2.5 w-2.5 shrink-0 rounded-full"
                style={{ background: groupColor(selectedNode.group) }}
              />
              <div className="min-w-0 flex-1">
                <p className="truncate text-[12px] font-semibold text-fg" title={selectedNode.id}>
                  {selectedNode.label}
                </p>
                <p className="truncate text-[10px] text-mute">{selectedNode.missing ? "unresolved link" : selectedNode.id}</p>
              </div>
            </div>
            <div className="mt-2 flex items-center gap-2 text-[10px] text-mute">
              <span className="rounded-full bg-white/10 px-1.5 py-0.5">{selectedNode.group}</span>
              <span>{connected(selectedNode).length} links</span>
            </div>
            {!selectedNode.missing && (
              <button
                type="button"
                onClick={() => onOpenNote(selectedNode.id)}
                className="mt-2 rounded-lg bg-accent px-2 py-1 text-[10px] font-semibold text-white"
              >
                Open note
              </button>
            )}
            {!!connected(selectedNode).length && (
              <div className="mt-2">
                <p className="text-[10px] uppercase tracking-wide text-mute/70">Connected</p>
                <div className="mt-1 flex flex-wrap gap-1">
                  {connected(selectedNode).map((edge) => {
                    const other = byId.get(
                      edge.source === selectedNode.id ? edge.target : edge.source,
                    );
                    if (!other) return null;
                    return (
                      <button
                        key={edge.id}
                        type="button"
                        onClick={() => {
                          setSelected(other.id);
                          setSelectedEdge(null);
                        }}
                        className="max-w-full truncate rounded-md border border-white/10 px-1.5 py-0.5 text-[10px] text-fg/75 hover:bg-white/10"
                        title={other.id}
                      >
                        {other.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        ) : (
          <p className="mt-2 text-[11px] leading-relaxed text-mute">
            Click a node to inspect its links, or an edge to see both notes. Unresolved
            wiki links appear as dashed nodes.
          </p>
        )}

        <div className="mt-3">
          <p className="text-[10px] uppercase tracking-wide text-mute/70">Groups</p>
          <div className="mt-1 flex flex-wrap gap-1">
            {[...new Set(graph.nodes.map((node) => node.group))].slice(0, 12).map((group) => (
              <span
                key={group}
                className="inline-flex items-center gap-1 rounded-md bg-white/[0.04] px-1.5 py-0.5 text-[10px] text-mute"
              >
                <span
                  className="h-1.5 w-1.5 rounded-full"
                  style={{ background: groupColor(group) }}
                />
                {group}
              </span>
            ))}
          </div>
        </div>
      </aside>
    </div>
  );
}
