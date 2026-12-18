(function (root) {
  "use strict";

  function getProps() {
    return root.OfficeProps || {};
  }

  function hashString(str) {
    if (root.OfficeSprites && typeof root.OfficeSprites.hashString === "function") {
      return root.OfficeSprites.hashString(str);
    }
    let h = 2166136261 >>> 0;
    const s = String(str || "agent");
    for (let i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619) >>> 0;
    }
    return h >>> 0;
  }

  function normalizeMachineKey(machine) {
    const m = String(machine || "").toLowerCase();
    if (m === "peer" || m.indexOf("peer") !== -1 || m.indexOf("remote") !== -1) return "peer";
    return "local";
  }

  const MASTER_GOLD = "#d4a74a";

  function isCoordinatorZoneTitle(title) {
    const t = String(title || "").trim().toLowerCase();
    return t === "coordinator" || t === "lead";
  }

  function groupProjectAgents(agentNodes, projectMeta, rootIds) {
    const groups = new Map();
    let coordZoneKey = null;
    projectMeta.forEach(function (meta, k) {
      if (!coordZoneKey && meta && isCoordinatorZoneTitle(meta.title)) coordZoneKey = meta.id || k;
    });
    for (let i = 0; i < agentNodes.length; i++) {
      const n = agentNodes[i];
      const reportsToRoot = Boolean(n.parent_id && rootIds && rootIds.has(n.parent_id));
      let key = n.project_id || ((n.machine || "local") + ":unassigned");
      const meta0 = projectMeta.get(key) || {};
      const isCoord = isCoordinatorZoneTitle(n.project_title || meta0.title) || (reportsToRoot && !n.project_id);
      if (isCoord && coordZoneKey) key = coordZoneKey;
      else if (isCoord && !coordZoneKey) { key = "proj:coordinator"; coordZoneKey = key; }
      let g = groups.get(key);
      if (!g) {
        const meta = projectMeta.get(key) || {};
        const title = isCoord ? (n.project_title || meta.title || "Coordinator") : (n.project_title || meta.title || "General Workspace");
        g = {
          key: key,
          title: title,
          isCoordinatorZone: isCoord,
          machine: isCoord ? "local" : normalizeMachineKey(n.machine || meta.machine),
          color: isCoord ? MASTER_GOLD : (n.project_color || meta.color || "#60a5fa"),
          badge: isCoord ? "CO" : (n.project_badge || meta.badge || ""),
          threads: [],
          subagents: []
        };
        groups.set(key, g);
      }
      if (n.kind === "subagent") g.subagents.push(n);
      else g.threads.push(n);
    }
    return Array.from(groups.values()).sort(function (a, b) {
      if (a.isCoordinatorZone !== b.isCoordinatorZone) return a.isCoordinatorZone ? -1 : 1;
      const byTitle = a.title.localeCompare(b.title);
      if (byTitle !== 0) return byTitle;
      const byMachine = String(a.machine || "").localeCompare(String(b.machine || ""));
      return byMachine !== 0 ? byMachine : String(a.key).localeCompare(String(b.key));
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
      const w = Math.max(140, subCols * 116 + 24);
      const h = (pod.leader ? 116 : 24) + subRows * 108 + 18;
      return { pod: pod, w: w, h: h };
    });

    const maxRowW = 680;
    const rows = [];
    let curRow = [];
    let curW = 0;
    let curH = 0;
    for (let i = 0; i < podDims.length; i++) {
      const pd = podDims[i];
      if (curRow.length > 0 && curW + 34 + pd.w > maxRowW) {
        rows.push({ items: curRow, w: curW, h: curH });
        curRow = [pd];
        curW = pd.w;
        curH = pd.h;
      } else {
        curW = curRow.length > 0 ? curW + 34 + pd.w : pd.w;
        curH = Math.max(curH, pd.h);
        curRow.push(pd);
      }
    }
    if (curRow.length > 0) rows.push({ items: curRow, w: curW, h: curH });

    let widest = 360;
    let totalH = 82;
    for (let i = 0; i < rows.length; i++) {
      widest = Math.max(widest, rows[i].w + 56);
      totalH += rows[i].h + 24;
    }
    return {
      group: g,
      rows: rows,
      minW: Math.max(400, widest),
      minH: Math.max(240, totalH + 26)
    };
  }

  function pushWallH(walls, x, y, w, doorX, doorW, thickness, kind) {
    const h = thickness || 20;
    const k = kind || "partition";
    if (doorX !== null && doorX !== undefined && doorW > 0) {
      const leftW = Math.max(0, Math.round(doorX - doorW / 2 - x));
      const rightStart = Math.round(doorX + doorW / 2);
      const rightW = Math.max(0, x + w - rightStart);
      if (leftW > 0) walls.push({ x: x, y: y, w: leftW, h: h, kind: k });
      if (rightW > 0) walls.push({ x: rightStart, y: y, w: rightW, h: h, kind: k });
    } else {
      walls.push({ x: x, y: y, w: w, h: h, kind: k });
    }
  }

  function pushWallV(walls, x, y, h, doors, kind) {
    const k = kind || "partition";
    const list = (doors || []).filter(function (d) { return d && d.h > 0; }).slice().sort(function (a, b) { return a.y - b.y; });
    let curY = y;
    for (let i = 0; i < list.length; i++) {
      const dTop = Math.max(curY, Math.round(list[i].y - list[i].h / 2));
      const dBot = Math.min(y + h, Math.round(list[i].y + list[i].h / 2));
      if (dTop > curY) walls.push({ x: x, y: curY, w: 8, h: dTop - curY, kind: k });
      curY = Math.max(curY, dBot);
    }
    if (curY < y + h) walls.push({ x: x, y: curY, w: 8, h: y + h - curY, kind: k });
  }

  function buildSharedSlots(layout) {
    const P = getProps();
    const slots = [];
    const cb = layout.coffeeBox;
    const pr = layout.printerBox;
    const cf = layout.confBox;

    // Kitchen & Break Room slots (highest off-desk weight)
    const cm = P.getCoffeeMetrics(cb);
    const kitchenSlots = [
      { id: "coffee:maker", pt: { x: cm.maker.x, y: cm.maker.y }, facing: "north", pose: "work-a", isSeat: false, isBreakTable: false, weight: 8 },
      { id: "coffee:cooler", pt: { x: cm.cooler.standX, y: cm.cooler.standY }, facing: "east", pose: "work-a", isSeat: false, isBreakTable: false, weight: 6 },
      { id: "coffee:table1-l", pt: { x: cm.table1.leftX, y: cm.table1.seatY }, facing: "east", pose: "idle", isSeat: true, isBreakTable: true, weight: 9 },
      { id: "coffee:table1-r", pt: { x: cm.table1.rightX, y: cm.table1.seatY }, facing: "west", pose: "idle", isSeat: true, isBreakTable: true, weight: 9 },
      { id: "coffee:table2-l", pt: { x: cm.table2.leftX, y: cm.table2.seatY }, facing: "east", pose: "idle", isSeat: true, isBreakTable: true, weight: 8 },
      { id: "coffee:table2-r", pt: { x: cm.table2.rightX, y: cm.table2.seatY }, facing: "west", pose: "idle", isSeat: true, isBreakTable: true, weight: 8 }
    ];
    for (let i = 0; i < kitchenSlots.length; i++) {
      const s = kitchenSlots[i];
      slots.push({
        slotId: s.id, kind: "coffee", zoneKey: "coffee", pt: s.pt, facing: s.facing, pose: s.pose,
        isSeat: s.isSeat, isBreakTable: s.isBreakTable, weight: s.weight,
        doorAxis: "h", doorPt: { x: cb.doorX, y: cb.y + 30 }, exitPt: { x: cb.doorX, y: layout.mainCorridorY }
      });
    }

    // Copier & Filing slots (medium weight)
    const pm = P.getPrinterMetrics(pr);
    const prDoorY = pr.doorY;
    const printerSlots = [
      { id: "printer:copier", pt: { x: pm.copier.cx, y: pm.copier.frontY }, facing: "north", pose: "work-a", weight: 5 },
      { id: "printer:filing", pt: { x: pm.filing.cx, y: pm.filing.frontY }, facing: "north", pose: "work-a", weight: 4 },
      { id: "printer:shelf", pt: { x: pm.shelf.frontX, y: pm.shelf.cy }, facing: "west", pose: "idle", weight: 4 }
    ];
    for (let i = 0; i < printerSlots.length; i++) {
      const s = printerSlots[i];
      slots.push({
        slotId: s.id, kind: "printer", zoneKey: "printer", pt: s.pt, facing: s.facing, pose: s.pose,
        isSeat: false, isBreakTable: false, weight: s.weight,
        doorAxis: "v", doorPt: { x: pr.x + pr.w - 18, y: prDoorY }, exitPt: { x: layout.aisleX, y: prDoorY }
      });
    }

    // Conference Room slots (medium-low weight)
    const cfm = P.getConferenceMetrics(cf);
    for (let i = 0; i < cfm.chairs.length; i++) {
      const ch = cfm.chairs[i];
      slots.push({
        slotId: "conf:chair-" + (i + 1), kind: "conf", zoneKey: "conf",
        pt: { x: ch.cx, y: ch.southY + 10 }, facing: "north", pose: "idle", isSeat: true, isBreakTable: false, weight: 3,
        doorAxis: "h", doorPt: { x: cf.doorX, y: cf.y + cf.h - 28 }, exitPt: { x: cf.doorX, y: layout.mainCorridorY }
      });
    }

    // Reception & Corridor chat slots (medium-low weight)
    const rec = layout.receptionBox;
    slots.push(
      { slotId: "reception:sofa", kind: "reception", zoneKey: "reception", pt: { x: rec.x + 98, y: rec.y + 84 }, facing: "south", pose: "idle", isSeat: true, isBreakTable: false, weight: 3, doorAxis: "h", doorPt: { x: rec.doorX, y: rec.y + rec.h - 28 }, exitPt: { x: rec.doorX, y: layout.mainCorridorY } },
      { slotId: "reception:desk", kind: "reception", zoneKey: "reception", pt: { x: rec.x + 142, y: rec.y + 174 }, facing: "north", pose: "idle", isSeat: false, isBreakTable: false, weight: 2, doorAxis: "h", doorPt: { x: rec.doorX, y: rec.y + rec.h - 28 }, exitPt: { x: rec.doorX, y: layout.mainCorridorY } },
      { slotId: "corridor:chat-1", kind: "corridor", zoneKey: "corridor", pt: { x: Math.round(layout.execSuite.x + 130), y: layout.mainCorridorY }, facing: "east", pose: "idle", isSeat: false, isBreakTable: false, weight: 4, doorAxis: "h", doorPt: null, exitPt: { x: Math.round(layout.execSuite.x + 130), y: layout.mainCorridorY } },
      { slotId: "corridor:chat-2", kind: "corridor", zoneKey: "corridor", pt: { x: Math.round(layout.execSuite.x + 166), y: layout.mainCorridorY }, facing: "west", pose: "idle", isSeat: false, isBreakTable: false, weight: 4, doorAxis: "h", doorPt: null, exitPt: { x: Math.round(layout.execSuite.x + 166), y: layout.mainCorridorY } }
    );

    // East Wing rooms (Restrooms, Annex Lounge) routed via eastAisleX
    const eastAisleX = cb.x - 18;
    const bath = layout.bathBox, lng = layout.loungeBox, srv = layout.serverBox, sto = layout.storageBox;
    slots.push(
      { slotId: "restroom-men:sink", kind: "restroom", zoneKey: "restroom-men", pt: { x: bath.x + 56, y: bath.y + 50 }, facing: "north", pose: "work-a", isSeat: false, isBreakTable: false, weight: 2, useEastAisle: true, doorAxis: "v", doorPt: { x: bath.x + 16, y: bath.menDoorY }, exitPt: { x: eastAisleX, y: bath.menDoorY } },
      { slotId: "restroom-women:sink", kind: "restroom", zoneKey: "restroom-women", pt: { x: bath.x + 56, y: bath.midY + 64 }, facing: "north", pose: "work-a", isSeat: false, isBreakTable: false, weight: 2, useEastAisle: true, doorAxis: "v", doorPt: { x: bath.x + 16, y: bath.womenDoorY }, exitPt: { x: eastAisleX, y: bath.womenDoorY } },
      { slotId: "lounge:sofa", kind: "lounge", zoneKey: "annex-lounge", pt: { x: lng.x + 64, y: lng.y + 72 }, facing: "south", pose: "idle", isSeat: true, isBreakTable: false, weight: 3, useEastAisle: true, doorAxis: "v", doorPt: { x: lng.x + 16, y: lng.doorY }, exitPt: { x: eastAisleX, y: lng.doorY } },
      { slotId: "server:rack", kind: "server", zoneKey: "server-closet", pt: { x: srv.x + 60, y: srv.y + 108 }, facing: "north", pose: "work-a", isSeat: false, isBreakTable: false, weight: 1, doorAxis: "v", doorPt: { x: srv.x + srv.w - 18, y: srv.doorY }, exitPt: { x: layout.aisleX, y: srv.doorY } },
      { slotId: "storage:shelf", kind: "storage", zoneKey: "storage", pt: { x: sto.x + 76, y: sto.y + 80 }, facing: "north", pose: "idle", isSeat: false, isBreakTable: false, weight: 1, doorAxis: "v", doorPt: { x: sto.x + sto.w - 18, y: sto.doorY }, exitPt: { x: layout.aisleX, y: sto.doorY } }
    );

    // Rare polite executive visitor chair & team-room drop-in spots (never stealing assigned desks)
    const ex = layout.execSuite;
    if (ex.specs.length > 0) {
      const sp0 = ex.specs[0];
      slots.push({
        slotId: "exec:visitor-1", kind: "exec", zoneKey: "exec",
        pt: { x: sp0.cx - 32, y: sp0.cy + 78 }, facing: "north", pose: "idle", isSeat: true, isBreakTable: false, weight: 1,
        doorAxis: "h", doorPt: { x: ex.doorX, y: ex.y + ex.h - 28 }, exitPt: { x: ex.doorX, y: layout.mainCorridorY }
      });
    }
    for (let i = 0; i < layout.zones.length; i++) {
      const z = layout.zones[i];
      slots.push({
        slotId: "zone-visit:" + z.key, kind: "zone-visit", zoneKey: z.key,
        pt: { x: z.doorX, y: z.y + 52 }, facing: "east", pose: "idle", isSeat: false, isBreakTable: false, weight: 1,
        doorAxis: "h", doorPt: { x: z.doorX, y: z.y + 38 }, exitPt: { x: z.doorX, y: z.corridorY }
      });
    }
    return slots;
  }

  function computeFloorplanLayout(ctx, rootNodes, agentNodes, projectMeta) {
    const P = getProps();
    const activeMachine = String(ctx.activeMachine || "local").toLowerCase();
    const realRoots = rootNodes.filter(function (n) {
      if (!n) return false;
      const nid = String(n.id || "");
      if (nid.indexOf("root:") === 0 || String(n.machine || "").toLowerCase() === "all") return false;
      return true;
    });
    const localRoot = realRoots.find(function (n) { return normalizeMachineKey(n.machine) === "local"; }) || null;

    const execSpecs = [];
    if (localRoot) {
      execSpecs.push({ kind: "local", node: localRoot, accent: "#f5e060", label: localRoot.title || "Coordinator" });
    }

    const rootIds = new Set(realRoots.map(function (n) { return n.id; }));
    const groups = groupProjectAgents(agentNodes, projectMeta, rootIds);
    const zoneMetrics = groups.map(computeZoneMetrics);

    const margin = 92;
    const aisleW = 36;
    const topWingH = 232;
    const receptionW = 336;
    const execW = execSpecs.length > 1 ? 540 : 410;
    const confMinW = 340;
    const leftWingW = 248;
    const rightWingW = 258;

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

    const recX = margin;
    const receptionBox = {
      x: recX,
      y: margin,
      w: receptionW,
      h: topWingH,
      doorX: recX + receptionW - 28
    };

    const execX = recX + receptionW;
    const execSuite = { x: execX, y: margin, w: execW, h: topWingH, doorX: Math.round(execX + 64), doorW: 60, specs: [] };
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
        cy: cy
      });
    }

    const confX = execX + execW;
    const confBox = {
      x: confX,
      y: margin,
      w: Math.max(confMinW, worldW - margin - confX),
      h: topWingH,
      doorX: Math.round(confX + 64),
      doorW: 64
    };

    const printerBox = {
      x: margin,
      y: mainCorridorY + 34,
      w: leftWingW,
      h: 184,
      doorY: mainCorridorY + 34 + 96,
      doorH: 68
    };

    const coffeeBox = {
      x: worldW - margin - rightWingW,
      y: mainCorridorY + 34,
      w: rightWingW,
      h: 238,
      doorX: Math.round(worldW - margin - rightWingW + 64),
      doorW: 60,
      westDoorY: mainCorridorY + 34 + 132,
      westDoorH: 64
    };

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
        // Place zone doorway in the unobstructed west pod aisle (never through a leader desk)
        const doorX = curX + 28;
        const doorW = 32;
        const wbX = curX + zw - 122;
        const wbY = rowTop + 14;
        const zone = {
          key: m.group.key,
          title: m.group.title,
          isCoordinatorZone: Boolean(m.group.isCoordinatorZone),
          machine: m.group.machine || "local",
          color: m.group.color,
          badge: m.group.badge,
          x: curX,
          y: rowTop,
          w: zw,
          h: zh,
          doorX: doorX,
          doorW: m.group.isCoordinatorZone ? 44 : doorW,
          corridorY: r === 0 ? mainCorridorY : rowTop - Math.round(aisleW / 2),
          whiteboardRect: { x: wbX, y: wbY, w: 102 },
          desks: [],
          links: []
        };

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
              const ly = py + 36;
              leaderPt = { x: lx, y: ly, isSub: false };
              const dObj = {
                node: pd.pod.leader,
                x: lx,
                y: ly,
                isSub: false,
                isStanding: (hashString(pd.pod.leader.id + ":desk") % 33) === 0,
                zone: zone
              };
              zone.desks.push(dObj);
              allDesks.push(dObj);
              deskById.set(pd.pod.leader.id, dObj);
            }
            const subStartY = py + (pd.pod.leader ? 132 : 36);
            for (let si = 0; si < pd.pod.subs.length; si++) {
              const sc = si % 3;
              const sr = Math.floor(si / 3);
              const rowCount = Math.min(3, pd.pod.subs.length - sr * 3);
              const sx = Math.round(podCx + (sc - (rowCount - 1) / 2) * 116);
              const sy = subStartY + sr * 108;
              const subNode = pd.pod.subs[si];
              const subObj = {
                node: subNode,
                x: sx,
                y: sy,
                isSub: true,
                isStanding: (hashString(subNode.id + ":desk") % 33) === 0,
                zone: zone
              };
              zone.desks.push(subObj);
              allDesks.push(subObj);
              deskById.set(subNode.id, subObj);
              const parentDesk = subNode.parent_id ? deskById.get(subNode.parent_id) : null;
              const anchorPt = parentDesk ? { x: parentDesk.x, y: parentDesk.y, isSub: parentDesk.isSub } : leaderPt;
              if (anchorPt) {
                const am = P.getDeskMetrics(anchorPt.isSub);
                const sm = P.getDeskMetrics(true);
                zone.links.push({ x1: anchorPt.x, y1: anchorPt.y + am.linkOffsetY, x2: sx, y2: sy + sm.linkOffsetY });
              }
            }
            px += pd.w + 34;
          }
          py += prow.h + 24;
        }

        placedZones.push(zone);
        curX += zw + aisleW;
      }

      curY += row.rowH + aisleW;
    }

    const wingBottom = Math.max(printerBox.y + printerBox.h + 280, coffeeBox.y + coffeeBox.h + 420);
    const worldH = Math.max(920, curY + margin, wingBottom + margin);
    const finalW = Math.max(1500, worldW, placedZones.reduce(function (mx, z) { return Math.max(mx, z.x + z.w + aisleW + rightWingW + margin); }, 0));
    coffeeBox.x = finalW - margin - rightWingW;
    coffeeBox.doorX = Math.round(coffeeBox.x + 64);
    confBox.w = Math.max(confMinW, finalW - margin - confBox.x);

    const buildingBottom = worldH - margin;
    const westRem = Math.max(240, buildingBottom - (printerBox.y + printerBox.h));
    const serverH = Math.round(westRem * 0.5);
    const serverBox = {
      x: margin,
      y: printerBox.y + printerBox.h,
      w: leftWingW,
      h: serverH,
      doorY: printerBox.y + printerBox.h + Math.round(serverH * 0.55),
      doorH: 52
    };
    const storageH = Math.max(110, buildingBottom - (serverBox.y + serverBox.h));
    const storageBox = {
      x: margin,
      y: serverBox.y + serverBox.h,
      w: leftWingW,
      h: storageH,
      doorY: serverBox.y + serverBox.h + Math.round(storageH * 0.55),
      doorH: 52
    };

    const eastRem = Math.max(420, buildingBottom - (coffeeBox.y + coffeeBox.h));
    const bathH = Math.max(296, Math.min(340, Math.round(eastRem * 0.56)));
    const bathY = coffeeBox.y + coffeeBox.h;
    const bathMidY = Math.round(bathY + (bathH - 20) / 2);
    const bathBox = {
      x: coffeeBox.x,
      y: bathY,
      w: rightWingW,
      h: bathH,
      midY: bathMidY,
      menDoorY: Math.round(bathY + (bathMidY - bathY) * 0.58),
      womenDoorY: Math.round(bathMidY + 14 + ((bathY + bathH - 20) - (bathMidY + 14)) * 0.56),
      doorH: 38
    };
    const loungeH = Math.max(120, buildingBottom - (bathBox.y + bathBox.h));
    const loungeBox = {
      x: coffeeBox.x,
      y: bathBox.y + bathBox.h,
      w: rightWingW,
      h: loungeH,
      doorY: bathBox.y + bathBox.h + Math.round(loungeH * 0.52),
      doorH: 56
    };

    const bullpenBox = {
      x: zonesStartX,
      y: mainCorridorY + 34,
      w: coffeeBox.x - aisleW - zonesStartX,
      h: buildingBottom - (mainCorridorY + 34),
      usedBottomY: curY
    };

    // Canonical partition specs (used identically by SVG renderer and collision geometry)
    const partitions = [
      { axis: "v", kind: "partition", x: execSuite.x - 4, y: margin, h: execSuite.h, doors: [], glass: true },
      { axis: "v", kind: "partition", x: confBox.x - 4, y: margin, h: execSuite.h, doors: [], glass: true },
      { axis: "h", kind: "partition", x: receptionBox.x, y: receptionBox.y + receptionBox.h - 20, w: receptionBox.w - 56, doorX: null, doorW: 0, glass: false },
      { axis: "h", kind: "partition", x: execSuite.x, y: execSuite.y + execSuite.h - 20, w: execSuite.w, doorX: execSuite.doorX, doorW: execSuite.doorW, glass: true },
      { axis: "h", kind: "partition", x: confBox.x, y: confBox.y + confBox.h - 20, w: confBox.w, doorX: confBox.doorX, doorW: confBox.doorW, glass: true },
      { axis: "h", kind: "partition", x: printerBox.x, y: printerBox.y + printerBox.h - 20, w: printerBox.w, doorX: null, doorW: 0, glass: false },
      { axis: "v", kind: "partition", x: printerBox.x + printerBox.w - 4, y: printerBox.y, h: printerBox.h, doors: [{ y: printerBox.doorY, h: printerBox.doorH }], glass: false },
      { axis: "h", kind: "partition", x: serverBox.x, y: serverBox.y + serverBox.h - 20, w: serverBox.w, doorX: null, doorW: 0, glass: false },
      { axis: "v", kind: "partition", x: serverBox.x + serverBox.w - 4, y: serverBox.y, h: serverBox.h, doors: [{ y: serverBox.doorY, h: serverBox.doorH }], glass: false },
      { axis: "v", kind: "partition", x: storageBox.x + storageBox.w - 4, y: storageBox.y, h: storageBox.h, doors: [{ y: storageBox.doorY, h: storageBox.doorH }], glass: false },
      { axis: "h", kind: "partition", x: coffeeBox.x, y: coffeeBox.y, w: coffeeBox.w, doorX: coffeeBox.doorX, doorW: coffeeBox.doorW, glass: false },
      { axis: "h", kind: "partition", x: coffeeBox.x, y: coffeeBox.y + coffeeBox.h - 20, w: coffeeBox.w, doorX: null, doorW: 0, glass: false },
      { axis: "v", kind: "partition", x: coffeeBox.x - 4, y: coffeeBox.y, h: coffeeBox.h, doors: [{ y: coffeeBox.westDoorY, h: coffeeBox.westDoorH }], glass: false },
      { axis: "h", kind: "partition", x: bathBox.x, y: bathBox.y + bathBox.h - 20, w: bathBox.w, doorX: null, doorW: 0, glass: false },
      { axis: "v", kind: "partition", x: bathBox.x - 4, y: bathBox.y, h: bathBox.h, doors: [{ y: bathBox.menDoorY, h: bathBox.doorH }, { y: bathBox.womenDoorY, h: bathBox.doorH }], glass: false },
      { axis: "v", kind: "partition", x: loungeBox.x - 4, y: loungeBox.y, h: loungeBox.h, doors: [{ y: loungeBox.doorY, h: loungeBox.doorH }], glass: false }
    ];

    for (let i = 0; i < placedZones.length; i++) {
      const z = placedZones[i];
      partitions.push({
        axis: "h",
        kind: "cubicle",
        x: z.x + 8,
        y: z.y + 24,
        w: z.w - 16,
        doorX: z.doorX,
        doorW: z.doorW,
        color: z.color
      });
    }

    const perimeterWalls = [
      { x: margin - 6, y: margin - 6, w: finalW - (margin - 6) * 2, h: 30, kind: "perimeter" },
      { x: margin - 6, y: worldH - margin, w: finalW - (margin - 6) * 2, h: 6, kind: "perimeter" },
      { x: margin - 6, y: margin - 6, w: 6, h: worldH - (margin - 6) * 2, kind: "perimeter" },
      { x: finalW - margin, y: margin - 6, w: 6, h: worldH - (margin - 6) * 2, kind: "perimeter" }
    ];

    const walls = perimeterWalls.slice();
    for (let i = 0; i < partitions.length; i++) {
      const p = partitions[i];
      if (p.axis === "h") {
        pushWallH(walls, p.x, p.y, p.w, p.doorX, p.doorW, p.kind === "cubicle" ? 10 : 20, p.kind);
      } else {
        pushWallV(walls, p.x, p.y, p.h, p.doors, p.kind);
      }
    }
    walls.push({ x: bathBox.x, y: bathBox.midY, w: bathBox.w, h: 14, kind: "divider" });

    const deskObstacles = [];
    for (let i = 0; i < allDesks.length; i++) {
      const d = allDesks[i];
      const dr = P.getDeskRect(d.x, d.y, d.isSub);
      deskObstacles.push({ x: dr.x, y: dr.y, w: dr.w, h: dr.h, kind: "desk", id: d.node.id });
    }

    const obstacles = walls.concat(deskObstacles);

    const rooms = [
      {
        id: "reception", name: "Entrance & Reception",
        x: receptionBox.x, y: receptionBox.y + 24, w: receptionBox.w, h: receptionBox.h - 44,
        doors: [{ x: receptionBox.x + receptionBox.w - 56, y: receptionBox.y + receptionBox.h - 20, w: 56, h: 20, axis: "h" }]
      },
      {
        id: "manager-office", name: "Manager's Office",
        x: execSuite.x, y: execSuite.y + 24, w: execSuite.w, h: execSuite.h - 44,
        doors: [{ x: execSuite.doorX - execSuite.doorW / 2, y: execSuite.y + execSuite.h - 20, w: execSuite.doorW, h: 20, axis: "h" }]
      },
      {
        id: "conference", name: "Conference Room",
        x: confBox.x, y: confBox.y + 24, w: confBox.w, h: confBox.h - 44,
        doors: [{ x: confBox.doorX - confBox.doorW / 2, y: confBox.y + confBox.h - 20, w: confBox.doorW, h: 20, axis: "h" }]
      },
      {
        id: "copier", name: "Copier & Filing",
        x: printerBox.x, y: printerBox.y, w: printerBox.w - 4, h: printerBox.h - 20,
        doors: [{ x: printerBox.x + printerBox.w - 4, y: printerBox.doorY - printerBox.doorH / 2, w: 8, h: printerBox.doorH, axis: "v" }]
      },
      {
        id: "server-closet", name: "IT / Server Closet",
        x: serverBox.x, y: serverBox.y, w: serverBox.w - 4, h: serverBox.h - 20,
        doors: [{ x: serverBox.x + serverBox.w - 4, y: serverBox.doorY - serverBox.doorH / 2, w: 8, h: serverBox.doorH, axis: "v" }]
      },
      {
        id: "storage", name: "Storage & Supplies",
        x: storageBox.x, y: storageBox.y, w: storageBox.w - 4, h: storageBox.h,
        doors: [{ x: storageBox.x + storageBox.w - 4, y: storageBox.doorY - storageBox.doorH / 2, w: 8, h: storageBox.doorH, axis: "v" }]
      },
      {
        id: "kitchen", name: "Kitchen & Break Room",
        x: coffeeBox.x + 4, y: coffeeBox.y + 20, w: coffeeBox.w - 4, h: coffeeBox.h - 40,
        doors: [
          { x: coffeeBox.doorX - coffeeBox.doorW / 2, y: coffeeBox.y, w: coffeeBox.doorW, h: 20, axis: "h" },
          { x: coffeeBox.x - 4, y: coffeeBox.westDoorY - coffeeBox.westDoorH / 2, w: 8, h: coffeeBox.westDoorH, axis: "v" }
        ]
      },
      {
        id: "restroom-men", name: "Men's Restroom",
        x: bathBox.x + 4, y: bathBox.y, w: bathBox.w - 4, h: bathBox.midY - bathBox.y,
        doors: [{ x: bathBox.x - 4, y: bathBox.menDoorY - bathBox.doorH / 2, w: 8, h: bathBox.doorH, axis: "v" }]
      },
      {
        id: "restroom-women", name: "Women's Restroom",
        x: bathBox.x + 4, y: bathBox.midY + 14, w: bathBox.w - 4, h: (bathBox.y + bathBox.h - 20) - (bathBox.midY + 14),
        doors: [{ x: bathBox.x - 4, y: bathBox.womenDoorY - bathBox.doorH / 2, w: 8, h: bathBox.doorH, axis: "v" }]
      },
      {
        id: "annex-lounge", name: "Annex Lounge",
        x: loungeBox.x + 4, y: loungeBox.y, w: loungeBox.w - 4, h: loungeBox.h,
        doors: [{ x: loungeBox.x - 4, y: loungeBox.doorY - loungeBox.doorH / 2, w: 8, h: loungeBox.doorH, axis: "v" }]
      }
    ];

    // Subtle gold hierarchy links connecting the coordinator to direct subagents & coordinator workers
    const execLinks = [];
    const localExec = execSuite.specs.find(function (s) { return s.kind === "local"; }) || execSuite.specs[0] || null;
    if (localExec) {
      const rootNodeId = localExec.node ? localExec.node.id : null;
      for (let i = 0; i < allDesks.length; i++) {
        const d = allDesks[i];
        const directChild = Boolean(rootNodeId && d.node.parent_id === rootNodeId);
        const masterZoneTop = Boolean(d.zone && d.zone.isCoordinatorZone && (!d.node.parent_id || !deskById.has(d.node.parent_id)));
        if (directChild || masterZoneTop) {
          const dr = P.getDeskRect(d.x, d.y, d.isSub);
          execLinks.push({
            x1: localExec.cx,
            y1: localExec.cy + 46,
            x2: d.x,
            y2: dr.y,
            active: d.node.status === "running"
          });
        }
      }
    }

    const layout = {
      worldW: finalW,
      worldH: worldH,
      margin: margin,
      mainCorridorY: mainCorridorY,
      aisleX: aisleX,
      execSuite: execSuite,
      execLinks: execLinks,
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
      machineLabels: (ctx && ctx.machineLabels) || {},
      showMachineBadges: activeMachine === "all" || placedZones.some(function (z) { return z.machine === "peer"; }),
      allDesks: allDesks,
      deskById: deskById,
      partitions: partitions,
      walls: walls,
      rooms: rooms,
      obstacles: obstacles,
      sharedSlots: []
    };
    layout.sharedSlots = buildSharedSlots(layout);
    return layout;
  }

  function buildHomeDestination(agentNode, deskObj, layout) {
    const P = getProps();
    const homeZone = deskObj.zone;
    const homeExit = homeZone ? { x: homeZone.doorX, y: homeZone.corridorY } : { x: layout.aisleX, y: layout.mainCorridorY };
    const homeDoor = homeZone ? { x: homeZone.doorX, y: homeZone.y + 29 } : null;
    return {
      slotId: "desk:" + agentNode.id,
      kind: "desk",
      zoneKey: homeZone ? homeZone.key : null,
      pt: P.seatPointForDesk(deskObj),
      facing: "north",
      pose: "idle",
      isSeat: !deskObj.isStanding,
      isBreakTable: false,
      doorAxis: "h",
      doorPt: homeDoor,
      exitPt: homeExit
    };
  }

  function buildAislePath(fromDest, toDest, layout) {
    const raw = [];
    const fromPt = fromDest.pt;
    const toPt = toDest.pt;
    if (fromDest.zoneKey && fromDest.zoneKey === toDest.zoneKey && !fromDest.doorPt && !toDest.doorPt) {
      raw.push({ x: toPt.x, y: fromPt.y });
      raw.push({ x: toPt.x, y: toPt.y });
    } else {
      const fromDoor = fromDest.doorPt || null;
      const fromExit = fromDest.exitPt || { x: layout.aisleX, y: layout.mainCorridorY };
      const toExit = toDest.exitPt || { x: layout.aisleX, y: layout.mainCorridorY };
      const toDoor = toDest.doorPt || null;

      if (fromDoor) {
        if (fromDest.doorAxis === "v") {
          raw.push({ x: fromPt.x, y: fromDoor.y });
          raw.push({ x: fromDoor.x, y: fromDoor.y });
        } else {
          raw.push({ x: fromDoor.x, y: fromPt.y });
          raw.push({ x: fromDoor.x, y: fromDoor.y });
        }
        raw.push({ x: fromExit.x, y: fromExit.y });
      } else {
        raw.push({ x: fromExit.x, y: fromPt.y });
        raw.push({ x: fromExit.x, y: fromExit.y });
      }

      const fromAisleX = fromDest.useEastAisle ? fromExit.x : layout.aisleX;
      const toAisleX = toDest.useEastAisle ? toExit.x : layout.aisleX;
      if (fromExit.y !== layout.mainCorridorY) {
        raw.push({ x: fromAisleX, y: fromExit.y });
        raw.push({ x: fromAisleX, y: layout.mainCorridorY });
      }
      if (toExit.y !== layout.mainCorridorY) {
        raw.push({ x: toAisleX, y: layout.mainCorridorY });
        raw.push({ x: toAisleX, y: toExit.y });
      }
      raw.push({ x: toExit.x, y: toExit.y });

      if (toDoor) {
        raw.push({ x: toDoor.x, y: toDoor.y });
        if (toDest.doorAxis === "v") {
          raw.push({ x: toPt.x, y: toDoor.y });
          raw.push({ x: toPt.x, y: toPt.y });
        } else {
          raw.push({ x: toDoor.x, y: toPt.y });
          raw.push({ x: toPt.x, y: toPt.y });
        }
      } else {
        raw.push({ x: toExit.x, y: toPt.y });
        raw.push({ x: toPt.x, y: toPt.y });
      }
    }
    const pts = [];
    let prev = fromPt;
    for (let i = 0; i < raw.length; i++) {
      const p = raw[i];
      if (Math.hypot(p.x - prev.x, p.y - prev.y) > 1.5) {
        pts.push(p);
        prev = p;
      }
    }
    return pts;
  }

  function getFloorplanGeometry(layout) {
    if (!layout) return null;
    return {
      worldW: layout.worldW,
      worldH: layout.worldH,
      margin: layout.margin,
      corridorY: layout.mainCorridorY,
      mainCorridorY: layout.mainCorridorY,
      aisleX: layout.aisleX,
      walls: layout.walls,
      rooms: layout.rooms,
      obstacles: layout.obstacles,
      sharedSlots: layout.sharedSlots
    };
  }

  function segmentHitsRect(x1, y1, x2, y2, r, pad) {
    const p = pad || 0;
    const minX = Math.min(x1, x2);
    const maxX = Math.max(x1, x2);
    const minY = Math.min(y1, y2);
    const maxY = Math.max(y1, y2);
    return maxX > r.x + 1 - p && minX < r.x + r.w - 1 + p && maxY > r.y + 1 - p && minY < r.y + r.h - 1 + p;
  }

  function segmentHitsAnyWall(x1, y1, x2, y2, walls, pad) {
    if (!walls || walls.length === 0) return false;
    for (let i = 0; i < walls.length; i++) {
      if (segmentHitsRect(x1, y1, x2, y2, walls[i], pad)) return true;
    }
    return false;
  }

  function pathHitsAnyWall(fromPt, pts, walls, pad) {
    if (!fromPt || !pts || pts.length === 0 || !walls || walls.length === 0) return false;
    let prev = fromPt;
    for (let i = 0; i < pts.length; i++) {
      const cur = pts[i];
      if (segmentHitsAnyWall(prev.x, prev.y, cur.x, cur.y, walls, pad)) return true;
      prev = cur;
    }
    return false;
  }

  function validateAllPaths(layout, agentMap) {
    const geom = getFloorplanGeometry(layout);
    if (!geom || !layout) return { checked: 0, slotCount: 0, invalidSlots: [], collisions: [] };
    const blockers = geom.obstacles || geom.walls || [];
    const slots = geom.sharedSlots || [];
    const validDirs = { north: true, south: true, east: true, west: true };
    const invalidSlots = [];
    for (let i = 0; i < slots.length; i++) {
      const s = slots[i];
      if (!s.facing || !validDirs[s.facing] || !s.pose) {
        invalidSlots.push(s.slotId);
      }
    }
    const collisions = [];
    let checked = 0;

    const homes = [];
    if (agentMap && typeof agentMap.forEach === "function" && agentMap.size > 0) {
      agentMap.forEach(function (rec) {
        if (rec && rec.homeDest && rec.node) homes.push({ id: rec.node.id, dest: rec.homeDest });
      });
    } else if (Array.isArray(layout.allDesks)) {
      for (let i = 0; i < layout.allDesks.length; i++) {
        const d = layout.allDesks[i];
        if (d && d.node) homes.push({ id: d.node.id, dest: buildHomeDestination(d.node, d, layout) });
      }
    }

    for (let hi = 0; hi < homes.length; hi++) {
      const home = homes[hi];
      for (let i = 0; i < slots.length; i++) {
        const slot = slots[i];
        const pairs = [
          { label: home.id + "->" + slot.slotId, a: home.dest, b: slot },
          { label: slot.slotId + "->" + home.id, a: slot, b: home.dest }
        ];
        for (let pi = 0; pi < pairs.length; pi++) {
          const pair = pairs[pi];
          const pts = buildAislePath(pair.a, pair.b, layout);
          checked++;
          let prev = pair.a.pt;
          for (let k = 0; k < pts.length; k++) {
            const cur = pts[k];
            for (let bi = 0; bi < blockers.length; bi++) {
              if (segmentHitsRect(prev.x, prev.y, cur.x, cur.y, blockers[bi], 0)) {
                collisions.push({ route: pair.label, seg: [prev, cur], obstacle: blockers[bi] });
              }
            }
            prev = cur;
          }
        }
      }
    }
    return { checked: checked, slotCount: slots.length, invalidSlots: invalidSlots, collisions: collisions };
  }

  root.OfficeLayout = {
    computeFloorplanLayout: computeFloorplanLayout,
    buildHomeDestination: buildHomeDestination,
    buildAislePath: buildAislePath,
    getFloorplanGeometry: getFloorplanGeometry,
    segmentHitsAnyWall: segmentHitsAnyWall,
    pathHitsAnyWall: pathHitsAnyWall,
    validateAllPaths: validateAllPaths
  };
})(typeof window !== "undefined" ? window : globalThis);
