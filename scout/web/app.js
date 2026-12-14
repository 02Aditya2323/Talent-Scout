const $ = (sel, root = document) => root.querySelector(sel);
const steps = $("#steps");
const pause = $("#pause");
const briefEl = $("#brief");
const margin = $("#margin");

let threadId = null;
let postings = {};
let facts = {};

const escape = (s) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const money = (v, cur) =>
  `${cur} ${v < 1000 ? v.toFixed(2) : (Math.round(v / 1000) * 1000).toLocaleString()}`;
const percent = (text) => (String(text).match(/(\d+)%/) || [])[1];
const signal = (level) => `<span class="signal ${level}" title="${level} confidence"><i></i><i></i><i></i></span>`;

const NODE_NAMES = {
  intake: "Load preferences",
  assess: "Read the request",
  clarify: "Your answers",
  plan: "Plan the search",
  review_plan: "Plan review",
  fetch: "Choose searches",
  search: "Search job boards",
  collect: "Merge and dedupe",
  analyse_batch: "Read postings",
  tally: "Count relevant postings",
  broaden: "Widen the search",
  measure: "Measure the market",
  write_brief: "Write the brief",
  check_brief: "Check every number",
  finish: "Brief ready",
};

function options() {
  return { user_id: $("#user").value.trim() || "default", review_plan: $("#review").checked };
}

// ---- Timeline ----------------------------------------------------------------------

function addStep(node, detail, kind = "") {
  const last = steps.lastElementChild;
  // The step a pause was waiting on reports in when the run resumes: update that row.
  if (last?.classList.contains("waiting") && last.dataset.node === node) {
    last.querySelector(".detail").textContent = detail;
    last.className = "done";
    return;
  }
  last?.classList.remove("running");
  if (last && !last.classList.contains("error")) last.classList.add("done");

  // Parallel batches arrive as separate steps; show them as one row with a count.
  if (node === "analyse_batch" && last?.dataset.node === node) {
    const count = Number(last.dataset.count) + 1;
    last.dataset.count = count;
    last.dataset.tagged = Number(last.dataset.tagged) + Number(detail.match(/\d+/)?.[0] || 0);
    last.querySelector(".detail").textContent = `${last.dataset.tagged} postings tagged`;
    last.querySelector(".count").textContent = ` · ${count} batches in parallel`;
    last.classList.remove("done");
    last.classList.add("running");
    return;
  }
  const li = document.createElement("li");
  li.dataset.node = node;
  li.dataset.count = 1;
  li.dataset.tagged = node === "analyse_batch" ? detail.match(/\d+/)?.[0] || 0 : 0;
  li.className = kind || "running";
  li.innerHTML = `<div><span class="node">${escape(NODE_NAMES[node] || node)}<span class="count"></span></span>
    <span class="detail">${escape(detail)}</span></div>`;
  steps.append(li);
}

function settle() {
  const last = steps.lastElementChild;
  if (last?.classList.contains("running")) last.classList.replace("running", "done");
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
    if (!res.ok) throw new Error(`The server answered ${res.status}. Check that it is running and try again.`);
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
    addStep("error", err.message, "error");
  } finally {
    settle();
    $("#go").disabled = false;
  }
}

function handle(event) {
  if (event.type === "thread") threadId = event.thread_id;
  else if (event.type === "step") addStep(event.node, event.detail);
  else if (event.type === "error") addStep("Run stopped", event.message, "error");
  else if (event.type === "interrupt") showPause(event.value);
  else if (event.type === "done") showBrief(event.brief);
}

function resume(value) {
  call(`/api/runs/${threadId}/resume`, { value, ...options() });
}

// ---- Pauses --------------------------------------------------------------------------

function showPause(value) {
  settle();
  const clarify = value.kind === "clarify";
  addStep(clarify ? "clarify" : "review_plan", clarify ? "Waiting for your answers" : "Waiting for your approval", "waiting");
  pause.append(clarify ? clarifyForm(value.questions) : planForm(value.plan));
  pause.querySelector("input, button")?.focus();
}

