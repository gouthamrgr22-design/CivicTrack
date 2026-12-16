
/*
 * CivicTrack V4
 * Community Dashboard
 * Loads live statistics from SQLite through the existing API.
 */

async function loadCommunityDashboard() {
    const totalCount = document.querySelector("#total-count");
    const pendingCount = document.querySelector("#pending-count");
    const resolvedCount = document.querySelector("#resolved-count");

    try {
        const response = await fetch("/api/complaints", {
            cache: "no-store"
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Could not load statistics.");
        }

        if (!data.statistics) {
            throw new Error("Statistics are missing from the API response.");
        }

        const statistics = data.statistics;

        totalCount.textContent = statistics.total ?? 0;
        pendingCount.textContent = statistics.pending ?? 0;
        resolvedCount.textContent = statistics.resolved ?? 0;

        console.info("CivicTrack dashboard loaded:", statistics);

    } catch (error) {
        console.error("Dashboard loading error:", error);

        totalCount.textContent = "!";
        pendingCount.textContent = "!";
        resolvedCount.textContent = "!";

        const dashboard = document.querySelector("#dashboard");

        const message = document.createElement("p");
        message.textContent = `Unable to load dashboard data: ${error.message}`;
        message.setAttribute("role", "alert");

        dashboard.appendChild(message);
    }
}

document.addEventListener("DOMContentLoaded", loadCommunityDashboard);

