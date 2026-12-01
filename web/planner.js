"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("trip-form");
const origin = byId("origin");
const destination = byId("destination");
const progress = byId("progress");
const resultPanel = byId("result");
const mapElement = byId("map");
const mapNotice = byId("map-notice");
const fitButton = byId("fit-route");
const stationsButton = byId("all-stations");
const stationStatus = byId("station-status");
const regenerateButton = byId("regenerate-prices");
const busyButtons = ["submit", "example-stop", "example-direct", "regenerate-prices"].map(byId);
const locations = {
    Amstetten: { lon: 14.870913, lat: 48.122971 },
    Baden: { lon: 16.233679, lat: 48.006164 },
    Bregenz: { lon: 9.746725, lat: 47.503517 },
    Dornbirn: { lon: 9.741718, lat: 47.4125 },
    Eisenstadt: { lon: 16.527177, lat: 47.846391 },
    Feldkirch: { lon: 9.598142, lat: 47.237781 },
    Graz: { lon: 15.4392, lat: 47.0667 },
    Innsbruck: { lon: 11.397995, lat: 47.269169 },
    Klagenfurt: { lon: 14.308586, lat: 46.624293 },
    "Krems an der Donau": { lon: 15.613201, lat: 48.410925 },
    Kufstein: { lon: 12.168576, lat: 47.583471 },
    Leoben: { lon: 15.096067, lat: 47.381222 },
    Linz: { lon: 14.2858, lat: 48.2914 },
    Salzburg: { lon: 13.045229, lat: 47.809408 },
    "St. Pölten": { lon: 15.623475, lat: 48.203198 },
    Steyr: { lon: 14.420629, lat: 48.039795 },
    Vienna: { lon: 16.3692842, lat: 48.2024484 },
    Villach: { lon: 13.847981, lat: 46.616059 },
    Wels: { lon: 14.025099, lat: 48.15764 },
    "Wiener Neustadt": { lon: 16.240706, lat: 47.812719 },
};
const endpointControls = [
    { select: origin, button: byId("pick-origin"), pinLabel: "Start pin", role: "start" },
    { select: destination, button: byId("pick-destination"), pinLabel: "Destination pin", role: "destination" },
];
const customValue = "custom";
let picking = null;
let tripInputsVersion = 0;

const number = new Intl.NumberFormat("en", { maximumFractionDigits: 2 });
const litres = new Intl.NumberFormat("en", { maximumFractionDigits: 3 });
const euros = new Intl.NumberFormat("en", { style: "currency", currency: "EUR" });
const unitPrice = new Intl.NumberFormat("en", { style: "currency", currency: "EUR", maximumFractionDigits: 3 });
const distance = (km) => Number(km) > 0 && Number(km) < 1
    ? `${number.format(Number(km) * 1000)} m` : `${number.format(km)} km`;
const fulfilled = new Set(["direct", "stop", "prices_unavailable", "no_feasible_stop"]);
const errorMessages = {
    outside_austria: "Choose an origin and destination in Austria.",
    no_route: "No drivable route was found between those points.",
    border_restricted_route: "The routing service chose a road outside Austria. Try another trip.",
    routing_unavailable: "Road routing is unavailable. Check that OSRM is running.",
    planning_search_unavailable: "The fuel-stop search ran out of time. Try a smaller maximum detour or a shorter trip.",
    boundary_unavailable: "The worker could not read the Austrian map boundary.",
    stations_unavailable: "The station catalogue is unavailable. Check the worker’s local data.",
    station_capacity_unavailable: "The online station lookup returned too many matches. Use the local station catalogue.",
    station_catalogue_unavailable: "The local station catalogue is unavailable. Try again once the worker is ready.",
    worker_unavailable: "The planning worker is unavailable. Try again once it’s running.",
    worker_timeout: "The planning worker timed out. Try again.",
    attempt_expired: "The planning job expired. Try again.",
    job_deadline_exceeded: "The trip could not finish within 90 seconds, including time in the queue.",
    database_unavailable: "The trip database is unavailable. Try again shortly.",
    generated_prices_disabled: "Price regeneration is available when generated station prices are active.",
};

for (const { select } of endpointControls) {
    for (const city of Object.keys(locations)) select.add(new Option(city, city));
}
origin.value = "Vienna";
destination.value = "Graz";

