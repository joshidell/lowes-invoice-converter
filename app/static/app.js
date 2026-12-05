const main = document.getElementById("main");
const notice = document.getElementById("notice");
const saveState = document.getElementById("save-state");

const state = {
  jobs: [],
  codes: [],
  glAccounts: [],
  lookupError: "",
  config: { lookup_enabled: false },
  invoices: [],
  accounts: [],
  workflow: { step: "code", paid_at: "", due: "" },
  due: "",
  statementId: "",
  statementName: "",
  loadedId: "",
  renderToken: 0,
  open: new Set(),
  closedProjects: new Set(),
  payOpened: new Set(),
  collapseFresh: true,
  pending: [],
  failed: false,
  flushing: false,
};

function money(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return value || "";
  return number.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

function dateKey(value) {
  const parts = String(value || "").split("/");
  if (parts.length !== 3) return 0;
  const [month, day, year] = parts.map(Number);
  return year * 10000 + month * 100 + day;
}

function dueDates() {
  return [...new Set(state.invoices.map((row) => row.due).filter(Boolean))].sort((a, b) => dateKey(a) - dateKey(b));
}

function dueInvoices() {
  return state.invoices.filter((row) => row.due === state.due);
}

function projectRank(row) {
  const ledger = row.gl_only || row.transaction_type === "General Ledger Only";
  if (!ledger && row.job_number) {
    const label = `${row.job_number} ${row.job_name || ""}`.trim();
    return { group: 0, key: String(row.job_number).padStart(8, "0"), label };
  }
  if (ledger) {
    const label = row.label ? `General ledger · ${row.label}` : "General ledger only";
    return { group: 1, key: label.toLowerCase(), label };
  }
  const label = row.label || `Unlinked · …${row.last4}`;
  return { group: 2, key: label.toLowerCase(), label };
}

function byProject(a, b) {
  const left = projectRank(a);
  const right = projectRank(b);
  if (left.group !== right.group) return left.group - right.group;
  if (left.key !== right.key) return left.key < right.key ? -1 : 1;
  return dateKey(b.date) - dateKey(a.date) || String(a.number).localeCompare(String(b.number));
}

function ensureDue() {
  const dates = dueDates();
  if (state.due && dates.includes(state.due)) return;
  state.due = dates[0] || "";
}

async function persistDue(due) {
  const body = await api("/api/workflow", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ step: "code", due, paid_at: "" }),
  });
  state.workflow = body;
  state.due = body.due || due;
}

function setNotice(text, bad) {
  notice.hidden = !text;
  notice.textContent = text || "";
  notice.classList.toggle("bad", Boolean(bad));
}

function setSave(kind, text) {
  saveState.className = "save-state " + kind;
  saveState.textContent = text;
}

function statementPath(page) {
  const id = encodeURIComponent(state.statementId || "");
  if (!id) return "#/";
  if (!page || page === "code") return "#/s/" + id;
  return "#/s/" + id + "/" + page;
}

function parseRoute() {
  const hash = location.hash || "#/";
  if (hash === "#/links" || hash.startsWith("#/links")) return { page: "links" };
  const match = /^#\/s\/([^/]+)(?:\/(pay|export))?$/.exec(hash);
  if (match) return { page: match[2] || "code", id: decodeURIComponent(match[1]) };
  return { page: "files" };
}

async function api(path, options, statementId) {
  const opts = Object.assign({}, options);
  const headers = new Headers(opts.headers || {});
  const id = statementId === undefined ? state.statementId : statementId;
  if (id) headers.set("X-Statement", id);
  opts.headers = headers;
  const response = await fetch(path, opts);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || "Could not save");
  return body;
}

function queue(path, payload) {
  state.pending.push({ path, payload, statementId: state.statementId });
  setSave("saving", "Saving");
  flush();
}

async function flush() {
  if (state.flushing) return;
  state.flushing = true;
  while (state.pending.length) {
    const batch = state.pending.splice(0);
    try {
      for (let index = 0; index < batch.length; index += 1) {
        const item = batch[index];
        const body = await api(item.path, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(item.payload),
        }, item.statementId || "");
        const same = (item.statementId || "") === state.statementId;
        if (same && body.invoice) {
          const indexOfInvoice = state.invoices.findIndex((row) => row.id === body.invoice.id);
          if (indexOfInvoice >= 0) state.invoices[indexOfInvoice] = body.invoice;
          if (state.redrawInvoice) state.redrawInvoice(body.invoice);
        }
        if (body.accounts) state.accounts = body.accounts;
        const workflowStillQueued = batch.slice(index + 1).concat(state.pending).some((queued) => queued.path === "/api/workflow");
        if (same && body.step && !workflowStillQueued) state.workflow = body;
      }
        state.failed = false;
      const time = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
      setSave("saved", "Saved " + time);
      if (!state.lookupError) setNotice("");
      refreshBadges();
    } catch (error) {
      state.pending = batch.concat(state.pending);
      state.failed = true;
      setSave("bad", "Not saved");
      setNotice("Not saved. " + error.message + " Your changes are still on this page and will be tried again.", true);
      break;
    }
  }
  state.flushing = false;
}

setInterval(() => { if (state.failed) flush(); }, 4000);
window.addEventListener("beforeunload", (event) => {
  if (state.failed || state.pending.length) {
    event.preventDefault();
    event.returnValue = "";
  }
});
document.getElementById("save").onclick = () => flush();

function rank(label, query) {
  const text = label.toLowerCase();
  if (!query) return 0;
  if (text.startsWith(query)) return 0;
  if (text.includes(query)) return 1;
  return 2;
}

