import { useRef, useEffect, useCallback, useMemo } from "react";
import { select } from "d3-selection";
import { drag as d3Drag } from "d3-drag";
import {
  useForceSimulation,
  type GraphNode,
  type GraphLink,
  type PositionedNode,
} from "../hooks/useForceSimulation";
import { DEFAULT_NODE_COLOR, type NodeColor } from "./projectColors";

interface Member {
  id: number;
  username: string;
  is_admin: boolean;
  is_creator: boolean;
}

interface ProjectWithMembers {
  name: string;
  description: string;
  created_date: string;
  members: Member[];
  isCreator: boolean;
}

interface Props {
  projects: ProjectWithMembers[];
  currentUserId: number | undefined;
  selectedNodeId: string | null;
  colorMap: Record<string, NodeColor>;
  onSelectNode: (id: string | null) => void;
}

function truncate(s: string, max: number) {
  return s.length > max ? s.slice(0, max - 1) + "\u2026" : s;
}

function buildGraph(projects: ProjectWithMembers[]) {
  const nodeMap = new Map<string, GraphNode>();
  const links: GraphLink[] = [];
  const connectedUsers = new Set<string>();

  for (const p of projects) {
    const pid = `project:${p.name}`;
    nodeMap.set(pid, { id: pid, type: "project", label: p.name });
    for (const m of p.members) {
      const uid = `user:${m.id}`;
      connectedUsers.add(uid);
      if (!nodeMap.has(uid)) {
        nodeMap.set(uid, { id: uid, type: "user", label: m.username });
      }
      links.push({ source: pid, target: uid, isCreator: m.is_creator });
    }
  }

  // Only include connected users
  const nodes = Array.from(nodeMap.values()).filter(
    (n) => n.type === "project" || connectedUsers.has(n.id)
  );

  return { nodes, links };
}

const WIDTH = 700;
const HEIGHT = 500;
const RECT_W = 120;
const RECT_H = 36;
const CIRCLE_R = 20;

export default function ProjectGraph({
  projects,
  currentUserId,
  selectedNodeId,
  colorMap,
  onSelectNode,
}: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const dragDistRef = useRef(0);

  const { nodes, links } = useMemo(() => buildGraph(projects), [projects]);

  const { positionedNodes, positionedLinks, simulation } = useForceSimulation(
    nodes,
    links,
    WIDTH,
    HEIGHT
  );

  const currentUserNodeId = currentUserId != null ? `user:${currentUserId}` : null;

  // D3 drag behavior
  useEffect(() => {
    const svg = svgRef.current;
    const sim = simulation.current;
    if (!svg || !sim) return;

    const findSimNode = (d: PositionedNode) =>
      (sim.nodes() as PositionedNode[]).find((n) => n.id === d.id);

    const dragBehavior = d3Drag<SVGGElement, PositionedNode>()
      .on("start", (event, d) => {
        dragDistRef.current = 0;
        const node = findSimNode(d);
        if (!node) return;
        if (!event.active) sim.alphaTarget(0.3).restart();
        node.fx = node.x;
        node.fy = node.y;
      })
      .on("drag", (event, d) => {
        dragDistRef.current += Math.abs(event.dx) + Math.abs(event.dy);
        const node = findSimNode(d);
        if (!node) return;
        node.fx = event.x;
        node.fy = event.y;
      })
      .on("end", (event, d) => {
        const node = findSimNode(d);
        if (!node) return;
        if (!event.active) sim.alphaTarget(0);
        node.fx = null;
        node.fy = null;
      });

    select(svg)
      .selectAll<SVGGElement, PositionedNode>(".graph-node")
      .each(function (_, i, groups) {
        const el = groups[i];
        const nodeId = el.getAttribute("data-id");
        const node = positionedNodes.find((n) => n.id === nodeId);
        if (node) select(el).datum(node).call(dragBehavior);
      });
  }, [positionedNodes, simulation]);

  const handleNodeClick = useCallback(
    (id: string) => {
      if (dragDistRef.current > 5) return; // was a drag, not a click
      onSelectNode(selectedNodeId === id ? null : id);
    },
    [selectedNodeId, onSelectNode]
  );

  const handleBgClick = useCallback(
    (e: React.MouseEvent) => {
      if ((e.target as SVGElement).tagName === "svg" || (e.target as SVGElement).tagName === "rect" && (e.target as SVGElement).classList.contains("graph-bg")) {
        onSelectNode(null);
      }
    },
    [onSelectNode]
  );

  if (projects.length === 0) {
    return (
      <div className="graph-container graph-empty">
        <p className="projects-empty">No projects yet. Create one to get started.</p>
      </div>
    );
  }

  return (
    <div className="graph-container">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="project-graph-svg"
        onClick={handleBgClick}
      >
        <rect className="graph-bg" x={0} y={0} width={WIDTH} height={HEIGHT} fill="transparent" />

        {/* Edges */}
        {positionedLinks.map((l, i) => (
          <line
            key={i}
            className="graph-link"
            x1={l.source.x}
            y1={l.source.y}
            x2={l.target.x}
            y2={l.target.y}
            strokeWidth={l.isCreator ? 3 : 1.5}
          />
        ))}

        {/* Nodes */}
        {positionedNodes.map((n) => {
          const isSelected = n.id === selectedNodeId;
          const isCurrentUser = n.id === currentUserNodeId;

          if (n.type === "project") {
            const color = colorMap[n.label] ?? DEFAULT_NODE_COLOR;
            return (
              <g
                key={n.id}
                className="graph-node"
                transform={`translate(${n.x},${n.y})`}
                onClick={() => handleNodeClick(n.id)}
                data-id={n.id}
              >
                <ellipse
                  className={`graph-node-rect ${isSelected ? "graph-node--selected" : ""}`}
                  rx={RECT_W / 2}
                  ry={RECT_H / 2}
                  style={{ fill: color.fill, stroke: isSelected ? color.hover : undefined }}
                />
                <text className="graph-node-label graph-node-label--project" textAnchor="middle" dy="0.35em">
                  {truncate(n.label, 15)}
                </text>
              </g>
            );
          }

          return (
            <g
              key={n.id}
              className="graph-node"
              transform={`translate(${n.x},${n.y})`}
              onClick={() => handleNodeClick(n.id)}
              data-id={n.id}
            >
              <circle
                className={`graph-node-circle ${isSelected ? "graph-node--selected" : ""}`}
                r={CIRCLE_R}
                style={{ stroke: isSelected ? "#475569" : undefined }}
              />
              <text className="graph-node-label graph-node-label--user" textAnchor="middle" dy="0.35em" fontWeight={isCurrentUser ? 700 : 500}>
                {truncate(n.label, 10)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