let map;
let mapLayers;
let routeBounds;
let stationLayer;
let stationRenderer;
let stationPrices;
if (window.L) {
    map = L.map(mapElement, { scrollWheelZoom: false }).setView([47.65, 14.9], 7);
    mapLayers = L.featureGroup().addTo(map);
    map.createPane("stationCatalogue").style.zIndex = "350";
    stationRenderer = L.canvas({ pane: "stationCatalogue" });
    stationsButton.disabled = false;
    endpointControls.forEach(({ button }) => { button.disabled = false; });
    map.on("click", ({ latlng }) => pickPoint(latlng));
    map.attributionControl.setPrefix(false);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).on("tileerror", () => {
        mapNotice.textContent = "Some background map tiles could not load.";
        mapNotice.hidden = false;
    }).on("loading", () => {
        mapNotice.hidden = true;
    }).addTo(map);
    map.attributionControl.addAttribution("Road routing by OSRM");
} else {
    mapNotice.textContent = "The map library couldn’t load. Trip results are still available below.";
    mapNotice.hidden = false;
}

function setProgress(message, state) {
    progress.textContent = message;
    progress.dataset.state = state;
}

function selectedEndpoint({ select, point, pinLabel }) {
    return select.value === customValue ? { point, label: pinLabel, value: customValue } :
        { point: locations[select.value], label: select.value, value: select.value };
}

function setEndpoint(control, { point, value }) {
    if (value === customValue) {
        control.point = point;
        if (!control.customOption) {
            control.customOption = new Option("", customValue);
            control.select.add(control.customOption);
        }
        control.customOption.textContent = `${control.pinLabel} (${point.lat.toFixed(4)}, ${point.lon.toFixed(4)})`;
    }
    control.select.value = value;
}

function setPicking(control) {
    picking = control;
    endpointControls.forEach((item) => item.button.setAttribute("aria-pressed", String(item === control)));
    mapElement.classList.toggle("is-picking", Boolean(control));
    showNote("map-pick-hint", control ?
        `Click a road to set the ${control.role}. You can also pan with the arrow keys and press Enter.` : "");
    if (control) {
        map.closePopup();
        mapElement.scrollIntoView({ block: "nearest" });
        mapElement.focus({ preventScroll: true });
    }
}

function pickPoint(latlng) {
    if (!picking) return;
    const { lat, lng } = map.wrapLatLng(latlng);
    setEndpoint(picking, { point: { lat, lon: lng }, value: customValue });
    tripInputsChanged(false);
}

function tripInputsChanged(fit = true) {
    tripInputsVersion += 1;
    setPicking(null);
    resultPanel.hidden = true;
    const [start, end] = endpointControls.map(selectedEndpoint);
    byId("route-caption").textContent = `${start.label} to ${end.label}`;
    drawTrip(start, end, null, fit);
    setProgress("Ready to plan", "");
}

function fitRoute() {
    if (routeBounds?.isValid()) {
        map.fitBounds(routeBounds, { padding: [47, 47], maxZoom: 13, animate: false });
    }
}

function stationPopup(station, offers) {
    const popup = document.createElement("div");
    const name = document.createElement("strong");
    const fuel = document.createElement("p");
    const id = document.createElement("small");
    name.textContent = station.name;
    const labels = { diesel: "Diesel", petrol95: "Petrol 95" };
    fuel.textContent = `${station.fuel_types.map((type) => labels[type] || type).join(" · ")} | Open ${station.opening_hours}`;
    id.textContent = `Station ID: ${station.id}`;
    popup.append(name, fuel);
    if (offers) {
        const prices = document.createElement("p");
        const values = Object.entries(offers).map(([type, value]) => `${labels[type] || type} ${unitPrice.format(value)}/L`);
        prices.textContent = `Generated prices · ${values.join(" · ")}`;
        popup.append(prices);
    }
    popup.append(id);
    return popup;
}

async function toggleStations() {
    const shown = stationsButton.getAttribute("aria-pressed") === "true";
    if (shown) {
        map.closePopup();
        stationLayer.remove();
        stationsButton.setAttribute("aria-pressed", "false");
        byId("catalogue-legend").hidden = true;
        stationStatus.textContent = "";
        fitRoute();
        return;
    }

    stationsButton.disabled = true;
    stationStatus.textContent = "Loading stations…";
    try {
        if (!stationLayer) {
            const { stations, generated_prices: prices } = await request("/stations");
            stationPrices = prices;
            if (!stations.length) {
                stationStatus.textContent = "The catalogue has no stations.";
                return;
            }
            const dots = stations.map((station) => L.circleMarker([station.point.lat, station.point.lon], {
                renderer: stationRenderer, radius: 5, color: "#f0fff9", weight: 1.4,
                fillColor: "#168066", fillOpacity: .88,
            }).bindPopup(() => stationPopup(station, stationPrices?.[station.id])));
            stationLayer = L.featureGroup(dots);
        }
        stationLayer.addTo(map);
        stationsButton.setAttribute("aria-pressed", "true");
        byId("catalogue-legend").hidden = false;
        stationStatus.textContent = `${number.format(stationLayer.getLayers().length)} stations in the local catalogue. Click a dot for details.`;
        map.fitBounds(stationLayer.getBounds(), { padding: [32, 32], maxZoom: 13, animate: false });
    } catch (error) {
        stationStatus.textContent = error.name === "TypeError" || error.name === "TimeoutError"
            ? "Couldn’t load the station catalogue. Check that Docker is running."
            : error.message;
    } finally {
        stationsButton.disabled = false;
    }
}

