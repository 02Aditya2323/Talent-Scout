// The agent's LangGraph, drawn as SVG and lit up as the run streams through it.
// Positions mirror scout/graph.py: first row understands and gathers, second row writes.

const PHASES = {
  intake: "understand", assess: "understand", clarify: "understand",
  plan: "plan", review_plan: "plan",
  fetch: "search", search: "search", collect: "search", broaden: "search",
  analyse_batch: "read", tally: "read",
  measure: "measure",
  write_brief: "write", check_brief: "write", finish: "write",
};

const NODES = {
  intake: [70, 120, "Intake"],
  assess: [190, 120, "Assess"],
  clarify: [190, 34, "Ask you", "pause"],
  plan: [310, 120, "Plan"],
  review_plan: [430, 120, "Review plan", "pause"],
  fetch: [550, 120, "Choose tools"],
  search: [670, 120, "Search APIs"],
  collect: [790, 120, "Dedupe"],
  analyse_batch: [910, 120, "Read batch"],
  tally: [1030, 120, "Tally"],
  broaden: [790, 216, "Broaden"],
  measure: [1030, 318, "Measure"],
  write_brief: [850, 318, "Write"],
  check_brief: [670, 318, "Fact-check"],
  finish: [490, 318, "Brief"],
};

const W = 100;
const H = 38;

// [from, to, decision?, custom path]
const EDGES = [
  ["intake", "assess"],
  ["assess", "clarify", true, "M180 101 L180 53"],
  ["clarify", "assess", false, "M200 53 L200 101"],
  ["assess", "plan", true],
  ["plan", "review_plan"],
  ["review_plan", "fetch"],
  ["fetch", "search"],
  ["search", "collect"],
  ["collect", "analyse_batch", true],
  ["collect", "tally", true, "M790 101 C 790 62, 1030 62, 1030 101"],
  ["analyse_batch", "tally"],
  ["tally", "broaden", true, "M1030 139 C 1030 200, 900 216, 840 216"],
  ["broaden", "fetch", false, "M740 216 C 600 216, 550 190, 550 139"],
  ["tally", "measure", true, "M1062 139 C 1080 200, 1080 260, 1062 299"],
  ["measure", "write_brief"],
  ["write_brief", "check_brief"],
  ["check_brief", "write_brief", true, "M670 337 C 670 392, 850 392, 850 337"],
  ["check_brief", "finish", true],
];

const SVG = "http://www.w3.org/2000/svg";
const el = (tag, attrs = {}, parent) => {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  parent?.append(node);
  return node;
};

function straight(a, b) {
  const [ax, ay] = NODES[a];
  const [bx, by] = NODES[b];
  if (ay === by) {
    const dir = bx > ax ? 1 : -1;
    return `M${ax + (dir * W) / 2} ${ay} L${bx - (dir * W) / 2} ${by}`;
  }
  return `M${ax} ${ay + H / 2} L${bx} ${by - H / 2}`;
}

class AgentGraph {
  constructor() {
    this.svg = el("svg", { viewBox: "0 0 1100 400", class: "agent-graph", role: "img",
      "aria-label": "The agent's graph: intake, assess, plan, search, read, measure, write" });
    const defs = el("defs", {}, this.svg);
    const marker = el("marker", { id: "arrow", viewBox: "0 0 10 10", refX: 8, refY: 5,
      markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" }, defs);
    el("path", { d: "M0 0 L10 5 L0 10 z", fill: "context-stroke" }, marker);

    this.edges = {};
    const edgeLayer = el("g", { class: "edges" }, this.svg);
    for (const [from, to, decision, d] of EDGES) {
      const path = el("path", { d: d || straight(from, to), class: `edge${decision ? " decision" : ""}`,
        "marker-end": "url(#arrow)", "data-phase": PHASES[to] }, edgeLayer);
      this.edges[`${from}>${to}`] = path;
    }

    this.nodes = {};
    const nodeLayer = el("g", { class: "nodes" }, this.svg);
    for (const [id, [x, y, label, kind]] of Object.entries(NODES)) {
      const g = el("g", { class: `node ${kind || ""}`, "data-phase": PHASES[id], transform: `translate(${x - W / 2} ${y - H / 2})` }, nodeLayer);
      if (id === "analyse_batch") {
        el("rect", { class: "stack", x: 10, y: -10, width: W, height: H, rx: 11 }, g);
        el("rect", { class: "stack", x: 5, y: -5, width: W, height: H, rx: 11 }, g);
      }
      el("rect", { class: "ring", x: -5, y: -5, width: W + 10, height: H + 10, rx: 15 }, g);
      el("rect", { class: "box", width: W, height: H, rx: 11 }, g);
      const text = el("text", { x: W / 2, y: H / 2 + 5, "text-anchor": "middle" }, g);
      text.textContent = label;
      if (id === "analyse_batch") {
        this.badge = el("text", { class: "badge", x: W + 4, y: -12, "text-anchor": "middle" }, g);
      }
      this.nodes[id] = g;
    }
    this.reset();
  }

  reset() {
    this.current = null;
    this.svg.dataset.state = "idle";
    Object.values(this.nodes).forEach((n) => n.classList.remove("active", "done", "waiting", "multi"));
    Object.values(this.edges).forEach((e) => e.classList.remove("flow", "taken"));
    this.badge.textContent = "";
  }

  activate(id, batches = 0) {
    if (!this.nodes[id]) return;
    this.svg.dataset.state = "running";
    if (this.current && this.current !== id) {
      this.nodes[this.current].classList.replace("active", "done");
      this.nodes[this.current].classList.remove("waiting");
      Object.values(this.edges).forEach((e) => e.classList.remove("flow"));
      const edge = this.edges[`${this.current}>${id}`];
      edge?.classList.add("flow", "taken");
    }
    const node = this.nodes[id];
    node.classList.remove("done", "waiting");
    node.classList.add("active");
    if (id === "analyse_batch" && batches > 1) {
      node.classList.add("multi");
      this.badge.textContent = `×${batches}`;
    }
    this.current = id;
  }

  wait(id) {
    this.activate(id);
    this.nodes[id].classList.add("waiting");
  }

  finish() {
    if (this.current) this.nodes[this.current].classList.replace("active", "done");
    Object.values(this.edges).forEach((e) => e.classList.remove("flow"));
    this.svg.dataset.state = "done";
    this.current = null;
  }

  fail() {
    if (this.current) this.nodes[this.current].classList.add("failed");
    Object.values(this.edges).forEach((e) => e.classList.remove("flow"));
  }
}

window.AgentGraph = AgentGraph;
window.PHASES = PHASES;
