const form = document.getElementById("upload-form");
const fileInput = document.getElementById("csv-file");
const uploadBtn = document.getElementById("upload-btn");
const refreshBtn = document.getElementById("refresh-btn");
const errorBox = document.getElementById("error-box");
const summaryBox = document.getElementById("summary-box");
const rowErrorsWrap = document.getElementById("row-errors-wrap");
const rowErrorsList = document.getElementById("row-errors");
const ticketsBody = document.getElementById("tickets-body");
const ticketTotal = document.getElementById("ticket-total");

function showError(message) {
  errorBox.textContent = message;
  errorBox.classList.remove("hidden");
}

function clearError() {
  errorBox.textContent = "";
  errorBox.classList.add("hidden");
}

function formatDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

function renderSummary(data) {
  document.getElementById("m-total").textContent = data.total_rows;
  document.getElementById("m-inserted").textContent = data.inserted;
  document.getElementById("m-updated").textContent = data.updated;
  document.getElementById("m-unchanged").textContent = data.unchanged;
  document.getElementById("m-invalid").textContent = data.skipped_invalid;
  document.getElementById("m-dupes").textContent = data.skipped_duplicate_in_file;
  summaryBox.classList.remove("hidden");

  rowErrorsList.innerHTML = "";
  if (data.errors && data.errors.length > 0) {
    for (const err of data.errors) {
      const li = document.createElement("li");
      const idPart = err.ticket_id ? ` (${err.ticket_id})` : "";
      li.textContent = `Row ${err.row}${idPart}: ${err.reason}`;
      rowErrorsList.appendChild(li);
    }
    if (data.errors_truncated) {
      const li = document.createElement("li");
      li.textContent = "More invalid rows were skipped (showing first 20).";
      rowErrorsList.appendChild(li);
    }
    rowErrorsWrap.classList.remove("hidden");
  } else {
    rowErrorsWrap.classList.add("hidden");
  }
}

function createCell(text) {
  const td = document.createElement("td");
  td.textContent = text;
  return td;
}

async function loadTickets() {
  try {
    const res = await fetch("/api/tickets?limit=50");
    if (!res.ok) return;
    const data = await res.json();
    ticketTotal.textContent = data.total;
    ticketsBody.innerHTML = "";

    if (!data.tickets || data.tickets.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty";
      td.textContent = "No tickets uploaded yet.";
      tr.appendChild(td);
      ticketsBody.appendChild(tr);
      return;
    }

    for (const t of data.tickets) {
      const tr = document.createElement("tr");
      tr.appendChild(createCell(t.ticket_id));
      tr.appendChild(createCell(formatDate(t.created_at)));
      tr.appendChild(createCell(formatDate(t.resolved_at)));
      tr.appendChild(createCell(t.category || "—"));
      tr.appendChild(createCell(t.priority || "—"));
      tr.appendChild(createCell(t.subject));
      ticketsBody.appendChild(tr);
    }
  } catch (_err) {
    // Keep UI usable even if background refresh fails momentarily.
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();

  const file = fileInput.files[0];
  if (!file) {
    showError("Please choose a CSV file first.");
    return;
  }

  uploadBtn.disabled = true;
  uploadBtn.textContent = "Uploading…";

  try {
    const formData = new FormData();
    formData.append("file", file);

    const res = await fetch("/api/tickets/upload", {
      method: "POST",
      body: formData,
    });

    const data = await res.json();
    if (!res.ok) {
      showError(data.detail || "Upload failed.");
      return;
    }

    renderSummary(data);
    await loadTickets();
  } catch (_err) {
    showError("Could not reach the server. Is the app running?");
  } finally {
    uploadBtn.disabled = false;
    uploadBtn.textContent = "Upload CSV";
  }
});

refreshBtn.addEventListener("click", loadTickets);
loadTickets();
