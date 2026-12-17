"use strict";

/*
 * CivicTrack V4
 * Pure filtering rules shared by the complaint list and the map.
 * Kept free of DOM access so it can be tested directly with Node.
 */

(() => {
    function normalize(value) {
        return String(value ?? "").trim().toLowerCase();
    }

    function matches(complaint, filters = {}) {
        if (!complaint || typeof complaint !== "object") return false;

        const search = normalize(filters.search);

        const searchableText = [
            complaint.reference,
            complaint.title,
            complaint.category,
            complaint.location,
            complaint.description,
            complaint.department
        ].map(normalize).join(" ");

        if (search && !searchableText.includes(search)) return false;

        const status = filters.status || "all";
        if (status !== "all" && complaint.status !== status) return false;

        const department = filters.department || "all";
        if (
            department !== "all" &&
            complaint.department !== department
        ) {
            return false;
        }

        const category = filters.category || "all";
        if (category !== "all" && complaint.category !== category) {
            return false;
        }

        return true;
    }

    function filterComplaints(complaints, filters = {}) {
        const list = Array.isArray(complaints) ? complaints : [];
        return list.filter(complaint => matches(complaint, filters));
    }

    window.CivicTrackComplaintFilters = Object.freeze({
        normalize,
        matches,
        filterComplaints
    });
})();
