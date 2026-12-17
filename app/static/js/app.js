
/*
 * CivicTrack v2
 * Citizen portal: SQLite complaints and tracking timeline.
 * Multilingual interface: English + Kannada.
 */

let complaints = [];

const complaintForm = document.querySelector("#complaint-form");
const complaintList = document.querySelector("#complaint-list");
const statusFilter = document.querySelector("#status-filter");
const formMessage = document.querySelector("#form-message");

const photoInput = document.querySelector("#complaint-photos");
const photoPreview = document.querySelector("#photo-preview");
const photoMessage = document.querySelector("#photo-selection-message");

const MAX_PHOTOS = 5;
const MAX_PHOTO_BYTES = 5 * 1024 * 1024;
const ALLOWED_PHOTO_TYPES = new Set([
    "image/jpeg",
    "image/png",
    "image/webp"
]);

let selectedPhotos = [];
let photoObjectURLs = [];

// Cache tracking responses so expanded timelines can be
// redrawn when the user changes the language.
const trackingDataCache = new Map();


// ==========================================
// CIVICTRACK TRANSLATION HELPERS
// ==========================================

function tr(key, replacements = {}) {

    let translation = key;

    if (
        typeof CivicI18n !== "undefined" &&
        typeof CivicI18n.translate === "function"
    ) {
        translation = CivicI18n.translate(key) || key;
    }

    for (const [name, value] of Object.entries(replacements)) {
        translation = translation.replaceAll(
            `{${name}}`,
            String(value)
        );
    }

    return translation;
}


// ==========================================
// STATUS TRANSLATION
// ==========================================

function translateStatus(status) {

    const statusKeys = {
        "New": "status.new",
        "Pending": "status.pending",
        "Pending Review": "status.pendingReview",
        "Approved": "status.approved",
        "In Progress": "status.inProgress",
        "Rejected": "status.rejected",
        "Resolved": "status.resolved"
    };

    const key = statusKeys[status];

    return key ? tr(key) : status;
}


// ==========================================
// CATEGORY TRANSLATION
// ==========================================

function translateCategory(category) {

    const categoryKeys = {
        "Road Damage": "categories.roadDamage",
        "Streetlight": "categories.streetlight",
        "Water Leakage": "categories.waterLeakage",
        "Drainage": "categories.drainage",
        "Garbage": "categories.garbage",
        "Garbage Collection": "categories.garbage",
        "Other": "categories.other"
    };

    const key = categoryKeys[category];

    return key ? tr(key) : category;
}


// ==========================================
// SAFE HTML ELEMENT CREATION
// ==========================================

function createElement(tag, className = "", text = "") {

    const element = document.createElement(tag);

    if (className) {
        element.className = className;
    }

    element.textContent = text;

    return element;
}


// ==========================================
// DASHBOARD STATISTICS
// ==========================================

function updateStatistics(statistics) {

    // #total-count etc. only exist on the dashboard page;
    // app.js is loaded by report.html, which has no statistics.
    const total = document.querySelector("#total-count");
    const pending = document.querySelector("#pending-count");
    const resolved = document.querySelector("#resolved-count");

    if (total) total.textContent = statistics.total;
    if (pending) pending.textContent = statistics.pending;
    if (resolved) resolved.textContent = statistics.resolved;

}


// ==========================================
// STATUS DISPLAY CLASS
// ==========================================

function getStatusClass(status) {

    // Keep the original English status for CSS classes.
    // Only the visible text is translated.

    return status.toLowerCase().replaceAll(" ", "-");

}


// ==========================================
// COMPLAINT TABLE
// ==========================================