function finder(items, selected, onPick) {
  const wrap = document.createElement("div");
  wrap.className = "combo";
  const input = document.createElement("input");
  input.type = "text";
  input.setAttribute("role", "combobox");
  // With no lookup list the box is a plain text field: type the value.
  const freeText = items.length === 0;
  const current = items.find((item) => item.value === selected);
  input.value = current ? current.label : (freeText ? String(selected || "") : "");
  if (freeText) input.placeholder = "Type a value";
  const list = document.createElement("ul");
  list.hidden = true;
  list.setAttribute("role", "listbox");
  let active = 0;
  let rows = [];

  function visible(filter) {
    const query = filter.trim().toLowerCase();
    return items
      .map((item) => ({ item, rank: rank(item.label, query) }))
      .filter((entry) => entry.rank < 2)
      .sort((a, b) => a.rank - b.rank || a.item.label.localeCompare(b.item.label))
      .map((entry) => entry.item);
  }

  function draw(filter) {
    list.replaceChildren();
    rows = visible(filter);
    if (active >= rows.length) active = 0;
    let lastGroup = "";
    rows.forEach((item, index) => {
      if (item.group && item.group !== lastGroup) {
        const heading = document.createElement("li");
        heading.className = "group";
        heading.textContent = item.group;
        list.append(heading);
        lastGroup = item.group;
      }
      const row = document.createElement("li");
      row.textContent = item.label;
      row.setAttribute("role", "option");
      if (index === active) row.setAttribute("aria-selected", "true");
      row.onmousedown = (event) => {
        event.preventDefault();
        choose(item);
      };
      list.append(row);
    });
    if (!rows.length) {
      const empty = document.createElement("li");
      empty.className = "group";
      empty.textContent = items.length ? "No matches" : "Type a value and press Enter";
      list.append(empty);
    }
  }

  function choose(item) {
    input.value = item.label;
    list.hidden = true;
    onPick(item);
  }

  function open() {
    list.hidden = false;
    draw(input.value === (current && current.label) ? "" : input.value);
  }

  input.addEventListener("focus", open);
  input.addEventListener("input", () => { list.hidden = false; active = 0; draw(input.value); });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") { event.preventDefault(); active += 1; draw(input.value); }
    if (event.key === "ArrowUp") { event.preventDefault(); active = Math.max(0, active - 1); draw(input.value); }
    if (event.key === "Enter" || event.key === "Tab") {
      const match = rows[active] || rows[0];
      if (match) { event.preventDefault(); choose(match); }
      else if (freeText && input.value.trim()) { event.preventDefault(); choose({ value: input.value.trim(), label: input.value.trim() }); }
    }
    if (event.key === "Escape") list.hidden = true;
  });
  input.addEventListener("blur", () => {
    const matches = visible(input.value);
    if (freeText) {
      const typed = input.value.trim();
      if (typed && typed !== String(selected || "")) choose({ value: typed, label: typed });
    } else if (matches.length === 1 && input.value.trim()) choose(matches[0]);
    else if (current) input.value = current.label;
    list.hidden = true;
  });
  wrap.append(input, list);
  return wrap;
}

function jobChoices() {
  return state.jobs.map((job) => ({ value: job.job_number, label: `${job.job_number} ${job.name}`.trim() }));
}

function codeChoices() {
  const project = [];
  const ledger = [];
  state.codes.forEach((code) => {
    const item = { value: code.code, label: `${code.code} ${code.description}`.trim(), glOnly: code.division === "GL" || !code.code.includes(".") };
    (item.glOnly ? ledger : project).push(item);
  });
  project.forEach((item) => { item.group = "Project codes"; });
  ledger.forEach((item) => { item.group = "General ledger only"; });
  return project.concat(ledger);
}

function glChoices() {
  const preferred = new Set(state.codes.filter((code) => code.division === "GL" || !code.code.includes(".")).map((code) => code.code));
  const first = [];
  const rest = [];
  state.glAccounts.forEach((account) => {
    const item = { value: account.number, label: `${account.number} ${account.name}`.trim() };
    if (preferred.has(account.number)) { item.group = "General ledger only"; first.push(item); }
    else { item.group = "All accounts"; rest.push(item); }
  });
  return first.concat(rest);
}

function saveInvoice(invoice, patch) {
  queue("/api/coding", { scope: "invoice", invoice_id: invoice.id, ...patch });
}

function saveLine(invoice, line, patch) {
  queue("/api/coding", { scope: "line", invoice_id: invoice.id, line_index: line.index, ...patch });
}

async function loadLookup() {
  state.config = await api("/api/config");
  document.getElementById("refresh-lookup").hidden = !state.config.lookup_enabled;
  const [jobs, codes, gl] = await Promise.all([
    api("/api/jobs"), api("/api/cost-codes"), api("/api/gl-accounts"),
  ]);
  state.jobs = jobs.jobs || [];
  state.codes = codes.cost_codes || [];
  state.glAccounts = gl.gl_accounts || [];
  state.lookupError = jobs.error || codes.error || gl.error || "";
}

async function openStatement(id) {
  if (state.loadedId === id) {
    state.statementId = id;
    return;
  }
  state.statementId = id;
  state.open = new Set();
  state.closedProjects = new Set();
  state.collapseFresh = true;
  state.redrawInvoice = null;
  const [invoiceBody, workflow] = await Promise.all([
    api("/api/invoices"),
    api("/api/workflow"),
  ]);
  if (state.statementId !== id) return;
  state.invoices = invoiceBody.invoices || [];
  state.statementName = (invoiceBody.statement && invoiceBody.statement.name) || "";
  state.workflow = workflow;
  state.due = workflow.due || "";
  ensureDue();
  state.loadedId = id;
  if (state.due && state.due !== (state.workflow.due || "") && state.workflow.step === "code") {
    try { await persistDue(state.due); } catch (error) { setNotice(error.message, true); }
  }
}

