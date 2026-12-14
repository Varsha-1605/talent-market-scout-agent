// The page: start a run, follow its progress, answer the two pauses and show the brief.
// All text from the server is added with textContent, never as HTML, because it comes from job ads.

const POLL_MILLISECONDS = 1500;

const STEP_NAMES = {
  load_preferences: "Loading your preferences",
  check_request: "Checking the request",
  ask_clarifying_questions: "Clarifying the request",
  plan_search: "Planning the search",
  review_plan: "Reviewing the plan",
  fetch_postings: "Fetching job postings",
  broaden_search: "Widening the search",
  compute_market_stats: "Computing pay, recency and employers",
  analyse_batch: "Reading the postings",
  merge_batch_results: "Merging the results",
  decide_outlook: "Deciding the hiring outlook",
  write_brief: "Writing the brief",
  finish_with_error: "Stopping the run",
};

const SOURCE_NAMES = { fetched_postings: "postings we analysed", adzuna_market: "Adzuna market-wide data" };

const userId = loadUserId();
let pollTimer = null;
let rejectedEdits = [];

const byId = (id) => document.getElementById(id);

// Small helper to build elements: element("p", {class: "note"}, "text", childElement)
function element(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children.filter((child) => child !== null && child !== undefined && child !== ""));
  return node;
}

function countOf(count, noun) {
  return `${count.toLocaleString("en-US")} ${noun}${count === 1 ? "" : "s"}`;
}

// crypto.randomUUID needs HTTPS, so the id is built from random bytes (a plain-HTTP server works too).
function loadUserId() {
  let id = localStorage.getItem("user_id");
  if (!id) {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    id = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    localStorage.setItem("user_id", id);
  }
  return id;
}

async function api(path, options = {}) {
  if (options.body) {
    options = { ...options, body: JSON.stringify(options.body), headers: { "Content-Type": "application/json" } };
  }
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (response.ok) return data;
  const detail = Array.isArray(data.detail) ? data.detail.map((item) => item.msg).join(" ") : data.detail;
  const error = new Error(detail || `The server answered ${response.status}.`);
  error.status = response.status;
  throw error;
}

function showMessage(text) {
  byId("message").textContent = text || "";
  byId("message").hidden = !text;
}

function hideRun() {
  for (const id of ["progress", "pause", "brief"]) byId(id).hidden = true;
}

function forgetRun() {
  localStorage.removeItem("thread_id");
  clearTimeout(pollTimer);
}

// ---------- following a run ----------

async function follow() {
  clearTimeout(pollTimer);
  const threadId = localStorage.getItem("thread_id");
  if (!threadId) return;

  let report;
  try {
    report = await api(`/api/runs/${threadId}`);
  } catch (error) {
    if (error.status === 404) {
      forgetRun();
      hideRun();
      showMessage("The last run is no longer on the server. Please start a new one.");
      return;
    }
    showMessage("Can't reach the server; trying again.");
    pollTimer = setTimeout(follow, POLL_MILLISECONDS);
    return;
  }
  if (threadId !== localStorage.getItem("thread_id")) return; // a newer run was started meanwhile

  showMessage("");
  showProgress(report);
  byId("pause").hidden = true;
  if (report.status === "running") {
    pollTimer = setTimeout(follow, POLL_MILLISECONDS);
  } else if (report.status === "waiting_for_answers") {
    showQuestions(threadId, report.questions);
  } else if (report.status === "waiting_for_plan") {
    showPlan(threadId, report.plan);
  } else if (report.status === "done") {
    try {
      await showBrief(threadId);
    } catch (error) {
      showMessage(`The brief could not be loaded (${error.message}). Refresh the page to try again.`);
    }
  } else {
    showMessage(report.error); // "error" or "interrupted"
  }
}

function showProgress(report) {
  const steps = report.steps_done.map((step) => element("li", {}, STEP_NAMES[step] || step));
  if (report.status === "running") {
    const current = STEP_NAMES[report.current_step] || "Starting";
    steps.push(element("li", { class: "current" }, current));
  }
  const rejected = rejectedEdits.map((reason) => element("p", { class: "note" }, `Edit not applied: ${reason}`));
  byId("progress").replaceChildren(element("h2", {}, "Progress"), element("ul", { class: "steps" }, ...steps), ...rejected);
  byId("progress").hidden = false;
}

// Send the reply to a pause, then keep following the run.
async function sendReply(path, body, form) {
  const buttons = form.querySelectorAll("button");
  buttons.forEach((button) => (button.disabled = true));
  try {
    const sent = await api(path, { method: "POST", body });
    rejectedEdits = sent.rejected || [];
    byId("pause").hidden = true;
    await follow();
  } catch (error) {
    showMessage(error.message);
    buttons.forEach((button) => (button.disabled = false));
  }
}

// ---------- pause 1: questions ----------