function renderComplaints() {

    complaintList.replaceChildren();

    const selectedStatus = statusFilter.value;

    const filtered = complaints.filter(complaint => {

        return (
            selectedStatus === "All" ||
            complaint.status === selectedStatus
        );

    });


    if (filtered.length === 0) {

        const row = document.createElement("tr");

        const cell = createElement(
            "td",
            "empty-row",
            tr("common.noComplaints")
        );

        cell.colSpan = 6;

        row.appendChild(cell);
        complaintList.appendChild(row);

        return;

    }


    for (const complaint of filtered) {

        // Main complaint row.

        const row = document.createElement("tr");

        row.append(
            createElement(
                "td",
                "",
                complaint.reference
            ),

            createElement(
                "td",
                "",
                complaint.title
            ),

            createElement(
                "td",
                "",
                translateCategory(complaint.category)
            ),

            createElement(
                "td",
                "",
                complaint.location
            )
        );


        // Status cell.

        const statusCell = document.createElement("td");

        const status = createElement(
            "span",
            `status ${getStatusClass(complaint.status)}`,
            translateStatus(complaint.status)
        );

        statusCell.appendChild(status);

        row.appendChild(statusCell);


        // Tracking button.

        const trackingCell = document.createElement("td");

        const trackingButton = createElement(
            "button",
            "track-button",
            tr("common.viewTracking")
        );

        trackingButton.type = "button";

        trackingButton.dataset.reference = complaint.reference;

        trackingCell.appendChild(trackingButton);

        row.appendChild(trackingCell);


        // Expandable tracking row.

        const historyRow = document.createElement("tr");

        historyRow.className = "tracking-row";
        historyRow.hidden = true;

        const historyCell = document.createElement("td");

        historyCell.colSpan = 6;
        historyCell.className = "tracking-cell";

        historyRow.appendChild(historyCell);

        complaintList.append(row, historyRow);

    }

}


// ==========================================
// TRACKING TIMELINE
// ==========================================

function renderTracking(data) {

    const complaint = data.complaint;

    const panel = createElement("div", "tracking-panel");


    // Complaint heading.

    const heading = createElement("div", "tracking-heading");

    const headingText = createElement("div");

    headingText.append(
        createElement(
            "span",
            "tracking-reference",
            complaint.reference
        ),

        createElement(
            "h3",
            "",
            complaint.title
        ),

        createElement(
            "p",
            "tracking-subtitle",
            `${translateCategory(complaint.category)} · ${complaint.department}`
        )
    );


    // Current status.

    const currentStatus = createElement(
        "span",
        `status ${getStatusClass(complaint.status)}`,
        `${tr("tracking.currentStatus")}: ${translateStatus(complaint.status)}`
    );

    heading.append(headingText, currentStatus);

    panel.appendChild(heading);


    // Original complaint description.
    // User-submitted content stays unchanged.

    panel.appendChild(
        createElement(
            "p",
            "tracking-description",
            complaint.description
        )
    );


    // Rejection reason.

    if (complaint.rejection_reason) {

        panel.appendChild(
            createElement(
                "p",
                "tracking-important",
                `${tr("tracking.rejectionReason")}: ${complaint.rejection_reason}`
            )
        );

    }


    // Resolution details.

    if (complaint.resolution_note) {

        panel.appendChild(
            createElement(
                "p",
                "tracking-resolution",
                `${tr("tracking.resolution")}: ${complaint.resolution_note}`
            )
        );

    }


    // Activity history heading.

    panel.appendChild(
        createElement(
            "h4",
            "timeline-title",
            tr("tracking.activityHistory")
        )
    );


    const timeline = createElement(
        "div",
        "tracking-timeline"
    );


    // No activity.

    if (data.updates.length === 0) {

        timeline.appendChild(
            createElement(
                "p",
                "empty-row",
                tr("tracking.noActivity")
            )
        );

    }


    // Translate activity names.

    const actionNames = {
        submitted: tr("tracking.actions.submitted"),
        approve: tr("tracking.actions.approve"),
        reject: tr("tracking.actions.reject"),
        take: tr("tracking.actions.take"),
        update: tr("tracking.actions.update"),
        resolve: tr("tracking.actions.resolve")
    };


    // Display oldest event first.

    for (const update of data.updates) {

        const event = createElement(
            "article",
            "timeline-event"
        );


        const eventTop = createElement(
            "div",
            "timeline-event-top"
        );

        eventTop.append(
            createElement(
                "strong",
                "",
                actionNames[update.action] || update.action
            ),

            createElement(
                "time",
                "",
                update.created_at
            )
        );

        event.appendChild(eventTop);


        // Previous status -> New status.

        const transition = createElement(
            "div",
            "status-transition"
        );

        transition.append(
            createElement(
                "span",
                "transition-from",
                translateStatus(update.previous_status || "New")
            ),

            createElement(
                "span",
                "transition-arrow",
                "→"
            ),

            createElement(
                "span",
                "transition-to",
                translateStatus(update.new_status || "Pending Review")
            )
        );

        event.appendChild(transition);


        // Original employee/citizen message.
        // Do not automatically translate user-written content.

        event.appendChild(
            createElement(
                "p",
                "timeline-message",
                update.message
            )
        );


        event.appendChild(
            createElement(
                "small",
                "timeline-actor",
                `${tr("tracking.recordedBy")}: ${update.actor_name}`
            )
        );


        timeline.appendChild(event);

    }


    panel.appendChild(timeline);

    return panel;

}


