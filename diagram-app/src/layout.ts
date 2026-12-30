import ELK from "elkjs/lib/elk.bundled.js";
import { MarkerType, type Edge, type Node } from "@xyflow/react";
import type { StructureModel, StructureNode } from "./types";

const elk = new ELK();

export interface DiagramNodeData extends Record<string, unknown> {
  label: string;
  nodeType: string;
  startLine: number;
  endLine: number;
  isContainer: boolean;
}

const NODE_COLORS: Record<string, { bg: string; border: string; header: string }> = {
  module: { bg: "#141923", border: "#30363d", header: "#8b949e" },
  class: { bg: "#1c2233", border: "#58a6ff", header: "#79c0ff" },
  function: { bg: "#17251f", border: "#3fb950", header: "#7ee787" },
  method: { bg: "#162626", border: "#2ea0a0", header: "#76e4e4" },
  if: { bg: "#2b2114", border: "#d29922", header: "#e3b341" },
  elif: { bg: "#2b2114", border: "#d29922", header: "#e3b341" },
  else: { bg: "#2b2114", border: "#9e6a03", header: "#e3b341" },
  for: { bg: "#241d2e", border: "#a371f7", header: "#d2a8ff" },
  while: { bg: "#241d2e", border: "#a371f7", header: "#d2a8ff" },
  try: { bg: "#2b1c1f", border: "#f85149", header: "#ffa198" },
  except: { bg: "#2b1c1f", border: "#da3633", header: "#ffa198" },
  match: { bg: "#1f242c", border: "#8b949e", header: "#c9d1d9" },
};

function estimateLabelWidth(label: string): number {
  return Math.max(130, Math.min(340, label.length * 7.8 + 36));
}

