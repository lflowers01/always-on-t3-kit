(function (root) {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  // Single source of truth for desk, monitor, chair/walking-pad, link, and seat coordinates
  const DESK_METRICS = {
    lead: { deskW: 84, deskH: 34, deskOffsetY: -34, monitorW: 30, chairW: 20, chairH: 15, chairGapY: 5, seatOffsetY: 16, standOffsetY: 19, linkOffsetY: 12 },
    sub: { deskW: 68, deskH: 30, deskOffsetY: -34, monitorW: 24, chairW: 20, chairH: 15, chairGapY: 5, seatOffsetY: 12, standOffsetY: 15, linkOffsetY: 10 }
  };

  function getDeskMetrics(isSub) { return isSub ? DESK_METRICS.sub : DESK_METRICS.lead; }

  function getDeskRect(cx, cy, isSub) {
    const m = getDeskMetrics(isSub);
    return { x: Math.round(cx - m.deskW / 2), y: Math.round(cy + m.deskOffsetY), w: m.deskW, h: m.deskH };
  }

  function getChairRect(cx, cy, isSub) {
    const m = getDeskMetrics(isSub);
    const d = getDeskRect(cx, cy, isSub);
    return { x: Math.round(cx - m.chairW / 2), y: d.y + d.h + m.chairGapY, w: m.chairW, h: m.chairH };
  }

  function seatPointForDesk(deskObj) {
    const m = getDeskMetrics(deskObj.isSub);
    return { x: deskObj.x, y: deskObj.y + (deskObj.isStanding ? m.standOffsetY : m.seatOffsetY) };
  }

  function getConferenceMetrics(box) {
    const tw = Math.min(200, box.w - 86), th = 54;
    const tx = Math.round(box.x + (box.w - tw) / 2), ty = Math.round(box.y + 92);
    const chairCount = 4, step = Math.floor((tw - 48) / Math.max(1, chairCount - 1));
    const chairs = [];
    for (let i = 0; i < chairCount; i++) {
      const x = tx + 16 + i * step;
      chairs.push({ x: x, cx: x + 8, northY: ty - 14, southY: ty + th + 4 });
    }
    return { tw: tw, th: th, tx: tx, ty: ty, chairs: chairs };
  }

  function getPrinterMetrics(box) {
    const px = Math.round(box.x + 22), py = Math.round(box.y + 62);
    const filingX = Math.round(box.x + 124), filingY = Math.round(box.y + 38);
    const shelfX = Math.round(box.x + 18), shelfY = Math.round(box.y + 130);
    return {
      copier: { x: px, y: py, cx: px + 29, frontY: py + 52 },
      filing: { x: filingX, y: filingY, cx: filingX + 11, frontY: filingY + 38 },
      shelf: { x: shelfX, y: shelfY, frontX: shelfX + 114, cy: shelfY + 12 }
    };
  }

  function getCoffeeMetrics(box) {
    const cx = box.x + 96, cy = box.y + 46, cw = Math.max(92, box.w - 146);
    const t1x = Math.round(box.x + box.w * 0.42), t1y = Math.round(box.y + 118), t2y = Math.round(box.y + 182);
    const coolerX = box.x + box.w - 38, coolerY = box.y + 154;
    return {
      counter: { x: cx, y: cy, w: cw },
      maker: { x: cx + 17, y: cy + 38 },
      cooler: { x: coolerX, y: coolerY, standX: coolerX - 16, standY: coolerY + 14 },
      table1: { x: t1x, y: t1y, leftX: t1x - 30, rightX: t1x + 30, seatY: t1y + 5 },
      table2: { x: t1x, y: t2y, leftX: t1x - 28, rightX: t1x + 28, seatY: t2y + 6 }
    };
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const key in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, key)) node.setAttribute(key, String(attrs[key]));
      }
    }
    return node;
  }

  function addPx(parent, x, y, w, h, fill, opacity) {
    const attrs = { x: x, y: y, width: w, height: h, fill: fill };
    if (opacity !== undefined) attrs.opacity = opacity;
    parent.appendChild(svgEl("rect", attrs));
  }

  function addRects(parent, rects) {
    for (let i = 0; i < rects.length; i++) {
      const r = rects[i];
      addPx(parent, r[0], r[1], r[2], r[3], r[4], r[5]);
    }
  }

  function shortTitle(text, maxLen) {
    const s = String(text || "Untitled").trim();
    return s.length <= maxLen ? s : s.slice(0, maxLen - 1) + "\u2026";
  }

  function drawSvgDefs(svg) {
    const defs = svgEl("defs");
    const pats = [
      ["off-bullpen-carpet", 24, 24, [[0, 0, 24, 24, "#d4ccbe"], [0, 0, 24, 1, "#c8bfb0"], [0, 0, 1, 24, "#c8bfb0"], [4, 5, 2, 2, "#c4bba9"], [15, 13, 2, 2, "#ddd6c9"], [10, 19, 2, 2, "#c4bba9"]]],
      ["off-wood-floor", 40, 16, [[0, 0, 40, 16, "#bd9162"], [0, 0, 40, 7, "#c89c6c"], [0, 7, 40, 1, "#9c7146"], [0, 15, 40, 1, "#9c7146"], [16, 0, 1, 7, "#9c7146"], [34, 8, 1, 7, "#9c7146"], [4, 2, 8, 1, "#d4ab7e", 0.45], [22, 10, 9, 1, "#d4ab7e", 0.4]]],
      ["off-kitchen-tile", 24, 24, [[0, 0, 24, 24, "#e7e1d6"], [0, 0, 12, 12, "#d8d1c5"], [12, 12, 12, 12, "#d8d1c5"], [0, 11, 24, 1, "#c9c2b5"], [11, 0, 1, 24, "#c9c2b5"]]],
      ["off-conf-carpet", 20, 20, [[0, 0, 20, 20, "#bac4cf"], [0, 0, 20, 1, "#aeb9c5"], [4, 6, 2, 2, "#c7d0da"], [13, 14, 2, 2, "#a8b3bf"]]],
      ["off-copy-tile", 24, 24, [[0, 0, 24, 24, "#cfc9be"], [0, 0, 24, 1, "#bfb9ad"], [0, 0, 1, 24, "#bfb9ad"]]],
      ["off-grass", 32, 32, [[0, 0, 32, 32, "#4e8f45"], [4, 6, 4, 2, "#5ca352"], [6, 4, 2, 2, "#6bb560"], [20, 18, 4, 2, "#427d3a"], [12, 26, 2, 2, "#6bb560"], [26, 8, 2, 2, "#5ca352"]]],
      ["off-asphalt", 24, 24, [[0, 0, 24, 24, "#3a404a"], [5, 7, 2, 2, "#454c57"], [17, 15, 2, 2, "#30363f"]]],
      ["off-bath-tile", 16, 16, [[0, 0, 16, 16, "#d4e4ec"], [0, 0, 8, 8, "#c3d8e3"], [8, 8, 8, 8, "#c3d8e3"], [0, 7, 16, 1, "#b1cad7"], [7, 0, 1, 16, "#b1cad7"]]],
      ["off-server-tile", 20, 20, [[0, 0, 20, 20, "#2a323d"], [0, 0, 20, 1, "#1f2630"], [0, 0, 1, 20, "#1f2630"], [9, 9, 2, 2, "#374151"]]]
    ];
    for (let i = 0; i < pats.length; i++) {
      const p = pats[i];
      const pat = svgEl("pattern", { id: p[0], width: p[1], height: p[2], patternUnits: "userSpaceOnUse" });
      addRects(pat, p[3]);
      defs.appendChild(pat);
    }
    svg.appendChild(defs);
  }

  function drawPixelTree(g, cx, cy) {
    addRects(g, [
      [cx - 18, cy + 12, 36, 10, "#22421e", 0.45], [cx - 5, cy + 4, 10, 14, "#6b4423"], [cx - 3, cy + 6, 4, 10, "#85562e"],
      [cx - 20, cy - 12, 40, 20, "#225c28"], [cx - 16, cy - 22, 32, 22, "#2e7a34"], [cx - 11, cy - 26, 22, 14, "#3fa147"], [cx - 6, cy - 22, 10, 6, "#6bd173"]
    ]);
  }

  function drawParkedCar(g, x, y, bodyCol, roofCol) {
    addRects(g, [
      [x + 2, y + 36, 42, 6, "#1c1f26", 0.5], [x, y + 4, 46, 32, bodyCol], [x + 4, y + 2, 38, 36, bodyCol],
      [x + 8, y + 6, 30, 28, roofCol], [x + 11, y + 9, 24, 7, "#bae6fd", 0.85], [x + 11, y + 25, 24, 5, "#7dd3fc", 0.75],
      [x + 4, y + 2, 6, 3, "#fef08a"], [x + 36, y + 2, 6, 3, "#fef08a"], [x + 4, y + 35, 6, 3, "#ef4444"], [x + 36, y + 35, 6, 3, "#ef4444"]
    ]);
  }

  function drawExteriorGrounds(svg, layout) {
    const W = layout.worldW, H = layout.worldH, m = layout.margin;
    const lotH = Math.max(58, m - 28), entryY = layout.receptionBox.y + 50;
    addRects(svg, [
      [0, 0, W, H, "url(#off-grass)"], [0, 0, W, lotH, "url(#off-asphalt)"], [0, lotH, W, 6, "#cbd5e1"], [0, lotH + 6, W, 4, "#64748b", 0.45],
      [m - 24, m - 20, W - (m - 24) * 2, H - (m - 20) * 2, "#c8c2b8"], [m - 22, m - 18, W - (m - 22) * 2, H - (m - 18) * 2, "#d8d2c7"],
      [0, entryY - 4, m - 10, 56, "#b8b1a6"], [0, entryY, m - 10, 48, "#d6cfc4"],
      [m - 22, entryY - 6, 16, 60, "#334155"], [m - 20, entryY - 4, 12, 56, "#475569"]
    ]);
    for (let sx = 44; sx < W - 40; sx += 76) addPx(svg, sx, 6, 3, lotH - 10, "#e2e8f0", 0.72);
    const cars = [
      { dx: 58, body: "#b91c1c", roof: "#dc2626" }, { dx: 210, body: "#94a3b8", roof: "#cbd5e1" },
      { dx: 438, body: "#1d4ed8", roof: "#3b82f6" }, { dx: 742, body: "#e2e8f0", roof: "#f8fafc" }, { dx: 1046, body: "#0f766e", roof: "#14b8a6" }
    ];
    for (let i = 0; i < cars.length; i++) if (cars[i].dx + 56 < W) drawParkedCar(svg, cars[i].dx, 10, cars[i].body, cars[i].roof);
    for (let wx = 12; wx < m - 22; wx += 18) addPx(svg, wx, entryY + 2, 2, 44, "#a69f94");
    for (let hx = m + 16; hx < W - m - 24; hx += 48) {
      addRects(svg, [[hx, H - m + 26, 36, 16, "#1f5c28"], [hx + 3, H - m + 28, 30, 10, "#2f7d38"], [hx + 6, H - m + 29, 10, 4, "#4ca355"]]);
    }
    drawPixelTree(svg, 36, H - 42); drawPixelTree(svg, W - 38, H - 42);
    drawPixelTree(svg, 36, entryY + 120); drawPixelTree(svg, W - 38, m + 140);
    if (H > 680) { drawPixelTree(svg, 36, Math.round(H * 0.62)); drawPixelTree(svg, W - 38, Math.round(H * 0.62)); }
  }

  function drawPottedPlant(g, cx, cy) {
    addRects(g, [
      [cx - 10, cy + 7, 20, 6, "#3a3026", 0.28], [cx - 8, cy + 1, 16, 10, "#a65438"], [cx - 9, cy - 1, 18, 4, "#c26b4b"],
      [cx - 7, cy + 2, 14, 2, "#783a25"], [cx - 11, cy - 11, 22, 11, "#1b6b3a"], [cx - 9, cy - 14, 18, 11, "#248549"],
      [cx - 6, cy - 16, 12, 8, "#34a85a"], [cx - 11, cy - 8, 5, 5, "#227d44"], [cx + 6, cy - 8, 5, 5, "#227d44"], [cx - 3, cy - 14, 4, 3, "#6ee790"]
    ]);
  }

  function drawWaterCooler(g, x, y) {
    addRects(g, [
      [x - 1, y + 26, 20, 5, "#3a3026", 0.24], [x, y + 10, 18, 18, "#f1f5f9"], [x + 2, y + 12, 14, 14, "#cbd5e1"],
      [x + 4, y + 18, 4, 3, "#0284c7"], [x + 10, y + 18, 4, 3, "#dc2626"], [x + 3, y - 4, 12, 14, "#38bdf8", 0.85],
      [x + 5, y - 2, 3, 9, "#e0f2fe", 0.9], [x + 5, y - 6, 8, 3, "#0369a1"]
    ]);
  }

  function drawRug(g, x, y, w, h, mainColor, borderColor) {
    addRects(g, [[x, y, w, h, borderColor, 0.85], [x + 4, y + 4, w - 8, h - 8, mainColor, 0.88], [x + 9, y + 9, w - 18, h - 18, borderColor, 0.3]]);
    for (let fy = y + 4; fy < y + h - 4; fy += 6) {
      addPx(g, x - 3, fy, 3, 2, "#e5dcc8");
      addPx(g, x + w, fy, 3, 2, "#e5dcc8");
    }
  }

  function drawBookshelf(g, x, y, w) {
    addRects(g, [[x + 2, y + 26, w, 5, "#3a3026", 0.28], [x, y, w, 26, "#6b482e"], [x + 3, y + 3, w - 6, 9, "#472f1d"], [x + 3, y + 14, w - 6, 9, "#472f1d"]]);
    const colors = ["#c2410c", "#1d4ed8", "#15803d", "#b45309", "#7e22ce", "#be123c", "#0f766e"];
    for (let bx = x + 5, idx = 0; bx < x + w - 8; bx += 7, idx++) {
      addPx(g, bx, y + 4, 5, 8, colors[idx % colors.length]);
      addPx(g, bx, y + 15, 5, 8, colors[(idx + 3) % colors.length]);
    }
  }

  function drawFramedArt(g, x, y, w, h, accent) {
    addRects(g, [[x, y, w, h, "#5c3d24"], [x + 2, y + 2, w - 4, h - 4, "#f5f0e6"], [x + 4, y + 4, w - 8, h - 8, accent || "#60a5fa", 0.75], [x + 5, y + h - 7, w - 10, 3, "#15803d", 0.8]]);
  }

  function drawWallClock(g, cx, cy) {
    addRects(g, [[cx - 7, cy - 7, 14, 14, "#334155"], [cx - 5, cy - 5, 10, 10, "#f8fafc"], [cx - 1, cy - 4, 2, 4, "#0f172a"], [cx, cy - 1, 4, 2, "#dc2626"]]);
  }

  function drawTrashBin(g, x, y, blue) {
    addRects(g, [[x, y, 10, 12, blue ? "#1d4ed8" : "#475569"], [x + 2, y + 2, 6, 4, blue ? "#1e3a8a" : "#1e293b"], [x + 1, y + 9, 8, 2, blue ? "#3b82f6" : "#64748b"]]);
  }

  function drawSofa(g, x, y, w) {
    const mid = x + Math.round(w / 2);
    addRects(g, [
      [x + 2, y + 30, w, 5, "#3a3026", 0.25], [x, y, w, 12, "#3b526b"], [x, y + 8, 10, 22, "#3b526b"],
      [x + w - 10, y + 8, 10, 22, "#3b526b"], [x + 10, y + 10, w - 20, 19, "#4e6a87"], [mid - 1, y + 11, 2, 17, "#32465c"], [x + 10, y + 26, w - 20, 4, "#2a3b4d"]
    ]);
  }

  const TOILET_EGG_SEED = Math.floor(Math.random() * 1000000);

  function propHash(str) {
    let h = 2166136261 >>> 0;
    const s = String(str || "prop");
    for (let i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619) >>> 0;
    }
    return h >>> 0;
  }

  function drawWhiteboard(g, x, y, w, accent, liveStats, onLiveWb, seedKey) {
    const variant = liveStats ? -1 : (propHash(seedKey || (x + "," + y)) % 6);
    if (variant === 3) {
      // Corkboard with pinned notes & pushpins
      addRects(g, [[x + 2, y + 4, w, 24, "#3a3026", 0.22], [x, y, w, 24, "#6b482e"], [x + 3, y + 3, w - 6, 18, "#b08968"], [x + 4, y + 4, w - 8, 16, "#c29b78"]]);
      addRects(g, [
        [x + 7, y + 6, 14, 11, "#fef9c3"], [x + 13, y + 6, 2, 2, "#ef4444"], [x + 9, y + 10, 9, 1, "#78716c"], [x + 9, y + 13, 7, 1, "#78716c"],
        [x + 26, y + 7, 16, 10, "#f8fafc"], [x + 33, y + 7, 2, 2, accent || "#3b82f6"], [x + 28, y + 11, 11, 1, "#64748b"],
        [x + 47, y + 6, 12, 11, "#fde68a"], [x + 52, y + 6, 2, 2, "#10b981"], [x + 49, y + 10, 8, 1, "#78716c"]
      ]);
      if (w > 82) addRects(g, [[x + 64, y + 7, 16, 10, "#e0f2fe"], [x + 71, y + 7, 2, 2, "#ef4444"], [x + 66, y + 11, 10, 1, "#475569"]]);
      return;
    }
    addRects(g, [[x + 2, y + 4, w, 24, "#3a3026", 0.22], [x, y, w, 24, "#64748b"], [x + 3, y + 3, w - 6, 17, "#f8fafc"], [x + 3, y + 18, w - 6, 2, "#cbd5e1"]]);
    if (liveStats) {
      const t = svgEl("text", {
        x: x + Math.round(w / 2), y: y + 14, fill: "#0f172a", "font-size": "8.5", "font-weight": "700",
        "text-anchor": "middle", "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace", "data-live-wb": "1"
      });
      t.textContent = "RUN:" + liveStats.running + " WAIT:" + liveStats.waiting + " IDLE:" + liveStats.idle;
      g.appendChild(t);
      if (typeof onLiveWb === "function") onLiveWb(t);
    } else if (variant === 0) {
      // Kanban sticky-note columns
      addRects(g, [
        [x + 28, y + 4, 1, 14, "#cbd5e1"], [x + 54, y + 4, 1, 14, "#cbd5e1"],
        [x + 7, y + 6, 9, 5, accent], [x + 17, y + 6, 8, 5, "#f59e0b"], [x + 7, y + 12, 11, 4, "#94a3b8"],
        [x + 32, y + 6, 9, 5, "#10b981"], [x + 42, y + 6, 9, 5, "#38bdf8"], [x + 32, y + 12, 14, 4, "#f472b6"]
      ]);
      if (w > 78) addRects(g, [[x + 59, y + 6, 12, 5, "#10b981"], [x + 73, y + 6, 10, 5, accent], [x + 59, y + 12, 18, 4, "#cbd5e1"]]);
    } else if (variant === 1) {
      // Flowchart / architecture diagram
      addRects(g, [
        [x + 7, y + 6, 14, 9, accent], [x + 9, y + 8, 10, 5, "#f8fafc"], [x + 21, y + 10, 8, 2, "#475569"],
        [x + 29, y + 5, 16, 11, "#334155"], [x + 31, y + 7, 12, 7, "#e2e8f0"], [x + 45, y + 10, 8, 2, "#475569"],
        [x + 53, y + 6, 14, 9, "#10b981"], [x + 55, y + 8, 10, 5, "#f8fafc"]
      ]);
      if (w > 82) addRects(g, [[x + 67, y + 10, 7, 2, "#475569"], [x + 74, y + 7, 12, 7, "#f59e0b"]]);
    } else if (variant === 2) {
      // Bar & trend chart
      addRects(g, [
        [x + 8, y + 5, 2, 12, "#475569"], [x + 8, y + 16, w - 18, 2, "#475569"],
        [x + 14, y + 11, 6, 5, "#38bdf8"], [x + 23, y + 8, 6, 8, accent], [x + 32, y + 10, 6, 6, "#f59e0b"],
        [x + 41, y + 6, 6, 10, "#10b981"], [x + 50, y + 9, 6, 7, "#a78bfa"]
      ]);
      if (w > 78) addRects(g, [[x + 62, y + 7, 18, 2, "#64748b"], [x + 62, y + 11, 14, 2, accent]]);
    } else if (variant === 4) {
      // Math / technical equations
      addRects(g, [
        [x + 8, y + 6, 16, 2, "#0f172a"], [x + 8, y + 9, 12, 1, "#475569"], [x + 28, y + 7, 4, 2, accent],
        [x + 35, y + 6, 14, 2, "#0f172a"], [x + 35, y + 9, 14, 1, "#0f172a"], [x + 37, y + 11, 10, 2, "#0f172a"],
        [x + 8, y + 13, 22, 2, "#64748b"]
      ]);
      if (w > 78) addRects(g, [[x + 56, y + 6, 22, 10, "#e2e8f0"], [x + 58, y + 12, 4, 2, accent], [x + 62, y + 10, 4, 2, accent], [x + 66, y + 8, 4, 2, accent], [x + 70, y + 7, 5, 2, "#ef4444"]]);
    } else {
      // Half-erased board with checklist & smudge
      addRects(g, [
        [x + 6, y + 5, 34, 11, "#e2e8f0", 0.85], [x + 10, y + 7, 22, 6, "#cbd5e1", 0.55],
        [x + 46, y + 6, 3, 3, "#10b981"], [x + 51, y + 7, 18, 2, "#334155"],
        [x + 46, y + 11, 3, 3, accent], [x + 51, y + 12, 14, 2, "#64748b"]
      ]);
      if (w > 82) addRects(g, [[x + 73, y + 7, 12, 8, "#fef08a"], [x + 75, y + 9, 8, 2, "#78350f"]]);
    }
    addRects(g, [[x + 12, y + 22, 18, 3, "#334155"], [x + 14, y + 21, 5, 2, "#ef4444"], [x + 21, y + 21, 5, 2, "#2563eb"]]);
  }

  function drawExteriorWindow(g, x, y, len, horiz) {
    if (horiz) {
      addRects(g, [
        [x, y, len, 18, "#5c5349"], [x + 3, y + 3, len - 6, 12, "#7dd3fc"], [x + 5, y + 4, len - 10, 5, "#e0f2fe"],
        [x + Math.round(len / 2) - 1, y + 2, 2, 14, "#5c5349"], [x + 3, y + 15, len - 6, 3, "#d6cfc2"], [x + 4, y + 26, len - 8, 30, "#fef9c3", 0.16]
      ]);
    } else {
      addRects(g, [[x, y, 10, len, "#5c5349"], [x + 2, y + 3, 6, len - 6, "#7dd3fc"], [x + 3, y + 5, 2, len - 10, "#e0f2fe"], [x + 1, y + Math.round(len / 2) - 1, 8, 2, "#5c5349"]]);
    }
  }

  function drawFilingCabinet(g, x, y, seedKey, accent) {
    const variant = propHash(seedKey || (x + "," + y)) % 5;
    if (variant === 3) {
      // Warm oak low credenza / short bookshelf
      addRects(g, [
        [x + 2, y + 26, 24, 4, "#3a3026", 0.25], [x - 1, y + 2, 24, 24, "#6b482e"], [x + 1, y + 4, 20, 9, "#472f1d"],
        [x + 3, y + 5, 4, 8, accent || "#3b82f6"], [x + 8, y + 5, 3, 8, "#f59e0b"], [x + 12, y + 5, 4, 8, "#10b981"], [x + 17, y + 6, 3, 7, "#e2e8f0"],
        [x + 1, y + 15, 20, 9, "#8c5e3c"], [x + 8, y + 19, 6, 2, "#fde68a"]
      ]);
      return;
    }
    const bodyCol = variant === 1 ? "#475569" : (variant === 2 ? "#a8a29e" : (variant === 4 ? "#64748b" : "#7b848f"));
    const faceCol = variant === 1 ? "#64748b" : (variant === 2 ? "#d6d3d1" : (variant === 4 ? "#94a3b8" : "#9aa3ad"));
    const trimCol = variant === 1 ? "#334155" : (variant === 2 ? "#78716c" : "#59616b");
    addRects(g, [
      [x + 2, y + 28, 22, 4, "#3a3026", 0.25], [x, y, 22, 28, bodyCol], [x + 2, y + 2, 18, 10, faceCol],
      [x + 8, y + 6, 6, 2, "#334155"], [x + 2, y + 14, 18, 10, faceCol], [x + 8, y + 18, 6, 2, "#334155"], [x, y + 25, 22, 3, trimCol]
    ]);
    if (variant === 0) {
      // Stacked binders/folders on top
      addRects(g, [[x + 3, y - 3, 14, 3, "#3b82f6"], [x + 5, y - 6, 11, 3, "#f59e0b"], [x + 6, y - 8, 8, 2, "#f8fafc"]]);
    } else if (variant === 1) {
      // Slightly ajar bottom drawer with manila folder tabs
      addRects(g, [[x + 1, y + 16, 20, 11, bodyCol], [x + 3, y + 17, 16, 4, "#fde68a"], [x + 5, y + 16, 5, 2, "#f59e0b"], [x + 12, y + 16, 5, 2, accent || "#38bdf8"], [x + 3, y + 21, 16, 5, faceCol], [x + 8, y + 23, 6, 2, "#1e293b"]]);
    } else if (variant === 2) {
      // Mini desk plant on top
      addRects(g, [[x + 7, y - 4, 8, 5, "#a65438"], [x + 6, y - 9, 10, 5, "#248549"], [x + 8, y - 11, 6, 3, "#34a85a"]]);
    } else if (variant === 4) {
      // Small desk lamp & inbox tray on top
      addRects(g, [[x + 3, y - 4, 9, 4, "#334155"], [x + 4, y - 5, 7, 2, "#f8fafc"], [x + 15, y - 5, 5, 5, "#d97706"], [x + 16, y - 4, 3, 3, "#fef08a"]]);
    }
  }

  function drawRoomLabel(g, x, y, text, color) {
    const label = String(text).toUpperCase();
    const w = Math.round(label.length * 6.1 + 10);
    addRects(g, [[x - 3, y - 10, w, 14, "#18181b", 0.9], [x - 3, y - 10, 2, 14, color || "#e4e4e7"]]);
    const t = svgEl("text", {
      x: x + 2, y: y, fill: "#f8fafc", "font-size": "9.5", "font-weight": "700",
      "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace", "letter-spacing": "0.06em"
    });
    t.textContent = label;
    g.appendChild(t);
    return w;
  }

  function drawMachineBadge(g, x, y, machine, machineLabels) {
    const isPeer = machine === "peer";
    const labels = machineLabels || {};
    const rawLabel = isPeer ? (labels.peer || "PEER") : (labels.local || "LOCAL");
    const text = shortTitle(String(rawLabel).toUpperCase(), 10);
    const accent = isPeer ? "#38bdf8" : "#d4a74a";
    const w = Math.round(text.length * 5.3 + 13);
    addRects(g, [
      [x + 1, y - 10, w - 2, 14, accent, 0.55],
      [x, y - 9, w, 12, accent, 0.55],
      [x + 1, y - 9, w - 2, 12, "#1e293b", 0.94],
      [x + 4, y - 4, 2, 2, accent, 0.95]
    ]);
    const t = svgEl("text", {
      x: x + 9, y: y - 0.5, fill: accent, "font-size": "8", "font-weight": "700",
      "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace", "letter-spacing": "0.06em"
    });
    t.textContent = text;
    g.appendChild(t);
    return w;
  }

  function drawInteriorPartitionH(g, x, y, w, doorX, doorW, glass) {
    const segs = [];
    if (doorX !== null && doorX !== undefined && doorW > 0) {
      const leftW = Math.max(0, Math.round(doorX - doorW / 2 - x));
      const rightStart = Math.round(doorX + doorW / 2);
      const rightW = Math.max(0, x + w - rightStart);
      if (leftW > 0) segs.push({ x: x, w: leftW });
      if (rightW > 0) segs.push({ x: rightStart, w: rightW });
      addRects(g, [[doorX - doorW / 2, y + 14, doorW, 6, "#a67c52", 0.75], [doorX - doorW / 2, y + 2, 4, 18, "#6b482e"], [doorX + doorW / 2 - 4, y + 2, 4, 18, "#6b482e"]]);
    } else {
      segs.push({ x: x, w: w });
    }
    for (let i = 0; i < segs.length; i++) {
      const s = segs[i];
      addRects(g, [[s.x, y, s.w, 5, "#3b352f"], [s.x, y + 5, s.w, 12, "#e4ddd0"], [s.x, y + 17, s.w, 3, "#9e9384"], [s.x, y + 20, s.w, 4, "#3a3026", 0.16]]);
      if (glass && s.w > 28) {
        addRects(g, [[s.x + 8, y + 6, s.w - 16, 10, "#93c5fd", 0.65], [s.x + 8, y + 6, s.w - 16, 2, "#e2e8f0", 0.8], [s.x + 8, y + 10, s.w - 16, 1, "#cbd5e1", 0.75], [s.x + 8, y + 14, s.w - 16, 1, "#64748b", 0.6]]);
      }
    }
  }

  function drawInteriorPartitionV(g, x, y, h, doorY, doorH, glass, extraDoors) {
    const doors = [];
    if (doorY !== null && doorY !== undefined && doorH > 0) doors.push({ y: doorY, h: doorH });
    if (Array.isArray(extraDoors)) for (let i = 0; i < extraDoors.length; i++) if (extraDoors[i] && extraDoors[i].h > 0) doors.push(extraDoors[i]);
    doors.sort(function (a, b) { return a.y - b.y; });
    const segs = [];
    let curY = y;
    for (let i = 0; i < doors.length; i++) {
      const dTop = Math.max(curY, Math.round(doors[i].y - doors[i].h / 2));
      const dBot = Math.min(y + h, Math.round(doors[i].y + doors[i].h / 2));
      if (dTop > curY) segs.push({ y: curY, h: dTop - curY });
      if (dBot > dTop) addRects(g, [[x, dTop, 8, dBot - dTop, "#a67c52", 0.72], [x + 1, dTop, 6, 3, "#6b482e"], [x + 1, dBot - 3, 6, 3, "#6b482e"]]);
      curY = Math.max(curY, dBot);
    }
    if (curY < y + h) segs.push({ y: curY, h: y + h - curY });
    for (let i = 0; i < segs.length; i++) {
      const s = segs[i];
      addRects(g, [[x, s.y, 8, s.h, "#3b352f"], [x + 2, s.y + 2, 4, Math.max(0, s.h - 4), glass ? "#93c5fd" : "#cfc6b8", glass ? 0.75 : 1], [x + 8, s.y + 4, 4, s.h, "#3a3026", 0.14]]);
    }
  }

  function drawCubicleHalfWallH(g, x, y, w, doorX, doorW, color) {
    const segs = [];
    if (doorX !== null && doorX !== undefined && doorW > 0) {
      const dLeft = Math.round(doorX - doorW / 2);
      const leftW = Math.max(0, dLeft - x);
      const rightStart = Math.round(doorX + doorW / 2);
      const rightW = Math.max(0, x + w - rightStart);
      if (leftW > 0) segs.push({ x: x, w: leftW });
      if (rightW > 0) segs.push({ x: rightStart, w: rightW });
      // Clean doorway threshold strip + timber jamb posts so opening clearly reads as a doorway
      addRects(g, [
        [dLeft, y + 6, doorW, 4, "#a67c52", 0.72],
        [dLeft, y + 9, doorW, 1, "#785432", 0.8],
        [dLeft - 2, y, 4, 10, "#5c4033"],
        [rightStart - 2, y, 4, 10, "#5c4033"]
      ]);
    } else {
      segs.push({ x: x, w: w });
    }
    for (let i = 0; i < segs.length; i++) {
      const s = segs[i];
      addRects(g, [[s.x, y, s.w, 10, "#8d857b"], [s.x, y, s.w, 3, color || "#64748b"], [s.x, y + 10, s.w, 3, "#3a3026", 0.16]]);
    }
  }

  function drawReceptionArea(g, box) {
    addRects(g, [
      [box.x, box.y + 24, box.w, box.h - 24, "url(#off-wood-floor)"], [box.x - 4, box.y + 52, 8, 44, "#6b482e"],
      [box.x + 8, box.y + 56, 26, 36, "#475569"], [box.x + 11, box.y + 59, 20, 30, "#64748b"]
    ]);
    drawFramedArt(g, box.x + 18, box.y + 5, 34, 16, "#3b82f6");
    drawWallClock(g, box.x + box.w - 26, box.y + 13);
    drawRoomLabel(g, box.x + 14, box.y + 42, "Entrance & Reception", "#5c3d24");
    drawSofa(g, box.x + 56, box.y + 48, 86);
    const rx = Math.round(box.x + 76), ry = Math.round(box.y + 122), rw = Math.min(132, box.w - 96);
    addRects(g, [
      [box.x + 150, box.y + 54, 28, 22, "#7c5330"], [box.x + 153, box.y + 57, 22, 16, "#9a6a40"], [box.x + 157, box.y + 60, 10, 7, "#f8fafc"],
      [rx + 3, ry + 42, rw, 5, "#3a3026", 0.25], [rx, ry, rw, 34, "#9c6b3b"], [rx + 3, ry + 3, rw - 6, 24, "#b88450"],
      [rx, ry + 30, rw, 10, "#734c26"], [rx, ry + 14, 24, 38, "#9c6b3b"], [rx + 3, ry + 17, 18, 28, "#b88450"],
      [rx + Math.round(rw / 2) - 10, ry - 14, 20, 12, "#334155"], [rx + Math.round(rw / 2) - 8, ry - 12, 16, 8, "#475569"],
      [rx + 34, ry + 5, 26, 12, "#1e293b"], [rx + 36, ry + 7, 22, 8, "#38bdf8"], [rx + 68, ry + 9, 12, 8, "#1e293b"],
      [rx + 70, ry + 11, 4, 4, "#ef4444"], [rx + 88, ry + 10, 7, 7, "#f472b6"], [rx + 6, ry + 26, 12, 10, "#f8fafc"]
    ]);
    drawPottedPlant(g, box.x + 26, box.y + box.h - 32);
  }

  function drawServerCloset(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-server-tile)");
    drawRoomLabel(g, box.x + 12, box.y + 34, "IT / Server Closet", "#93c5fd");
    for (let i = 0; i < 3; i++) {
      const rx = box.x + 16 + i * 44, ry = box.y + 44;
      addRects(g, [
        [rx + 2, ry + 54, 34, 4, "#0f172a", 0.55], [rx, ry, 34, 54, "#111827"], [rx + 3, ry + 4, 28, 12, "#1f2937"],
        [rx + 3, ry + 20, 28, 12, "#1f2937"], [rx + 3, ry + 36, 28, 12, "#1f2937"], [rx + 6, ry + 8, 4, 3, "#10b981"],
        [rx + 12, ry + 8, 4, 3, "#38bdf8"], [rx + 6, ry + 24, 4, 3, "#10b981"], [rx + 12, ry + 24, 4, 3, i === 1 ? "#f59e0b" : "#38bdf8"], [rx + 6, ry + 40, 4, 3, "#10b981"]
      ]);
    }
    const wx = box.x + box.w - 78, wy = box.y + 48;
    addRects(g, [[wx, wy, 62, 26, "#475569"], [wx + 3, wy + 3, 56, 20, "#64748b"], [wx + 12, wy + 5, 22, 11, "#0f172a"], [wx + 14, wy + 7, 18, 7, "#10b981", 0.8], [wx + 40, wy + 8, 14, 10, "#1e293b"]]);
    if (box.h > 130) addRects(g, [[box.x + 18, box.y + 110, 48, 18, "#1e293b"], [box.x + 22, box.y + 114, 12, 10, "#f59e0b"], [box.x + 38, box.y + 114, 24, 10, "#334155"]]);
  }

  function drawStorageCloset(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-copy-tile)");
    drawRoomLabel(g, box.x + 12, box.y + 34, "Storage & Supplies", "#5c4033");
    for (let r = 0; r < 2; r++) {
      const sx = box.x + 14, sy = box.y + 44 + r * 44, sw = Math.min(132, box.w - 86);
      if (sy + 26 > box.y + box.h - 14) break;
      addRects(g, [[sx, sy, sw, 26, "#785432"], [sx + 4, sy + 4, 24, 18, "#d4a373"], [sx + 8, sy + 9, 14, 4, "#f8fafc"]]);
      if (sw > 64) addRects(g, [[sx + 34, sy + 4, 26, 18, "#e2e8f0"], [sx + 38, sy + 8, 16, 3, "#94a3b8"]]);
      if (sw > 98) addRects(g, [[sx + 66, sy + 4, 26, 18, "#c89666"], [sx + 96, sy + 4, 24, 18, "#f1f5f9"]]);
    }
    const mx = box.x + box.w - 58, my = box.y + 52;
    addRects(g, [[mx, my, 18, 16, "#eab308"], [mx + 3, my + 3, 12, 10, "#38bdf8", 0.7], [mx + 24, my - 4, 4, 26, "#a67c52"], [mx + 20, my + 18, 12, 8, "#e2e8f0"]]);
    drawFilingCabinet(g, box.x + box.w - 36, box.y + Math.max(76, box.h - 48));
  }

  function drawRestroomHalf(g, x, y, w, h, labelText, accentCol, eggMap) {
    drawRoomLabel(g, x + 12, y + 14, labelText, accentCol);
    const stallW = 54, stallX = x + w - stallW - 10, stallTopBase = y + 18, availH = Math.max(106, h - 22);
    const stallCount = 3, gap = 3, stallH = Math.min(40, Math.max(32, Math.floor((availH - (stallCount - 1) * gap) / stallCount)));
    const totalStallsH = stallCount * stallH + (stallCount - 1) * gap;
    const stallTop = stallTopBase + Math.max(0, Math.floor((availH - totalStallsH) / 2));
    for (let s = 0; s < stallCount; s++) {
      const sy = stallTop + s * (stallH + gap), ty = sy + Math.round((stallH - 14) / 2);
      const egg = eggMap ? eggMap[s] : null;
      const waterCol = egg === "yellow" ? "#fde047" : "#bae6fd";
      addRects(g, [
        [stallX, sy, stallW, 2, "#475569"], [stallX, sy + stallH - 2, stallW, 2, "#475569"], [stallX + stallW - 3, sy, 3, stallH, "#475569"],
        [stallX, sy + 4, 4, Math.max(12, stallH - 8), "#64748b"], [stallX + 4, sy + Math.round(stallH / 2) - 2, 2, 4, "#e2e8f0"],
        [stallX + stallW - 13, ty - 1, 8, 16, "#f1f5f9"], [stallX + stallW - 26, ty + 1, 14, 12, "#ffffff"],
        [stallX + stallW - 24, ty + 3, 8, 8, waterCol], [stallX + stallW - 11, ty + 5, 3, 3, "#cbd5e1"],
        // Pixel toilet paper dispenser mounted on the north stall divider
        [stallX + 14, sy + 2, 7, 4, "#f8fafc"], [stallX + 14, sy + 2, 7, 1, "#94a3b8"], [stallX + 16, sy + 4, 3, 2, "#e2e8f0"]
      ]);
      if (egg === "brown") {
        addRects(g, [[stallX + stallW - 21, ty + 5, 3, 3, "#78350f"], [stallX + stallW - 20, ty + 6, 2, 2, "#92400e"]]);
      }
    }
    const vx = x + 30, vy = y + 18, vw = Math.max(66, stallX - vx - 14);
    addRects(g, [
      [vx, vy, vw, 4, "#93c5fd"], [vx, vy + 4, vw, 20, "#cbd5e1"], [vx + 3, vy + 6, vw - 6, 16, "#f8fafc"],
      [vx + 8, vy + 8, 16, 11, "#e2e8f0"], [vx + 11, vy + 10, 10, 7, "#bae6fd"], [vx + 15, vy + 6, 2, 4, "#64748b"],
      [vx + vw - 14, vy + 28, 12, 6, "#e2e8f0"], [vx + vw - 12, vy + 33, 8, 3, "#ffffff"]
    ]);
    if (vw >= 64) {
      addRects(g, [[vx + vw - 26, vy + 8, 16, 11, "#e2e8f0"], [vx + vw - 23, vy + 10, 10, 7, "#bae6fd"], [vx + vw - 19, vy + 6, 2, 4, "#64748b"], [vx + Math.round(vw / 2) - 2, vy + 8, 4, 6, "#38bdf8"]]);
    }
    if (h >= 72) drawTrashBin(g, vx + 6, y + h - 18, false);
  }

  function drawRestrooms(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-bath-tile)");
    const midY = box.midY || Math.round(box.y + (box.h - 20) / 2);
    // Randomly place 1-2 subtle pixel Easter eggs across the 6 bowls on load
    const eggIdxA = TOILET_EGG_SEED % 6;
    const eggIdxB = ((TOILET_EGG_SEED >> 3) % 2 === 0) ? ((eggIdxA + 2 + ((TOILET_EGG_SEED >> 5) % 3)) % 6) : -1;
    const menEggs = {}, womenEggs = {};
    const assignEgg = function (idx, kind) {
      if (idx < 0) return;
      if (idx < 3) menEggs[idx] = kind;
      else womenEggs[idx - 3] = kind;
    };
    assignEgg(eggIdxA, (TOILET_EGG_SEED & 1) === 0 ? "yellow" : "brown");
    assignEgg(eggIdxB, (TOILET_EGG_SEED & 1) === 0 ? "brown" : "yellow");
    drawRestroomHalf(g, box.x, box.y, box.w, midY - box.y, "Men's Restroom", "#0284c7", menEggs);
    addRects(g, [[box.x, midY, box.w, 4, "#3b352f"], [box.x, midY + 4, box.w, 8, "#e4ddd0"], [box.x, midY + 12, box.w, 2, "#9e9384"]]);
    drawRestroomHalf(g, box.x, midY + 14, box.w, (box.y + box.h - 20) - (midY + 14), "Women's Restroom", "#db2777", womenEggs);
  }

  function drawAnnexLounge(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-wood-floor)");
    drawRug(g, box.x + 14, box.y + 38, box.w - 28, Math.max(48, box.h - 54), "#3b526b", "#93c5fd");
    drawRoomLabel(g, box.x + 14, box.y + 32, "Annex Lounge", "#5c3d24");
    drawSofa(g, box.x + 22, box.y + 46, Math.min(96, box.w - 110));
    const tx = box.x + 36, ty = box.y + 88;
    if (ty + 22 < box.y + box.h - 14) {
      addRects(g, [[tx, ty, 58, 22, "#785432"], [tx + 3, ty + 3, 52, 16, "#9c6b3b"], [tx + 12, ty + 7, 7, 7, "#f8fafc"], [tx + 34, ty + 6, 12, 9, "#fef08a"]]);
    }
    drawBookshelf(g, box.x + box.w - 78, box.y + 44, 62);
    if (box.h > 132) {
      const gx = box.x + box.w - 86, gy = box.y + 84;
      addRects(g, [[gx, gy, 68, 36, "#1e293b"], [gx + 4, gy + 4, 60, 28, "#15803d"], [gx + 33, gy + 4, 2, 28, "#f8fafc", 0.7], [gx + 16, gy + 8, 4, 20, "#ef4444"], [gx + 48, gy + 8, 4, 20, "#3b82f6"]]);
    }
  }

  function drawVacantDeskIsland(g, x, y, w, h) {
    addRects(g, [[x + 6, y + 6, w - 12, 8, "#8d857b"], [x + 6, y + 14, w - 12, 3, "#3a3026", 0.14]]);
    const cols = Math.max(2, Math.min(4, Math.floor((w - 28) / 106))), rows = h >= 196 ? 2 : 1, stepX = (w - 36) / cols;
    for (let r = 0; r < rows; r++) {
      const dy = y + 48 + r * 86;
      for (let c = 0; c < cols; c++) drawDeskProp(g, Math.round(x + 18 + stepX * (c + 0.5)), dy, r > 0, false, "#64748b", null, null, false);
    }
    drawFilingCabinet(g, x + 8, y + 24);
    drawTrashBin(g, x + w - 20, y + 26, false);
  }

  function drawDeskProp(g, cx, cy, isSub, isActive, accent, nodeId, onMonitor, isStanding) {
    const m = getDeskMetrics(isSub), rect = getDeskRect(cx, cy, isSub), chair = getChairRect(cx, cy, isSub);
    const dw = rect.w, dh = rect.h, x = rect.x, y = rect.y;
    if (isStanding) {
      addRects(g, [
        [x + 4, y + dh, dw - 8, 7, "#3a3026", 0.28], [x + 5, y + dh - 6, 5, 11, "#1e293b"], [x + dw - 10, y + dh - 6, 5, 11, "#1e293b"],
        [x + 10, y + dh - 3, dw - 20, 3, "#334155"], [x, y - 3, dw, dh - 6, isSub ? "#9c7148" : "#ad7e4c"],
        [x + 2, y - 1, dw - 4, dh - 10, isSub ? "#b98e62" : "#c79a68"], [x, y + dh - 9, dw, 6, "#334155"], [x + 2, y + dh - 7, dw - 4, 2, "#64748b"]
      ]);
    } else {
      addRects(g, [
        [x + 2, y + dh, dw, 5, "#3a3026", 0.25], [x, y, dw, dh - 8, isSub ? "#a67c52" : "#b58654"],
        [x + 2, y + 2, dw - 4, dh - 12, isSub ? "#bc9165" : "#c99a68"], [x, y + dh - 8, dw, 8, "#785432"],
        [x + dw - 18, y + dh - 7, 14, 7, "#5e4024"], [x + dw - 14, y + dh - 4, 6, 1, "#cbd5e1"]
      ]);
    }
    const monOffY = isStanding ? -3 : 0, mw = m.monitorW, mx = Math.round(cx - mw / 2);
    addPx(g, mx, y + 2 + monOffY, mw, 13, "#1e293b");
    const screenRect = svgEl("rect", { x: mx + 2, y: y + 4 + monOffY, width: mw - 4, height: 8, fill: isActive ? accent : "#334155", class: isActive ? "office-monitor-active" : "" });
    const line1 = svgEl("rect", { x: mx + 4, y: y + 6 + monOffY, width: Math.max(4, mw - 12), height: 2, fill: "#ffffff", opacity: isActive ? "0.85" : "0" });
    const line2 = svgEl("rect", { x: mx + 4, y: y + 9 + monOffY, width: Math.max(3, mw - 16), height: 1, fill: "#ffffff", opacity: isActive ? "0.6" : "0" });
    g.appendChild(screenRect); g.appendChild(line1); g.appendChild(line2);
    if (nodeId && typeof onMonitor === "function") onMonitor(nodeId, { screen: screenRect, line1: line1, line2: line2, accent: accent });
    addRects(g, [[cx - 3, y + 15 + monOffY, 6, 2, "#475569"], [cx - 10, y + 18 + monOffY, 18, 5, "#334155"], [cx - 8, y + 19 + monOffY, 14, 2, "#94a3b8"], [cx + 11, y + 19 + monOffY, 4, 4, "#475569"]]);
    if (!isSub) {
      addRects(g, [[x + 5, y + 5 + monOffY, 11, 9, "#f8fafc"], [x + 7, y + 7 + monOffY, 7, 1, "#94a3b8"], [x + 7, y + 10 + monOffY, 5, 1, "#94a3b8"], [x + dw - 14, y + 7 + monOffY, 6, 6, "#f8fafc"], [x + dw - 13, y + 8 + monOffY, 4, 3, "#78350f"], [x + 6, y + 16 + monOffY, 7, 7, "#d97706"], [x + 8, y + 18 + monOffY, 3, 3, "#fef08a"]]);
    } else {
      addPx(g, x + 5, y + 7 + monOffY, 8, 6, "#fef3c7");
    }
    if (isStanding) {
      const padW = 28, padH = 22, padX = Math.round(cx - padW / 2), padY = chair.y + 1;
      addRects(g, [
        [padX + 1, padY + padH, padW, 3, "#3a3026", 0.28], [padX, padY, padW, padH, "#1e293b"], [padX + 1, padY + 1, 2, padH - 2, "#475569"],
        [padX + padW - 3, padY + 1, 2, padH - 2, "#475569"], [padX + 4, padY + 3, padW - 8, padH - 5, "#0f172a"], [padX + 8, padY + 1, padW - 16, 2, isActive ? "#10b981" : "#475569"]
      ]);
      for (let ty = padY + 6; ty < padY + padH - 3; ty += 4) addPx(g, padX + 5, ty, padW - 10, 1, "#334155", 0.75);
    } else {
      const chairY = chair.y;
      addRects(g, [[cx - 11, chairY + 14, 22, 4, "#3a3026", 0.24], [cx - 10, chairY, 20, 12, "#334155"], [cx - 8, chairY + 2, 16, 8, "#475569"], [cx - 11, chairY + 10, 22, 5, "#1e293b"], [cx - 9, chairY + 11, 18, 2, "#64748b"]]);
    }
  }

  function drawExecDeskProp(g, cx, cy, accent, isActive) {
    const dw = 136, dh = 46, x = Math.round(cx - dw / 2), y = Math.round(cy + 4);
    const active = Boolean(isActive);
    addRects(g, [
      [cx - 16, cy - 20, 32, 22, "#1e293b"], [cx - 13, cy - 17, 26, 15, "#334155"], [cx - 13, cy - 18, 26, 3, accent, 0.85],
      [x + 3, y + dh, dw, 6, "#3a3026", 0.3], [x, y, dw, dh - 10, "#5c2c1d"], [x + 3, y + 3, dw - 6, dh - 16, "#733825"],
      [x, y + dh - 10, dw, 10, "#3d1c12"], [x + 8, y + dh - 7, dw - 16, 2, accent, 0.85],
      [x + 16, y + 14, 34, 14, "#0f172a"], [x + 18, y + 16, 30, 10, "#1e293b"], [x + 28, y + 20, 10, 2, "#475569"],
      [x + dw - 50, y + 14, 34, 14, "#0f172a"], [x + dw - 48, y + 16, 30, 10, "#1e293b"], [x + dw - 38, y + 20, 10, 2, "#475569"],
      [cx - 14, y + 4, 28, 7, "#1e293b"], [cx - 12, y + 5, 24, 2, "#94a3b8"], [cx + 18, y + 5, 5, 6, "#334155"],
      [x + 5, y + 6, 8, 12, "#0f172a"], [x + 7, y + 8, 4, 2, active ? "#22c55e" : "#64748b"],
      [x + 6, y + 21, 8, 8, "#d97706"], [x + 8, y + 23, 4, 4, "#fef08a"],
      [x + dw - 16, y + 22, 7, 7, "#f8fafc"], [x + dw - 14, y + 24, 3, 3, "#78350f"],
      [cx - 44, y + dh + 16, 24, 15, "#3b526b"], [cx - 41, y + dh + 18, 18, 10, "#4e6a87"], [cx + 20, y + dh + 16, 24, 15, "#3b526b"], [cx + 23, y + dh + 18, 18, 10, "#4e6a87"]
    ]);
    const glowClass = active ? "office-monitor-active" : "";
    g.appendChild(svgEl("rect", { x: x + 18, y: y + 13, width: 30, height: 3, fill: active ? accent : "#475569", opacity: active ? "0.95" : "0.55", class: glowClass }));
    g.appendChild(svgEl("rect", { x: x + dw - 48, y: y + 13, width: 30, height: 3, fill: active ? accent : "#475569", opacity: active ? "0.95" : "0.55", class: glowClass }));
    if (active) {
      g.appendChild(svgEl("rect", { x: x + 16, y: y + 7, width: 34, height: 6, fill: accent, opacity: "0.16", class: glowClass }));
      g.appendChild(svgEl("rect", { x: x + dw - 50, y: y + 7, width: 34, height: 6, fill: accent, opacity: "0.16", class: glowClass }));
    }
  }

  function drawPrinterStation(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-copy-tile)");
    drawRoomLabel(g, box.x + 14, box.y + 38, "Copier & Filing", "#475569");
    const pm = getPrinterMetrics(box), px = pm.copier.x, py = pm.copier.y, sx = pm.shelf.x, sy = pm.shelf.y;
    addRects(g, [
      [px + 3, py + 44, 58, 6, "#3a3026", 0.25], [px, py + 8, 58, 36, "#64748b"], [px + 3, py + 11, 52, 18, "#cbd5e1"],
      [px + 3, py + 31, 52, 10, "#475569"], [px + 6, py + 2, 46, 8, "#e2e8f0"], [px + 14, py - 4, 26, 7, "#ffffff"], [px + 12, py + 24, 24, 6, "#ffffff"],
      [px + 70, py + 18, 22, 26, "#334155"], [px + 73, py + 21, 16, 4, "#0f172a"], [px + 75, py + 16, 12, 6, "#f8fafc"],
      [sx, sy, 96, 22, "#785432"], [sx + 4, sy + 4, 24, 14, "#ffffff"], [sx + 34, sy + 4, 24, 14, "#f1f5f9"], [sx + 64, sy + 4, 24, 14, "#e2e8f0"]
    ]);
    g.appendChild(svgEl("rect", { x: px + 45, y: py + 14, width: 5, height: 5, fill: "#10b981", class: "office-printer-led" }));
    drawFilingCabinet(g, pm.filing.x, pm.filing.y);
    drawTrashBin(g, box.x + box.w - 28, box.y + 136, true);
  }

  function drawCoffeeNook(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-kitchen-tile)");
    drawRoomLabel(g, box.x + 100, box.y + 38, "Kitchen & Break Room", "#78350f");
    const cm = getCoffeeMetrics(box), cx = cm.counter.x, cy = cm.counter.y, cw = cm.counter.w;
    const fx = box.x + box.w - 44, t1x = cm.table1.x, t1y = cm.table1.y, t2y = cm.table2.y;
    addRects(g, [
      [cx, cy, cw, 30, "#8c6239"], [cx + 3, cy + 3, cw - 6, 19, "#e2e8f0"], [cx, cy + 23, cw, 7, "#634324"],
      [cx + 6, cy + 5, 22, 14, "#334155"], [cx + 9, cy + 8, 16, 7, "#94a3b8"], [cx + 21, cy + 8, 4, 4, "#ef4444"],
      [cx + 32, cy + 8, 7, 7, "#ffffff"], [cx + 34, cy + 10, 3, 3, "#78350f"],
      [fx, cy - 2, 30, 34, "#cbd5e1"], [fx + 2, cy, 26, 14, "#e2e8f0"], [fx + 2, cy + 16, 26, 14, "#dbe2ea"], [fx + 4, cy + 4, 2, 8, "#64748b"], [fx + 4, cy + 19, 2, 8, "#64748b"],
      [box.x + box.w - 42, box.y + 92, 26, 44, "#1e3a8a"], [box.x + box.w - 39, box.y + 96, 16, 24, "#bae6fd"],
      [box.x + box.w - 37, box.y + 99, 4, 4, "#ef4444"], [box.x + box.w - 31, box.y + 99, 4, 4, "#f59e0b"],
      [box.x + box.w - 37, box.y + 106, 4, 4, "#22c55e"], [box.x + box.w - 31, box.y + 106, 4, 4, "#a855f7"], [box.x + box.w - 39, box.y + 124, 16, 8, "#0f172a"],
      [t1x - 22, t1y - 12, 44, 26, "#a67c52"], [t1x - 18, t1y - 8, 36, 18, "#c49a6c"], [t1x - 36, t1y - 5, 12, 12, "#475569"], [t1x + 24, t1y - 5, 12, 12, "#475569"], [t1x - 6, t1y + 18, 12, 12, "#475569"],
      [t1x - 20, t2y - 10, 40, 22, "#a67c52"], [t1x - 16, t2y - 7, 32, 16, "#c49a6c"], [t1x - 34, t2y - 4, 12, 12, "#475569"], [t1x + 22, t2y - 4, 12, 12, "#475569"]
    ]);
    if (cw > 76) addRects(g, [[cx + cw - 46, cy + 5, 18, 13, "#94a3b8"], [cx + cw - 43, cy + 7, 12, 9, "#334155"], [cx + cw - 24, cy + 5, 20, 13, "#f8fafc"], [cx + cw - 21, cy + 8, 12, 7, "#1e293b"]]);
    drawWaterCooler(g, cm.cooler.x, cm.cooler.y);
    drawTrashBin(g, box.x + 16, box.y + 188, false);
    drawTrashBin(g, box.x + 30, box.y + 188, true);
  }

  function drawConferenceRoom(g, box, liveStats, onLiveWb) {
    addPx(g, box.x, box.y + 24, box.w, box.h - 24, "url(#off-conf-carpet)");
    drawRoomLabel(g, box.x + 16, box.y + 42, "Conference Room", "#1e3a5f");
    drawWhiteboard(g, Math.round(box.x + box.w / 2 - 68), box.y + 4, 136, "#2563eb", liveStats, onLiveWb);
    const cm = getConferenceMetrics(box), tw = cm.tw, th = cm.th, tx = cm.tx, ty = cm.ty;
    for (let i = 0; i < cm.chairs.length; i++) {
      const c = cm.chairs[i];
      addRects(g, [[c.x, c.northY, 16, 12, "#334155"], [c.x + 2, c.northY + 2, 12, 8, "#475569"], [c.x, c.southY, 16, 12, "#334155"], [c.x + 2, c.southY + 2, 12, 8, "#475569"]]);
    }
    addRects(g, [
      [tx - 16, ty + 18, 12, 16, "#334155"], [tx + tw + 4, ty + 18, 12, 16, "#334155"],
      [tx + 2, ty + th, tw, 6, "#3a3026", 0.25], [tx, ty, tw, th - 8, "#6e472b"], [tx + 4, ty + 4, tw - 8, th - 16, "#875a38"], [tx, ty + th - 8, tw, 8, "#4d301c"],
      [tx + Math.round(tw / 2) - 10, ty + 15, 20, 10, "#1e293b"], [tx + Math.round(tw / 2) - 3, ty + 18, 6, 4, "#38bdf8"],
      [tx + 24, ty + 10, 12, 9, "#f8fafc"], [tx + tw - 38, ty + 22, 12, 9, "#f8fafc"],
      [box.x + box.w - 30, box.y + 66, 16, 68, "#6e472b"], [box.x + box.w - 27, box.y + 78, 10, 10, "#bae6fd"], [box.x + box.w - 27, box.y + 98, 10, 14, "#f8fafc"]
    ]);
  }

  function renderFloorplanSvg(svg, layout, liveStats, hooks) {
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    svg.setAttribute("width", String(layout.worldW));
    svg.setAttribute("height", String(layout.worldH));
    svg.setAttribute("viewBox", "0 0 " + layout.worldW + " " + layout.worldH);
    drawSvgDefs(svg);

    const W = layout.worldW, H = layout.worldH, m = layout.margin;
    drawExteriorGrounds(svg, layout);
    addRects(svg, [
      [m - 10, m - 10, W - (m - 10) * 2, H - (m - 10) * 2, "#1c1917"], [m - 6, m - 6, W - (m - 6) * 2, H - (m - 6) * 2, "#3b352f"],
      [m, m, W - m * 2, H - m * 2, "url(#off-bullpen-carpet)"], [m, m, W - m * 2, 24, "#e8e1d5"],
      [m, m + 21, W - m * 2, 3, "#a69b8d"], [m, m + 24, W - m * 2, 5, "#3a3026", 0.14],
      [m + 16, layout.mainCorridorY - 10, W - (m + 16) * 2, 20, "#c2b9a8", 0.55],
      [m + 16, layout.mainCorridorY - 10, W - (m + 16) * 2, 2, "#b3a996"], [m + 16, layout.mainCorridorY + 8, W - (m + 16) * 2, 2, "#b3a996"]
    ]);

    drawExteriorWindow(svg, layout.receptionBox.x + 88, m + 2, 86, true);
    drawExteriorWindow(svg, layout.execSuite.x + 96, m + 2, 92, true);
    drawExteriorWindow(svg, layout.confBox.x + 22, m + 2, 72, true);
    drawExteriorWindow(svg, layout.confBox.x + layout.confBox.w - 94, m + 2, 72, true);
    for (let wy = m + 128; wy < H - m - 120; wy += 196) {
      drawExteriorWindow(svg, m - 6, wy, 78, false);
      drawExteriorWindow(svg, W - m - 4, wy, 78, false);
    }

    drawReceptionArea(svg, layout.receptionBox);
    const ex = layout.execSuite;
    addPx(svg, ex.x, ex.y + 24, ex.w, ex.h - 24, "url(#off-wood-floor)");
    addPx(svg, ex.x, ex.y + 24, ex.w, 3, "#d4a74a", 0.75);
    drawRug(svg, ex.x + 28, ex.y + 52, ex.w - 56, ex.h - 78, "#8b2626", "#d4a74a");
    drawBookshelf(svg, ex.x + 14, ex.y + 30, 56);
    drawFramedArt(svg, ex.x + ex.w - 82, ex.y + 5, 30, 15, "#f59e0b");
    drawFilingCabinet(svg, ex.x + ex.w - 36, ex.y + 34, "exec-cabinet", "#d4a74a");
    drawRoomLabel(svg, ex.x + 78, ex.y + 42, ex.specs.length > 1 ? "Dual Manager's Office" : "Manager's Office", "#5c2c1d");
    drawPottedPlant(svg, ex.x + ex.w - 24, ex.y + ex.h - 28);
    for (let i = 0; i < ex.specs.length; i++) drawExecDeskProp(svg, ex.specs[i].cx, ex.specs[i].cy, ex.specs[i].accent, Boolean(ex.specs[i].node && ex.specs[i].node.status === "running"));

    drawConferenceRoom(svg, layout.confBox, liveStats, hooks && hooks.onLiveWb);
    drawPrinterStation(svg, layout.printerBox);
    drawServerCloset(svg, layout.serverBox);
    drawStorageCloset(svg, layout.storageBox);
    drawCoffeeNook(svg, layout.coffeeBox);
    drawRestrooms(svg, layout.bathBox);
    drawAnnexLounge(svg, layout.loungeBox);

    // Subtle gold connecting lines between the coordinator executive desk and subagent workers
    if (Array.isArray(layout.execLinks)) {
      for (let i = 0; i < layout.execLinks.length; i++) {
        const lk = layout.execLinks[i];
        svg.appendChild(svgEl("line", {
          x1: lk.x1, y1: lk.y1, x2: lk.x2, y2: lk.y2,
          stroke: "#d4a74a",
          "stroke-width": lk.active ? "1.8" : "1.3",
          "stroke-dasharray": "4 4",
          "stroke-opacity": lk.active ? "0.72" : "0.38"
        }));
      }
    }

    const onMonitor = hooks && hooks.onMonitor;
    for (let i = 0; i < layout.zones.length; i++) {
      const z = layout.zones[i];
      if (z.isCoordinatorZone) {
        addPx(svg, z.x + 4, z.y + 28, z.w - 8, z.h - 32, "#dfd0a8", 0.56);
        addPx(svg, z.x + 4, z.y + 28, z.w - 8, 2, "#d4a74a", 0.85);
        addPx(svg, z.x + 4, z.y + z.h - 6, z.w - 8, 2, "#c99a3e", 0.7);
      } else {
        addPx(svg, z.x + 4, z.y + 28, z.w - 8, z.h - 32, "#c8bfb0", 0.34);
        addPx(svg, z.x + 4, z.y + 28, z.w - 8, z.h - 32, z.color, 0.055);
        addPx(svg, z.x + 4, z.y + 28, z.w - 8, 2, z.color, 0.38);
        addPx(svg, z.x + 4, z.y + z.h - 6, z.w - 8, 2, z.color, 0.28);
      }
      const labelX = Math.round(z.doorX + (z.doorW || 32) / 2) + 10;
      const maxRight = Math.min(z.whiteboardRect.x - 6, z.x + z.w - 54);
      const badgeReserve = layout.showMachineBadges ? 56 : 0;
      const availLabelW = maxRight - (labelX - 3) - badgeReserve;
      const maxTitleChars = Math.max(8, Math.min(24, Math.floor((availLabelW - 10) / 6.1)));
      const labelW = drawRoomLabel(svg, labelX, z.y + 16, shortTitle(z.title, maxTitleChars), z.color);
      if (layout.showMachineBadges) {
        const badgeX = (labelX - 3) + labelW + 6;
        if (badgeX + 50 <= maxRight) drawMachineBadge(svg, badgeX, z.y + 16, z.machine, layout.machineLabels);
      }
      drawWhiteboard(svg, z.whiteboardRect.x, z.whiteboardRect.y - 8, z.whiteboardRect.w, z.color, null, null, z.key + ":wb");
      drawFilingCabinet(svg, z.x + z.w - 48, z.y + 42, z.key + ":cab", z.color);
      drawTrashBin(svg, z.x + z.w - 22, z.y + 46, false);
      for (let li = 0; li < z.links.length; li++) {
        const lk = z.links[li];
        svg.appendChild(svgEl("line", { x1: lk.x1, y1: lk.y1, x2: lk.x2, y2: lk.y2, stroke: z.color, "stroke-width": "1.5", "stroke-dasharray": "3 4", "stroke-opacity": "0.45" }));
      }
      for (let di = 0; di < z.desks.length; di++) {
        const d = z.desks[di];
        drawDeskProp(svg, d.x, d.y, d.isSub, d.node.status === "running", z.color, d.node.id, onMonitor, d.isStanding);
      }
    }

    for (let i = 0; i < layout.partitions.length; i++) {
      const p = layout.partitions[i];
      if (p.kind === "cubicle") drawCubicleHalfWallH(svg, p.x, p.y, p.w, p.doorX, p.doorW, p.color);
      else if (p.axis === "h") drawInteriorPartitionH(svg, p.x, p.y, p.w, p.doorX, p.doorW, p.glass);
      else {
        const d0 = p.doors && p.doors.length > 0 ? p.doors[0] : null;
        const extra = p.doors && p.doors.length > 1 ? p.doors.slice(1) : null;
        drawInteriorPartitionV(svg, p.x, p.y, p.h, d0 ? d0.y : null, d0 ? d0.h : 0, p.glass, extra);
      }
    }

    const bp = layout.bullpenBox;
    if (bp && bp.w >= 260) {
      let fillY = Math.max(bp.y, bp.usedBottomY);
      while (fillY <= H - m - 110) {
        const islandH = Math.min(204, H - m - fillY - 14);
        if (islandH < 104) break;
        const halfW = Math.floor((bp.w - 28) / 2);
        if (halfW >= 240) {
          drawVacantDeskIsland(svg, bp.x, fillY, halfW, islandH);
          drawVacantDeskIsland(svg, bp.x + halfW + 28, fillY, bp.w - halfW - 28, islandH);
        } else {
          drawVacantDeskIsland(svg, bp.x, fillY, bp.w, islandH);
        }
        fillY += islandH + 24;
      }
    }
  }

  root.OfficeProps = {
    SVG_NS: SVG_NS, DESK_METRICS: DESK_METRICS, getDeskMetrics: getDeskMetrics, getDeskRect: getDeskRect,
    getChairRect: getChairRect, seatPointForDesk: seatPointForDesk, getConferenceMetrics: getConferenceMetrics,
    getPrinterMetrics: getPrinterMetrics, getCoffeeMetrics: getCoffeeMetrics, svgEl: svgEl, addPx: addPx,
    drawSvgDefs: drawSvgDefs, drawExteriorGrounds: drawExteriorGrounds, drawPottedPlant: drawPottedPlant,
    drawWaterCooler: drawWaterCooler, drawRug: drawRug, drawBookshelf: drawBookshelf, drawFramedArt: drawFramedArt,
    drawWallClock: drawWallClock, drawTrashBin: drawTrashBin, drawSofa: drawSofa, drawWhiteboard: drawWhiteboard,
    drawExteriorWindow: drawExteriorWindow, drawFilingCabinet: drawFilingCabinet, drawRoomLabel: drawRoomLabel,
    drawMachineBadge: drawMachineBadge,
    drawInteriorPartitionH: drawInteriorPartitionH, drawInteriorPartitionV: drawInteriorPartitionV,
    drawCubicleHalfWallH: drawCubicleHalfWallH, drawReceptionArea: drawReceptionArea, drawServerCloset: drawServerCloset,
    drawStorageCloset: drawStorageCloset, drawRestrooms: drawRestrooms, drawAnnexLounge: drawAnnexLounge,
    drawVacantDeskIsland: drawVacantDeskIsland, drawDeskProp: drawDeskProp, drawExecDeskProp: drawExecDeskProp,
    drawPrinterStation: drawPrinterStation, drawCoffeeNook: drawCoffeeNook, drawConferenceRoom: drawConferenceRoom,
    renderFloorplanSvg: renderFloorplanSvg
  };
})(typeof window !== "undefined" ? window : globalThis);