// ==========================================
// FETCH COMPLAINT TRACKING
// ==========================================

async function loadTracking(reference, historyCell) {

    // Reuse cached tracking information when available.

    let data = trackingDataCache.get(reference);

    if (!data) {

        const response = await fetch(
            `/api/complaints/${encodeURIComponent(reference)}/tracking`,
            {
                cache: "no-store"
            }
        );

        data = await response.json();

        if (!response.ok) {

            throw new Error(
                data.error || tr("errors.unableToLoadHistory")
            );

        }

        trackingDataCache.set(reference, data);

    }

    historyCell.replaceChildren(
        renderTracking(data)
    );

}


// ==========================================
// LOAD CITIZEN DASHBOARD
// ==========================================

async function loadDashboard() {

    // Dashboard/table elements do not exist on report.html;
    // loading there would throw and overwrite the form message.
    if (!complaintList || !statusFilter) {
        return;
    }

    try {

        const response = await fetch(
            "/api/complaints",
            {
                cache: "no-store"
            }
        );

        const data = await response.json();

        if (!response.ok) {

            throw new Error(
                data.error || tr("errors.couldNotLoadComplaints")
            );

        }

        complaints = data.complaints;

        updateStatistics(data.statistics);

        renderComplaints();

    } catch (error) {

        console.error("Dashboard error:", error);

        formMessage.textContent =
            tr("errors.couldNotConnect");

    }

}


// ==========================================
// COMPLAINT PHOTO SELECTION
// ==========================================

function setPhotoMessage(text, type = "") {

    if (!photoMessage) return;

    photoMessage.textContent = text;

    if (type) {
        photoMessage.dataset.type = type;
    } else {
        delete photoMessage.dataset.type;
    }
}


function renderPhotoSelection() {

    if (!photoPreview) return;

    for (const url of photoObjectURLs) {
        URL.revokeObjectURL(url);
    }
    photoObjectURLs = [];

    photoPreview.replaceChildren();

    selectedPhotos.forEach((file, index) => {

        const item = document.createElement("figure");
        item.className = "photo-preview-item";

        const image = document.createElement("img");
        image.className = "photo-preview-image";
        image.alt = `Selected photo ${index + 1}: ${file.name}`;

        const url = URL.createObjectURL(file);
        photoObjectURLs.push(url);
        image.src = url;

        const meta = document.createElement("figcaption");
        meta.className = "photo-preview-meta";

        const name = document.createElement("span");
        name.className = "photo-preview-name";
        name.textContent = file.name;
        name.title = file.name;

        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "photo-remove";
        remove.dataset.removePhoto = String(index);
        remove.textContent = "Remove";

        meta.append(name, remove);
        item.append(image, meta);
        photoPreview.appendChild(item);
    });

    setPhotoMessage(
        selectedPhotos.length
            ? `${selectedPhotos.length} of ${MAX_PHOTOS} photos selected.`
            : `No photos selected. Up to ${MAX_PHOTOS} images, 5 MB each.`
    );
}


