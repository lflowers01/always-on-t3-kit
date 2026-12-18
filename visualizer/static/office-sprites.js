(function (root) {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const OUTLINE = "#090d14";
  const SHOE = "#0f172a";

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

  function addRects(parent, rects, flipW) {
    for (let i = 0; i < rects.length; i++) {
      const r = rects[i];
      const x = flipW ? flipW - r[0] - r[2] : r[0];
      const attrs = { x, y: r[1], width: r[2], height: r[3], fill: r[4] };
      if (r[5] !== undefined) attrs.opacity = r[5];
      parent.appendChild(svgEl("rect", attrs));
    }
  }

  function addGroup(parent, className, rects, flipW) {
    const g = svgEl("g", { class: className });
    if (rects && rects.length) addRects(g, rects, flipW);
    parent.appendChild(g);
    return g;
  }

  function makeSvg(size, className, dir) {
    const attrs = {
      viewBox: "0 0 " + size + " " + size,
      class: className,
      "shape-rendering": "crispEdges",
      "aria-hidden": "true"
    };
    if (dir) attrs["data-dir"] = dir;
    return svgEl("svg", attrs);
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

  function buildAppearance(node) {
    const src = node || {};
    const seed = hashString(src.id || src.raw_id || src.title || "agent");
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
      accent: src.project_color || "#60a5fa"
    };
  }

  function addFrontBackLegs(svg, pants) {
    addGroup(svg, "sprite-legs pose-legs-idle", [
      [5, 13, 2, 2, pants], [9, 13, 2, 2, pants],
      [4, 15, 3, 1, SHOE], [9, 15, 3, 1, SHOE]
    ]);
    addGroup(svg, "sprite-legs pose-legs-walk-a", [
      [5, 13, 2, 1, pants], [4, 14, 3, 1, SHOE],
      [9, 13, 2, 2, pants], [9, 15, 3, 1, SHOE]
    ]);
    addGroup(svg, "sprite-legs pose-legs-walk-b", [
      [5, 13, 2, 2, pants], [4, 15, 3, 1, SHOE],
      [9, 13, 2, 1, pants], [9, 14, 3, 1, SHOE]
    ]);
  }

  function buildSouthSvg(app, accent) {
    const svg = makeSvg(16, "office-sprite-svg dir-layer dir-south", "south");
    const hc = app.hairColor;
    const oc = app.outfitColor;
    const sk = app.skin;

    addFrontBackLegs(svg, app.pants);

    const torso = [
      [3, 9, 10, 4, OUTLINE], [4, 9, 8, 4, oc.base], [4, 12, 8, 1, oc.shade]
    ];
    if (app.outfitStyle === "hoodie") torso.push([5, 9, 6, 1, oc.shade], [7, 10, 2, 2, oc.trim]);
    else if (app.outfitStyle === "blazer") torso.push([6, 9, 4, 3, "#e2e8f0"], [7, 9, 2, 3, accent]);
    else if (app.outfitStyle === "sweater") torso.push([4, 10, 8, 1, oc.trim], [4, 12, 8, 1, oc.shade]);
    else if (app.outfitStyle === "vest") torso.push([4, 9, 2, 4, "#e2e8f0"], [10, 9, 2, 4, "#e2e8f0"], [6, 9, 4, 4, oc.base]);
    else if (app.outfitStyle === "collared") torso.push([6, 9, 1, 1, "#f8fafc"], [9, 9, 1, 1, "#f8fafc"], [7, 10, 2, 2, oc.shade]);
    torso.push([9, 10, 2, 2, accent], [10, 10, 1, 1, "#ffffff"]);
    if (app.accessory === "tie") torso.push([7, 9, 2, 3, accent]);
    if (app.accessory === "scarf") torso.push([4, 8, 8, 2, accent], [10, 10, 2, 2, accent]);
    addGroup(svg, "sprite-torso", torso);

    addGroup(svg, "sprite-arms pose-arms-idle", [[3, 11, 1, 2, sk.base], [12, 11, 1, 2, sk.base]]);
    addGroup(svg, "sprite-arms pose-arms-work-a", [
      [3, 10, 2, 2, oc.shade], [4, 11, 2, 2, sk.base],
      [11, 11, 2, 2, oc.shade], [10, 12, 2, 2, sk.base]
    ]);
    addGroup(svg, "sprite-arms pose-arms-work-b", [
      [3, 11, 2, 2, oc.shade], [4, 12, 2, 2, sk.base],
      [11, 10, 2, 2, oc.shade], [10, 11, 2, 2, sk.base]
    ]);
    addGroup(svg, "sprite-arms pose-arms-sleep", [
      [3, 11, 4, 2, oc.shade], [9, 11, 4, 2, oc.shade], [6, 12, 4, 1, sk.base]
    ]);

    const head = [];
    if (app.hairStyle === "long") head.push([3, 3, 10, 9, hc.shade]);
    else if (app.hairStyle === "bob") head.push([3, 3, 10, 7, hc.shade]);
    head.push(
      [4, 2, 8, 7, OUTLINE], [5, 3, 6, 5, sk.base], [5, 7, 6, 1, sk.shade],
      [4, 5, 1, 2, sk.shade], [11, 5, 1, 2, sk.shade],
      [5, 6, 1, 1, sk.blush], [10, 6, 1, 1, sk.blush]
    );
    const hairMap = {
      short: [[4, 1, 8, 2, hc.base], [4, 3, 2, 1, hc.shade], [10, 3, 2, 1, hc.shade]],
      spiky: [[4, 2, 8, 2, hc.base], [4, 1, 2, 1, hc.base], [7, 0, 2, 2, hc.base], [10, 1, 2, 1, hc.shade]],
      parted: [[4, 1, 8, 2, hc.base], [4, 3, 4, 1, hc.base], [9, 3, 3, 1, hc.shade]],
      bob: [[4, 1, 8, 2, hc.base], [3, 3, 2, 5, hc.base], [11, 3, 2, 5, hc.base]],
      curly: [[3, 1, 10, 2, hc.base], [4, 0, 8, 1, hc.shade], [3, 3, 2, 2, hc.shade], [11, 3, 2, 2, hc.shade]],
      bun: [[6, 0, 4, 2, hc.shade], [4, 2, 8, 2, hc.base]],
      long: [[4, 1, 8, 2, hc.base], [3, 3, 2, 7, hc.base], [11, 3, 2, 7, hc.base]],
      bald: [[6, 2, 4, 1, sk.base]]
    };
    const headG = addGroup(svg, "sprite-head", head.concat(hairMap[app.hairStyle] || []));
    addGroup(headG, "pose-eyes-open", [[6, 5, 1, 1, app.eyeColor], [9, 5, 1, 1, app.eyeColor]]);
    addGroup(headG, "pose-eyes-sleep", [
      [5, 5, 6, 1, sk.shade], [6, 6, 2, 1, OUTLINE], [9, 6, 2, 1, OUTLINE]
    ]);

    const accMap = {
      glasses: [[5, 5, 2, 1, "#93c5fd"], [9, 5, 2, 1, "#93c5fd"], [7, 5, 2, 1, "#475569"]],
      headphones: [[3, 4, 1, 3, accent], [12, 4, 1, 3, accent], [4, 1, 8, 1, "#334155"]],
      beanie: [[4, 1, 8, 2, accent], [5, 0, 6, 1, accent], [4, 3, 8, 1, "#1e293b"]],
      cap: [[4, 1, 8, 2, accent], [4, 3, 10, 1, SHOE]],
      visor: [[5, 4, 6, 2, accent], [6, 4, 4, 1, "#e0f2fe"]],
      headset: [[3, 4, 1, 3, "#cbd5e1"], [4, 7, 3, 1, accent]]
    };
    if (accMap[app.accessory]) addRects(headG, accMap[app.accessory]);
    return svg;
  }

  function buildNorthSvg(app, accent) {
    const svg = makeSvg(16, "office-sprite-svg dir-layer dir-north", "north");
    const hc = app.hairColor;
    const oc = app.outfitColor;
    const sk = app.skin;

    addFrontBackLegs(svg, app.pants);

    addGroup(svg, "sprite-arms pose-arms-idle", [
      [3, 10, 1, 2, oc.shade], [3, 12, 1, 1, sk.shade],
      [12, 10, 1, 2, oc.shade], [12, 12, 1, 1, sk.shade]
    ]);
    addGroup(svg, "sprite-arms pose-arms-work-a", [
      [2, 8, 2, 3, oc.base], [2, 7, 2, 1, sk.base],
      [12, 9, 2, 3, oc.shade], [12, 8, 2, 1, sk.base]
    ]);
    addGroup(svg, "sprite-arms pose-arms-work-b", [
      [2, 9, 2, 3, oc.shade], [2, 8, 2, 1, sk.base],
      [12, 8, 2, 3, oc.base], [12, 7, 2, 1, sk.base]
    ]);
    addGroup(svg, "sprite-arms pose-arms-sleep", [
      [3, 10, 2, 2, oc.shade], [11, 10, 2, 2, oc.shade]
    ]);

    const torso = [[3, 9, 10, 4, OUTLINE], [4, 9, 8, 4, oc.base], [4, 12, 8, 1, oc.shade]];
    if (app.outfitStyle === "hoodie") torso.push([5, 9, 6, 2, oc.shade], [6, 9, 4, 1, oc.trim]);
    else if (app.outfitStyle === "sweater") torso.push([4, 10, 8, 1, oc.trim]);
    else if (app.outfitStyle === "vest") torso.push([4, 9, 2, 4, "#e2e8f0"], [10, 9, 2, 4, "#e2e8f0"], [6, 9, 4, 4, oc.base]);
    if (app.accessory === "scarf") torso.push([4, 8, 8, 2, accent], [5, 10, 2, 2, accent]);
    addGroup(svg, "sprite-torso", torso);

    const head = [[4, 2, 8, 7, OUTLINE], [4, 5, 1, 2, sk.shade], [11, 5, 1, 2, sk.shade], [6, 8, 4, 1, sk.shade]];
    const backHair = {
      short: [[4, 1, 8, 5, hc.base], [4, 6, 8, 2, hc.shade]],
      spiky: [[4, 2, 8, 4, hc.base], [4, 1, 2, 1, hc.base], [7, 0, 2, 2, hc.base], [10, 1, 2, 1, hc.shade], [4, 6, 8, 2, hc.shade]],
      parted: [[4, 1, 8, 5, hc.base], [4, 6, 8, 2, hc.shade]],
      bob: [[4, 1, 8, 2, hc.base], [3, 3, 10, 5, hc.base], [3, 8, 10, 2, hc.shade]],
      curly: [[4, 0, 8, 1, hc.shade], [3, 1, 10, 5, hc.base], [3, 6, 10, 2, hc.shade]],
      bun: [[6, 0, 4, 2, hc.shade], [4, 2, 8, 4, hc.base], [4, 6, 8, 2, hc.shade]],
      long: [[4, 1, 8, 2, hc.base], [3, 3, 10, 7, hc.base], [3, 10, 10, 2, hc.shade]],
      bald: [[5, 3, 6, 5, sk.base], [5, 7, 6, 1, sk.shade]]
    };
    const headG = addGroup(svg, "sprite-head", head.concat(backHair[app.hairStyle] || []));
    addGroup(headG, "pose-eyes-sleep", [[4, 8, 8, 2, hc.shade, 0.5]]);

    const accBack = {
      headphones: [[3, 4, 1, 3, accent], [12, 4, 1, 3, accent], [4, 1, 8, 1, "#334155"]],
      beanie: [[4, 1, 8, 2, accent], [5, 0, 6, 1, accent], [4, 3, 8, 1, "#1e293b"]],
      cap: [[4, 1, 8, 2, accent], [6, 3, 4, 1, SHOE]],
      headset: [[3, 4, 1, 3, "#cbd5e1"], [4, 1, 8, 1, "#475569"]]
    };
    if (accBack[app.accessory]) addRects(headG, accBack[app.accessory]);
    return svg;
  }

  function buildSideSvg(app, accent, dir) {
    const flipW = dir === "west" ? 16 : 0;
    const svg = makeSvg(16, "office-sprite-svg dir-layer dir-" + dir, dir);
    const hc = app.hairColor;
    const oc = app.outfitColor;
    const sk = app.skin;

    addGroup(svg, "sprite-legs pose-legs-idle", [[7, 13, 2, 2, app.pants], [7, 15, 3, 1, SHOE]], flipW);
    addGroup(svg, "sprite-legs pose-legs-walk-a", [
      [5, 13, 2, 2, app.pants], [5, 15, 2, 1, SHOE],
      [9, 13, 2, 2, app.pants], [9, 15, 3, 1, SHOE]
    ], flipW);
    addGroup(svg, "sprite-legs pose-legs-walk-b", [
      [6, 13, 2, 2, app.pants], [6, 15, 2, 1, SHOE],
      [8, 13, 2, 1, app.pants], [8, 14, 3, 1, SHOE]
    ], flipW);

    const torso = [[5, 9, 6, 4, OUTLINE], [6, 9, 4, 4, oc.base], [6, 12, 4, 1, oc.shade]];
    if (app.outfitStyle === "sweater") torso.push([6, 10, 4, 1, oc.trim]);
    else if (app.outfitStyle === "blazer") torso.push([9, 9, 1, 3, "#e2e8f0"]);
    else if (app.outfitStyle === "hoodie") torso.push([5, 9, 2, 2, oc.shade]);
    torso.push([9, 10, 1, 2, accent]);
    if (app.accessory === "tie") torso.push([10, 9, 1, 3, accent]);
    if (app.accessory === "scarf") torso.push([5, 8, 6, 2, accent], [4, 9, 2, 3, accent]);
    addGroup(svg, "sprite-torso", torso, flipW);

    addGroup(svg, "sprite-arms pose-arms-idle", [[7, 10, 2, 2, oc.shade], [7, 12, 2, 1, sk.base]], flipW);
    addGroup(svg, "sprite-arms pose-arms-work-a", [
      [8, 10, 4, 1, oc.base], [12, 10, 2, 1, sk.base], [11, 11, 2, 1, sk.shade]
    ], flipW);
    addGroup(svg, "sprite-arms pose-arms-work-b", [
      [8, 11, 4, 1, oc.base], [12, 11, 2, 1, sk.base], [11, 10, 2, 1, sk.shade]
    ], flipW);
    addGroup(svg, "sprite-arms pose-arms-sleep", [
      [8, 11, 3, 2, oc.shade], [11, 12, 2, 1, sk.base]
    ], flipW);

    const head = [
      [5, 2, 7, 7, OUTLINE], [6, 3, 5, 5, sk.base], [6, 7, 5, 1, sk.shade],
      [11, 5, 1, 1, sk.base], [6, 5, 1, 2, sk.shade], [8, 6, 1, 1, sk.blush]
    ];
    const sideHair = {
      short: [[5, 1, 7, 2, hc.base], [4, 2, 3, 4, hc.shade]],
      spiky: [[5, 2, 7, 2, hc.base], [5, 1, 2, 1, hc.base], [8, 0, 2, 2, hc.base], [4, 2, 2, 4, hc.shade]],
      parted: [[5, 1, 7, 2, hc.base], [9, 3, 3, 1, hc.base], [4, 2, 3, 4, hc.shade]],
      bob: [[5, 1, 7, 2, hc.base], [4, 2, 4, 6, hc.base], [4, 7, 3, 2, hc.shade]],
      curly: [[5, 0, 6, 1, hc.shade], [4, 1, 8, 2, hc.base], [3, 2, 4, 5, hc.shade]],
      bun: [[3, 1, 3, 3, hc.shade], [5, 1, 7, 2, hc.base], [4, 2, 3, 4, hc.shade]],
      long: [[5, 1, 7, 2, hc.base], [3, 2, 4, 9, hc.base], [3, 10, 3, 2, hc.shade]],
      bald: [[7, 2, 3, 1, sk.base]]
    };
    const headG = addGroup(svg, "sprite-head", head.concat(sideHair[app.hairStyle] || []), flipW);
    addGroup(headG, "pose-eyes-open", [[9, 5, 1, 1, app.eyeColor]], flipW);
    addGroup(headG, "pose-eyes-sleep", [[8, 5, 3, 1, sk.shade], [9, 6, 2, 1, OUTLINE]], flipW);

    const accSide = {
      glasses: [[9, 5, 2, 1, "#93c5fd"], [7, 5, 2, 1, "#475569"]],
      headphones: [[6, 1, 3, 1, "#334155"], [6, 4, 2, 3, accent]],
      beanie: [[5, 1, 7, 2, accent], [6, 0, 5, 1, accent], [5, 3, 7, 1, "#1e293b"]],
      cap: [[5, 1, 7, 2, accent], [5, 3, 9, 1, SHOE]],
      visor: [[8, 4, 4, 2, accent], [9, 4, 3, 1, "#e0f2fe"]],
      headset: [[6, 4, 2, 3, "#cbd5e1"], [8, 7, 3, 1, accent]]
    };
    if (accSide[app.accessory]) addRects(headG, accSide[app.accessory], flipW);
    return svg;
  }

  function createDirectionalSprite(node, accentColor) {
    const app = buildAppearance(node);
    const accent = accentColor || app.accent || "#60a5fa";
    const wrap = document.createElement("div");
    wrap.className = "office-dir-sprite";
    wrap.setAttribute("data-dir", "south");
    wrap.setAttribute("data-pose", "idle");
    wrap.appendChild(buildSouthSvg(app, accent));
    wrap.appendChild(buildNorthSvg(app, accent));
    wrap.appendChild(buildSideSvg(app, accent, "east"));
    wrap.appendChild(buildSideSvg(app, accent, "west"));
    return wrap;
  }

  function createCoordinatorAvatar() {
    const img = document.createElement("img");
    img.className = "office-coordinator-img";
    img.src = "/static/favicon.svg";
    img.alt = "";
    img.draggable = false;
    img.setAttribute("aria-hidden", "true");
    return img;
  }

  function createPeerExecSprite() {
    const svg = makeSvg(18, "office-sprite-svg");
    addRects(svg, [
      [5, 1, 8, 2, "#38bdf8"], [4, 3, 10, 2, "#1e293b"],
      [3, 5, 1, 3, "#60a5fa"], [14, 5, 1, 3, "#60a5fa"],
      [4, 4, 10, 6, SHOE], [5, 5, 8, 4, "#ffd8a8"],
      [6, 6, 2, 1, SHOE], [10, 6, 2, 1, SHOE],
      [6, 6, 1, 1, "#38bdf8"], [10, 6, 1, 1, "#38bdf8"],
      [3, 10, 12, 5, "#1e293b"], [6, 10, 6, 4, SHOE],
      [8, 10, 2, 4, "#60a5fa"], [4, 10, 2, 1, "#93c5fd"], [12, 10, 2, 1, "#93c5fd"],
      [5, 15, 3, 2, "#334155"], [10, 15, 3, 2, "#334155"],
      [5, 17, 3, 1, SHOE], [10, 17, 3, 1, SHOE]
    ]);
    return svg;
  }

  root.OfficeSprites = {
    createDirectionalSprite,
    createCoordinatorAvatar,
    createPeerExecSprite,
    buildAppearance,
    hashString,
    mulberry32
  };
})(typeof window !== "undefined" ? window : globalThis);
