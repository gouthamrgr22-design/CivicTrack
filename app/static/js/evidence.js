"use strict";

/* CivicTrack complaint evidence gallery.
 * Image bytes are served by the access-checked /api endpoint, never
 * from the upload directory as static files. */

(function () {
    function escapeHTML(value) {
        return String(value ?? "").replace(/[&<>"']/g, character => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        })[character]);
    }

    function imageUrl(complaint, image) {
        return "/api/complaints/" +
            encodeURIComponent(String(complaint.reference || "")) +
            "/images/" + Number(image.id);
    }

    function galleryHTML(complaint, showEmpty = false) {
        const images = (Array.isArray(complaint.images) ? complaint.images : [])
            .filter(image => image && Number.isInteger(Number(image.id)));

        if (!images.length) {
            return showEmpty
                ? '<div class="evidence-gallery evidence-gallery-empty">' +
                    '<span class="evidence-title">Evidence photos</span>' +
                    '<p class="evidence-empty">No evidence photos were attached.</p>' +
                  '</div>'
                : "";
        }

        const thumbs = images.map((image, index) => {
            const url = imageUrl(complaint, image);
            const caption = escapeHTML(image.filename || `Photo ${index + 1}`);

            return `
                <button
                    type="button"
                    class="evidence-thumb"
                    data-evidence-src="${escapeHTML(url)}"
                    data-evidence-caption="${caption}"
                    aria-label="View evidence photo ${index + 1} of ${images.length}"
                >
                    <span class="evidence-thumb-loading" aria-hidden="true">
                        Loading…
                    </span>
                    <img
                        class="evidence-image"
                        src="${escapeHTML(url)}"
                        alt="Evidence photo ${index + 1} for complaint ${escapeHTML(complaint.reference || "")}"
                        loading="lazy"
                    >
                </button>
            `;
        }).join("");

        return `
            <div class="evidence-gallery">
                <div class="evidence-heading">
                    <span class="evidence-title">Evidence photos</span>
                    <span class="evidence-count">${images.length}</span>
                </div>
                <div class="evidence-grid">${thumbs}</div>
            </div>
        `;
    }

    let lightbox = null;

    function closeLightbox() {
        if (!lightbox) return;
        lightbox.hidden = true;
        lightbox.querySelector("img").removeAttribute("src");
        document.body.classList.remove("evidence-lightbox-open");
    }

    function openLightbox(source, caption) {
        if (!lightbox) {
            lightbox = document.createElement("div");
            lightbox.className = "evidence-lightbox";
            lightbox.hidden = true;
            lightbox.setAttribute("role", "dialog");
            lightbox.setAttribute("aria-modal", "true");
            lightbox.setAttribute("aria-label", "Complaint evidence photo");

            const close = document.createElement("button");
            close.type = "button";
            close.className = "evidence-lightbox-close";
            close.dataset.evidenceClose = "";
            close.setAttribute("aria-label", "Close image");
            close.textContent = "×";

            const image = document.createElement("img");
            image.alt = "";

            const label = document.createElement("p");

            lightbox.append(close, image, label);
            document.body.appendChild(lightbox);
        }

        const image = lightbox.querySelector("img");
        image.src = source;
        image.alt = caption || "Complaint evidence photo";
        lightbox.querySelector("p").textContent = caption || "";
        lightbox.hidden = false;
        document.body.classList.add("evidence-lightbox-open");
        lightbox.querySelector("button").focus();
    }

    document.addEventListener("click", event => {
        const thumb = event.target.closest("[data-evidence-src]");

        if (thumb) {
            event.preventDefault();
            openLightbox(
                thumb.dataset.evidenceSrc,
                thumb.dataset.evidenceCaption
            );
            return;
        }

        if (
            event.target.closest("[data-evidence-close]") ||
            event.target.classList.contains("evidence-lightbox")
        ) {
            closeLightbox();
        }
    });

    document.addEventListener("keydown", event => {
        if (event.key === "Escape") closeLightbox();
    });

    document.addEventListener("load", event => {
        const image = event.target;

        if (!image || image.tagName !== "IMG") return;

        const thumb = image.closest(".evidence-thumb");

        if (!thumb) return;

        thumb.classList.add("evidence-thumb-loaded");
        const loading = thumb.querySelector(".evidence-thumb-loading");
        if (loading) loading.remove();
    }, true);

    // A thumbnail that cannot load (for example, an image the current
    // viewer is not allowed to see) is removed instead of leaving a
    // broken image in the gallery.
    document.addEventListener("error", event => {
        const image = event.target;

        if (!image || image.tagName !== "IMG") return;

        const thumb = image.closest(".evidence-thumb");

        if (!thumb) return;

        const gallery = thumb.closest(".evidence-gallery");
        thumb.remove();

        if (!gallery) return;

        const remaining = gallery.querySelectorAll(".evidence-thumb").length;
        const count = gallery.querySelector(".evidence-count");

        if (count) count.textContent = String(remaining);

        if (!remaining) {
            const grid = gallery.querySelector(".evidence-grid");
            if (grid) {
                grid.innerHTML =
                    '<p class="evidence-empty evidence-error">Evidence photos could not be loaded.</p>';
            }
        }
    }, true);

    window.CivicTrackEvidence = { galleryHTML, imageUrl };
})();
