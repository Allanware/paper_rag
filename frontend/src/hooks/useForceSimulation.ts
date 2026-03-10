import { useRef, useState, useEffect, useCallback } from "react";
import {
  forceSimulation,
  forceLink,
  forceManyBody,
  forceCenter,
  forceCollide,
  type Simulation,
  type SimulationNodeDatum,
  type SimulationLinkDatum,
} from "d3-force";

export interface GraphNode extends SimulationNodeDatum {
  id: string;
  type: "project" | "user";
  label: string;
}

export interface GraphLink extends SimulationLinkDatum<GraphNode> {
  source: string | GraphNode;
  target: string | GraphNode;
  isCreator: boolean;
}

export interface PositionedNode extends GraphNode {
  x: number;
  y: number;
}

export interface PositionedLink {
  source: PositionedNode;
  target: PositionedNode;
  isCreator: boolean;
}

export function useForceSimulation(
  nodes: GraphNode[],
  links: GraphLink[],
  width: number,
  height: number
) {
  const simRef = useRef<Simulation<GraphNode, GraphLink> | null>(null);
  const rafRef = useRef<number>(0);
  const boundsRef = useRef({ width, height });
  boundsRef.current = { width, height };
  const [positionedNodes, setPositionedNodes] = useState<PositionedNode[]>([]);
  const [positionedLinks, setPositionedLinks] = useState<PositionedLink[]>([]);

  const flush = useCallback(() => {
    const sim = simRef.current;
    if (!sim) return;
    const pad = 30;
    const { width: w, height: h } = boundsRef.current;
    const simNodes = sim.nodes() as PositionedNode[];
    for (const n of simNodes) {
      n.x = Math.max(pad, Math.min(w - pad, n.x));
      n.y = Math.max(pad, Math.min(h - pad, n.y));
    }
    setPositionedNodes(simNodes.map((n) => ({ ...n })));

    const linkForce = sim.force("link") as ReturnType<typeof forceLink<GraphNode, GraphLink>> | undefined;
    if (linkForce) {
      const simLinks = linkForce.links() as PositionedLink[];
      setPositionedLinks(simLinks.map((l) => ({ ...l })));
    }
  }, []);

  useEffect(() => {
    if (nodes.length === 0) {
      simRef.current?.stop();
      simRef.current = null;
      setPositionedNodes([]);
      setPositionedLinks([]);
      return;
    }

    const prev = simRef.current;
    const prevMap = new Map<string, { x: number; y: number; vx: number; vy: number }>();
    if (prev) {
      for (const n of prev.nodes()) {
        if (n.x != null && n.y != null) {
          prevMap.set(n.id, { x: n.x, y: n.y, vx: n.vx ?? 0, vy: n.vy ?? 0 });
        }
      }
      prev.stop();
      cancelAnimationFrame(rafRef.current);
    }

    // Preserve positions for existing nodes
    const newNodes: GraphNode[] = nodes.map((n) => {
      const old = prevMap.get(n.id);
      return old ? { ...n, x: old.x, y: old.y, vx: old.vx, vy: old.vy } : { ...n };
    });

    const newLinks: GraphLink[] = links.map((l) => ({ ...l }));

    const sim = forceSimulation<GraphNode, GraphLink>(newNodes)
      .force(
        "link",
        forceLink<GraphNode, GraphLink>(newLinks)
          .id((d) => d.id)
          .distance(120)
      )
      .force("charge", forceManyBody().strength(-300))
      .force("center", forceCenter(width / 2, height / 2))
      .force("collide", forceCollide<GraphNode>().radius((d) => (d.type === "project" ? 70 : 30)));

    // If we had previous nodes, reheat gently
    if (prevMap.size > 0) {
      sim.alpha(0.3).restart();
    }

    sim.on("tick", () => {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = requestAnimationFrame(flush);
    });

    simRef.current = sim;

    return () => {
      sim.stop();
      cancelAnimationFrame(rafRef.current);
    };
  }, [nodes, links, width, height, flush]);

  const reheat = useCallback(() => {
    simRef.current?.alpha(0.3).restart();
  }, []);

  return { positionedNodes, positionedLinks, simulation: simRef, reheat };
}
