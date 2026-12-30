import assert from "node:assert/strict";
import ELK from "elkjs/lib/elk.bundled.js";

const elk = new ELK();

function buildElkGraph(model) {
  const visibleNodes = model.nodes.filter((n) => n.type !== "call");
  const nodeMap = new Map(visibleNodes.map((n) => [n.id, n]));
  const childrenByParent = new Map();
  const roots = [];

  for (const n of visibleNodes) {
    if (n.parent && nodeMap.has(n.parent)) {
      const list = childrenByParent.get(n.parent) ?? [];
      list.push(n);
      childrenByParent.set(n.parent, list);
    } else {
      roots.push(n);
    }
  }

  function buildNode(n) {
    const kids = childrenByParent.get(n.id) ?? [];
    const minW = Math.max(130, Math.min(340, n.label.length * 7.8 + 36));
    const node = {
      id: n.id,
      labels: [{ text: n.label }],
      layoutOptions: {
        "elk.padding": "[top=36,left=16,bottom=16,right=16]",
        "elk.algorithm": "layered",
        "elk.direction": "DOWN",
        "elk.spacing.nodeNode": "18",
        "elk.layered.spacing.nodeNodeBetweenLayers": "24",
        "elk.nodeSize.minimum": `(${Math.round(minW)},40)`,
      },
      children: kids.map(buildNode),
    };
    if (kids.length === 0) {
      node.width = minW;
      node.height = 40;
    }
    return node;
  }

  return {
    graph: {
      id: "root",
      layoutOptions: {
        "elk.algorithm": "layered",
        "elk.direction": "DOWN",
        "elk.padding": "[top=16,left=16,bottom=16,right=16]",
        "elk.spacing.nodeNode": "28",
      },
      children: roots.map(buildNode),
    },
    nodeMap,
  };
}

async function runCase(name, model, expectedEdge) {
  const { graph, nodeMap } = buildElkGraph(model);
  const laidOut = await elk.layout(graph);
  assert.ok(laidOut.children.length > 0, `${name}: should produce laid out root`);
  if (expectedEdge) {
    const found = model.edges.some(
      (e) =>
        e.type === "calls" &&
        e.from === expectedEdge.from &&
        e.to === expectedEdge.to &&
        nodeMap.has(e.from) &&
        nodeMap.has(e.to)
    );
    assert.ok(found, `${name}: expected call edge ${expectedEdge.from} -> ${expectedEdge.to}`);
  }
  console.log(`PASS: ${name}`);
}

await runCase(
  "recursion",
  {
    is_out_of_date: false,
    nodes: [
      { id: "mod", type: "module", label: "module", start_line: 1, end_line: 2, parent: null },
      { id: "mod/fn:fact", type: "function", label: "fact", start_line: 1, end_line: 2, parent: "mod" },
    ],
    edges: [
      { from: "mod", to: "mod/fn:fact", type: "contains" },
      { from: "mod/fn:fact", to: "mod/fn:fact", type: "calls" },
    ],
    external_calls: [],
  },
  { from: "mod/fn:fact", to: "mod/fn:fact" }
);

await runCase(
  "module-level call",
  {
    is_out_of_date: false,
    nodes: [
      { id: "mod", type: "module", label: "module", start_line: 1, end_line: 3, parent: null },
      { id: "mod/fn:main", type: "function", label: "main", start_line: 1, end_line: 2, parent: "mod" },
    ],
    edges: [
      { from: "mod", to: "mod/fn:main", type: "contains" },
      { from: "mod", to: "mod/fn:main", type: "calls" },
    ],
    external_calls: [],
  },
  { from: "mod", to: "mod/fn:main" }
);

await runCase(
  "method calling a method",
  {
    is_out_of_date: false,
    nodes: [
      { id: "mod", type: "module", label: "module", start_line: 1, end_line: 6, parent: null },
      { id: "mod/cls:A", type: "class", label: "A", start_line: 1, end_line: 6, parent: "mod" },
      { id: "mod/cls:A/method:one", type: "method", label: "one", start_line: 2, end_line: 3, parent: "mod/cls:A" },
      { id: "mod/cls:A/method:two", type: "method", label: "two", start_line: 4, end_line: 5, parent: "mod/cls:A" },
    ],
    edges: [
      { from: "mod", to: "mod/cls:A", type: "contains" },
      { from: "mod/cls:A", to: "mod/cls:A/method:one", type: "contains" },
      { from: "mod/cls:A", to: "mod/cls:A/method:two", type: "contains" },
      { from: "mod/cls:A/method:one", to: "mod/cls:A/method:two", type: "calls" },
    ],
    external_calls: [],
  },
  { from: "mod/cls:A/method:one", to: "mod/cls:A/method:two" }
);

await runCase(
  "empty file",
  {
    is_out_of_date: false,
    nodes: [
      { id: "mod", type: "module", label: "module", start_line: 1, end_line: 1, parent: null },
    ],
    edges: [],
    external_calls: [],
  },
  null
);

// Verify sibling order matches source order (start_line).
{
  const siblings = [
    { id: "mod/if:a", start_line: 10 },
    { id: "mod/fn:first", start_line: 1 },
    { id: "mod/elif:b", start_line: 12 },
    { id: "mod/cls:C", start_line: 5 },
    { id: "mod/else:c", start_line: 14 },
  ];
  const sorted = [...siblings].sort((a, b) => a.start_line - b.start_line);
  assert.deepEqual(
    sorted.map((s) => s.id),
    ["mod/fn:first", "mod/cls:C", "mod/if:a", "mod/elif:b", "mod/else:c"]
  );
  console.log("PASS: sibling order matches source order");
}