export async function layoutStructureModel(
  model: StructureModel,
  fileName?: string
): Promise<{ nodes: Node<DiagramNodeData>[]; edges: Edge[] }> {
  // Hide call nodes and external calls; keep structural boxes only.
  const visibleNodes = model.nodes.filter((n) => n.type !== "call");
  const nodeMap = new Map<string, StructureNode>();
  for (const n of visibleNodes) {
    nodeMap.set(n.id, n);
  }

  const childrenByParent = new Map<string, StructureNode[]>();
  const roots: StructureNode[] = [];

  for (const n of visibleNodes) {
    if (n.parent && nodeMap.has(n.parent)) {
      const list = childrenByParent.get(n.parent) ?? [];
      list.push(n);
      childrenByParent.set(n.parent, list);
    } else {
      roots.push(n);
    }
  }

  // Sort every sibling group by source order (start_line, then end_line).
  const bySourceOrder = (a: StructureNode, b: StructureNode) =>
    a.start_line - b.start_line || a.end_line - b.end_line;
  roots.sort(bySourceOrder);
  for (const list of childrenByParent.values()) {
    list.sort(bySourceOrder);
  }

  // Deduplicate call edges between visible boxes first so we know how many side lanes to reserve.
  const seenEdges = new Set<string>();
  const callEdges: Array<{ from: string; to: string; key: string; isSelf: boolean; isFromModule: boolean }> = [];
  for (const e of model.edges) {
    if (e.type !== "calls") continue;
    if (!nodeMap.has(e.from) || !nodeMap.has(e.to)) continue;
    const key = `${e.from}->${e.to}`;
    if (seenEdges.has(key)) continue;
    seenEdges.add(key);
    callEdges.push({
      from: e.from,
      to: e.to,
      key,
      isSelf: e.from === e.to,
      isFromModule: nodeMap.get(e.from)?.type === "module",
    });
  }

  const nonSelfCount = callEdges.filter((e) => !e.isSelf).length;
  const hasSelf = callEdges.some((e) => e.isSelf);
  const LANE_GAP = 22;
  const BASE_MARGIN = hasSelf ? 96 : 24;
  const SIDE_MARGIN = nonSelfCount > 0 ? BASE_MARGIN + nonSelfCount * LANE_GAP : BASE_MARGIN;

  // Compute absolute positions & sizes in a single vertical column per parent, ordered by start_line.
  const PAD_X = 16;
  const PAD_TOP = 38;
  const PAD_BOTTOM = 16;
  const GAP_Y = 20;

  const sizeMap = new Map<string, { width: number; height: number }>();
  const flowNodes: Node<DiagramNodeData>[] = [];

  function measure(n: StructureNode): { width: number; height: number } {
    const kids = childrenByParent.get(n.id) ?? [];
    const minW = estimateLabelWidth(
      n.type === "module" && fileName ? fileName : n.label
    );
    if (kids.length === 0) {
      const sz = { width: minW, height: 42 };
      sizeMap.set(n.id, sz);
      return sz;
    }
    let maxChildW = 0;
    let totalChildH = 0;
    for (const kid of kids) {
      const ksz = measure(kid);
      maxChildW = Math.max(maxChildW, ksz.width);
      totalChildH += ksz.height;
    }
    totalChildH += GAP_Y * (kids.length - 1);
    const rightPad = n.type === "module" ? SIDE_MARGIN : hasSelf ? 84 : PAD_X;
    const sz = {
      width: Math.max(minW, maxChildW + PAD_X + rightPad),
      height: PAD_TOP + totalChildH + PAD_BOTTOM,
    };
    sizeMap.set(n.id, sz);
    return sz;
  }

  for (const r of roots) {
    measure(r);
  }

  function place(
    n: StructureNode,
    parentId: string | undefined,
    x: number,
    y: number
  ): void {
    const sz = sizeMap.get(n.id)!;
    const kids = childrenByParent.get(n.id) ?? [];
    const palette = NODE_COLORS[n.type] ?? {
      bg: "#1c2128",
      border: "#444c56",
      header: "#c9d1d9",
    };
    const displayLabel = n.type === "module" && fileName ? fileName : n.label;

    flowNodes.push({
      id: n.id,
      type: "structureNode",
      parentId,
      position: { x, y },
      width: sz.width,
      height: sz.height,
      style: {
        width: sz.width,
        height: sz.height,
        backgroundColor: palette.bg,
        border: `1.5px solid ${palette.border}`,
        borderRadius: n.type === "module" ? 10 : 7,
        color: palette.header,
      },
      data: {
        label: displayLabel,
        nodeType: n.type,
        startLine: n.start_line,
        endLine: n.end_line,
        isContainer: kids.length > 0,
      },
    });

    let cursorY = PAD_TOP;
    for (const kid of kids) {
      place(kid, n.id, PAD_X, cursorY);
      cursorY += sizeMap.get(kid.id)!.height + GAP_Y;
    }
  }

  let rootY = 16;
  for (const r of roots) {
    place(r, undefined, 16, rootY);
    rootY += sizeMap.get(r.id)!.height + 24;
  }

  // Build call edges: self-loops attach closely on the right; others get dedicated vertical lanes.
  let laneIndex = 0;
  const flowEdges: Edge[] = callEdges.map((e) => {
    const lane = e.isSelf ? -1 : laneIndex++;
    const color = e.isSelf ? "#f0883e" : e.isFromModule ? "#58a6ff" : "#7ee787";
    return {
      id: `call:${e.key}`,
      source: e.from,
      target: e.to,
      sourceHandle: "right-source",
      targetHandle: "right-target",
      type: e.isSelf ? "selfLoop" : "laneEdge",
      animated: e.isSelf,
      data: { lane, laneOffset: 54 + lane * LANE_GAP },
      label: e.isSelf ? "recursive" : e.isFromModule ? "module call" : undefined,
      labelStyle: { fill: "#c9d1d9", fontSize: 10 },
      labelBgStyle: { fill: "#0d1117", fillOpacity: 0.9 },
      style: {
        stroke: color,
        strokeWidth: 1.8,
      },
      markerEnd: {
        type: MarkerType.ArrowClosed,
        color,
        width: 14,
        height: 14,
      },
    };
  });

  // Keep elkjs imported/usable without letting it reorder siblings.
  void elk;

  return { nodes: flowNodes, edges: flowEdges };
}
