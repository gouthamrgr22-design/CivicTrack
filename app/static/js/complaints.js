
/*
 * CivicTrack V4
 * Community Complaints
 * Fetches public complaint records from the existing API.
 */

const complaintList = document.querySelector("#complaint-list");
const searchInput = document.querySelector("#complaint-search");
const statusFilter = document.querySelector("#status-filter");
const departmentFilter = document.querySelector("#department-filter");
const categoryFilter = document.querySelector("#category-filter");
const countLabel = document.querySelector("#complaints-count");
const refreshButton = document.querySelector("#refresh-complaints");
const fitMapButton = document.querySelector("#fit-map-bounds");

let complaints = [];
const trackingCache = new Map();

const ACTIVITY_LABELS = {
    submitted: "Submitted",
    approve: "Approve",
    reject: "Reject",
    take: "Take",
    update: "Update",
    resolve: "Resolve"
};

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

async function loadTracking(reference) {
    if (!trackingCache.has(reference)) {
        trackingCache.set(
            reference,
            (async () => {
                const response = await fetch(
                    `/api/complaints/${encodeURIComponent(reference)}/tracking`,
                    { cache: "no-store" }
                );

                const data = await response.json().catch(() => ({}));

                if (!response.ok) {
                    throw new Error(
                        data.error || `Server returned HTTP ${response.status}`
                    );
                }

                if (!Array.isArray(data.updates)) {
                    throw new Error("Invalid activity history received.");
                }

                return data;
            })().catch(error => {
                trackingCache.delete(reference);
                throw error;
            })
        );
    }

    return trackingCache.get(reference);
}

function renderActivity(container, updates) {
    container.replaceChildren();

    const heading = document.createElement("h4");
    heading.className = "activity-title";
    heading.textContent = "Complaint Activity History";
    container.appendChild(heading);

    if (!updates.length) {
        const empty = document.createElement("p");
        empty.className = "activity-state";
        empty.textContent = "No activity has been recorded for this complaint yet.";
        container.appendChild(empty);
        return;
    }

    // Public tracking already returns oldest-first; sorting keeps the
    // timeline chronological even if records share/arrive out of order.
    const ordered = [...updates].sort((a, b) =>
        String(a.created_at || "").localeCompare(String(b.created_at || ""))
    );

    const list = document.createElement("div");
    list.className = "activity-list";

    for (const update of ordered) {
        const event = document.createElement("article");
        event.className = "activity-event";

        const top = document.createElement("div");
        top.className = "activity-event-top";

        const action = document.createElement("strong");
        action.className = "activity-action";
        const key = String(update.action || "").toLowerCase();
        action.textContent =
            ACTIVITY_LABELS[key] || (key ? key.toUpperCase() : "Activity");

        const time = document.createElement("time");
        time.className = "activity-time";
        time.textContent = formatDate(update.created_at);

        top.append(action, time);
        event.appendChild(top);

        if (update.message) {
            const message = document.createElement("p");
            message.className = "activity-message";
            message.textContent = update.message;
            event.appendChild(message);
        }

        const actor = document.createElement("small");
        actor.className = "activity-actor";
        actor.textContent = `Recorded by: ${update.actor_name || "CivicTrack"}`;
        event.appendChild(actor);

        list.appendChild(event);
    }

    container.appendChild(list);
}

async function loadActivity(container, reference) {
    // Expanding/collapsing or refreshing must not duplicate requests or
    // timeline entries for the same complaint.
    if (
        container.dataset.state === "loading" ||
        container.dataset.state === "loaded"
    ) {
        return;
    }

    container.dataset.state = "loading";
    container.replaceChildren();

    const loading = document.createElement("p");
    loading.className = "activity-state";
    loading.textContent = "Loading activity history…";
    container.appendChild(loading);

    try {
        const data = await loadTracking(reference);
        renderActivity(container, data.updates);
        container.dataset.state = "loaded";
    } catch (error) {
        container.dataset.state = "error";
        container.replaceChildren();

        const failure = document.createElement("p");
        failure.className = "activity-state error";
        failure.textContent =
            `Could not load activity history: ${error.message}`;
        container.appendChild(failure);
    }
}

function populateFilter(select, values, allLabel) {
    if (!select) return;

    const current = select.value;

    const unique = Array.from(
        new Set(values.filter(Boolean).map(String))
    ).sort((a, b) => a.localeCompare(b));

    select.replaceChildren();

    const allOption = document.createElement("option");
    allOption.value = "all";
    allOption.textContent = allLabel;
    select.appendChild(allOption);

    for (const value of unique) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = value;
        select.appendChild(option);
    }

    if (Array.from(select.options).some(option => option.value === current)) {
        select.value = current;
    }
}

