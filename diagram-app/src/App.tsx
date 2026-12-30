import { useCallback, useEffect, useRef, useState } from "react";
import {
  Background,
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";

import { layoutStructureModel, type DiagramNodeData } from "./layout";
import type { HelperMessage, NotepadWindowInfo } from "./types";

interface TauriGlobal {
  core?: {
    invoke: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T>;
  };
  event?: {
    listen: (
      event: string,
      handler: (evt: { payload: string }) => void
    ) => Promise<() => void>;
  };
}

function getTauri(): TauriGlobal | undefined {
  return (window as unknown as { __TAURI__?: TauriGlobal }).__TAURI__;
}

function StructureBoxNode({ data }: NodeProps<Node<DiagramNodeData>>) {
  return (
    <div className="structure-node">
      <Handle id="top-target" type="target" position={Position.Top} />
      <Handle id="left-target" type="target" position={Position.Left} style={{ top: "50%" }} />
      <Handle id="right-target" type="target" position={Position.Right} style={{ top: "68%" }} />
      <div className="structure-node-header" title={data.label}>
        {data.nodeType !== "module" && (
          <span className="structure-node-kind">{data.nodeType}</span>
        )}
        <strong>{data.label}</strong>
      </div>
      <Handle id="right-source" type="source" position={Position.Right} style={{ top: "32%" }} />
      <Handle id="bottom-source" type="source" position={Position.Bottom} />
    </div>
  );
}

function SelfLoopEdge({
  id,
  sourceX,
  sourceY,
  targetY,
  style,
  markerEnd,
  label,
}: EdgeProps) {
  const loopOut = 28;
  const path = `M ${sourceX} ${sourceY} C ${sourceX + loopOut} ${sourceY - 8}, ${sourceX + loopOut} ${targetY + 8}, ${sourceX} ${targetY}`;
  const labelX = sourceX + loopOut + 5;
  const labelY = (sourceY + targetY) / 2;
  return (
    <>
      <BaseEdge id={id} path={path} markerEnd={markerEnd} style={style} />
      {label && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: "absolute",
              transform: `translate(0%, -50%) translate(${labelX}px,${labelY}px)`,
              fontSize: 10,
              color: "#f0883e",
              background: "#0d1117",
              padding: "1px 4px",
              borderRadius: 4,
              border: "1px solid #f0883e",
              pointerEvents: "none",
              opacity: style?.opacity ?? 1,
            }}
          >
            {label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

function LaneEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  style,
  markerEnd,
  data,
}: EdgeProps) {
  const offset = Number((data as { laneOffset?: number } | undefined)?.laneOffset ?? 48);
  const laneX = Math.max(sourceX, targetX) + offset;
  const path = `M ${sourceX} ${sourceY} L ${laneX} ${sourceY} L ${laneX} ${targetY} L ${targetX} ${targetY}`;
  return <BaseEdge id={id} path={path} markerEnd={markerEnd} style={style} />;
}

const nodeTypes = {
  structureNode: StructureBoxNode,
};

const edgeTypes = {
  selfLoop: SelfLoopEdge,
  laneEdge: LaneEdge,
};

function DiagramAppInner() {
  const [windows, setWindows] = useState<NotepadWindowInfo[]>([]);
  const [selectedHandle, setSelectedHandle] = useState<number | null>(null);
  const [isWatching, setIsWatching] = useState(false);
  const [status, setStatus] = useState("Idle");
  const [error, setError] = useState<string | null>(null);
  const [isOutOfDate, setIsOutOfDate] = useState(false);
  const [nodes, setNodes] = useState<Node<DiagramNodeData>[]>([]);
  const [edges, setEdges] = useState<Edge[]>([]);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [selectedInfo, setSelectedInfo] = useState<string>(
    "Click a box to see its line range."
  );

  const { fitView } = useReactFlow();
  const needsFitRef = useRef(true);
  const layoutVersionRef = useRef(0);

  const clearDiagram = useCallback(() => {
    layoutVersionRef.current += 1;
    setNodes([]);
    setEdges([]);
    setIsOutOfDate(false);
    setSelectedInfo("Click a box to see its line range.");
    needsFitRef.current = true;
  }, []);

  const reloadWindows = useCallback(async () => {
    const tauri = getTauri();
    if (!tauri?.core) {
      setError("Tauri API is not available.");
      return;
    }
    try {
      setError(null);
      const list = await tauri.core.invoke<NotepadWindowInfo[]>("list_windows");
      setWindows(list);
      if (list.length > 0) {
        setSelectedHandle((prev) =>
          prev && list.some((w) => w.handle === prev) ? prev : list[0].handle
        );
      } else {
        setSelectedHandle(null);
      }
    } catch (e) {
      setError(String(e));
    }
  }, []);

  const handleStart = useCallback(async () => {
    const tauri = getTauri();
    if (!tauri?.core) return;
    setError(null);
    clearDiagram();
    setStatus("Starting...");
    try {
      await tauri.core.invoke("start_watching", { handle: selectedHandle });
      setIsWatching(true);
    } catch (e) {
      setError(String(e));
      setIsWatching(false);
      setStatus("Error");
    }
  }, [clearDiagram, selectedHandle]);

  const handleStop = useCallback(async () => {
    const tauri = getTauri();
    if (!tauri?.core) return;
    try {
      await tauri.core.invoke("stop_watching");
    } finally {
      setIsWatching(false);
      setStatus("Stopped");
    }
  }, []);

  useEffect(() => {
    reloadWindows();
  }, [reloadWindows]);

  useEffect(() => {
    const tauri = getTauri();
    if (!tauri?.event) return;

    let unlistenMsg: (() => void) | undefined;
    let unlistenErr: (() => void) | undefined;

    (async () => {
      unlistenMsg = await tauri.event!.listen("helper-message", async (evt) => {
        let msg: HelperMessage;
        try {
          msg = JSON.parse(evt.payload) as HelperMessage;
        } catch {
          setError("Invalid JSON from helper: " + evt.payload);
          return;
        }

        if (msg.type === "status") {
          setStatus(msg.message);
          return;
        }
        if (msg.type === "error") {
          setError(msg.message);
          setIsWatching(false);
          setStatus("Stopped");
          return;
        }
        if (msg.type === "model") {
          setError(null);
          if (msg.tab_changed) {
            clearDiagram();
          }
          setIsOutOfDate(msg.model.is_out_of_date);
          setStatus(msg.title || "Notepad");

          // If syntax error and we already have a diagram, keep the last valid diagram on screen.
          if (msg.model.is_out_of_date && msg.model.nodes.length === 0) {
            return;
          }

          const myVersion = ++layoutVersionRef.current;
          try {
            const cleanTitle = (msg.title || "")
              .replace(/^\*\s*/, "")
              .replace(/\s*-\s*Notepad$/i, "")
              .trim();
            const laidOut = await layoutStructureModel(
              msg.model,
              cleanTitle || undefined
            );
            if (myVersion !== layoutVersionRef.current) return;
            setNodes(laidOut.nodes);
            setEdges(laidOut.edges);
            if (needsFitRef.current && laidOut.nodes.length > 0) {
              needsFitRef.current = false;
              requestAnimationFrame(() => {
                fitView({ padding: 0.12, duration: 200 });
              });
            }
          } catch (e) {
            setError("Layout failed: " + String(e));
          }
        }
      });

      unlistenErr = await tauri.event!.listen("helper-error", (evt) => {
        setError(String(evt.payload));
        setIsWatching(false);
        setStatus("Error");
      });
    })();

    return () => {
      unlistenMsg?.();
      unlistenErr?.();
    };
  }, [clearDiagram, fitView]);

  const onNodeClick = useCallback((_: unknown, node: Node<DiagramNodeData>) => {
    const { label, nodeType, startLine, endLine } = node.data;
    setSelectedNodeId(node.id);
    setSelectedInfo(`${nodeType} "${label}" — Lines ${startLine}–${endLine}`);
  }, []);

  const displayedEdges = edges.map((edge) => {
    if (!selectedNodeId) return edge;
    const connected =
      edge.source === selectedNodeId || edge.target === selectedNodeId;
    return {
      ...edge,
      style: {
        ...edge.style,
        opacity: connected ? 1 : 0.12,
        strokeWidth: connected ? 2.6 : 1.4,
      },
    };
  });

  return (
    <div className="app">
      <div className="toolbar">
        <select
          value={selectedHandle ?? ""}
          onChange={(e) =>
            setSelectedHandle(e.target.value ? Number(e.target.value) : null)
          }
        >
          {windows.length === 0 ? (
            <option value="">No Notepad windows found</option>
          ) : (
            windows.map((w) => (
              <option key={w.handle} value={w.handle}>
                {w.title || `HWND ${w.handle}`}
              </option>
            ))
          )}
        </select>
        <button onClick={reloadWindows}>Reload</button>
        <button
          className="primary"
          onClick={handleStart}
          disabled={isWatching || selectedHandle === null}
        >
          Start
        </button>
        <button className="danger" onClick={handleStop} disabled={!isWatching}>
          Stop
        </button>

        <div className="status">
          {isOutOfDate && <span className="badge out-of-date">Out of date</span>}
          {!isOutOfDate && isWatching && <span className="badge live">Live</span>}
          <span>{status}</span>
        </div>
      </div>

      {error && <div className="error-banner">{error}</div>}

      <div className="canvas-wrap">
        <ReactFlow
          nodes={nodes}
          edges={displayedEdges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodeClick={onNodeClick}
          onPaneClick={() => setSelectedNodeId(null)}
          minZoom={0.2}
          maxZoom={2.5}
          proOptions={{ hideAttribution: true }}
        >
          <Background color="#21262d" gap={20} />
          <Controls />
        </ReactFlow>
      </div>

      <div className="footer">
        <span>{selectedInfo}</span>
        <span>{nodes.length} boxes · {edges.length} calls</span>
      </div>
    </div>
  );
}

export function App() {
  return (
    <ReactFlowProvider>
      <DiagramAppInner />
    </ReactFlowProvider>
  );
}