async function loadPriceConfig() {
    try {
        const config = await request("/fuel-prices/config", { cache: "no-store" });
        regenerateButton.hidden = config.generated_prices_enabled !== true;
    } catch {
        // Keep regeneration hidden until the API confirms it is available.
    }
}

async function regeneratePrices() {
    const replan = !resultPanel.hidden;
    const stationsWereDisabled = stationsButton.disabled;
    stationsButton.disabled = true;
    busyButtons.forEach((button) => { button.disabled = true; });
    stationStatus.textContent = "Generating new fuel prices…";
    let regenerated = false;
    try {
        await request("/fuel-prices/regenerate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: "{}",
        });
        regenerated = true;
        resultPanel.hidden = true;
        map?.closePopup();
        stationPrices = null;
        if (stationLayer) {
            const catalogue = await request("/stations");
            stationPrices = catalogue.generated_prices;
        }
        stationStatus.textContent = "Fuel prices updated for all stations.";
    } catch (error) {
        stationStatus.textContent = regenerated ? "Fuel prices updated. Reload the map to see station prices." : error.message;
    } finally {
        stationsButton.disabled = stationsWereDisabled;
        busyButtons.forEach((button) => { button.disabled = false; });
    }
    if (regenerated && replan) form.requestSubmit();
}

function marker(point, text, symbol, kind) {
    const icon = L.divIcon({ className: `map-marker ${kind}`, html: symbol, iconSize: [27, 27] });
    const label = document.createElement("span");
    label.textContent = text;
    L.marker([point.lat, point.lon], { icon, title: text, alt: text })
        .bindTooltip(label, { direction: "top", offset: [0, -13] })
        .addTo(mapLayers);
}

function drawTrip(start, end, result, fit = true) {
    byId("alternate-legend").hidden = !result?.runner_up || !map;
    if (!map) return;
    mapLayers.clearLayers();
    const alternative = result?.runner_up;
    if (alternative) {
        L.geoJSON(alternative.route.geometry, {
            style: { color: "#7748b7", weight: 5, dashArray: "8 9", opacity: .9 },
        }).addTo(mapLayers);
        marker(alternative.station.point, `Runner-up · ${alternative.station.name}`, "2", "alternate");
    }
    if (result?.route) {
        L.geoJSON(result.route.geometry, { style: { color: "#fff", weight: 9, opacity: .9 } }).addTo(mapLayers);
        L.geoJSON(result.route.geometry, { style: { color: "#016bce", weight: 5 } }).addTo(mapLayers);
    }
    marker(start.point, `Origin · ${start.label}`, "A", "start");
    marker(end.point, `Destination · ${end.label}`, "B", "end");
    const stops = result?.stops?.length ? result.stops.map((stop) => stop.station) :
        result?.station ? [result.station] : [];
    stops.forEach((station, index) => marker(station.point, `Stop ${index + 1} · ${station.name}`,
        stops.length > 1 ? String(index + 1) : "F", "fuel"));
    routeBounds = mapLayers.getBounds();
    fitButton.disabled = !routeBounds.isValid();
    if (fit && stationsButton.getAttribute("aria-pressed") !== "true") fitRoute();
}

function addMetric(label, value) {
    const item = document.createElement("div");
    const title = document.createElement("dt");
    const amount = document.createElement("dd");
    title.textContent = label;
    amount.textContent = value;
    item.append(title, amount);
    byId("metrics").append(item);
}

function showNote(id, message) {
    const note = byId(id);
    note.textContent = message;
    note.hidden = !message;
}

function quoteAge(timestamp) {
    if (!timestamp) return "";
    const seconds = Math.floor((Date.now() - Date.parse(timestamp)) / 1000);
    if (!Number.isFinite(seconds) || seconds < 0) return "";
    if (seconds < 60) return seconds === 0 ? "Just now" : `${seconds}s ago`;
    if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
    return `${Math.floor(seconds / 3600)} h ago`;
}