function stepAllowed(step) {
  if (step === "code" || step === "links") return true;
  if (step === "pay") {
    const rows = dueInvoices();
    return Boolean(state.due) && rows.length > 0 && rows.every((row) => row.ready);
  }
  return state.workflow.step === "export";
}

function refreshBadges() {
  document.querySelectorAll("[data-invoice]").forEach((rowEl) => {
    const row = state.invoices.find((item) => item.id === rowEl.dataset.invoice);
    const badge = rowEl.querySelector(".badge");
    if (!row || !badge) return;
    badge.textContent = row.ready ? "Ready" : "Needs coding";
    badge.className = "badge " + (row.ready ? "ok" : "warn");
  });
  const proceed = document.getElementById("proceed");
  if (!proceed) return;
  const left = dueInvoices().filter((row) => !row.ready).length;
  proceed.disabled = left > 0;
  proceed.textContent = left ? `Proceed to pay · ${left} left` : "Proceed to pay";
}

function syncNav(page) {
  const open = Boolean(state.statementId);
  document.querySelectorAll("nav a").forEach((link) => {
    const kind = link.dataset.page;
    if (kind === "files") link.href = "#/";
    else if (kind === "links") link.href = "#/links";
    else if (!open) link.href = "#/";
    else link.href = statementPath(kind === "code" ? "" : kind);
    const needsFile = kind === "code" || kind === "pay" || kind === "export";
    link.classList.toggle("disabled", needsFile && !open);
    link.classList.toggle("active", kind === page);
  });
}

async function render() {
  const token = ++state.renderToken;
  const route = parseRoute();
  if (route.id) {
    try {
      await openStatement(route.id);
    } catch (error) {
      if (token !== state.renderToken) return;
      setNotice(error.message, true);
      if ((location.hash || "#/") !== "#/") location.hash = "#/";
      else showFiles(token);
      return;
    }
  }
  if (token !== state.renderToken) return;
  const page = route.page;
  syncNav(page);
  if (page === "pay" && !stepAllowed("pay")) { location.hash = statementPath(); return; }
  if (page === "export" && !stepAllowed("export")) {
    location.hash = stepAllowed("pay") ? statementPath("pay") : statementPath();
    return;
  }
  if (page === "files") await showFiles(token);
  else if (page === "links") showLinks();
  else if (page === "pay") await showPay(token);
  else if (page === "export") showExport();
  else showInvoices();
  if (token !== state.renderToken) return;
  if (state.lookupError) setNotice("Projects and cost codes: " + state.lookupError);
}

async function showFiles(token) {
  const body = await api("/api/statements");
  if (token !== state.renderToken) return;
  main.replaceChildren();
  const head = document.createElement("div");
  head.className = "files-head";
  const title = document.createElement("h2");
  title.textContent = "Choose a file";
  const upload = document.createElement("label");
  upload.className = "upload";
  upload.append("Upload a new file");
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".csv,.xls,text/csv,application/vnd.ms-excel";
  input.onchange = () => {
    const file = input.files && input.files[0];
    if (!file) return;
    const suggested = file.name.replace(/\.(csv|xls)$/i, "");
    confirmCard({
      text: "Name this file",
      value: suggested,
      confirm: "Upload",
      onConfirm: async (name) => {
        const excel = /\.xls$/i.test(file.name) && !/\.xlsx$/i.test(file.name);
        const created = await api("/api/statements", {
          method: "POST",
          headers: {
            "Content-Type": excel ? "application/vnd.ms-excel" : "text/csv",
            "X-Filename": file.name,
            "X-Statement-Name": encodeURIComponent(name),
          },
          body: excel ? await file.arrayBuffer() : await file.text(),
        });
        state.loadedId = "";
        location.hash = "#/s/" + encodeURIComponent(created.id);
      },
      onCancel: () => { input.value = ""; },
    });
  };
  upload.append(input);
  head.append(title, upload);
  const lead = document.createElement("p");
  lead.className = "meta";
  lead.textContent = "Open a statement you have worked on, or upload a new Lowe's invoice export.";
  const rows = body.statements || [];
  if (!rows.length) {
    const empty = document.createElement("p");
    empty.textContent = "No files yet.";
    main.append(head, lead, empty);
    return;
  }
  const table = document.createElement("table");
  table.innerHTML = "<thead><tr><th>Name</th><th>Invoices</th><th>Due dates</th><th class='money'>Outstanding</th><th>Step</th><th></th></tr></thead>";
  const tbody = document.createElement("tbody");
  rows.forEach((record) => tbody.append(fileRow(record)));
  table.append(tbody);
  main.append(head, lead, table);
}

function fileRow(record) {
  const tr = document.createElement("tr");
  const name = document.createElement("td");
  const label = document.createElement("div");
  label.textContent = record.name;
  name.append(label);
  const original = String(record.filename || "").replace(/\.csv$/i, "");
  if (record.filename && original !== record.name) {
    const file = document.createElement("div");
    file.className = "locked";
    file.textContent = record.filename;
    name.append(file);
  }
  const count = document.createElement("td");
  count.textContent = String(record.invoices);
  const due = document.createElement("td");
  due.textContent = (record.due_dates || []).join(", ");
  const amount = document.createElement("td");
  amount.className = "money";
  amount.textContent = money(record.outstanding);
  const step = document.createElement("td");
  step.textContent = record.step === "pay" ? "Pay" : record.step === "export" ? "Export" : "Coding";
  const actions = document.createElement("td");
  actions.className = "row-actions";
  const open = document.createElement("button");
  open.type = "button";
  open.className = "primary";
  open.textContent = "Open";
  open.onclick = () => { location.hash = "#/s/" + encodeURIComponent(record.id); };
  const rename = document.createElement("button");
  rename.type = "button";
  rename.textContent = "Rename";
  rename.onclick = () => {
    confirmCard({
      text: "Rename this file",
      value: record.name,
      confirm: "Save",
      onConfirm: async (name) => {
        const body = await api("/api/statements/" + encodeURIComponent(record.id), {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name }),
        });
        record.name = body.name;
        if (state.loadedId === record.id) state.statementName = body.name;
        render();
      },
    });
  };
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "danger";
  remove.textContent = "Delete";
  remove.onclick = () => {
    confirmCard({
      text: `Are you sure you want to delete ${record.name}?`,
      confirm: "Delete",
      danger: true,
      onConfirm: async () => {
        await api("/api/statements/" + encodeURIComponent(record.id), { method: "DELETE" });
        if (state.loadedId === record.id) {
          state.loadedId = "";
          state.statementId = "";
          state.statementName = "";
          state.invoices = [];
          state.collapseFresh = true;
        }
        render();
      },
    });
  };
  actions.append(open, rename, remove);
  tr.append(name, count, due, amount, step, actions);
  return tr;
}

