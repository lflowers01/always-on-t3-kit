(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const key in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, key)) {
          node.setAttribute(key, String(attrs[key]));
        }
      }
    }
    return node;
  }

  function addPx(parent, x, y, w, h, fill, opacity) {
    const attrs = { x, y, width: w, height: h, fill };
    if (opacity !== undefined) attrs.opacity = opacity;
    parent.appendChild(svgEl("rect", attrs));
  }

  function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
  }

  function hashString(str) {
    let h = 2166136261 >>> 0;
    const s = String(str || "agent");
    for (let i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619) >>> 0;
    }
    return h >>> 0;
  }

  function mulberry32(seed) {
    let a = seed >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function pick(rng, arr) {
    return arr[Math.floor(rng() * arr.length) % arr.length];
  }

  function shortTitle(text, maxLen) {
    const s = String(text || "Untitled").trim();
    if (s.length <= maxLen) return s;
    return s.slice(0, maxLen - 1) + "\u2026";
  }

  function normalizeMachineKey(machine) {
    const m = String(machine || "").toLowerCase();
    if (m === "peer" || m.indexOf("peer") !== -1 || m.indexOf("remote") !== -1) return "peer";
    return "local";
  }

  // Palettes for crisp blocky pixel-art characters
  const SKIN_TONES = [
    { base: "#ffd8a8", shade: "#e6b37e", blush: "#f4a58a" },
    { base: "#fcc199", shade: "#de9b70", blush: "#e98e78" },
    { base: "#f1c27d", shade: "#d19c56", blush: "#dc8f68" },
    { base: "#e0ac69", shade: "#be8947", blush: "#c97b59" },
    { base: "#c68642", shade: "#a0662b", blush: "#b26846" },
    { base: "#8d5524", shade: "#6c3e16", blush: "#7f4325" },
    { base: "#6b3e26", shade: "#4e2a18", blush: "#633423" },
    { base: "#ffe3c2", shade: "#e5bf96", blush: "#f5b29e" }
  ];

  const HAIR_COLORS = [
    { base: "#ec5707", shade: "#9c290c" },
    { base: "#e67839", shade: "#a64617" },
    { base: "#1f2937", shade: "#111827" },
    { base: "#3b2820", shade: "#241611" },
    { base: "#6b4423", shade: "#472b14" },
    { base: "#d97706", shade: "#92400e" },
    { base: "#eab308", shade: "#a16207" },
    { base: "#dc2626", shade: "#991b1b" },
    { base: "#6366f1", shade: "#3730a3" },
    { base: "#0d9488", shade: "#115e59" },
    { base: "#a855f7", shade: "#6b21a8" },
    { base: "#cbd5e1", shade: "#64748b" }
  ];

  const OUTFIT_COLORS = [
    { base: "#2563eb", shade: "#1d4ed8", trim: "#93c5fd" },
    { base: "#0ea5e9", shade: "#0369a1", trim: "#bae6fd" },
    { base: "#10b981", shade: "#047857", trim: "#a7f3d0" },
    { base: "#f97316", shade: "#c2410c", trim: "#fed7aa" },
    { base: "#8b5cf6", shade: "#6d28d9", trim: "#ddd6fe" },
    { base: "#ec4899", shade: "#be185d", trim: "#fbcfe8" },
    { base: "#ef4444", shade: "#b91c1c", trim: "#fecaca" },
    { base: "#14b8a6", shade: "#0f766e", trim: "#99f6e4" },
    { base: "#eab308", shade: "#a16207", trim: "#fef08a" },
    { base: "#475569", shade: "#334155", trim: "#cbd5e1" },
    { base: "#3b82f6", shade: "#1e40af", trim: "#bfdbfe" }
  ];

  const PANTS_COLORS = ["#1e293b", "#273449", "#1f2937", "#334155", "#312e81", "#3f3f46"];
  const HAIR_STYLES = ["short", "spiky", "parted", "bob", "curly", "bun", "long", "bald"];
  const OUTFIT_STYLES = ["hoodie", "blazer", "tee", "sweater", "vest", "collared"];
  const ACCESSORIES = ["none", "glasses", "headphones", "beanie", "cap", "visor", "tie", "headset", "scarf"];

  function buildAppearance(node) {
    const seed = hashString(node.id || node.raw_id || node.title || "agent");
    const rng = mulberry32(seed);
    return {
      skin: pick(rng, SKIN_TONES),
      hairColor: pick(rng, HAIR_COLORS),
      hairStyle: pick(rng, HAIR_STYLES),
      outfitColor: pick(rng, OUTFIT_COLORS),
      outfitStyle: pick(rng, OUTFIT_STYLES),
      pants: pick(rng, PANTS_COLORS),
      accessory: pick(rng, ACCESSORIES),
      eyeColor: rng() > 0.8 ? "#1e3a8a" : "#0f172a",
      accent: node.project_color || "#60a5fa"
    };
  }

  function createAgentSprite(node, accentColor) {
    const app = buildAppearance(node);
    const accent = accentColor || app.accent || "#60a5fa";
    const svg = svgEl("svg", {
      viewBox: "0 0 16 16",
      class: "office-sprite-svg",
      "shape-rendering": "crispEdges",
      "aria-hidden": "true"
    });
    const outline = "#090d14";

    if (app.hairStyle === "long") addPx(svg, 3, 3, 10, 9, app.hairColor.shade);
    else if (app.hairStyle === "bob") addPx(svg, 3, 3, 10, 7, app.hairColor.shade);

    addPx(svg, 4, 2, 8, 7, outline);
    addPx(svg, 5, 3, 6, 5, app.skin.base);
    addPx(svg, 5, 7, 6, 1, app.skin.shade);
    addPx(svg, 4, 5, 1, 2, app.skin.shade);
    addPx(svg, 11, 5, 1, 2, app.skin.shade);
    addPx(svg, 6, 5, 1, 1, app.eyeColor);
    addPx(svg, 9, 5, 1, 1, app.eyeColor);
    addPx(svg, 5, 6, 1, 1, app.skin.blush);
    addPx(svg, 10, 6, 1, 1, app.skin.blush);

    const hc = app.hairColor;
    if (app.hairStyle === "short") {
      addPx(svg, 4, 1, 8, 2, hc.base);
      addPx(svg, 4, 3, 2, 1, hc.shade);
      addPx(svg, 10, 3, 2, 1, hc.shade);
    } else if (app.hairStyle === "spiky") {
      addPx(svg, 4, 2, 8, 2, hc.base);
      addPx(svg, 4, 1, 2, 1, hc.base);
      addPx(svg, 7, 0, 2, 2, hc.base);
      addPx(svg, 10, 1, 2, 1, hc.shade);
    } else if (app.hairStyle === "parted") {
      addPx(svg, 4, 1, 8, 2, hc.base);
      addPx(svg, 4, 3, 4, 1, hc.base);
      addPx(svg, 9, 3, 3, 1, hc.shade);
    } else if (app.hairStyle === "bob") {
      addPx(svg, 4, 1, 8, 2, hc.base);
      addPx(svg, 3, 3, 2, 5, hc.base);
      addPx(svg, 11, 3, 2, 5, hc.base);
    } else if (app.hairStyle === "curly") {
      addPx(svg, 3, 1, 10, 2, hc.base);
      addPx(svg, 4, 0, 8, 1, hc.shade);
      addPx(svg, 3, 3, 2, 2, hc.shade);
      addPx(svg, 11, 3, 2, 2, hc.shade);
    } else if (app.hairStyle === "bun") {
      addPx(svg, 6, 0, 4, 2, hc.shade);
      addPx(svg, 4, 2, 8, 2, hc.base);
    } else if (app.hairStyle === "long") {
      addPx(svg, 4, 1, 8, 2, hc.base);
      addPx(svg, 3, 3, 2, 7, hc.base);
      addPx(svg, 11, 3, 2, 7, hc.base);
    } else if (app.hairStyle === "bald") {
      addPx(svg, 6, 2, 4, 1, app.skin.base);
    }

    const oc = app.outfitColor;
    addPx(svg, 3, 9, 10, 4, outline);
    addPx(svg, 4, 9, 8, 4, oc.base);
    addPx(svg, 4, 12, 8, 1, oc.shade);
    addPx(svg, 3, 11, 1, 2, app.skin.base);
    addPx(svg, 12, 11, 1, 2, app.skin.base);

    if (app.outfitStyle === "hoodie") {
      addPx(svg, 5, 9, 6, 1, oc.shade);
      addPx(svg, 7, 10, 2, 2, oc.trim);
    } else if (app.outfitStyle === "blazer") {
      addPx(svg, 6, 9, 4, 3, "#e2e8f0");
      addPx(svg, 7, 9, 2, 3, accent);
    } else if (app.outfitStyle === "sweater") {
      addPx(svg, 4, 10, 8, 1, oc.trim);
      addPx(svg, 4, 12, 8, 1, oc.shade);
    } else if (app.outfitStyle === "vest") {
      addPx(svg, 4, 9, 2, 4, "#e2e8f0");
      addPx(svg, 10, 9, 2, 4, "#e2e8f0");
      addPx(svg, 6, 9, 4, 4, oc.base);
    } else if (app.outfitStyle === "collared") {
      addPx(svg, 6, 9, 1, 1, "#f8fafc");
      addPx(svg, 9, 9, 1, 1, "#f8fafc");
      addPx(svg, 7, 10, 2, 2, oc.shade);
    }

    // Project-colored lanyard / badge
    addPx(svg, 9, 10, 2, 2, accent);
    addPx(svg, 10, 10, 1, 1, "#ffffff");

    // Legs & shoes
    addPx(svg, 5, 13, 2, 2, app.pants);
    addPx(svg, 9, 13, 2, 2, app.pants);
    addPx(svg, 4, 15, 3, 1, "#0f172a");
    addPx(svg, 9, 15, 3, 1, "#0f172a");

    if (app.accessory === "glasses") {
      addPx(svg, 5, 5, 2, 1, "#93c5fd");
      addPx(svg, 9, 5, 2, 1, "#93c5fd");
      addPx(svg, 7, 5, 2, 1, "#475569");
    } else if (app.accessory === "headphones") {
      addPx(svg, 3, 4, 1, 3, accent);
      addPx(svg, 12, 4, 1, 3, accent);
      addPx(svg, 4, 1, 8, 1, "#334155");
    } else if (app.accessory === "beanie") {
      addPx(svg, 4, 1, 8, 2, accent);
      addPx(svg, 5, 0, 6, 1, accent);
      addPx(svg, 4, 3, 8, 1, "#1e293b");
    } else if (app.accessory === "cap") {
      addPx(svg, 4, 1, 8, 2, accent);
      addPx(svg, 4, 3, 10, 1, "#0f172a");
    } else if (app.accessory === "visor") {
      addPx(svg, 5, 4, 6, 2, accent);
      addPx(svg, 6, 4, 4, 1, "#e0f2fe");
    } else if (app.accessory === "tie") {
      addPx(svg, 7, 9, 2, 3, accent);
    } else if (app.accessory === "headset") {
      addPx(svg, 3, 4, 1, 3, "#cbd5e1");
      addPx(svg, 4, 7, 3, 1, accent);
    } else if (app.accessory === "scarf") {
      addPx(svg, 4, 8, 8, 2, accent);
      addPx(svg, 10, 10, 2, 2, accent);
    }
    return svg;
  }

  // Coordinator executive avatar (/static/favicon.svg)
  function createCoordinatorSprite() {
    const img = el("img", "office-coordinator-img");
    img.src = "/static/favicon.svg";
    img.alt = "";
    img.draggable = false;
    img.setAttribute("aria-hidden", "true");
    return img;
  }

  function createDesktopExecSprite() {
    const svg = svgEl("svg", {
      viewBox: "0 0 18 18",
      class: "office-sprite-svg",
      "shape-rendering": "crispEdges",
      "aria-hidden": "true"
    });
    addPx(svg, 5, 1, 8, 2, "#38bdf8");
    addPx(svg, 4, 3, 10, 2, "#1e293b");
    addPx(svg, 3, 5, 1, 3, "#60a5fa");
    addPx(svg, 14, 5, 1, 3, "#60a5fa");
    addPx(svg, 4, 4, 10, 6, "#0f172a");
    addPx(svg, 5, 5, 8, 4, "#ffd8a8");
    addPx(svg, 6, 6, 2, 1, "#0f172a");
    addPx(svg, 10, 6, 2, 1, "#0f172a");
    addPx(svg, 6, 6, 1, 1, "#38bdf8");
    addPx(svg, 10, 6, 1, 1, "#38bdf8");
    addPx(svg, 3, 10, 12, 5, "#1e293b");
    addPx(svg, 6, 10, 6, 4, "#0f172a");
    addPx(svg, 8, 10, 2, 4, "#60a5fa");
    addPx(svg, 4, 10, 2, 1, "#93c5fd");
    addPx(svg, 12, 10, 2, 1, "#93c5fd");
    addPx(svg, 5, 15, 3, 2, "#334155");
    addPx(svg, 10, 15, 3, 2, "#334155");
    addPx(svg, 5, 17, 3, 1, "#0f172a");
    addPx(svg, 10, 17, 3, 1, "#0f172a");
    return svg;
  }

  // =========================================================================
  // Top-Down 2D Pixel RPG Architectural SVG Prop Drawers
  // =========================================================================

  function drawSvgDefs(svg) {
    const defs = svgEl("defs");

    // Main bullpen warm commercial oatmeal carpet tiles
    const carpetPat = svgEl("pattern", { id: "off-bullpen-carpet", width: 24, height: 24, patternUnits: "userSpaceOnUse" });
    addPx(carpetPat, 0, 0, 24, 24, "#d4ccbe");
    addPx(carpetPat, 0, 0, 24, 1, "#c8bfb0");
    addPx(carpetPat, 0, 0, 1, 24, "#c8bfb0");
    addPx(carpetPat, 4, 5, 2, 2, "#c4bba9");
    addPx(carpetPat, 15, 13, 2, 2, "#ddd6c9");
    addPx(carpetPat, 10, 19, 2, 2, "#c4bba9");
    defs.appendChild(carpetPat);

    // Warm honey-oak hardwood planks (Manager's Office & Reception)
    const woodPat = svgEl("pattern", { id: "off-wood-floor", width: 40, height: 16, patternUnits: "userSpaceOnUse" });
    addPx(woodPat, 0, 0, 40, 16, "#bd9162");
    addPx(woodPat, 0, 0, 40, 7, "#c89c6c");
    addPx(woodPat, 0, 7, 40, 1, "#9c7146");
    addPx(woodPat, 0, 15, 40, 1, "#9c7146");
    addPx(woodPat, 16, 0, 1, 7, "#9c7146");
    addPx(woodPat, 34, 8, 1, 7, "#9c7146");
    addPx(woodPat, 4, 2, 8, 1, "#d4ab7e", 0.45);
    addPx(woodPat, 22, 10, 9, 1, "#d4ab7e", 0.4);
    defs.appendChild(woodPat);

    // Classic checkered ceramic tile (Kitchen & Break Room)
    const kitchenPat = svgEl("pattern", { id: "off-kitchen-tile", width: 24, height: 24, patternUnits: "userSpaceOnUse" });
    addPx(kitchenPat, 0, 0, 24, 24, "#e7e1d6");
    addPx(kitchenPat, 0, 0, 12, 12, "#d8d1c5");
    addPx(kitchenPat, 12, 12, 12, 12, "#d8d1c5");
    addPx(kitchenPat, 0, 11, 24, 1, "#c9c2b5");
    addPx(kitchenPat, 11, 0, 1, 24, "#c9c2b5");
    defs.appendChild(kitchenPat);

    // Cool slate-blue low-pile carpet (Conference Room)
    const confPat = svgEl("pattern", { id: "off-conf-carpet", width: 20, height: 20, patternUnits: "userSpaceOnUse" });
    addPx(confPat, 0, 0, 20, 20, "#bac4cf");
    addPx(confPat, 0, 0, 20, 1, "#aeb9c5");
    addPx(confPat, 4, 6, 2, 2, "#c7d0da");
    addPx(confPat, 13, 14, 2, 2, "#a8b3bf");
    defs.appendChild(confPat);

    // Light linoleum tile (Copier & Supply Alcove)
    const copyPat = svgEl("pattern", { id: "off-copy-tile", width: 24, height: 24, patternUnits: "userSpaceOnUse" });
    addPx(copyPat, 0, 0, 24, 24, "#cfc9be");
    addPx(copyPat, 0, 0, 24, 1, "#bfb9ad");
    addPx(copyPat, 0, 0, 1, 24, "#bfb9ad");
    defs.appendChild(copyPat);

    // Exterior Stardew-style pixel grass lawn
    const grassPat = svgEl("pattern", { id: "off-grass", width: 32, height: 32, patternUnits: "userSpaceOnUse" });
    addPx(grassPat, 0, 0, 32, 32, "#4e8f45");
    addPx(grassPat, 4, 6, 4, 2, "#5ca352");
    addPx(grassPat, 6, 4, 2, 2, "#6bb560");
    addPx(grassPat, 20, 18, 4, 2, "#427d3a");
    addPx(grassPat, 12, 26, 2, 2, "#6bb560");
    addPx(grassPat, 26, 8, 2, 2, "#5ca352");
    defs.appendChild(grassPat);

    // Exterior asphalt parking lot
    const asphaltPat = svgEl("pattern", { id: "off-asphalt", width: 24, height: 24, patternUnits: "userSpaceOnUse" });
    addPx(asphaltPat, 0, 0, 24, 24, "#3a404a");
    addPx(asphaltPat, 5, 7, 2, 2, "#454c57");
    addPx(asphaltPat, 17, 15, 2, 2, "#30363f");
    defs.appendChild(asphaltPat);

    // Cool mosaic bathroom tile (Restrooms)
    const bathPat = svgEl("pattern", { id: "off-bath-tile", width: 16, height: 16, patternUnits: "userSpaceOnUse" });
    addPx(bathPat, 0, 0, 16, 16, "#d4e4ec");
    addPx(bathPat, 0, 0, 8, 8, "#c3d8e3");
    addPx(bathPat, 8, 8, 8, 8, "#c3d8e3");
    addPx(bathPat, 0, 7, 16, 1, "#b1cad7");
    addPx(bathPat, 7, 0, 1, 16, "#b1cad7");
    defs.appendChild(bathPat);

    // Dark anti-static server room floor
    const serverPat = svgEl("pattern", { id: "off-server-tile", width: 20, height: 20, patternUnits: "userSpaceOnUse" });
    addPx(serverPat, 0, 0, 20, 20, "#2a323d");
    addPx(serverPat, 0, 0, 20, 1, "#1f2630");
    addPx(serverPat, 0, 0, 1, 20, "#1f2630");
    addPx(serverPat, 9, 9, 2, 2, "#374151");
    defs.appendChild(serverPat);

    svg.appendChild(defs);
  }

  function drawPixelTree(g, cx, cy) {
    addPx(g, cx - 18, cy + 12, 36, 10, "#22421e", 0.45);
    addPx(g, cx - 5, cy + 4, 10, 14, "#6b4423");
    addPx(g, cx - 3, cy + 6, 4, 10, "#85562e");
    addPx(g, cx - 20, cy - 12, 40, 20, "#225c28");
    addPx(g, cx - 16, cy - 22, 32, 22, "#2e7a34");
    addPx(g, cx - 11, cy - 26, 22, 14, "#3fa147");
    addPx(g, cx - 6, cy - 22, 10, 6, "#6bd173");
  }

  function drawParkedCar(g, x, y, bodyCol, roofCol) {
    addPx(g, x + 2, y + 36, 42, 6, "#1c1f26", 0.5);
    addPx(g, x, y + 4, 46, 32, bodyCol);
    addPx(g, x + 4, y + 2, 38, 36, bodyCol);
    addPx(g, x + 8, y + 6, 30, 28, roofCol);
    addPx(g, x + 11, y + 9, 24, 7, "#bae6fd", 0.85);
    addPx(g, x + 11, y + 25, 24, 5, "#7dd3fc", 0.75);
    addPx(g, x + 4, y + 2, 6, 3, "#fef08a");
    addPx(g, x + 36, y + 2, 6, 3, "#fef08a");
    addPx(g, x + 4, y + 35, 6, 3, "#ef4444");
    addPx(g, x + 36, y + 35, 6, 3, "#ef4444");
  }

  function drawExteriorGrounds(svg, layout) {
    const W = layout.worldW;
    const H = layout.worldH;
    const m = layout.margin;

    // Full lush grass lawn background
    addPx(svg, 0, 0, W, H, "url(#off-grass)");

    // North business park asphalt parking lot + white painted stalls
    const lotH = Math.max(58, m - 28);
    addPx(svg, 0, 0, W, lotH, "url(#off-asphalt)");
    addPx(svg, 0, lotH, W, 6, "#cbd5e1");
    addPx(svg, 0, lotH + 6, W, 4, "#64748b", 0.45);
    for (let sx = 44; sx < W - 40; sx += 76) {
      addPx(svg, sx, 6, 3, lotH - 10, "#e2e8f0", 0.72);
    }
    const cars = [
      { dx: 58, body: "#b91c1c", roof: "#dc2626" },
      { dx: 210, body: "#94a3b8", roof: "#cbd5e1" },
      { dx: 438, body: "#1d4ed8", roof: "#3b82f6" },
      { dx: 742, body: "#e2e8f0", roof: "#f8fafc" },
      { dx: 1046, body: "#0f766e", roof: "#14b8a6" }
    ];
    for (let i = 0; i < cars.length; i++) {
      if (cars[i].dx + 56 < W) drawParkedCar(svg, cars[i].dx, 10, cars[i].body, cars[i].roof);
    }

    // Concrete sidewalk apron wrapping the building
    addPx(svg, m - 24, m - 20, W - (m - 24) * 2, H - (m - 20) * 2, "#c8c2b8");
    addPx(svg, m - 22, m - 18, W - (m - 22) * 2, H - (m - 18) * 2, "#d8d2c7");

    // Front stone walkway & entrance awning leading to NW Reception door
    const entryY = layout.receptionBox.y + 50;
    addPx(svg, 0, entryY - 4, m - 10, 56, "#b8b1a6");
    addPx(svg, 0, entryY, m - 10, 48, "#d6cfc4");
    for (let wx = 12; wx < m - 22; wx += 18) {
      addPx(svg, wx, entryY + 2, 2, 44, "#a69f94");
    }
    addPx(svg, m - 22, entryY - 6, 16, 60, "#334155");
    addPx(svg, m - 20, entryY - 4, 12, 56, "#475569");

    // Trimmed hedges along south and side lawn borders + shade trees at exterior corners
    for (let hx = m + 16; hx < W - m - 24; hx += 48) {
      addPx(svg, hx, H - m + 26, 36, 16, "#1f5c28");
      addPx(svg, hx + 3, H - m + 28, 30, 10, "#2f7d38");
      addPx(svg, hx + 6, H - m + 29, 10, 4, "#4ca355");
    }
    drawPixelTree(svg, 36, H - 42);
    drawPixelTree(svg, W - 38, H - 42);
    drawPixelTree(svg, 36, entryY + 120);
    drawPixelTree(svg, W - 38, m + 140);
    if (H > 680) {
      drawPixelTree(svg, 36, Math.round(H * 0.62));
      drawPixelTree(svg, W - 38, Math.round(H * 0.62));
    }
  }

  function drawServerCloset(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-server-tile)");
    drawRoomLabel(g, box.x + 12, box.y + 34, "IT / Server Closet", "#93c5fd");
    for (let i = 0; i < 3; i++) {
      const rx = box.x + 16 + i * 44;
      const ry = box.y + 44;
      addPx(g, rx + 2, ry + 54, 34, 4, "#0f172a", 0.55);
      addPx(g, rx, ry, 34, 54, "#111827");
      addPx(g, rx + 3, ry + 4, 28, 12, "#1f2937");
      addPx(g, rx + 3, ry + 20, 28, 12, "#1f2937");
      addPx(g, rx + 3, ry + 36, 28, 12, "#1f2937");
      addPx(g, rx + 6, ry + 8, 4, 3, "#10b981");
      addPx(g, rx + 12, ry + 8, 4, 3, "#38bdf8");
      addPx(g, rx + 6, ry + 24, 4, 3, "#10b981");
      addPx(g, rx + 12, ry + 24, 4, 3, i === 1 ? "#f59e0b" : "#38bdf8");
      addPx(g, rx + 6, ry + 40, 4, 3, "#10b981");
    }
    // Diagnostic workbench & UPS battery on right side
    const wx = box.x + box.w - 78;
    const wy = box.y + 48;
    addPx(g, wx, wy, 62, 26, "#475569");
    addPx(g, wx + 3, wy + 3, 56, 20, "#64748b");
    addPx(g, wx + 12, wy + 5, 22, 11, "#0f172a");
    addPx(g, wx + 14, wy + 7, 18, 7, "#10b981", 0.8);
    addPx(g, wx + 40, wy + 8, 14, 10, "#1e293b");
    if (box.h > 130) {
      addPx(g, box.x + 18, box.y + 110, 48, 18, "#1e293b");
      addPx(g, box.x + 22, box.y + 114, 12, 10, "#f59e0b");
      addPx(g, box.x + 38, box.y + 114, 24, 10, "#334155");
    }
  }

  function drawStorageCloset(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-copy-tile)");
    drawRoomLabel(g, box.x + 12, box.y + 34, "Storage & Supplies", "#5c4033");
    // Two shelving racks packed with banker boxes
    for (let r = 0; r < 2; r++) {
      const sx = box.x + 14;
      const sy = box.y + 44 + r * 44;
      const sw = Math.min(132, box.w - 86);
      if (sy + 26 > box.y + box.h - 14) break;
      addPx(g, sx, sy, sw, 26, "#785432");
      addPx(g, sx + 4, sy + 4, 24, 18, "#d4a373");
      addPx(g, sx + 8, sy + 9, 14, 4, "#f8fafc");
      if (sw > 64) {
        addPx(g, sx + 34, sy + 4, 26, 18, "#e2e8f0");
        addPx(g, sx + 38, sy + 8, 16, 3, "#94a3b8");
      }
      if (sw > 98) {
        addPx(g, sx + 66, sy + 4, 26, 18, "#c89666");
        addPx(g, sx + 96, sy + 4, 24, 18, "#f1f5f9");
      }
    }
    // Mop bucket & spare chair on east side of closet
    const mx = box.x + box.w - 58;
    const my = box.y + 52;
    addPx(g, mx, my, 18, 16, "#eab308");
    addPx(g, mx + 3, my + 3, 12, 10, "#38bdf8", 0.7);
    addPx(g, mx + 24, my - 4, 4, 26, "#a67c52");
    addPx(g, mx + 20, my + 18, 12, 8, "#e2e8f0");
    drawFilingCabinet(g, box.x + box.w - 36, box.y + Math.max(76, box.h - 48));
  }

  function drawRestrooms(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-bath-tile)");
    drawRoomLabel(g, box.x + 12, box.y + 34, "Restrooms (M / W)", "#0f4c75");

    // Divider wall splitting Men's & Women's stalls
    const midY = Math.round(box.y + box.h * 0.56);
    addPx(g, box.x + 8, midY, box.w - 24, 6, "#64748b");
    // Two toilet stalls along east wall
    const stallX = box.x + box.w - 64;
    for (let s = 0; s < 2; s++) {
      const sy = s === 0 ? box.y + 42 : midY + 10;
      if (sy + 42 > box.y + box.h - 10) break;
      addPx(g, stallX, sy, 52, 42, "#94a3b8");
      addPx(g, stallX + 4, sy + 4, 44, 34, "#d4e4ec");
      addPx(g, stallX + 24, sy + 12, 18, 16, "#ffffff");
      addPx(g, stallX + 34, sy + 10, 10, 20, "#f1f5f9");
      addPx(g, stallX + 26, sy + 15, 10, 10, "#bae6fd");
    }
    // Twin vanity counter, sinks & mirrors on west/north wall
    const vx = box.x + 16;
    const vy = box.y + 44;
    addPx(g, vx, vy, 78, 24, "#cbd5e1");
    addPx(g, vx + 3, vy + 3, 72, 18, "#f8fafc");
    addPx(g, vx + 10, vy + 6, 18, 12, "#e2e8f0");
    addPx(g, vx + 13, vy + 8, 12, 8, "#bae6fd");
    addPx(g, vx + 46, vy + 6, 18, 12, "#e2e8f0");
    addPx(g, vx + 49, vy + 8, 12, 8, "#bae6fd");
    if (midY + 14 < box.y + box.h - 32) {
      addPx(g, vx, midY + 14, 78, 22, "#cbd5e1");
      addPx(g, vx + 10, midY + 18, 18, 12, "#f8fafc");
      addPx(g, vx + 46, midY + 18, 18, 12, "#f8fafc");
      drawTrashBin(g, vx + 88, midY + 18, false);
    }
  }

  function drawAnnexLounge(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-wood-floor)");
    drawRug(g, box.x + 14, box.y + 38, box.w - 28, Math.max(48, box.h - 54), "#3b526b", "#93c5fd");
    drawRoomLabel(g, box.x + 14, box.y + 32, "Annex Lounge", "#5c3d24");
    drawSofa(g, box.x + 22, box.y + 46, Math.min(96, box.w - 110));
    // Coffee table + mugs
    const tx = box.x + 36;
    const ty = box.y + 88;
    if (ty + 22 < box.y + box.h - 14) {
      addPx(g, tx, ty, 58, 22, "#785432");
      addPx(g, tx + 3, ty + 3, 52, 16, "#9c6b3b");
      addPx(g, tx + 12, ty + 7, 7, 7, "#f8fafc");
      addPx(g, tx + 34, ty + 6, 12, 9, "#fef08a");
    }
    // Bookshelf & mini foosball/game table on right
    drawBookshelf(g, box.x + box.w - 78, box.y + 44, 62);
    if (box.h > 132) {
      const gx = box.x + box.w - 86;
      const gy = box.y + 84;
      addPx(g, gx, gy, 68, 36, "#1e293b");
      addPx(g, gx + 4, gy + 4, 60, 28, "#15803d");
      addPx(g, gx + 33, gy + 4, 2, 28, "#f8fafc", 0.7);
      addPx(g, gx + 16, gy + 8, 4, 20, "#ef4444");
      addPx(g, gx + 48, gy + 8, 4, 20, "#3b82f6");
    }
  }

  function drawVacantDeskIsland(g, x, y, w, h) {
    // Low cubicle half-wall divider
    addPx(g, x + 6, y + 6, w - 12, 8, "#8d857b");
    addPx(g, x + 6, y + 14, w - 12, 3, "#3a3026", 0.14);
    const cols = Math.max(2, Math.min(4, Math.floor((w - 28) / 106)));
    const rows = h >= 196 ? 2 : 1;
    const stepX = (w - 36) / cols;
    for (let r = 0; r < rows; r++) {
      const dy = y + 48 + r * 86;
      for (let c = 0; c < cols; c++) {
        const dx = Math.round(x + 18 + stepX * (c + 0.5));
        drawDeskProp(g, dx, dy, r > 0, false, "#64748b");
      }
    }
    drawFilingCabinet(g, x + 8, y + 24);
    drawTrashBin(g, x + w - 20, y + 26, false);
  }

  function drawPottedPlant(g, cx, cy) {
    addPx(g, cx - 10, cy + 7, 20, 6, "#3a3026", 0.28);
    addPx(g, cx - 8, cy + 1, 16, 10, "#a65438");
    addPx(g, cx - 9, cy - 1, 18, 4, "#c26b4b");
    addPx(g, cx - 7, cy + 2, 14, 2, "#783a25");
    addPx(g, cx - 11, cy - 11, 22, 11, "#1b6b3a");
    addPx(g, cx - 9, cy - 14, 18, 11, "#248549");
    addPx(g, cx - 6, cy - 16, 12, 8, "#34a85a");
    addPx(g, cx - 11, cy - 8, 5, 5, "#227d44");
    addPx(g, cx + 6, cy - 8, 5, 5, "#227d44");
    addPx(g, cx - 3, cy - 14, 4, 3, "#6ee790");
  }

  function drawWaterCooler(g, x, y) {
    addPx(g, x - 1, y + 26, 20, 5, "#3a3026", 0.24);
    addPx(g, x, y + 10, 18, 18, "#f1f5f9");
    addPx(g, x + 2, y + 12, 14, 14, "#cbd5e1");
    addPx(g, x + 4, y + 18, 4, 3, "#0284c7");
    addPx(g, x + 10, y + 18, 4, 3, "#dc2626");
    addPx(g, x + 3, y - 4, 12, 14, "#38bdf8", 0.85);
    addPx(g, x + 5, y - 2, 3, 9, "#e0f2fe", 0.9);
    addPx(g, x + 5, y - 6, 8, 3, "#0369a1");
  }

  function drawRug(g, x, y, w, h, mainColor, borderColor) {
    addPx(g, x, y, w, h, borderColor, 0.85);
    addPx(g, x + 4, y + 4, w - 8, h - 8, mainColor, 0.88);
    addPx(g, x + 9, y + 9, w - 18, h - 18, borderColor, 0.3);
    for (let fy = y + 4; fy < y + h - 4; fy += 6) {
      addPx(g, x - 3, fy, 3, 2, "#e5dcc8");
      addPx(g, x + w, fy, 3, 2, "#e5dcc8");
    }
  }

  function drawBookshelf(g, x, y, w) {
    addPx(g, x + 2, y + 26, w, 5, "#3a3026", 0.28);
    addPx(g, x, y, w, 26, "#6b482e");
    addPx(g, x + 3, y + 3, w - 6, 9, "#472f1d");
    addPx(g, x + 3, y + 14, w - 6, 9, "#472f1d");
    const colors = ["#c2410c", "#1d4ed8", "#15803d", "#b45309", "#7e22ce", "#be123c", "#0f766e"];
    for (let bx = x + 5, idx = 0; bx < x + w - 8; bx += 7, idx++) {
      addPx(g, bx, y + 4, 5, 8, colors[idx % colors.length]);
      addPx(g, bx, y + 15, 5, 8, colors[(idx + 3) % colors.length]);
    }
  }

  function drawFramedArt(g, x, y, w, h, accent) {
    addPx(g, x, y, w, h, "#5c3d24");
    addPx(g, x + 2, y + 2, w - 4, h - 4, "#f5f0e6");
    addPx(g, x + 4, y + 4, w - 8, h - 8, accent || "#60a5fa", 0.75);
    addPx(g, x + 5, y + h - 7, w - 10, 3, "#15803d", 0.8);
  }

  function drawWallClock(g, cx, cy) {
    addPx(g, cx - 7, cy - 7, 14, 14, "#334155");
    addPx(g, cx - 5, cy - 5, 10, 10, "#f8fafc");
    addPx(g, cx - 1, cy - 4, 2, 4, "#0f172a");
    addPx(g, cx, cy - 1, 4, 2, "#dc2626");
  }

  function drawTrashBin(g, x, y, blue) {
    addPx(g, x, y, 10, 12, blue ? "#1d4ed8" : "#475569");
    addPx(g, x + 2, y + 2, 6, 4, blue ? "#1e3a8a" : "#1e293b");
    addPx(g, x + 1, y + 9, 8, 2, blue ? "#3b82f6" : "#64748b");
  }

  function drawSofa(g, x, y, w) {
    addPx(g, x + 2, y + 30, w, 5, "#3a3026", 0.25);
    addPx(g, x, y, w, 12, "#3b526b");
    addPx(g, x, y + 8, 10, 22, "#3b526b");
    addPx(g, x + w - 10, y + 8, 10, 22, "#3b526b");
    addPx(g, x + 10, y + 10, w - 20, 19, "#4e6a87");
    const mid = x + Math.round(w / 2);
    addPx(g, mid - 1, y + 11, 2, 17, "#32465c");
    addPx(g, x + 10, y + 26, w - 20, 4, "#2a3b4d");
  }

  function drawWhiteboard(g, x, y, w, accent, liveStats) {
    addPx(g, x + 2, y + 4, w, 24, "#3a3026", 0.22);
    addPx(g, x, y, w, 24, "#64748b");
    addPx(g, x + 3, y + 3, w - 6, 17, "#f8fafc");
    addPx(g, x + 3, y + 18, w - 6, 2, "#cbd5e1");
    if (liveStats) {
      const t = svgEl("text", {
        x: x + Math.round(w / 2),
        y: y + 14,
        fill: "#0f172a",
        "font-size": "8.5",
        "font-weight": "700",
        "text-anchor": "middle",
        "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace",
        "data-live-wb": "1"
      });
      t.textContent = "RUN:" + liveStats.running + " WAIT:" + liveStats.waiting + " IDLE:" + liveStats.idle;
      g.appendChild(t);
      state.liveWbText = t;
    } else {
      addPx(g, x + 7, y + 6, 12, 5, accent);
      addPx(g, x + 22, y + 6, 10, 5, "#f59e0b");
      addPx(g, x + 35, y + 6, 14, 5, "#10b981");
      if (w > 78) {
        addPx(g, x + 53, y + 6, 16, 2, "#64748b");
        addPx(g, x + 53, y + 10, 12, 2, "#64748b");
      }
    }
    addPx(g, x + 12, y + 22, 18, 3, "#334155");
    addPx(g, x + 14, y + 21, 5, 2, "#ef4444");
    addPx(g, x + 21, y + 21, 5, 2, "#2563eb");
  }

  function drawExteriorWindow(g, x, y, len, horiz) {
    if (horiz) {
      addPx(g, x, y, len, 18, "#5c5349");
      addPx(g, x + 3, y + 3, len - 6, 12, "#7dd3fc");
      addPx(g, x + 5, y + 4, len - 10, 5, "#e0f2fe");
      addPx(g, x + Math.round(len / 2) - 1, y + 2, 2, 14, "#5c5349");
      addPx(g, x + 3, y + 15, len - 6, 3, "#d6cfc2");
      addPx(g, x + 4, y + 26, len - 8, 30, "#fef9c3", 0.16);
    } else {
      addPx(g, x, y, 10, len, "#5c5349");
      addPx(g, x + 2, y + 3, 6, len - 6, "#7dd3fc");
      addPx(g, x + 3, y + 5, 2, len - 10, "#e0f2fe");
      addPx(g, x + 1, y + Math.round(len / 2) - 1, 8, 2, "#5c5349");
    }
  }

  function drawFilingCabinet(g, x, y) {
    addPx(g, x + 2, y + 28, 22, 4, "#3a3026", 0.25);
    addPx(g, x, y, 22, 28, "#7b848f");
    addPx(g, x + 2, y + 2, 18, 10, "#9aa3ad");
    addPx(g, x + 8, y + 6, 6, 2, "#334155");
    addPx(g, x + 2, y + 14, 18, 10, "#9aa3ad");
    addPx(g, x + 8, y + 18, 6, 2, "#334155");
    addPx(g, x, y + 25, 22, 3, "#59616b");
  }

  function drawRoomLabel(g, x, y, text, color) {
    const label = String(text).toUpperCase();
    const padX = 5;
    const w = Math.round(label.length * 6.1 + padX * 2);
    addPx(g, x - 3, y - 10, w, 14, "#18181b", 0.9);
    addPx(g, x - 3, y - 10, 2, 14, color || "#e4e4e7");
    const t = svgEl("text", {
      x: x + 2,
      y: y,
      fill: "#f8fafc",
      "font-size": "9.5",
      "font-weight": "700",
      "font-family": "ui-monospace, SFMono-Regular, Menlo, monospace",
      "letter-spacing": "0.06em"
    });
    t.textContent = label;
    g.appendChild(t);
  }

  function drawInteriorPartitionH(g, x, y, w, doorX, doorW, glass) {
    const wallTop = "#3b352f";
    const plaster = "#e4ddd0";
    const base = "#9e9384";
    const segs = [];
    if (doorX !== null && doorW > 0) {
      const leftW = Math.max(0, Math.round(doorX - doorW / 2 - x));
      const rightStart = Math.round(doorX + doorW / 2);
      const rightW = Math.max(0, x + w - rightStart);
      if (leftW > 0) segs.push({ x: x, w: leftW });
      if (rightW > 0) segs.push({ x: rightStart, w: rightW });
      addPx(g, doorX - doorW / 2, y + 14, doorW, 6, "#a67c52", 0.75);
      addPx(g, doorX - doorW / 2, y + 2, 4, 18, "#6b482e");
      addPx(g, doorX + doorW / 2 - 4, y + 2, 4, 18, "#6b482e");
    } else {
      segs.push({ x: x, w: w });
    }
    for (let i = 0; i < segs.length; i++) {
      const s = segs[i];
      addPx(g, s.x, y, s.w, 5, wallTop);
      addPx(g, s.x, y + 5, s.w, 12, plaster);
      addPx(g, s.x, y + 17, s.w, 3, base);
      addPx(g, s.x, y + 20, s.w, 4, "#3a3026", 0.16);
      if (glass && s.w > 28) {
        addPx(g, s.x + 8, y + 6, s.w - 16, 10, "#93c5fd", 0.65);
        addPx(g, s.x + 8, y + 6, s.w - 16, 2, "#e2e8f0", 0.8);
        addPx(g, s.x + 8, y + 10, s.w - 16, 1, "#cbd5e1", 0.75);
        addPx(g, s.x + 8, y + 14, s.w - 16, 1, "#64748b", 0.6);
      }
    }
  }

  function drawInteriorPartitionV(g, x, y, h, doorY, doorH, glass) {
    const wallTop = "#3b352f";
    const trim = "#cfc6b8";
    const segs = [];
    if (doorY !== null && doorH > 0) {
      const topH = Math.max(0, Math.round(doorY - doorH / 2 - y));
      const botStart = Math.round(doorY + doorH / 2);
      const botH = Math.max(0, y + h - botStart);
      if (topH > 0) segs.push({ y: y, h: topH });
      if (botH > 0) segs.push({ y: botStart, h: botH });
      addPx(g, x, doorY - doorH / 2, 8, doorH, "#a67c52", 0.65);
    } else {
      segs.push({ y: y, h: h });
    }
    for (let i = 0; i < segs.length; i++) {
      const s = segs[i];
      addPx(g, x, s.y, 8, s.h, wallTop);
      addPx(g, x + 2, s.y + 2, 4, Math.max(0, s.h - 4), glass ? "#93c5fd" : trim, glass ? 0.75 : 1);
      addPx(g, x + 8, s.y + 4, 4, s.h, "#3a3026", 0.14);
    }
  }

  function drawReceptionArea(g, box) {
    addPx(g, box.x, box.y + 24, box.w, box.h - 24, "url(#off-wood-floor)");
    // Main wooden entrance door on west perimeter wall + welcome mat
    addPx(g, box.x - 4, box.y + 52, 8, 44, "#6b482e");
    addPx(g, box.x + 8, box.y + 56, 26, 36, "#475569");
    addPx(g, box.x + 11, box.y + 59, 20, 30, "#64748b");
    drawFramedArt(g, box.x + 18, box.y + 5, 34, 16, "#3b82f6");
    drawWallClock(g, box.x + box.w - 26, box.y + 13);
    drawRoomLabel(g, box.x + 14, box.y + 42, "Entrance & Reception", "#5c3d24");

    // Waiting sofa & magazine table against north wall
    drawSofa(g, box.x + 56, box.y + 48, 86);
    addPx(g, box.x + 150, box.y + 54, 28, 22, "#7c5330");
    addPx(g, box.x + 153, box.y + 57, 22, 16, "#9a6a40");
    addPx(g, box.x + 157, box.y + 60, 10, 7, "#f8fafc");

    // Curved / L-shaped oak reception desk facing entrance
    const rx = Math.round(box.x + 76);
    const ry = Math.round(box.y + 122);
    const rw = Math.min(132, box.w - 96);
    addPx(g, rx + 3, ry + 42, rw, 5, "#3a3026", 0.25);
    addPx(g, rx, ry, rw, 34, "#9c6b3b");
    addPx(g, rx + 3, ry + 3, rw - 6, 24, "#b88450");
    addPx(g, rx, ry + 30, rw, 10, "#734c26");
    addPx(g, rx, ry + 14, 24, 38, "#9c6b3b");
    addPx(g, rx + 3, ry + 17, 18, 28, "#b88450");
    // Reception chair, monitor, phone & candy jar
    addPx(g, rx + Math.round(rw / 2) - 10, ry - 14, 20, 12, "#334155");
    addPx(g, rx + Math.round(rw / 2) - 8, ry - 12, 16, 8, "#475569");
    addPx(g, rx + 34, ry + 5, 26, 12, "#1e293b");
    addPx(g, rx + 36, ry + 7, 22, 8, "#38bdf8");
    addPx(g, rx + 68, ry + 9, 12, 8, "#1e293b");
    addPx(g, rx + 70, ry + 11, 4, 4, "#ef4444");
    addPx(g, rx + 88, ry + 10, 7, 7, "#f472b6");
    addPx(g, rx + 6, ry + 26, 12, 10, "#f8fafc");

    drawPottedPlant(g, box.x + 26, box.y + box.h - 32);
  }

  function drawDeskProp(g, cx, cy, isSub, isActive, accent, nodeId) {
    const dw = isSub ? 68 : 84;
    const dh = isSub ? 32 : 38;
    const x = Math.round(cx - dw / 2);
    const y = Math.round(cy - 6);

    addPx(g, cx - 10, y - 14, 20, 12, "#1e293b");
    addPx(g, cx - 8, y - 12, 16, 8, "#334155");
    addPx(g, cx - 7, y - 13, 14, 2, "#475569");

    addPx(g, x + 2, y + dh, dw, 5, "#3a3026", 0.25);
    addPx(g, x, y, dw, dh - 8, isSub ? "#a67c52" : "#b58654");
    addPx(g, x + 2, y + 2, dw - 4, dh - 12, isSub ? "#bc9165" : "#c99a68");
    addPx(g, x, y + dh - 8, dw, 8, "#785432");
    addPx(g, x + dw - 18, y + dh - 7, 14, 7, "#5e4024");
    addPx(g, x + dw - 14, y + dh - 4, 6, 1, "#cbd5e1");

    const mw = isSub ? 24 : 30;
    const mx = Math.round(cx - mw / 2);
    addPx(g, mx, y + 3, mw, 13, "#1e293b");
    const screenRect = svgEl("rect", {
      x: mx + 2,
      y: y + 5,
      width: mw - 4,
      height: 8,
      fill: isActive ? accent : "#334155"
    });
    g.appendChild(screenRect);
    const line1 = svgEl("rect", {
      x: mx + 4, y: y + 7, width: Math.max(4, mw - 12), height: 2,
      fill: "#ffffff", opacity: isActive ? "0.85" : "0"
    });
    const line2 = svgEl("rect", {
      x: mx + 4, y: y + 10, width: Math.max(3, mw - 16), height: 1,
      fill: "#ffffff", opacity: isActive ? "0.6" : "0"
    });
    g.appendChild(line1);
    g.appendChild(line2);
    if (nodeId) {
      state.deskMonitors.set(nodeId, { screen: screenRect, line1: line1, line2: line2, accent: accent });
    }
    addPx(g, cx - 3, y + 16, 6, 3, "#475569");
    addPx(g, cx - 10, y + 20, 18, 5, "#334155");
    addPx(g, cx - 8, y + 21, 14, 2, "#94a3b8");
    addPx(g, cx + 11, y + 21, 4, 4, "#475569");

    if (!isSub) {
      addPx(g, x + 5, y + 6, 11, 9, "#f8fafc");
      addPx(g, x + 7, y + 8, 7, 1, "#94a3b8");
      addPx(g, x + 7, y + 11, 5, 1, "#94a3b8");
      addPx(g, x + dw - 14, y + 8, 6, 6, "#f8fafc");
      addPx(g, x + dw - 13, y + 9, 4, 3, "#78350f");
      addPx(g, x + 6, y + 18, 7, 7, "#d97706");
      addPx(g, x + 8, y + 20, 3, 3, "#fef08a");
    } else {
      addPx(g, x + 5, y + 8, 8, 6, "#fef3c7");
    }
  }

  function drawExecDeskProp(g, cx, cy, accent) {
    const dw = 136;
    const dh = 46;
    const x = Math.round(cx - dw / 2);
    const y = Math.round(cy + 4);

    addPx(g, cx - 16, cy - 20, 32, 22, "#1e293b");
    addPx(g, cx - 13, cy - 17, 26, 15, "#334155");
    addPx(g, cx - 13, cy - 18, 26, 3, accent, 0.85);

    addPx(g, x + 3, y + dh, dw, 6, "#3a3026", 0.3);
    addPx(g, x, y, dw, dh - 10, "#5c2c1d");
    addPx(g, x + 3, y + 3, dw - 6, dh - 16, "#733825");
    addPx(g, x, y + dh - 10, dw, 10, "#3d1c12");
    addPx(g, x + 8, y + dh - 7, dw - 16, 2, accent, 0.85);

    addPx(g, x + 16, y + 4, 34, 15, "#0f172a");
    addPx(g, x + 18, y + 6, 30, 10, accent, 0.9);
    addPx(g, x + 21, y + 8, 16, 2, "#ffffff", 0.8);
    addPx(g, x + dw - 50, y + 4, 34, 15, "#0f172a");
    addPx(g, x + dw - 48, y + 6, 30, 10, accent, 0.9);
    addPx(g, x + dw - 45, y + 8, 18, 2, "#ffffff", 0.8);
    addPx(g, cx - 14, y + 22, 28, 7, "#1e293b");
    addPx(g, cx - 12, y + 23, 24, 2, "#94a3b8");
    addPx(g, x + 6, y + 21, 8, 8, "#d97706");
    addPx(g, x + 8, y + 23, 4, 4, "#fef08a");
    addPx(g, x + dw - 16, y + 22, 7, 7, "#f8fafc");
    addPx(g, x + dw - 14, y + 24, 3, 3, "#78350f");

    // Two visitor chairs facing the manager's desk
    addPx(g, cx - 44, y + dh + 16, 24, 15, "#3b526b");
    addPx(g, cx - 41, y + dh + 18, 18, 10, "#4e6a87");
    addPx(g, cx + 20, y + dh + 16, 24, 15, "#3b526b");
    addPx(g, cx + 23, y + dh + 18, 18, 10, "#4e6a87");
  }

  function drawPrinterStation(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-copy-tile)");
    drawRoomLabel(g, box.x + 14, box.y + 38, "Copier & Filing", "#475569");

    const px = Math.round(box.x + 22);
    const py = Math.round(box.y + 62);
    addPx(g, px + 3, py + 44, 58, 6, "#3a3026", 0.25);
    addPx(g, px, py + 8, 58, 36, "#64748b");
    addPx(g, px + 3, py + 11, 52, 18, "#cbd5e1");
    addPx(g, px + 3, py + 31, 52, 10, "#475569");
    addPx(g, px + 6, py + 2, 46, 8, "#e2e8f0");
    addPx(g, px + 14, py - 4, 26, 7, "#ffffff");
    addPx(g, px + 12, py + 24, 24, 6, "#ffffff");
    const led = svgEl("rect", { x: px + 45, y: py + 14, width: 5, height: 5, fill: "#10b981", class: "office-printer-led" });
    g.appendChild(led);

    addPx(g, px + 70, py + 18, 22, 26, "#334155");
    addPx(g, px + 73, py + 21, 16, 4, "#0f172a");
    addPx(g, px + 75, py + 16, 12, 6, "#f8fafc");
    drawFilingCabinet(g, box.x + box.w - 38, box.y + 56);
    const sx = box.x + 18;
    const sy = box.y + 130;
    addPx(g, sx, sy, 96, 22, "#785432");
    addPx(g, sx + 4, sy + 4, 24, 14, "#ffffff");
    addPx(g, sx + 34, sy + 4, 24, 14, "#f1f5f9");
    addPx(g, sx + 64, sy + 4, 24, 14, "#e2e8f0");
    drawTrashBin(g, box.x + box.w - 28, box.y + 136, true);
  }

  function drawCoffeeNook(g, box) {
    addPx(g, box.x, box.y, box.w, box.h, "url(#off-kitchen-tile)");
    drawRoomLabel(g, box.x + 14, box.y + 38, "Kitchen & Break Room", "#78350f");

    // Galley kitchen counter along north interior wall
    const cx = box.x + 14;
    const cy = box.y + 46;
    const cw = box.w - 64;
    addPx(g, cx, cy, cw, 30, "#8c6239");
    addPx(g, cx + 3, cy + 3, cw - 6, 19, "#e2e8f0");
    addPx(g, cx, cy + 23, cw, 7, "#634324");

    addPx(g, cx + 8, cy + 5, 22, 14, "#334155");
    addPx(g, cx + 11, cy + 8, 16, 7, "#94a3b8");
    addPx(g, cx + 23, cy + 8, 4, 4, "#ef4444");
    addPx(g, cx + 36, cy + 8, 7, 7, "#ffffff");
    addPx(g, cx + 38, cy + 10, 3, 3, "#78350f");
    if (cw > 110) {
      addPx(g, cx + cw - 54, cy + 5, 20, 13, "#94a3b8");
      addPx(g, cx + cw - 51, cy + 7, 14, 9, "#334155");
      addPx(g, cx + cw - 28, cy + 5, 22, 13, "#f8fafc");
      addPx(g, cx + cw - 25, cy + 8, 14, 7, "#1e293b");
    }

    // Stainless fridge on east wall
    const fx = box.x + box.w - 44;
    addPx(g, fx, cy - 2, 30, 34, "#cbd5e1");
    addPx(g, fx + 2, cy, 26, 14, "#e2e8f0");
    addPx(g, fx + 2, cy + 16, 26, 14, "#dbe2ea");
    addPx(g, fx + 4, cy + 4, 2, 8, "#64748b");
    addPx(g, fx + 4, cy + 19, 2, 8, "#64748b");

    // Snack & soda vending machines along east wall
    addPx(g, box.x + box.w - 42, box.y + 92, 26, 44, "#1e3a8a");
    addPx(g, box.x + box.w - 39, box.y + 96, 16, 24, "#bae6fd");
    addPx(g, box.x + box.w - 37, box.y + 99, 4, 4, "#ef4444");
    addPx(g, box.x + box.w - 31, box.y + 99, 4, 4, "#f59e0b");
    addPx(g, box.x + box.w - 37, box.y + 106, 4, 4, "#22c55e");
    addPx(g, box.x + box.w - 31, box.y + 106, 4, 4, "#a855f7");
    addPx(g, box.x + box.w - 39, box.y + 124, 16, 8, "#0f172a");

    // Two break tables with chairs where idle agents hang out
    const t1x = Math.round(box.x + box.w * 0.42);
    const t1y = Math.round(box.y + 118);
    addPx(g, t1x - 22, t1y - 12, 44, 26, "#a67c52");
    addPx(g, t1x - 18, t1y - 8, 36, 18, "#c49a6c");
    addPx(g, t1x - 36, t1y - 5, 12, 12, "#475569");
    addPx(g, t1x + 24, t1y - 5, 12, 12, "#475569");
    addPx(g, t1x - 6, t1y + 18, 12, 12, "#475569");

    const t2y = Math.round(box.y + 182);
    addPx(g, t1x - 20, t2y - 10, 40, 22, "#a67c52");
    addPx(g, t1x - 16, t2y - 7, 32, 16, "#c49a6c");
    addPx(g, t1x - 34, t2y - 4, 12, 12, "#475569");
    addPx(g, t1x + 22, t2y - 4, 12, 12, "#475569");

    drawWaterCooler(g, box.x + box.w - 38, box.y + 154);
    drawTrashBin(g, box.x + 16, box.y + 188, false);
    drawTrashBin(g, box.x + 30, box.y + 188, true);
  }

  function drawConferenceRoom(g, box, liveStats) {
    addPx(g, box.x, box.y + 24, box.w, box.h - 24, "url(#off-conf-carpet)");
    drawRoomLabel(g, box.x + 16, box.y + 42, "Conference Room", "#1e3a5f");
    drawWhiteboard(g, Math.round(box.x + box.w / 2 - 68), box.y + 4, 136, "#2563eb", liveStats);

    const tw = Math.min(200, box.w - 86);
    const th = 54;
    const tx = Math.round(box.x + (box.w - tw) / 2);
    const ty = Math.round(box.y + 92);

    const chairs = 4;
    for (let i = 0; i < chairs; i++) {
      const cx = tx + 16 + i * Math.floor((tw - 48) / Math.max(1, chairs - 1));
      addPx(g, cx, ty - 14, 16, 12, "#334155");
      addPx(g, cx + 2, ty - 12, 12, 8, "#475569");
      addPx(g, cx, ty + th + 4, 16, 12, "#334155");
      addPx(g, cx + 2, ty + th + 6, 12, 8, "#475569");
    }
    addPx(g, tx - 16, ty + 18, 12, 16, "#334155");
    addPx(g, tx + tw + 4, ty + 18, 12, 16, "#334155");

    addPx(g, tx + 2, ty + th, tw, 6, "#3a3026", 0.25);
    addPx(g, tx, ty, tw, th - 8, "#6e472b");
    addPx(g, tx + 4, ty + 4, tw - 8, th - 16, "#875a38");
    addPx(g, tx, ty + th - 8, tw, 8, "#4d301c");
    addPx(g, tx + Math.round(tw / 2) - 10, ty + 15, 20, 10, "#1e293b");
    addPx(g, tx + Math.round(tw / 2) - 3, ty + 18, 6, 4, "#38bdf8");
    addPx(g, tx + 24, ty + 10, 12, 9, "#f8fafc");
    addPx(g, tx + tw - 38, ty + 22, 12, 9, "#f8fafc");

    addPx(g, box.x + box.w - 30, box.y + 66, 16, 68, "#6e472b");
    addPx(g, box.x + box.w - 27, box.y + 78, 10, 10, "#bae6fd");
    addPx(g, box.x + box.w - 27, box.y + 98, 10, 14, "#f8fafc");
  }

  // =========================================================================
  // Unified Floorplan Layout Engine (Dynamic Unbounded World)
  // =========================================================================

  function groupProjectAgents(agentNodes, projectMeta) {
    const groups = new Map();
    for (let i = 0; i < agentNodes.length; i++) {
      const n = agentNodes[i];
      const key = n.project_id || ((n.machine || "local") + ":unassigned");
      let g = groups.get(key);
      if (!g) {
        const meta = projectMeta.get(key) || {};
        g = {
          key: key,
          title: n.project_title || meta.title || "General Workspace",
          color: n.project_color || meta.color || "#60a5fa",
          badge: n.project_badge || meta.badge || "",
          threads: [],
          subagents: []
        };
        groups.set(key, g);
      }
      if (n.kind === "subagent") g.subagents.push(n);
      else g.threads.push(n);
    }
    return Array.from(groups.values()).sort(function (a, b) {
      const aRun = a.threads.concat(a.subagents).filter(function (x) { return x.status === "running"; }).length;
      const bRun = b.threads.concat(b.subagents).filter(function (x) { return x.status === "running"; }).length;
      if (bRun !== aRun) return bRun - aRun;
      const aTot = a.threads.length + a.subagents.length;
      const bTot = b.threads.length + b.subagents.length;
      if (bTot !== aTot) return bTot - aTot;
      return a.title.localeCompare(b.title);
    });
  }

  function buildTeamPods(g) {
    const threadIds = new Set(g.threads.map(function (t) { return t.id; }));
    const nodeById = new Map();
    for (let i = 0; i < g.threads.length; i++) nodeById.set(g.threads[i].id, g.threads[i]);
    for (let i = 0; i < g.subagents.length; i++) nodeById.set(g.subagents[i].id, g.subagents[i]);

    const sortedSubs = g.subagents.slice().sort(function (a, b) {
      return (a.depth || 0) - (b.depth || 0);
    });
    const subsByLeader = new Map();
    const orphanSubs = [];
    for (let i = 0; i < sortedSubs.length; i++) {
      const sub = sortedSubs[i];
      let ownerId = null;
      let cur = sub.parent_id;
      const seen = new Set([sub.id]);
      while (cur && !seen.has(cur)) {
        seen.add(cur);
        if (threadIds.has(cur)) {
          ownerId = cur;
          break;
        }
        const parentNode = nodeById.get(cur);
        cur = parentNode ? parentNode.parent_id : null;
      }
      if (ownerId) {
        let list = subsByLeader.get(ownerId);
        if (!list) {
          list = [];
          subsByLeader.set(ownerId, list);
        }
        list.push(sub);
      } else {
        orphanSubs.push(sub);
      }
    }
    const pods = [];
    for (let i = 0; i < g.threads.length; i++) {
      const t = g.threads[i];
      pods.push({ leader: t, subs: subsByLeader.get(t.id) || [] });
    }
    if (orphanSubs.length > 0) {
      pods.push({ leader: null, subs: orphanSubs });
    }
    return pods;
  }

  function computeZoneMetrics(g) {
    const pods = buildTeamPods(g);
    const podDims = pods.map(function (pod) {
      const subCols = Math.min(3, Math.max(1, pod.subs.length));
      const subRows = pod.subs.length > 0 ? Math.ceil(pod.subs.length / 3) : 0;
      const w = Math.max(126, subCols * 88 + 20);
      const h = (pod.leader ? 84 : 18) + subRows * 74 + 14;
      return { pod: pod, w: w, h: h };
    });

    const maxRowW = 540;
    const rows = [];
    let curRow = [];
    let curW = 0;
    let curH = 0;
    for (let i = 0; i < podDims.length; i++) {
      const pd = podDims[i];
      if (curRow.length > 0 && curW + 24 + pd.w > maxRowW) {
        rows.push({ items: curRow, w: curW, h: curH });
        curRow = [pd];
        curW = pd.w;
        curH = pd.h;
      } else {
        curW = curRow.length > 0 ? curW + 24 + pd.w : pd.w;
        curH = Math.max(curH, pd.h);
        curRow.push(pd);
      }
    }
    if (curRow.length > 0) rows.push({ items: curRow, w: curW, h: curH });

    let widest = 320;
    let totalH = 74; // top header + whiteboard strip
    for (let i = 0; i < rows.length; i++) {
      widest = Math.max(widest, rows[i].w + 48);
      totalH += rows[i].h + 18;
    }
    return {
      group: g,
      rows: rows,
      minW: Math.max(360, widest),
      minH: Math.max(220, totalH + 24)
    };
  }

  function computeFloorplanLayout(ctx, rootNodes, agentNodes, projectMeta) {
    const activeMachine = String(ctx.activeMachine || "local").toLowerCase();
    const labels = (ctx && ctx.machineLabels) || {};
    const localLabel = labels.local || "Coordinator";
    const peerLabel = labels.peer || "Peer";
    const realRoots = rootNodes.filter(function (n) {
      return n && n.id !== "root:all" && String(n.machine || "").toLowerCase() !== "all";
    });
    const localRoot = realRoots.find(function (n) { return normalizeMachineKey(n.machine) === "local"; }) || null;
    const peerRoot = realRoots.find(function (n) { return normalizeMachineKey(n.machine) === "peer"; }) || null;

    const execSpecs = [];
    if (activeMachine === "all" && peerRoot) {
      execSpecs.push({ kind: "local", node: localRoot, accent: "#f5e060", label: localLabel });
      execSpecs.push({ kind: "peer", node: peerRoot, accent: "#60a5fa", label: peerLabel });
    } else if (activeMachine === "peer") {
      execSpecs.push({ kind: "peer", node: peerRoot, accent: "#60a5fa", label: peerLabel });
    } else {
      execSpecs.push({ kind: "local", node: localRoot, accent: "#f5e060", label: localLabel });
    }

    const groups = groupProjectAgents(agentNodes, projectMeta);
    const zoneMetrics = groups.map(computeZoneMetrics);

    const margin = 92;
    const aisleW = 36;
    const topWingH = 232;
    const receptionW = 336;
    const execW = execSpecs.length > 1 ? 520 : 350;
    const confMinW = 340;
    const leftWingW = 248;
    const rightWingW = 258;

    // Pack project desk clumps into the continuous central open bullpen
    const zoneCols = zoneMetrics.length <= 1 ? 1 : zoneMetrics.length <= 4 ? 2 : 3;
    const zoneRows = [];
    for (let i = 0; i < zoneMetrics.length; i += zoneCols) {
      const slice = zoneMetrics.slice(i, i + zoneCols);
      let rowW = 0;
      let rowH = 0;
      for (let j = 0; j < slice.length; j++) {
        rowW += slice[j].minW + (j > 0 ? aisleW : 0);
        rowH = Math.max(rowH, slice[j].minH);
      }
      zoneRows.push({ slice: slice, rowW: rowW, rowH: rowH });
    }

    const topRowMinW = receptionW + execW + confMinW;
    let maxZoneRowW = 0;
    for (let i = 0; i < zoneRows.length; i++) maxZoneRowW = Math.max(maxZoneRowW, zoneRows[i].rowW);

    const innerW = Math.max(1340, topRowMinW, leftWingW + aisleW + maxZoneRowW + aisleW + rightWingW);
    const worldW = innerW + margin * 2;
    const mainCorridorY = margin + topWingH + 34;

    // Office Suite Top Wing (shared walls):
    // Entrance & Reception (NW) | Manager's Office (North-Central) | Conference Room (NE)
    const recX = margin;
    const receptionBox = {
      x: recX,
      y: margin,
      w: receptionW,
      h: topWingH,
      doorX: recX + receptionW - 28,
      visitPt: { x: Math.round(recX + receptionW * 0.52), y: margin + topWingH - 28 }
    };

    const execX = recX + receptionW;
    const execSuite = { x: execX, y: margin, w: execW, h: topWingH, doorX: Math.round(execX + 64), specs: [] };
    for (let i = 0; i < execSpecs.length; i++) {
      const slotW = execW / execSpecs.length;
      const cx = Math.round(execX + slotW * (i + 0.5));
      const cy = margin + 88;
      execSuite.specs.push({
        kind: execSpecs[i].kind,
        node: execSpecs[i].node,
        accent: execSpecs[i].accent,
        label: execSpecs[i].label,
        cx: cx,
        cy: cy,
        visitPt: { x: cx, y: margin + topWingH + 22 }
      });
    }

    const confX = execX + execW;
    const confBox = {
      x: confX,
      y: margin,
      w: Math.max(confMinW, worldW - margin - confX),
      h: topWingH,
      doorX: Math.round(confX + 64)
    };

    // West wing below Reception: Copier & Filing alcove (transition between Reception & Bullpen)
    const printerBox = {
      x: margin,
      y: mainCorridorY + 34,
      w: leftWingW,
      h: 184,
      visitPt: { x: margin + leftWingW - 56, y: mainCorridorY + 130 }
    };

    // East wing off the bullpen: Kitchen & Break Room (where idle workers hang out)
    const coffeeBox = {
      x: worldW - margin - rightWingW,
      y: mainCorridorY + 34,
      w: rightWingW,
      h: 238,
      doorX: Math.round(worldW - margin - rightWingW + 64)
    };

    // Central open carpeted bullpen between West Copier alcove and East Kitchen/Break wing
    const zonesStartX = margin + leftWingW + aisleW;
    const availZoneW = Math.max(420, coffeeBox.x - aisleW - zonesStartX);
    let curY = mainCorridorY + 52;
    const placedZones = [];
    const deskById = new Map();
    const allDesks = [];
    const aisleX = margin + printerBox.w + Math.round(aisleW / 2);

    for (let r = 0; r < zoneRows.length; r++) {
      const row = zoneRows[r];
      const totalMin = row.slice.reduce(function (s, m) { return s + m.minW; }, 0);
      const gapTotal = Math.max(0, row.slice.length - 1) * aisleW;
      const scale = totalMin + gapTotal < availZoneW ? (availZoneW - gapTotal) / Math.max(1, totalMin) : 1;
      let curX = zonesStartX;
      const rowTop = curY;

      for (let c = 0; c < row.slice.length; c++) {
        const m = row.slice[c];
        const zw = Math.round(m.minW * Math.min(1.35, scale));
        const zh = row.rowH;
        const doorX = Math.round(curX + zw / 2);
        const wbX = curX + zw - 122;
        const wbY = rowTop + 14;
        const zone = {
          key: m.group.key,
          title: m.group.title,
          color: m.group.color,
          badge: m.group.badge,
          x: curX,
          y: rowTop,
          w: zw,
          h: zh,
          doorX: doorX,
          corridorY: r === 0 ? mainCorridorY : rowTop - Math.round(aisleW / 2),
          whiteboardPt: { x: wbX + 46, y: wbY + 42 },
          whiteboardRect: { x: wbX, y: wbY, w: 102 },
          desks: [],
          links: []
        };

        // Place team pods inside zone
        let py = rowTop + 74;
        for (let ri = 0; ri < m.rows.length; ri++) {
          const prow = m.rows[ri];
          let px = curX + Math.round((zw - prow.w) / 2);
          for (let pi = 0; pi < prow.items.length; pi++) {
            const pd = prow.items[pi];
            const podCx = Math.round(px + pd.w / 2);
            let leaderPt = null;
            if (pd.pod.leader) {
              const lx = podCx;
              const ly = py + 24;
              leaderPt = { x: lx, y: ly };
              const dObj = { node: pd.pod.leader, x: lx, y: ly, isSub: false, zone: zone };
              zone.desks.push(dObj);
              allDesks.push(dObj);
              deskById.set(pd.pod.leader.id, dObj);
            }
            const subStartY = py + (pd.pod.leader ? 96 : 26);
            for (let si = 0; si < pd.pod.subs.length; si++) {
              const sc = si % 3;
              const sr = Math.floor(si / 3);
              const rowCount = Math.min(3, pd.pod.subs.length - sr * 3);
              const sx = Math.round(podCx + (sc - (rowCount - 1) / 2) * 86);
              const sy = subStartY + sr * 74;
              const subObj = { node: pd.pod.subs[si], x: sx, y: sy, isSub: true, zone: zone };
              zone.desks.push(subObj);
              allDesks.push(subObj);
              deskById.set(pd.pod.subs[si].id, subObj);
              const parentDesk = pd.pod.subs[si].parent_id ? deskById.get(pd.pod.subs[si].parent_id) : null;
              const anchorPt = parentDesk ? { x: parentDesk.x, y: parentDesk.y } : leaderPt;
              if (anchorPt) {
                zone.links.push({ x1: anchorPt.x, y1: anchorPt.y + 12, x2: sx, y2: sy + 10 });
              }
            }
            px += pd.w + 24;
          }
          py += prow.h + 18;
        }

        placedZones.push(zone);
        curX += zw + aisleW;
      }

      curY += row.rowH + aisleW;
    }

    const wingBottom = Math.max(printerBox.y + printerBox.h + 280, coffeeBox.y + coffeeBox.h + 280);
    const worldH = Math.max(920, curY + margin, wingBottom + margin);
    const finalW = Math.max(1500, worldW, placedZones.reduce(function (mx, z) { return Math.max(mx, z.x + z.w + aisleW + rightWingW + margin); }, 0));
    coffeeBox.x = finalW - margin - rightWingW;
    coffeeBox.doorX = Math.round(coffeeBox.x + 64);
    confBox.w = Math.max(confMinW, finalW - margin - confBox.x);

    // Stack West Wing seamlessly down to South Wall: Copier -> IT/Server Closet -> Storage & Supplies
    const buildingBottom = worldH - margin;
    const westRem = Math.max(240, buildingBottom - (printerBox.y + printerBox.h));
    const serverH = Math.round(westRem * 0.5);
    const serverBox = {
      x: margin,
      y: printerBox.y + printerBox.h,
      w: leftWingW,
      h: serverH
    };
    const storageBox = {
      x: margin,
      y: serverBox.y + serverBox.h,
      w: leftWingW,
      h: Math.max(110, buildingBottom - (serverBox.y + serverBox.h))
    };

    // Stack East Wing seamlessly down to South Wall: Kitchen -> Restrooms (M/W) -> Annex Lounge
    const eastRem = Math.max(240, buildingBottom - (coffeeBox.y + coffeeBox.h));
    const bathH = Math.round(eastRem * 0.48);
    const bathBox = {
      x: coffeeBox.x,
      y: coffeeBox.y + coffeeBox.h,
      w: rightWingW,
      h: bathH
    };
    const loungeBox = {
      x: coffeeBox.x,
      y: bathBox.y + bathBox.h,
      w: rightWingW,
      h: Math.max(120, buildingBottom - (bathBox.y + bathBox.h))
    };

    const bullpenBox = {
      x: zonesStartX,
      y: mainCorridorY + 34,
      w: coffeeBox.x - aisleW - zonesStartX,
      h: buildingBottom - (mainCorridorY + 34),
      usedBottomY: curY
    };

    // Shared break spots in East Kitchen & Break Room for idle workers
    const breakSpots = [
      { x: coffeeBox.x + Math.round(coffeeBox.w * 0.36), y: coffeeBox.y + 112 },
      { x: coffeeBox.x + Math.round(coffeeBox.w * 0.56), y: coffeeBox.y + 122 },
      { x: coffeeBox.x + Math.round(coffeeBox.w * 0.36), y: coffeeBox.y + 178 },
      { x: coffeeBox.x + Math.round(coffeeBox.w * 0.56), y: coffeeBox.y + 184 }
    ];

    return {
      worldW: finalW,
      worldH: worldH,
      margin: margin,
      mainCorridorY: mainCorridorY,
      aisleX: aisleX,
      execSuite: execSuite,
      receptionBox: receptionBox,
      coffeeBox: coffeeBox,
      confBox: confBox,
      printerBox: printerBox,
      serverBox: serverBox,
      storageBox: storageBox,
      bathBox: bathBox,
      loungeBox: loungeBox,
      bullpenBox: bullpenBox,
      zones: placedZones,
      allDesks: allDesks,
      deskById: deskById,
      breakSpots: breakSpots
    };
  }

  // =========================================================================
  // Architectural Floorplan SVG Renderer
  // =========================================================================

  function renderFloorplanSvg(svg, layout, liveStats) {
    state.deskMonitors.clear();
    state.liveWbText = null;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    svg.setAttribute("width", String(layout.worldW));
    svg.setAttribute("height", String(layout.worldH));
    svg.setAttribute("viewBox", "0 0 " + layout.worldW + " " + layout.worldH);

    drawSvgDefs(svg);

    const W = layout.worldW;
    const H = layout.worldH;
    const m = layout.margin;

    // 0. Surrounding Pixel-Art Exterior (grass lawn, parking lot, parked cars, sidewalk, trees)
    drawExteriorGrounds(svg, layout);

    // Outer building shell shadow & 2.5D perimeter walls (shared structural envelope)
    addPx(svg, m - 10, m - 10, W - (m - 10) * 2, H - (m - 10) * 2, "#1c1917");
    addPx(svg, m - 6, m - 6, W - (m - 6) * 2, H - (m - 6) * 2, "#3b352f");

    // ONE continuous warm commercial carpeted floor across the entire suite
    addPx(svg, m, m, W - m * 2, H - m * 2, "url(#off-bullpen-carpet)");

    // North 2.5D interior plaster wall facade (24px tall) along the full top perimeter
    addPx(svg, m, m, W - m * 2, 24, "#e8e1d5");
    addPx(svg, m, m + 21, W - m * 2, 3, "#a69b8d");
    addPx(svg, m, m + 24, W - m * 2, 5, "#3a3026", 0.14);

    // Subtle main corridor carpet runner along the central walkway
    addPx(svg, m + 16, layout.mainCorridorY - 10, W - (m + 16) * 2, 20, "#c2b9a8", 0.55);
    addPx(svg, m + 16, layout.mainCorridorY - 10, W - (m + 16) * 2, 2, "#b3a996");
    addPx(svg, m + 16, layout.mainCorridorY + 8, W - (m + 16) * 2, 2, "#b3a996");

    // Exterior sunlit windows aligned to rooms (drawn before wall art/whiteboards so nothing overlaps)
    drawExteriorWindow(svg, layout.receptionBox.x + 88, m + 2, 86, true);
    drawExteriorWindow(svg, layout.execSuite.x + 96, m + 2, 92, true);
    drawExteriorWindow(svg, layout.confBox.x + 22, m + 2, 72, true);
    drawExteriorWindow(svg, layout.confBox.x + layout.confBox.w - 94, m + 2, 72, true);
    for (let wy = m + 128; wy < H - m - 120; wy += 196) {
      drawExteriorWindow(svg, m - 6, wy, 78, false);
      drawExteriorWindow(svg, W - m - 4, wy, 78, false);
    }

    // 1. Entrance & Reception (Northwest)
    drawReceptionArea(svg, layout.receptionBox);

    // 2. Manager's Office (North-Central, Coordinator overlooking the bullpen)
    const ex = layout.execSuite;
    addPx(svg, ex.x, ex.y + 24, ex.w, ex.h - 24, "url(#off-wood-floor)");
    drawRug(svg, ex.x + 28, ex.y + 52, ex.w - 56, ex.h - 78, "#8b2626", "#d9a74a");
    drawBookshelf(svg, ex.x + 14, ex.y + 30, 56);
    drawFramedArt(svg, ex.x + ex.w - 82, ex.y + 5, 30, 15, "#f59e0b");
    drawFilingCabinet(svg, ex.x + ex.w - 36, ex.y + 34);
    drawRoomLabel(svg, ex.x + 78, ex.y + 42, ex.specs.length > 1 ? "Dual Manager's Office" : "Manager's Office", "#5c2c1d");
    drawPottedPlant(svg, ex.x + ex.w - 24, ex.y + ex.h - 28);
    for (let i = 0; i < ex.specs.length; i++) {
      const sp = ex.specs[i];
      drawExecDeskProp(svg, sp.cx, sp.cy, sp.accent);
    }

    // 3. Conference Room (Northeast, slate carpet, walnut table, live whiteboard)
    drawConferenceRoom(svg, layout.confBox, liveStats);

    // Shared interior glass & plaster walls separating Reception | Manager's Office | Conference Room
    drawInteriorPartitionV(svg, ex.x - 4, m, ex.h, null, 0, true);
    drawInteriorPartitionV(svg, layout.confBox.x - 4, m, ex.h, null, 0, true);
    // Waist-high partition south of Reception (open on east side into bullpen)
    drawInteriorPartitionH(svg, layout.receptionBox.x, layout.receptionBox.y + layout.receptionBox.h - 20, layout.receptionBox.w - 56, null, 0, false);
    // Glass-with-blinds south walls for Manager's Office & Conference Room overlooking the bullpen
    drawInteriorPartitionH(svg, ex.x, ex.y + ex.h - 20, ex.w, ex.doorX, 60, true);
    drawInteriorPartitionH(svg, layout.confBox.x, layout.confBox.y + layout.confBox.h - 20, layout.confBox.w, layout.confBox.doorX, 64, true);

    // 4. West Wing (Copier & Mailroom -> IT/Server Closet -> Storage & Supplies)
    drawPrinterStation(svg, layout.printerBox);
    drawInteriorPartitionH(svg, layout.printerBox.x, layout.printerBox.y + layout.printerBox.h - 20, layout.printerBox.w, null, 0, false);
    drawInteriorPartitionV(svg, layout.printerBox.x + layout.printerBox.w - 4, layout.printerBox.y, layout.printerBox.h, layout.printerBox.y + 96, 68, false);

    drawServerCloset(svg, layout.serverBox);
    drawInteriorPartitionH(svg, layout.serverBox.x, layout.serverBox.y + layout.serverBox.h - 20, layout.serverBox.w, null, 0, false);
    drawInteriorPartitionV(svg, layout.serverBox.x + layout.serverBox.w - 4, layout.serverBox.y, layout.serverBox.h, layout.serverBox.y + Math.round(layout.serverBox.h * 0.55), 52, false);

    drawStorageCloset(svg, layout.storageBox);
    drawInteriorPartitionV(svg, layout.storageBox.x + layout.storageBox.w - 4, layout.storageBox.y, layout.storageBox.h, layout.storageBox.y + Math.round(layout.storageBox.h * 0.55), 52, false);

    // 5. East Wing (Kitchen & Break Room -> Restrooms M/W -> Annex Lounge)
    drawCoffeeNook(svg, layout.coffeeBox);
    drawInteriorPartitionH(svg, layout.coffeeBox.x, layout.coffeeBox.y, layout.coffeeBox.w, layout.coffeeBox.doorX, 60, false);
    drawInteriorPartitionH(svg, layout.coffeeBox.x, layout.coffeeBox.y + layout.coffeeBox.h - 20, layout.coffeeBox.w, null, 0, false);
    drawInteriorPartitionV(svg, layout.coffeeBox.x - 4, layout.coffeeBox.y, layout.coffeeBox.h, layout.coffeeBox.y + 132, 64, false);

    drawRestrooms(svg, layout.bathBox);
    drawInteriorPartitionH(svg, layout.bathBox.x, layout.bathBox.y + layout.bathBox.h - 20, layout.bathBox.w, null, 0, false);
    drawInteriorPartitionV(svg, layout.bathBox.x - 4, layout.bathBox.y, layout.bathBox.h, layout.bathBox.y + Math.round(layout.bathBox.h * 0.52), 54, false);

    drawAnnexLounge(svg, layout.loungeBox);
    drawInteriorPartitionV(svg, layout.loungeBox.x - 4, layout.loungeBox.y, layout.loungeBox.h, layout.loungeBox.y + Math.round(layout.loungeBox.h * 0.52), 56, false);

    // 6. Main Open Bullpen — Continuous carpeted floor with low fabric cubicle half-walls & oak desk clusters
    for (let i = 0; i < layout.zones.length; i++) {
      const z = layout.zones[i];
      addPx(svg, z.x + 4, z.y + 28, z.w - 8, z.h - 32, "#c8bfb0", 0.35);
      addPx(svg, z.x + 8, z.y + 24, z.w - 16, 10, "#8d857b");
      addPx(svg, z.x + 8, z.y + 24, z.w - 16, 3, z.color);
      addPx(svg, z.x + 8, z.y + 34, z.w - 16, 3, "#3a3026", 0.16);

      drawRoomLabel(svg, z.x + 14, z.y + 16, shortTitle(z.title, 24), z.color);

      drawWhiteboard(svg, z.whiteboardRect.x, z.whiteboardRect.y - 8, z.whiteboardRect.w, z.color);
      drawFilingCabinet(svg, z.x + 10, z.y + 42);
      drawTrashBin(svg, z.x + z.w - 22, z.y + 46, false);

      for (let li = 0; li < z.links.length; li++) {
        const lk = z.links[li];
        svg.appendChild(svgEl("line", {
          x1: lk.x1, y1: lk.y1, x2: lk.x2, y2: lk.y2,
          stroke: z.color, "stroke-width": "1.5", "stroke-dasharray": "3 4", "stroke-opacity": "0.45"
        }));
      }

      for (let di = 0; di < z.desks.length; di++) {
        const d = z.desks[di];
        drawDeskProp(svg, d.x, d.y, d.isSub, d.node.status === "running", z.color, d.node.id);
      }
    }

    // Fill any remaining bullpen floor space below live project desks with furnished vacant hot-desk islands
    const bp = layout.bullpenBox;
    if (bp && bp.w >= 260) {
      let fillY = Math.max(bp.y, bp.usedBottomY);
      const maxFillY = H - m - 110;
      while (fillY <= maxFillY) {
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

  // =========================================================================
  // Aisle-Aware Waypoint Pathing for Lively Workers
  // =========================================================================

  function buildAislePath(fromDest, toDest, layout) {
    const pts = [];
    const fromPt = fromDest.pt;
    const toPt = toDest.pt;
    if (fromDest.zoneKey && fromDest.zoneKey === toDest.zoneKey) {
      pts.push({ x: toPt.x, y: fromPt.y });
      pts.push({ x: toPt.x, y: toPt.y });
      return pts;
    }
    const fromExit = fromDest.exitPt || { x: layout.aisleX, y: layout.mainCorridorY };
    const toExit = toDest.exitPt || { x: layout.aisleX, y: layout.mainCorridorY };
    if (fromDest.kind === "printer") {
      pts.push({ x: fromPt.x, y: fromExit.y });
      pts.push({ x: fromExit.x, y: fromExit.y });
    } else {
      pts.push({ x: fromExit.x, y: fromPt.y });
      pts.push({ x: fromExit.x, y: fromExit.y });
    }
    if (fromExit.y !== layout.mainCorridorY) {
      pts.push({ x: layout.aisleX, y: fromExit.y });
      pts.push({ x: layout.aisleX, y: layout.mainCorridorY });
    }
    if (toExit.y !== layout.mainCorridorY) {
      pts.push({ x: layout.aisleX, y: layout.mainCorridorY });
      pts.push({ x: layout.aisleX, y: toExit.y });
    }
    pts.push({ x: toExit.x, y: toExit.y });
    if (toDest.kind === "printer") {
      pts.push({ x: toPt.x, y: toExit.y });
      pts.push({ x: toPt.x, y: toPt.y });
    } else {
      pts.push({ x: toExit.x, y: toPt.y });
      pts.push({ x: toPt.x, y: toPt.y });
    }
    return pts;
  }

  function buildDestinations(agentNode, deskObj, layout) {
    const homeZone = deskObj.zone;
    const homeExit = homeZone ? { x: homeZone.doorX, y: homeZone.corridorY } : { x: layout.aisleX, y: layout.mainCorridorY };
    const homeKey = homeZone ? homeZone.key : null;
    const dests = [{ kind: "desk", zoneKey: homeKey, pt: { x: deskObj.x, y: deskObj.y - 6 }, exitPt: homeExit }];
    if (homeZone) {
      dests.push({ kind: "whiteboard", zoneKey: homeKey, pt: homeZone.whiteboardPt, exitPt: homeExit });
    }
    const parentDesk = agentNode.parent_id ? layout.deskById.get(agentNode.parent_id) : null;
    if (parentDesk && parentDesk.node.id !== agentNode.id) {
      const pZone = parentDesk.zone;
      const pExit = pZone ? { x: pZone.doorX, y: pZone.corridorY } : homeExit;
      dests.push({ kind: "parent", zoneKey: pZone ? pZone.key : null, pt: { x: parentDesk.x + 26, y: parentDesk.y - 4 }, exitPt: pExit });
    } else if (layout.execSuite.specs.length > 0) {
      const mKey = normalizeMachineKey(agentNode.machine);
      const ex = layout.execSuite.specs.find(function (s) { return s.kind === mKey; }) || layout.execSuite.specs[0];
      dests.push({ kind: "exec", zoneKey: "exec", pt: ex.visitPt, exitPt: { x: layout.execSuite.doorX, y: layout.mainCorridorY } });
    }
    dests.push({
      kind: "printer",
      zoneKey: "printer",
      pt: layout.printerBox.visitPt,
      exitPt: { x: layout.aisleX, y: layout.printerBox.y + 96 }
    });
    const h = hashString(agentNode.id);
    if (h % 3 === 0) {
      dests.push({
        kind: "coffee",
        zoneKey: "coffee",
        pt: { x: layout.coffeeBox.doorX, y: layout.coffeeBox.y + 110 },
        exitPt: { x: layout.coffeeBox.doorX, y: layout.mainCorridorY }
      });
    } else if (h % 3 === 1) {
      dests.push({
        kind: "conf",
        zoneKey: "conf",
        pt: { x: layout.confBox.doorX, y: layout.confBox.y + layout.confBox.h - 34 },
        exitPt: { x: layout.confBox.doorX, y: layout.mainCorridorY }
      });
    } else if (layout.receptionBox) {
      dests.push({
        kind: "reception",
        zoneKey: "reception",
        pt: layout.receptionBox.visitPt,
        exitPt: { x: layout.receptionBox.doorX, y: layout.mainCorridorY }
      });
    }
    return dests;
  }

  // =========================================================================
  // State, Pan/Zoom Camera, Controls, & Lifecycle
  // =========================================================================

  const STATUS_CUE = {
    running: { label: "..", cls: "status-running" },
    waiting: { label: "?", cls: "status-waiting" },
    idle: { label: "...", cls: "status-idle" },
    completed: { label: "\u2713", cls: "status-completed" },
    failed: { label: "!", cls: "status-failed" },
    snoozed: { label: "z", cls: "status-snoozed" },
    settled: { label: "\u00b7", cls: "status-settled" }
  };

  const reducedMotionQuery = window.matchMedia
    ? window.matchMedia("(prefers-reduced-motion: reduce)")
    : null;

  function isReducedMotion() {
    return Boolean(reducedMotionQuery && reducedMotionQuery.matches);
  }

  const state = {
    container: null,
    stageEl: null,
    worldEl: null,
    archSvg: null,
    interLayer: null,
    controlsEl: null,
    emptyEl: null,
    execMap: new Map(),
    deskMonitors: new Map(),
    liveWbText: null,
    agentMap: new Map(),
    layout: null,
    archSignature: "",
    ctx: null,
    cam: { x: 0, y: 0, k: 1 },
    hasFitted: false,
    pointers: new Map(),
    panning: false,
    dragMoved: false,
    panStart: { x: 0, y: 0, cx: 0, cy: 0 },
    pinchStart: null,
    rafId: 0,
    lastFrameTs: 0,
    observer: null,
    visBound: false
  };

  function applyCamera() {
    if (!state.worldEl) return;
    state.worldEl.style.transform = "translate3d(" + state.cam.x.toFixed(1) + "px, " + state.cam.y.toFixed(1) + "px, 0) scale(" + state.cam.k.toFixed(4) + ")";
  }

  function fitToViewport(initialAuto) {
    if (!state.container || !state.layout) return;
    const vw = state.container.clientWidth || 1000;
    const vh = state.container.clientHeight || 700;
    const pad = vw <= 768 ? 14 : 28;
    const fitK = clamp(Math.min((vw - pad * 2) / state.layout.worldW, (vh - pad * 2) / state.layout.worldH), 0.22, 1.35);
    if (initialAuto && vw <= 768 && fitK < 0.58) {
      const k = 0.62;
      const ex = state.layout.execSuite;
      const focusX = ex.x + ex.w * 0.78;
      const focusY = ex.y + ex.h + 84;
      state.cam.k = k;
      state.cam.x = vw / 2 - focusX * k;
      state.cam.y = Math.max(48 - ex.y * k, vh * 0.42 - focusY * k);
    } else {
      state.cam.k = fitK;
      state.cam.x = (vw - state.layout.worldW * fitK) / 2;
      state.cam.y = (vh - state.layout.worldH * fitK) / 2;
    }
    state.hasFitted = true;
    applyCamera();
  }

  function centerOnHQ() {
    if (!state.container || !state.layout) return;
    const vw = state.container.clientWidth || 1000;
    const vh = state.container.clientHeight || 700;
    const ex = state.layout.execSuite;
    const targetX = ex.x + ex.w / 2;
    const targetY = ex.y + ex.h / 2 + 24;
    const k = clamp(Math.max(state.cam.k, 0.95), 0.5, 1.6);
    state.cam.k = k;
    state.cam.x = vw / 2 - targetX * k;
    state.cam.y = vh * 0.34 - targetY * k;
    applyCamera();
  }

  function zoomAt(factor, clientX, clientY) {
    if (!state.container) return;
    const rect = state.container.getBoundingClientRect();
    const sx = clientX !== undefined ? clientX - rect.left : rect.width / 2;
    const sy = clientY !== undefined ? clientY - rect.top : rect.height / 2;
    const nextK = clamp(state.cam.k * factor, 0.2, 2.4);
    const ratio = nextK / state.cam.k;
    state.cam.x = sx - (sx - state.cam.x) * ratio;
    state.cam.y = sy - (sy - state.cam.y) * ratio;
    state.cam.k = nextK;
    applyCamera();
  }

  function bindPanZoom(stageEl) {
    stageEl.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0 && ev.pointerType === "mouse") return;
      state.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      state.dragMoved = false;
      if (state.pointers.size === 1) {
        state.panning = true;
        state.panStart = { x: ev.clientX, y: ev.clientY, cx: state.cam.x, cy: state.cam.y };
      } else if (state.pointers.size === 2) {
        state.panning = false;
        const pts = Array.from(state.pointers.values());
        state.pinchStart = {
          dist: Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y),
          midX: (pts[0].x + pts[1].x) / 2,
          midY: (pts[0].y + pts[1].y) / 2,
          k: state.cam.k,
          cx: state.cam.x,
          cy: state.cam.y
        };
      }
    });

    stageEl.addEventListener("pointermove", function (ev) {
      if (!state.pointers.has(ev.pointerId)) return;
      state.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });

      if (state.pointers.size === 2 && state.pinchStart) {
        const pts = Array.from(state.pointers.values());
        const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        const midX = (pts[0].x + pts[1].x) / 2;
        const midY = (pts[0].y + pts[1].y) / 2;
        const rect = stageEl.getBoundingClientRect();
        const nextK = clamp(state.pinchStart.k * (dist / Math.max(10, state.pinchStart.dist)), 0.2, 2.4);
        const ratio = nextK / state.pinchStart.k;
        const sx0 = state.pinchStart.midX - rect.left;
        const sy0 = state.pinchStart.midY - rect.top;
        state.cam.k = nextK;
        state.cam.x = (midX - rect.left) - (sx0 - state.pinchStart.cx) * ratio;
        state.cam.y = (midY - rect.top) - (sy0 - state.pinchStart.cy) * ratio;
        state.dragMoved = true;
        applyCamera();
        return;
      }

      if (state.panning) {
        if (ev.pointerType === "mouse" && (ev.buttons & 1) === 0) {
          endPointer(ev);
          return;
        }
        const dx = ev.clientX - state.panStart.x;
        const dy = ev.clientY - state.panStart.y;
        if (!state.dragMoved && Math.hypot(dx, dy) > 4) {
          state.dragMoved = true;
          stageEl.classList.add("is-panning");
          if (state.ctx && typeof state.ctx.onLeaveNode === "function") state.ctx.onLeaveNode();
          try { stageEl.setPointerCapture(ev.pointerId); } catch (_) {}
        }
        if (state.dragMoved) {
          state.cam.x = state.panStart.cx + dx;
          state.cam.y = state.panStart.cy + dy;
          applyCamera();
        }
      }
    });

    function endPointer(ev) {
      state.pointers.delete(ev.pointerId);
      if (state.pointers.size < 2) state.pinchStart = null;
      if (state.pointers.size === 0) {
        state.panning = false;
        stageEl.classList.remove("is-panning");
        if (state.dragMoved) {
          setTimeout(function () { state.dragMoved = false; }, 40);
        }
      }
    }
    stageEl.addEventListener("pointerup", endPointer);
    stageEl.addEventListener("pointercancel", endPointer);

    stageEl.addEventListener("wheel", function (ev) {
      ev.preventDefault();
      const factor = ev.deltaY < 0 ? 1.12 : 1 / 1.12;
      zoomAt(factor, ev.clientX, ev.clientY);
    }, { passive: false });
  }

  function isContainerVisible(containerEl) {
    if (!containerEl || !containerEl.isConnected) return false;
    if (containerEl.classList.contains("hidden")) return false;
    if (document.hidden) return false;
    return true;
  }

  function stopLoop() {
    if (state.rafId) {
      cancelAnimationFrame(state.rafId);
      state.rafId = 0;
    }
    state.lastFrameTs = 0;
  }

  function ensureLoop() {
    if (state.rafId || !isContainerVisible(state.container) || isReducedMotion()) return;
    state.lastFrameTs = performance.now();
    state.rafId = requestAnimationFrame(tick);
  }

  function attachVisibilityObserver(containerEl) {
    if (!state.observer && typeof MutationObserver !== "undefined") {
      state.observer = new MutationObserver(function () {
        if (isContainerVisible(containerEl)) {
          if (!state.hasFitted && state.layout) fitToViewport();
          ensureLoop();
        } else {
          stopLoop();
        }
      });
      state.observer.observe(containerEl, { attributes: true, attributeFilter: ["class"] });
    }
    if (!state.visBound) {
      state.visBound = true;
      document.addEventListener("visibilitychange", function () {
        if (isContainerVisible(state.container)) ensureLoop();
        else stopLoop();
      });
    }
  }

  function ensureShell(containerEl) {
    if (state.container === containerEl && state.stageEl && state.stageEl.isConnected) return;
    state.container = containerEl;
    state.agentMap.clear();
    state.execMap.clear();
    state.deskMonitors.clear();
    state.liveWbText = null;
    state.archSignature = "";
    while (containerEl.firstChild) containerEl.removeChild(containerEl.firstChild);

    const stage = el("div", "office-stage");
    const world = el("div", "office-world");
    const archSvg = svgEl("svg", { class: "office-arch-svg", "shape-rendering": "crispEdges", "aria-hidden": "true" });
    const interLayer = el("div", "office-interactive-layer");
    world.appendChild(archSvg);
    world.appendChild(interLayer);
    stage.appendChild(world);
    bindPanZoom(stage);

    const controls = el("div", "office-controls");
    controls.setAttribute("role", "toolbar");
    controls.setAttribute("aria-label", "Office floorplan controls");

    const btnSpecs = [
      { ctrl: "zoom-in", text: "+", title: "Zoom in", cls: "" },
      { ctrl: "zoom-out", text: "\u2212", title: "Zoom out", cls: "" },
      { sep: true },
      { ctrl: "fit", text: "Fit", title: "Fit office floorplan", cls: " is-text" },
      { ctrl: "hq", text: "Manager", title: "Center on Manager's Office", cls: " is-text" }
    ];
    for (let i = 0; i < btnSpecs.length; i++) {
      const sp = btnSpecs[i];
      if (sp.sep) {
        controls.appendChild(el("span", "office-ctrl-sep"));
        continue;
      }
      const b = el("button", "office-ctrl-btn" + sp.cls, sp.text);
      b.type = "button";
      b.title = sp.title;
      b.setAttribute("aria-label", sp.title);
      b.setAttribute("data-office-ctrl", sp.ctrl);
      b.addEventListener("click", function (ev) {
        ev.stopPropagation();
        if (sp.ctrl === "zoom-in") zoomAt(1.2);
        else if (sp.ctrl === "zoom-out") zoomAt(1 / 1.2);
        else if (sp.ctrl === "fit") fitToViewport();
        else if (sp.ctrl === "hq") centerOnHQ();
      });
      controls.appendChild(b);
    }

    const empty = el("div", "office-empty hidden");
    empty.appendChild(el("p", "office-empty-title", "No agents on the office floor"));
    empty.appendChild(el("p", "office-empty-sub", "Adjust active filters, machine tab, or search query to see agents working."));
    const resetBtn = el("button", "btn-secondary", "Reset filters");
    resetBtn.type = "button";
    resetBtn.addEventListener("click", function () {
      const globalReset = document.getElementById("reset-filters-btn");
      if (globalReset) globalReset.click();
    });
    empty.appendChild(resetBtn);

    containerEl.appendChild(stage);
    containerEl.appendChild(controls);
    containerEl.appendChild(empty);

    state.stageEl = stage;
    state.worldEl = world;
    state.archSvg = archSvg;
    state.interLayer = interLayer;
    state.controlsEl = controls;
    state.emptyEl = empty;

    attachVisibilityObserver(containerEl);
  }

  function renderExecutiveHotspots(layout, ctx) {
    const activeKeys = new Set();
    for (let i = 0; i < layout.execSuite.specs.length; i++) {
      const sp = layout.execSuite.specs[i];
      const isLocalLead = sp.kind === "local";
      const node = sp.node;
      const isSelected = Boolean(node && ctx.selectedId === node.id);
      const name = (node && node.title) ? shortTitle(node.title, 20) : sp.label;
      activeKeys.add(sp.kind);

      let rec = state.execMap.get(sp.kind);
      if (!rec) {
        const btn = el("button", "office-exec-hit" + (isLocalLead ? "" : " is-desktop"));
        btn.type = "button";
        const avBox = el("div", "office-exec-avatar-box");
        avBox.appendChild(isLocalLead ? createCoordinatorSprite() : createDesktopExecSprite());
        btn.appendChild(avBox);
        const tag = el("span", "office-exec-tag", name);
        btn.appendChild(tag);

        rec = { el: btn, tagEl: tag, node: node };
        btn.addEventListener("click", function (ev) {
          if (state.dragMoved || !rec.node) return;
          ev.stopPropagation();
          if (state.ctx && typeof state.ctx.onSelectNode === "function") state.ctx.onSelectNode(rec.node.id);
        });
        btn.addEventListener("pointerenter", function (ev) {
          if (ev.pointerType === "touch" || !rec.node) return;
          if (state.ctx && typeof state.ctx.onHoverNode === "function") state.ctx.onHoverNode(rec.node, ev);
        });
        btn.addEventListener("pointermove", function (ev) {
          if (ev.pointerType === "touch" || !rec.node) return;
          if (state.ctx && typeof state.ctx.onHoverNode === "function") state.ctx.onHoverNode(rec.node, ev);
        });
        btn.addEventListener("pointerleave", function (ev) {
          if (ev.pointerType === "touch") return;
          if (state.ctx && typeof state.ctx.onLeaveNode === "function") state.ctx.onLeaveNode();
        });
        state.interLayer.appendChild(btn);
        state.execMap.set(sp.kind, rec);
      }
      rec.node = node;
      rec.el.style.left = Math.round(sp.cx - 88) + "px";
      rec.el.style.top = Math.round(sp.cy - 40) + "px";
      rec.el.style.width = "176px";
      rec.el.style.height = "118px";
      rec.el.classList.toggle("is-selected", isSelected);
      rec.el.disabled = !node;
      rec.tagEl.textContent = name;
      if (node) rec.el.setAttribute("aria-label", name + " (" + node.status + ")");
      else rec.el.removeAttribute("aria-label");
      if (rec.el.parentNode !== state.interLayer) state.interLayer.appendChild(rec.el);
    }
    state.execMap.forEach(function (rec, key) {
      if (!activeKeys.has(key)) {
        if (rec.el && rec.el.parentNode) rec.el.parentNode.removeChild(rec.el);
        state.execMap.delete(key);
      }
    });
  }

  function createOrUpdateAgent(deskObj, layout, ctx) {
    const agentNode = deskObj.node;
    let rec = state.agentMap.get(agentNode.id);
    const isSub = agentNode.kind === "subagent";
    const isIdle = agentNode.status === "idle";
    const isDimmed = Boolean(agentNode.snoozed || agentNode.settled || agentNode.status === "snoozed" || agentNode.status === "settled");
    const isSelected = ctx.selectedId === agentNode.id;

    // Idle agents either rest at their desk or hang out in the break nook
    const idleSeed = hashString(agentNode.id + ":rest");
    let homePt = { x: deskObj.x, y: deskObj.y - 6 };
    if (isIdle && layout.breakSpots.length > 0 && (idleSeed % 3 === 0)) {
      const spot = layout.breakSpots[idleSeed % layout.breakSpots.length];
      homePt = { x: spot.x + ((idleSeed % 5) - 2) * 10, y: spot.y + (((idleSeed >> 3) % 3) - 1) * 8 };
    }

    const destinations = buildDestinations(agentNode, deskObj, layout);

    if (!rec) {
      const btn = el("button", "office-agent");
      btn.type = "button";
      btn.dataset.nodeId = agentNode.id;

      const spriteShell = el("div", "office-sprite-shell");
      spriteShell.appendChild(el("span", "office-sprite-shadow"));
      spriteShell.appendChild(createAgentSprite(agentNode, agentNode.project_color));

      // Subtle floating '...' bubble for idle agents
      const idleBubble = el("span", "office-idle-bubble");
      idleBubble.setAttribute("aria-hidden", "true");
      idleBubble.appendChild(el("span", "office-idle-dot"));
      idleBubble.appendChild(el("span", "office-idle-dot"));
      idleBubble.appendChild(el("span", "office-idle-dot"));
      spriteShell.appendChild(idleBubble);

      const cue = el("span", "office-status-cue");
      spriteShell.appendChild(cue);

      const label = el("span", "office-agent-label");
      btn.appendChild(spriteShell);
      btn.appendChild(label);

      const rng = mulberry32(hashString(agentNode.id + ":anim"));
      rec = {
        el: btn,
        cueEl: cue,
        labelEl: label,
        node: agentNode,
        zone: deskObj.zone,
        homePt: homePt,
        destinations: destinations,
        destIdx: 0,
        path: [],
        segStart: { x: homePt.x, y: homePt.y },
        segTarget: { x: homePt.x, y: homePt.y },
        segDur: 1,
        x: homePt.x,
        y: homePt.y,
        phase: "work",
        timer: rng() * 1.8,
        duration: 2.0 + rng() * 2.4,
        hopSeed: 6 + rng() * 6,
        hovered: false
      };

      btn.addEventListener("click", function (ev) {
        if (state.dragMoved) return;
        ev.stopPropagation();
        if (state.ctx && typeof state.ctx.onSelectNode === "function") state.ctx.onSelectNode(rec.node.id);
      });
      btn.addEventListener("pointerenter", function (ev) {
        if (ev.pointerType === "touch") return;
        rec.hovered = true;
        if (state.ctx && typeof state.ctx.onHoverNode === "function") state.ctx.onHoverNode(rec.node, ev);
      });
      btn.addEventListener("pointermove", function (ev) {
        if (ev.pointerType === "touch") return;
        if (state.ctx && typeof state.ctx.onHoverNode === "function") state.ctx.onHoverNode(rec.node, ev);
      });
      btn.addEventListener("pointerleave", function (ev) {
        if (ev.pointerType === "touch") return;
        rec.hovered = false;
        if (state.ctx && typeof state.ctx.onLeaveNode === "function") state.ctx.onLeaveNode();
      });

      state.interLayer.appendChild(btn);
      state.agentMap.set(agentNode.id, rec);
    } else {
      rec.node = agentNode;
      rec.zone = deskObj.zone;
      rec.homePt = homePt;
      rec.destinations = destinations;
      if (rec.el.parentNode !== state.interLayer) state.interLayer.appendChild(rec.el);
    }

    rec.el.classList.toggle("is-subagent", isSub);
    rec.el.classList.toggle("is-idle", isIdle);
    rec.el.classList.toggle("is-dimmed", isDimmed);
    rec.el.classList.toggle("is-selected", isSelected);

    const cueInfo = STATUS_CUE[agentNode.status] || STATUS_CUE.idle;
    rec.cueEl.className = "office-status-cue " + cueInfo.cls;
    rec.cueEl.textContent = cueInfo.label;
    rec.labelEl.textContent = shortTitle(agentNode.title || agentNode.raw_id, 28);
    rec.el.setAttribute("aria-label", (agentNode.title || agentNode.id) + " (" + agentNode.status + ")");

    if (agentNode.status !== "running" || isReducedMotion()) {
      rec.x = homePt.x;
      rec.y = homePt.y;
      rec.path = [];
      rec.phase = "work";
      rec.el.classList.remove("is-facing-left");
      rec.el.style.transform = "translate3d(" + Math.round(rec.x) + "px, " + Math.round(rec.y) + "px, 0)";
    }
  }

  function startNextSegment(rec) {
    const nextPt = rec.path.shift();
    rec.segStart = { x: rec.x, y: rec.y };
    rec.segTarget = nextPt;
    const dist = Math.hypot(nextPt.x - rec.x, nextPt.y - rec.y);
    rec.segDur = Math.max(0.28, dist / 138);
    rec.timer = 0;
    rec.el.classList.toggle("is-facing-left", nextPt.x < rec.x - 2);
  }

  function tick(ts) {
    if (!isContainerVisible(state.container)) {
      stopLoop();
      return;
    }
    const dt = Math.min(0.06, Math.max(0.001, (ts - state.lastFrameTs) / 1000));
    state.lastFrameTs = ts;
    const reduced = isReducedMotion();
    let anyAnimating = false;

    state.agentMap.forEach(function (rec) {
      if (!rec.el || !rec.el.isConnected) return;
      const st = rec.node.status;

      if (reduced || st !== "running") {
        let bob = 0;
        if (!reduced && st === "idle") {
          bob = Math.sin(ts * 0.002 + rec.hopSeed) * 1.1;
          anyAnimating = true;
        } else if (!reduced && st === "waiting") {
          bob = Math.sin(ts * 0.0042 + rec.hopSeed) * 1.8;
          anyAnimating = true;
        }
        rec.el.style.transform = "translate3d(" + Math.round(rec.x) + "px, " + (rec.y + bob).toFixed(1) + "px, 0)";
        return;
      }
      anyAnimating = true;

      if (rec.hovered) {
        rec.el.style.transform = "translate3d(" + Math.round(rec.x) + "px, " + Math.round(rec.y) + "px, 0)";
        return;
      }

      rec.timer += dt;
      if (rec.phase === "work") {
        const typingBob = Math.abs(Math.sin(ts * 0.011 + rec.hopSeed)) * -2.2;
        rec.el.style.transform = "translate3d(" + Math.round(rec.x) + "px, " + (rec.y + typingBob).toFixed(1) + "px, 0)";
        if (rec.timer >= rec.duration && rec.destinations.length > 1 && state.layout) {
          const prevDest = rec.destinations[rec.destIdx] || rec.destinations[0];
          rec.destIdx = (rec.destIdx + 1) % rec.destinations.length;
          const nextDest = rec.destinations[rec.destIdx];
          rec.path = buildAislePath({ kind: prevDest.kind, zoneKey: prevDest.zoneKey, pt: { x: rec.x, y: rec.y }, exitPt: prevDest.exitPt }, nextDest, state.layout);
          if (rec.path.length > 0) {
            rec.phase = "walk";
            startNextSegment(rec);
          } else {
            rec.timer = 0;
          }
        }
      } else {
        const t = Math.min(1, rec.timer / Math.max(0.15, rec.segDur));
        rec.x = rec.segStart.x + (rec.segTarget.x - rec.segStart.x) * t;
        rec.y = rec.segStart.y + (rec.segTarget.y - rec.segStart.y) * t;
        const stepHop = -Math.abs(Math.sin(ts * 0.016 + rec.hopSeed)) * 5.5;
        rec.el.style.transform = "translate3d(" + rec.x.toFixed(1) + "px, " + (rec.y + stepHop).toFixed(1) + "px, 0)";
        if (t >= 1) {
          rec.x = rec.segTarget.x;
          rec.y = rec.segTarget.y;
          if (rec.path.length > 0) {
            startNextSegment(rec);
          } else {
            rec.phase = "work";
            rec.timer = 0;
            rec.el.classList.remove("is-facing-left");
            rec.duration = 2.2 + ((hashString(rec.node.id + rec.destIdx) % 24) / 10);
          }
        }
      }
    });

    if (reduced || !anyAnimating) {
      stopLoop();
      return;
    }
    state.rafId = requestAnimationFrame(tick);
  }

  function render(containerEl, ctx) {
    if (!containerEl || !ctx) return;
    ensureShell(containerEl);
    state.ctx = ctx;

    const visibleNodes = Array.isArray(ctx.visibleNodes) ? ctx.visibleNodes : [];
    const projects = Array.isArray(ctx.projects) ? ctx.projects : [];
    const projectMeta = new Map();
    for (let i = 0; i < projects.length; i++) {
      if (projects[i].id) projectMeta.set(projects[i].id, projects[i]);
      if (projects[i].project_id && !projectMeta.has(projects[i].project_id)) {
        projectMeta.set(projects[i].project_id, projects[i]);
      }
    }

    const rootNodes = [];
    const agentNodes = [];
    for (let i = 0; i < visibleNodes.length; i++) {
      const n = visibleNodes[i];
      if (n.kind === "root") rootNodes.push(n);
      else if (n.kind === "thread" || n.kind === "subagent") agentNodes.push(n);
    }

    // Status counts live in the top toolbar; keep canvas unobstructed

    const hasAnyVisible = agentNodes.length > 0 || rootNodes.length > 0;
    state.emptyEl.classList.toggle("hidden", hasAnyVisible);
    state.stageEl.classList.toggle("hidden", !hasAnyVisible);
    state.controlsEl.classList.toggle("hidden", !hasAnyVisible);
    if (!hasAnyVisible) {
      stopLoop();
      return;
    }

    const layout = computeFloorplanLayout(ctx, rootNodes, agentNodes, projectMeta);
    state.layout = layout;
    state.worldEl.style.width = layout.worldW + "px";
    state.worldEl.style.height = layout.worldH + "px";

    let runningCnt = 0, waitingCnt = 0, idleCnt = 0;
    for (let i = 0; i < agentNodes.length; i++) {
      const st = agentNodes[i].status;
      if (st === "running") runningCnt++;
      else if (st === "waiting") waitingCnt++;
      else if (st === "idle") idleCnt++;
    }
    const liveStats = { running: runningCnt, waiting: waitingCnt, idle: idleCnt };

    const sig = String(ctx.activeMachine) + "|" + layout.worldW + "x" + layout.worldH + "|" +
      layout.allDesks.map(function (d) { return d.node.id + "@" + d.x + "," + d.y; }).join(",");
    if (state.archSignature !== sig) {
      state.archSignature = sig;
      renderFloorplanSvg(state.archSvg, layout, liveStats);
    } else {
      if (state.liveWbText) {
        state.liveWbText.textContent = "RUN:" + liveStats.running + " WAIT:" + liveStats.waiting + " IDLE:" + liveStats.idle;
      }
      for (let i = 0; i < layout.allDesks.length; i++) {
        const d = layout.allDesks[i];
        const mon = state.deskMonitors.get(d.node.id);
        if (mon) {
          const active = d.node.status === "running";
          mon.screen.setAttribute("fill", active ? mon.accent : "#334155");
          mon.line1.setAttribute("opacity", active ? "0.85" : "0");
          mon.line2.setAttribute("opacity", active ? "0.6" : "0");
        }
      }
    }

    renderExecutiveHotspots(layout, ctx);

    const activeIds = new Set();
    for (let i = 0; i < layout.allDesks.length; i++) {
      const d = layout.allDesks[i];
      activeIds.add(d.node.id);
      createOrUpdateAgent(d, layout, ctx);
    }

    state.agentMap.forEach(function (rec, id) {
      if (!activeIds.has(id)) {
        if (rec.el && rec.el.parentNode) rec.el.parentNode.removeChild(rec.el);
        state.agentMap.delete(id);
      }
    });

    if (!state.hasFitted && isContainerVisible(containerEl)) {
      fitToViewport(true);
    } else {
      applyCamera();
    }

    if (isContainerVisible(containerEl)) ensureLoop();
    else stopLoop();
  }

  function reset() {
    stopLoop();
    state.ctx = null;
    state.layout = null;
    state.archSignature = "";
    state.hasFitted = false;
    state.cam = { x: 0, y: 0, k: 1 };
    state.pointers.clear();
    state.panning = false;
    state.dragMoved = false;
    state.pinchStart = null;
    state.agentMap.clear();
    state.execMap.clear();
    state.deskMonitors.clear();
    state.liveWbText = null;
    if (state.container) {
      while (state.container.firstChild) state.container.removeChild(state.container.firstChild);
    }
    state.stageEl = null;
    state.worldEl = null;
    state.archSvg = null;
    state.interLayer = null;
    state.controlsEl = null;
    state.emptyEl = null;
  }

  window.OfficeView = {
    render: render,
    reset: reset
  };
})();
