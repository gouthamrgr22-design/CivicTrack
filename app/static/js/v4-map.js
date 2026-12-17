
/* =========================================================
   CIVICTRACK V4 — INTERACTIVE MAP ENGINE
   Leaflet + OpenStreetMap

   One module, two modes:
   - Location picker (#complaint-location-map, report.html):
     click / drag / geolocate to fill #location, #latitude,
     #longitude; reverse-geocodes via Nominatim.
   - Complaint display (#complaints-map, complaints.html):
     plots complaints that carry valid coordinates and syncs
     with the list filters via
     window.CivicTrackComplaintsMap.setComplaints().

   Coordinates are never invented: complaints without valid
   stored coordinates are skipped and counted in the status
   line, and remain available in the list below the map.
   ========================================================= */

(() => {
    "use strict";

    /* =====================================================
       SHARED HELPERS
       ===================================================== */

    function escapeHTML(value) {
        return String(value ?? "").replace(/[&<>"']/g, character => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
        })[character]);
    }

    function validCoordinates(latitude, longitude) {
        const lat = Number(latitude);
        const lng = Number(longitude);

        if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
        if (lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
        // (0, 0) is the conventional "missing value" sentinel.
        if (lat === 0 && lng === 0) return null;

        return { lat, lng };
    }

    // The picker stores "Coordinates: <lat>, <lng>" in the
    // location text when reverse geocoding is unavailable.
    // That exact stored format is the only text form parsed.
    function parseStoredCoordinates(location) {
        if (typeof location !== "string") return null;

        const match = location.trim().match(
            /^Coordinates:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)$/
        );
        if (!match) return null;

        return validCoordinates(match[1], match[2]);
    }

    function complaintCoordinates(complaint) {
        if (!complaint || typeof complaint !== "object") return null;

        const direct = validCoordinates(
            complaint.latitude ?? complaint.lat,
            complaint.longitude ?? complaint.lng
        );
        if (direct) return direct;

        return parseStoredCoordinates(complaint.location);
    }

    // Resolution levels returned by the geocoder. Anything below
    // "address" (village, town, city, district...) is drawn as an
    // approximate marker so it is never mistaken for an exact address.
    const ACCURACY_RANK = {
        coordinates: 100,
        address: 90,
        street: 80,
        locality: 70,
        village: 60,
        town: 55,
        city: 50,
        district: 40,
        state: 30,
        country: 10
    };

    const ACCURACY_LABELS = {
        coordinates: "map-picked point",
        address: "address level",
        street: "street level",
        locality: "locality level",
        village: "village level",
        town: "town level",
        city: "city level",
        district: "district level",
        state: "state level",
        country: "country level"
    };

    function complaintAccuracy(complaint) {
        const stored = String(complaint?.location_accuracy || "").trim();
        if (stored) return stored;

        if (parseStoredCoordinates(complaint?.location)) return "coordinates";

        return "unknown";
    }

    function accuracyRank(accuracy) {
        return ACCURACY_RANK[accuracy] ?? 0;
    }

    function isApproximate(accuracy) {
        return accuracyRank(accuracy) < ACCURACY_RANK.address;
    }

    function accuracyLabel(accuracy) {
        return ACCURACY_LABELS[accuracy] || "approximate location";
    }

    // CSS pins (no marker image files to 404).
    function createPinIcon(selected, options = {}) {
        const classes = ["ct-pin-icon"];

        if (selected) classes.push("ct-pin-icon-selected");
        if (options.approximate) classes.push("ct-pin-icon-approximate");

        const count = Number(options.count) || 0;
        const badge = count > 1
            ? `<span class="ct-pin-count">${count}</span>`
            : "";

        return L.divIcon({
            className: classes.join(" "),
            html:
                '<span class="ct-pin"><span class="ct-pin-dot"></span></span>' +
                badge,
            iconSize: [24, 24],
            iconAnchor: [12, 22],
            popupAnchor: [0, -20]
        });
    }

    function tileAttribution() {
        return '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a> | <a href="https://leafletjs.com" target="_blank" rel="noopener noreferrer">Leaflet</a>';
    }

    /* =====================================================
       TILE PROVIDER (configurable, no engine rewrite needed)

       Default is the official OpenStreetMap tile service,
       used within its tile usage policy: only tiles for the
       visible map are requested by Leaflet (no bulk download
       or prefetching), requests carry a browser-generated
       Referer (origin) identifying this app, and normal
       browser HTTP caching is left untouched.

       To use another reputable provider instead, set
       window.CivicTrackTileProvider before this script loads,
       e.g. CARTO basemaps (OpenStreetMap data):
           window.CivicTrackTileProvider = {
               url: "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png",
               subdomains: "abcd",
               attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions">CARTO</a>'
           };
       ===================================================== */

    const TILE_PROVIDERS = Object.freeze({
        openstreetmap: Object.freeze({
            url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            minZoom: 3,
            maxZoom: 19,
            attribution: tileAttribution()
        }),
        carto: Object.freeze({
            url: "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png",
            subdomains: "abcd",
            minZoom: 3,
            maxZoom: 19,
            attribution:
                '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a> &copy; <a href="https://carto.com/attributions" target="_blank" rel="noopener noreferrer">CARTO</a> | <a href="https://leafletjs.com" target="_blank" rel="noopener noreferrer">Leaflet</a>'
        })
    });

    function resolveTileProvider() {
        const override = window.CivicTrackTileProvider;

        if (
            override &&
            typeof override === "object" &&
            typeof override.url === "string" &&
            override.url
        ) {
            return { ...TILE_PROVIDERS.openstreetmap, ...override };
        }

        return TILE_PROVIDERS.openstreetmap;
    }

    function createTileLayer() {
        const provider = resolveTileProvider();

        const options = {
            minZoom: provider.minZoom ?? 3,
            maxZoom: provider.maxZoom ?? 19,
            attribution: provider.attribution || tileAttribution(),

            // Send an origin Referer on cross-origin tile
            // requests even if the document policy is stricter.
            // OSM's tile usage policy requires a valid Referer
            // identifying the app; without one it serves a
            // "403 Access blocked" tile image. This does not
            // affect caching: Leaflet <img> tiles still use the
            // browser HTTP cache normally.
            referrerPolicy:
                provider.referrerPolicy ||
                "strict-origin-when-cross-origin"
        };

        if (provider.subdomains) {
            options.subdomains = provider.subdomains;
        }

        return L.tileLayer(provider.url, options);
    }

    window.CivicTrackMapConfig = Object.freeze({
        tileProviders: TILE_PROVIDERS,
        resolveTileProvider
    });

    // Pill shown over the map when raster tiles cannot load.
    // pointer-events: none so markers/pan keep working.
    function attachTileFallback(map, tileLayer, container, message) {
        const overlay = document.createElement("div");
        overlay.className = "map-tiles-fallback";
        overlay.setAttribute("role", "status");
        overlay.textContent = message;
        overlay.hidden = true;
        container.appendChild(overlay);

        let successes = 0;
        let errors = 0;
        let timer = null;

        function show() {
            overlay.hidden = false;
        }

        function hide() {
            overlay.hidden = true;
            if (timer !== null) {
                clearTimeout(timer);
                timer = null;
            }
        }

        tileLayer.on("tileload", () => {
            successes += 1;
            if (successes === 1) hide();
        });

        tileLayer.on("tileerror", () => {
            errors += 1;
            if (successes === 0 && errors >= 4) show();
        });

        timer = setTimeout(() => {
            if (successes === 0) show();
        }, 8000);

        map.whenReady(() => {
            requestAnimationFrame(() => map.invalidateSize());
        });

        return { show, hide };
    }

    // Shown inside the map container when Leaflet itself is
    // unavailable: never leave a blank box.
    function showMapFallback(container, title, message) {
        container.classList.add("map-container-unavailable");
        container.replaceChildren();

        const box = document.createElement("div");
        box.className = "map-fallback";
        box.setAttribute("role", "status");

        const heading = document.createElement("strong");
        heading.textContent = title;

        const text = document.createElement("p");
        text.textContent = message;

        box.append(heading, text);
        container.appendChild(box);
    }

    window.CivicTrackMapUtils = Object.freeze({
        escapeHTML,
        validCoordinates,
        parseStoredCoordinates,
        complaintCoordinates
    });

    /* =====================================================
       DISPLAY MAP (complaints.html)
       ===================================================== */

    function initDisplayMap(mapElement) {
        const statusElement = document.getElementById(
            "complaints-map-status"
        );

        function setStatus(text) {
            if (statusElement) statusElement.textContent = text;
        }

        if (!window.L) {
            showMapFallback(
                mapElement,
                "Map unavailable",
                "The map library could not load. Complaint details are still available in the list below."
            );
            setStatus(
                "Map unavailable. Browse the complaints list below."
            );
            return;
        }

        const map = L.map(mapElement, {
            zoomControl: true,
            scrollWheelZoom: false,
            minZoom: 3,
            maxZoom: 19
        }).setView([20.5937, 78.9629], 5);

        const tiles = createTileLayer().addTo(map);

        attachTileFallback(
            map,
            tiles,
            mapElement,
            "Map tiles are unavailable right now. Complaint information remains available in the list below."
        );

        const layerGroup = L.layerGroup().addTo(map);

        let lastBounds = null;

        function formatReportedDate(value) {
            if (!value) return "";

            const date = new Date(String(value).replace(" ", "T"));
            if (Number.isNaN(date.getTime())) return String(value);

            return date.toLocaleString();
        }

        // Only public complaint fields are shown. Citizen names,
        // contact details and account data are never included.
        function popupEntryHTML(complaint) {
            const rows = [];

            rows.push(
                `<span class="ct-popup-reference">${escapeHTML(complaint.reference || "Complaint")}</span>`
            );

            if (complaint.title) {
                rows.push(
                    `<strong class="ct-popup-title">${escapeHTML(complaint.title)}</strong>`
                );
            }

            const meta = [complaint.category, complaint.status]
                .filter(Boolean)
                .map(escapeHTML)
                .join(" · ");
            if (meta) rows.push(`<span class="ct-popup-meta">${meta}</span>`);

            if (complaint.department) {
                rows.push(
                    `<span class="ct-popup-meta">Department: ${escapeHTML(complaint.department)}</span>`
                );
            }

            if (complaint.location) {
                rows.push(
                    `<span class="ct-popup-location">Location: ${escapeHTML(complaint.location)}</span>`
                );
            }

            const reported = formatReportedDate(complaint.created_at);
            if (reported) {
                rows.push(
                    `<span class="ct-popup-date">Reported: ${escapeHTML(reported)}</span>`
                );
            }

            const accuracy = complaintAccuracy(complaint);
            if (isApproximate(accuracy)) {
                rows.push(
                    `<span class="ct-popup-accuracy">Approximate location (${escapeHTML(accuracyLabel(accuracy))})</span>`
                );
            }

            const id = Number(complaint.id);
            if (Number.isInteger(id) && id > 0) {
                rows.push(
                    `<a class="ct-popup-link" href="#complaint-${id}" data-complaint-id="${id}">View complaint details</a>`
                );
            }

            return `<div class="ct-popup-entry">${rows.join("<br>")}</div>`;
        }

        function popupHTML(complaints) {
            const heading = complaints.length > 1
                ? `<strong class="ct-popup-title">${complaints.length} complaints at this location</strong>`
                : "";

            const entries = complaints
                .map(popupEntryHTML)
                .join('<hr class="ct-popup-divider">');

            return `<div class="ct-popup">${heading}${entries}</div>`;
        }

        // Complaints at exactly the same coordinates are grouped into one
        // marker whose popup lists every complaint, so none is hidden.
        function groupComplaints(list) {
            const groups = new Map();
            let skipped = 0;

            for (const complaint of list) {
                const coordinates = complaintCoordinates(complaint);

                if (!coordinates) {
                    skipped += 1;
                    continue;
                }

                const key =
                    `${coordinates.lat.toFixed(6)},${coordinates.lng.toFixed(6)}`;

                if (!groups.has(key)) {
                    groups.set(key, {
                        coordinates,
                        complaints: []
                    });
                }

                groups.get(key).complaints.push(complaint);
            }

            return {
                groups: Array.from(groups.values()),
                skipped
            };
        }

        function groupAccuracy(complaints) {
            const levels = complaints.map(complaintAccuracy);

            levels.sort((a, b) => accuracyRank(a) - accuracyRank(b));

            return levels[0] || "unknown";
        }

        function fitBounds() {
            if (!lastBounds || !lastBounds.isValid()) return;

            map.fitBounds(lastBounds.pad(0.15), { maxZoom: 15 });
        }

        window.CivicTrackComplaintsMap = Object.freeze({
            setComplaints(complaints) {
                layerGroup.clearLayers();

                const list = Array.isArray(complaints) ? complaints : [];
                const { groups, skipped } = groupComplaints(list);

                const bounds = [];
                let plotted = 0;

                for (const group of groups) {
                    const { coordinates, complaints: items } = group;
                    const accuracy = groupAccuracy(items);

                    L.marker([coordinates.lat, coordinates.lng], {
                        icon: createPinIcon(false, {
                            approximate: isApproximate(accuracy),
                            count: items.length
                        }),
                        title: items.length > 1
                            ? `${items.length} complaints at this location`
                            : (items[0].title || "Complaint location"),
                        keyboard: true
                    })
                        .bindPopup(popupHTML(items))
                        .addTo(layerGroup);

                    bounds.push([coordinates.lat, coordinates.lng]);
                    plotted += items.length;
                }

                lastBounds = bounds.length > 0
                    ? L.latLngBounds(bounds)
                    : null;

                if (groups.length === 1) {
                    map.setView(bounds[0], 13);
                } else if (groups.length > 1) {
                    fitBounds();
                }

                const locations = groups.length;

                if (list.length === 0) {
                    setStatus("No complaints match the current search or filter.");
                } else if (plotted === 0) {
                    setStatus(
                        `No mapped locations for the current list. ${skipped} complaint(s) without coordinates are available in the list below.`
                    );
                } else if (skipped > 0) {
                    setStatus(
                        `Showing ${plotted} mapped complaint(s) at ${locations} location(s). ${skipped} complaint(s) without coordinates are listed below.`
                    );
                } else {
                    setStatus(
                        `Showing ${plotted} mapped complaint(s) at ${locations} location(s). Select a pin for details.`
                    );
                }
            },

            fitBounds,

            markerCount() {
                return layerGroup.getLayers().length;
            },

            clear() {
                layerGroup.clearLayers();
                lastBounds = null;
            }
        });

        setStatus("Loading complaint locations...");
    }

    /* =====================================================
       LOCATION PICKER (report.html)
       ===================================================== */

    function initPicker(mapElement) {
        const locationInput = document.getElementById("location");
        const latitudeInput = document.getElementById("latitude");
        const longitudeInput = document.getElementById("longitude");
        const statusElement = document.getElementById(
            "map-selection-status"
        );
        const locateButton = document.getElementById(
            "map-use-current-location"
        );
        const clearButton = document.getElementById(
            "map-clear-selection"
        );

        function setStatus(text) {
            if (statusElement) statusElement.textContent = text;
        }

        if (
            !locationInput ||
            !latitudeInput ||
            !longitudeInput ||
            !statusElement
        ) {
            console.error(
                "CivicTrack map: Required form elements are missing."
            );
            return;
        }

        if (!window.L) {
            // Keep registration possible without the map:
            // let the citizen type the location manually.
            showMapFallback(
                mapElement,
                "Map unavailable",
                "The map library could not load. You can type the problem location in the box below instead — your complaint can still be submitted."
            );
            setStatus(
                "Map unavailable. Type the problem location below."
            );
            locationInput.readOnly = false;
            locationInput.placeholder =
                "Type the problem location (street, area, landmark)";
            if (locateButton) locateButton.disabled = true;
            if (clearButton) clearButton.disabled = true;
            console.error("CivicTrack map: Leaflet is unavailable.");
            return;
        }

        const map = L.map(mapElement, {
            zoomControl: true,
            scrollWheelZoom: false,
            doubleClickZoom: true,
            minZoom: 3,
            maxZoom: 19
        }).setView([20.5937, 78.9629], 5);

        const tiles = createTileLayer().addTo(map);

        attachTileFallback(
            map,
            tiles,
            mapElement,
            "Map tiles are unavailable right now. You can still tap the map to place a pin, or type the location below."
        );

        /* ---------- Location state ---------- */

        let selectedMarker = null;
        let geocodeTimer = null;
        let activeRequest = null;
        let requestNumber = 0;
        let lastRequestTime = 0;

        const GEOCODING_DELAY = 700;
        const MIN_REQUEST_INTERVAL = 1100;

        function updateCoordinates(position) {
            const latitude = Number(position.lat.toFixed(6));
            const longitude = Number(position.lng.toFixed(6));

            latitudeInput.value = String(latitude);
            longitudeInput.value = String(longitude);

            return { latitude, longitude };
        }

        /* ---------- Reverse geocoding (Nominatim) ---------- */

        function cancelGeocoding() {
            if (geocodeTimer !== null) {
                clearTimeout(geocodeTimer);
                geocodeTimer = null;
            }
            if (activeRequest) {
                activeRequest.abort();
                activeRequest = null;
            }
            requestNumber += 1;
        }

        function getReadableAddress(data) {
            if (!data || !data.address) {
                return data?.display_name || "";
            }

            const address = data.address;
            const parts = [];

            const candidates = [
                address.road ||
                    address.pedestrian ||
                    address.residential ||
                    address.path,
                address.neighbourhood ||
                    address.suburb ||
                    address.quarter,
                address.city ||
                    address.town ||
                    address.village ||
                    address.municipality,
                address.city_district ||
                    address.county ||
                    address.district,
                address.state,
                address.country
            ];

            for (const part of candidates) {
                if (
                    part &&
                    !parts.some(
                        existing =>
                            existing.toLowerCase() === part.toLowerCase()
                    )
                ) {
                    parts.push(part);
                }
            }

            return parts.length > 0
                ? parts.join(", ")
                : data.display_name || "";
        }

        async function reverseGeocode(latitude, longitude, currentRequest) {
            if (activeRequest) activeRequest.abort();

            const controller = new AbortController();
            activeRequest = controller;

            const url = new URL(
                "https://nominatim.openstreetmap.org/reverse"
            );
            url.searchParams.set("format", "jsonv2");
            url.searchParams.set("lat", String(latitude));
            url.searchParams.set("lon", String(longitude));
            url.searchParams.set("zoom", "18");
            url.searchParams.set("addressdetails", "1");

            try {
                const response = await fetch(url, {
                    method: "GET",
                    headers: { "Accept": "application/json" },
                    signal: controller.signal
                });

                if (!response.ok) {
                    throw new Error(
                        `Address service returned HTTP ${response.status}`
                    );
                }

                const data = await response.json();

                if (currentRequest !== requestNumber) return;

                const readableAddress = getReadableAddress(data);
                if (!readableAddress) {
                    throw new Error("No readable address was returned.");
                }

                locationInput.value = readableAddress;
                setStatus(
                    `Address found: ${readableAddress}. You can drag the marker to adjust the location.`
                );
            } catch (error) {
                if (error.name === "AbortError") return;
                if (currentRequest !== requestNumber) return;

                console.error(
                    "CivicTrack reverse geocoding error:",
                    error
                );

                locationInput.value =
                    `Coordinates: ${latitude}, ${longitude}`;
                setStatus(
                    "Address lookup failed. Your exact map coordinates have been retained."
                );
            } finally {
                if (activeRequest === controller) {
                    activeRequest = null;
                }
            }
        }

        function scheduleReverseGeocoding(latitude, longitude) {
            cancelGeocoding();
            const currentRequest = requestNumber;

            locationInput.value = "Finding address...";
            setStatus(
                "Your location is selected. Looking up the street address..."
            );

            const elapsed = Date.now() - lastRequestTime;
            const delay = Math.max(
                GEOCODING_DELAY,
                MIN_REQUEST_INTERVAL - elapsed
            );

            geocodeTimer = setTimeout(() => {
                geocodeTimer = null;
                if (currentRequest !== requestNumber) return;

                lastRequestTime = Date.now();
                reverseGeocode(latitude, longitude, currentRequest);
            }, delay);
        }

        function updateLocationFields(position) {
            const coordinates = updateCoordinates(position);
            scheduleReverseGeocoding(
                coordinates.latitude,
                coordinates.longitude
            );
        }

        /* ---------- Marker selection ---------- */

        function setSelection(position) {
            const valid = validCoordinates(position.lat, position.lng);
            if (!valid) {
                setStatus(
                    "Invalid map location. Please select another point."
                );
                return;
            }

            if (!selectedMarker) {
                selectedMarker = L.marker([valid.lat, valid.lng], {
                    icon: createPinIcon(true),
                    draggable: true,
                    keyboard: true,
                    title: "Selected complaint location",
                    alt: "Selected complaint location"
                }).addTo(map);

                selectedMarker.bindPopup(
                    "<strong>Complaint location</strong><br>Drag this marker to adjust."
                );

                selectedMarker.on("dragend", () => {
                    updateLocationFields(selectedMarker.getLatLng());
                });
            } else {
                selectedMarker.setLatLng([valid.lat, valid.lng]);
            }

            updateLocationFields({ lat: valid.lat, lng: valid.lng });
        }

        map.on("click", event => {
            setSelection(event.latlng);
        });

        /* ---------- Current location ---------- */

        if (locateButton) {
            locateButton.addEventListener("click", () => {
                if (!navigator.geolocation) {
                    setStatus(
                        "Your browser does not support location services."
                    );
                    return;
                }

                locateButton.disabled = true;
                locateButton.textContent = "Locating...";
                setStatus(
                    "Requesting permission to access your location..."
                );

                navigator.geolocation.getCurrentPosition(
                    position => {
                        const coordinates = L.latLng(
                            position.coords.latitude,
                            position.coords.longitude
                        );

                        map.setView(coordinates, 17);
                        setSelection(coordinates);

                        locateButton.disabled = false;
                        locateButton.textContent =
                            "Use my current location";
                    },
                    error => {
                        const messages = {
                            1: "Location permission was denied. Select a point manually.",
                            2: "Your current location is unavailable.",
                            3: "Location request timed out. Try again."
                        };

                        setStatus(
                            messages[error.code] ||
                                "Unable to determine your location."
                        );

                        locateButton.disabled = false;
                        locateButton.textContent =
                            "Use my current location";
                    },
                    {
                        enableHighAccuracy: true,
                        timeout: 12000,
                        maximumAge: 60000
                    }
                );
            });
        }

        /* ---------- Clear + form reset ---------- */

        function clearSelection() {
            cancelGeocoding();

            if (selectedMarker) {
                map.removeLayer(selectedMarker);
                selectedMarker = null;
            }

            latitudeInput.value = "";
            longitudeInput.value = "";
            locationInput.value = "";

            setStatus(
                "No location selected. Tap the map to choose the problem location."
            );
        }

        if (clearButton) {
            clearButton.addEventListener("click", clearSelection);
        }

        const form = mapElement.closest("form");
        if (form) {
            form.addEventListener("reset", () => {
                requestAnimationFrame(clearSelection);
            });
        }

        /* ---------- Public picker API ---------- */

        window.CivicTrackMap = Object.freeze({
            getSelection() {
                const coordinates = validCoordinates(
                    latitudeInput.value,
                    longitudeInput.value
                );
                if (!coordinates) return null;

                return {
                    latitude: coordinates.lat,
                    longitude: coordinates.lng,
                    address: locationInput.value
                };
            },

            clearSelection
        });
    }

    /* =====================================================
       BOOTSTRAP — whichever container the page provides
       ===================================================== */

    const pickerElement = document.getElementById(
        "complaint-location-map"
    );
    if (pickerElement) initPicker(pickerElement);

    const displayElement = document.getElementById("complaints-map");
    if (displayElement) initDisplayMap(displayElement);

})();