function showQuestions(threadId, questions) {
  const inputs = questions.map(() => element("input", { maxlength: "500" }));
  const form = element(
    "form",
    {},
    ...questions.map((question, index) => element("label", { class: "wide" }, question, inputs[index])),
    element("div", { class: "buttons" }, element("button", { type: "submit" }, "Send answers")),
  );
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    sendReply(`/api/runs/${threadId}/answers`, { answers: inputs.map((input) => input.value) }, form);
  });
  byId("pause").replaceChildren(
    element("h2", {}, "A few details first"),
    element("p", { class: "muted" }, "Leave an answer empty if you're not sure; the agent picks a sensible default."),
    form,
  );
  byId("pause").hidden = false;
}

// ---------- pause 2: the search plan ----------

function showPlan(threadId, plan) {
  const fields = [
    ["titles", "Job titles (separate with ;)", plan.title_variants.join("; "), "wide"],
    ["location", "Location (empty: whole country)", plan.location, ""],
    ["country", "Country code", plan.country_code, ""],
    ["days", "Posted in the last N days (1–90)", String(plan.max_days_old), ""],
    ["target", "Target postings (10–500)", String(plan.target_postings), ""],
  ];
  const inputs = {};
  const labels = fields.map(([key, label, value, style]) => {
    inputs[key] = element("input", {});
    inputs[key].value = value;
    return element("label", { class: style }, label, inputs[key]);
  });

  const approve = element("button", { type: "button" }, "Approve");
  const approveEdits = element("button", { type: "submit", class: "secondary" }, "Approve with edits");
  const cancel = element("button", { type: "button", class: "secondary" }, "Cancel run");
  const form = element("form", {}, ...labels, element("div", { class: "buttons" }, approve, approveEdits, cancel));
  const path = `/api/runs/${threadId}/plan`;

  approve.addEventListener("click", () => sendReply(path, { approved: true }, form));
  cancel.addEventListener("click", () => sendReply(path, { approved: false }, form));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const edits = {};
    for (const [key, , value] of fields) {
      if (inputs[key].value.trim() !== value) edits[key] = inputs[key].value.trim();
    }
    sendReply(path, { approved: true, edits }, form);
  });

  byId("pause").replaceChildren(
    element("h2", {}, "Check the search plan"),
    element("p", { class: "muted" }, "Approve it as it is, or change any field and choose “Approve with edits”."),
    form,
  );
  byId("pause").hidden = false;
}

// ---------- the brief ----------

function marketParts(market) {
  const count = market.market_size === null
    ? "Adzuna gave no market-wide count."
    : `${countOf(market.market_size, "open job")} matching the main title, posted in the last ${market.window_days} days (Adzuna's own count, not our postings).`;
  const parts = [element("h3", {}, "Market-wide context (Adzuna)"), element("p", {}, count)];
  const histogram = market.salary_histogram;
  if (histogram) {
    parts.push(
      element("p", {}, element("strong", {}, `Salary histogram: ${countOf(histogram.total_jobs, "job")}. `), histogram.note),
      table(["Salary", "Jobs"], histogram.buckets.map((bucket) => [bucket.label, bucket.jobs.toLocaleString("en-US")])),
    );
  }
  return parts;
}

function badge(confidence) {
  return element("span", { class: `badge ${confidence}` }, `${confidence} confidence`);
}

function bulletList(items) {
  return element("ul", {}, ...items.map((item) => element("li", {}, item)));
}

function table(headings, rows) {
  const head = element("tr", {}, ...headings.map((heading) => element("th", {}, heading)));
  const body = rows.map((row) => element("tr", {}, ...row.map((cell) => element("td", {}, cell))));
  return element("div", { class: "table-scroll" }, element("table", {}, head, ...body));
}

// An insight or action point with its confidence badge and the number of postings behind it.
function evidence(entry) {
  const sources = (entry.sources || []).map((source) => SOURCE_NAMES[source]).join(" + ");
  const behind = `${entry.postings.toLocaleString("en-US")} ${entry.basis}${sources ? ` · ${sources}` : ""}`;
  return element("li", {}, entry.text, element("br"), badge(entry.confidence), " ",
    element("span", { class: "muted" }, behind));
}

function recommendationParts(recommendations) {
  const { job_title: title, salary_band: band, lead_skills: skills, action_points: actions } = recommendations;
  const bandHeading = {
    recommended: "Recommended salary band",
    indicative: "Indicative salary band",
    advertised: "Advertised pay (too few postings for a salary band)",
    none: "Salary band",
  }[band.status];

  const parts = [element("h3", {}, "Job title")];
  if (title.available) {
    parts.push(element("p", {}, element("strong", {}, title.title), ` — used by ${title.postings} of ${countOf(title.out_of, "posting")} `,
      badge(title.confidence)));
    if (title.note) parts.push(element("p", { class: "muted" }, title.note));
  } else {
    parts.push(element("p", {}, title.note));
  }

  parts.push(element("h3", {}, bandHeading), element("p", {}, band.display, " ", band.confidence ? badge(band.confidence) : ""));
  if (band.status === "indicative") {
    parts.push(element("p", { class: "note" }, "Indicative only, not a recommendation: too few salaries are disclosed."));
  }
  if (band.caveat) parts.push(element("p", { class: "note" }, band.caveat));

  parts.push(element("h3", {}, "Skills to lead the job description with"));
  const listed = skills.skills.map((skill) => `${skill.skill} (${countOf(skill.postings, "posting")})`);
  if (skills.available) {
    parts.push(element("ol", {}, ...listed.map((text) => element("li", {}, text))), element("p", {}, badge(skills.confidence)));
  } else {
    if (listed.length) parts.push(element("p", {}, `Most mentioned: ${listed.join(", ")}.`));
    parts.push(element("p", { class: "muted" }, skills.note));
  }

  if (actions.length) {
    parts.push(element("h3", {}, "For your job ad"), element("ul", {}, ...actions.map(evidence)));
  }
  return parts;
}