function addPhotos(fileList) {

    const errors = [];

    for (const file of Array.from(fileList || [])) {

        if (selectedPhotos.length >= MAX_PHOTOS) {
            errors.push(`Only ${MAX_PHOTOS} photos can be attached.`);
            break;
        }

        if (!ALLOWED_PHOTO_TYPES.has(file.type)) {
            errors.push(`${file.name}: use JPEG, PNG or WebP.`);
            continue;
        }

        if (file.size > MAX_PHOTO_BYTES) {
            errors.push(`${file.name}: larger than 5 MB.`);
            continue;
        }

        if (file.size === 0) {
            errors.push(`${file.name}: file is empty.`);
            continue;
        }

        const duplicate = selectedPhotos.some(existing =>
            existing.name === file.name &&
            existing.size === file.size &&
            existing.lastModified === file.lastModified
        );

        if (!duplicate) {
            selectedPhotos.push(file);
        }
    }

    if (photoInput) {
        // Allow selecting the same file again after removing it.
        photoInput.value = "";
    }

    renderPhotoSelection();

    if (errors.length) {
        setPhotoMessage(errors.join(" "), "error");
    }
}


function fileToDataURL(file) {

    return new Promise((resolve, reject) => {

        const reader = new FileReader();

        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(
            new Error(`Could not read ${file.name}.`)
        );

        reader.readAsDataURL(file);
    });
}


if (photoInput) {
    photoInput.addEventListener(
        "change",
        () => addPhotos(photoInput.files)
    );
}

if (photoPreview) {
    photoPreview.addEventListener("click", event => {

        const button = event.target.closest("[data-remove-photo]");

        if (!button) return;

        const index = Number(button.dataset.removePhoto);

        if (!Number.isInteger(index) || index < 0) return;

        selectedPhotos.splice(index, 1);
        renderPhotoSelection();
    });
}

if (photoPreview) {
    renderPhotoSelection();
}


// ==========================================
// SUBMIT CITIZEN COMPLAINT
// ==========================================

complaintForm.addEventListener("submit", async event => {

    event.preventDefault();

    const formData = new FormData(complaintForm);

    const complaintData = {

        title: String(
            formData.get("title") || ""
        ).trim(),

        category: String(
            formData.get("category") || ""
        ),

        location: String(
            formData.get("location") || ""
        ).trim(),

        description: String(
            formData.get("description") || ""
        ).trim()

    };

    // Preserve the map-picked coordinates (v4-map.js writes them
    // to the hidden #latitude/#longitude inputs and exposes
    // CivicTrackMap.getSelection()). They used to be dropped here.
    const mapSelection =
        window.CivicTrackMap &&
        typeof window.CivicTrackMap.getSelection === "function"
            ? window.CivicTrackMap.getSelection()
            : null;

    const latitude = mapSelection
        ? mapSelection.latitude
        : Number(formData.get("latitude"));
    const longitude = mapSelection
        ? mapSelection.longitude
        : Number(formData.get("longitude"));

    if (Number.isFinite(latitude) && Number.isFinite(longitude)) {
        complaintData.latitude = latitude;
        complaintData.longitude = longitude;
    }


    const button = complaintForm.querySelector(
        'button[type="submit"]'
    );

    button.disabled = true;

    formMessage.textContent = tr("form.submitting");


    try {

        if (!window.CivicTrackCSRF) {
            throw new Error(
                "Security protection failed to load. Please reload the page."
            );
        }
        const csrfHeaders = await window.CivicTrackCSRF.csrfHeaders({
            "Content-Type": "application/json"
        });

        const photoPayload = [];

        for (const file of selectedPhotos) {
            photoPayload.push({
                filename: file.name,
                data: await fileToDataURL(file)
            });
        }

        if (photoPayload.length) {
            complaintData.photos = photoPayload;
        }

        const response = await fetch(
            "/api/complaints",
            {
                method: "POST",

                headers: csrfHeaders,

                body: JSON.stringify(complaintData)
            }
        );

        const data = await response.json();

        if (!response.ok) {

            throw new Error(
                data.error || tr("form.submitFailed")
            );

        }

        complaintForm.reset();

        selectedPhotos = [];
        renderPhotoSelection();

        formMessage.textContent = tr("form.submitted", {
            reference: data.complaint.reference
        });

        // report.html has no dashboard filter/statistics elements.
        if (statusFilter) {
            statusFilter.value = "All";
        }

        await loadDashboard();

    } catch (error) {

        formMessage.textContent = error.message;

    } finally {

        button.disabled = false;

    }

});