function clarifyForm(questions) {
  const form = $("#clarify-tpl").content.firstElementChild.cloneNode(true);
  if (questions.length > 1) $("h3", form).textContent = "A few questions before I search";
  questions.forEach((q, i) => {
    const block = document.createElement("div");
    block.className = "question";
    block.innerHTML = `<p id="q${i}-label">${escape(q.text)}</p>
      <div class="examples">${q.options.map((o) => `<button type="button" class="chip">${escape(o)}</button>`).join("")}</div>
      <input id="q${i}" aria-labelledby="q${i}-label" placeholder="${q.options.length ? "Or type your own answer" : "Your answer"}">`;
    block.querySelectorAll(".chip").forEach((chip) => {
      chip.onclick = () => {
        block.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", c === chip));
        $(`#q${i}`, block).value = chip.textContent;
      };
    });
    $(".questions", form).append(block);
  });
  form.onsubmit = (e) => {
    e.preventDefault();
    resume(questions.map((_, i) => $(`#q${i}`, form).value));
  };
  return form;
}

function tokenField(box, values) {
  const render = () => {
    box.innerHTML = values
      .map((v, i) => `<span class="token">${escape(v)}<button type="button" data-i="${i}" aria-label="Remove ${escape(v)}">×</button></span>`)
      .join("");
    const input = document.createElement("input");
    input.placeholder = "Add…";
    input.onkeydown = (e) => {
      if ((e.key === "Enter" || e.key === ",") && input.value.trim()) {
        e.preventDefault();
        values.push(input.value.trim());
        render();
        box.querySelector("input").focus();
      }
    };
    box.append(input);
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
  const form = $("#plan-tpl").content.firstElementChild.cloneNode(true);
  $(".rationale", form).textContent = plan.rationale;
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
const trace = (f, text) =>
  f ? `<button type="button" class="trace" data-facts="${f.id}">${escape(text)}</button>` : escape(text);

function figures(b) {
  const demand = facts.F1;
  const recency = fact("Recency");
  const disclosure = fact("Pay disclosure");
  const band = b.recommendations.salary_band;
  const salary = fact("Salary");
  const pay = band
    ? trace(salary, money(band.median, band.currency))
    : "Too few ads state pay";
  const cell = (value, label, extra = "") =>
    `<div class="figure"><span class="value ${extra}">${value}</span><span class="label">${label}</span></div>`;
  return `<div class="figures">
    ${cell(trace(demand, demand.postings), "relevant postings")}
    ${cell(recency ? trace(recency, `${percent(recency.value)}%`) : "–", "posted this week")}
    ${cell(disclosure ? trace(disclosure, `${percent(disclosure.value)}%`) : "–", "state a salary")}
    ${cell(pay, band ? `median pay per ${band.period}` : "median pay", band ? "long" : "quiet")}
  </div>`;
}

function outlook(o) {
  const ratings = ["Favourable", "Competitive", "Hard to fill"];
  const at = ratings.indexOf(o.rating);
  const rows = o.signals.map((s) => {
    const pts = Number((s.match(/\(\+(\d)\)$/) || [])[1] || 0);
    return `<li><span class="pts ${pts ? "scored" : ""}">+${pts}</span><span>${escape(s.replace(/\s*\(\+\d\)$/, ""))}</span></li>`;
  });
  return `<section class="outlook">
    <h3>Hiring outlook</h3>
    <div class="scale" aria-hidden="true">${ratings.map((_, i) => `<span class="${i === at ? "on" : ""}"></span>`).join("")}</div>
    <div class="scale-labels">${ratings.map((r, i) => `<span class="${i === at ? "on" : ""}">${r}</span>`).join("")}</div>
    <p class="reason">${escape(o.reason)}</p>
    <ul class="signals">${rows.join("")}</ul>
  </section>`;
}

function skills(b) {
  const n = facts.F1.postings || 1;
  const lead = new Set(b.recommendations.lead_skills.map((s) => s.toLowerCase()));
  const rows = Object.values(facts).filter((f) => f.label.startsWith("Skill: "));
  if (!rows.length) return "";
  const max = Math.max(...rows.map((f) => f.postings));
  return `<section>
    <h3>Skills employers ask for, share of postings</h3>
    <ul class="skills">${rows
      .map((f) => {
        const name = f.label.slice(7);
        return `<li class="${lead.has(name.toLowerCase()) ? "lead" : ""}" data-facts="${f.id}">
          <button type="button" class="name" data-facts="${f.id}">${escape(name)}</button>
          <span class="bar"><i style="width:${(100 * f.postings) / max}%"></i></span>
          <span class="pct">${Math.round((100 * f.postings) / n)}%</span></li>`;
      })
      .join("")}</ul>
    <p class="legend"><i></i> Recommended to lead the job ad</p>
  </section>`;
}

function insights(b) {
  const marked = (text) => escape(text).replace(/\d[\d,]*(?:\.\d+)?%?/g, (m) => `<mark>${m}</mark>`);
  return `<section>
    <h3>What the postings show</h3>
    <ul class="insights">${b.insights
      .map((i) => `<li class="insight" tabindex="0" data-facts="${i.evidence.join(",")}">
        ${signal(i.confidence)}
        <div><p>${marked(i.text)}</p>
        <p class="meta">${i.confidence} confidence, from ${i.postings} postings</p></div></li>`)
      .join("")}</ul>
    <div class="signal-key">
      <span>${signal("High")} 30+ postings</span>
      <span>${signal("Medium")} 10 to 29</span>
      <span>${signal("Low")} under 10, directional</span>
    </div>
  </section>`;
}

function recommendation(r) {
  const band = r.salary_band;
  let pay = `<span class="muted">Too few postings state pay to recommend a band. Ask the client for their current range.</span>`;
  if (band) {
    const spread = Math.max(band.high - band.low, band.median * 0.1);
    const lo = band.low - spread * 0.6;
    const hi = band.high + spread * 0.6;
    const at = (v) => `${(100 * (v - lo)) / (hi - lo)}%`;
    pay = `<strong>${money(band.low, band.currency)} to ${money(band.high, band.currency)}</strong> per ${band.period}
      <div class="band" aria-hidden="true"><span class="track"></span>
        <span class="range" style="left:${at(band.low)};width:calc(${at(band.high)} - ${at(band.low)})"></span>
        <span class="median" style="left:${at(band.median)}"></span></div>
      <div class="band-labels"><span>Middle 50% of ${band.postings_with_pay} postings that state pay</span>
        <span>median ${money(band.median, band.currency)}</span></div>`;
  }
  return `<section class="recommend">
    <h3>Recommendation for the job ad</h3>
    <div class="rec-row"><span>Title</span><span class="rec-title">${escape(r.job_title)}</span></div>
    <div class="rec-row"><span>Salary band</span><div>${pay}</div></div>
    <div class="rec-row"><span>Lead with</span><div class="lead-skills">${r.lead_skills.map((s) => `<span>${escape(s)}</span>`).join("")}</div></div>
  </section>`;
}

function runNotes(n) {
  const asked = n.questions.map((q) => `<li><b>Asked</b> ${escape(q.question)} <b>Answer</b> ${escape(q.answer)}</li>`);
  return `<section><details class="notes">
    <summary>Run notes: ${n.questions.length ? `${n.questions.length} questions asked, ` : ""}${n.postings_fetched} ads fetched, ${n.retries} retries</summary>
    <ul>
      ${asked.join("") || "<li>No clarifying questions were needed.</li>"}
      <li>Fetched ${n.postings_fetched}, ${n.postings_unique} unique, ${n.postings_analysed} read, ${n.postings_relevant} relevant.</li>
      ${n.searches.map((s) => `<li>${escape(s)}</li>`).join("")}
      ${n.assumptions.map((a) => `<li>${escape(a)}</li>`).join("")}
      <li>Model: ${escape(n.model)}</li>
    </ul></details></section>`;
}

async function showBrief(b) {
  const res = await fetch(`/api/runs/${threadId}/postings`);
  postings = res.ok ? await res.json() : {};
  facts = Object.fromEntries(b.facts.map((f) => [f.id, f]));
  const n = b.run_notes;
  const when = new Date(b.generated_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const sources = n.sources.join(" and ") || "no source";

  $("#empty").hidden = true;
  briefEl.hidden = false;
  briefEl.innerHTML = `
    <section class="title-block">
      <h2>${escape(b.role)}<br><span class="where">${escape(b.location)}</span></h2>
      <p class="byline">${when}, from ${sources}${n.market_total ? `, ${n.market_total.toLocaleString()} live ads on Adzuna` : ""}
        <a href="/api/runs/${threadId}/brief.md">Download Markdown</a><a href="/api/runs/${threadId}/brief.json">JSON</a></p>
      <p class="summary">${escape(b.summary)}</p>
    </section>
    <section>${figures(b)}</section>
    ${outlook(b.outlook)}
    ${skills(b)}
    ${insights(b)}
    ${recommendation(b.recommendations)}
    ${runNotes(n)}`;
  margin.innerHTML = `<p class="hint">Click a highlighted number, a skill or a finding to see the job ads behind it.</p>`;
  briefEl.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ---- Evidence margin -----------------------------------------------------------------

function showEvidence(ids, source) {
  briefEl.querySelectorAll("[aria-pressed='true'], [aria-current='true']").forEach((el) => {
    el.removeAttribute("aria-pressed");
    el.removeAttribute("aria-current");
  });
  const owner = source.closest(".insight, .skills li") || source;
  owner.setAttribute(owner.classList.contains("trace") ? "aria-pressed" : "aria-current", "true");

  margin.innerHTML = ids
    .map((id) => facts[id])
    .filter(Boolean)
    .map((f) => {
      const ads = f.posting_ids.slice(0, 8).map((id) => postings[id]).filter(Boolean);
      const more = f.postings - ads.length;
      return `<div class="fact">
        <h4>${escape(f.label.replace("Skill: ", ""))}</h4>
        <p class="value">${escape(f.value)}</p>
        <p class="meta">${signal(f.confidence)} ${f.confidence} confidence, ${f.postings} postings</p>
        <ul class="ads">${ads
          .map((p) => `<li><a href="${escape(p.url)}" target="_blank" rel="noopener">${escape(p.title)}</a>
            <span class="where">${escape(p.company || "Employer not named")}, ${escape(p.location)} <span class="src">via ${escape(p.source)}</span></span></li>`)
          .join("")}${more > 0 ? `<li class="muted">and ${more} more postings</li>` : ""}</ul>
      </div>`;
    })
    .join("");
}

briefEl.addEventListener("click", (e) => {
  const target = e.target.closest("[data-facts]");
  if (target && !e.target.closest("a")) showEvidence(target.dataset.facts.split(","), target);
});
briefEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches(".insight")) showEvidence(e.target.dataset.facts.split(","), e.target);
});

// ---- Start ---------------------------------------------------------------------------

$("#start").onsubmit = (e) => {
  e.preventDefault();
  steps.innerHTML = "";
  margin.innerHTML = "";
  briefEl.hidden = true;
  $("#empty").hidden = false;
  call("/api/runs", { request: $("#request").value.trim(), ...options() });
};

document.querySelectorAll("#start .chip").forEach((chip) => {
  chip.onclick = () => {
    $("#request").value = chip.textContent;
    $("#request").focus();
  };
});
