const $ = (sel, root = document) => root.querySelector(sel);
const log = $("#log");
const pause = $("#pause");
const briefEl = $("#brief");
const evidence = $("#evidence");
const graph = new AgentGraph();
$("#graph").append(graph.svg);

let threadId = null;
let postings = {};
let facts = {};
let batches = 0;

const escape = (s) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const money = (v, cur) =>
  `${cur} ${v < 1000 ? v.toFixed(2) : (Math.round(v / 1000) * 1000).toLocaleString()}`;
const percent = (text) => (String(text).match(/(\d+)%/) || [])[1];
const bars = (level) => `<span class="bars ${level}" title="${level} confidence"><i></i><i></i><i></i></span>`;

const STEP = {
  intake: ["Loading your preferences", "Load preferences"],
  assess: ["Reading the request", "Read the request"],
  clarify: ["Waiting for your answers", "Your answers"],
  plan: ["Planning the search", "Plan the search"],
  review_plan: ["Waiting for your approval", "Plan review"],
  fetch: ["Choosing which job boards to ask", "Choose searches"],
  search: ["Searching live job boards", "Search job boards"],
  collect: ["Merging and removing duplicates", "Merge and dedupe"],
  analyse_batch: ["Reading postings in parallel", "Read postings"],
  tally: ["Counting relevant postings", "Count relevant postings"],
  broaden: ["Too few postings, widening the search", "Widen the search"],
  measure: ["Measuring pay, skills and demand", "Measure the market"],
  write_brief: ["Writing the brief", "Write the brief"],
  check_brief: ["Checking every number against the facts", "Check every number"],
  finish: ["Brief ready", "Brief ready"],
};

function options() {
  return { user_id: $("#user").value.trim() || "default", review_plan: $("#review").checked };
}

// ---- Views: home (centred) -> run (graph) -> brief (document) ----------------------

function setView(view) {
  const apply = () => {
    document.body.dataset.view = view;
    (view === "brief" ? $("#mini") : $("#graph")).append(graph.svg);
  };
  if (document.startViewTransition && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    document.startViewTransition(apply);
  } else {
    apply();
  }
}

function setPhase(node, detail) {
  const [doing] = STEP[node] || [node];
  $("#phase").textContent = doing;
  $("#phase-detail").textContent = detail;
  document.querySelectorAll(".phases li").forEach((li) => {
    li.classList.toggle("on", li.dataset.phase === PHASES[node]);
  });
  $("#flow").dataset.phase = PHASES[node] || "";
}

// ---- Log -----------------------------------------------------------------------------

function addLog(node, detail, kind = "") {
  const last = log.lastElementChild;
  if (last?.classList.contains("waiting") && last.dataset.node === node) {
    last.querySelector(".detail").textContent = detail;
    last.className = "";
    return;
  }
  if (node === "analyse_batch" && last?.dataset.node === node) {
    const tagged = Number(last.dataset.tagged) + Number(detail.match(/\d+/)?.[0] || 0);
    last.dataset.tagged = tagged;
    last.querySelector(".detail").textContent = `${tagged} postings tagged in ${batches} parallel batches`;
    return;
  }
  const li = document.createElement("li");
  li.dataset.node = node;
  li.dataset.phase = PHASES[node] || "error";
  li.dataset.tagged = node === "analyse_batch" ? detail.match(/\d+/)?.[0] || 0 : 0;
  li.className = kind;
  li.innerHTML = `<span class="what">${escape(STEP[node]?.[1] || node)}</span><span class="detail">${escape(detail)}</span>`;
  log.append(li);
  log.scrollTop = log.scrollHeight;
}

// ---- Streaming -----------------------------------------------------------------------

async function call(url, body) {
  $("#go").disabled = true;
  pause.innerHTML = "";
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`The server answered ${res.status}. Check that it is running, then try again.`);
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let end;
      while ((end = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, end);
        buffer = buffer.slice(end + 1);
        if (line) handle(JSON.parse(line));
      }
    }
  } catch (err) {
    failed(err.message);
  } finally {
    $("#go").disabled = false;
  }
}

