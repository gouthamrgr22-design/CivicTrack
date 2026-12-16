
/*
 * CivicTrack V4
 * Community Complaints
 * Fetches public complaint records from the existing API.
 */

const complaintList = document.querySelector("#complaint-list");
const searchInput = document.querySelector("#complaint-search");
const statusFilter = document.querySelector("#status-filter");
const countLabel = document.querySelector("#complaints-count");
const refreshButton = document.querySelector("#refresh-complaints");

let complaints = [];

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, character => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;"
    })[character]);
}

function statusClass(status) {
    return "status-" + String(status)
        .toLowerCase()
        .replace(/\s+/g, "-");
}

function formatDate(value) {
    if (!value) return "Date unavailable";

    const date = new Date(value.replace(" ", "T"));

    if (Number.isNaN(date.getTime())) return value;

    return date.toLocaleString();
}

function renderComplaints() {
    const search = searchInput.value.trim().toLowerCase();
    const selectedStatus = statusFilter.value;

    const filtered = complaints.filter(complaint => {
        const searchableText = [
            complaint.reference,
            complaint.title,
            complaint.category,
            complaint.location,
            complaint.description,
            complaint.department
        ].join(" ").toLowerCase();

        const matchesSearch = searchableText.includes(search);

        const matchesStatus =
            selectedStatus === "all" ||
            complaint.status === selectedStatus;

        return matchesSearch && matchesStatus;
    });

    countLabel.textContent =
        `Showing ${filtered.length} of ${complaints.length} complaints`;

    if (filtered.length === 0) {
        complaintList.innerHTML = `
            <div class="panel complaints-empty">
                <h3>No complaints found</h3>
                <p>Try changing your search or status filter.</p>
            </div>
        `;
        return;
    }

    complaintList.innerHTML = filtered.map(complaint => {
        const status = escapeHTML(complaint.status);
        const reference = escapeHTML(complaint.reference);

        return `
            <article class="complaint-card">

                <div class="complaint-card-top">
                    <div>
                        <span class="complaint-reference">
                            ${reference}
                        </span>

                        <h3>${escapeHTML(complaint.title)}</h3>
                    </div>

                    <span class="status-badge ${statusClass(status)}">
                        ${status}
                    </span>
                </div>

                <div class="complaint-meta">
                    <span>Category: ${escapeHTML(complaint.category)}</span>
                    <span>Department: ${escapeHTML(complaint.department)}</span>
                    <span>Location: ${escapeHTML(complaint.location)}</span>
                    <span>Reported: ${escapeHTML(formatDate(complaint.created_at))}</span>
                </div>

                <p class="complaint-description">
                    ${escapeHTML(complaint.description)}
                </p>

                <button
                    type="button"
                    class="details-button"
                    data-complaint-id="${Number(complaint.id)}"
                    aria-expanded="false"
                >
                    View more details
                </button>

                <div
                    class="complaint-details"
                    id="details-${Number(complaint.id)}"
                    hidden
                >
                    <p>
                        <strong>Review status:</strong>
                        ${escapeHTML(complaint.review_status)}
                    </p>

                    <p>
                        <strong>Last updated:</strong>
                        ${escapeHTML(formatDate(complaint.updated_at))}
                    </p>

                    ${complaint.resolution_note ? `
                        <p>
                            <strong>Resolution note:</strong>
                            ${escapeHTML(complaint.resolution_note)}
                        </p>
                    ` : ""}

                    ${complaint.rejection_reason ? `
                        <p>
                            <strong>Reason:</strong>
                            ${escapeHTML(complaint.rejection_reason)}
                        </p>
                    ` : ""}
                </div>

            </article>
        `;
    }).join("");
}

async function loadComplaints() {
    refreshButton.disabled = true;
    refreshButton.textContent = "Loading...";

    try {
        const response = await fetch("/api/complaints", {
            cache: "no-store"
        });

        if (!response.ok) {
            throw new Error(`Server returned HTTP ${response.status}`);
        }

        const data = await response.json();

        if (!Array.isArray(data.complaints)) {
            throw new Error("Invalid complaints data received.");
        }

        complaints = data.complaints;
        renderComplaints();

    } catch (error) {
        console.error("CivicTrack complaints error:", error);

        countLabel.textContent = "Unable to load complaints.";

        complaintList.innerHTML = `
            <div class="panel complaints-empty" role="alert">
                <h3>Unable to load community records</h3>
                <p>${escapeHTML(error.message)}</p>
                <p>Please check the server and try again.</p>
            </div>
        `;

    } finally {
        refreshButton.disabled = false;
        refreshButton.textContent = "Refresh";
    }
}

searchInput.addEventListener("input", renderComplaints);
statusFilter.addEventListener("change", renderComplaints);
refreshButton.addEventListener("click", loadComplaints);

complaintList.addEventListener("click", event => {
    const button = event.target.closest("[data-complaint-id]");

    if (!button) return;

    const id = Number(button.dataset.complaintId);
    const details = document.querySelector(`#details-${id}`);

    if (!details) return;

    details.hidden = !details.hidden;

    button.setAttribute("aria-expanded", String(!details.hidden));
    button.textContent = details.hidden
        ? "View more details"
        : "Hide details";
});

document.addEventListener("DOMContentLoaded", loadComplaints);