function confirmCard({ text, value, confirm, danger, onConfirm, onCancel }) {
  document.querySelectorAll(".confirm-backdrop").forEach((item) => item.remove());
  const backdrop = document.createElement("div");
  backdrop.className = "confirm-backdrop";
  const card = document.createElement("section");
  card.className = "confirm-card";
  card.setAttribute("role", "dialog");
  const message = document.createElement("p");
  message.textContent = text;
  card.append(message);
  let input = null;
  if (value !== undefined) {
    input = document.createElement("input");
    input.value = value;
    input.setAttribute("aria-label", "File name");
    card.append(input);
  }
  const actions = document.createElement("div");
  actions.className = "row-actions";
  const yes = document.createElement("button");
  yes.type = "button";
  yes.className = danger ? "danger" : "primary";
  yes.textContent = confirm;
  const no = document.createElement("button");
  no.type = "button";
  no.textContent = "Cancel";
  function close() {
    backdrop.remove();
    if (onCancel) onCancel();
  }
  no.onclick = close;
  backdrop.addEventListener("click", (event) => { if (event.target === backdrop) close(); });
  yes.onclick = async () => {
    const name = input ? input.value.trim() : "";
    if (input && !name) { setNotice("Enter a name", true); input.focus(); return; }
    yes.disabled = true;
    try {
      await onConfirm(name);
      backdrop.remove();
      setNotice("");
    } catch (error) {
      yes.disabled = false;
      setNotice(error.message, true);
    }
  };
  card.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && input && event.target === input) { event.preventDefault(); yes.click(); }
    if (event.key === "Escape") { event.preventDefault(); close(); }
  });
  actions.append(yes, no);
  card.append(actions);
  backdrop.append(card);
  document.body.append(backdrop);
  if (input) { input.focus(); input.select(); }
  else yes.focus();
}

function projectModule(label, rows) {
  const collapsed = state.closedProjects.has(label);
  const left = rows.filter((row) => !row.ready).length;
  const section = document.createElement("section");
  section.className = "project " + (left ? "needs-coding" : "ready") + (collapsed ? " collapsed" : "");
  const head = document.createElement("button");
  head.type = "button";
  head.className = "project-head";
  head.setAttribute("aria-expanded", collapsed ? "false" : "true");
  head.setAttribute("aria-label", (collapsed ? "Show " : "Hide ") + label);
  const twist = document.createElement("span");
  twist.className = "twist";
  twist.setAttribute("aria-hidden", "true");
  const name = document.createElement("span");
  name.className = "name";
  name.textContent = label;
  const count = document.createElement("span");
  count.className = "meta";
  count.textContent = rows.length === 1 ? "1 invoice" : `${rows.length} invoices`;
  const badge = document.createElement("span");
  badge.className = "badge " + (left ? "warn" : "ok");
  badge.textContent = left ? `Needs coding · ${left}` : "Ready";
  const sum = document.createElement("span");
  sum.className = "sum";
  const outstanding = rows.reduce((total, row) => total + Number(row.outstanding), 0);
  sum.textContent = money(outstanding);
  head.append(twist, name, count, badge, sum);
  head.onclick = () => {
    if (state.closedProjects.has(label)) state.closedProjects.delete(label);
    else state.closedProjects.add(label);
    const top = window.scrollY;
    if (state.redrawInvoice) state.redrawInvoice();
    window.scrollTo(0, top);
  };
  section.append(head);
  if (!collapsed) {
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th></th><th>Date</th><th>Invoice</th><th>Account</th><th>Project</th><th>Code</th><th class='money'>Total</th><th class='money'>Outstanding</th><th></th></tr></thead>";
    const body = document.createElement("tbody");
    rows.forEach((row) => body.append(invoiceRow(row), itemRow(row)));
    table.append(body);
    section.append(table);
  }
  return section;
}

