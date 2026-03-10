import { useRef, useEffect, useCallback, useMemo } from "react";
import { select } from "d3-selection";
import { drag as d3Drag } from "d3-drag";
import {
  useForceSimulation,
  type GraphNode,
  type GraphLink,
  type PositionedNode,
} from "../hooks/useForceSimulation";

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

    const dragBehavior = d3Drag<SVGGElement, PositionedNode>()
      .on("start", (event, d) => {
        dragDistRef.current = 0;
        if (!event.active) sim.alphaTarget(0.3).restart();
        d.fx = d.x;
        d.fy = d.y;
      })
      .on("drag", (event, d) => {
        dragDistRef.current += Math.abs(event.dx) + Math.abs(event.dy);
        d.fx = event.x;
        d.fy = event.y;
      })
      .on("end", (event, d) => {
        if (!event.active) sim.alphaTarget(0);
        d.fx = null;
        d.fy = null;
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
            className={`graph-link ${l.isCreator ? "graph-link--creator" : ""}`}
            x1={l.source.x}
            y1={l.source.y}
            x2={l.target.x}
            y2={l.target.y}
          />
        ))}

        {/* Nodes */}
        {positionedNodes.map((n) => {
          const isSelected = n.id === selectedNodeId;
          const isCurrentUser = n.id === currentUserNodeId;

          if (n.type === "project") {
            return (
              <g
                key={n.id}
                className="graph-node"
                transform={`translate(${n.x},${n.y})`}
                onClick={() => handleNodeClick(n.id)}
                data-id={n.id}
              >
                <rect
                  className={`graph-node-rect ${isSelected ? "graph-node--selected" : ""}`}
                  x={-RECT_W / 2}
                  y={-RECT_H / 2}
                  width={RECT_W}
                  height={RECT_H}
                  rx={8}
                  ry={8}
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
                className={`graph-node-circle ${isCurrentUser ? "graph-node-circle--current" : ""} ${isSelected ? "graph-node--selected" : ""}`}
                r={CIRCLE_R}
              />
              <text className="graph-node-label graph-node-label--user" textAnchor="middle" dy="0.35em">
                {truncate(n.label, 10)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