function showResult(start, end, trip, result) {
    const stops = result.stops ?? [];
    const multiStop = stops.length > 1;
    const stopTitle = multiStop ? `${stops.length} refueling stops` : result.station?.name;
    const outcomes = {
        direct: ["Direct route", "No fuel stop needed"],
        stop: ["Estimated cost", stopTitle],
        prices_unavailable: [multiStop ? "Refueling route" : "Least-detour stop", stopTitle],
        no_feasible_stop: ["No fuel stop found", "No feasible refueling plan"],
    };
    const [outcome, title] = outcomes[result.status];
    byId("outcome").textContent = outcome;
    byId("result-title").textContent = title;
    resultPanel.dataset.outcome = result.status;
    byId("metrics").replaceChildren();

    if (result.route) {
        addMetric("Distance", distance(result.route.distance_km));
        addMetric("Driving time", `${Math.round(Number(result.route.duration_s) / 60)} min`);
    }
    if (result.station || multiStop) {
        addMetric(multiStop ? "Total to buy" : "Buy", `${litres.format(result.litres_to_buy)} L`);
        addMetric("Detour", distance(result.detour_km));
        addMetric("Est. cost", result.estimated_cost_eur == null ? "Unavailable" : euros.format(result.estimated_cost_eur));
    }
    if (result.price_eur_per_l != null) addMetric("Price per litre", unitPrice.format(result.price_eur_per_l));
    const age = quoteAge(result.price_timestamp);
    if (age) addMetric("Quote age", age);
    if (result.fuel_burned_l != null) addMetric("Fuel burned", `${litres.format(result.fuel_burned_l)} L`);
    if (result.arrival_fuel_l != null) addMetric("Arrival fuel", `${litres.format(result.arrival_fuel_l)} L`);

    const stopList = byId("fuel-stops");
    stopList.replaceChildren();
    stopList.hidden = !multiStop;
    if (multiStop) {
        for (const stop of stops) {
            const item = document.createElement("li");
            const station = document.createElement("strong");
            station.textContent = stop.station.name;
            const price = stop.price_eur_per_l == null ? "" : ` · ${unitPrice.format(stop.price_eur_per_l)}/L`;
            const stopAge = quoteAge(stop.price_timestamp);
            item.append(station, ` · Buy ${litres.format(stop.litres_to_buy)} L${price}${stopAge ? ` · Quote ${stopAge.toLowerCase()}` : ""}`);
            stopList.append(item);
        }
    }

    let priceNote = "";
    if (result.status === "prices_unavailable") priceNote = multiStop ?
        "A complete fuel price estimate is unavailable for this route." :
        "No usable fuel prices. This stop adds the least driving distance.";
    if (result.status === "stop" && !result.ranking_complete) priceNote = "The price comparison is incomplete.";
    if (result.status === "stop" && result.price_source) {
        priceNote = [priceNote, `Price source: ${result.price_source}.`].filter(Boolean).join(" ");
    }
    if (result.status === "no_feasible_stop") priceNote = "The stations checked did not meet the trip’s fuel and detour requirements.";
    showNote("price-note", priceNote);
    const next = result.runner_up;
    const nextAge = quoteAge(next?.price_timestamp);
    showNote("runner-up", next
        ? `Runner-up: ${next.station.name} · ${euros.format(next.estimated_cost_eur)}${nextAge ? ` · Quote ${nextAge.toLowerCase()}` : ""} · ${euros.format(result.savings_eur)} savings at the recommended stop`
        : "");
    showNote("coverage", result.status === "direct" ? "" :
        `${result.stations_compared} checked · ${result.feasible_stations} feasible · ${result.priced_stations} priced`);

    const maps = byId("open-maps");
    maps.hidden = !result.route || multiStop;
    if (!maps.hidden) {
        const coordinates = ({ lat, lon }) => `${lat},${lon}`;
        const url = new URL("https://www.google.com/maps/dir/");
        url.search = new URLSearchParams({
            api: "1",
            origin: coordinates(trip.origin),
            destination: coordinates(trip.destination),
            travelmode: "driving",
        });
        if (result.station) url.searchParams.set("waypoints", coordinates(result.station.point));
        maps.href = url.href;
    }
    resultPanel.hidden = false;
    drawTrip(start, end, result);
}

async function request(path, options) {
    const response = await fetch(path, { ...options, signal: AbortSignal.timeout(8000) });
    const payload = await response.json();
    if (!response.ok) {
        if (response.status === 422) throw new Error("Check the trip and fuel values, then try again.");
        throw new Error(errorMessages[payload.detail?.status] || `The trip API returned HTTP ${response.status}.`);
    }
    return payload;
}