function showInvoices() {
  main.replaceChildren();
  const heading = document.createElement("h2");
  heading.className = "file-title";
  heading.textContent = state.statementName || "Statement";
  const toolbar = document.createElement("div");
  toolbar.className = "toolbar";
  const search = document.createElement("input");
  search.type = "search";
  search.placeholder = "Search invoice, buyer, project, account, or PO";
  const stats = document.createElement("div");
  stats.className = "stats";
  const clear = document.createElement("button");
  clear.type = "button";
  clear.id = "clear-all";
  clear.textContent = "Clear all";
  clear.onclick = () => clearCoding();
  const expandAll = document.createElement("button");
  expandAll.type = "button";
  expandAll.textContent = "Expand all";
  expandAll.onclick = () => {
    state.closedProjects.clear();
    const top = window.scrollY;
    draw();
    window.scrollTo(0, top);
  };
  const collapseAll = document.createElement("button");
  collapseAll.type = "button";
  collapseAll.textContent = "Collapse all";
  collapseAll.onclick = () => {
    dueInvoices().forEach((row) => state.closedProjects.add(projectRank(row).label));
    const top = window.scrollY;
    draw();
    window.scrollTo(0, top);
  };
  const dueLabel = document.createElement("label");
  dueLabel.className = "due";
  dueLabel.append("Due date");
  const dueSelect = document.createElement("select");
  dueSelect.id = "due-date";
  dueDates().forEach((due) => {
    const option = document.createElement("option");
    option.value = due;
    option.textContent = due;
    if (due === state.due) option.selected = true;
    dueSelect.append(option);
  });
  dueSelect.onchange = async () => {
    try {
      await persistDue(dueSelect.value);
      draw();
    } catch (error) {
      dueSelect.value = state.due;
      setNotice(error.message, true);
    }
  };
  dueLabel.append(dueSelect);
  toolbar.append(dueLabel, search, stats, expandAll, collapseAll, clear);
  const list = document.createElement("div");
  list.className = "projects";
  state.redrawInvoice = () => {
    const top = window.scrollY;
    draw();
    window.scrollTo(0, top);
  };

  function draw() {
    if (state.collapseFresh) {
      state.invoices.forEach((row) => state.closedProjects.add(projectRank(row).label));
      state.collapseFresh = false;
    }
    const query = search.value.trim().toLowerCase();
    const shown = dueInvoices().filter((row) => {
      const hay = `${row.number} ${row.buyer} ${row.last4} ${row.account} ${row.po} ${row.job_number} ${row.job_name} ${row.label}`.toLowerCase();
      return !query || hay.includes(query);
    }).sort(byProject);
    const outstanding = shown.reduce((sum, row) => sum + Number(row.outstanding), 0);
    const left = dueInvoices().filter((row) => !row.ready).length;
    stats.textContent = `${shown.length} invoices due ${state.due} · ${money(outstanding)} to pay` + (left ? ` · ${left} still to code` : "");
    list.replaceChildren();
    const groups = new Map();
    shown.forEach((row) => {
      const label = projectRank(row).label;
      if (!groups.has(label)) groups.set(label, []);
      groups.get(label).push(row);
    });
    groups.forEach((rows, label) => list.append(projectModule(label, rows)));
    proceed.disabled = left > 0;
    proceed.textContent = left ? `Proceed to pay · ${left} left` : "Proceed to pay";
  }

  const proceed = document.createElement("button");
  proceed.id = "proceed";
  proceed.className = "primary";
  proceed.onclick = async () => {
    await flush();
    const body = await api("/api/workflow", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ step: "pay", due: state.due }) });
    state.workflow = body;
    location.hash = statementPath("pay");
  };
  search.addEventListener("input", draw);
  main.append(heading, toolbar, list, proceed);
  draw();
}

async function clearCoding() {
  const entered = state.invoices.some((row) => row.code || row.job_number || row.lines.some((line) => !line.follows_invoice));
  if (!entered) {
    setNotice("Nothing to clear.");
    return;
  }
  if (!window.confirm("Clear the project and code on every invoice? Account links stay.")) return;
  state.pending = state.pending.filter((item) => item.path !== "/api/coding");
  while (state.flushing) await new Promise((resolve) => setTimeout(resolve, 100));
  state.pending = state.pending.filter((item) => item.path !== "/api/coding");
  const body = await api("/api/coding/clear", { method: "POST" });
  state.invoices = body.invoices;
  state.workflow = body.workflow;
  state.open.clear();
  const home = statementPath();
  if ((location.hash || "#/") !== home) location.hash = home;
  setNotice("Projects and codes cleared.");
  render();
}

function invoiceRow(row) {
  const tr = document.createElement("tr");
  tr.dataset.invoice = row.id;
  const open = state.open.has(row.id);
  const toggle = () => { state.open.has(row.id) ? state.open.delete(row.id) : state.open.add(row.id); render(); };
  const twistCell = document.createElement("td");
  const twist = document.createElement("button");
  twist.type = "button";
  twist.className = "twist";
  twist.setAttribute("aria-expanded", open ? "true" : "false");
  twist.setAttribute("aria-label", open ? "Hide items" : "Show items");
  twist.onclick = toggle;
  twistCell.append(twist);
  const date = document.createElement("td");
  date.textContent = row.date;
  date.className = "clickable";
  const number = document.createElement("td");
  number.textContent = row.number;
  number.className = "clickable";
  date.onclick = toggle;
  number.onclick = toggle;
  const account = document.createElement("td");
  account.innerHTML = `…${row.last4}${row.label ? `<div class="locked">${row.label}</div>` : ""}`;
  const project = document.createElement("td");
  if (row.locked_gl_only) {
    project.textContent = "General ledger only";
    project.className = "locked";
  } else if (row.transaction_type === "General Ledger Only") {
    project.append(finder(jobChoices(), "", (item) => {
      saveInvoice(row, { job_overridden: true, job: item.value, type_override: "", cost_code: "" });
    }));
  } else {
    project.append(finder(jobChoices(), row.job_number, (item) => {
      saveInvoice(row, {
        job_overridden: true,
        job: item.value,
        cost_code: row.transaction_type === "General Ledger Only" ? "" : row.code,
        type_override: row.transaction_type === "General Ledger Only" ? "General Ledger Only" : "",
      });
    }));
  }
  const code = document.createElement("td");
  const ledger = row.transaction_type === "General Ledger Only";
  const choices = ledger ? glChoices() : codeChoices();
  code.append(finder(choices, row.code, (item) => {
    if (item.glOnly) saveInvoice(row, { type_override: "General Ledger Only", gl_account: item.value });
    else saveInvoice(row, { type_override: "", cost_code: item.value, job: row.job_number, job_overridden: Boolean(row.job_number) });
  }));
  const total = document.createElement("td");
  total.className = "money";
  total.textContent = money(row.total);
  const amount = document.createElement("td");
  amount.className = "money";
  amount.textContent = money(row.outstanding);
  const status = document.createElement("td");
  status.className = "status";
  status.innerHTML = `<span class="badge ${row.ready ? "ok" : "warn"}">${row.ready ? "Ready" : "Needs coding"}</span>`;
  tr.append(twistCell, date, number, account, project, code, total, amount, status);
  return tr;
}

