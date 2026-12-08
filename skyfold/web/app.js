/* skyfold web app: live map, list, detail card and timeline. No build step, no framework. */
(function () {
  "use strict";

  var KINDS = ["aircraft", "ship", "aprs", "satellite"];
  var KIND_NAME = { aircraft: "Aircraft", ship: "Ship", aprs: "APRS", satellite: "Satellite" };
  var POLL_MS = 2000;
  var TRAIL_LEN = 24;
  var PAST_S = 3600;
  var FUTURE_S = 12 * 3600;

  var ICON = {
    aircraft: '<path class="body" d="M12 2c.9 0 1.4.9 1.4 2v5.2l7.6 4.4v2l-7.6-2.2v4.4l2.4 1.8V21L12 20l-3.8 1v-1.4l2.4-1.8v-4.4L3 15.6v-2l7.6-4.4V4c0-1.1.5-2 1.4-2z"/>',
    ship: '<path class="body" d="M12 2l5 7v11.5a1.5 1.5 0 0 1-1.5 1.5h-7A1.5 1.5 0 0 1 7 20.5V9z"/>',
    aprs: '<circle class="body" cx="12" cy="12" r="6.5"/><circle cx="12" cy="12" r="2.2" fill="#fff" stroke="none"/>',
    aprsMoving: '<path class="body" d="M12 3l7 17-7-4-7 4z"/>',
    satellite: '<g class="body"><rect x="9" y="9" width="6" height="6" rx="1"/><rect x="1.5" y="10" width="6" height="4" rx=".6"/><rect x="16.5" y="10" width="6" height="4" rx=".6"/></g>'
  };
  var SIZE = { aircraft: 26, ship: 20, aprs: 18, satellite: 28 };

  // ---- state ---------------------------------------------------------------------------------------
  var S = {
    config: null,
    objects: new Map(),     // key -> latest object from /api/state
    markers: new Map(),     // key -> Leaflet marker
    trails: new Map(),      // key -> [[lat, lon], ...] collected client-side
    trailLines: new Map(),  // key -> polyline
    visible: { aircraft: true, ship: true, aprs: true, satellite: true },
    selected: null,
    selectedDetail: null,
    follow: false,
    query: "",
    sort: "near",
    replayT: null,
    timeline: null,
    serverSkew: 0
  };

  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  };
  var nowS = function () { return Date.now() / 1000 + S.serverSkew; };
  var hhmm = function (t) {
    var d = new Date(t * 1000);
    return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
  };
  var cssVar = function (name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); };

  function fetchJSON(url) {
    return fetch(url, { cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error(url + " " + r.status);
      return r.json();
    });
  }

  // ---- distance helpers ------------------------------------------------------------------------------
  function distKm(a, b, c, d) {
    var r = Math.PI / 180, x = Math.sin((c - a) * r / 2), y = Math.sin((d - b) * r / 2);
    var h = x * x + Math.cos(a * r) * Math.cos(c * r) * y * y;
    return 12742 * Math.asin(Math.min(1, Math.sqrt(h)));
  }
  function distFromObserver(o) {
    var ob = S.config && S.config.observer;
    return ob ? distKm(ob.lat, ob.lon, o.lat, o.lon) : null;
  }

  // ---- formatting -----------------------------------------------------------------------------------
  function fmtNum(v, digits) { return v == null ? "–" : Number(v).toLocaleString(undefined, { maximumFractionDigits: digits || 0 }); }
  function subline(o) {
    var i = o.info || {};
    if (o.kind === "aircraft") {
      var ft = o.alt_m == null ? null : o.alt_m / 0.3048;
      var alt = i.on_ground ? "ground" : ft == null ? null
        : ft >= 18000 ? "FL" + String(Math.round(ft / 100)).padStart(3, "0") : fmtNum(ft) + " ft";
      return [i.type, alt, o.speed_kn == null ? null : fmtNum(o.speed_kn) + " kn"].filter(Boolean).join(" · ");
    }
    if (o.kind === "ship") return [i.ship_type, o.speed_kn == null ? null : fmtNum(o.speed_kn, 1) + " kn", i.destination ? "→ " + i.destination : null].filter(Boolean).join(" · ");
    if (o.kind === "aprs") return [i.type, i.comment].filter(Boolean).join(" · ") || "Station";
    if (o.kind === "satellite") return (i.elevation > 0 ? "Up · el " + fmtNum(i.elevation) + "°" : "Below horizon") + " · " + fmtNum(o.alt_m / 1000) + " km";
    return "";
  }
  function age(t) {
    var s = Math.max(0, Math.round(nowS() - t));
    return s < 60 ? s + " s ago" : s < 3600 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago";
  }

  // ---- map ------------------------------------------------------------------------------------------
  var map, trailRenderer, observerMarker, footprint, groundTrack, selTrail;

  function initMap(cfg) {
    var ob = cfg.observer;
    map = L.map("map", { zoomControl: true, worldCopyJump: true, preferCanvas: false, attributionControl: true })
      .setView(ob ? [ob.lat, ob.lon] : [30, 0], ob ? 9 : 3);
    L.tileLayer(cfg.tiles, { maxZoom: 18, attribution: cfg.attribution, crossOrigin: true }).addTo(map);
    trailRenderer = L.canvas({ padding: 0.3 });
    if (ob) {
      observerMarker = L.marker([ob.lat, ob.lon], {
        icon: L.divIcon({ className: "", html: '<div class="observer" title="Receiver"></div>', iconSize: [16, 16] }),
        keyboard: false, interactive: false, zIndexOffset: -100
      }).addTo(map);
    }
    var labels = function () {
      $("map").classList.toggle("hide-labels", map.getZoom() < 9);
      $("map").classList.toggle("hide-minor-labels", map.getZoom() < 11);
    };
    map.on("zoomend", labels);
    labels();
    map.on("dragstart", function () { if (S.follow) { S.follow = false; $("d-follow").checked = false; } });
  }

  function iconHtml(o) {
    var kind = o.kind, path = ICON[kind];
    if (kind === "aprs" && o.course != null && o.speed_kn) path = ICON.aprsMoving;
    var rot = (kind === "satellite" || (kind === "aprs" && path === ICON.aprs)) ? 0 : (o.course || 0);
    var label = esc(o.label || o.id);
    return '<div class="g" style="transform:rotate(' + rot + 'deg)"><svg viewBox="0 0 24 24">' + path +
      '</svg></div><span class="mk-label">' + label + "</span>";
  }

  function makeMarker(o) {
    var sz = SIZE[o.kind];
    var m = L.marker([o.lat, o.lon], {
      icon: L.divIcon({ className: "mk mk-" + o.kind, html: iconHtml(o), iconSize: [sz, sz], iconAnchor: [sz / 2, sz / 2] }),
      title: (o.label || o.id) + " (" + KIND_NAME[o.kind] + ")",
      keyboard: false, riseOnHover: true,
      zIndexOffset: o.kind === "satellite" ? 400 : o.kind === "aircraft" ? 300 : 0
    });
    m.on("click", function () { select(o.key, true); });
    m._kind = o.kind;
    m._sig = "";
    return m;
  }

  function updateMarker(m, o) {
    m.setLatLng([o.lat, o.lon]);
    var el = m.getElement();
    if (!el) return;
    var sig = (o.label || "") + "|" + (o.speed_kn ? 1 : 0);
    if (sig !== m._sig) { // label or icon variant changed: rebuild once
      m._sig = sig;
      el.innerHTML = iconHtml(o);
    } else {
      var g = el.firstChild;
      var rot = (o.kind === "satellite" || (o.kind === "aprs" && !(o.course != null && o.speed_kn))) ? 0 : (o.course || 0);
      if (g) g.style.transform = "rotate(" + rot + "deg)";
    }
    el.classList.toggle("sel", S.selected === o.key);
  }

  function render(objs, isReplay) {
    var seen = new Set();
    objs.forEach(function (o) {
      if (!S.visible[o.kind]) return;
      seen.add(o.key);
      var m = S.markers.get(o.key);
      if (!m) { m = makeMarker(o); S.markers.set(o.key, m); m.addTo(map); }
      updateMarker(m, o);
      if (!isReplay && o.kind !== "satellite") {
        var tr = S.trails.get(o.key) || [];
        var last = tr[tr.length - 1];
        if (!last || last[0] !== o.lat || last[1] !== o.lon) {
          tr.push([o.lat, o.lon]);
          if (tr.length > TRAIL_LEN) tr.shift();
          S.trails.set(o.key, tr);
        }
      }
    });
    S.markers.forEach(function (m, key) {
      if (!seen.has(key)) { map.removeLayer(m); S.markers.delete(key); }
    });
    drawTrails(isReplay ? new Set() : seen);
  }

  function drawTrails(keys) {
    S.trailLines.forEach(function (line, key) {
      if (!keys.has(key)) { map.removeLayer(line); S.trailLines.delete(key); }
    });
    keys.forEach(function (key) {
      var tr = S.trails.get(key);
      if (!tr || tr.length < 2) return;
      var kind = key.split(":")[0];
      var color = cssVar({ aircraft: "--air", ship: "--sea", aprs: "--aprs" }[kind] || "--sat");
      var line = S.trailLines.get(key);
      if (!line) {
        line = L.polyline(tr, { renderer: trailRenderer, color: color, weight: 2, opacity: 0.35, interactive: false });
        S.trailLines.set(key, line);
        line.addTo(map);
      } else {
        line.setLatLngs(tr);
        line.setStyle({ color: color });
      }
    });
    S.trails.forEach(function (_, key) { if (!S.objects.has(key)) S.trails.delete(key); });
  }

  // ---- list -----------------------------------------------------------------------------------------
  function renderList() {
    var q = S.query.toLowerCase();
    var rows = [];
    S.objects.forEach(function (o) {
      if (!S.visible[o.kind]) return;
      if (q) {
        var hay = [o.label, o.id, o.info && o.info.callsign, o.info && o.info.destination, o.info && o.info.type,
          o.info && o.info.registration, o.info && o.info.ship_type].join(" ").toLowerCase();
        if (hay.indexOf(q) < 0) return;
      }
      rows.push(o);
    });
    rows.forEach(function (o) { o._d = distFromObserver(o); });
    if (S.sort === "near") rows.sort(function (a, b) { return (a._d == null ? 1e9 : a._d) - (b._d == null ? 1e9 : b._d); });
    else if (S.sort === "recent") rows.sort(function (a, b) { return b.last_seen - a.last_seen; });
    else rows.sort(function (a, b) { return String(a.label).localeCompare(String(b.label)); });
    rows = rows.slice(0, 300);
    var ul = $("list");
    if (!rows.length) {
      ul.innerHTML = '<li class="empty">' + (q ? "Nothing matches “" + esc(S.query) + "”." : "Nothing in the sky yet. Waiting for data.") + "</li>";
      return;
    }
    ul.innerHTML = rows.map(function (o) {
      var path = o.kind === "aprs" ? ICON.aprs : ICON[o.kind];
      return '<li class="row" role="option" tabindex="0" data-key="' + esc(o.key) + '" data-kind="' + o.kind + '" aria-selected="' +
        (S.selected === o.key) + '"><span class="ico"><svg viewBox="0 0 24 24" style="fill:currentColor;stroke:none">' +
        path.replace(/class="body"/g, "") + '</svg></span><span><div class="name">' + esc(o.label || o.id) +
        '</div><div class="sub">' + esc(subline(o)) + '</div></span><span class="dist">' +
        (o._d == null ? "" : fmtNum(o._d, o._d < 10 ? 1 : 0) + " km") + "</span></li>";
    }).join("");
  }

  // ---- detail ---------------------------------------------------------------------------------------
  function select(key, fly) {
    S.selected = key;
    S.selectedDetail = null;
    clearSelectionLayers();
    if (!key) { $("detail").hidden = true; S.follow = false; renderList(); refreshMarkerSel(); return; }
    var o = S.objects.get(key);
    if (o && fly) map.flyTo([o.lat, o.lon], Math.max(map.getZoom(), o.kind === "satellite" ? 4 : 9), { duration: 0.6 });
    if (window.matchMedia("(max-width: 720px), (max-height: 480px)").matches) setPanel(false);
    renderDetail();
    renderList();
    refreshMarkerSel();
    loadDetail(key);
  }

  function refreshMarkerSel() {
    S.markers.forEach(function (m, k) { var el = m.getElement(); if (el) el.classList.toggle("sel", k === S.selected); });
  }

  function clearSelectionLayers() {
    [footprint, groundTrack, selTrail].forEach(function (l) { if (l) map.removeLayer(l); });
    footprint = groundTrack = selTrail = null;
  }

  function loadDetail(key) {
    fetchJSON("api/object?key=" + encodeURIComponent(key)).then(function (d) {
      if (S.selected !== key) return;
      S.selectedDetail = d;
      clearSelectionLayers();
      var color = cssVar({ aircraft: "--air", ship: "--sea", aprs: "--aprs", satellite: "--sat" }[d.kind]);
      if (d.kind === "satellite") {
        if (d.ground_track) groundTrack = L.polyline(splitDateline(d.ground_track), { color: color, weight: 2, opacity: 0.8, dashArray: "6 6", interactive: false }).addTo(map);
        if (d.info && d.info.footprint_km) footprint = L.circle([d.lat, d.lon], { radius: d.info.footprint_km * 1000, color: color, weight: 1, fillOpacity: 0.07, interactive: false }).addTo(map);
      } else if (d.trail && d.trail.length > 1) {
        selTrail = L.polyline(d.trail, { color: color, weight: 3, opacity: 0.9, interactive: false }).addTo(map);
      }
      renderDetail();
    }).catch(function () { /* object expired */ });
  }

  function splitDateline(pts) {
    var out = [[]];
    pts.forEach(function (p, i) {
      if (i && Math.abs(p[1] - pts[i - 1][1]) > 180) out.push([]);
      out[out.length - 1].push(p);
    });
    return out;
  }

  function renderDetail() {
    var o = S.objects.get(S.selected);
    if (!o) { $("detail").hidden = true; return; }
    var d = $("detail"), i = o.info || {};
    d.hidden = false;
    d.style.setProperty("--c", cssVar({ aircraft: "--air", ship: "--sea", aprs: "--aprs", satellite: "--sat" }[o.kind]));
    $("d-kind").textContent = KIND_NAME[o.kind];
    $("d-title").textContent = o.label || o.id;
    var rows = [];
    var add = function (k, v) { if (v != null && v !== "" && v !== "–") rows.push([k, v]); };
    var dist = distFromObserver(o);
    if (o.kind === "aircraft") {
      add("ICAO", i.hex); add("Registration", i.registration); add("Type", i.type); add("Squawk", i.squawk);
      add("Altitude", i.on_ground ? "on ground" : o.alt_m == null ? null : fmtNum(o.alt_m / 0.3048) + " ft");
      add("Vertical rate", i.vertical_rate_fpm == null ? null : fmtNum(i.vertical_rate_fpm) + " ft/min");
      add("Ground speed", o.speed_kn == null ? null : fmtNum(o.speed_kn) + " kn");
      add("Track", o.course == null ? null : fmtNum(o.course) + "°");
      add("Signal", i.rssi == null ? null : fmtNum(i.rssi, 1) + " dBFS");
      add("Emergency", i.emergency);
    } else if (o.kind === "ship") {
      add("MMSI", i.mmsi); add("Callsign", i.callsign); add("Type", i.ship_type); add("Status", i.status);
      add("Speed", o.speed_kn == null ? null : fmtNum(o.speed_kn, 1) + " kn");
      add("Course", o.course == null ? null : fmtNum(o.course) + "°");
      add("Destination", i.destination); add("Length", i.length_m == null ? null : i.length_m + " m");
    } else if (o.kind === "aprs") {
      add("Station", o.id); add("Symbol", i.type || i.symbol); add("Comment", i.comment); add("Via", i.via);
      add("Path", i.path);
      add("Speed", o.speed_kn ? fmtNum(o.speed_kn) + " kn" : null);
      add("Course", o.speed_kn && o.course != null ? fmtNum(o.course) + "°" : null);
      add("Altitude", o.alt_m == null ? null : fmtNum(o.alt_m) + " m");
    } else {
      add("NORAD", i.norad); add("Altitude", fmtNum(o.alt_m / 1000) + " km");
      add("Velocity", o.speed_kn == null ? null : fmtNum(o.speed_kn * 1.852 / 3600, 2) + " km/s");
      add("Azimuth", fmtNum(i.azimuth) + "°"); add("Elevation", fmtNum(i.elevation, 1) + "°");
      add("Range", fmtNum(i.range_km) + " km");
    }
    add("Position", o.lat.toFixed(4) + ", " + o.lon.toFixed(4));
    if (dist != null && o.kind !== "satellite") add("Distance", fmtNum(dist, 1) + " km");
    if (o.kind !== "satellite") { add("Last heard", age(o.last_seen)); add("Messages", fmtNum(o.messages)); }
    $("d-grid").innerHTML = rows.map(function (r) { return "<dt>" + esc(r[0]) + "</dt><dd>" + esc(r[1]) + "</dd>"; }).join("");
    var extra = "";
    var det = S.selectedDetail;
    if (o.kind === "satellite" && det && det.passes) {
      extra = "<h3>Next passes</h3>" + (det.passes.length ? '<ul class="passes">' + det.passes.map(function (p) {
        return "<li><span>" + hhmm(p.aos) + "–" + hhmm(p.los) + "</span><span>max " + Math.round(p.max_el) + "°</span></li>";
      }).join("") + "</ul>" : '<p class="sub">No pass above the minimum elevation in the next 12 hours.</p>');
    }
    $("d-extra").innerHTML = extra;
    $("d-follow").checked = S.follow;
  }

  // ---- live polling ---------------------------------------------------------------------------------
  function applyState(st) {
    S.serverSkew = st.now - Date.now() / 1000;
    S.objects = new Map(st.objects.map(function (o) { return [o.key, o]; }));
    KINDS.forEach(function (k) {
      var el = document.querySelector('[data-count="' + k + '"]');
      if (el) el.textContent = st.counts[k] || 0;
    });
    $("demo-pill").hidden = !st.demo;
    renderSources(st.sources || {});
    if (S.replayT == null) render(st.objects, false);
    if (S.selected) {
      var o = S.objects.get(S.selected);
      if (!o) { select(null); }
      else {
        renderDetail();
        if (footprint) footprint.setLatLng([o.lat, o.lon]);
        if (selTrail && o.kind !== "satellite") selTrail.addLatLng([o.lat, o.lon]);
        if (S.follow && S.replayT == null) map.panTo([o.lat, o.lon], { animate: true, duration: 1 });
      }
    }
    renderList();
  }

  function renderSources(src) {
    var names = { adsb: "Aircraft", ais: "Ships", aprs: "APRS", satellites: "Satellites" };
    var keys = Object.keys(src);
    $("sources-sum").innerHTML = keys.map(function (k) { return '<i class="' + (src[k].ok ? "ok" : "") + '"></i>'; }).join("");
    $("sources").innerHTML = keys.length ? keys.map(function (k) {
      var s = src[k];
      return '<li title="' + esc(s.detail) + '"><i class="' + (s.ok ? "ok" : "") + '"></i><b>' + esc(names[k] || k) +
        "</b><span>" + esc(s.detail) + "</span></li>";
    }).join("") : '<li><span>No sources configured.</span></li>';
  }

  function poll() {
    fetchJSON("api/state").then(applyState).catch(function () {
      $("sources").innerHTML = '<li><i></i><b>Server</b><span>not reachable, retrying</span></li>';
    }).finally(function () { setTimeout(poll, document.hidden ? POLL_MS * 5 : POLL_MS); });
  }

  // ---- timeline ---------------------------------------------------------------------------------------
  var tl = { canvas: null, ctx: null, w: 0, h: 0, passRects: [] };

  function pollTimeline() {
    fetchJSON("api/timeline").then(function (d) { S.timeline = d; drawTimeline(); })
      .catch(function () {}).finally(function () { setTimeout(pollTimeline, 15000); });
  }

  function tlX(t, now) {
    var mid = tl.w / 2;
    if (t <= now) return mid - (now - t) / PAST_S * mid;
    return mid + (t - now) / FUTURE_S * (tl.w - mid);
  }
  function tlT(x, now) {
    var mid = tl.w / 2;
    return x <= mid ? now - (mid - x) / mid * PAST_S : now + (x - mid) / (tl.w - mid) * FUTURE_S;
  }

  function sizeCanvas() {
    var c = tl.canvas, r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    tl.w = r.width; tl.h = r.height;
    c.width = Math.max(1, Math.round(r.width * dpr)); c.height = Math.max(1, Math.round(r.height * dpr));
    tl.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function drawTimeline() {
    if (!tl.ctx) return;
    var ctx = tl.ctx, w = tl.w, h = tl.h, now = nowS(), mid = w / 2;
    var muted = cssVar("--muted"), line = cssVar("--line");
    ctx.clearRect(0, 0, w, h);
    var top = 4, bottom = h - 16, plotH = bottom - top;
    ctx.fillStyle = cssVar("--hover");
    ctx.fillRect(0, top, w, plotH);
    // ticks
    ctx.font = "11px " + cssVar("--font").split(",")[0];
    ctx.fillStyle = muted; ctx.strokeStyle = line; ctx.lineWidth = 1; ctx.textBaseline = "alphabetic";
    (w < 520 ? [-30] : [-45, -30, -15]).forEach(function (m) {
      var x = Math.round(tlX(now + m * 60, now)) + 0.5;
      ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, bottom); ctx.stroke();
      ctx.textAlign = "center"; ctx.fillText(m + " min", x, h - 3);
    });
    (w < 520 ? [6] : [3, 6, 9]).forEach(function (hr) {
      var x = Math.round(tlX(now + hr * 3600, now)) + 0.5;
      ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, bottom); ctx.stroke();
      ctx.textAlign = "center"; ctx.fillText(hhmm(now + hr * 3600), x, h - 3);
    });
    var d = S.timeline;
    // past: stacked activity
    if (d && d.activity && d.activity.length > 1) {
      var series = [["--sea", 2], ["--aprs", 3], ["--air", 1]];
      var max = 1;
      d.activity.forEach(function (a) { max = Math.max(max, a[1] + a[2] + a[3]); });
      var base = d.activity.map(function () { return 0; });
      series.forEach(function (s) {
        var col = cssVar(s[0]);
        ctx.beginPath();
        var pts = d.activity.filter(function (a) { return a[0] >= now - PAST_S; });
        if (pts.length < 2) return;
        var off = d.activity.length - pts.length;
        pts.forEach(function (a, i) {
          var x = tlX(a[0], now), y = bottom - (base[i + off] + a[s[1]]) / max * plotH * 0.92;
          if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        });
        for (var i = pts.length - 1; i >= 0; i--) {
          ctx.lineTo(tlX(pts[i][0], now), bottom - base[i + off] / max * plotH * 0.92);
        }
        ctx.closePath();
        ctx.globalAlpha = 0.55; ctx.fillStyle = col; ctx.fill(); ctx.globalAlpha = 1;
        pts.forEach(function (a, i) { base[i + off] += a[s[1]]; });
      });
    }
    // future: satellite passes in lanes
    tl.passRects = [];
    if (d && d.passes) {
      var lanes = [], laneH = Math.max(6, Math.min(14, plotH / 4 - 3)), satCol = cssVar("--sat");
      d.passes.forEach(function (p) {
        var x0 = Math.max(mid, tlX(p.aos, now)), x1 = Math.max(x0 + 3, tlX(p.los, now));
        if (x0 > w) return;
        var lane = 0;
        while (lanes[lane] != null && lanes[lane] > x0 - 2) lane++;
        if (lane > 3) return;
        lanes[lane] = x1;
        var y = top + 3 + lane * (laneH + 3);
        ctx.globalAlpha = 0.35 + 0.65 * Math.min(1, p.max_el / 70);
        ctx.fillStyle = satCol;
        roundRect(ctx, x0, y, x1 - x0, laneH, 3); ctx.fill();
        ctx.globalAlpha = 1;
        tl.passRects.push({ x0: x0, x1: x1, y0: y, y1: y + laneH, p: p });
      });
    }
    // now marker
    ctx.strokeStyle = cssVar("--text"); ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(mid, top); ctx.lineTo(mid, bottom); ctx.stroke();
    ctx.textAlign = "center"; ctx.fillStyle = cssVar("--text"); ctx.fillText("now", mid, h - 3);
    // replay cursor
    if (S.replayT != null) {
      var rx = tlX(S.replayT, now);
      ctx.strokeStyle = cssVar("--sat"); ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(rx, top); ctx.lineTo(rx, bottom); ctx.stroke();
      ctx.fillStyle = cssVar("--sat");
      ctx.beginPath(); ctx.arc(rx, top + 4, 5, 0, Math.PI * 2); ctx.fill();
    }
  }

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }

  function passAt(x, y) {
    for (var i = 0; i < tl.passRects.length; i++) {
      var r = tl.passRects[i];
      if (x >= r.x0 - 3 && x <= r.x1 + 3 && y >= r.y0 - 4 && y <= r.y1 + 4) return r.p;
    }
    return null;
  }

  var replayTimer = null;
  function startReplay(t) {
    var range = S.timeline && S.timeline.history;
    var now = nowS();
    t = Math.min(now, Math.max(now - PAST_S, t));
    if (range) t = Math.max(range[0], t);
    if (now - t < 15) { goLive(); return; }
    S.replayT = t;
    document.querySelector(".stage").classList.add("replaying");
    document.querySelector(".timeline").classList.add("replaying-tl");
    $("replay-badge").hidden = false;
    $("replay-time").textContent = hhmm(t) + " (" + Math.round((now - t) / 60) + " min ago)";
    tl.canvas.setAttribute("aria-valuenow", String(-Math.round((now - t) / 60)));
    tl.canvas.setAttribute("aria-valuetext", "Replay " + hhmm(t));
    drawTimeline();
    clearTimeout(replayTimer);
    replayTimer = setTimeout(function () {
      fetchJSON("api/replay?t=" + t).then(function (f) {
        if (S.replayT == null) return;
        render(f.objects.map(function (o) {
          var live = S.objects.get(o.key);
          o.label = live ? live.label : o.id;
          o.speed_kn = live ? live.speed_kn : null;
          return o;
        }), true);
      }).catch(function () {});
    }, 60);
  }

  function goLive() {
    S.replayT = null;
    document.querySelector(".stage").classList.remove("replaying");
    document.querySelector(".timeline").classList.remove("replaying-tl");
    $("replay-badge").hidden = true;
    tl.canvas.setAttribute("aria-valuenow", "0");
    tl.canvas.setAttribute("aria-valuetext", "Live");
    render(Array.from(S.objects.values()), false);
    drawTimeline();
  }

  function initTimeline() {
    tl.canvas = $("tl"); tl.ctx = tl.canvas.getContext("2d");
    sizeCanvas();
    var dragging = false;
    var tip = $("tl-tip");
    function local(e) { var r = tl.canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
    tl.canvas.addEventListener("pointerdown", function (e) {
      var p = local(e), now = nowS();
      var pass = passAt(p[0], p[1]);
      if (pass) { var key = "satellite:" + pass.norad; if (S.objects.has(key)) select(key, true); return; }
      if (p[0] <= tl.w / 2) { dragging = true; tl.canvas.setPointerCapture(e.pointerId); startReplay(tlT(p[0], now)); }
    });
    tl.canvas.addEventListener("pointermove", function (e) {
      var p = local(e), now = nowS();
      if (dragging) { startReplay(tlT(Math.min(p[0], tl.w / 2), now)); return; }
      var pass = passAt(p[0], p[1]);
      if (pass) {
        tip.hidden = false;
        tip.textContent = pass.sat + " · " + hhmm(pass.aos) + "–" + hhmm(pass.los) + " · max " + Math.round(pass.max_el) + "°";
        var left = Math.min(Math.max(8, p[0] - 60), tl.w - 200);
        tip.style.left = left + "px";
      } else if (p[0] <= tl.w / 2) {
        tip.hidden = false; tip.textContent = "Replay " + hhmm(tlT(p[0], now));
        tip.style.left = Math.max(8, p[0] - 40) + "px";
      } else tip.hidden = true;
    });
    var end = function () { dragging = false; };
    tl.canvas.addEventListener("pointerup", end);
    tl.canvas.addEventListener("pointercancel", end);
    tl.canvas.addEventListener("pointerleave", function () { tip.hidden = true; });
    tl.canvas.addEventListener("keydown", function (e) {
      var now = nowS(), t = S.replayT == null ? now : S.replayT;
      if (e.key === "ArrowLeft") { startReplay(t - 60); e.preventDefault(); }
      else if (e.key === "ArrowRight") { if (S.replayT != null) startReplay(t + 60); e.preventDefault(); }
      else if (e.key === "Escape" || e.key === "End") { goLive(); e.preventDefault(); }
    });
    $("go-live").addEventListener("click", goLive);
    new ResizeObserver(function () { sizeCanvas(); drawTimeline(); }).observe(tl.canvas);
    setInterval(function () { $("clock").textContent = hhmm(nowS()); drawTimeline(); }, 5000);
    $("clock").textContent = hhmm(nowS());
  }

  // ---- controls ---------------------------------------------------------------------------------------
  function setPanel(open) {
    $("panel").classList.toggle("open", open);
    $("list-toggle").setAttribute("aria-expanded", String(open));
    $("list-toggle").setAttribute("aria-label", open ? "Hide list" : "Show list");
  }

  function initControls() {
    document.querySelectorAll(".chip").forEach(function (b) {
      b.addEventListener("click", function () {
        var k = b.dataset.kind;
        S.visible[k] = !S.visible[k];
        b.setAttribute("aria-pressed", String(S.visible[k]));
        if (S.selected && S.selected.indexOf(k + ":") === 0 && !S.visible[k]) select(null);
        render(Array.from(S.objects.values()), false);
        renderList();
      });
    });
    document.querySelectorAll(".seg").forEach(function (b) {
      b.addEventListener("click", function () {
        S.sort = b.dataset.sort;
        document.querySelectorAll(".seg").forEach(function (x) { x.setAttribute("aria-pressed", String(x === b)); });
        renderList();
      });
    });
    $("search").addEventListener("input", function (e) { S.query = e.target.value.trim(); renderList(); });
    $("list").addEventListener("click", function (e) {
      var li = e.target.closest(".row"); if (li) select(li.dataset.key, true);
    });
    $("list").addEventListener("keydown", function (e) {
      var li = e.target.closest(".row");
      if (li && (e.key === "Enter" || e.key === " ")) { select(li.dataset.key, true); e.preventDefault(); }
    });
    $("d-close").addEventListener("click", function () { select(null); });
    $("d-follow").addEventListener("change", function (e) {
      S.follow = e.target.checked;
      var o = S.objects.get(S.selected);
      if (S.follow && o) map.panTo([o.lat, o.lon]);
    });
    $("list-toggle").addEventListener("click", function () { setPanel(!$("panel").classList.contains("open")); });
    $("theme-toggle").addEventListener("click", function () {
      var t = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", t);
      try { localStorage.setItem("skyfold-theme", t); } catch (e) { /* ignore */ }
      syncTheme();
      drawTimeline();
      drawTrails(new Set(S.trailLines.keys()));
      if (S.selected) loadDetail(S.selected);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && document.activeElement !== tl.canvas) {
        if (S.selected) select(null); else setPanel(false);
      } else if (e.key === "/" && document.activeElement.tagName !== "INPUT") {
        e.preventDefault(); setPanel(true); $("search").focus();
      }
    });
    syncTheme();
    if (window.matchMedia("(max-width: 720px), (max-height: 480px)").matches) $("sources-box").open = false;
  }

  function syncTheme() {
    var dark = document.documentElement.getAttribute("data-theme") === "dark";
    $("theme-toggle").setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
    document.querySelector('meta[name="theme-color"]').setAttribute("content", dark ? "#0b1020" : "#f4f2ec");
  }

  // Optional URL parameters: ?theme=light|dark, ?select=<kind:id>, ?replay=<minutes ago> (handy for screenshots).
  function applyUrl() {
    var p = new URLSearchParams(location.search);
    if (p.get("theme") === "light" || p.get("theme") === "dark") {
      document.documentElement.setAttribute("data-theme", p.get("theme"));
      syncTheme();
    }
    return p;
  }

  // ---- start ------------------------------------------------------------------------------------------
  var params = applyUrl();
  fetchJSON("api/config").then(function (cfg) {
    S.config = cfg;
    initMap(cfg);
    initControls();
    initTimeline();
    poll();
    pollTimeline();
    if (params.get("select")) {
      var tries = 0, want = params.get("select");
      var t = setInterval(function () {
        var key = want;
        if (want === "highest-satellite") {
          var top = null;
          S.objects.forEach(function (o) { if (o.kind === "satellite" && (!top || o.info.elevation > top.info.elevation)) top = o; });
          key = top && top.key;
        } else if (want === "first-aircraft") {
          var best = null;
          S.objects.forEach(function (o) { if (o.kind === "aircraft" && (!best || o._d < best._d)) best = o; });
          key = best && best.key;
        }
        if ((key && S.objects.has(key)) || ++tries > 20) { clearInterval(t); if (key && S.objects.has(key)) select(key, false); }
      }, 300);
    }
    if (params.get("panel") === "open") setPanel(true);
    if (params.get("zoom")) map.setZoom(Number(params.get("zoom")));
  }).catch(function (e) {
    document.body.insertAdjacentHTML("beforeend", '<p class="empty">Cannot reach the skyfold server: ' + esc(e.message) + "</p>");
  });
})();
