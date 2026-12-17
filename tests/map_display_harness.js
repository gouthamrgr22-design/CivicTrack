"use strict";
/* Behavioral harness for the complaint display map in v4-map.js.
   Run with: node tests/map_display_harness.js
   Exits non-zero on any failure. */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const source = fs.readFileSync(
    path.join(__dirname, "..", "app", "static", "js", "v4-map.js"),
    "utf8"
);

let failures = 0;
function check(name, condition) {
    console.log((condition ? "PASS" : "FAIL") + ": " + name);
    if (!condition) failures++;
}

function makeElement(tag = "div") {
    return {
        tagName: tag,
        className: "",
        textContent: "",
        hidden: false,
        children: [],
        setAttribute() {},
        appendChild(child) { this.children.push(child); },
        replaceChildren() { this.children = []; },
        closest() { return null; },
    };
}

function makeEnv() {
    const elements = {
        "complaints-map": makeElement("div"),
        "complaints-map-status": makeElement("p"),
    };

    const markers = [];
    const mapCalls = { fitBounds: 0, setView: 0 };

    const L = {
        map() {
            return {
                setView() { mapCalls.setView++; return this; },
                fitBounds() { mapCalls.fitBounds++; return this; },
                invalidateSize() {},
                whenReady(callback) { callback(); },
                removeLayer() {},
                on() {},
            };
        },
        tileLayer() {
            return { addTo() { return this; }, on() {} };
        },
        layerGroup() {
            const layers = [];
            return {
                addTo() { return this; },
                addLayer(layer) { layers.push(layer); },
                clearLayers() { layers.length = 0; },
                getLayers() { return layers; },
            };
        },
        marker(latlng, options) {
            const marker = {
                latlng,
                options,
                popup: "",
                addTo(group) { group.addLayer(marker); markers.push(marker); return marker; },
                bindPopup(html) { this.popup = html; return this; },
            };
            return marker;
        },
        divIcon(options) { return options; },
        latLngBounds(bounds) {
            return {
                bounds,
                pad() { return this; },
                isValid() { return bounds.length > 0; },
            };
        },
    };

    const sandbox = {
        window: { L },
        L,
        document: {
            getElementById(id) { return elements[id] || null; },
            createElement(tag) { return makeElement(tag); },
        },
        console,
        setTimeout: () => 0,
        clearTimeout: () => {},
        requestAnimationFrame: callback => callback(),
    };

    vm.createContext(sandbox);
    vm.runInContext(source, sandbox);

    return { sandbox, markers, mapCalls, elements };
}

const complaints = [
    {
        id: 4,
        reference: "CT-AAAA",
        title: "Deep pothole",
        category: "Road Damage",
        status: "Resolved",
        department: "Public Works",
        location: "BTM Layout, Bengaluru",
        created_at: "2026-01-02 03:04:05",
        latitude: 12.916573,
        longitude: 77.607633,
        location_accuracy: "locality",
    },
    {
        id: 5,
        reference: "CT-BBBB",
        title: "Second pothole",
        category: "Road Damage",
        status: "In Progress",
        department: "Public Works",
        location: "BTM Layout, Bengaluru",
        created_at: "2026-01-03 03:04:05",
        latitude: 12.916573,
        longitude: 77.607633,
        location_accuracy: "locality",
    },
    {
        id: 6,
        reference: "CT-CCCC",
        title: "Water leak",
        category: "Water Leakage",
        status: "Pending Review",
        department: "Water Supply",
        location: "Coordinates: 15.925747, 76.204467",
        created_at: "2026-01-04 03:04:05",
    },
    {
        id: 7,
        reference: "CT-DDDD",
        title: "Unmapped complaint",
        category: "Other",
        status: "Pending Review",
        department: "General Services",
        location: "No coordinates here",
        created_at: "2026-01-05 03:04:05",
    },
];

// 1. Grouping: identical coordinates share one marker, none hidden.
{
    const env = makeEnv();
    const api = env.sandbox.window.CivicTrackComplaintsMap;
    api.setComplaints(complaints);

    check("two identical coordinates produce one marker", env.markers.length === 2);
    check("marker count reports grouped markers", api.markerCount() === 2);

    const grouped = env.markers.find(marker => marker.popup.includes("CT-AAAA"));
    check("grouped popup contains first complaint", grouped.popup.includes("CT-AAAA"));
    check("grouped popup contains second complaint", grouped.popup.includes("CT-BBBB"));
    check("grouped popup is not a single indistinguishable marker",
          grouped.popup.includes("2 complaints at this location"));
    check("grouped marker shows a count badge", grouped.options.icon.html.includes("ct-pin-count"));

    // 2. Popup content: every required public field + details action.
    check("popup has title", grouped.popup.includes("Deep pothole"));
    check("popup has category", grouped.popup.includes("Road Damage"));
    check("popup has status", grouped.popup.includes("Resolved"));
    check("popup has department", grouped.popup.includes("Public Works"));
    check("popup has location", grouped.popup.includes("BTM Layout, Bengaluru"));
    check("popup has reported date", grouped.popup.includes("Reported:"));
    check("popup links to complaint details", grouped.popup.includes("data-complaint-id=\"4\""));

    // 3. Approximate markers are visually distinct.
    check("locality marker is approximate",
          grouped.options.icon.className.includes("ct-pin-icon-approximate"));

    const precise = env.markers.find(marker => marker.popup.includes("CT-CCCC"));
    check("stored coordinate text is mapped", Boolean(precise));
    check("stored coordinate text is precise",
          !precise.options.icon.className.includes("ct-pin-icon-approximate"));

    // 4. Unmapped complaint is skipped, not placed at a default point.
    check("complaint without coordinates is not mapped",
          !env.markers.some(marker => marker.popup.includes("CT-DDDD")));

    // 5. Status line counts mapped and skipped complaints.
    const status = env.elements["complaints-map-status"].textContent;
    check("status reports mapped complaints", status.includes("3 mapped complaint(s)"));
    check("status reports skipped complaints", status.includes("1 complaint(s) without coordinates"));

    // 6. Fit bounds API usable by the toolbar button.
    const before = env.mapCalls.fitBounds;
    api.fitBounds();
    check("fitBounds recenters on visible markers", env.mapCalls.fitBounds > before);

    // 7. Clearing removes markers.
    api.clear();
    check("clear removes all markers", api.markerCount() === 0);
}

// 8. Filters: setComplaints only plots what it is given.
{
    const env = makeEnv();
    const api = env.sandbox.window.CivicTrackComplaintsMap;
    api.setComplaints([complaints[3]]);
    check("filtered list with no coordinates plots nothing", api.markerCount() === 0);
    check("filtered status explains the empty map",
          env.elements["complaints-map-status"].textContent.includes("No mapped locations"));
}

// 9. Coordinate validation helpers never accept invented defaults.
{
    const env = makeEnv();
    const utils = env.sandbox.window.CivicTrackMapUtils;
    check("valid coordinates accepted", utils.validCoordinates(12.9, 77.6) !== null);
    check("zero sentinel rejected", utils.validCoordinates(0, 0) === null);
    check("out-of-range rejected", utils.validCoordinates(91, 77.6) === null);
    check("coordinate text parsed", utils.parseStoredCoordinates("Coordinates: 22.2, 75.9") !== null);
    check("plain text not parsed", utils.parseStoredCoordinates("BTM Layout") === null);
}

console.log(failures === 0 ? "ALL PASS" : failures + " FAILURE(S)");
process.exit(failures === 0 ? 0 : 1);