function itemRow(row) {
  const tr = document.createElement("tr");
  const cell = document.createElement("td");
  cell.colSpan = 9;
  if (!state.open.has(row.id)) { tr.hidden = true; return tr; }
  const table = document.createElement("table");
  table.className = "items";
  table.innerHTML = "<thead><tr><th>Item</th><th>Buyer</th><th>Qty</th><th class='money'>Price</th><th class='money'>Amount</th><th>Project</th><th>Code</th><th></th></tr></thead>";
  const body = document.createElement("tbody");
  row.lines.forEach((line) => {
    const lineRow = document.createElement("tr");
    const item = document.createElement("td");
    item.textContent = line.description;
    const meta = document.createElement("div");
    meta.className = "locked";
    if (line.sku) {
      const link = document.createElement("a");
      link.className = "item-link";
      link.href = `https://www.lowes.com/search?searchTerm=${encodeURIComponent(line.sku)}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = `Item number ${line.sku}`;
      meta.append(link);
    }
    item.append(meta);
    const buyer = document.createElement("td");
    buyer.textContent = row.buyer || "";
    const qty = document.createElement("td");
    qty.textContent = line.quantity;
    const price = document.createElement("td");
    price.className = "money";
    price.textContent = money(line.unit_price);
    const amount = document.createElement("td");
    amount.className = "money";
    amount.textContent = money(line.with_tax || line.extended);
    const project = document.createElement("td");
    const code = document.createElement("td");
    if (line.locked_gl_only) {
      project.textContent = "General ledger only";
      code.append(finder(glChoices(), line.gl_account, (item) => {
        saveLine(row, line, { type_override: "General Ledger Only", gl_account: item.value });
      }));
    } else if (line.transaction_type === "General Ledger Only") {
      project.append(finder(jobChoices(), "", (item) => {
        saveLine(row, line, { job_overridden: true, job: item.value, type_override: "", cost_code: "" });
      }));
      code.append(finder(glChoices(), line.gl_account, (item) => {
        saveLine(row, line, { type_override: "General Ledger Only", gl_account: item.value });
      }));
    } else {
      project.append(finder(jobChoices(), line.job, (item) => {
        saveLine(row, line, { job_overridden: true, job: item.value, cost_code: line.cost_code });
      }));
      code.append(finder(codeChoices(), line.cost_code, (item) => {
        if (item.glOnly) saveLine(row, line, { type_override: "General Ledger Only", gl_account: item.value });
        else saveLine(row, line, { type_override: "", cost_code: item.value, job_overridden: true, job: line.job });
      }));
    }
    const reset = document.createElement("td");
    if (!line.follows_invoice) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Use invoice code";
      button.onclick = () => saveLine(row, line, { clear: true });
      reset.append(button);
    }
    lineRow.append(item, buyer, qty, price, amount, project, code, reset);
    body.append(lineRow);
  });
  table.append(body);
  cell.append(table);
  tr.append(cell);
  return tr;
}

async function showLinks() {
  const body = await api("/api/accounts");
  state.accounts = body.accounts;
  main.replaceChildren();
  const intro = document.createElement("p");
  intro.className = "meta";
  intro.textContent = "Link each Lowe's account number to the name on the account and to a project. Pick a project, or type the job number if no lookup is set up.";
  const add = document.createElement("form");
  add.className = "add";
  add.innerHTML = `<input name="number" placeholder="Account or last 4" required><input name="label" placeholder="Account name"><button type="submit">Add account</button>`;
  add.onsubmit = (event) => {
    event.preventDefault();
    const data = new FormData(add);
    const digits = String(data.get("number") || "").replace(/\D/g, "");
    const last4 = digits.slice(-4);
    if (last4.length !== 4) return;
    const rows = state.accounts.filter((row) => row.last4 !== last4);
    const forced = Boolean(state.config.master_last4) && last4 === state.config.master_last4;
    const misc = Boolean(state.config.misc_last4) && last4 === state.config.misc_last4;
    rows.push({ last4, label: String(data.get("label") || ""), job_number: "", gl_only: forced || misc, forced_gl: forced, account_numbers: digits.length > 4 ? [digits] : [] });
    queue("/api/accounts", { accounts: rows });
    state.accounts = rows;
    showLinks();
  };
  const table = document.createElement("table");
  table.innerHTML = "<thead><tr><th>Last 4</th><th>Account number</th><th>Account name</th><th>Project</th><th>GL only</th><th></th></tr></thead>";
  const bodyEl = document.createElement("tbody");
  state.accounts.forEach((row) => {
    const tr = document.createElement("tr");
    if (!row.gl_only && !row.job_number) tr.classList.add("warn");
    const last = document.createElement("td");
    last.textContent = row.last4;
    const numbers = document.createElement("td");
    numbers.textContent = (row.account_numbers || []).join(", ");
    const name = document.createElement("td");
    const nameInput = document.createElement("input");
    nameInput.value = row.label || "";
    nameInput.onchange = () => { row.label = nameInput.value.trim(); queue("/api/accounts", { accounts: state.accounts }); };
    name.append(nameInput);
    const project = document.createElement("td");
    const misc = document.createElement("td");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = row.gl_only;
    box.disabled = Boolean(row.forced_gl);
    box.onchange = () => {
      row.gl_only = box.checked;
      if (box.checked) row.job_number = "";
      queue("/api/accounts", { accounts: state.accounts });
      showLinks();
    };
    misc.append(box);
    if (row.gl_only) project.textContent = "General ledger only";
    else project.append(finder(jobChoices(), row.job_number, (item) => {
      row.job_number = item.value;
      if (!row.label) row.label = item.label;
      queue("/api/accounts", { accounts: state.accounts });
      showLinks();
    }));
    const remove = document.createElement("td");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Remove";
    button.onclick = () => {
      state.accounts = state.accounts.filter((item) => item.last4 !== row.last4);
      queue("/api/accounts", { accounts: state.accounts });
      showLinks();
    };
    remove.append(button);
    tr.append(last, numbers, name, project, misc, remove);
    bodyEl.append(tr);
  });
  table.append(bodyEl);
  main.append(intro, add, table);
}

function payLabel(group) {
  if (group.gl_only) return group.label ? `General ledger · ${group.label}` : "General ledger only";
  return `${group.job_number} ${group.job_name}`.trim() || group.label || `Account …${group.last4}`;
}

function paidAccounts() {
  const map = state.workflow.paid_accounts || {};
  return new Set(map[state.due] || []);
}

function paidTotal(groups) {
  const marks = paidAccounts();
  return groups.reduce((sum, group) => sum + (marks.has(group.last4) ? Number(group.outstanding) || 0 : 0), 0);
}

function savePaidAccount(last4, checked) {
  const map = Object.assign({}, state.workflow.paid_accounts || {});
  const marks = new Set(map[state.due] || []);
  if (checked) marks.add(last4);
  else marks.delete(last4);
  map[state.due] = [...marks];
  state.workflow = Object.assign({}, state.workflow, { paid_accounts: map });
  queue("/api/workflow", {
    step: state.workflow.step || "pay",
    due: state.due,
    paid_at: state.workflow.paid_at || "",
    paid_accounts: map,
  });
}

function payModule(group, onPaid) {
  const label = payLabel(group);
  const collapsed = !state.payOpened.has(label);
  const paid = paidAccounts().has(group.last4);
  const section = document.createElement("section");
  section.className = "project ready" + (collapsed ? " collapsed" : "") + (paid ? " paid" : "");
  const head = document.createElement("div");
  head.className = "project-head";
  const mark = document.createElement("label");
  mark.className = "paid-mark";
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = paid;
  box.setAttribute("aria-label", `Mark ${label} paid`);
  mark.append(box);
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "project-toggle";
  toggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
  const twist = document.createElement("span");
  twist.className = "twist";
  twist.setAttribute("aria-hidden", "true");
  const name = document.createElement("span");
  name.className = "name";
  name.textContent = label;
  const count = document.createElement("span");
  count.className = "meta";
  count.textContent = group.count === 1 ? "1 invoice" : `${group.count} invoices`;
  const badge = document.createElement("span");
  badge.className = "badge ok";
  badge.textContent = paid ? "Paid" : "Ready";
  const sum = document.createElement("span");
  sum.className = "sum";
  sum.textContent = money(group.outstanding);
  toggle.append(twist, name, count, badge, sum);
  box.onchange = () => {
    const checked = box.checked;
    section.classList.toggle("paid", checked);
    badge.textContent = checked ? "Paid" : "Ready";
    savePaidAccount(group.last4, checked);
    if (onPaid) onPaid();
  };
  head.append(mark, toggle);
  const table = document.createElement("table");
  table.innerHTML = "<thead><tr><th>Date</th><th>Invoice</th><th class='money'>Amount</th></tr></thead>";
  const body = document.createElement("tbody");
  group.invoices.forEach((row) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${row.date}</td><td>${row.number}</td><td class="money">${money(row.outstanding)}</td>`;
    body.append(tr);
  });
  table.append(body);
  table.hidden = collapsed;
  const note = document.createElement("p");
  note.className = "meta";
  note.textContent = `Subtotal ${money(group.subtotal)} · Tax ${money(group.tax)} · Adjustments ${money(group.adjustments)}`;
  if (group.split) note.textContent += " Some items on this account are coded to a different project. The payment still goes to this Lowe's account.";
  note.hidden = collapsed;
  toggle.onclick = () => {
    const open = section.classList.contains("collapsed");
    section.classList.toggle("collapsed", !open);
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    table.hidden = !open;
    note.hidden = !open;
    if (open) state.payOpened.add(label);
    else state.payOpened.delete(label);
  };
  section.append(head, note, table);
  return section;
}

async function showPay(token) {
  const summary = await api("/api/summary");
  if (token !== state.renderToken) return;
  if (!state.payOpened) state.payOpened = new Set();
  main.replaceChildren();
  const lead = document.createElement("p");
  lead.className = "meta";
  lead.textContent = `Invoices due ${summary.due || state.due}. Each amount is what is still outstanding on that Lowe's account for this due date.`;
  const list = document.createElement("div");
  list.className = "projects";
  const groups = [...(summary.groups || [])].sort((a, b) => {
    const aLedger = a.gl_only || !a.job_number;
    const bLedger = b.gl_only || !b.job_number;
    if (aLedger !== bLedger) return aLedger ? 1 : -1;
    return String(a.job_number).padStart(8, "0").localeCompare(String(b.job_number).padStart(8, "0"));
  });
  const totals = document.createElement("div");
  totals.className = "pay-totals";
  const total = document.createElement("p");
  total.className = "pay-total";
  total.innerHTML = `<strong>Total to pay</strong> ${money(summary.outstanding)}`;
  const paidSum = document.createElement("p");
  paidSum.className = "pay-total";
  const refreshPaid = () => {
    paidSum.innerHTML = `<strong>Total paid</strong> ${money(paidTotal(groups))}`;
  };
  refreshPaid();
  groups.forEach((group) => list.append(payModule(group, refreshPaid)));
  totals.append(total, paidSum);
  const actions = document.createElement("div");
  actions.className = "actions";
  const back = document.createElement("button");
  back.type = "button";
  back.textContent = "Back to invoices";
  back.onclick = () => { location.hash = statementPath(); };
  const paid = document.createElement("button");
  paid.type = "button";
  paid.className = "primary";
  paid.textContent = "All invoices paid";
  paid.onclick = async () => {
    await flush();
    const body = await api("/api/workflow", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ step: "export", due: state.due, paid_at: new Date().toISOString() }),
    });
    state.workflow = body;
    location.hash = statementPath("export");
  };
  actions.append(back, paid);
  main.append(lead, list, totals, actions);
}

