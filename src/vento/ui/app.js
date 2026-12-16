/* Vento 3-Zone Controller — Safe Plain-Text DOM Binding (textContent & createElementNS only) */
(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const DAY_RESET_MS = 300000;
  const GEO = window.VENTO_WORLD_GEO || {
    graticule: { step: 30, latMin: -60, latMax: 60, lonMin: -180, lonMax: 180 },
    landmasses: [],
    borders: [],
  };

  const params = new URLSearchParams(window.location.search);
  if (params.has("boot")) {
    window.history.replaceState({}, "Vento", "/");
  }

  let state = null;
  let activeView = "dashboard";
  let currentScene = "storm";
  let showCondensation = true;
  let dayResetTimer = null;
  let activeSideFacts = null;
  let sideFactsPhotoReqId = 0;
  const countryPhotoCache = new Map();

  // Corner World Map interactive state
  let mapZoom = 1.0;
  let mapCenterLon = 12.0;
  let mapCenterLat = 18.0;
  let draggingMap = false;
  let mapDragMoved = false;
  let prevMx = 0;
  let prevMy = 0;
  let mapScreenPins = [];
  let hoveredMapCity = null;

  // Interactive 3D Globe state
  let globeYaw = 0.12;
  let globePitch = 0.42;
  let targetYaw = 0.12;
  let targetPitch = 0.42;
  let globeZoom = 1.0;
  let targetGlobeZoom = 1.0;
  let velYaw = 0;
  let velPitch = 0;
  let draggingGlobe = false;
  let globeDragMoved = false;
  let prevGx = 0;
  let prevGy = 0;
  let globeScreenPins = [];
  let hoveredGlobeCity = null;

  // Live 24h Charts interactive state
  let scrubHourIndex = 0;
  let activeEnvSeries = "all";

  async function callIpc(action, payload = {}) {
    const resp = await fetch("/api/ipc", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, payload }),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const body = await resp.json();
    if (!body.ok) throw new Error(body.error || "Request failed");
    return body.data;
  }

  function showToast(msg) {
    const el = document.getElementById("toast-banner");
    if (!el) return;
    el.textContent = String(msg);
    el.classList.remove("hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("hidden"), 3200);
  }

  function setVaultOverlayVisible(visible, errorMsg = "") {
    const overlay = document.getElementById("vault-lock-overlay");
    const errEl = document.getElementById("vault-unlock-error");
    const inp = document.getElementById("vault-unlock-input");
    if (!overlay) return;
    overlay.classList.toggle("hidden", !visible);
    if (errEl) {
      if (errorMsg) {
        errEl.textContent = errorMsg;
        errEl.classList.remove("hidden");
      } else {
        errEl.textContent = "";
        errEl.classList.add("hidden");
      }
    }
    if (visible && inp) {
      inp.value = "";
      setTimeout(() => inp.focus(), 50);
    }
  }

  function applyStatePayload(nextState) {
    if (nextState && nextState.locked) {
      state = nextState;
      clearTimeout(dayResetTimer);
      setVaultOverlayVisible(true);
      return false;
    }
    const prevCatalog = state && Array.isArray(state.catalogCities) ? state.catalogCities : [];
    state = nextState;
    if (state && !Array.isArray(state.catalogCities) && prevCatalog.length) {
      state.catalogCities = prevCatalog;
    }
    setVaultOverlayVisible(false);
    return true;
  }

  // Minimalist 1.5px-stroke monochrome vector weather icons
  function createWeatherIcon(iconKey) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.5");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");

    const path = (d) => {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", d);
      svg.appendChild(p);
    };
    const circle = (cx, cy, r) => {
      const c = document.createElementNS(SVG_NS, "circle");
      c.setAttribute("cx", String(cx));
      c.setAttribute("cy", String(cy));
      c.setAttribute("r", String(r));
      svg.appendChild(c);
    };

    if (iconKey === "sun") {
      circle(12, 12, 4.2);
      path("M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M18.7 5.3l-1.6 1.6M6.9 17.1l-1.6 1.6");
    } else if (iconKey === "storm") {
      path("M6.5 16.5a4.2 4.2 0 0 1-.4-8.35A5.6 5.6 0 0 1 17.2 9.5a3.8 3.8 0 0 1 .6 7H6.5z");
      path("M12.5 13.5l-2 3.8h2.6l-1.5 3.7");
    } else if (iconKey === "rain") {
      path("M6.5 16a4.2 4.2 0 0 1-.4-8.35A5.6 5.6 0 0 1 17.2 9a3.8 3.8 0 0 1 .6 7H6.5z");
      path("M8.8 19l-.9 2.4M12.4 19l-.9 2.4M16 19l-.9 2.4");
    } else if (iconKey === "snow") {
      path("M6.5 16a4.2 4.2 0 0 1-.4-8.35A5.6 5.6 0 0 1 17.2 9a3.8 3.8 0 0 1 .6 7H6.5z");
      circle(9, 19.8, 0.8);
      circle(12.5, 20.5, 0.8);
      circle(16, 19.8, 0.8);
    } else if (iconKey === "cloud-sun") {
      path("M8.5 8.2a3.4 3.4 0 0 1 5.8-2.4M11.2 3v1.4M17.5 5.6l-1 1");
      path("M6.8 17.5a4 4 0 0 1-.3-7.95A5.4 5.4 0 0 1 17 10.8a3.7 3.7 0 0 1 .4 6.7H6.8z");
    } else {
      path("M6.8 17.5a4.2 4.2 0 0 1-.4-8.35A5.6 5.6 0 0 1 17.2 10.5a3.8 3.8 0 0 1 .6 7H6.8z");
    }
    return svg;
  }

  function cubicBezierSpline(pts) {
    if (!pts.length) return "";
    if (pts.length === 1) return `M ${pts[0].x} ${pts[0].y}`;
    let d = `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[Math.max(0, i - 1)];
      const p1 = pts[i];
      const p2 = pts[i + 1];
      const p3 = pts[Math.min(pts.length - 1, i + 2)];
      const c1x = p1.x + (p2.x - p0.x) / 6;
      const c1y = p1.y + (p2.y - p0.y) / 6;
      const c2x = p2.x - (p3.x - p1.x) / 6;
      const c2y = p2.y - (p3.y - p1.y) / 6;
      d += ` C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
    }
    return d;
  }

  // =========================================================================
  // VIEW SWITCHING & ZONE 2 VISIBILITY
  // =========================================================================
  function switchView(viewName) {
    const valid = new Set(["dashboard", "charts", "globe", "saved", "settings"]);
    const next = valid.has(viewName) ? viewName : "dashboard";
    activeView = next;
    document.body.setAttribute("data-active-view", next);

    document.querySelectorAll(".rail-nav-btn[data-nav]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-nav") === next);
    });

    for (const v of valid) {
      const sec = document.getElementById(`view-${v}`);
      if (sec) sec.classList.toggle("hidden", v !== next);
    }

    const zone2 = document.getElementById("zone2-drawer");
    if (zone2) {
      zone2.classList.toggle("hidden", next !== "dashboard");
      if (next !== "dashboard") zone2.classList.remove("force-visible");
    }

    if (next === "globe") {
      // Dock City Side-Facts cleanly beside the 3D Globe
      if (activeSideFacts) {
        mountSideFacts(activeSideFacts, "globe");
      } else if (state && state.cityFacts) {
        mountSideFacts(state.cityFacts, "globe");
      } else if (state && state.location) {
        mountSideFacts(buildFallbackFactsFromLocation(state.location), "globe");
      }
      renderGlobe3D();
    } else if (next === "dashboard") {
      if (activeSideFacts && !document.getElementById("city-sidefacts-panel").classList.contains("hidden")) {
        mountSideFacts(activeSideFacts, "dashboard");
      }
      renderCornerMap();
    } else if (next === "charts" && state) {
      renderChartsView();
    }
  }

  // =========================================================================
  // 5-MINUTE FORECAST DAY AUTO-RESET TIMER
  // =========================================================================
  function scheduleDayAutoReset() {
    clearTimeout(dayResetTimer);
    if (!state || state.locked) return;
    const selIdx = Number(state.selectedDayIndex || 0);
    if (selIdx <= 0) return;

    const updatedAtSec = Number(
      state.selectedDayUpdatedAt ??
      (state.settings && state.settings.selected_day_updated_at) ??
      0
    );
    const remainingMs = updatedAtSec > 0
      ? Math.max(250, updatedAtSec * 1000 + DAY_RESET_MS - Date.now())
      : DAY_RESET_MS;

    dayResetTimer = setTimeout(async () => {
      try {
        const res = await callIpc("select_day", { day_index: 0 });
        if (applyStatePayload(res)) {
          renderAll();
        }
      } catch (_err) {
        // Ignore silent reset failure when offline/locked
      }
    }, remainingMs);
  }

  async function selectDay(dayIndex) {
    try {
      const res = await callIpc("select_day", { day_index: dayIndex });
      if (applyStatePayload(res)) {
        renderAll();
      }
    } catch (e) {
      showToast(e.message);
    }
  }

  // =========================================================================
  // ZONE 2 AQI SPLINE & BOTTOM 7-DAY ILLUMINATED SPLINE
  // =========================================================================
  function renderAqiSpline(cur) {
    const svg = document.getElementById("z2-aqi-svg");
    const badge = document.getElementById("z2-callout-badge");
    if (!svg || !badge) return;
    svg.replaceChildren();

    const defs = document.createElementNS(SVG_NS, "defs");
    const grad = document.createElementNS(SVG_NS, "linearGradient");
    grad.setAttribute("id", "cyanAmberGrad");
    grad.setAttribute("x1", "0%");
    grad.setAttribute("y1", "100%");
    grad.setAttribute("x2", "100%");
    grad.setAttribute("y2", "0%");
    for (const [off, col] of [["0%", "#38bdf8"], ["55%", "#e0f2fe"], ["100%", "#f59e0b"]]) {
      const st = document.createElementNS(SVG_NS, "stop");
      st.setAttribute("offset", off);
      st.setAttribute("stop-color", col);
      grad.appendChild(st);
    }
    defs.appendChild(grad);
    svg.appendChild(defs);

    const p0 = { x: 18, y: 80 };
    const p1 = { x: 145, y: 74 };
    const p2 = { x: 226, y: 14 };

    const curve = document.createElementNS(SVG_NS, "path");
    curve.setAttribute("d", `M ${p0.x} ${p0.y} Q ${p1.x} ${p1.y} ${p2.x} ${p2.y}`);
    curve.setAttribute("fill", "none");
    curve.setAttribute("stroke", "url(#cyanAmberGrad)");
    curve.setAttribute("stroke-width", "2.6");
    curve.setAttribute("stroke-linecap", "round");
    svg.appendChild(curve);

    const t = Math.min(0.90, Math.max(0.28, (cur.aqiScore || 23) / 110));
    const nx = (1 - t) * (1 - t) * p0.x + 2 * (1 - t) * t * p1.x + t * t * p2.x;
    const ny = (1 - t) * (1 - t) * p0.y + 2 * (1 - t) * t * p1.y + t * t * p2.y;

    const cross = document.createElementNS(SVG_NS, "line");
    cross.setAttribute("x1", (nx - 18).toFixed(1));
    cross.setAttribute("y1", ny.toFixed(1));
    cross.setAttribute("x2", (nx + 22).toFixed(1));
    cross.setAttribute("y2", ny.toFixed(1));
    cross.setAttribute("stroke", "rgba(255, 255, 255, 0.7)");
    cross.setAttribute("stroke-width", "1.3");
    svg.appendChild(cross);

    const node = document.createElementNS(SVG_NS, "circle");
    node.setAttribute("cx", nx.toFixed(1));
    node.setAttribute("cy", ny.toFixed(1));
    node.setAttribute("r", "4.8");
    node.setAttribute("fill", "#14171c");
    node.setAttribute("stroke", "#ffffff");
    node.setAttribute("stroke-width", "2.2");
    svg.appendChild(node);

    badge.textContent = cur.aqiLevel || "Safe";
    const pctLeft = Math.max(36, Math.min(88, (nx / 248) * 100));
    const pctTop = Math.max(34, Math.min(82, 32 + (ny / 92) * 66));
    badge.style.left = `${pctLeft}%`;
    badge.style.top = `${pctTop}%`;
  }

  function renderBottomSpline(daily, selectedIdx) {
    const topNodes = document.getElementById("spline-nodes-top");
    const svg = document.getElementById("spline-wave-svg");
    const botDays = document.getElementById("spline-days-bottom");
    if (!topNodes || !svg || !botDays || !daily || !daily.length) return;

    topNodes.replaceChildren();
    svg.replaceChildren();
    botDays.replaceChildren();

    const days7 = daily.slice(0, 7);
    const activeIdx = Math.min(selectedIdx, days7.length - 1);
    const temps = days7.map((d) => d.temp);
    const minT = Math.min(...temps) - 2.5;
    const maxT = Math.max(...temps) + 2.5;
    const span = Math.max(1, maxT - minT);

    const W = 860;
    const H = 112;
    const colW = W / days7.length;

    const pts = days7.map((d, idx) => ({
      x: colW * idx + colW * 0.5,
      y: H - 22 - ((d.temp - minT) / span) * 62,
    }));

    const extendedPts = [
      { x: 0, y: Math.min(H - 12, pts[0].y + 12) },
      ...pts,
      { x: W, y: Math.min(H - 12, pts[pts.length - 1].y + 10) },
    ];

    const defs = document.createElementNS(SVG_NS, "defs");
    const lineGrad = document.createElementNS(SVG_NS, "linearGradient");
    lineGrad.setAttribute("id", "splineStrokeGrad");
    lineGrad.setAttribute("x1", "0%");
    lineGrad.setAttribute("y1", "0%");
    lineGrad.setAttribute("x2", "100%");
    lineGrad.setAttribute("y2", "0%");
    for (const [off, col] of [["0%", "rgba(255,255,255,0.65)"], ["50%", "#fde68a"], ["100%", "rgba(255,255,255,0.65)"]]) {
      const st = document.createElementNS(SVG_NS, "stop");
      st.setAttribute("offset", off);
      st.setAttribute("stop-color", col);
      lineGrad.appendChild(st);
    }

    const fillGrad = document.createElementNS(SVG_NS, "linearGradient");
    fillGrad.setAttribute("id", "splineAreaGrad");
    fillGrad.setAttribute("x1", "0");
    fillGrad.setAttribute("y1", "0");
    fillGrad.setAttribute("x2", "0");
    fillGrad.setAttribute("y2", "1");
    for (const [off, op] of [["0%", "0.22"], ["100%", "0.0"]]) {
      const st = document.createElementNS(SVG_NS, "stop");
      st.setAttribute("offset", off);
      st.setAttribute("stop-color", "#ffffff");
      st.setAttribute("stop-opacity", op);
      fillGrad.appendChild(st);
    }

    const orbGrad = document.createElementNS(SVG_NS, "radialGradient");
    orbGrad.setAttribute("id", "activeOrbGlow");
    for (const [off, op] of [["0%", "1.0"], ["32%", "0.45"], ["100%", "0.0"]]) {
      const st = document.createElementNS(SVG_NS, "stop");
      st.setAttribute("offset", off);
      st.setAttribute("stop-color", "#ffffff");
      st.setAttribute("stop-opacity", op);
      orbGrad.appendChild(st);
    }

    defs.append(lineGrad, fillGrad, orbGrad);
    svg.appendChild(defs);

    const dPath = cubicBezierSpline(extendedPts);
    const area = document.createElementNS(SVG_NS, "path");
    area.setAttribute("d", `${dPath} L ${W} ${H} L 0 ${H} Z`);
    area.setAttribute("fill", "url(#splineAreaGrad)");
    svg.appendChild(area);

    const curve = document.createElementNS(SVG_NS, "path");
    curve.setAttribute("d", dPath);
    curve.setAttribute("fill", "none");
    curve.setAttribute("stroke", "url(#splineStrokeGrad)");
    curve.setAttribute("stroke-width", "2.4");
    svg.appendChild(curve);

    pts.forEach((pt, idx) => {
      if (idx === activeIdx) {
        const stem = document.createElementNS(SVG_NS, "line");
        stem.setAttribute("x1", pt.x.toFixed(1));
        stem.setAttribute("y1", pt.y.toFixed(1));
        stem.setAttribute("x2", pt.x.toFixed(1));
        stem.setAttribute("y2", String(H + 2));
        stem.setAttribute("stroke", "rgba(255, 255, 255, 0.72)");
        stem.setAttribute("stroke-width", "1.4");
        stem.setAttribute("stroke-dasharray", "3 4");
        svg.appendChild(stem);

        const halo = document.createElementNS(SVG_NS, "circle");
        halo.setAttribute("cx", pt.x.toFixed(1));
        halo.setAttribute("cy", pt.y.toFixed(1));
        halo.setAttribute("r", "18");
        halo.setAttribute("fill", "url(#activeOrbGlow)");
        svg.appendChild(halo);

        const core = document.createElementNS(SVG_NS, "circle");
        core.setAttribute("cx", pt.x.toFixed(1));
        core.setAttribute("cy", pt.y.toFixed(1));
        core.setAttribute("r", "4.6");
        core.setAttribute("fill", "#ffffff");
        svg.appendChild(core);
      } else {
        const dot = document.createElementNS(SVG_NS, "circle");
        dot.setAttribute("cx", pt.x.toFixed(1));
        dot.setAttribute("cy", pt.y.toFixed(1));
        dot.setAttribute("r", "2.6");
        dot.setAttribute("fill", "rgba(255, 255, 255, 0.65)");
        svg.appendChild(dot);
      }
    });

    days7.forEach((d, idx) => {
      const isSel = idx === activeIdx;
      const topNode = document.createElement("div");
      topNode.className = "sp-top-node" + (isSel ? " selected" : "");
      const tSpan = document.createElement("span");
      tSpan.textContent = `${d.temp}°`;
      topNode.append(tSpan, createWeatherIcon(d.icon));
      topNode.addEventListener("click", () => selectDay(idx));
      topNodes.appendChild(topNode);

      const botCell = document.createElement("div");
      botCell.className = "sp-day-cell";
      const dPill = document.createElement("span");
      dPill.className = "sp-day-pill" + (isSel ? " selected" : "");
      dPill.textContent = d.dayName;
      botCell.appendChild(dPill);
      botCell.addEventListener("click", () => selectDay(idx));
      botDays.appendChild(botCell);
    });
  }

  // =========================================================================
  // PROGRESSIVE TIER CITIES & SHARED CITY SIDE-FACTS
  // =========================================================================
  function getCatalogCitiesForZoom(zoomVal) {
    const catalog = (state && Array.isArray(state.catalogCities)) ? state.catalogCities : [];
    const maxTier = zoomVal >= 2.3 ? 3 : zoomVal >= 1.55 ? 2 : 1;
    const filtered = catalog.filter((c) => Number(c.tier || 1) <= maxTier);

    // Ensure active & saved locations remain visible if they aren't already represented within 0.5 deg
    const extras = [];
    if (state && state.location) extras.push(state.location);
    if (state && Array.isArray(state.favourites)) {
      for (const fav of state.favourites) extras.push(fav);
    }
    for (const ex of extras) {
      if (typeof ex.latitude !== "number" || typeof ex.longitude !== "number") continue;
      const near = filtered.some(
        (c) => Math.abs(c.latitude - ex.latitude) <= 0.5 && Math.abs(c.longitude - ex.longitude) <= 0.5
      );
      if (!near) {
        filtered.push({
          name: ex.name,
          region: ex.region || "",
          country: ex.country || "",
          continent: ex.continent || "",
          latitude: ex.latitude,
          longitude: ex.longitude,
          tier: 1,
          picture_asset: "assets/cities/europe_rhine.svg",
          picture_source: "Vento Regional Vector Collection (CC0 1.0 Public Domain)",
        });
      }
    }
    return filtered;
  }

  function buildFallbackFactsFromLocation(loc) {
    return {
      name: loc.name || "Selected Location",
      region: loc.region || "",
      country: loc.country || "",
      continent: loc.continent || "",
      latitude: Number(loc.latitude || 0),
      longitude: Number(loc.longitude || 0),
      area_km2: loc.area_km2 ?? null,
      population: loc.population ?? null,
      picture_asset: loc.picture_asset || "assets/cities/europe_rhine.svg",
      picture_source: loc.picture_source || "Vento Regional Vector Collection (CC0 1.0 Public Domain)",
    };
  }

  function formatCitySizeText(facts) {
    const parts = [];
    if (typeof facts.area_km2 === "number" && facts.area_km2 > 0) {
      parts.push(`Area: ${facts.area_km2.toLocaleString(undefined, { maximumFractionDigits: 1 })} km²`);
    }
    if (typeof facts.population === "number" && facts.population > 0) {
      parts.push(`Population: ${facts.population.toLocaleString()}`);
    }
    if (parts.length) return parts.join(" · ");
    const regionPart = facts.region ? `${facts.region} · ` : "";
    return `${regionPart}Regional Urban Settlement`;
  }

  function mountSideFacts(facts, mode) {
    const panel = document.getElementById("city-sidefacts-panel");
    const dashSlot = document.getElementById("dashboard-sidefacts-slot");
    const globeSlot = document.getElementById("globe-sidefacts-slot");
    const globePlaceholder = document.getElementById("globe-sidefacts-placeholder");
    if (!panel || !facts) return;

    activeSideFacts = facts;

    const img = document.getElementById("sidefacts-img");
    const srcCap = document.getElementById("sidefacts-source");
    const countryPill = document.getElementById("sidefacts-country-pill");
    const nameEl = document.getElementById("sidefacts-name");
    const ccEl = document.getElementById("sidefacts-country-continent");
    const sizeEl = document.getElementById("sidefacts-size");
    const coordsEl = document.getElementById("sidefacts-coords");

    const fallbackAsset = facts.picture_asset || "assets/cities/europe_rhine.svg";
    const fallbackSource = facts.picture_source || "Vento Architectural Vector Collection (CC0 1.0 Public Domain)";
    const photoKey = (facts.country || facts.name || "").trim().toLowerCase();

    if (countryPill) {
      countryPill.textContent = facts.country || facts.continent || "Global";
    }
    nameEl.textContent = facts.name || "Selected Location";
    ccEl.textContent = [facts.country, facts.continent].filter(Boolean).join(" · ") || "Global Location";
    sizeEl.textContent = formatCitySizeText(facts);
    coordsEl.textContent = `${Number(facts.latitude || 0).toFixed(2)}°, ${Number(facts.longitude || 0).toFixed(2)}°`;

    const reqId = ++sideFactsPhotoReqId;
    if (photoKey && countryPhotoCache.has(photoKey)) {
      const cached = countryPhotoCache.get(photoKey);
      img.classList.remove("photo-loading");
      if (cached && cached.dataUrl) {
        img.src = cached.dataUrl;
        img.alt = `${facts.country || facts.name} photograph`;
        srcCap.textContent = cached.source || `Wikimedia Commons · ${facts.country || facts.name}`;
      } else {
        img.src = fallbackAsset;
        img.alt = `${facts.name} illustration`;
        srcCap.textContent = fallbackSource;
      }
    } else {
      img.src = fallbackAsset;
      img.alt = `${facts.name} illustration`;
      srcCap.textContent = facts.country ? `Loading photo of ${facts.country}…` : fallbackSource;
      img.classList.add("photo-loading");

      if (photoKey) {
        callIpc("get_country_photo", {
          country: facts.country || "",
          city: facts.name || "",
        })
          .then((photo) => {
            countryPhotoCache.set(photoKey, photo || null);
            if (reqId !== sideFactsPhotoReqId) return;
            img.classList.remove("photo-loading");
            if (photo && photo.dataUrl) {
              img.src = photo.dataUrl;
              img.alt = `${facts.country || facts.name} photograph`;
              srcCap.textContent = photo.source || `Wikimedia Commons · ${facts.country || facts.name}`;
            } else {
              srcCap.textContent = fallbackSource;
            }
          })
          .catch(() => {
            if (reqId !== sideFactsPhotoReqId) return;
            img.classList.remove("photo-loading");
            srcCap.textContent = fallbackSource;
          });
      } else {
        img.classList.remove("photo-loading");
      }
    }

    const middleGrid = document.querySelector(".z3-middle-grid");
    panel.classList.remove("hidden");
    if (mode === "globe" && globeSlot) {
      if (dashSlot) dashSlot.classList.add("hidden");
      if (middleGrid) middleGrid.classList.remove("has-sidefacts");
      if (globePlaceholder) globePlaceholder.classList.add("hidden");
      globeSlot.appendChild(panel);
    } else if (dashSlot) {
      dashSlot.classList.remove("hidden");
      if (middleGrid) middleGrid.classList.add("has-sidefacts");
      dashSlot.appendChild(panel);
    }
  }

  function closeSideFacts() {
    const panel = document.getElementById("city-sidefacts-panel");
    const dashSlot = document.getElementById("dashboard-sidefacts-slot");
    const globePlaceholder = document.getElementById("globe-sidefacts-placeholder");
    const middleGrid = document.querySelector(".z3-middle-grid");
    if (panel) panel.classList.add("hidden");
    if (dashSlot) dashSlot.classList.add("hidden");
    if (middleGrid) middleGrid.classList.remove("has-sidefacts");
    if (activeView === "globe" && globePlaceholder) {
      globePlaceholder.classList.remove("hidden");
    }
  }

  async function selectCityFromMapOrGlobe(city, mode) {
    try {
      const res = await callIpc("view_city", {
        name: city.name,
        latitude: Number(city.latitude),
        longitude: Number(city.longitude),
        region: city.region || "",
        country: city.country || "",
        continent: city.continent || "",
      });
      if (!applyStatePayload(res)) return;
      const facts = res.cityFacts || city;
      renderAll();
      mountSideFacts(facts, mode);
      showToast(`Viewing ${city.name}`);
    } catch (e) {
      showToast(e.message);
    }
  }

  // =========================================================================
  // CORNER WORLD MAP (ZONE 2 BOTTOM-LEFT)
  // =========================================================================
  function projectCornerMap(lat, lon, W, H) {
    const xNorm = ((lon - mapCenterLon + 540) % 360) - 180;
    const x = W * 0.5 + (xNorm / 360) * W * mapZoom;
    const y = H * 0.5 - ((lat - mapCenterLat) / 180) * H * mapZoom;
    return { x, y };
  }

  function renderCornerMap() {
    const canvas = document.getElementById("corner-map-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const W = canvas.width;
    const H = canvas.height;

    const badge = document.getElementById("map-zoom-badge");
    if (badge) badge.textContent = `${mapZoom.toFixed(1)}×`;

    ctx.clearRect(0, 0, W, H);

    // Ocean radial depth
    const oceanGrad = ctx.createRadialGradient(W * 0.5, H * 0.45, 10, W * 0.5, H * 0.5, W * 0.72);
    oceanGrad.addColorStop(0, "rgba(26, 48, 74, 0.96)");
    oceanGrad.addColorStop(1, "rgba(8, 13, 22, 0.99)");
    ctx.fillStyle = oceanGrad;
    ctx.fillRect(0, 0, W, H);

    // 30-degree Graticule
    const step = (GEO.graticule && GEO.graticule.step) || 30;
    ctx.strokeStyle = "rgba(186, 230, 253, 0.10)";
    ctx.lineWidth = 0.7;
    for (let lat = -60; lat <= 60; lat += step) {
      const y = H * 0.5 - ((lat - mapCenterLat) / 180) * H * mapZoom;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(W, y);
      ctx.stroke();
    }
    for (let lon = -180; lon <= 180; lon += step) {
      const p = projectCornerMap(0, lon, W, H);
      ctx.beginPath();
      ctx.moveTo(p.x, 0);
      ctx.lineTo(p.x, H);
      ctx.stroke();
    }

    // Helper to draw polygons cleanly across wrap-around seams
    const drawGeoPoly = (coords, closeAndFill) => {
      if (!coords || coords.length < 2) return;
      ctx.beginPath();
      let prevX = null;
      for (let i = 0; i < coords.length; i++) {
        const [lat, lon] = coords[i];
        const pt = projectCornerMap(lat, lon, W, H);
        if (i === 0 || (prevX !== null && Math.abs(pt.x - prevX) > W * 0.45 * mapZoom)) {
          ctx.moveTo(pt.x, pt.y);
        } else {
          ctx.lineTo(pt.x, pt.y);
        }
        prevX = pt.x;
      }
      if (closeAndFill) {
        ctx.closePath();
        ctx.fill();
      }
      ctx.stroke();
    };

    // Landmasses
    ctx.fillStyle = "rgba(217, 146, 82, 0.36)";
    ctx.strokeStyle = "rgba(251, 191, 36, 0.52)";
    ctx.lineWidth = 0.85;
    for (const poly of GEO.landmasses || []) {
      drawGeoPoly(poly, true);
    }

    // Country borders
    ctx.strokeStyle = "rgba(255, 255, 255, 0.24)";
    ctx.lineWidth = 0.6;
    for (const line of GEO.borders || []) {
      drawGeoPoly(line, false);
    }

    // Progressive Tier 1 / 2 / 3 City Pins
    const activeLat = state && state.location ? Number(state.location.latitude) : 999;
    const activeLon = state && state.location ? Number(state.location.longitude) : 999;
    const cities = getCatalogCitiesForZoom(mapZoom);
    mapScreenPins = [];

    for (const city of cities) {
      const pt = projectCornerMap(city.latitude, city.longitude, W, H);
      if (pt.x < -8 || pt.x > W + 8 || pt.y < -8 || pt.y > H + 8) continue;

      const isSel = Math.abs(city.latitude - activeLat) <= 0.35 && Math.abs(city.longitude - activeLon) <= 0.35;
      const isHov = hoveredMapCity && hoveredMapCity.name === city.name && Math.abs(hoveredMapCity.latitude - city.latitude) < 0.01;
      mapScreenPins.push({ x: pt.x, y: pt.y, city });

      if (isSel || isHov) {
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, isSel ? 8.0 : 6.5, 0, Math.PI * 2);
        ctx.fillStyle = isSel ? "rgba(125, 211, 252, 0.38)" : "rgba(253, 230, 138, 0.32)";
        ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(pt.x, pt.y, isSel ? 4.0 : (isHov ? 3.8 : (city.tier === 1 ? 3.1 : 2.4)), 0, Math.PI * 2);
      ctx.fillStyle = isSel ? "#ffffff" : (city.tier === 1 ? "#fde68a" : "#7dd3fc");
      ctx.fill();
      ctx.strokeStyle = "rgba(8, 12, 20, 0.85)";
      ctx.lineWidth = 0.9;
      ctx.stroke();

      if (isSel || isHov || (city.tier === 1 && mapZoom >= 1.55) || mapZoom >= 2.2) {
        ctx.font = isSel || isHov ? "600 9.5px Inter, sans-serif" : "500 8.5px Inter, sans-serif";
        ctx.fillStyle = "rgba(255, 255, 255, 0.94)";
        ctx.fillText(city.name, pt.x + 5.5, pt.y + 3);
      }
    }
  }

  function findNearestPin(pins, x, y, maxDist = 11) {
    let best = null;
    let bestDist = maxDist * maxDist;
    for (const item of pins) {
      const dx = item.x - x;
      const dy = item.y - y;
      const d2 = dx * dx + dy * dy;
      if (d2 <= bestDist) {
        bestDist = d2;
        best = item;
      }
    }
    return best;
  }

  // =========================================================================
  // INTERACTIVE 3D GLOBE (#view-globe)
  // =========================================================================
  function projectGlobe3D(latDeg, lonDeg, cx, cy, R) {
    const lat = (latDeg * Math.PI) / 180;
    const lon = (lonDeg * Math.PI) / 180 - globeYaw;
    const cLat = Math.cos(lat);
    const sLat = Math.sin(lat);
    const cLon = Math.cos(lon);
    const sLon = Math.sin(lon);
    const sP = Math.sin(globePitch);
    const cP = Math.cos(globePitch);
    const z = sLat * sP + cLat * cLon * cP;
    const x = cLat * sLon;
    const y = sLat * cP - cLat * cLon * sP;
    return { x: cx + x * R, y: cy - y * R, nx: x, ny: y, z };
  }

  function renderGlobe3D() {
    const canvas = document.getElementById("globe-canvas-3d");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const W = canvas.width;
    const H = canvas.height;
    const cx = W / 2;
    const cy = H / 2;
    const baseR = Math.min(W, H) * 0.43;
    const R = baseR * Math.min(1.16, 1 + (globeZoom - 1) * 0.045);

    const zoomBadge = document.getElementById("globe-zoom-badge");
    if (zoomBadge) zoomBadge.textContent = `${globeZoom.toFixed(1)}×`;

    const tierLabel = document.getElementById("globe-tier-label");
    if (tierLabel) {
      if (globeZoom >= 2.3) {
        tierLabel.textContent = "Tier 3 · Global, Regional & Detailed Cities (54 hubs)";
      } else if (globeZoom >= 1.55) {
        tierLabel.textContent = "Tier 2 · Global & Regional Cities (34 hubs)";
      } else {
        tierLabel.textContent = "Tier 1 · Global Hubs (Zoom in to reveal regional & detailed cities)";
      }
    }

    ctx.clearRect(0, 0, W, H);

    // Outer atmospheric rim halo
    const atmGrad = ctx.createRadialGradient(cx, cy, R * 0.88, cx, cy, R * 1.12);
    atmGrad.addColorStop(0, "rgba(56, 189, 248, 0.22)");
    atmGrad.addColorStop(1, "rgba(56, 189, 248, 0)");
    ctx.fillStyle = atmGrad;
    ctx.beginPath();
    ctx.arc(cx, cy, R * 1.12, 0, Math.PI * 2);
    ctx.fill();

    // Sphere ocean shading
    const sphereGrad = ctx.createRadialGradient(cx - R * 0.28, cy - R * 0.28, R * 0.12, cx, cy, R);
    sphereGrad.addColorStop(0, "rgba(38, 78, 122, 0.95)");
    sphereGrad.addColorStop(0.58, "rgba(18, 30, 48, 0.96)");
    sphereGrad.addColorStop(1, "rgba(7, 11, 18, 0.99)");

    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, Math.PI * 2);
    ctx.fillStyle = sphereGrad;
    ctx.fill();
    ctx.clip();

    // Zoomed inner camera scaling for progressive inspection
    const projR = R * (0.98 + (globeZoom - 1) * 0.38);
    const proj = (latDeg, lonDeg) => projectGlobe3D(latDeg, lonDeg, cx, cy, projR);

    // 30-deg Graticule arcs
    ctx.strokeStyle = "rgba(186, 230, 253, 0.11)";
    ctx.lineWidth = 0.8;
    for (let lat = -60; lat <= 60; lat += 30) {
      ctx.beginPath();
      let started = false;
      for (let lon = -180; lon <= 180; lon += 6) {
        const p = proj(lat, lon);
        if (p.z > 0) {
          if (!started) { ctx.moveTo(p.x, p.y); started = true; }
          else ctx.lineTo(p.x, p.y);
        } else {
          started = false;
        }
      }
      ctx.stroke();
    }
    for (let lon = -180; lon < 180; lon += 30) {
      ctx.beginPath();
      let started = false;
      for (let lat = -84; lat <= 84; lat += 6) {
        const p = proj(lat, lon);
        if (p.z > 0) {
          if (!started) { ctx.moveTo(p.x, p.y); started = true; }
          else ctx.lineTo(p.x, p.y);
        } else {
          started = false;
        }
      }
      ctx.stroke();
    }

    // Landmasses with horizon limb clamping so visible continents fill cleanly
    ctx.fillStyle = "rgba(217, 142, 78, 0.42)";
    ctx.strokeStyle = "rgba(251, 191, 36, 0.56)";
    ctx.lineWidth = 1.05;
    for (const poly of GEO.landmasses || []) {
      const pts = poly.map(([lat, lon]) => proj(lat, lon));
      const visibleCount = pts.filter((p) => p.z > -0.05).length;
      if (visibleCount < 3) continue;

      ctx.beginPath();
      pts.forEach((p, idx) => {
        let px = p.x;
        let py = p.y;
        if (p.z < 0) {
          const mag = Math.hypot(p.nx, p.ny) || 1;
          px = cx + (p.nx / mag) * projR;
          py = cy - (p.ny / mag) * projR;
        }
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }

    // International country borders (front hemisphere only)
    ctx.strokeStyle = "rgba(255, 255, 255, 0.28)";
    ctx.lineWidth = 0.75;
    for (const line of GEO.borders || []) {
      ctx.beginPath();
      let penDown = false;
      for (const [lat, lon] of line) {
        const p = proj(lat, lon);
        if (p.z > 0.02) {
          if (!penDown) { ctx.moveTo(p.x, p.y); penDown = true; }
          else ctx.lineTo(p.x, p.y);
        } else {
          penDown = false;
        }
      }
      ctx.stroke();
    }

    // Progressive Tier 1 / 2 / 3 clickable city pins
    const activeLat = state && state.location ? Number(state.location.latitude) : 999;
    const activeLon = state && state.location ? Number(state.location.longitude) : 999;
    const cities = getCatalogCitiesForZoom(globeZoom);
    globeScreenPins = [];

    for (const city of cities) {
      const p = proj(city.latitude, city.longitude);
      if (p.z <= 0.08) continue;
      if (Math.hypot(p.x - cx, p.y - cy) > R - 2) continue;

      const isSel = Math.abs(city.latitude - activeLat) <= 0.35 && Math.abs(city.longitude - activeLon) <= 0.35;
      const isHov = hoveredGlobeCity && hoveredGlobeCity.name === city.name && Math.abs(hoveredGlobeCity.latitude - city.latitude) < 0.01;
      globeScreenPins.push({ x: p.x, y: p.y, city });

      if (isSel || isHov) {
        ctx.beginPath();
        ctx.arc(p.x, p.y, isSel ? 12 : 9.5, 0, Math.PI * 2);
        ctx.fillStyle = isSel ? "rgba(125, 211, 252, 0.38)" : "rgba(253, 230, 138, 0.32)";
        ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(p.x, p.y, isSel ? 5.2 : (isHov ? 4.8 : (city.tier === 1 ? 4.0 : 3.2)), 0, Math.PI * 2);
      ctx.fillStyle = isSel ? "#ffffff" : (city.tier === 1 ? "#fde68a" : "#7dd3fc");
      ctx.fill();
      ctx.strokeStyle = "rgba(10, 15, 24, 0.88)";
      ctx.lineWidth = 1.1;
      ctx.stroke();

      if (isSel || isHov || city.tier === 1 || globeZoom >= 1.75) {
        ctx.font = isSel || isHov ? "600 12px Inter, sans-serif" : "500 10.5px Inter, sans-serif";
        ctx.fillStyle = "rgba(255, 255, 255, 0.94)";
        ctx.fillText(city.name, p.x + 7.5, p.y + 4);
      }
    }

    ctx.restore();

    // Specular sphere rim
    ctx.beginPath();
    ctx.arc(cx, cy, R - 0.5, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(255, 255, 255, 0.24)";
    ctx.lineWidth = 1.2;
    ctx.stroke();
  }

  function startGlobeAnimationLoop() {
    const tick = () => {
      if (activeView === "globe" && state && !state.locked) {
        if (!draggingGlobe) {
          if (Math.abs(velYaw) > 0.0002 || Math.abs(velPitch) > 0.0002) {
            globeYaw += velYaw;
            globePitch = Math.max(-1.25, Math.min(1.25, globePitch + velPitch));
            targetYaw = globeYaw;
            targetPitch = globePitch;
            velYaw *= 0.88;
            velPitch *= 0.88;
          } else {
            const dyaw = targetYaw - globeYaw;
            const dpitch = targetPitch - globePitch;
            if (Math.abs(dyaw) > 0.001 || Math.abs(dpitch) > 0.001) {
              globeYaw += dyaw * 0.14;
              globePitch += dpitch * 0.14;
            }
          }
        }
        const dz = targetGlobeZoom - globeZoom;
        if (Math.abs(dz) > 0.002) {
          globeZoom += dz * 0.18;
        } else {
          globeZoom = targetGlobeZoom;
        }
        renderGlobe3D();
      }
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  // =========================================================================
  // LIVE 24H INTERACTIVE CHARTS (#view-charts)
  // =========================================================================
  function makeScrubChip(dotClass, label, value) {
    const chip = document.createElement("span");
    chip.className = "scrub-chip";
    if (dotClass) {
      const dot = document.createElement("span");
      dot.className = `scrub-dot ${dotClass}`;
      chip.appendChild(dot);
    }
    const lbl = document.createElement("span");
    lbl.className = "scrub-chip-lbl";
    lbl.textContent = label;
    const val = document.createElement("strong");
    val.textContent = value;
    chip.append(lbl, val);
    return chip;
  }

  function updateChartScrubBanner(hourly, unit) {
    const banner = document.getElementById("charts-scrub-banner");
    if (!banner || !hourly || !hourly.length) return;
    const idx = Math.max(0, Math.min(hourly.length - 1, scrubHourIndex));
    const h = hourly[idx];
    const windVal = h.windDisplay ?? Math.round(h.windKmh || 0);
    const gustVal = h.gustsDisplay ?? Math.round(h.windGustsKmh || windVal);
    const windU = h.windUnit || "km/h";

    banner.replaceChildren();
    const timePill = document.createElement("span");
    timePill.className = "scrub-time-pill";
    timePill.textContent = h.time;
    banner.appendChild(timePill);

    banner.appendChild(makeScrubChip("dot-temp", "Temp", `${h.temp}°${unit} (Feels ${h.feelsLike ?? h.temp}°)`));
    banner.appendChild(makeScrubChip("dot-precip", "Precip", `${h.precipProb ?? 0}% · ${Number(h.precipMm ?? 0).toFixed(1)} mm`));
    banner.appendChild(makeScrubChip("dot-wind", "Wind / Gusts", `${windVal} / ${gustVal} ${windU}`));
    banner.appendChild(makeScrubChip("dot-hum", "Humidity", `${h.humidity ?? 55}%`));
    banner.appendChild(makeScrubChip("dot-uv", "UV", `${Number(h.uvIndex ?? 0).toFixed(1)}`));
    banner.appendChild(makeScrubChip("dot-eaqi", "EAQI", `${h.eaqi ?? 20} (PM2.5 ${h.pm25 ?? 6})`));
  }

  function renderHourlyLabels(containerId, slice, valFormatter) {
    const row = document.getElementById(containerId);
    if (!row) return;
    row.replaceChildren();
    const activeBucket = Math.floor(scrubHourIndex / 3) * 3;
    for (let i = 0; i < slice.length; i += 3) {
      const h = slice[i];
      const cell = document.createElement("div");
      cell.className = `hourly-label-cell${i === activeBucket ? " is-active" : ""}`;
      const tEl = document.createElement("span");
      tEl.className = "hourly-label-time";
      tEl.textContent = h.time;
      const vEl = document.createElement("span");
      vEl.className = "hourly-label-val";
      vEl.textContent = valFormatter(h);
      cell.append(tEl, vEl);
      row.appendChild(cell);
    }
  }

  function drawHorizontalGrid(svg, opts) {
    const { W, padLeft, padRight, padTop, plotH, leftTicks, rightTicks } = opts;
    const x0 = padLeft;
    const x1 = W - padRight;
    const count = leftTicks.length;
    for (let i = 0; i < count; i++) {
      const frac = count === 1 ? 0 : i / (count - 1);
      const y = padTop + frac * plotH;
      const line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("x1", x0.toFixed(1));
      line.setAttribute("y1", y.toFixed(1));
      line.setAttribute("x2", x1.toFixed(1));
      line.setAttribute("y2", y.toFixed(1));
      line.setAttribute("stroke", i === count - 1 ? "rgba(255, 255, 255, 0.20)" : "rgba(255, 255, 255, 0.09)");
      line.setAttribute("stroke-width", "1");
      if (i < count - 1) line.setAttribute("stroke-dasharray", "3 4");
      svg.appendChild(line);

      const lbl = document.createElementNS(SVG_NS, "text");
      lbl.setAttribute("x", (x0 - 8).toFixed(1));
      lbl.setAttribute("y", (y + 3.5).toFixed(1));
      lbl.setAttribute("text-anchor", "end");
      lbl.setAttribute("fill", "rgba(255, 255, 255, 0.70)");
      lbl.setAttribute("font-size", "11");
      lbl.setAttribute("font-weight", "500");
      lbl.textContent = leftTicks[i];
      svg.appendChild(lbl);

      if (rightTicks && rightTicks[i] !== undefined) {
        const rLbl = document.createElementNS(SVG_NS, "text");
        rLbl.setAttribute("x", (x1 + 8).toFixed(1));
        rLbl.setAttribute("y", (y + 3.5).toFixed(1));
        rLbl.setAttribute("text-anchor", "start");
        rLbl.setAttribute("fill", "rgba(125, 211, 252, 0.80)");
        rLbl.setAttribute("font-size", "10.5");
        rLbl.setAttribute("font-weight", "500");
        rLbl.textContent = rightTicks[i];
        svg.appendChild(rLbl);
      }
    }
  }

  function drawAreaFill(svg, pts, baselineY, gradId, topColor, bottomColor) {
    if (!pts.length) return;
    let defs = svg.querySelector("defs");
    if (!defs) {
      defs = document.createElementNS(SVG_NS, "defs");
      svg.appendChild(defs);
    }
    const grad = document.createElementNS(SVG_NS, "linearGradient");
    grad.setAttribute("id", gradId);
    grad.setAttribute("x1", "0%");
    grad.setAttribute("y1", "0%");
    grad.setAttribute("x2", "0%");
    grad.setAttribute("y2", "100%");
    const s1 = document.createElementNS(SVG_NS, "stop");
    s1.setAttribute("offset", "0%");
    s1.setAttribute("stop-color", topColor);
    const s2 = document.createElementNS(SVG_NS, "stop");
    s2.setAttribute("offset", "100%");
    s2.setAttribute("stop-color", bottomColor);
    grad.append(s1, s2);
    defs.appendChild(grad);

    const dLine = cubicBezierSpline(pts);
    const last = pts[pts.length - 1];
    const first = pts[0];
    const area = document.createElementNS(SVG_NS, "path");
    area.setAttribute("d", `${dLine} L ${last.x.toFixed(1)} ${baselineY.toFixed(1)} L ${first.x.toFixed(1)} ${baselineY.toFixed(1)} Z`);
    area.setAttribute("fill", `url(#${gradId})`);
    svg.appendChild(area);
  }

  function drawScrubCrosshair(svg, xPos, yTop, yBottom) {
    const line = document.createElementNS(SVG_NS, "line");
    line.setAttribute("x1", xPos.toFixed(1));
    line.setAttribute("y1", yTop.toFixed(1));
    line.setAttribute("x2", xPos.toFixed(1));
    line.setAttribute("y2", yBottom.toFixed(1));
    line.setAttribute("stroke", "rgba(255, 255, 255, 0.55)");
    line.setAttribute("stroke-width", "1.3");
    line.setAttribute("stroke-dasharray", "3 3");
    svg.appendChild(line);
  }

  function drawScrubCallout(svg, xPos, yTop, W, padLeft, padRight, text, accentColor) {
    const estW = Math.max(108, text.length * 6.6 + 18);
    const boxH = 21;
    let bx = xPos - estW * 0.5;
    if (bx < padLeft) bx = padLeft;
    if (bx + estW > W - padRight) bx = W - padRight - estW;
    const by = Math.max(2, yTop - boxH - 4);

    const rect = document.createElementNS(SVG_NS, "rect");
    rect.setAttribute("x", bx.toFixed(1));
    rect.setAttribute("y", by.toFixed(1));
    rect.setAttribute("width", estW.toFixed(1));
    rect.setAttribute("height", String(boxH));
    rect.setAttribute("rx", "7");
    rect.setAttribute("fill", "rgba(10, 14, 22, 0.90)");
    rect.setAttribute("stroke", accentColor || "rgba(255, 255, 255, 0.35)");
    rect.setAttribute("stroke-width", "1.1");
    svg.appendChild(rect);

    const txt = document.createElementNS(SVG_NS, "text");
    txt.setAttribute("x", (bx + estW * 0.5).toFixed(1));
    txt.setAttribute("y", (by + 14).toFixed(1));
    txt.setAttribute("text-anchor", "middle");
    txt.setAttribute("fill", "#ffffff");
    txt.setAttribute("font-size", "11");
    txt.setAttribute("font-weight", "600");
    txt.textContent = text;
    svg.appendChild(txt);
  }

  function drawChartDot(svg, pt, strokeColor, radius = 4.5) {
    const dot = document.createElementNS(SVG_NS, "circle");
    dot.setAttribute("cx", pt.x.toFixed(1));
    dot.setAttribute("cy", pt.y.toFixed(1));
    dot.setAttribute("r", String(radius));
    dot.setAttribute("fill", "#ffffff");
    dot.setAttribute("stroke", strokeColor);
    dot.setAttribute("stroke-width", "2.2");
    svg.appendChild(dot);
  }

  function uvCategoryLabel(uv) {
    if (uv < 3) return "Low";
    if (uv < 6) return "Moderate";
    if (uv < 8) return "High";
    if (uv < 11) return "Very High";
    return "Extreme";
  }

  function renderChartsView() {
    if (!state || state.locked) return;
    const { location: loc, current: cur, hourly } = state;
    const slice = (hourly || []).slice(0, 24);
    if (!slice.length) return;

    scrubHourIndex = Math.max(0, Math.min(slice.length - 1, scrubHourIndex));

    const sub = document.getElementById("charts-subtitle");
    if (sub) {
      sub.textContent = `${loc.name}${loc.country ? `, ${loc.country}` : ""} · ${cur.formattedDate || "Live 24-Hour Telemetry"}`;
    }

    const uvMax = Math.max(cur.uvIndex || 0, ...slice.map((h) => Number(h.uvIndex || 0)));
    const maxPrecip = Math.max(cur.precipProb || 0, ...slice.map((h) => Number(h.precipProb || 0)));
    const wind0 = slice[0].windDisplay ?? Math.round(slice[0].windKmh || cur.windKmh || 0);
    const gust0 = slice[0].gustsDisplay ?? Math.round(slice[0].windGustsKmh || wind0);
    const windU = slice[0].windUnit || (state.settings && state.settings.wind_unit === "mph" ? "mph" : "km/h");

    document.getElementById("det-feels").textContent = `${cur.feelsLike}°${cur.unit}`;
    document.getElementById("det-uv").textContent = `${uvMax.toFixed(1)} (${uvCategoryLabel(uvMax)})`;
    document.getElementById("det-pressure").textContent = `${Math.round(cur.pressureHpa)} hPa`;
    document.getElementById("det-precip").textContent = `${maxPrecip}%`;
    document.getElementById("det-wind").textContent = `${wind0} / ${gust0} ${windU}`;
    document.getElementById("det-humidity").textContent = `${cur.humidity}%`;
    document.getElementById("det-visibility").textContent = `${cur.visibility} km`;
    document.getElementById("det-aqi").textContent = `${cur.aqiScore} (${cur.aqiLevel || "Safe"}) · ${cur.pm25} µg/m³`;
    document.getElementById("chart-wind-legend").textContent = `(${windU})`;

    updateChartScrubBanner(slice, cur.unit);

    const W = 960;
    const padLeft = 52;
    const padRight = 46;
    const xAt = (i) => padLeft + (i / Math.max(1, slice.length - 1)) * (W - padLeft - padRight);
    const activeH = slice[scrubHourIndex];

    // Chart 1: Temperature, Feels-Like & Precipitation
    {
      const svg = document.getElementById("chart-temp-precip-svg");
      svg.replaceChildren();
      const H = 195;
      const padTop = 28;
      const padBottom = 14;
      const plotH = H - padTop - padBottom;
      const baseY = padTop + plotH;

      const temps = slice.map((h) => Number(h.temp));
      const allVals = slice.flatMap((h) => [Number(h.temp), Number(h.feelsLike ?? h.temp)]);
      const rawMin = Math.floor(Math.min(...allVals) - 1);
      const rawMax = Math.ceil(Math.max(...allVals) + 1);
      const minV = rawMin;
      const maxV = Math.max(rawMin + 4, rawMax);
      const span = maxV - minV;

      const tSummary = document.getElementById("chart-temp-summary");
      if (tSummary) {
        tSummary.textContent = `Range ${Math.min(...temps)}° – ${Math.max(...temps)}°${cur.unit} · Peak Precip ${maxPrecip}%`;
      }

      const tempTicks = [
        `${Math.round(maxV)}°`,
        `${Math.round(minV + span * 0.67)}°`,
        `${Math.round(minV + span * 0.33)}°`,
        `${Math.round(minV)}°`,
      ];
      drawHorizontalGrid(svg, {
        W,
        padLeft,
        padRight,
        padTop,
        plotH,
        leftTicks: tempTicks,
        rightTicks: ["100%", "67%", "33%", "0%"],
      });

      // Precipitation probability bars
      for (let i = 0; i < slice.length; i++) {
        const prob = Math.max(0, Math.min(100, Number(slice[i].precipProb || 0)));
        if (prob <= 0) continue;
        const barH = (prob / 100) * plotH;
        const rect = document.createElementNS(SVG_NS, "rect");
        rect.setAttribute("x", (xAt(i) - 8).toFixed(1));
        rect.setAttribute("y", (baseY - barH).toFixed(1));
        rect.setAttribute("width", "16");
        rect.setAttribute("height", barH.toFixed(1));
        rect.setAttribute("rx", "3");
        rect.setAttribute("fill", i === scrubHourIndex ? "rgba(56, 189, 248, 0.56)" : "rgba(56, 189, 248, 0.28)");
        svg.appendChild(rect);
      }

      const tempPts = slice.map((h, i) => ({
        x: xAt(i),
        y: baseY - ((Number(h.temp) - minV) / span) * plotH,
      }));
      const feelsPts = slice.map((h, i) => ({
        x: xAt(i),
        y: baseY - ((Number(h.feelsLike ?? h.temp) - minV) / span) * plotH,
      }));

      drawAreaFill(svg, tempPts, baseY, "tempAreaGrad", "rgba(251, 191, 36, 0.24)", "rgba(251, 191, 36, 0.01)");

      const feelsPath = document.createElementNS(SVG_NS, "path");
      feelsPath.setAttribute("d", cubicBezierSpline(feelsPts));
      feelsPath.setAttribute("fill", "none");
      feelsPath.setAttribute("stroke", "rgba(224, 242, 254, 0.78)");
      feelsPath.setAttribute("stroke-width", "1.9");
      feelsPath.setAttribute("stroke-dasharray", "5 4");
      svg.appendChild(feelsPath);

      const tempPath = document.createElementNS(SVG_NS, "path");
      tempPath.setAttribute("d", cubicBezierSpline(tempPts));
      tempPath.setAttribute("fill", "none");
      tempPath.setAttribute("stroke", "#fbbf24");
      tempPath.setAttribute("stroke-width", "2.8");
      svg.appendChild(tempPath);

      drawScrubCrosshair(svg, xAt(scrubHourIndex), padTop, baseY);
      drawChartDot(svg, feelsPts[scrubHourIndex], "#bae6fd", 3.6);
      drawChartDot(svg, tempPts[scrubHourIndex], "#fbbf24", 4.8);
      drawScrubCallout(
        svg,
        xAt(scrubHourIndex),
        padTop,
        W,
        padLeft,
        padRight,
        `${activeH.time} · ${activeH.temp}°${cur.unit} (Feels ${activeH.feelsLike ?? activeH.temp}°) · ${activeH.precipProb ?? 0}% precip`,
        "rgba(251, 191, 36, 0.72)",
      );

      renderHourlyLabels("chart-temp-labels", slice, (h) => `${h.temp}° · ${h.precipProb ?? 0}%`);
    }

    // Chart 2: 24h Wind Speed & Gusts
    {
      const svg = document.getElementById("chart-wind-svg");
      svg.replaceChildren();
      const H = 185;
      const padTop = 28;
      const padBottom = 14;
      const plotH = H - padTop - padBottom;
      const baseY = padTop + plotH;

      const winds = slice.map((h) => Number(h.windDisplay ?? h.windKmh ?? 0));
      const gusts = slice.map((h) => Number(h.gustsDisplay ?? h.windGustsKmh ?? h.windKmh ?? 0));
      const rawMaxW = Math.max(10, ...winds, ...gusts);
      const stepW = rawMaxW <= 20 ? 5 : rawMaxW <= 50 ? 10 : 20;
      const maxW = Math.ceil((rawMaxW * 1.12) / stepW) * stepW;

      const wSummary = document.getElementById("chart-wind-summary");
      if (wSummary) {
        wSummary.textContent = `Peak Wind ${Math.round(Math.max(...winds))} · Max Gust ${Math.round(Math.max(...gusts))} ${windU}`;
      }

      const windTicks = [
        `${Math.round(maxW)}`,
        `${Math.round(maxW * 0.67)}`,
        `${Math.round(maxW * 0.33)}`,
        "0",
      ];
      drawHorizontalGrid(svg, {
        W,
        padLeft,
        padRight,
        padTop,
        plotH,
        leftTicks: windTicks,
      });

      const windPts = winds.map((w, i) => ({ x: xAt(i), y: baseY - (w / maxW) * plotH }));
      const gustPts = gusts.map((g, i) => ({ x: xAt(i), y: baseY - (g / maxW) * plotH }));

      drawAreaFill(svg, windPts, baseY, "windAreaGrad", "rgba(56, 189, 248, 0.24)", "rgba(56, 189, 248, 0.01)");

      const gPath = document.createElementNS(SVG_NS, "path");
      gPath.setAttribute("d", cubicBezierSpline(gustPts));
      gPath.setAttribute("fill", "none");
      gPath.setAttribute("stroke", "rgba(251, 146, 60, 0.88)");
      gPath.setAttribute("stroke-width", "2.1");
      gPath.setAttribute("stroke-dasharray", "5 4");
      svg.appendChild(gPath);

      const wPath = document.createElementNS(SVG_NS, "path");
      wPath.setAttribute("d", cubicBezierSpline(windPts));
      wPath.setAttribute("fill", "none");
      wPath.setAttribute("stroke", "#38bdf8");
      wPath.setAttribute("stroke-width", "2.8");
      svg.appendChild(wPath);

      for (let i = 0; i < gustPts.length; i += 3) {
        const peak = document.createElementNS(SVG_NS, "circle");
        peak.setAttribute("cx", gustPts[i].x.toFixed(1));
        peak.setAttribute("cy", gustPts[i].y.toFixed(1));
        peak.setAttribute("r", "3.0");
        peak.setAttribute("fill", "#fb923c");
        svg.appendChild(peak);
      }

      drawScrubCrosshair(svg, xAt(scrubHourIndex), padTop, baseY);
      drawChartDot(svg, gustPts[scrubHourIndex], "#fb923c", 3.8);
      drawChartDot(svg, windPts[scrubHourIndex], "#38bdf8", 4.8);
      const aWind = activeH.windDisplay ?? Math.round(activeH.windKmh || 0);
      const aGust = activeH.gustsDisplay ?? Math.round(activeH.windGustsKmh || aWind);
      drawScrubCallout(
        svg,
        xAt(scrubHourIndex),
        padTop,
        W,
        padLeft,
        padRight,
        `${activeH.time} · Wind ${aWind} · Gusts ${aGust} ${windU}`,
        "rgba(56, 189, 248, 0.72)",
      );

      renderHourlyLabels("chart-wind-labels", slice, (h) => `${h.windDisplay ?? Math.round(h.windKmh || 0)} ${windU}`);
    }

    // Chart 3: 24h Humidity, UV Index & Air Quality (EAQI)
    {
      const svg = document.getElementById("chart-env-svg");
      svg.replaceChildren();
      const H = 185;
      const padTop = 28;
      const padBottom = 14;
      const plotH = H - padTop - padBottom;
      const baseY = padTop + plotH;

      const avgHum = Math.round(slice.reduce((acc, h) => acc + Number(h.humidity || 0), 0) / slice.length);
      const maxEaqi = Math.round(Math.max(...slice.map((h) => Number(h.eaqi || 0))));
      const eSummary = document.getElementById("chart-env-summary");
      if (eSummary) {
        if (activeEnvSeries === "humidity") {
          eSummary.textContent = `Avg Humidity ${avgHum}% (Scale: 0–100%)`;
        } else if (activeEnvSeries === "uv") {
          eSummary.textContent = `Peak UV ${uvMax.toFixed(1)} · ${uvCategoryLabel(uvMax)} (Scale: 0–12)`;
        } else if (activeEnvSeries === "eaqi") {
          eSummary.textContent = `Peak EAQI ${maxEaqi} (Scale: 0–120)`;
        } else {
          eSummary.textContent = `Avg Hum ${avgHum}% · Peak UV ${uvMax.toFixed(1)} · Peak EAQI ${maxEaqi}`;
        }
      }

      const envTicks =
        activeEnvSeries === "uv"
          ? ["12", "8", "4", "0"]
          : activeEnvSeries === "eaqi"
            ? ["120", "80", "40", "0"]
            : ["100%", "67%", "33%", "0%"];
      drawHorizontalGrid(svg, {
        W,
        padLeft,
        padRight,
        padTop,
        plotH,
        leftTicks: envTicks,
      });

      const humPts = slice.map((h, i) => ({
        x: xAt(i),
        y: baseY - (Math.max(0, Math.min(100, Number(h.humidity || 0))) / 100) * plotH,
      }));
      const uvPts = slice.map((h, i) => ({
        x: xAt(i),
        y: baseY - (Math.min(12, Math.max(0, Number(h.uvIndex || 0))) / 12) * plotH,
      }));
      const eaqiPts = slice.map((h, i) => ({
        x: xAt(i),
        y: baseY - (Math.min(120, Math.max(0, Number(h.eaqi || 0))) / 120) * plotH,
      }));

      const showHum = activeEnvSeries === "all" || activeEnvSeries === "humidity";
      const showUv = activeEnvSeries === "all" || activeEnvSeries === "uv";
      const showEaqi = activeEnvSeries === "all" || activeEnvSeries === "eaqi";

      if (activeEnvSeries === "humidity") {
        drawAreaFill(svg, humPts, baseY, "envAreaGrad", "rgba(52, 211, 153, 0.24)", "rgba(52, 211, 153, 0.01)");
      } else if (activeEnvSeries === "uv") {
        drawAreaFill(svg, uvPts, baseY, "envAreaGrad", "rgba(250, 204, 21, 0.24)", "rgba(250, 204, 21, 0.01)");
      } else if (activeEnvSeries === "eaqi") {
        drawAreaFill(svg, eaqiPts, baseY, "envAreaGrad", "rgba(248, 113, 113, 0.24)", "rgba(248, 113, 113, 0.01)");
      }

      const drawSeries = (pts, stroke, visible) => {
        const p = document.createElementNS(SVG_NS, "path");
        p.setAttribute("d", cubicBezierSpline(pts));
        p.setAttribute("fill", "none");
        p.setAttribute("stroke", stroke);
        p.setAttribute("stroke-width", visible ? "2.6" : "1.1");
        p.setAttribute("stroke-opacity", visible ? "1" : "0.18");
        svg.appendChild(p);
      };

      drawSeries(humPts, "#34d399", showHum);
      drawSeries(uvPts, "#facc15", showUv);
      drawSeries(eaqiPts, "#f87171", showEaqi);

      drawScrubCrosshair(svg, xAt(scrubHourIndex), padTop, baseY);
      if (showHum) drawChartDot(svg, humPts[scrubHourIndex], "#34d399", activeEnvSeries === "humidity" ? 4.8 : 3.8);
      if (showUv) drawChartDot(svg, uvPts[scrubHourIndex], "#facc15", activeEnvSeries === "uv" ? 4.8 : 3.8);
      if (showEaqi) drawChartDot(svg, eaqiPts[scrubHourIndex], "#f87171", activeEnvSeries === "eaqi" ? 4.8 : 3.8);

      const envCalloutText =
        activeEnvSeries === "humidity"
          ? `${activeH.time} · Humidity ${activeH.humidity ?? 55}%`
          : activeEnvSeries === "uv"
            ? `${activeH.time} · UV ${Number(activeH.uvIndex ?? 0).toFixed(1)} (${uvCategoryLabel(Number(activeH.uvIndex ?? 0))})`
            : activeEnvSeries === "eaqi"
              ? `${activeH.time} · EAQI ${activeH.eaqi ?? 20} (PM2.5 ${activeH.pm25 ?? 6})`
              : `${activeH.time} · Hum ${activeH.humidity ?? 55}% · UV ${Number(activeH.uvIndex ?? 0).toFixed(1)} · EAQI ${activeH.eaqi ?? 20}`;
      const envAccent =
        activeEnvSeries === "uv"
          ? "rgba(250, 204, 21, 0.72)"
          : activeEnvSeries === "eaqi"
            ? "rgba(248, 113, 113, 0.72)"
            : "rgba(52, 211, 153, 0.72)";
      drawScrubCallout(svg, xAt(scrubHourIndex), padTop, W, padLeft, padRight, envCalloutText, envAccent);

      renderHourlyLabels("chart-env-labels", slice, (h) => {
        if (activeEnvSeries === "uv") return `UV ${Number(h.uvIndex ?? 0).toFixed(1)}`;
        if (activeEnvSeries === "eaqi") return `EAQI ${h.eaqi ?? 20}`;
        if (activeEnvSeries === "humidity") return `${h.humidity ?? 55}%`;
        return `${h.humidity ?? 55}% · UV ${Math.round(Number(h.uvIndex ?? 0))}`;
      });
    }
  }

  // =========================================================================
  // SAVED & LAST VIEWED CITIES (#view-saved)
  // =========================================================================
  function renderSavedView() {
    if (!state || state.locked) return;
    const savedList = document.getElementById("saved-cities-list");
    const recentList = document.getElementById("recent-cities-list");
    const countBadge = document.getElementById("saved-count-badge");
    if (!savedList || !recentList) return;

    const favs = state.favourites || [];
    const recent = state.recentHistory || [];
    const activeKey = state.location ? state.location.key : "";
    if (countBadge) countBadge.textContent = String(favs.length);

    savedList.replaceChildren();
    if (!favs.length) {
      const empty = document.createElement("p");
      empty.className = "saved-empty";
      empty.textContent = "No saved cities yet. Search or click any city pin to save it here.";
      savedList.appendChild(empty);
    } else {
      for (const fav of favs) {
        const row = document.createElement("div");
        row.className = "saved-row" + (fav.location_key === activeKey ? " active-row" : "");

        const main = document.createElement("div");
        main.className = "saved-row-main";
        const nm = document.createElement("div");
        nm.className = "saved-row-name";
        nm.textContent = fav.name;
        const sub = document.createElement("div");
        sub.className = "saved-row-sub";
        sub.textContent = [fav.country, fav.continent].filter(Boolean).join(" · ") || `${fav.latitude.toFixed(2)}°, ${fav.longitude.toFixed(2)}°`;
        main.append(nm, sub);

        const right = document.createElement("div");
        right.className = "saved-row-right";

        const temp = document.createElement("span");
        temp.className = "saved-row-temp tnum";
        const tVal = document.createElement("span");
        tVal.textContent = `${fav.temp}°`;
        temp.append(tVal, createWeatherIcon(fav.icon));

        const pinBtn = document.createElement("button");
        pinBtn.className = "fav-tool-btn" + (fav.is_widget_target ? " active-pin" : "");
        pinBtn.textContent = fav.is_widget_target ? "Widget" : "Pin";
        pinBtn.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          const res = await callIpc("set_widget_target", { location_key: fav.location_key });
          if (applyStatePayload(res)) {
            renderAll();
            showToast(`${fav.name} pinned to HomeScreen Widget`);
          }
        });

        const delBtn = document.createElement("button");
        delBtn.className = "fav-tool-btn";
        delBtn.textContent = "Remove";
        delBtn.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          const res = await callIpc("remove_favourite", { location_key: fav.location_key });
          if (applyStatePayload(res)) {
            renderAll();
            showToast(`Removed ${fav.name}`);
          }
        });

        right.append(temp, pinBtn, delBtn);
        row.append(main, right);
        row.addEventListener("click", async () => {
          const res = await callIpc("select_location", { location_key: fav.location_key });
          if (applyStatePayload(res)) {
            renderAll();
            switchView("dashboard");
          }
        });
        savedList.appendChild(row);
      }
    }

    recentList.replaceChildren();
    if (!recent.length) {
      const empty = document.createElement("p");
      empty.className = "saved-empty";
      empty.textContent = "No recently viewed cities yet. Click a city on the map, globe, or search bar.";
      recentList.appendChild(empty);
    } else {
      for (const item of recent) {
        const row = document.createElement("div");
        row.className = "saved-row" + (item.location_key === activeKey ? " active-row" : "");

        const main = document.createElement("div");
        main.className = "saved-row-main";
        const nm = document.createElement("div");
        nm.className = "saved-row-name";
        nm.textContent = item.name;
        const sub = document.createElement("div");
        sub.className = "saved-row-sub tnum";
        sub.textContent = `${[item.country, item.continent].filter(Boolean).join(" · ") || "Location"} · ${Number(item.latitude).toFixed(2)}°, ${Number(item.longitude).toFixed(2)}°`;
        main.append(nm, sub);

        const right = document.createElement("div");
        right.className = "saved-row-right";
        if (typeof item.temp === "number") {
          const rTemp = document.createElement("span");
          rTemp.className = "saved-row-temp tnum";
          const rVal = document.createElement("span");
          rVal.textContent = `${item.temp}°`;
          rTemp.append(rVal, createWeatherIcon(item.icon || "cloud-sun"));
          right.appendChild(rTemp);
        }
        const alreadySaved = Boolean(item.is_saved) || favs.some((f) => f.location_key === item.location_key);
        if (!alreadySaved) {
          const saveBtn = document.createElement("button");
          saveBtn.className = "s-btn primary";
          saveBtn.textContent = "Save";
          saveBtn.addEventListener("click", async (ev) => {
            ev.stopPropagation();
            const res = await callIpc("save_location", {
              name: item.name,
              latitude: item.latitude,
              longitude: item.longitude,
              region: item.region || "",
              country: item.country || "",
              continent: item.continent || "",
            });
            if (applyStatePayload(res)) {
              renderAll();
              showToast(`Saved ${item.name}`);
            }
          });
          right.appendChild(saveBtn);
        } else {
          const tag = document.createElement("span");
          tag.className = "secondary-pill";
          tag.textContent = "Saved";
          right.appendChild(tag);
        }

        row.append(main, right);
        row.addEventListener("click", async () => {
          const res = await callIpc("view_city", {
            name: item.name,
            latitude: item.latitude,
            longitude: item.longitude,
            region: item.region || "",
            country: item.country || "",
            continent: item.continent || "",
          });
          if (applyStatePayload(res)) {
            renderAll();
            switchView("dashboard");
          }
        });
        recentList.appendChild(row);
      }
    }
  }

  // =========================================================================
  // DEDICATED SETTINGS PAGE (#view-settings)
  // =========================================================================
  function renderSettingsView() {
    if (!state || state.locked) return;
    const { location: loc, settings, security, apiVerification } = state;

    const cBtn = document.getElementById("set-temp-c");
    const fBtn = document.getElementById("set-temp-f");
    if (cBtn && fBtn) {
      cBtn.classList.toggle("primary", settings.temp_unit !== "fahrenheit");
      fBtn.classList.toggle("primary", settings.temp_unit === "fahrenheit");
    }
    document.getElementById("sel-wind-unit").value = settings.wind_unit || "kmh";
    document.getElementById("condensation-chk").checked = settings.condensation_fx !== false;
    showCondensation = settings.condensation_fx !== false;

    document.getElementById("geo-consent-chk").checked = !!settings.geo_consent;
    document.getElementById("geo-ip-chk").checked = !!settings.ip_geo_fallback;

    document.getElementById("sel-api-provider").value = settings.api_provider || "open-meteo";
    document.getElementById("api-custom-url").value = settings.api_custom_base_url || "";

    const fallbackForecastUrl = `https://api.open-meteo.com/v1/forecast?latitude=${Number(loc.latitude).toFixed(2)}&longitude=${Number(loc.longitude).toFixed(2)}&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m&hourly=temperature_2m,precipitation_probability,weather_code&daily=weather_code,temperature_2m_max,temperature_2m_min&timezone=auto`;
    const fallbackAqiUrl = `https://air-quality-api.open-meteo.com/v1/air-quality?latitude=${Number(loc.latitude).toFixed(2)}&longitude=${Number(loc.longitude).toFixed(2)}&current=european_aqi,pm2_5&hourly=european_aqi,pm2_5&timezone=auto`;

    const forecastUrl = (apiVerification && apiVerification.forecastUrl) || fallbackForecastUrl;
    const aqiUrl = (apiVerification && apiVerification.aqiUrl) || fallbackAqiUrl;

    const verifyLink = document.getElementById("settings-api-verify-link");
    const aqiLink = document.getElementById("settings-aqi-verify-link");
    const urlCode = document.getElementById("settings-api-verify-url");
    if (verifyLink) verifyLink.href = forecastUrl;
    if (aqiLink) aqiLink.href = aqiUrl;
    if (urlCode) urlCode.textContent = forecastUrl;

    const hasKey = !!(security && (security.hasCustomApiKey ?? security.has_custom_api_key));
    const apiKeyStatus = document.getElementById("api-key-status");
    if (apiKeyStatus) {
      apiKeyStatus.textContent = hasKey
        ? "Optional API key is stored encrypted inside credentials.enc (never displayed)."
        : "Using key-free Open-Meteo HTTPS API (no API key stored).";
    }

    const lockMode = (security && (security.lockMode ?? security.lock_mode)) || "keyring";
    const cipher = (security && security.cipher) || "chacha20-poly1305";
    const kdf = (security && security.kdf) || "scrypt-16384-8-1";
    const keyringBackend = (security && (security.keyringBackend ?? security.keyring_backend)) || "secret-service";
    const vaultBadge = document.getElementById("vault-status-badge");
    if (vaultBadge) {
      vaultBadge.textContent = `Mode: ${lockMode} · Cipher: ${cipher} · KDF: ${kdf} · Backend: ${keyringBackend}`;
    }

    const lockBtn = document.getElementById("btn-lock-vault");
    if (lockBtn) {
      lockBtn.disabled = lockMode !== "passphrase";
      lockBtn.title = lockMode === "passphrase"
        ? "Clear in-memory DEK and lock vault immediately"
        : "Enable passphrase protection first to lock on demand";
    }
  }

  // =========================================================================
  // MASTER RENDER
  // =========================================================================
  function formatTwoLineHeadline(label) {
    const el = document.getElementById("hero-headline");
    if (!el) return;
    el.replaceChildren();
    const words = String(label || "Clear Sky").trim().split(/\s+/);
    if (words.length >= 3) {
      el.append(document.createTextNode(words[0]), document.createElement("br"), document.createTextNode(words.slice(1).join(" ")));
    } else {
      el.textContent = label;
    }
  }

  function renderAll() {
    if (!state || state.locked) return;
    const { location: loc, current: cur, daily, favourites, selectedDayIndex } = state;
    const selDay = (selectedDayIndex > 0 && daily[selectedDayIndex]) ? daily[selectedDayIndex] : null;

    const scene = selDay ? selDay.scene : cur.scene;
    const isLight = selDay ? selDay.isLightScene : cur.isLightScene;
    currentScene = scene || "storm";

    document.body.setAttribute("data-scene", currentScene);
    document.body.setAttribute("data-light-scene", isLight ? "true" : "false");
    document.getElementById("sky-backdrop").className = `sky-backdrop scene-${currentScene}`;

    const fullLocName = [loc.name, loc.country].filter(Boolean).join(", ");
    const dispDate = selDay ? selDay.formattedDate : cur.formattedDate;
    const dispLabel = selDay ? selDay.conditionLabel : cur.conditionLabel;
    const dispSummary = selDay ? selDay.summary : cur.summary;
    const dispTemp = selDay ? selDay.temp : cur.temp;
    const dispHigh = selDay ? selDay.high : cur.high;
    const dispLow = selDay ? selDay.low : cur.low;
    const dispFeels = selDay ? selDay.feelsLike : cur.feelsLike;

    document.getElementById("z3-loc-title").textContent = fullLocName;
    document.getElementById("z3-date-title").textContent = `(${dispDate})`;
    document.getElementById("btn-unit-pill").textContent = `°${cur.unit}`;

    formatTwoLineHeadline(dispLabel);
    document.getElementById("hero-summary").textContent =
      `${dispSummary} Feels like ${dispFeels}° with ${cur.wind} and ${selDay ? selDay.precipProb : cur.precipProb}% chance of precipitation.`;
    document.getElementById("hero-temp-val").textContent = `${dispTemp}°`;
    document.getElementById("hero-temp-unit").textContent = cur.unit;
    document.getElementById("hero-high-pill").textContent = `H  ${dispHigh}°`;
    document.getElementById("hero-low-pill").textContent = `L  ${dispLow}°`;

    const notifBodyEl = document.getElementById("notif-body");
    if (notifBodyEl) {
      notifBodyEl.textContent =
        cur.aqiStep >= 3
          ? `Air quality is ${cur.aqiLevel} (EAQI ${cur.aqiScore}). Limit prolonged outdoor exertion.`
          : `${dispLabel} in ${loc.name}. Air quality is ${cur.aqiLevel} (EAQI ${cur.aqiScore}).`;
    }

    // Zone 2 AQI & Corner Map coordinates
    document.getElementById("z2-aqi-score-lbl").textContent = `EAQI ${cur.aqiScore}`;
    document.getElementById("z2-delta-pill").textContent = `↑ ${Number(cur.aqiDeltaPct || 0).toFixed(1)}%`;
    document.getElementById("z2-aqi-summary").textContent = cur.aqiSummary;
    document.querySelectorAll("#z2-scale-dots .sdot").forEach((d, idx) => d.classList.toggle("active", idx === cur.aqiStep));
    renderAqiSpline(cur);

    document.getElementById("z2-coords-lbl").textContent = `${Number(loc.latitude).toFixed(2)}°, ${Number(loc.longitude).toFixed(2)}°`;
    document.getElementById("z2-location-pill").textContent = fullLocName;
    targetYaw = (Number(loc.longitude) * Math.PI) / 180;
    targetPitch = (Number(loc.latitude) * Math.PI) / 180 * 0.55;

    // Zone 3 Right Favourites Stack
    document.getElementById("pcc-city").textContent = loc.name;
    document.getElementById("pcc-temp").textContent = `${cur.temp}°${cur.unit}`;
    document.getElementById("pcc-wind").textContent = String(cur.wind || "").split(" ").slice(0, 2).join(" ");
    document.getElementById("pcc-hum").textContent = `${cur.humidity}%`;
    document.getElementById("pcc-vis").textContent = `${cur.visibility} km`;

    const favStack = document.getElementById("favourites-stack");
    favStack.replaceChildren();
    for (const fav of favourites || []) {
      const card = document.createElement("div");
      card.className = "fav-city-card liquid-glass" + (fav.is_widget_target ? " pinned" : "");

      const left = document.createElement("div");
      const ctry = document.createElement("div");
      ctry.className = "fav-country-lbl";
      ctry.textContent = fav.country || fav.region || "Saved";
      const cname = document.createElement("div");
      cname.className = "fav-name-lbl";
      cname.textContent = fav.name;
      const cond = document.createElement("div");
      cond.className = "fav-cond-lbl";
      cond.textContent = fav.conditionLabel;
      left.append(ctry, cname, cond);

      const right = document.createElement("div");
      right.className = "fav-right tnum";
      const ti = document.createElement("div");
      ti.className = "fav-temp-icon";
      const tSpan = document.createElement("span");
      tSpan.textContent = `${fav.temp}°`;
      ti.append(tSpan, createWeatherIcon(fav.icon));

      const tools = document.createElement("div");
      tools.className = "fav-card-tools";
      const pinBtn = document.createElement("button");
      pinBtn.className = "fav-tool-btn" + (fav.is_widget_target ? " active-pin" : "");
      pinBtn.textContent = fav.is_widget_target ? "Widget" : "Pin";
      pinBtn.title = "Display on HomeScreen Widget";
      pinBtn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const res = await callIpc("set_widget_target", { location_key: fav.location_key });
        if (applyStatePayload(res)) {
          renderAll();
          showToast(`${fav.name} pinned to HomeScreen Widget`);
        }
      });

      const delBtn = document.createElement("button");
      delBtn.className = "fav-tool-btn";
      delBtn.textContent = "✕";
      delBtn.title = "Remove";
      delBtn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const res = await callIpc("remove_favourite", { location_key: fav.location_key });
        if (applyStatePayload(res)) renderAll();
      });

      tools.append(pinBtn, delBtn);
      right.append(ti, tools);
      card.append(left, right);

      card.addEventListener("click", async () => {
        const res = await callIpc("select_location", { location_key: fav.location_key });
        if (applyStatePayload(res)) renderAll();
      });
      favStack.appendChild(card);
    }

    renderBottomSpline(daily, selectedDayIndex);
    renderCornerMap();
    if (activeView === "globe") renderGlobe3D();
    renderChartsView();
    renderSavedView();
    renderSettingsView();
    scheduleDayAutoReset();
  }

  // =========================================================================
  // ATMOSPHERIC GLASS RAINDROP & SNOW FX
  // =========================================================================
  function startAtmosphericFx() {
    const canvas = document.getElementById("condensation-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    let droplets = [];
    let streaks = [];

    const resize = () => {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
      droplets = Array.from({ length: 42 }, () => ({
        x: Math.random() * canvas.width,
        y: Math.random() * canvas.height,
        r: 1.8 + Math.random() * 4.2,
        vy: 0.08 + Math.random() * 0.35,
      }));
      streaks = Array.from({ length: 45 }, () => ({
        x: Math.random() * canvas.width,
        y: Math.random() * canvas.height,
        len: 14 + Math.random() * 18,
        spd: 6 + Math.random() * 6,
      }));
    };
    window.addEventListener("resize", resize);
    resize();

    const frame = () => {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      if (showCondensation && (currentScene === "storm" || currentScene === "rain")) {
        ctx.strokeStyle = "rgba(225, 240, 255, 0.13)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        for (const s of streaks) {
          ctx.moveTo(s.x, s.y);
          ctx.lineTo(s.x - 2.5, s.y + s.len);
          s.y += s.spd;
          s.x -= 1.0;
          if (s.y > canvas.height) { s.y = -20; s.x = Math.random() * canvas.width; }
          if (s.x < 0) s.x = canvas.width;
        }
        ctx.stroke();

        for (const d of droplets) {
          ctx.beginPath();
          ctx.arc(d.x, d.y, d.r, 0, Math.PI * 2);
          ctx.fillStyle = "rgba(255, 255, 255, 0.08)";
          ctx.fill();
          ctx.beginPath();
          ctx.arc(d.x - d.r * 0.3, d.y - d.r * 0.3, d.r * 0.32, 0, Math.PI * 2);
          ctx.fillStyle = "rgba(255, 255, 255, 0.32)";
          ctx.fill();
          d.y += d.vy;
          if (d.y > canvas.height + 10) { d.y = -10; d.x = Math.random() * canvas.width; }
        }
      } else if (showCondensation && currentScene === "snow") {
        ctx.fillStyle = "rgba(255, 255, 255, 0.38)";
        for (const d of droplets) {
          ctx.beginPath();
          ctx.arc(d.x, d.y, d.r * 0.45, 0, Math.PI * 2);
          ctx.fill();
          d.y += d.vy * 3.2;
          d.x += Math.sin(d.y * 0.02) * 0.4;
          if (d.y > canvas.height) { d.y = -8; d.x = Math.random() * canvas.width; }
        }
      }
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  }

  // =========================================================================
  // EVENT WIRING
  // =========================================================================
  function wireInteractions() {
    const zone2 = document.getElementById("zone2-drawer");
    const searchInput = document.getElementById("z2-search-input");
    const searchDrop = document.getElementById("z2-search-dropdown");

    // Vault Unlock Form
    const unlockForm = document.getElementById("vault-unlock-form");
    if (unlockForm) {
      unlockForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const pass = document.getElementById("vault-unlock-input").value;
        try {
          const res = await callIpc("unlock_vault", { passphrase: pass });
          if (applyStatePayload(res)) {
            globeYaw = (state.location.longitude * Math.PI) / 180;
            globePitch = (state.location.latitude * Math.PI) / 180 * 0.55;
            targetYaw = globeYaw;
            targetPitch = globePitch;
            renderAll();
            showToast("Vento Vault unlocked");
          }
        } catch (err) {
          setVaultOverlayVisible(true, err.message || "Invalid passphrase");
        }
      });
    }

    // Zone 1 Navigation Rail
    document.querySelectorAll(".rail-nav-btn[data-nav]").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchView(btn.getAttribute("data-nav"));
      });
    });

    document.querySelectorAll("[data-back-dashboard]").forEach((btn) => {
      btn.addEventListener("click", () => switchView("dashboard"));
    });

    document.getElementById("btn-see-details").addEventListener("click", () => switchView("charts"));
    document.getElementById("btn-top-settings").addEventListener("click", () => switchView("settings"));
    document.getElementById("btn-map-expand").addEventListener("click", () => switchView("globe"));

    // Topbar actions
    document.getElementById("btn-top-search").addEventListener("click", () => {
      switchView("dashboard");
      zone2.classList.remove("hidden");
      zone2.classList.add("force-visible");
      searchInput.focus();
    });

    document.getElementById("btn-rail-sync").addEventListener("click", async () => {
      try {
        showToast("Refreshing live forecast...");
        const res = await callIpc("get_state", { force: true });
        if (applyStatePayload(res)) {
          renderAll();
          showToast("Forecast updated");
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    document.getElementById("btn-unit-pill").addEventListener("click", async () => {
      if (!state || state.locked) return;
      const next = state.settings.temp_unit === "celsius" ? "fahrenheit" : "celsius";
      const res = await callIpc("update_settings", { settings: { temp_unit: next } });
      if (applyStatePayload(res)) renderAll();
    });

    // Search autocomplete, Enter submit, and clickable search logo
    let searchTimer = null;
    let lastSearchResults = [];
    const searchSubmitBtn = document.getElementById("btn-z2-search-submit");

    function renderSearchDropdown(cities, emptyMsg = "No matching cities found") {
      searchDrop.replaceChildren();
      lastSearchResults = Array.isArray(cities) ? cities : [];
      if (!lastSearchResults.length) {
        const empty = document.createElement("div");
        empty.className = "search-empty";
        empty.textContent = emptyMsg;
        searchDrop.appendChild(empty);
        searchDrop.classList.remove("hidden");
        return;
      }
      for (const c of lastSearchResults) {
        const opt = document.createElement("div");
        opt.className = "search-opt";
        const left = document.createElement("div");
        const title = document.createElement("div");
        title.textContent = c.name;
        const sub = document.createElement("div");
        sub.className = "search-opt-sub";
        sub.textContent = [c.region, c.country].filter(Boolean).join(", ");
        left.append(title, sub);

        const coords = document.createElement("span");
        coords.className = "search-opt-sub tnum";
        coords.textContent = `${Number(c.latitude).toFixed(2)}°, ${Number(c.longitude).toFixed(2)}°`;
        opt.append(left, coords);

        opt.addEventListener("click", async () => {
          searchDrop.classList.add("hidden");
          searchInput.value = "";
          lastSearchResults = [];
          await selectCityFromMapOrGlobe(c, "dashboard");
        });
        searchDrop.appendChild(opt);
      }
      searchDrop.classList.remove("hidden");
    }

    async function runCitySearch(q, { autoSelectFirst = false } = {}) {
      const clean = String(q || "").trim();
      if (clean.length < 2) {
        const quick = (state && Array.isArray(state.catalogCities))
          ? state.catalogCities.filter((c) => Number(c.tier || 1) === 1).slice(0, 6)
          : [];
        if (quick.length) {
          renderSearchDropdown(quick, "Type at least 2 characters to search");
        } else {
          searchDrop.classList.add("hidden");
        }
        return;
      }
      try {
        const cities = await callIpc("search_cities", { query: clean });
        if (autoSelectFirst && Array.isArray(cities) && cities.length > 0) {
          searchDrop.classList.add("hidden");
          searchInput.value = "";
          lastSearchResults = [];
          await selectCityFromMapOrGlobe(cities[0], "dashboard");
          return;
        }
        renderSearchDropdown(cities, `No cities found for "${clean}"`);
      } catch (e) {
        showToast(e.message);
      }
    }

    searchInput.addEventListener("input", () => {
      clearTimeout(searchTimer);
      const q = searchInput.value.trim();
      if (q.length < 2) {
        searchDrop.classList.add("hidden");
        lastSearchResults = [];
        return;
      }
      searchTimer = setTimeout(() => runCitySearch(q, { autoSelectFirst: false }), 220);
    });

    searchInput.addEventListener("keydown", async (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        clearTimeout(searchTimer);
        const q = searchInput.value.trim();
        if (q.length >= 2) {
          await runCitySearch(q, { autoSelectFirst: true });
        }
      } else if (e.key === "Escape") {
        searchDrop.classList.add("hidden");
      }
    });

    if (searchSubmitBtn) {
      searchSubmitBtn.addEventListener("click", async (e) => {
        e.preventDefault();
        clearTimeout(searchTimer);
        const q = searchInput.value.trim();
        if (q.length >= 2) {
          if (!searchDrop.classList.contains("hidden") && lastSearchResults.length > 0) {
            const topCity = lastSearchResults[0];
            searchDrop.classList.add("hidden");
            searchInput.value = "";
            lastSearchResults = [];
            await selectCityFromMapOrGlobe(topCity, "dashboard");
          } else {
            await runCitySearch(q, { autoSelectFirst: false });
          }
        } else {
          searchInput.focus();
          await runCitySearch("", { autoSelectFirst: false });
        }
      });
    }

    document.addEventListener("click", (e) => {
      if (!e.target.closest(".z2-search-wrap")) searchDrop.classList.add("hidden");
    });

    document.getElementById("btn-z2-locate").addEventListener("click", async () => {
      try {
        showToast("Detecting rounded position...");
        const res = await callIpc("locate_me");
        if (applyStatePayload(res)) {
          renderAll();
          showToast("Location updated");
        }
      } catch (e) {
        switchView("settings");
        showToast(e.message);
      }
    });

    // Corner World Map Zoom / Pan / Pin Click
    const cornerCanvas = document.getElementById("corner-map-canvas");
    const cornerTip = document.getElementById("corner-map-tooltip");

    const setMapZoom = (nextZoom, anchorX = null, anchorY = null) => {
      const clamped = Math.max(1.0, Math.min(4.5, nextZoom));
      if (anchorX !== null && anchorY !== null && clamped !== mapZoom) {
        const W = cornerCanvas.width;
        const H = cornerCanvas.height;
        const lonAtAnchor = mapCenterLon + ((anchorX - W * 0.5) / (W * mapZoom)) * 360;
        const latAtAnchor = mapCenterLat - ((anchorY - H * 0.5) / (H * mapZoom)) * 180;
        mapZoom = clamped;
        mapCenterLon = lonAtAnchor - ((anchorX - W * 0.5) / (W * mapZoom)) * 360;
        if (mapCenterLon > 180) mapCenterLon -= 360;
        if (mapCenterLon < -180) mapCenterLon += 360;
        mapCenterLat = Math.max(-65, Math.min(75, latAtAnchor + ((anchorY - H * 0.5) / (H * mapZoom)) * 180));
      } else {
        mapZoom = clamped;
      }
      renderCornerMap();
    };

    document.getElementById("btn-map-zoom-in").addEventListener("click", () => setMapZoom(mapZoom * 1.38));
    document.getElementById("btn-map-zoom-out").addEventListener("click", () => setMapZoom(mapZoom / 1.38));
    document.getElementById("btn-map-reset").addEventListener("click", () => {
      mapZoom = 1.0;
      mapCenterLon = 12.0;
      mapCenterLat = 18.0;
      hoveredMapCity = null;
      renderCornerMap();
    });

    cornerCanvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      const rect = cornerCanvas.getBoundingClientRect();
      const ax = ((e.clientX - rect.left) / Math.max(1, rect.width)) * cornerCanvas.width;
      const ay = ((e.clientY - rect.top) / Math.max(1, rect.height)) * cornerCanvas.height;
      const factor = e.deltaY < 0 ? 1.22 : 1 / 1.22;
      setMapZoom(mapZoom * factor, ax, ay);
    }, { passive: false });

    cornerCanvas.addEventListener("dblclick", (e) => {
      const rect = cornerCanvas.getBoundingClientRect();
      const ax = ((e.clientX - rect.left) / Math.max(1, rect.width)) * cornerCanvas.width;
      const ay = ((e.clientY - rect.top) / Math.max(1, rect.height)) * cornerCanvas.height;
      setMapZoom(mapZoom * 1.6, ax, ay);
    });

    cornerCanvas.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      draggingMap = true;
      mapDragMoved = false;
      prevMx = e.clientX;
      prevMy = e.clientY;
      cornerCanvas.setPointerCapture(e.pointerId);
    });

    cornerCanvas.addEventListener("pointermove", (e) => {
      const rect = cornerCanvas.getBoundingClientRect();
      const cx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * cornerCanvas.width;
      const cy = ((e.clientY - rect.top) / Math.max(1, rect.height)) * cornerCanvas.height;

      if (draggingMap) {
        const dx = e.clientX - prevMx;
        const dy = e.clientY - prevMy;
        if (Math.abs(dx) > 3 || Math.abs(dy) > 3) mapDragMoved = true;
        mapCenterLon -= (dx / Math.max(1, rect.width)) * (360 / mapZoom);
        if (mapCenterLon > 180) mapCenterLon -= 360;
        if (mapCenterLon < -180) mapCenterLon += 360;
        mapCenterLat = Math.max(-65, Math.min(75, mapCenterLat + (dy / Math.max(1, rect.height)) * (180 / mapZoom)));
        prevMx = e.clientX;
        prevMy = e.clientY;
        hoveredMapCity = null;
        renderCornerMap();
        cornerTip.classList.add("hidden");
        return;
      }

      const hit = findNearestPin(mapScreenPins, cx, cy, 13);
      const prevHov = hoveredMapCity;
      hoveredMapCity = hit ? hit.city : null;
      if (prevHov !== hoveredMapCity) renderCornerMap();

      if (hit) {
        cornerTip.textContent = `${hit.city.name} · ${hit.city.country}`;
        cornerTip.style.left = `${e.clientX - rect.left}px`;
        cornerTip.style.top = `${e.clientY - rect.top}px`;
        cornerTip.classList.remove("hidden");
        cornerCanvas.style.cursor = "pointer";
      } else {
        cornerTip.classList.add("hidden");
        cornerCanvas.style.cursor = "grab";
      }
    });

    cornerCanvas.addEventListener("pointerup", async (e) => {
      const wasDrag = mapDragMoved;
      draggingMap = false;
      if (cornerCanvas.hasPointerCapture && cornerCanvas.hasPointerCapture(e.pointerId)) {
        cornerCanvas.releasePointerCapture(e.pointerId);
      }
      if (wasDrag) return;
      const rect = cornerCanvas.getBoundingClientRect();
      const cx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * cornerCanvas.width;
      const cy = ((e.clientY - rect.top) / Math.max(1, rect.height)) * cornerCanvas.height;
      const hit = findNearestPin(mapScreenPins, cx, cy, 14);
      if (hit) {
        await selectCityFromMapOrGlobe(hit.city, "dashboard");
      }
    });

    cornerCanvas.addEventListener("pointercancel", () => {
      draggingMap = false;
      mapDragMoved = false;
    });

    cornerCanvas.addEventListener("pointerleave", () => {
      cornerTip.classList.add("hidden");
      if (hoveredMapCity) {
        hoveredMapCity = null;
        renderCornerMap();
      }
    });

    // Interactive 3D Globe (#globe-canvas-3d)
    const globeCanvas = document.getElementById("globe-canvas-3d");
    const globeTip = document.getElementById("globe-3d-tooltip");

    const setGlobeZoom = (nextZoom) => {
      targetGlobeZoom = Math.max(1.0, Math.min(4.5, nextZoom));
    };

    document.getElementById("btn-globe-zoom-in").addEventListener("click", () => setGlobeZoom(targetGlobeZoom * 1.38));
    document.getElementById("btn-globe-zoom-out").addEventListener("click", () => setGlobeZoom(targetGlobeZoom / 1.38));
    document.getElementById("btn-globe-reset").addEventListener("click", () => {
      targetGlobeZoom = 1.0;
      velYaw = 0;
      velPitch = 0;
      if (state && state.location) {
        targetYaw = (Number(state.location.longitude) * Math.PI) / 180;
        targetPitch = (Number(state.location.latitude) * Math.PI) / 180 * 0.55;
      }
    });

    globeCanvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.22 : 1 / 1.22;
      setGlobeZoom(targetGlobeZoom * factor);
    }, { passive: false });

    globeCanvas.addEventListener("dblclick", () => {
      setGlobeZoom(targetGlobeZoom * 1.5);
    });

    globeCanvas.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      draggingGlobe = true;
      globeDragMoved = false;
      velYaw = 0;
      velPitch = 0;
      prevGx = e.clientX;
      prevGy = e.clientY;
      globeCanvas.setPointerCapture(e.pointerId);
    });

    globeCanvas.addEventListener("pointermove", (e) => {
      const rect = globeCanvas.getBoundingClientRect();
      const cx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * globeCanvas.width;
      const cy = ((e.clientY - rect.top) / Math.max(1, rect.height)) * globeCanvas.height;

      if (draggingGlobe) {
        const dx = e.clientX - prevGx;
        const dy = e.clientY - prevGy;
        if (Math.abs(dx) > 3 || Math.abs(dy) > 3) globeDragMoved = true;
        const sens = 0.0075 / Math.max(1.0, globeZoom * 0.65);
        const stepYaw = -dx * sens;
        const stepPitch = dy * sens;
        globeYaw += stepYaw;
        globePitch = Math.max(-1.25, Math.min(1.25, globePitch + stepPitch));
        targetYaw = globeYaw;
        targetPitch = globePitch;
        velYaw = stepYaw * 0.65;
        velPitch = stepPitch * 0.65;
        prevGx = e.clientX;
        prevGy = e.clientY;
        hoveredGlobeCity = null;
        globeTip.classList.add("hidden");
        return;
      }

      const hit = findNearestPin(globeScreenPins, cx, cy, 16);
      hoveredGlobeCity = hit ? hit.city : null;
      if (hit) {
        globeTip.textContent = `${hit.city.name} · ${hit.city.country}`;
        globeTip.style.left = `${e.clientX - rect.left}px`;
        globeTip.style.top = `${e.clientY - rect.top}px`;
        globeTip.classList.remove("hidden");
        globeCanvas.style.cursor = "pointer";
      } else {
        globeTip.classList.add("hidden");
        globeCanvas.style.cursor = "grab";
      }
    });

    globeCanvas.addEventListener("pointerup", async (e) => {
      const wasDrag = globeDragMoved;
      draggingGlobe = false;
      if (globeCanvas.hasPointerCapture && globeCanvas.hasPointerCapture(e.pointerId)) {
        globeCanvas.releasePointerCapture(e.pointerId);
      }
      if (wasDrag) return;
      const rect = globeCanvas.getBoundingClientRect();
      const cx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * globeCanvas.width;
      const cy = ((e.clientY - rect.top) / Math.max(1, rect.height)) * globeCanvas.height;
      const hit = findNearestPin(globeScreenPins, cx, cy, 16);
      if (hit) {
        velYaw = 0;
        velPitch = 0;
        await selectCityFromMapOrGlobe(hit.city, "globe");
      }
    });

    globeCanvas.addEventListener("pointercancel", () => {
      draggingGlobe = false;
      globeDragMoved = false;
      velYaw = 0;
      velPitch = 0;
    });

    globeCanvas.addEventListener("pointerleave", () => {
      globeTip.classList.add("hidden");
      hoveredGlobeCity = null;
    });

    // City Side-Facts Panel actions
    document.getElementById("btn-sidefacts-close").addEventListener("click", closeSideFacts);

    document.getElementById("btn-sidefacts-save").addEventListener("click", async () => {
      if (!activeSideFacts) return;
      try {
        const res = await callIpc("save_location", {
          name: activeSideFacts.name,
          latitude: activeSideFacts.latitude,
          longitude: activeSideFacts.longitude,
          region: activeSideFacts.region || "",
          country: activeSideFacts.country || "",
          continent: activeSideFacts.continent || "",
        });
        if (applyStatePayload(res)) {
          renderAll();
          showToast(`Saved ${activeSideFacts.name}`);
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    document.getElementById("btn-sidefacts-pin").addEventListener("click", async () => {
      if (!activeSideFacts) return;
      try {
        const res = await callIpc("save_location", {
          name: activeSideFacts.name,
          latitude: activeSideFacts.latitude,
          longitude: activeSideFacts.longitude,
          region: activeSideFacts.region || "",
          country: activeSideFacts.country || "",
          continent: activeSideFacts.continent || "",
          set_widget_target: true,
        });
        if (applyStatePayload(res)) {
          renderAll();
          showToast(`${activeSideFacts.name} pinned to HomeScreen Widget`);
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    // Live 24h Charts hover + ArrowLeft/ArrowRight scrubbing
    for (const svgId of ["chart-temp-precip-svg", "chart-wind-svg", "chart-env-svg"]) {
      const svg = document.getElementById(svgId);
      svg.addEventListener("mousemove", (e) => {
        if (!state || !state.hourly || !state.hourly.length) return;
        const rect = svg.getBoundingClientRect();
        const plotStart = rect.width * (52 / 960);
        const plotWidth = Math.max(1, rect.width * ((960 - 52 - 46) / 960));
        const rel = Math.max(0, Math.min(1, (e.clientX - rect.left - plotStart) / plotWidth));
        const count = Math.min(24, state.hourly.length);
        const nextIdx = Math.round(rel * (count - 1));
        if (nextIdx !== scrubHourIndex) {
          scrubHourIndex = nextIdx;
          renderChartsView();
        }
      });
    }

    document.querySelectorAll(".hourly-chart-card").forEach((card) => {
      card.addEventListener("keydown", (e) => {
        if (!state || !state.hourly || !state.hourly.length) return;
        const maxIdx = Math.min(24, state.hourly.length) - 1;
        if (e.key === "ArrowRight") {
          e.preventDefault();
          scrubHourIndex = Math.min(maxIdx, scrubHourIndex + 1);
          renderChartsView();
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          scrubHourIndex = Math.max(0, scrubHourIndex - 1);
          renderChartsView();
        }
      });
    });

    document.querySelectorAll(".series-pill[data-env-series]").forEach((pill) => {
      pill.addEventListener("click", () => {
        activeEnvSeries = pill.getAttribute("data-env-series") || "all";
        document.querySelectorAll(".series-pill[data-env-series]").forEach((p) => {
          p.classList.toggle("active", p === pill);
        });
        renderChartsView();
      });
    });

    // Saved & Last Viewed History
    document.getElementById("btn-clear-history").addEventListener("click", async () => {
      try {
        const res = await callIpc("clear_history", {});
        if (applyStatePayload(res)) {
          renderAll();
          showToast("Last viewed history cleared");
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    // Settings: Display & Units
    document.getElementById("set-temp-c").addEventListener("click", async () => {
      const res = await callIpc("update_settings", { settings: { temp_unit: "celsius" } });
      if (applyStatePayload(res)) renderAll();
    });
    document.getElementById("set-temp-f").addEventListener("click", async () => {
      const res = await callIpc("update_settings", { settings: { temp_unit: "fahrenheit" } });
      if (applyStatePayload(res)) renderAll();
    });
    document.getElementById("condensation-chk").addEventListener("change", (e) => {
      showCondensation = e.target.checked;
    });

    document.getElementById("btn-save-display").addEventListener("click", async () => {
      try {
        const res = await callIpc("update_settings", {
          settings: {
            wind_unit: document.getElementById("sel-wind-unit").value,
            condensation_fx: document.getElementById("condensation-chk").checked,
          },
        });
        if (applyStatePayload(res)) {
          renderAll();
          showToast("Display preferences saved");
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    // Settings: Weather API & Live Verification Link
    document.getElementById("btn-copy-api-url").addEventListener("click", async () => {
      const urlText = document.getElementById("settings-api-verify-url").textContent || "";
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(urlText);
          showToast("API verification URL copied");
        } else {
          showToast(urlText);
        }
      } catch (_e) {
        showToast("Copy unavailable in sandbox");
      }
    });

    document.getElementById("btn-save-api").addEventListener("click", async () => {
      try {
        const res = await callIpc("set_api_config", {
          api_provider: document.getElementById("sel-api-provider").value,
          api_custom_base_url: document.getElementById("api-custom-url").value.trim(),
          api_key: document.getElementById("api-key-input").value,
        });
        document.getElementById("api-key-input").value = "";
        if (applyStatePayload(res)) {
          renderAll();
          showToast("Weather API configuration saved");
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    document.getElementById("btn-clear-api-key").addEventListener("click", async () => {
      try {
        const res = await callIpc("set_api_config", {
          api_provider: document.getElementById("sel-api-provider").value,
          api_custom_base_url: document.getElementById("api-custom-url").value.trim(),
          clear_api_key: true,
        });
        document.getElementById("api-key-input").value = "";
        if (applyStatePayload(res)) {
          renderAll();
          showToast("Stored API key cleared");
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    // Settings: Location & Privacy
    document.getElementById("btn-save-location-prefs").addEventListener("click", async () => {
      try {
        const res = await callIpc("update_settings", {
          settings: {
            geo_consent: document.getElementById("geo-consent-chk").checked,
            ip_geo_fallback: document.getElementById("geo-ip-chk").checked,
          },
        });
        if (applyStatePayload(res)) {
          renderAll();
          showToast("Privacy settings saved");
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    document.getElementById("btn-launch-widget").addEventListener("click", async () => {
      try {
        await callIpc("launch_desktop_widget");
        showToast("HomeScreen Widget active on desktop");
      } catch (e) {
        showToast(e.message);
      }
    });

    // Settings: Vault Passphrase Lock Controls
    document.getElementById("btn-set-passphrase").addEventListener("click", async () => {
      const curPass = document.getElementById("vault-current-pass").value;
      const newPass = document.getElementById("vault-new-pass").value;
      try {
        const res = await callIpc("set_vault_passphrase", {
          current_passphrase: curPass,
          new_passphrase: newPass,
        });
        document.getElementById("vault-current-pass").value = "";
        document.getElementById("vault-new-pass").value = "";
        if (applyStatePayload(res)) {
          renderAll();
          showToast("Vault passphrase protection enabled");
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    document.getElementById("btn-disable-passphrase").addEventListener("click", async () => {
      const curPass = document.getElementById("vault-current-pass").value;
      try {
        const res = await callIpc("disable_vault_passphrase", {
          current_passphrase: curPass,
        });
        document.getElementById("vault-current-pass").value = "";
        document.getElementById("vault-new-pass").value = "";
        if (applyStatePayload(res)) {
          renderAll();
          showToast("Reverted vault unlock to OS Keyring mode");
        }
      } catch (e) {
        showToast(e.message);
      }
    });

    document.getElementById("btn-lock-vault").addEventListener("click", async () => {
      try {
        const res = await callIpc("lock_vault", {});
        applyStatePayload(res);
        showToast("Vento Vault locked");
      } catch (e) {
        showToast(e.message);
      }
    });
  }

  async function boot() {
    startAtmosphericFx();
    startGlobeAnimationLoop();
    wireInteractions();
    try {
      const res = await callIpc("get_state", { force: false });
      if (applyStatePayload(res)) {
        globeYaw = (Number(state.location.longitude) * Math.PI) / 180;
        globePitch = (Number(state.location.latitude) * Math.PI) / 180 * 0.55;
        targetYaw = globeYaw;
        targetPitch = globePitch;
        renderAll();
      }
    } catch (e) {
      showToast(e.message);
    }
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