function renderComplaints() {
    const search = searchInput.value.trim().toLowerCase();
    const selectedStatus = statusFilter.value;
    const selectedDepartment = departmentFilter
        ? departmentFilter.value
        : "all";
    const selectedCategory = categoryFilter
        ? categoryFilter.value
        : "all";

    const filterApi = window.CivicTrackComplaintFilters;

    const filters = {
        search,
        status: selectedStatus,
        department: selectedDepartment,
        category: selectedCategory
    };

    // complaint-filters.js is loaded before this script; the fallback
    // keeps the list usable if it ever fails to load.
    const filtered = filterApi
        ? filterApi.filterComplaints(complaints, filters)
        : complaints.filter(complaint =>
            String(complaint.reference || "")
                .toLowerCase()
                .includes(search)
        );

    countLabel.textContent =
        `Showing ${filtered.length} of ${complaints.length} complaints`;

    // Keep the Leaflet display map in sync with the same
    // search/status filters that produce this list. Complaints
    // without valid coordinates stay in the list only.
    if (window.CivicTrackComplaintsMap) {
        window.CivicTrackComplaintsMap.setComplaints(filtered);
    }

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
            <article class="complaint-card" id="complaint-${Number(complaint.id)}">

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

                    ${window.CivicTrackEvidence
                        ? window.CivicTrackEvidence.galleryHTML(complaint, true)
                        : ""}

                    <div
                        class="complaint-activity"
                        data-activity-reference="${reference}"
                    >
                        <p class="activity-state">
                            Expand the timeline to load activity history.
                        </p>
                    </div>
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

        populateFilter(
            departmentFilter,
            complaints.map(complaint => complaint.department),
            "All departments"
        );

        populateFilter(
            categoryFilter,
            complaints.map(complaint => complaint.category),
            "All categories"
        );

        renderComplaints();

    } catch (error) {
        console.error("CivicTrack complaints error:", error);

        countLabel.textContent = "Unable to load complaints.";

        if (window.CivicTrackComplaintsMap) {
            window.CivicTrackComplaintsMap.setComplaints([]);
        }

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

if (departmentFilter) {
    departmentFilter.addEventListener("change", renderComplaints);
}

if (categoryFilter) {
    categoryFilter.addEventListener("change", renderComplaints);
}

refreshButton.addEventListener("click", loadComplaints);

if (fitMapButton) {
    fitMapButton.addEventListener("click", () => {
        if (
            window.CivicTrackComplaintsMap &&
            typeof window.CivicTrackComplaintsMap.fitBounds === "function"
        ) {
            window.CivicTrackComplaintsMap.fitBounds();
        }
    });
}

// "View complaint details" links inside map popups open the matching
// complaint card in the list below (the map never carries extra data).
document.addEventListener("click", event => {
    const link = event.target.closest(
        ".ct-popup-link[data-complaint-id]"
    );

    if (!link) return;

    event.preventDefault();

    const id = Number(link.dataset.complaintId);
    const details = document.querySelector(`#details-${id}`);
    const card = document.querySelector(`#complaint-${id}`);

    if (!details || !card) return;

    if (details.hidden) {
        details.hidden = false;

        const button = card.querySelector("[data-complaint-id]");
        if (button) {
            button.setAttribute("aria-expanded", "true");
            button.textContent = "Hide details";

            const activity = details.querySelector(
                "[data-activity-reference]"
            );
            if (activity) {
                loadActivity(
                    activity,
                    activity.dataset.activityReference
                );
            }
        }
    }

    card.scrollIntoView({ behavior: "smooth", block: "start" });
});

complaintList.addEventListener("click", event => {
    const button = event.target.closest("[data-complaint-id]");

    if (!button) return;

    const id = Number(button.dataset.complaintId);
    const details = document.querySelector(`#details-${id}`);

    if (!details) return;

    const wasHidden = details.hidden;
    details.hidden = !details.hidden;

    button.setAttribute("aria-expanded", String(!details.hidden));
    button.textContent = details.hidden
        ? "View more details"
        : "Hide details";

    if (wasHidden && !details.hidden) {
        const activity = details.querySelector("[data-activity-reference]");

        if (activity) {
            loadActivity(activity, activity.dataset.activityReference);
        }
    }
});

document.addEventListener("DOMContentLoaded", loadComplaints);