function runNoteParts(brief) {
  const method = brief.method;
  const answers = method.questions_and_answers.map((item) => `${item.question} — ${item.answer}`);
  const lines = [
    `Questions: ${answers.length ? answers.join("; ") : "none needed"}`,
    `Assumptions: ${method.assumptions.join(" ") || "none"}`,
    `Plan edits: ${method.plan_edits.join(" · ") || "none"}`,
    `Searched: ${method.titles_searched.join(", ")} in ${method.area_covered}, last ${method.days} days`,
    `Postings analysed: ${method.postings_analysed}`,
    `Repeated ads from the same employer collapsed: ${method.repeated_ads_collapsed}`,
    `Repeated salaries (same employer, same title or pay range) counted once: ${method.pay_sources.duplicates_collapsed}`,
    `Processing time: ${method.processing_time_seconds} seconds (your answers and approval not counted)`,
  ];
  const log = element("details", {}, element("summary", {}, "Full run log"), bulletList(brief.run_notes));
  return [element("h3", {}, "Run notes"), bulletList(lines), log];
}

async function showBrief(threadId) {
  const base = `/api/runs/${threadId}`;
  const brief = await api(`${base}/brief.json`);
  const outlook = brief.outlook;

  byId("brief").replaceChildren(
    element("h2", {}, `${brief.role}, ${brief.requested_location}`),
    element("p", { class: "muted" }, `Data covers ${brief.data_area} · ${countOf(brief.fetched_postings.count, "posting")} analysed · pay in ${brief.currency}, annual`),
    element("p", {}, element("a", { href: `${base}/brief.md`, download: "brief.md" }, "Download Markdown"), " · ",
      element("a", { href: `${base}/brief.json`, download: "brief.json" }, "Download JSON")),
    ...[brief.few_postings_note, brief.data_area_note].filter(Boolean).map((note) => element("p", { class: "note" }, note)),

    element("h3", {}, "Summary"),
    element("p", {}, brief.summary),

    element("h3", {}, "Hiring outlook"),
    element("p", {}, element("span", { class: "outlook" }, outlook.label), " ", badge(outlook.confidence), " ",
      element("span", { class: "muted" }, `${countOf(outlook.postings, "posting")} analysed`)),
    ...(outlook.confidence_note ? [element("p", { class: "muted" }, outlook.confidence_note)] : []),
    element("p", {}, outlook.reason),
    table(["Signal", "Value", "Level", "Thresholds", "Source"],
      outlook.signals.map((signal) => [signal.name, signal.value, signal.level, signal.thresholds, SOURCE_NAMES[signal.source]])),

    ...recommendationParts(brief.recommendations),

    element("h3", {}, "Insights"),
    element("ul", {}, ...brief.insights.map(evidence)),

    ...marketParts(brief.market_wide),

    element("h3", {}, "Data limits"),
    bulletList(brief.data_limits),

    ...runNoteParts(brief),
  );
  byId("brief").hidden = false;
}

// ---------- the two forms at the top ----------

byId("start-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const button = form.querySelector("button");
  const body = { use_cache: form.use_cache.checked };
  for (const name of ["role", "location", "seniority", "work_mode", "currency"]) {
    body[name] = form[name].value.trim() || null;
  }

  button.disabled = true;
  try {
    const started = await api(`/api/runs?user_id=${userId}`, { method: "POST", body });
    forgetRun();
    hideRun();
    rejectedEdits = [];
    localStorage.setItem("thread_id", started.thread_id);
    await follow();
  } catch (error) {
    showMessage(error.message); // e.g. the daily limit
  } finally {
    button.disabled = false;
  }
});

const preferencesForm = byId("preferences-form");

async function loadPreferences() {
  const saved = await api(`/api/preferences?user_id=${userId}`);
  for (const name of ["currency", "location", "seniority"]) preferencesForm[name].value = saved[name] || "";
}

preferencesForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = {};
  for (const name of ["currency", "location", "seniority"]) body[name] = preferencesForm[name].value.trim() || null;
  try {
    await api(`/api/preferences?user_id=${userId}`, { method: "PUT", body });
    byId("preferences-status").textContent = "Saved.";
  } catch (error) {
    byId("preferences-status").textContent = error.message;
  }
});

loadPreferences().catch((error) => showMessage(error.message));
follow(); // after a refresh, pick the last run up again
