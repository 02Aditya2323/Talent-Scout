const $ = (sel, root = document) => root.querySelector(sel);
const steps = $("#steps");
const pause = $("#pause");
const briefPanel = $("#brief");
let threadId = null;

const escape = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const money = (v, cur) => `${cur} ${v < 1000 ? v.toFixed(2) : (Math.round(v / 1000) * 1000).toLocaleString()}`;

function options() {
  return { user_id: $("#user").value.trim() || "default", review_plan: $("#review").checked };
}

function addStep(node, detail, kind = "") {
  const li = document.createElement("li");
  li.className = kind;
  li.innerHTML = `<b>${escape(node)}</b> ${escape(detail)}`;
  steps.append(li);
}

async function call(url, body) {
  $("#go").disabled = true;
  pause.innerHTML = "";
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`Server returned ${res.status}`);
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
    $("#go").disabled = false;
  }
}

function handle(event) {
  if (event.type === "thread") threadId = event.thread_id;
  else if (event.type === "step") addStep(event.node, event.detail);
  else if (event.type === "error") addStep("error", event.message, "error");
  else if (event.type === "interrupt") showPause(event.value);
  else if (event.type === "done") showBrief(event.brief);
}

let postings = {};

async function loadPostings() {
  const res = await fetch(`/api/runs/${threadId}/postings`);
  postings = res.ok ? await res.json() : {};
}

function evidenceList(fact) {
  const shown = fact.posting_ids.slice(0, 6).map((id) => postings[id]).filter(Boolean);
  const more = fact.posting_ids.length - shown.length;
  return `<ul class="postings">${shown
    .map((p) => `<li><a href="${escape(p.url)}" target="_blank" rel="noopener">${escape(p.title)}</a>
      <span class="muted">${escape(p.company || "unknown employer")}, ${escape(p.location)}</span></li>`)
    .join("")}${more > 0 ? `<li class="muted">and ${more} more</li>` : ""}</ul>`;
}

function resume(value) {
  call(`/api/runs/${threadId}/resume`, { value, ...options() });
}

function showPause(value) {
  addStep("paused", value.kind === "clarify" ? "waiting for your answers" : "waiting for plan approval", "paused");
  if (value.kind === "clarify") {
    const form = $("#clarify-tpl").content.firstElementChild.cloneNode(true);
    value.questions.forEach((q, i) => {
      const block = document.createElement("div");
      block.className = "question";
      block.innerHTML = `<label for="q${i}">${escape(q.text)}</label><input id="q${i}">
        <div class="examples">${q.options.map((o) => `<button type="button" class="chip">${escape(o)}</button>`).join("")}</div>`;
      block.querySelectorAll(".chip").forEach((chip) => (chip.onclick = () => ($(`#q${i}`, block).value = chip.textContent)));
      $(".questions", form).append(block);
    });
    form.onsubmit = (e) => {
      e.preventDefault();
      resume(value.questions.map((_, i) => $(`#q${i}`, form).value));
    };
    pause.append(form);
  } else {
    const plan = value.plan;
    const form = $("#plan-tpl").content.firstElementChild.cloneNode(true);
    $(".rationale", form).textContent = plan.rationale;
    form.titles.value = plan.titles.join(", ");
    form.location.value = plan.location;
    form.country.value = plan.country;
    form.max_days_old.value = plan.max_days_old;
    form.target_postings.value = plan.target_postings;
    form.exclude.value = plan.exclude.join(", ");
    form.onsubmit = (e) => {
      e.preventDefault();
      const list = (s) => s.split(",").map((x) => x.trim()).filter(Boolean);
      resume({
        action: "edit",
        plan: {
          titles: list(form.titles.value),
          location: form.location.value.trim(),
          country: form.country.value.trim(),
          max_days_old: Number(form.max_days_old.value),
          target_postings: Number(form.target_postings.value),
          exclude: list(form.exclude.value),
        },
      });
    };
    pause.append(form);
  }
}

async function showBrief(b) {
  await loadPostings();
  const r = b.recommendations;
  const n = b.run_notes;
  const facts = Object.fromEntries(b.facts.map((f) => [f.id, f]));
  const band = r.salary_band
    ? `${money(r.salary_band.low, r.salary_band.currency)} to ${money(r.salary_band.high, r.salary_band.currency)} per ${r.salary_band.period}
       <span class="muted">(median ${money(r.salary_band.median, r.salary_band.currency)}, ${r.salary_band.postings_with_pay} postings state pay)</span>`
    : `<span class="muted">Not enough postings state pay</span>`;

  briefPanel.hidden = false;
  briefPanel.innerHTML = `
    <div class="brief-head">
      <h2>${escape(b.role)} · ${escape(b.location)}</h2>
      <span class="outlook ${b.outlook.rating.replace(/ /g, "-").toLowerCase()}">${escape(b.outlook.rating)}</span>
    </div>
    <p class="muted">${n.postings_relevant} relevant postings from ${escape(n.sources.join(" and ") || "no source")}${n.market_total ? ` · ${n.market_total.toLocaleString()} live ads on Adzuna` : ""} ·
      <a href="/api/runs/${threadId}/brief.md">Markdown</a> · <a href="/api/runs/${threadId}/brief.json">JSON</a></p>
    <p>${escape(b.summary)}</p>
    <p><b>Outlook:</b> ${escape(b.outlook.reason)} <span class="tag ${b.outlook.confidence}">${b.outlook.confidence}</span></p>

    <h3>Insights</h3>
    <ul class="insights">
      ${b.insights.map((i) => `
        <li>
          <details>
            <summary><span class="tag ${i.confidence}">${i.confidence}</span> ${escape(i.text)}
              <span class="muted">· ${i.postings} postings</span></summary>
            <ul class="evidence">${i.evidence.map((id) => facts[id]).filter(Boolean)
              .map((f) => `<li><b>${f.id} ${escape(f.label)}:</b> ${escape(f.value)}${evidenceList(f)}</li>`).join("")}</ul>
          </details>
        </li>`).join("")}
    </ul>

    <h3>Recommendations</h3>
    <dl>
      <dt>Job title</dt><dd>${escape(r.job_title)}</dd>
      <dt>Salary band</dt><dd>${band}</dd>
      <dt>Lead with</dt><dd>${r.lead_skills.map((s) => `<span class="chip static">${escape(s)}</span>`).join(" ")}</dd>
    </dl>

    <h3>Run notes</h3>
    <ul class="notes">
      ${n.questions.map((q) => `<li><b>Asked:</b> ${escape(q.question)} <b>Answer:</b> ${escape(q.answer)}</li>`).join("") || "<li>No clarifying questions were needed.</li>"}
      <li>Fetched ${n.postings_fetched}, unique ${n.postings_unique}, analysed ${n.postings_analysed}, relevant ${n.postings_relevant}, retries ${n.retries}</li>
      ${n.searches.map((s) => `<li>${escape(s)}</li>`).join("")}
      ${n.assumptions.map((a) => `<li>${escape(a)}</li>`).join("")}
    </ul>`;
}

$("#start").onsubmit = (e) => {
  e.preventDefault();
  steps.innerHTML = "";
  briefPanel.hidden = true;
  call("/api/runs", { request: $("#request").value.trim(), ...options() });
};

document.querySelectorAll("#start .chip").forEach((chip) => (chip.onclick = () => ($("#request").value = chip.textContent)));