function failed(message) {
  graph.fail();
  addLog("Run stopped", message, "error");
  $("#phase").textContent = "The run stopped";
  $("#phase-detail").textContent = `${message} Your answers so far are kept; start again to retry.`;
  $("#flow").dataset.phase = "error";
}

function handle(event) {
  if (event.type === "thread") threadId = event.thread_id;
  else if (event.type === "step") step(event.node, event.detail);
  else if (event.type === "error") failed(event.message);
  else if (event.type === "interrupt") showPause(event.value);
  else if (event.type === "done") showBrief(event.brief);
}

function step(node, detail) {
  batches = node === "analyse_batch" ? batches + 1 : 0;
  graph.activate(node, batches);
  setPhase(node, detail);
  addLog(node, detail);
}

function resume(value) {
  call(`/api/runs/${threadId}/resume`, { value, ...options() });
}

// ---- Pauses --------------------------------------------------------------------------

function showPause(value) {
  const node = value.kind === "clarify" ? "clarify" : "review_plan";
  graph.wait(node);
  setPhase(node, value.kind === "clarify" ? "The request could mean more than one thing." : "Nothing has been searched yet. Change anything you like.");
  addLog(node, STEP[node][0], "waiting");
  pause.append(node === "clarify" ? clarifyForm(value.questions) : planForm(value.plan));
  pause.querySelector("button, input")?.focus({ preventScroll: true });
  pause.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function clarifyForm(questions) {
  const form = document.createElement("form");
  form.className = "pause-card";
  form.innerHTML = questions
    .map((q, i) => `<fieldset class="question">
      <legend>${escape(q.text)}</legend>
      <div class="options">${q.options
        .map((o) => `<label class="option"><input type="radio" name="q${i}" value="${escape(o)}"><span>${escape(o)}</span></label>`)
        .join("")}</div>
      <input class="other" name="other${i}" placeholder="${q.options.length ? "Or type your own" : "Your answer"}" autocomplete="off">
    </fieldset>`)
    .join("") + `<button type="submit" class="primary">Continue</button>`;
  form.addEventListener("input", (e) => {
    if (e.target.classList.contains("other") && e.target.value) {
      form.querySelectorAll(`[name="${e.target.name.replace("other", "q")}"]`).forEach((r) => (r.checked = false));
    }
  });
  form.onsubmit = (e) => {
    e.preventDefault();
    resume(questions.map((_, i) => form[`other${i}`].value.trim() || form.querySelector(`[name="q${i}"]:checked`)?.value || ""));
  };
  return form;
}

function tokenField(box, values) {
  const render = () => {
    box.innerHTML = values
      .map((v, i) => `<span class="token">${escape(v)}<button type="button" data-i="${i}" aria-label="Remove ${escape(v)}">×</button></span>`)
      .join("") + `<input placeholder="Add" aria-label="Add">`;
    const input = box.querySelector("input");
    input.onkeydown = (e) => {
      if ((e.key === "Enter" || e.key === ",") && input.value.trim()) {
        e.preventDefault();
        values.push(input.value.trim());
        render();
        box.querySelector("input").focus();
      }
    };
    box.querySelectorAll(".token button").forEach((b) => {
      b.onclick = () => {
        values.splice(Number(b.dataset.i), 1);
        render();
      };
    });
  };
  render();
  return () => {
    const typed = box.querySelector("input").value.trim();
    return typed ? [...values, typed] : values;
  };
}

function planForm(plan) {
  const form = document.createElement("form");
  form.className = "pause-card plan";
  form.innerHTML = `
    <p class="rationale">${escape(plan.rationale)}</p>
    <div class="plan-grid">
      <div class="plan-cell wide"><span>Job titles</span><div class="tokens" data-field="titles"></div></div>
      <label class="plan-cell"><span>Location</span><input name="location" placeholder="Whole country"></label>
      <label class="plan-cell"><span>Country</span><input name="country" maxlength="2"></label>
      <label class="plan-cell"><span>Posted within (days)</span><input name="max_days_old" type="number" min="7" max="90"></label>
      <label class="plan-cell"><span>Aim for (ads)</span><input name="target_postings" type="number" min="30" max="300"></label>
      <div class="plan-cell wide"><span>Leave out ads mentioning</span><div class="tokens" data-field="exclude"></div></div>
    </div>
    <button type="submit" class="primary">Search with this plan</button>`;
  const titles = tokenField($('[data-field="titles"]', form), [...plan.titles]);
  const exclude = tokenField($('[data-field="exclude"]', form), [...plan.exclude]);
  form.location.value = plan.location;
  form.country.value = plan.country;
  form.max_days_old.value = plan.max_days_old;
  form.target_postings.value = plan.target_postings;
  form.onsubmit = (e) => {
    e.preventDefault();
    resume({
      action: "edit",
      plan: {
        titles: titles(),
        location: form.location.value.trim(),
        country: form.country.value.trim().toLowerCase(),
        max_days_old: Number(form.max_days_old.value),
        target_postings: Number(form.target_postings.value),
        exclude: exclude(),
      },
    });
  };
  return form;
}

// ---- The brief -----------------------------------------------------------------------

const fact = (label) => Object.values(facts).find((f) => f.label === label);
const OUTLOOKS = ["Favourable", "Competitive", "Hard to fill"];

function tile(f, value, label, tone) {
  const inner = `<span class="value">${escape(value)}</span><span class="label">${escape(label)}</span>`;
  return f
    ? `<button type="button" class="tile ${tone}" data-facts="${f.id}">${inner}</button>`
    : `<div class="tile ${tone} empty">${inner}</div>`;
}

function header(b) {
  const n = b.run_notes;
  const when = new Date(b.generated_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const rating = b.outlook.rating.replace(/ /g, "-").toLowerCase();
  return `<header class="cover">
    <div class="cover-top">
      <span class="kicker">Talent market brief</span>
      <span class="downloads"><a href="/api/runs/${threadId}/brief.md">Markdown</a><a href="/api/runs/${threadId}/brief.json">JSON</a></span>
    </div>
    <h2>${escape(b.role)}</h2>
    <p class="place">${escape(b.location)}</p>
    <div class="cover-foot">
      <span class="verdict ${rating}">${escape(b.outlook.rating)}</span>
      <span class="byline">${when} · ${escape(n.sources.join(" + ") || "no source")}${n.market_total ? ` · ${n.market_total.toLocaleString()} live ads on Adzuna` : ""}</span>
    </div>
  </header>`;
}

function tiles(b) {
  const recency = fact("Recency");
  const disclosure = fact("Pay disclosure");
  const band = b.recommendations.salary_band;
  return `<div class="tiles">
    ${tile(facts.F1, facts.F1.postings, "relevant postings", "cyan")}
    ${tile(recency, recency ? `${percent(recency.value)}%` : "–", "posted in the last week", "green")}
    ${tile(disclosure, disclosure ? `${percent(disclosure.value)}%` : "–", "state a salary", "amber")}
    ${tile(band && fact("Salary"), band ? money(band.median, band.currency) : "Not enough data", band ? `median pay per ${band.period}` : "too few ads state pay", "violet")}
  </div>`;
}

function outlook(o) {
  const at = OUTLOOKS.indexOf(o.rating);
  const signals = o.signals.map((s) => {
    const pts = Number((s.match(/\(\+(\d)\)$/) || [])[1] || 0);
    return `<li class="${pts ? "scored" : ""}"><b>+${pts}</b>${escape(s.replace(/\s*\(\+\d\)$/, ""))}</li>`;
  });
  return `<section class="block">
    <h3>Hiring outlook</h3>
    <div class="scale">${OUTLOOKS.map((r, i) => `<div class="seg s${i}${i === at ? " on" : ""}"><span>${r}</span></div>`).join("")}</div>
    <p class="reason">${escape(o.reason)}</p>
    <ul class="score">${signals.join("")}</ul>
  </section>`;
}

function skills(b) {
  const n = facts.F1.postings || 1;
  const lead = new Set(b.recommendations.lead_skills.map((s) => s.toLowerCase()));
  const rows = Object.values(facts).filter((f) => f.label.startsWith("Skill: "));
  if (!rows.length) return "";
  const max = Math.max(...rows.map((f) => f.postings));
  return `<section class="block">
    <h3>Skills employers ask for</h3>
    <ul class="skills">${rows
      .map((f, i) => {
        const name = f.label.slice(7);
        return `<li><button type="button" data-facts="${f.id}" class="${lead.has(name.toLowerCase()) ? "lead" : ""}">
          <span class="name">${escape(name)}</span>
          <span class="bar"><i style="--w:${(100 * f.postings) / max}%;--d:${i * 60}ms"></i></span>
          <span class="pct">${Math.round((100 * f.postings) / n)}%</span></button></li>`;
      })
      .join("")}</ul>
    <p class="key"><i class="lead"></i> Lead the job ad with these <i></i> Also requested</p>
  </section>`;
}

function insights(b) {
  const marked = (text) => escape(text).replace(/\d[\d,]*(?:\.\d+)?%?/g, (m) => `<mark>${m}</mark>`);
  return `<section class="block">
    <h3>What the postings show</h3>
    <ul class="insights">${b.insights
      .map((i) => `<li><button type="button" class="insight ${i.confidence}" data-facts="${i.evidence.join(",")}">
        <span class="conf">${bars(i.confidence)} ${i.confidence}</span>
        <span class="text">${marked(i.text)}</span>
        <span class="meta">${i.postings} postings behind this</span></button></li>`)
      .join("")}</ul>
  </section>`;
}

function recommendation(r) {
  const band = r.salary_band;
  let pay = `<p class="na">Too few postings state pay to recommend a band.</p>`;
  if (band) {
    const spread = Math.max(band.high - band.low, band.median * 0.1);
    const lo = band.low - spread * 0.7;
    const hi = band.high + spread * 0.7;
    const at = (v) => `${(100 * (v - lo)) / (hi - lo)}%`;
    pay = `<p class="amount">${money(band.low, band.currency)} – ${money(band.high, band.currency)} <small>per ${band.period}</small></p>
      <div class="band" aria-hidden="true"><span class="range" style="left:${at(band.low)};right:calc(100% - ${at(band.high)})"></span>
        <span class="median" style="left:${at(band.median)}"></span></div>
      <p class="band-note">Middle 50% of ${band.postings_with_pay} postings that state pay · median ${money(band.median, band.currency)}</p>`;
  }
  return `<section class="recommend">
    <h3>Recommended job ad</h3>
    <div class="rec-grid">
      <div><span class="rec-label">Title</span><p class="rec-title">${escape(r.job_title)}</p></div>
      <div><span class="rec-label">Salary band</span>${pay}</div>
      <div class="wide"><span class="rec-label">Lead with</span>
        <div class="lead-skills">${r.lead_skills.map((s) => `<span>${escape(s)}</span>`).join("")}</div></div>
    </div>
  </section>`;
}

function runNotes(n) {
  const asked = n.questions.map((q) => `<li><b>Asked:</b> ${escape(q.question)} <b>Answer:</b> ${escape(q.answer)}</li>`);
  return `<details class="notes">
    <summary>How this brief was made</summary>
    <ul>
      ${asked.join("") || "<li>No clarifying questions were needed.</li>"}
      <li>${n.postings_fetched} ads fetched, ${n.postings_unique} unique, ${n.postings_analysed} read, ${n.postings_relevant} relevant, ${n.retries} broadened searches.</li>
      ${n.searches.map((s) => `<li>${escape(s)}</li>`).join("")}
      ${n.assumptions.map((a) => `<li>${escape(a)}</li>`).join("")}
      <li>Model: ${escape(n.model)}</li>
    </ul></details>`;
}

async function showBrief(b) {
  graph.finish();
  const res = await fetch(`/api/runs/${threadId}/postings`);
  postings = res.ok ? await res.json() : {};
  facts = Object.fromEntries(b.facts.map((f) => [f.id, f]));
  briefEl.innerHTML = `
    ${header(b)}
    <div class="body">
      <p class="summary">${escape(b.summary)}</p>
      ${tiles(b)}
      ${outlook(b.outlook)}
      ${skills(b)}
      ${insights(b)}
      ${recommendation(b.recommendations)}
      ${runNotes(b.run_notes)}
    </div>`;
  briefEl.hidden = false;
  evidence.hidden = false;
  evidence.innerHTML = `<div class="evidence-empty"><b>Every number is clickable.</b>
    Pick a tile, a skill or a finding to see the job ads it was counted from.</div>`;
  setView("brief");
  window.scrollTo({ top: 0 });
}

// ---- Evidence ------------------------------------------------------------------------

function showEvidence(ids, source) {
  briefEl.querySelectorAll(".picked").forEach((n) => n.classList.remove("picked"));
  source.classList.add("picked");
  evidence.innerHTML = ids
    .map((id) => facts[id])
    .filter(Boolean)
    .map((f) => {
      const ads = f.posting_ids.map((id) => postings[id]).filter(Boolean);
      const hidden = Math.max(ads.length - 8, 0);
      return `<div class="fact ${f.confidence}">
        <p class="fact-label">${escape(f.label.replace("Skill: ", "Skill · "))}</p>
        <p class="fact-value">${escape(f.value)}</p>
        <p class="fact-meta">${bars(f.confidence)} ${f.confidence} confidence · ${f.postings} postings</p>
        <ul class="ads">${ads
          .map((p, i) => `<li${i >= 8 ? " hidden" : ""}><a href="${escape(p.url)}" target="_blank" rel="noopener">${escape(p.title)}</a>
            <span>${escape(p.company || "Employer not named")} · ${escape(p.location)}</span>
            <span class="src ${p.source === "Adzuna" ? "az" : "gj"}">${escape(p.source)}</span></li>`)
          .join("")}</ul>
        ${hidden ? `<button type="button" class="show-all">Show all ${ads.length} postings</button>` : ""}
      </div>`;
    })
    .join("");
  evidence.querySelectorAll(".show-all").forEach((button) => {
    button.onclick = () => {
      button.previousElementSibling.querySelectorAll("li[hidden]").forEach((li) => (li.hidden = false));
      button.remove();
    };
  });
  if (matchMedia("(max-width: 1180px)").matches) evidence.scrollIntoView({ behavior: "smooth" });
}

briefEl.addEventListener("click", (e) => {
  const target = e.target.closest("[data-facts]");
  if (target && !e.target.closest("a")) showEvidence(target.dataset.facts.split(","), target);
});

// ---- Start ---------------------------------------------------------------------------

$("#start").onsubmit = (e) => {
  e.preventDefault();
  log.innerHTML = "";
  briefEl.hidden = true;
  evidence.hidden = true;
  batches = 0;
  graph.reset();
  setView("run");
  setPhase("intake", "Starting the run");
  call("/api/runs", { request: $("#request").value.trim(), ...options() });
};

document.querySelectorAll("#start .chip").forEach((chip) => {
  chip.onclick = () => {
    $("#request").value = chip.textContent;
    $("#request").focus();
  };
});