function paymentThursday(today) {
  const current = today || new Date();
  const fifteenth = new Date(current.getFullYear(), current.getMonth(), 15);
  let back = (fifteenth.getDay() + 7 - 4) % 7;
  if (back === 0) back = 7;
  const chosen = new Date(fifteenth);
  chosen.setDate(fifteenth.getDate() - back);
  const month = String(chosen.getMonth() + 1).padStart(2, "0");
  const day = String(chosen.getDate()).padStart(2, "0");
  return `${chosen.getFullYear()}-${month}-${day}`;
}

function showExport() {
  const ready = dueInvoices().filter((row) => row.ready);
  const lines = ready.reduce((sum, row) => sum + row.lines.length, 0);
  main.replaceChildren();
  const panel = document.createElement("section");
  panel.className = "panel";
  panel.innerHTML = `<h2>Export import workbook</h2>
    <p class="meta">${ready.length} Lowe's invoices due ${state.due}, ${lines} lines, entered as one vendor invoice per project and paid from cash account ${state.config.cash_account}. Each invoice has a distribution line per item. Vendor ${state.config.vendor}, terms ${state.config.payment_terms}, cost type Material, project cost account ${state.config.project_cost_account}, tax authority ${state.config.sales_tax_authority}.</p>
    <p class="meta">Export opens a Save As window so you can choose where the workbook goes.</p>`;
  const payDate = document.createElement("label");
  payDate.className = "due";
  payDate.append("Payment date");
  const dateInput = document.createElement("input");
  dateInput.type = "date";
  dateInput.id = "payment-date";
  dateInput.value = paymentThursday();
  payDate.append(dateInput);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "primary";
  button.textContent = "Export";
  button.onclick = async () => {
    const today = new Date().toISOString().slice(0, 10);
    const suggested = `Vendor Invoices ${state.statementName || ""} ${today}.xlsx`.replace(/\s+/g, " ").trim();
    let handle = null;
    if (window.showSaveFilePicker) {
      try {
        handle = await window.showSaveFilePicker({
          suggestedName: suggested,
          types: [{ description: "Excel workbook", accept: { "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": [".xlsx"] } }],
        });
      } catch (error) {
        if (error.name === "AbortError") return;
        handle = null;
      }
    }
    await flush();
    const headers = new Headers({ "Content-Type": "application/json" });
    if (state.statementId) headers.set("X-Statement", state.statementId);
    const response = await fetch("/api/export", {
      method: "POST",
      headers,
      body: JSON.stringify({ payment_date: dateInput.value }),
    });
    const body = await response.json();
    if (!body.ok) { setNotice(body.error || "Export did not write a file.", true); return; }
    const file = await fetch(body.download);
    const blob = await file.blob();
    const name = decodeURIComponent(body.download.split("/").pop());
    let how = "The file downloaded.";
    if (handle) {
      const writable = await handle.createWritable();
      await writable.write(blob);
      await writable.close();
      how = "Saved with the Save As window.";
    } else downloadBlob(blob, name);
    const skipped = (body.skipped || []).length;
    setNotice(`${how} ${body.written.length} project invoices in one file.` + (skipped ? ` ${skipped} were left out.` : ""));
  };
  const back = document.createElement("button");
  back.type = "button";
  back.textContent = "Back to pay summary";
  back.onclick = () => { location.hash = statementPath("pay"); };
  const actions = document.createElement("div");
  actions.className = "actions";
  actions.append(back, button);
  panel.append(payDate, actions);
  main.append(panel);
}

