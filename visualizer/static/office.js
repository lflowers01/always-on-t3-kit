(function () {
  "use strict";

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clamp(val, min, max) { return Math.max(min, Math.min(max, val)); }
  function hashString(str) { return window.OfficeSprites.hashString(str); }
  function mulberry32(seed) { return window.OfficeSprites.mulberry32(seed); }
  function shortTitle(text, maxLen) {
    const s = String(text || "Untitled").trim();
    return s.length <= maxLen ? s : s.slice(0, maxLen - 1) + "\u2026";
  }
  function isIdleLikeStatus(status) { return status === "idle" || status === "completed"; }
  function setAgentTransform(rec, x, y) {
    rec.el.style.transform = "translate3d(" + x + "px, " + y + "px, 0)";
  }

  function createAgentSprite(node, accentColor) {
    if (window.OfficeSprites && typeof window.OfficeSprites.createDirectionalSprite === "function") {
      return window.OfficeSprites.createDirectionalSprite(node, accentColor);
    }
    const wrap = el("div", "office-dir-sprite");
    wrap.setAttribute("data-dir", "south");
    wrap.setAttribute("data-pose", "idle");
    return wrap;
  }

  function createCoordinatorSprite() {
    if (window.OfficeSprites && typeof window.OfficeSprites.createCoordinatorAvatar === "function") {
      return window.OfficeSprites.createCoordinatorAvatar();
    }
    const img = el("img", "office-coordinator-img");
    img.src = "/static/favicon.svg";
    img.alt = "";
    img.draggable = false;
    img.setAttribute("aria-hidden", "true");
    return img;
  }

  function createPeerExecSprite() {
    if (window.OfficeSprites && typeof window.OfficeSprites.createPeerExecSprite === "function") {
      return window.OfficeSprites.createPeerExecSprite();
    }
    return window.OfficeProps.svgEl("svg", { viewBox: "0 0 18 18", class: "office-sprite-svg", "shape-rendering": "crispEdges", "aria-hidden": "true" });
  }

  function renderFloorplanSvg(svg, layout, liveStats) {
    state.deskMonitors.clear();
    state.liveWbText = null;
    window.OfficeProps.renderFloorplanSvg(svg, layout, liveStats, {
      onLiveWb: function (t) { state.liveWbText = t; },
      onMonitor: function (nodeId, mon) { state.deskMonitors.set(nodeId, mon); }
    });
  }

  const STATUS_CUE = {
    running: { label: "..", cls: "status-running" },
    waiting: { label: "?", cls: "status-waiting" },
    idle: { label: "...", cls: "status-idle" },
    completed: { label: "...", cls: "status-idle" },
    failed: { label: "!", cls: "status-failed" },
    snoozed: { label: "z", cls: "status-snoozed" },
    settled: { label: "\u00b7", cls: "status-settled" }
  };

  const reducedMotionQuery = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  function isReducedMotion() { return Boolean(reducedMotionQuery && reducedMotionQuery.matches); }

  const state = {
    container: null, stageEl: null, worldEl: null, archSvg: null, interLayer: null,
    controlsEl: null, emptyEl: null, execMap: new Map(), deskMonitors: new Map(),
    liveWbText: null, agentMap: new Map(), reservedSlots: new Map(), sharedSlots: [],
    layout: null, archSignature: "", ctx: null, cam: { x: 0, y: 0, k: 1 }, hasFitted: false,
    pointers: new Map(), panning: false, dragMoved: false, panStart: { x: 0, y: 0, cx: 0, cy: 0 },
    pinchStart: null, rafId: 0, lastFrameTs: 0, observer: null, visBound: false
  };

  function clearSceneState() {
    state.agentMap.clear();
    state.reservedSlots.clear();
    state.sharedSlots = [];
    state.execMap.clear();
    state.deskMonitors.clear();
    state.liveWbText = null;
    state.archSignature = "";
  }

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
      state.cam.k = k;
      state.cam.x = vw / 2 - (ex.x + ex.w * 0.78) * k;
      state.cam.y = Math.max(48 - ex.y * k, vh * 0.42 - (ex.y + ex.h + 84) * k);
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
    const k = clamp(Math.max(state.cam.k, 0.95), 0.5, 1.6);
    state.cam.k = k;
    state.cam.x = vw / 2 - (ex.x + ex.w / 2) * k;
    state.cam.y = vh * 0.34 - (ex.y + ex.h / 2 + 24) * k;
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
          midX: (pts[0].x + pts[1].x) / 2, midY: (pts[0].y + pts[1].y) / 2,
          k: state.cam.k, cx: state.cam.x, cy: state.cam.y
        };
      }
    });

    stageEl.addEventListener("pointermove", function (ev) {
      if (!state.pointers.has(ev.pointerId)) return;
      state.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      if (state.pointers.size === 2 && state.pinchStart) {
        const pts = Array.from(state.pointers.values());
        const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
        const rect = stageEl.getBoundingClientRect();
        const nextK = clamp(state.pinchStart.k * (dist / Math.max(10, state.pinchStart.dist)), 0.2, 2.4);
        const ratio = nextK / state.pinchStart.k;
        state.cam.k = nextK;
        state.cam.x = ((pts[0].x + pts[1].x) / 2 - rect.left) - ((state.pinchStart.midX - rect.left) - state.pinchStart.cx) * ratio;
        state.cam.y = ((pts[0].y + pts[1].y) / 2 - rect.top) - ((state.pinchStart.midY - rect.top) - state.pinchStart.cy) * ratio;
        state.dragMoved = true;
        applyCamera();
        return;
      }
      if (state.panning) {
        if (ev.pointerType === "mouse" && (ev.buttons & 1) === 0) { endPointer(ev); return; }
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
        if (state.dragMoved) setTimeout(function () { state.dragMoved = false; }, 40);
      }
    }
    stageEl.addEventListener("pointerup", endPointer);
    stageEl.addEventListener("pointercancel", endPointer);
    stageEl.addEventListener("wheel", function (ev) {
      ev.preventDefault();
      zoomAt(ev.deltaY < 0 ? 1.12 : 1 / 1.12, ev.clientX, ev.clientY);
    }, { passive: false });
  }

  function bindNodePointerEvents(btn, rec, trackHover) {
    btn.addEventListener("click", function (ev) {
      if (state.dragMoved || !rec.node) return;
      ev.stopPropagation();
      if (state.ctx && typeof state.ctx.onSelectNode === "function") state.ctx.onSelectNode(rec.node.id);
    });
    btn.addEventListener("pointerenter", function (ev) {
      if (ev.pointerType === "touch" || !rec.node) return;
      if (trackHover) rec.hovered = true;
      if (state.ctx && typeof state.ctx.onHoverNode === "function") state.ctx.onHoverNode(rec.node, ev);
    });
    btn.addEventListener("pointermove", function (ev) {
      if (ev.pointerType === "touch" || !rec.node) return;
      if (state.ctx && typeof state.ctx.onHoverNode === "function") state.ctx.onHoverNode(rec.node, ev);
    });
    btn.addEventListener("pointerleave", function (ev) {
      if (ev.pointerType === "touch") return;
      if (trackHover) rec.hovered = false;
      if (state.ctx && typeof state.ctx.onLeaveNode === "function") state.ctx.onLeaveNode();
    });
  }

  function isContainerVisible(containerEl) {
    return Boolean(containerEl && containerEl.isConnected && !containerEl.classList.contains("hidden") && !document.hidden);
  }

  function stopLoop() {
    if (state.rafId) { cancelAnimationFrame(state.rafId); state.rafId = 0; }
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
    clearSceneState();
    while (containerEl.firstChild) containerEl.removeChild(containerEl.firstChild);

    const stage = el("div", "office-stage");
    const world = el("div", "office-world");
    const archSvg = window.OfficeProps.svgEl("svg", { class: "office-arch-svg", "shape-rendering": "crispEdges", "aria-hidden": "true" });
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
      if (sp.sep) { controls.appendChild(el("span", "office-ctrl-sep")); continue; }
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
    state.stageEl = stage; state.worldEl = world; state.archSvg = archSvg;
    state.interLayer = interLayer; state.controlsEl = controls; state.emptyEl = empty;
    attachVisibilityObserver(containerEl);
  }

  function renderExecutiveHotspots(layout, ctx) {
    const activeKeys = new Set();
    for (let i = 0; i < layout.execSuite.specs.length; i++) {
      const sp = layout.execSuite.specs[i];
      const isCoord = sp.kind === "local";
      const node = sp.node;
      const name = (node && node.title) ? shortTitle(node.title, 20) : sp.label;
      activeKeys.add(sp.kind);

      let rec = state.execMap.get(sp.kind);
      const ex = layout.execSuite;
      const homeDest = {
        slotId: "exec:" + sp.kind,
        kind: "exec",
        zoneKey: "exec",
        pt: { x: sp.cx, y: sp.cy },
        facing: "south",
        pose: "idle",
        doorAxis: "h",
        doorPt: { x: ex.doorX, y: ex.y + ex.h - 32 },
        exitPt: { x: ex.doorX, y: layout.mainCorridorY }
      };
      if (!rec) {
        const stationBtn = el("button", "office-exec-station" + (isCoord ? "" : " is-peer"));
        stationBtn.type = "button";
        const tag = el("span", "office-exec-tag", name);
        stationBtn.appendChild(tag);
        const btn = el("button", "office-exec-hit" + (isCoord ? "" : " is-peer"));
        btn.type = "button";
        const avBox = el("div", "office-exec-avatar-box");
        avBox.appendChild(isCoord ? createCoordinatorSprite() : createPeerExecSprite());
        const execMug = el("span", "office-exec-mug");
        execMug.setAttribute("aria-hidden", "true");
        execMug.appendChild(el("span", "office-steam-dot"));
        avBox.appendChild(execMug);
        const execBoard = el("span", "office-exec-board");
        execBoard.setAttribute("aria-hidden", "true");
        avBox.appendChild(execBoard);
        btn.appendChild(avBox);
        rec = {
          el: btn, stationEl: stationBtn, tagEl: tag, node: node, kind: sp.kind, homeDest: homeDest,
          x: sp.cx, y: sp.cy, phase: "desk", path: [], segStart: { x: sp.cx, y: sp.cy },
          segTarget: { x: sp.cx, y: sp.cy }, segDur: 1, timer: 0,
          duration: 30 + (hashString(sp.kind + ":exec") % 14), hovered: false
        };
        bindNodePointerEvents(stationBtn, rec, false);
        bindNodePointerEvents(btn, rec, true);
        state.interLayer.appendChild(stationBtn);
        state.interLayer.appendChild(btn);
        state.execMap.set(sp.kind, rec);
      }
      rec.node = node; rec.homeDest = homeDest;
      rec.stationEl.style.transform = "translate3d(" + Math.round(sp.cx) + "px, " + Math.round(sp.cy) + "px, 0)";
      if (rec.phase === "desk" || isReducedMotion()) {
        rec.x = sp.cx; rec.y = sp.cy; rec.path = []; rec.phase = "desk";
        rec.el.classList.remove("is-roaming", "is-exec-checkin");
        rec.el.style.transform = "translate3d(" + Math.round(rec.x) + "px, " + Math.round(rec.y) + "px, 0)";
      }
      const isRunning = Boolean(node && node.status === "running");
      const isSel = Boolean(node && ctx.selectedId === node.id);
      rec.el.classList.toggle("is-exec-working", isRunning && rec.phase === "desk");
      rec.el.classList.toggle("is-exec-sipping", !isRunning && rec.phase === "desk");
      rec.el.classList.toggle("is-selected", isSel);
      rec.stationEl.classList.toggle("is-selected", isSel);
      rec.el.disabled = !node; rec.stationEl.disabled = !node;
      rec.tagEl.textContent = name;
      if (node) {
        const aria = name + " (" + node.status + ")";
        rec.el.setAttribute("aria-label", aria);
        rec.stationEl.setAttribute("aria-label", aria + " station");
      } else {
        rec.el.removeAttribute("aria-label");
        rec.stationEl.removeAttribute("aria-label");
      }
      if (rec.stationEl.parentNode !== state.interLayer) state.interLayer.appendChild(rec.stationEl);
      if (rec.el.parentNode !== state.interLayer) state.interLayer.appendChild(rec.el);
    }
    state.execMap.forEach(function (rec, key) {
      if (!activeKeys.has(key)) {
        if (rec.stationEl && rec.stationEl.parentNode) rec.stationEl.parentNode.removeChild(rec.stationEl);
        if (rec.el && rec.el.parentNode) rec.el.parentNode.removeChild(rec.el);
        state.execMap.delete(key);
      }
    });
  }

  function setSpriteDirPose(rec, dir, pose) {
    if (!rec || !rec.spriteEl) return;
    if (dir && rec.dir !== dir) { rec.dir = dir; rec.spriteEl.setAttribute("data-dir", dir); }
    if (pose && rec.pose !== pose) { rec.pose = pose; rec.spriteEl.setAttribute("data-pose", pose); }
  }

  function setSeatAndBreakClasses(rec, seated, breakMode) {
    rec.el.classList.toggle("is-seated", Boolean(seated));
    rec.el.classList.toggle("is-drinking", breakMode === "drink");
    rec.el.classList.toggle("is-eating", breakMode === "eat");
  }

  function dirBetween(fromPt, toPt) {
    const dx = toPt.x - fromPt.x, dy = toPt.y - fromPt.y;
    if (Math.abs(dx) >= Math.abs(dy)) return dx < 0 ? "west" : "east";
    return dy < 0 ? "north" : "south";
  }

  function facingForDest(dest) {
    if (dest && dest.facing) return dest.facing;
    const kind = dest && dest.kind ? dest.kind : dest;
    if (kind === "printer") return "west";
    if (kind === "coffee") return "east";
    return "north";
  }

  function releaseSlot(rec) {
    if (rec && rec.reservedSlotId) {
      if (state.reservedSlots.get(rec.reservedSlotId) === rec.node.id) state.reservedSlots.delete(rec.reservedSlotId);
      rec.reservedSlotId = null;
    }
  }

  function reserveFreeSharedSlot(agentId, homeZoneKey) {
    const slots = state.sharedSlots || [];
    const free = [];
    let totalWeight = 0;
    for (let i = 0; i < slots.length; i++) {
      const slot = slots[i];
      if (state.reservedSlots.has(slot.slotId)) continue;
      if (slot.kind === "zone-visit" && homeZoneKey && slot.zoneKey === homeZoneKey) continue;
      const w = Math.max(1, Number(slot.weight) || 1);
      free.push({ slot: slot, w: w });
      totalWeight += w;
    }
    if (free.length === 0) return null;
    let pick = (hashString(agentId + ":" + Math.floor(performance.now() / 3000)) % totalWeight);
    for (let i = 0; i < free.length; i++) {
      pick -= free[i].w;
      if (pick < 0) {
        state.reservedSlots.set(free[i].slot.slotId, agentId);
        return free[i].slot;
      }
    }
    state.reservedSlots.set(free[0].slot.slotId, agentId);
    return free[0].slot;
  }

  function createOrUpdateAgent(deskObj, layout, ctx, topologyChanged) {
    const agentNode = deskObj.node;
    let rec = state.agentMap.get(agentNode.id);
    const isSub = agentNode.kind === "subagent";
    const isIdle = isIdleLikeStatus(agentNode.status);
    const isDimmed = Boolean(agentNode.snoozed || agentNode.settled || agentNode.status === "snoozed" || agentNode.status === "settled");
    const isStanding = Boolean(deskObj.isStanding);
    const isSleeping = isIdle && !isStanding && (hashString(agentNode.id + ":rest") % 2 === 0);
    const homeDest = window.OfficeLayout.buildHomeDestination(agentNode, deskObj, layout);
    const homePt = homeDest.pt;
    const isNew = !rec;

    if (!rec) {
      const btn = el("button", "office-agent");
      btn.type = "button";
      btn.dataset.nodeId = agentNode.id;
      const label = el("span", "office-agent-label");
      btn.appendChild(label);

      const spriteShell = el("div", "office-sprite-shell");
      spriteShell.appendChild(el("span", "office-sprite-shadow"));
      const spriteEl = createAgentSprite(agentNode, agentNode.project_color);
      spriteShell.appendChild(spriteEl);
      spriteShell.appendChild(el("span", "office-chair-back"));

      const mugEl = el("span", "office-break-mug");
      mugEl.setAttribute("aria-hidden", "true");
      mugEl.appendChild(el("span", "office-steam-dot"));
      mugEl.appendChild(el("span", "office-steam-dot"));
      spriteShell.appendChild(mugEl);

      const snackEl = el("span", "office-break-snack");
      snackEl.setAttribute("aria-hidden", "true");
      spriteShell.appendChild(snackEl);

      const idleBubble = el("span", "office-idle-bubble");
      idleBubble.setAttribute("aria-hidden", "true");
      for (let d = 0; d < 3; d++) idleBubble.appendChild(el("span", "office-idle-dot"));
      spriteShell.appendChild(idleBubble);

      const zzzEl = el("span", "office-zzz");
      zzzEl.setAttribute("aria-hidden", "true");
      ["z", "z", "Z"].forEach(function (ch) { zzzEl.appendChild(el("span", "office-zzz-char", ch)); });
      spriteShell.appendChild(zzzEl);

      const cue = el("span", "office-status-cue");
      spriteShell.appendChild(cue);
      btn.appendChild(spriteShell);

      const rng = mulberry32(hashString(agentNode.id + ":anim"));
      rec = {
        el: btn, spriteEl: spriteEl, cueEl: cue, labelEl: label, node: agentNode, zone: deskObj.zone,
        isStanding: isStanding, homePt: homePt, homeDest: homeDest, currentDest: homeDest,
        reservedSlotId: null, path: [], segStart: { x: homePt.x, y: homePt.y }, segTarget: { x: homePt.x, y: homePt.y },
        segDur: 1, x: homePt.x, y: homePt.y, phase: "desk", dir: "", pose: "", isSleeping: isSleeping, trail: [],
        timer: rng() * 14, duration: 22 + rng() * 18, hopSeed: 6 + rng() * 6, hovered: false
      };
      bindNodePointerEvents(btn, rec, true);
      state.interLayer.appendChild(btn);
      state.agentMap.set(agentNode.id, rec);
    } else {
      rec.node = agentNode; rec.zone = deskObj.zone; rec.isStanding = isStanding;
      rec.homePt = homePt; rec.homeDest = homeDest; rec.isSleeping = isSleeping;
      if (rec.el.parentNode !== state.interLayer) state.interLayer.appendChild(rec.el);
    }

    rec.el.classList.toggle("is-subagent", isSub);
    rec.el.classList.toggle("is-idle", isIdle);
    rec.el.classList.toggle("is-sleeping", isSleeping && rec.phase === "desk");
    rec.el.classList.toggle("is-dimmed", isDimmed);
    rec.el.classList.toggle("is-selected", ctx.selectedId === agentNode.id);

    const cueInfo = STATUS_CUE[agentNode.status] || STATUS_CUE.idle;
    rec.cueEl.className = "office-status-cue " + cueInfo.cls;
    rec.cueEl.textContent = cueInfo.label;
    rec.labelEl.textContent = shortTitle(agentNode.title || agentNode.raw_id, 22);
    rec.el.setAttribute("aria-label", (agentNode.title || agentNode.id) + " (" + (isIdle ? "idle" : agentNode.status) + ")");

    if (!isNew && !topologyChanged && !isReducedMotion() && agentNode.status === "running" && rec.phase !== "desk") {
      releaseSlot(rec);
      rec.el.classList.remove("is-sleeping");
      if (rec.phase !== "rush-back") {
        let rushPath = [];
        if (rec.phase === "walk-back" && rec.segTarget) {
          rushPath = [rec.segTarget].concat(rec.path);
        } else if (rec.phase === "walk-out" && rec.trail && rec.trail.length > 0) {
          rushPath = rec.trail.slice().reverse();
        } else if (rec.phase === "visit" && state.layout) {
          const fromDest = rec.currentDest || homeDest;
          rushPath = window.OfficeLayout.buildAislePath(fromDest, homeDest, state.layout);
        }
        const lastPt = rushPath.length > 0 ? rushPath[rushPath.length - 1] : null;
        const endsAtHome = Boolean(lastPt && Math.hypot(lastPt.x - homePt.x, lastPt.y - homePt.y) <= 2.5);
        const pathValid = endsAtHome && state.layout && !window.OfficeLayout.pathHitsAnyWall({ x: rec.x, y: rec.y }, rushPath, state.layout.walls, 0);
        if (pathValid) {
          rec.path = rushPath;
          rec.currentDest = homeDest;
          rec.phase = "rush-back";
          rec.el.classList.add("is-rushing");
          startNextSegment(rec, 1.9);
          return;
        }
      } else {
        return;
      }
    }
    if (topologyChanged || !isIdle || isReducedMotion() || isNew || rec.phase === "desk") {
      releaseSlot(rec);
      rec.x = homePt.x; rec.y = homePt.y; rec.path = []; rec.trail = []; rec.phase = "desk"; rec.currentDest = homeDest;
      rec.el.classList.remove("is-rushing");
      setSeatAndBreakClasses(rec, !isStanding, null);
      setSpriteDirPose(rec, "north", agentNode.status === "running" ? "work-a" : (isSleeping ? "sleep" : "idle"));
      setAgentTransform(rec, Math.round(rec.x), Math.round(rec.y));
    }
  }

  function startNextSegment(rec, speedMult) {
    const nextPt = rec.path.shift();
    rec.segStart = { x: rec.x, y: rec.y };
    rec.segTarget = nextPt;
    const speed = 128 * (speedMult || 1);
    rec.segDur = Math.max(speedMult > 1 ? 0.14 : 0.28, Math.hypot(nextPt.x - rec.x, nextPt.y - rec.y) / speed);
    rec.timer = 0;
    setSeatAndBreakClasses(rec, false, null);
    setSpriteDirPose(rec, dirBetween(rec.segStart, nextPt), "walk-a");
  }

  function tick(ts) {
    if (!isContainerVisible(state.container)) { stopLoop(); return; }
    const elapsedMs = state.lastFrameTs ? (ts - state.lastFrameTs) : 34;
    if (elapsedMs < 34) { state.rafId = requestAnimationFrame(tick); return; }
    const dt = Math.min(0.08, Math.max(0.001, elapsedMs / 1000));
    state.lastFrameTs = ts;
    const reduced = isReducedMotion();
    let anyAnimating = false;
    const mobileRecs = [];
    const visitingRecs = [];

    state.agentMap.forEach(function (rec) {
      if (!rec.el || !rec.el.isConnected) return;
      const st = rec.node.status;
      const isIdle = isIdleLikeStatus(st);

      if (reduced) {
        setSeatAndBreakClasses(rec, !rec.isStanding, null);
        setSpriteDirPose(rec, "north", rec.isSleeping ? "sleep" : (st === "running" ? "work-a" : "idle"));
        setAgentTransform(rec, Math.round(rec.x), Math.round(rec.y));
        return;
      }
      if (st === "running") {
        anyAnimating = true;
        if (rec.phase === "rush-back") {
          rec.timer += dt;
          const t = Math.min(1, rec.timer / Math.max(0.12, rec.segDur));
          rec.x = rec.segStart.x + (rec.segTarget.x - rec.segStart.x) * t;
          rec.y = rec.segStart.y + (rec.segTarget.y - rec.segStart.y) * t;
          setSpriteDirPose(rec, rec.dir, Math.floor(ts / 90 + rec.hopSeed) % 2 === 0 ? "walk-a" : "walk-b");
          mobileRecs.push(rec);
          if (t >= 1) {
            rec.x = rec.segTarget.x; rec.y = rec.segTarget.y;
            if (rec.path.length > 0) {
              startNextSegment(rec, 1.9);
            } else {
              rec.x = rec.homePt.x; rec.y = rec.homePt.y; rec.trail = []; rec.phase = "desk"; rec.timer = 0;
              rec.el.classList.remove("is-rushing");
              setSeatAndBreakClasses(rec, !rec.isStanding, null);
              setSpriteDirPose(rec, "north", "work-a");
              setAgentTransform(rec, Math.round(rec.x), Math.round(rec.y));
            }
          }
          return;
        }
        setSeatAndBreakClasses(rec, !rec.isStanding, null);
        setSpriteDirPose(rec, "north", Math.floor(ts / 260 + rec.hopSeed) % 2 === 0 ? "work-a" : "work-b");
        const bob = rec.hovered ? 0 : Math.abs(Math.sin(ts * 0.01 + rec.hopSeed)) * -1.5;
        setAgentTransform(rec, Math.round(rec.x), (rec.y + bob).toFixed(1));
        return;
      }
      if (st === "waiting") {
        anyAnimating = true;
        setSeatAndBreakClasses(rec, !rec.isStanding, null);
        const bob = rec.hovered ? 0 : Math.sin(ts * 0.0042 + rec.hopSeed) * 1.2;
        setSpriteDirPose(rec, "north", "idle");
        setAgentTransform(rec, Math.round(rec.x), (rec.y + bob).toFixed(1));
        return;
      }
      if (!isIdle) {
        setSeatAndBreakClasses(rec, !rec.isStanding, null);
        setSpriteDirPose(rec, "north", "idle");
        setAgentTransform(rec, Math.round(rec.x), Math.round(rec.y));
        return;
      }

      anyAnimating = true;
      if (rec.hovered) { setAgentTransform(rec, Math.round(rec.x), Math.round(rec.y)); return; }

      rec.timer += dt;
      if (rec.phase === "desk") {
        rec.el.classList.toggle("is-sleeping", rec.isSleeping);
        setSeatAndBreakClasses(rec, !rec.isStanding, null);
        setSpriteDirPose(rec, "north", rec.isSleeping ? "sleep" : "idle");
        setAgentTransform(rec, Math.round(rec.x), Math.round(rec.y));
        if (rec.timer >= rec.duration && state.layout) {
          const slot = reserveFreeSharedSlot(rec.node.id, rec.zone ? rec.zone.key : null);
          if (slot) {
            const candPath = window.OfficeLayout.buildAislePath(rec.homeDest, slot, state.layout);
            const pathBlocked = window.OfficeLayout.pathHitsAnyWall(rec.homeDest.pt, candPath, state.layout.walls, 0);
            if (candPath.length > 0 && !pathBlocked) {
              rec.reservedSlotId = slot.slotId; rec.path = candPath; rec.currentDest = slot;
              rec.trail = [{ x: rec.homePt.x, y: rec.homePt.y }];
              rec.phase = "walk-out"; rec.el.classList.remove("is-sleeping");
              startNextSegment(rec);
            } else {
              if (state.reservedSlots.get(slot.slotId) === rec.node.id) state.reservedSlots.delete(slot.slotId);
              rec.reservedSlotId = null; rec.path = []; rec.currentDest = rec.homeDest; rec.timer = 0;
            }
          } else {
            rec.timer = 0;
            rec.duration = 16 + (hashString(rec.node.id + Math.floor(ts / 1000)) % 14);
          }
        }
      } else if (rec.phase === "visit") {
        const slot = rec.currentDest;
        const breakMode = (slot && slot.isBreakTable) ? ((hashString(rec.node.id + ":" + slot.slotId) % 2 === 0) ? "drink" : "eat") : null;
        setSeatAndBreakClasses(rec, Boolean(slot && slot.isSeat), breakMode);
        const basePose = (slot && slot.pose === "work-a") ? (Math.floor(ts / 480 + rec.hopSeed) % 2 === 0 ? "work-a" : "work-b") : "idle";
        setSpriteDirPose(rec, facingForDest(slot), basePose);
        mobileRecs.push(rec);
        visitingRecs.push(rec);
        if (rec.timer >= rec.duration && state.layout) {
          const fromDest = rec.currentDest || rec.homeDest;
          const candPath = window.OfficeLayout.buildAislePath(fromDest, rec.homeDest, state.layout);
          const pathBlocked = window.OfficeLayout.pathHitsAnyWall(fromDest.pt, candPath, state.layout.walls, 0);
          rec.currentDest = rec.homeDest;
          releaseSlot(rec);
          if (candPath.length > 0 && !pathBlocked) {
            rec.path = candPath; rec.phase = "walk-back"; startNextSegment(rec);
          } else {
            rec.x = rec.homePt.x; rec.y = rec.homePt.y; rec.path = []; rec.phase = "desk"; rec.timer = 0;
            rec.duration = 24 + (hashString(rec.node.id + "stay") % 18);
            setSeatAndBreakClasses(rec, !rec.isStanding, null);
          }
        }
      } else {
        const t = Math.min(1, rec.timer / Math.max(0.15, rec.segDur));
        rec.x = rec.segStart.x + (rec.segTarget.x - rec.segStart.x) * t;
        rec.y = rec.segStart.y + (rec.segTarget.y - rec.segStart.y) * t;
        setSpriteDirPose(rec, rec.dir, Math.floor(ts / 150 + rec.hopSeed) % 2 === 0 ? "walk-a" : "walk-b");
        mobileRecs.push(rec);
        if (t >= 1) {
          rec.x = rec.segTarget.x; rec.y = rec.segTarget.y;
          if (rec.phase === "walk-out" && rec.trail) rec.trail.push({ x: rec.x, y: rec.y });
          if (rec.path.length > 0) {
            startNextSegment(rec);
          } else if (rec.phase === "walk-out") {
            rec.phase = "visit"; rec.timer = 0; rec.duration = 5.0 + ((hashString(rec.node.id + "vis") % 30) / 10);
          } else {
            rec.x = rec.homePt.x; rec.y = rec.homePt.y;
            rec.phase = "desk"; rec.trail = []; rec.timer = 0; rec.duration = 24 + (hashString(rec.node.id + "desk") % 20);
            rec.el.classList.remove("is-rushing");
            rec.el.classList.toggle("is-sleeping", rec.isSleeping);
            setSeatAndBreakClasses(rec, !rec.isStanding, null);
            setSpriteDirPose(rec, "north", rec.isSleeping ? "sleep" : "idle");
          }
        }
      }
    });

    // Two idle agents visiting the same room area turn to face each other as if chatting
    for (let i = 0; i < visitingRecs.length; i++) {
      const a = visitingRecs[i];
      const aZone = a.currentDest ? a.currentDest.zoneKey : null;
      if (!aZone) continue;
      for (let j = i + 1; j < visitingRecs.length; j++) {
        const b = visitingRecs[j];
        if (!b.currentDest || b.currentDest.zoneKey !== aZone) continue;
        if (Math.hypot(b.x - a.x, b.y - a.y) <= 92) {
          setSpriteDirPose(a, dirBetween(a, b), "idle");
          setSpriteDirPose(b, dirBetween(b, a), "idle");
          break;
        }
      }
    }

    // Wall-clamped lightweight soft separation for walking/visiting agents
    const walls = state.layout ? state.layout.walls : null;
    for (let i = 0; i < mobileRecs.length; i++) {
      const a = mobileRecs[i];
      let ox = 0, oy = 0;
      for (let j = 0; j < mobileRecs.length; j++) {
        if (i === j) continue;
        const b = mobileRecs[j];
        const dx = a.x - b.x, dy = a.y - b.y, d = Math.hypot(dx, dy);
        if (d < 28) {
          const push = (28 - d) * 0.45;
          if (d > 0.5) { ox += (dx / d) * push; oy += (dy / d) * push; }
          else { ox += (i < j ? -10 : 10); }
        }
      }
      ox = clamp(ox, -14, 14);
      oy = clamp(oy, -14, 14);
      if (walls && (ox !== 0 || oy !== 0) && window.OfficeLayout.segmentHitsAnyWall(a.x, a.y, a.x + ox, a.y + oy, walls, 6)) {
        if (ox !== 0 && !window.OfficeLayout.segmentHitsAnyWall(a.x, a.y, a.x + ox, a.y, walls, 6)) oy = 0;
        else if (oy !== 0 && !window.OfficeLayout.segmentHitsAnyWall(a.x, a.y, a.x, a.y + oy, walls, 6)) ox = 0;
        else { ox = 0; oy = 0; }
      }
      const stepHop = a.phase === "rush-back"
        ? -Math.abs(Math.sin(ts * 0.024 + a.hopSeed)) * 4.4
        : ((a.phase === "walk-out" || a.phase === "walk-back") ? -Math.abs(Math.sin(ts * 0.015 + a.hopSeed)) * 3.8 : 0);
      setAgentTransform(a, (a.x + ox).toFixed(1), (a.y + oy + stepHop).toFixed(1));
    }

    // Subtle coordinator behavior: ~80%+ at desk working/sipping, occasional wall-safe check-in on an active worker
    state.execMap.forEach(function (rec) {
      if (!rec.el || !rec.el.isConnected || rec.kind !== "local" || !rec.node) return;
      if (reduced || !state.layout) {
        rec.x = rec.homeDest.pt.x; rec.y = rec.homeDest.pt.y; rec.path = []; rec.phase = "desk";
        rec.el.classList.remove("is-roaming", "is-exec-checkin");
        rec.el.style.transform = "translate3d(" + Math.round(rec.x) + "px, " + Math.round(rec.y) + "px, 0)";
        return;
      }
      anyAnimating = true;
      if (rec.hovered) { rec.el.style.transform = "translate3d(" + Math.round(rec.x) + "px, " + Math.round(rec.y) + "px, 0)"; return; }
      rec.timer += dt;
      if (rec.phase === "desk") {
        const isRunning = rec.node.status === "running";
        rec.el.classList.toggle("is-exec-working", isRunning);
        rec.el.classList.toggle("is-exec-sipping", !isRunning);
        rec.el.classList.remove("is-roaming", "is-exec-checkin");
        rec.el.style.transform = "translate3d(" + Math.round(rec.x) + "px, " + Math.round(rec.y) + "px, 0)";
        if (rec.timer >= rec.duration) {
          const runningDesks = state.layout.allDesks.filter(function (d) { return d.node && d.node.status === "running" && d.zone; });
          if (runningDesks.length > 0) {
            const target = runningDesks[hashString("coord:" + Math.floor(ts / 1000)) % runningDesks.length];
            const z = target.zone;
            const checkDest = {
              slotId: "checkin:" + target.node.id,
              kind: "checkin",
              zoneKey: z.key,
              pt: { x: z.doorX, y: clamp(target.y + 20, z.y + 50, z.y + z.h - 24) },
              facing: "east",
              pose: "idle",
              exitPt: { x: z.doorX, y: z.corridorY }
            };
            const candPath = window.OfficeLayout.buildAislePath(rec.homeDest, checkDest, state.layout);
            if (candPath.length > 0 && !window.OfficeLayout.pathHitsAnyWall(rec.homeDest.pt, candPath, state.layout.walls, 0)) {
              rec.checkDest = checkDest;
              rec.path = candPath;
              rec.phase = "walk-out";
              rec.el.classList.remove("is-exec-working", "is-exec-sipping");
              rec.el.classList.add("is-roaming");
              const nextPt = rec.path.shift();
              rec.segStart = { x: rec.x, y: rec.y }; rec.segTarget = nextPt;
              rec.segDur = Math.max(0.35, Math.hypot(nextPt.x - rec.x, nextPt.y - rec.y) / 118);
              rec.timer = 0;
              return;
            }
          }
          rec.timer = 0; rec.duration = 28 + (hashString("coord:" + Math.floor(ts / 1000)) % 14);
        }
      } else if (rec.phase === "checkin") {
        rec.el.classList.add("is-roaming", "is-exec-checkin");
        rec.el.style.transform = "translate3d(" + Math.round(rec.x) + "px, " + Math.round(rec.y) + "px, 0)";
        if (rec.timer >= rec.duration) {
          const fromDest = rec.checkDest || rec.homeDest;
          const backPath = window.OfficeLayout.buildAislePath(fromDest, rec.homeDest, state.layout);
          if (backPath.length > 0 && !window.OfficeLayout.pathHitsAnyWall(fromDest.pt, backPath, state.layout.walls, 0)) {
            rec.path = backPath; rec.phase = "walk-back"; rec.el.classList.remove("is-exec-checkin");
            const nextPt = rec.path.shift();
            rec.segStart = { x: rec.x, y: rec.y }; rec.segTarget = nextPt;
            rec.segDur = Math.max(0.35, Math.hypot(nextPt.x - rec.x, nextPt.y - rec.y) / 118);
            rec.timer = 0;
          } else {
            rec.x = rec.homeDest.pt.x; rec.y = rec.homeDest.pt.y; rec.phase = "desk"; rec.timer = 0;
            rec.el.classList.remove("is-roaming", "is-exec-checkin");
          }
        }
      } else {
        const t = Math.min(1, rec.timer / Math.max(0.2, rec.segDur));
        rec.x = rec.segStart.x + (rec.segTarget.x - rec.segStart.x) * t;
        rec.y = rec.segStart.y + (rec.segTarget.y - rec.segStart.y) * t;
        const hop = -Math.abs(Math.sin(ts * 0.013)) * 3.0;
        rec.el.style.transform = "translate3d(" + rec.x.toFixed(1) + "px, " + (rec.y + hop).toFixed(1) + "px, 0)";
        if (t >= 1) {
          rec.x = rec.segTarget.x; rec.y = rec.segTarget.y;
          if (rec.path.length > 0) {
            const nextPt = rec.path.shift();
            rec.segStart = { x: rec.x, y: rec.y }; rec.segTarget = nextPt;
            rec.segDur = Math.max(0.35, Math.hypot(nextPt.x - rec.x, nextPt.y - rec.y) / 118);
            rec.timer = 0;
          } else if (rec.phase === "walk-out") {
            rec.phase = "checkin"; rec.timer = 0; rec.duration = 5.0;
          } else {
            rec.phase = "desk"; rec.timer = 0; rec.duration = 32 + (hashString("coord:ret") % 14);
            rec.el.classList.remove("is-roaming", "is-exec-checkin");
          }
        }
      }
    });

    if (reduced || !anyAnimating) { stopLoop(); return; }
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
      if (projects[i].project_id && !projectMeta.has(projects[i].project_id)) projectMeta.set(projects[i].project_id, projects[i]);
    }

    const rootNodes = [], agentNodes = [];
    for (let i = 0; i < visibleNodes.length; i++) {
      const n = visibleNodes[i];
      if (n.kind === "root") {
        const nid = String(n.id || "");
        if (nid.indexOf("root:") === 0 || String(n.machine || "").toLowerCase() === "all") continue;
        rootNodes.push(n);
      } else if (n.kind === "thread" || n.kind === "subagent") {
        // Always despawn/remove settled threads & subagents from the live Office floor
        if (n.settled || n.status === "settled") continue;
        agentNodes.push(n);
      }
    }

    const hasAnyVisible = agentNodes.length > 0 || rootNodes.length > 0;
    state.emptyEl.classList.toggle("hidden", hasAnyVisible);
    state.stageEl.classList.toggle("hidden", !hasAnyVisible);
    state.controlsEl.classList.toggle("hidden", !hasAnyVisible);
    if (!hasAnyVisible) { stopLoop(); return; }

    const layout = window.OfficeLayout.computeFloorplanLayout(ctx, rootNodes, agentNodes, projectMeta);
    state.layout = layout;
    state.sharedSlots = layout.sharedSlots || [];
    state.worldEl.style.width = layout.worldW + "px";
    state.worldEl.style.height = layout.worldH + "px";

    let runningCnt = 0, waitingCnt = 0, idleCnt = 0;
    for (let i = 0; i < agentNodes.length; i++) {
      const st = agentNodes[i].status;
      if (st === "running") runningCnt++;
      else if (st === "waiting") waitingCnt++;
      else if (isIdleLikeStatus(st)) idleCnt++;
    }
    const liveStats = { running: runningCnt, waiting: waitingCnt, idle: idleCnt };

    const topoSig = String(ctx.activeMachine) + "|" + layout.worldW + "x" + layout.worldH + "|" +
      layout.allDesks.map(function (d) { return d.node.id + "@" + d.x + "," + d.y; }).join(",");
    const execSig = layout.execSuite.specs.map(function (s) { return s.kind + ":" + (s.node ? s.node.status : ""); }).join(",") +
      "|" + (layout.execLinks || []).map(function (l) { return l.active ? "1" : "0"; }).join("") +
      "|" + layout.allDesks.filter(function (d) { return d.isStanding; }).map(function (d) { return d.node.status === "running" ? "1" : "0"; }).join("");
    const zoneSig = (layout.showMachineBadges ? "1:" : "0:") + (layout.zones || []).map(function (z) { return z.key + "@" + (z.machine || ""); }).join(",");
    const sig = topoSig + "#" + execSig + "#" + zoneSig;
    const topologyChanged = state.topoSignature !== topoSig;
    state.topoSignature = topoSig;
    if (state.archSignature !== sig) {
      state.archSignature = sig;
      renderFloorplanSvg(state.archSvg, layout, liveStats);
    } else {
      if (state.liveWbText) state.liveWbText.textContent = "RUN:" + liveStats.running + " WAIT:" + liveStats.waiting + " IDLE:" + liveStats.idle;
      for (let i = 0; i < layout.allDesks.length; i++) {
        const d = layout.allDesks[i];
        const mon = state.deskMonitors.get(d.node.id);
        if (mon) {
          const active = d.node.status === "running";
          mon.screen.setAttribute("fill", active ? mon.accent : "#334155");
          mon.screen.setAttribute("class", active ? "office-monitor-active" : "");
          mon.line1.setAttribute("opacity", active ? "0.85" : "0");
          mon.line2.setAttribute("opacity", active ? "0.6" : "0");
        }
      }
    }

    if (topologyChanged) {
      state.execMap.forEach(function (rec) { rec.phase = "desk"; rec.path = []; });
    }
    renderExecutiveHotspots(layout, ctx);
    const activeIds = new Set();
    for (let i = 0; i < layout.allDesks.length; i++) {
      activeIds.add(layout.allDesks[i].node.id);
      createOrUpdateAgent(layout.allDesks[i], layout, ctx, topologyChanged);
    }
    state.agentMap.forEach(function (rec, id) {
      if (!activeIds.has(id)) {
        releaseSlot(rec);
        if (rec.el && rec.el.parentNode) rec.el.parentNode.removeChild(rec.el);
        state.agentMap.delete(id);
      }
    });

    if (!state.hasFitted && isContainerVisible(containerEl)) fitToViewport(true);
    else applyCamera();
    if (isContainerVisible(containerEl)) ensureLoop();
    else stopLoop();
  }

  function reset() {
    stopLoop();
    state.ctx = null; state.layout = null; state.hasFitted = false;
    state.cam = { x: 0, y: 0, k: 1 };
    state.pointers.clear(); state.panning = false; state.dragMoved = false; state.pinchStart = null;
    clearSceneState();
    if (state.container) while (state.container.firstChild) state.container.removeChild(state.container.firstChild);
    state.stageEl = null; state.worldEl = null; state.archSvg = null;
    state.interLayer = null; state.controlsEl = null; state.emptyEl = null;
  }

  function getFloorplanGeometry() { return window.OfficeLayout.getFloorplanGeometry(state.layout); }
  function validateAllPaths() { return window.OfficeLayout.validateAllPaths(state.layout, state.agentMap); }

  window.OfficeView = { render: render, reset: reset, getFloorplanGeometry: getFloorplanGeometry, validateAllPaths: validateAllPaths };
})();
