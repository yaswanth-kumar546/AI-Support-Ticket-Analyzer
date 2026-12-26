const $ = (id) => document.getElementById(id);

const PAGE_SIZE = 50; // rows shown at a time
const API_LIMIT = 200; // most rows the API returns per request
const MAX_TICKETS = 5000; // stop loading here so the browser stays fast
const PRIORITY_ORDER = ["critical", "urgent", "high", "medium", "normal", "low"];

let tickets = [];
let totalStored = 0;
let activeCategory = null;
let visibleCount = PAGE_SIZE;

/* ---------- Helpers ---------- */

// SQLite returns dates without a timezone. They are UTC, so say so;
// otherwise the browser reads them as local time and shifts them.
function parseUtc(iso) {
  if (!iso) return null;
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(iso);
  const date = new Date(hasZone ? iso : `${iso}Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

function formatDuration(ms) {
  const minutes = Math.max(0, Math.round(ms / 60000));
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 48 * 60) {
    const rest = minutes % 60;
    return `${Math.floor(minutes / 60)} h${rest ? ` ${rest} min` : ""}`;
  }
  return `${Math.floor(minutes / 1440)} days`;
}

function plural(count, word) {
  return `${count.toLocaleString("en")} ${word}${count === 1 ? "" : "s"}`;
}

function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function priorityRank(name) {
  const rank = PRIORITY_ORDER.indexOf(name.toLowerCase());
  return rank === -1 ? PRIORITY_ORDER.length : rank;
}

// textContent keeps uploaded text from ever running as HTML.
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/* ---------- Loading ---------- */

function prepare(raw) {
  const created = parseUtc(raw.created_at);
  const resolved = parseUtc(raw.resolved_at);
  return {
    ...raw,
    created,
    category: raw.category || "No category",
    priority: raw.priority || "Not set",
    isOpen: !resolved,
    wait: created ? (resolved || new Date()) - created : 0,
  };
}

async function loadTickets() {
  try {
    const loaded = [];
    let total = 0;
    do {
      const res = await fetch(`/api/tickets?limit=${API_LIMIT}&offset=${loaded.length}`);
      if (!res.ok) throw new Error(`Server returned ${res.status}`);
      const data = await res.json();
      total = data.total;
      if (!data.tickets.length) break;
      loaded.push(...data.tickets);
    } while (loaded.length < total && loaded.length < MAX_TICKETS);

    tickets = loaded.map(prepare);
    totalStored = total;
    if (!tickets.some((t) => t.category === activeCategory)) activeCategory = null;
    renderPriorityOptions();
    render();
  } catch (_err) {
    $("headline").textContent = "Tickets could not be loaded";
    $("subline").textContent = "Check that the app is still running, then reload this page.";
  }
}

/* ---------- Drawing the page ---------- */

function renderOverview() {
  if (!tickets.length) {
    $("headline").textContent = "No tickets yet";
    $("subline").textContent = "Upload a CSV file to see what is open and how long tickets take to resolve.";
    return;
  }
  const open = tickets.filter((t) => t.isOpen);
  const typical = median(tickets.filter((t) => !t.isOpen).map((t) => t.wait));

  $("headline").textContent = open.length
    ? `${plural(open.length, "ticket")} still open`
    : "Every ticket is resolved";

  const parts = [
    totalStored > tickets.length
      ? `Showing the newest ${tickets.length.toLocaleString("en")} of ${plural(totalStored, "ticket")}.`
      : `${plural(tickets.length, "ticket")} in total.`,
  ];
  if (typical !== null) parts.push(`Half of the resolved tickets were closed within ${formatDuration(typical)}.`);
  if (open.length) {
    parts.push(`The oldest open ticket has waited ${formatDuration(Math.max(...open.map((t) => t.wait)))}.`);
  }
  $("subline").textContent = parts.join(" ");
}

function renderCategories() {
  const counts = new Map();
  for (const t of tickets) counts.set(t.category, (counts.get(t.category) || 0) + 1);
  const sorted = [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const largest = sorted.length ? sorted[0][1] : 1;

  $("category-section").hidden = !sorted.length;
  $("categories").replaceChildren(
    ...sorted.map(([name, count]) => {
      const button = el("button", "category");
      button.type = "button";
      button.setAttribute("aria-pressed", String(name === activeCategory));
      const track = el("span", "track");
      const fill = el("span", "fill");
      fill.style.width = `${(count / largest) * 100}%`;
      track.append(fill);
      button.append(el("span", "name", name), el("span", "", String(count)), track);
      button.addEventListener("click", () => {
        activeCategory = activeCategory === name ? null : name;
        visibleCount = PAGE_SIZE;
        for (const other of $("categories").children) other.setAttribute("aria-pressed", "false");
        button.setAttribute("aria-pressed", String(activeCategory === name));
        renderList();
      });
      return button;
    })
  );
}

function renderPriorityOptions() {
  const select = $("priority");
  const previous = select.value;
  const names = [...new Set(tickets.map((t) => t.priority))].sort(
    (a, b) => priorityRank(a) - priorityRank(b) || a.localeCompare(b)
  );
  select.replaceChildren(new Option("Any priority", ""), ...names.map((name) => new Option(name, name)));
  select.value = names.includes(previous) ? previous : "";
}

function filteredTickets() {
  const query = $("search").value.trim().toLowerCase();
  const status = $("status").value;
  const priority = $("priority").value;

  const result = tickets.filter(
    (t) =>
      (!activeCategory || t.category === activeCategory) &&
      (status === "all" || t.isOpen === (status === "open")) &&
      (!priority || t.priority === priority) &&
      (!query || `${t.ticket_id} ${t.subject} ${t.description}`.toLowerCase().includes(query))
  );

  if ($("sort").value === "priority") result.sort((a, b) => priorityRank(a.priority) - priorityRank(b.priority));
  if ($("sort").value === "longest") result.sort((a, b) => b.wait - a.wait);
  return result;
}

function ticketRow(t, longestResolved) {
  const item = el("details", "ticket");
  const row = el("summary", "row");

  const title = el("span");
  title.append(el("span", "subject", t.subject), el("span", "meta", `${t.ticket_id}, ${t.category}`));

  const rank = priorityRank(t.priority);
  const level = el("span", `level${rank <= 2 ? " high" : ""}${rank === 5 ? " low" : ""}`, t.priority);

  const opened = el("span", "opened", t.created
    ? t.created.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" })
    : "Unknown");
  if (t.created) opened.append(el("small", "", t.created.toISOString().slice(11, 16)));

  const wait = el("span", `wait${t.isOpen ? " is-open" : ""}`);
  const bar = el("span", "bar");
  bar.style.width = t.isOpen ? "100%" : `${(t.wait / (longestResolved || 1)) * 100}%`;
  wait.append(el("span", "label", t.isOpen ? `Open for ${formatDuration(t.wait)}` : formatDuration(t.wait)), bar);

  row.append(title, level, opened, wait);
  item.append(row, el("p", "description", t.description));
  return item;
}

function renderList() {
  const matches = filteredTickets();
  const longestResolved = Math.max(0, ...tickets.filter((t) => !t.isOpen).map((t) => t.wait));

  $("tools").hidden = !tickets.length;
  $("list-head").hidden = !matches.length;
  $("more-btn").hidden = matches.length <= visibleCount;

  if (tickets.length && !matches.length) {
    $("tickets").replaceChildren(el("p", "empty", "No tickets match. Clear the search or change a filter."));
    return;
  }
  $("tickets").replaceChildren(...matches.slice(0, visibleCount).map((t) => ticketRow(t, longestResolved)));
}

function render() {
  renderOverview();
  renderCategories();
  renderList();
}

/* ---------- Uploading ---------- */

function showError(message) {
  $("summary-box").hidden = true;
  $("error-box").textContent = message;
  $("error-box").hidden = false;
}

function showSummary(data) {
  $("error-box").hidden = true;
  $("summary-title").textContent = `${plural(data.total_rows, "row")} read`;

  const parts = [];
  if (data.inserted) parts.push(`${data.inserted} added`);
  if (data.updated) parts.push(`${data.updated} updated`);
  if (data.unchanged) parts.push(`${data.unchanged} already up to date`);
  if (data.skipped_invalid) parts.push(`${data.skipped_invalid} skipped`);
  if (data.skipped_duplicate_in_file) parts.push(`${data.skipped_duplicate_in_file} repeated in the file`);
  $("summary-text").textContent = parts.length ? `${parts.join(", ")}.` : "The file has no tickets in it.";

  const messages = (data.errors || []).map(
    (err) => `Row ${err.row}${err.ticket_id ? ` (${err.ticket_id})` : ""}: ${err.reason}`
  );
  if (data.errors_truncated) messages.push("More rows were skipped. The first 20 are listed.");
  $("row-errors").replaceChildren(...messages.map((message) => el("li", "", message)));
  $("row-errors").hidden = !messages.length;
  $("summary-box").hidden = false;
}

function showFileName() {
  const file = $("csv-file").files[0];
  $("file-name").textContent = file ? file.name : "Choose a CSV file";
  $("file-hint").textContent = file ? "Ready to upload" : "or drop it here, up to 5 MB";
}

$("upload-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = $("csv-file").files[0];
  if (!file) {
    showError("Choose a CSV file first.");
    return;
  }

  $("upload-btn").disabled = true;
  $("upload-btn").textContent = "Uploading";
  try {
    const body = new FormData();
    body.append("file", file);
    const res = await fetch("/api/tickets/upload", { method: "POST", body });
    const data = await res.json();
    if (!res.ok) {
      showError(typeof data.detail === "string" ? data.detail : "The file could not be uploaded.");
      return;
    }
    showSummary(data);
    $("file-hint").textContent = "Uploaded. Choose another file to replace it";
    await loadTickets();
  } catch (_err) {
    showError("The server did not respond. Check that the app is still running.");
  } finally {
    $("upload-btn").disabled = false;
    $("upload-btn").textContent = "Upload tickets";
  }
});

$("csv-file").addEventListener("change", showFileName);
for (const type of ["dragenter", "dragover"]) {
  $("drop-zone").addEventListener(type, (event) => {
    event.preventDefault();
    $("drop-zone").classList.add("over");
  });
}
for (const type of ["dragleave", "drop"]) {
  $("drop-zone").addEventListener(type, () => $("drop-zone").classList.remove("over"));
}
$("drop-zone").addEventListener("drop", (event) => {
  event.preventDefault();
  if (!event.dataTransfer.files.length) return;
  $("csv-file").files = event.dataTransfer.files;
  showFileName();
});

/* ---------- Filters ---------- */

for (const id of ["search", "status", "priority", "sort"]) {
  $(id).addEventListener("input", () => {
    visibleCount = PAGE_SIZE;
    renderList();
  });
}
$("more-btn").addEventListener("click", () => {
  visibleCount += PAGE_SIZE;
  renderList();
});

loadTickets();