async function planTrip(event) {
    event.preventDefault();
    setPicking(null);
    const [start, end] = endpointControls.map(selectedEndpoint);
    const version = tripInputsVersion;
    const values = new FormData(form);
    if (start.point.lat === end.point.lat && start.point.lon === end.point.lon) {
        setProgress("Choose a different destination.", "error");
        return;
    }
    const trip = {
        origin: start.point,
        destination: end.point,
        fuel_type: values.get("fuel_type"),
        current_fuel_l: Number(values.get("current_fuel_l")),
        tank_capacity_l: Number(values.get("tank_capacity_l")),
        consumption_l_per_100km: Number(values.get("consumption_l_per_100km")),
        arrival_reserve_l: Number(values.get("arrival_reserve_l")),
        max_detour_km: values.get("max_detour_km") === "" ? null : Number(values.get("max_detour_km")),
    };
    if (Math.max(trip.current_fuel_l, trip.arrival_reserve_l, 1) > trip.tank_capacity_l) {
        setProgress("Current fuel, reserve, and the 1 L stop buffer must fit in the tank.", "error");
        return;
    }

    form.setAttribute("aria-busy", "true");
    busyButtons.forEach((button) => { button.disabled = true; });
    resultPanel.hidden = true;
    byId("route-caption").textContent = `${start.label} to ${end.label}`;
    drawTrip(start, end);
    setProgress("Submitting trip…", "pending");
    try {
        const receipt = await request("/trip-plans", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(trip),
        });
        const deadline = performance.now() + 95000;
        const explainWait = {
            QUEUED: "Queued for the planning worker…",
            RUNNING: "Checking roads and fuel stops…",
        };
        let job = receipt;
        while (version === tripInputsVersion && explainWait[job.status] && performance.now() < deadline) {
            if (progress.textContent !== explainWait[job.status]) setProgress(explainWait[job.status], "pending");
            await new Promise((resolve) => setTimeout(resolve, 600));
            if (version !== tripInputsVersion) return;
            job = await request(`/trip-plans/${encodeURIComponent(receipt.id)}`);
        }
        if (version !== tripInputsVersion) return;
        if (job.status === "FAILED") throw new Error(errorMessages[job.error?.status] || "The worker couldn’t plan this trip.");
        if (job.status !== "SUCCEEDED") throw new Error("The trip is still processing. Try again shortly.");
        if (!fulfilled.has(job.result?.status)) throw new Error("The worker returned an unrecognized result.");
        showResult(start, end, trip, job.result);
        setProgress("Trip checked", "complete");
    } catch (error) {
        if (version !== tripInputsVersion) return;
        setProgress(error.name === "TypeError" || error.name === "TimeoutError"
            ? "Couldn’t reach the local trip API. Check that Docker is running."
            : error.message, "error");
    } finally {
        form.removeAttribute("aria-busy");
        busyButtons.forEach((button) => { button.disabled = false; });
    }
}

function runExample(fuel) {
    form.reset();
    origin.value = "Vienna";
    destination.value = "Graz";
    form.elements.current_fuel_l.value = fuel;
    form.requestSubmit();
}

form.addEventListener("submit", planTrip);
form.querySelector(".vehicle").addEventListener("input", () => tripInputsChanged(false));
for (const control of endpointControls) {
    control.select.addEventListener("change", () => tripInputsChanged());
    control.button.addEventListener("click", () => setPicking(picking === control ? null : control));
}
mapElement.addEventListener("keydown", (event) => {
    if (picking && event.target === mapElement && event.key === "Enter") {
        event.preventDefault();
        const { button } = picking;
        pickPoint(map.getCenter());
        button.focus({ preventScroll: true });
    }
});
document.addEventListener("keydown", (event) => {
    if (picking && event.key === "Escape") {
        const { button } = picking;
        setPicking(null);
        button.focus({ preventScroll: true });
    }
});
byId("swap").addEventListener("click", () => {
    const [start, end] = endpointControls.map(selectedEndpoint);
    setEndpoint(endpointControls[0], end);
    setEndpoint(endpointControls[1], start);
    tripInputsChanged();
});
byId("example-stop").addEventListener("click", () => runExample(8));
byId("example-direct").addEventListener("click", () => runExample(35));
fitButton.addEventListener("click", fitRoute);
stationsButton.addEventListener("click", toggleStations);
regenerateButton.addEventListener("click", regeneratePrices);
loadPriceConfig();
runExample(8);