// ==========================================
// TRACKING BUTTON
// ==========================================

// #complaint-list only exists on pages with a complaint table;
// report.html loads app.js for the form only.
if (complaintList) {
complaintList.addEventListener("click", async event => {

    const button = event.target.closest(
        "button[data-reference]"
    );

    if (!button) {
        return;
    }


    const mainRow = button.closest("tr");

    const historyRow = mainRow.nextElementSibling;

    const historyCell = historyRow.querySelector(
        ".tracking-cell"
    );


    // Toggle an already loaded timeline.

    if (
        !historyRow.hidden &&
        button.dataset.loaded === "true"
    ) {

        historyRow.hidden = true;

        button.textContent = tr("common.viewTracking");

        return;

    }


    historyRow.hidden = false;

    button.disabled = true;
    button.textContent = tr("common.loading");


    try {

        await loadTracking(
            button.dataset.reference,
            historyCell
        );

        button.dataset.loaded = "true";

        button.textContent = tr("common.hideTracking");

    } catch (error) {

        historyCell.replaceChildren(
            createElement("p", "empty-row", error.message)
        );

        button.textContent = tr("common.retryTracking");

    } finally {

        button.disabled = false;

    }

});
} // end if (complaintList)


// ==========================================
// LANGUAGE CHANGE EVENT
// ==========================================

document.addEventListener(
    "civictrack:languageChanged",
    () => {

        if (!complaintList) return;

        // Remember which tracking panels are currently open.

        const expandedReferences = Array.from(
            complaintList.querySelectorAll("button[data-reference]")
        )
            .filter(button => {

                const historyRow =
                    button.closest("tr").nextElementSibling;

                return (
                    !historyRow.hidden &&
                    button.dataset.loaded === "true"
                );

            })
            .map(button => button.dataset.reference);


        // Re-render complaint rows in the selected language.

        renderComplaints();


        // Restore previously expanded tracking panels.

        for (const reference of expandedReferences) {

            const button = Array.from(
                complaintList.querySelectorAll("button[data-reference]")
            ).find(item => item.dataset.reference === reference);

            if (!button) {
                continue;
            }

            const historyRow =
                button.closest("tr").nextElementSibling;

            const historyCell =
                historyRow.querySelector(".tracking-cell");

            historyRow.hidden = false;

            button.dataset.loaded = "true";
            button.textContent = tr("common.hideTracking");

            const cachedData = trackingDataCache.get(reference);

            if (cachedData) {

                historyCell.replaceChildren(
                    renderTracking(cachedData)
                );

            }

        }

    }
);


// ==========================================
// FILTER AND START APPLICATION
// ==========================================

if (statusFilter) {
    statusFilter.addEventListener(
        "change",
        renderComplaints
    );
}


// Only pages with a complaint table load the dashboard data;
// report.html submits via the form handler above.
if (complaintList && statusFilter) {
    loadDashboard();
}

