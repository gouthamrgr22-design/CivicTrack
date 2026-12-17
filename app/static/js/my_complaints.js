"use strict";

/* CivicTrack private citizen complaint history.
 * Ownership is enforced by the backend (/api/my/complaints only
 * returns records linked to the authenticated session user). */

const accountName = document.querySelector("#my-account-name");
const accountMeta = document.querySelector("#my-account-meta");
const messageBox = document.querySelector("#my-history-message");
const complaintList = document.querySelector("#my-complaint-list");
const logoutButton = document.querySelector("#my-history-logout");

const activityCache = new Map();

const ACTIVITY_LABELS = {
    submitted: "Submitted",
    approve: "Approve",
    reject: "Reject",
    take: "Take",
    update: "Update",
    resolve: "Resolve"
};

function showMessage(message, type = "") {
    messageBox.textContent = message;
    messageBox.dataset.type = type;
}

function textElement(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
}

function formatDate(value) {
    if (!value) return "—";
    const date = new Date(String(value).replace(" ", "T") + "Z");
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString();
}

async function loadPrivateActivity(complaintId) {
    if (!activityCache.has(complaintId)) {
        activityCache.set(
            complaintId,
            (async () => {
                const response = await fetch(
                    `/api/my/complaints/${Number(complaintId)}`,
                    {
                        credentials: "same-origin",
                        cache: "no-store",
                    }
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

                return data.updates;
            })().catch(error => {
                activityCache.delete(complaintId);
                throw error;
            })
        );
    }

    return activityCache.get(complaintId);
}

function renderActivity(container, updates) {
    container.replaceChildren();

    const heading = textElement("h3", "activity-title", "Complaint Activity History");
    container.appendChild(heading);

    if (!updates.length) {
        container.appendChild(
            textElement(
                "p",
                "activity-state",
                "No activity has been recorded for this complaint yet."
            )
        );
        return;
    }

    const ordered = [...updates].sort((a, b) =>
        String(a.created_at || "").localeCompare(String(b.created_at || ""))
    );

    const list = textElement("div", "activity-list");

    for (const update of ordered) {
        const event = textElement("article", "activity-event");
        const top = textElement("div", "activity-event-top");
        const key = String(update.action || "").toLowerCase();

        top.appendChild(
            textElement(
                "strong",
                "activity-action",
                ACTIVITY_LABELS[key] || (key ? key.toUpperCase() : "Activity")
            )
        );
        top.appendChild(
            textElement("time", "activity-time", formatDate(update.created_at))
        );
        event.appendChild(top);

        if (update.message) {
            event.appendChild(
                textElement("p", "activity-message", update.message)
            );
        }

        event.appendChild(
            textElement(
                "small",
                "activity-actor",
                `Recorded by: ${update.actor_name || "CivicTrack"}`
            )
        );

        list.appendChild(event);
    }

    container.appendChild(list);
}

async function showActivity(container, complaintId) {
    if (
        container.dataset.state === "loading" ||
        container.dataset.state === "loaded"
    ) {
        return;
    }

    container.dataset.state = "loading";
    container.replaceChildren(
        textElement("p", "activity-state", "Loading activity history…")
    );

    try {
        const updates = await loadPrivateActivity(complaintId);
        renderActivity(container, updates);
        container.dataset.state = "loaded";
    } catch (error) {
        container.dataset.state = "error";
        container.replaceChildren(
            textElement(
                "p",
                "activity-state error",
                `Could not load activity history: ${error.message}`
            )
        );
    }
}

function renderComplaints(complaints) {
    complaintList.replaceChildren();

    if (!complaints.length) {
        complaintList.appendChild(
            textElement(
                "div",
                "my-empty-state",
                "You have not submitted any complaints while signed in."
            )
        );
        return;
    }

    for (const complaint of complaints) {
        const card = textElement("article", "my-complaint-card");
        const top = document.createElement("div");
        top.style.display = "flex";
        top.style.flexWrap = "wrap";
        top.style.justifyContent = "space-between";
        top.style.gap = "10px";

        top.appendChild(
            textElement("span", "my-complaint-ref", complaint.reference || "—")
        );
        top.appendChild(
            textElement("span", "my-status-badge", complaint.status || "—")
        );
        card.appendChild(top);

        card.appendChild(
            textElement("h2", "", complaint.title || "Untitled complaint")
        );

        const meta = textElement("div", "my-complaint-meta");
        meta.appendChild(
            document.createTextNode(
                `Category: ${complaint.category || "—"}`
            )
        );
        meta.appendChild(
            document.createTextNode(
                `Location: ${complaint.location || "—"}`
            )
        );
        meta.appendChild(
            document.createTextNode(
                `Department: ${complaint.department || "—"}`
            )
        );
        meta.appendChild(
            document.createTextNode(
                `Submitted: ${formatDate(complaint.created_at)}`
            )
        );
        card.appendChild(meta);

        card.appendChild(
            textElement(
                "p",
                "my-complaint-description",
                complaint.description || ""
            )
        );

        if (window.CivicTrackEvidence) {
            const gallery = textElement("div", "evidence-slot");
            gallery.innerHTML =
                window.CivicTrackEvidence.galleryHTML(complaint);
            if (gallery.innerHTML) card.appendChild(gallery);
        }

        const detailsButton = textElement(
            "button",
            "my-details-button",
            "View details & activity"
        );
        detailsButton.type = "button";
        detailsButton.dataset.complaintId = String(Number(complaint.id));
        detailsButton.setAttribute("aria-expanded", "false");
        card.appendChild(detailsButton);

        const details = textElement("div", "my-complaint-details");
        details.id = `my-details-${Number(complaint.id)}`;
        details.hidden = true;

        details.appendChild(
            textElement(
                "p",
                "",
                `Review status: ${complaint.review_status || "—"}`
            )
        );
        details.appendChild(
            textElement(
                "p",
                "",
                `Last updated: ${formatDate(complaint.updated_at)}`
            )
        );
        if (complaint.resolution_note) {
            details.appendChild(
                textElement(
                    "p",
                    "",
                    `Resolution note: ${complaint.resolution_note}`
                )
            );
        }
        if (complaint.rejection_reason) {
            details.appendChild(
                textElement(
                    "p",
                    "",
                    `Reason: ${complaint.rejection_reason}`
                )
            );
        }
        if (!(complaint.images && complaint.images.length)) {
            details.appendChild(
                textElement(
                    "p",
                    "evidence-empty",
                    "No evidence photos were attached."
                )
            );
        }

        const activity = textElement("div", "complaint-activity");
        activity.dataset.complaintId = String(Number(complaint.id));
        activity.appendChild(
            textElement(
                "p",
                "activity-state",
                "Open details to load activity history."
            )
        );
        details.appendChild(activity);
        card.appendChild(details);

        complaintList.appendChild(card);
    }
}

async function loadIdentity() {
    const response = await fetch("/api/auth/me", {
        credentials: "same-origin",
        cache: "no-store",
    });

    if (response.status === 401) {
        window.location.assign("/login");
        return null;
    }

    const data = await response.json();
    if (!response.ok || !data.user) {
        throw new Error(data.error || "Could not load your account.");
    }

    const user = data.user;
    accountName.textContent = user.full_name || user.username || "Citizen";
    accountMeta.textContent = `Signed in as @${user.username || "unknown"}`;
    return user;
}

async function loadComplaints() {
    showMessage("Loading your complaints...");

    const response = await fetch("/api/my/complaints", {
        credentials: "same-origin",
        cache: "no-store",
    });

    if (response.status === 401) {
        window.location.assign("/login");
        return;
    }

    const data = await response.json();
    if (!response.ok) {
        throw new Error(data.error || "Could not load your complaints.");
    }

    const complaints = Array.isArray(data.complaints) ? data.complaints : [];
    renderComplaints(complaints);
    showMessage(
        complaints.length === 1
            ? "1 private complaint found."
            : `${complaints.length} private complaints found.`
    );
}

complaintList.addEventListener("click", event => {
    const button = event.target.closest("[data-complaint-id]");

    if (!button) return;

    const complaintId = Number(button.dataset.complaintId);
    const details = document.querySelector(`#my-details-${complaintId}`);

    if (!details) return;

    const wasHidden = details.hidden;
    details.hidden = !details.hidden;

    button.setAttribute("aria-expanded", String(!details.hidden));
    button.textContent = details.hidden
        ? "View details & activity"
        : "Hide details & activity";

    if (wasHidden && !details.hidden) {
        const activity = details.querySelector("[data-complaint-id]");

        if (activity) {
            showActivity(activity, complaintId);
        }
    }
});

logoutButton.addEventListener("click", async () => {
    logoutButton.disabled = true;
    try {
        if (!window.CivicTrackCSRF) {
            throw new Error("Security protection failed to load.");
        }
        const headers = await window.CivicTrackCSRF.csrfHeaders();
        await fetch("/api/auth/logout", {
            method: "POST",
            credentials: "same-origin",
            headers,
        });
    } catch (error) {
        console.error("Logout error:", error);
    } finally {
        window.location.assign("/login");
    }
});

(async function initialize() {
    try {
        const user = await loadIdentity();
        if (!user) return;
        await loadComplaints();
    } catch (error) {
        console.error("My complaints error:", error);
        accountName.textContent = "Unable to load account";
        showMessage(error.message || "Could not load your complaint history.", "error");
        complaintList.replaceChildren(
            textElement(
                "div",
                "my-empty-state",
                "Unable to load your complaints. Please try again."
            )
        );
    }
})();