function downloadBlob(blob, name) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}

document.getElementById("clear-cache").onclick = async () => {
  if ((state.failed || state.pending.length) && !window.confirm("Changes have not saved. Clear the cache and reload anyway?")) return;
  try {
    if (window.caches) {
      const keys = await caches.keys();
      await Promise.all(keys.map((key) => caches.delete(key)));
    }
    if (navigator.serviceWorker) {
      const regs = await navigator.serviceWorker.getRegistrations();
      await Promise.all(regs.map((reg) => reg.unregister()));
    }
    await Promise.all(["/", "/static/app.js?v=31", "/static/app.css?v=31"].map((path) => fetch(path, { cache: "reload" })));
  } catch (error) {
    setNotice(error.message, true);
  }
  const next = new URL(location.href);
  next.searchParams.set("fresh", String(Date.now()));
  location.replace(next.toString());
};

document.getElementById("refresh-lookup").onclick = async () => {
  setNotice("Loading projects…");
  await api("/api/lookup/refresh", { method: "POST" });
  await loadLookup();
  if (state.loadedId) {
    const id = state.loadedId;
    state.loadedId = "";
    await openStatement(id);
  }
  setNotice("");
  render();
};

window.addEventListener("hashchange", () => { render(); });
render().catch((error) => setNotice(error.message, true));
loadLookup().then(() => render()).catch((error) => setNotice(error.message, true));
