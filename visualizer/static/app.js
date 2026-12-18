(() => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';

  const STATUS_META = {
    running: { label: 'Running', color: '#22c55e' },
    waiting: { label: 'Waiting', color: '#eab308' },
    idle: { label: 'Idle', color: '#a1a1aa' },
    completed: { label: 'Completed', color: '#60a5fa' },
    snoozed: { label: 'Snoozed', color: '#a78bfa' },
    settled: { label: 'Settled', color: '#71717a' },
    failed: { label: 'Failed', color: '#ef4444' },
  };

  const STATUS_ORDER = ['running', 'waiting', 'idle', 'completed', 'failed', 'snoozed', 'settled'];

  const LAYOUT = {
    nodeW: 248,
    nodeH: 54,
    rootW: 262,
    rootH: 60,
    hGap: 26,
    vGap: 72,
    rootGap: 84,
    minZoom: 0.14,
    maxZoom: 2.8,
  };

  const VALID_VIEW_MODES = ['office', 'tree', 'graph'];

  function resolveInitialViewMode() {
    try {
      const searchParams = new URLSearchParams(window.location.search || '');
      const fromQuery = (searchParams.get('view') || '').trim().toLowerCase();
      if (VALID_VIEW_MODES.includes(fromQuery)) return fromQuery;

      const rawHash = (window.location.hash || '').replace(/^#/, '').replace(/^\?/, '');
      if (rawHash) {
        const hashParams = new URLSearchParams(rawHash);
        const fromHash = (hashParams.get('view') || '').trim().toLowerCase();
        if (VALID_VIEW_MODES.includes(fromHash)) return fromHash;
      }
    } catch (_err) {
      // Ignore URL parsing errors
    }
    try {
      const stored = (window.localStorage.getItem('atv.viewMode') || '').trim().toLowerCase();
      if (VALID_VIEW_MODES.includes(stored)) return stored;
    } catch (_err) {
      // Ignore storage errors
    }
    return 'office';
  }

  const state = {
    machine: 'local',
    machines: [{ id: 'local', label: 'Local', kind: 'local' }],
    machineLabels: { local: 'Local', peer: 'Peer', all: 'All Machines' },
    viewMode: resolveInitialViewMode(),
    treeOrientation: window.innerWidth <= 768 ? 'vertical' : 'horizontal',
    snapshot: null,
    machineMeta: {
      local: { online: null, count: 0 },
      peer: { online: null, count: 0 },
      all: { online: null, count: 0 },
    },
    searchQuery: '',
    activeStatuses: new Set(),
    activeProjects: new Set(),
    showSettled: false,
    showSnoozed: false,
    showArchived: false,
    collapsed: new Set(),
    selectedId: null,
    hoveredId: null,
    transform: { x: 0, y: 0, k: 1 },
    hasFitted: false,
    visibleNodes: [],
    visibleEdges: [],
    nodeById: new Map(),
    childrenById: new Map(),
    keptChildrenById: new Map(),
    projectById: new Map(),
    resyncInFlight: false,
    pendingResyncRevision: 0,
    treePositions: new Map(),
    forceNodes: new Map(),
    forceRaf: null,
    forceAlpha: 0,
    sse: null,
    sseReconnectTimer: null,
    sseBackoffMs: 1000,
    healthTimer: null,
    pointers: new Map(),
    isPanning: false,
    panStart: { x: 0, y: 0, tx: 0, ty: 0 },
    pinchStart: null,
    dragNodeId: null,
    dragOffset: { x: 0, y: 0 },
    dragMoved: false,
  };

  const dom = {
    machineTabsNav: document.getElementById('machine-tabs'),
    machineTabs: [],
    hostBadge: document.getElementById('host-badge'),
    hostBadgeText: document.getElementById('host-badge-text'),
    ssePill: document.getElementById('sse-pill'),
    ssePillText: document.getElementById('sse-pill-text'),
    viewBtns: Array.from(document.querySelectorAll('.view-btn')),
    mobileFiltersBtn: document.getElementById('mobile-filters-btn'),
    filterBar: document.getElementById('filter-bar'),
    searchInput: document.getElementById('search-input'),
    searchKbd: document.getElementById('search-kbd'),
    searchClear: document.getElementById('search-clear'),
    statusPills: document.getElementById('status-pills'),
    toggleSettled: document.getElementById('toggle-settled'),
    toggleSnoozed: document.getElementById('toggle-snoozed'),
    toggleArchived: document.getElementById('toggle-archived'),
    projectLegend: document.getElementById('project-legend'),
    offlineBanner: document.getElementById('offline-banner'),
    offlineBannerText: document.getElementById('offline-banner-text'),
    stage: document.querySelector('.stage'),
    graphViewport: document.getElementById('graph-viewport'),
    graphSvg: document.getElementById('graph-svg'),
    graphWorld: document.getElementById('graph-world'),
    edgesLayer: document.getElementById('edges-layer'),
    nodesLayer: document.getElementById('nodes-layer'),
    emptyState: document.getElementById('empty-state'),
    emptyStateTitle: document.getElementById('empty-state-title'),
    emptyStateSub: document.getElementById('empty-state-sub'),
    resetFiltersBtn: document.getElementById('reset-filters-btn'),
    canvasControls: document.getElementById('canvas-controls'),
    btnZoomIn: document.getElementById('btn-zoom-in'),
    btnZoomOut: document.getElementById('btn-zoom-out'),
    btnFit: document.getElementById('btn-fit'),
    btnCenterRoot: document.getElementById('btn-center-root'),
    btnCollapseAll: document.getElementById('btn-collapse-all'),
    btnTreeOrient: document.getElementById('btn-tree-orient'),
    officeViewport: document.getElementById('office-viewport'),
    hoverTooltip: document.getElementById('hover-tooltip'),
    inspector: document.getElementById('inspector'),
    inspectorBadges: document.getElementById('inspector-badges'),
    inspectorClose: document.getElementById('inspector-close'),
    inspectorBody: document.getElementById('inspector-body'),
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== undefined && v !== null) node.setAttribute(k, String(v));
      }
    }
    return node;
  }

  function clearEl(container) {
    while (container.firstChild) container.removeChild(container.firstChild);
  }

  function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
  }

  function truncate(str, maxLen) {
    const s = String(str || '');
    if (s.length <= maxLen) return s;
    return s.slice(0, Math.max(1, maxLen - 1)).trimEnd() + '\u2026';
  }

  function getNodeDurationSec(node) {
    if (!node) return null;
    if (node.status === 'running' && node.started_at) {
      const ms = Date.parse(node.started_at);
      if (!Number.isNaN(ms)) return Math.max(0, (Date.now() - ms) / 1000);
    }
    return node.duration_s;
  }

  function formatDuration(sec) {
    if (sec === null || sec === undefined || Number.isNaN(Number(sec))) return '';
    const s = Math.max(0, Math.round(Number(sec)));
    if (s < 60) return s + 's';
    const m = Math.floor(s / 60);
    const remS = s % 60;
    if (m < 60) return remS ? m + 'm ' + remS + 's' : m + 'm';
    const h = Math.floor(m / 60);
    const remM = m % 60;
    if (h < 24) return remM ? h + 'h ' + remM + 'm' : h + 'h';
    const d = Math.floor(h / 24);
    return d + 'd ' + (h % 24) + 'h';
  }

  function formatRelativeTime(iso) {
    if (!iso) return 'Unknown';
    const ts = Date.parse(iso);
    if (Number.isNaN(ts)) return String(iso);
    const diffS = Math.max(0, Math.round((Date.now() - ts) / 1000));
    if (diffS < 10) return 'just now';
    if (diffS < 60) return diffS + 's ago';
    const diffM = Math.floor(diffS / 60);
    if (diffM < 60) return diffM + 'm ago';
    const diffH = Math.floor(diffM / 60);
    if (diffH < 24) return diffH + 'h ago';
    const diffD = Math.floor(diffH / 24);
    return diffD + 'd ago';
  }

  function formatShortModel(model) {
    if (!model) return '';
    return String(model).replace(/^models\//, '').replace(/^gemini-/, 'gem-');
  }

  function statusColor(status) {
    return (STATUS_META[status] && STATUS_META[status].color) || '#94a3b8';
  }

  function statusLabel(status) {
    return (STATUS_META[status] && STATUS_META[status].label) || (status ? String(status) : 'Idle');
  }

  function isSafeT3Link(link) {
    if (typeof link !== 'string') return false;
    if (!/^t3-thread:\/\/v2\/[A-Za-z0-9._:/%-]+$/.test(link)) return false;
    if (link.includes('..')) return false;
    if (/%([^0-9A-Fa-f]|[0-9A-Fa-f](?![0-9A-Fa-f])|$)/.test(link)) return false;
    return true;
  }

  function nodeDims(node) {
    const isRoot = node.kind === 'root' || node.depth === 0;
    return isRoot
      ? { w: LAYOUT.rootW, h: LAYOUT.rootH, isRoot: true }
      : { w: LAYOUT.nodeW, h: LAYOUT.nodeH, isRoot: false };
  }

  function setSseState(kind, label) {
    dom.ssePill.classList.remove('is-live', 'is-connecting', 'is-reconnecting');
    dom.ssePill.classList.add('is-' + kind);
    dom.ssePillText.textContent = label;
  }

  function getMachineLabel(machineId) {
    if (machineId === 'all') return 'All Machines';
    return state.machineLabels[machineId] || machineId || 'Local';
  }

  function renderMachineTabs() {
    const nav = dom.machineTabsNav;
    if (!nav) return;
    clearEl(nav);
    dom.machineTabs = [];
    if (!Array.isArray(state.machines) || state.machines.length <= 1) {
      nav.classList.add('hidden');
      return;
    }
    nav.classList.remove('hidden');
    for (const m of state.machines) {
      const btn = el('button', 'machine-tab');
      btn.type = 'button';
      btn.setAttribute('role', 'tab');
      btn.dataset.machine = m.id;
      const dot = el('span', 'tab-dot is-unknown');
      dot.setAttribute('data-tab-dot', m.id);
      dot.setAttribute('aria-hidden', 'true');
      const label = el('span', 'tab-label', m.label || m.id);
      const count = el('span', 'tab-count', '0');
      count.setAttribute('data-tab-count', m.id);
      btn.appendChild(dot);
      btn.appendChild(label);
      btn.appendChild(count);
      btn.addEventListener('click', () => switchMachine(m.id));
      nav.appendChild(btn);
      dom.machineTabs.push(btn);
    }
    updateMachineTabsUI();
  }

  function resolvePreferredMachine(validIds, fallbackId) {
    try {
      const searchParams = new URLSearchParams(window.location.search || '');
      const fromQuery = (searchParams.get('machine') || '').trim().toLowerCase();
      if (validIds.includes(fromQuery)) return fromQuery;

      const rawHash = (window.location.hash || '').replace(/^#/, '').replace(/^\?/, '');
      if (rawHash) {
        const hashParams = new URLSearchParams(rawHash);
        const fromHash = (hashParams.get('machine') || '').trim().toLowerCase();
        if (validIds.includes(fromHash)) return fromHash;
      }
    } catch (_err) {
      // Ignore URL parsing errors
    }
    try {
      const stored = (window.localStorage.getItem('atv.machine') || '').trim().toLowerCase();
      if (validIds.includes(stored)) return stored;
    } catch (_err) {
      // Ignore storage errors
    }
    return fallbackId;
  }

  async function loadConfig() {
    try {
      const res = await fetch('/api/config', { cache: 'no-store' });
      if (!res.ok) return;
      const cfg = await res.json();
      if (cfg && Array.isArray(cfg.machines) && cfg.machines.length > 0) {
        state.machines = cfg.machines;
        for (const m of cfg.machines) {
          if (m && m.id) {
            state.machineLabels[m.id] = m.label || m.id;
            if (!state.machineMeta[m.id]) {
              state.machineMeta[m.id] = { online: null, count: 0 };
            }
          }
        }
        const validIds = cfg.machines.map((m) => m.id).filter(Boolean);
        const defMachine = cfg.default_machine || validIds[0] || 'local';
        state.machine = resolvePreferredMachine(validIds, defMachine);
      }
    } catch (_err) {
      // Fall back to single local machine
    }
    renderMachineTabs();
  }

  function updateMachineTabsUI() {
    for (const btn of dom.machineTabs) {
      const m = btn.dataset.machine;
      const active = m === state.machine;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
      const meta = state.machineMeta[m] || { online: null, count: 0 };
      const dot = btn.querySelector('[data-tab-dot]');
      const countEl = btn.querySelector('[data-tab-count]');
      if (dot) {
        dot.classList.remove('is-online', 'is-offline', 'is-unknown');
        if (meta.online === true) dot.classList.add('is-online');
        else if (meta.online === false) dot.classList.add('is-offline');
        else dot.classList.add('is-unknown');
      }
      if (countEl) {
        countEl.textContent = String(meta.count || 0);
      }
    }
  }

  function updateHostBadge(snap) {
    const hs = snap && snap.host_status;
    const hasRamPct = hs && hs.ram_pct !== null && hs.ram_pct !== undefined && !Number.isNaN(Number(hs.ram_pct));
    const hasAvailRam = hs && hs.avail_ram_gb !== null && hs.avail_ram_gb !== undefined && !Number.isNaN(Number(hs.avail_ram_gb));
    const hasBand = hs && hs.pressure_band && hs.pressure_band !== 'unknown';
    if (!hs || (!hasRamPct && !hasAvailRam && !hasBand)) {
      dom.hostBadge.classList.add('hidden');
      return;
    }
    const parts = [];
    if (hasRamPct) {
      parts.push('RAM ' + Math.round(Number(hs.ram_pct)) + '%');
    } else if (hasAvailRam) {
      parts.push(Number(hs.avail_ram_gb).toFixed(1) + ' GB free');
    }
    if (hasBand) {
      parts.push(String(hs.pressure_band));
    }
    if (!parts.length) {
      dom.hostBadge.classList.add('hidden');
      return;
    }
    dom.hostBadgeText.textContent = parts.join(' \u00b7 ');
    dom.hostBadge.classList.remove('hidden', 'is-warn', 'is-crit');
    const band = String(hs.pressure_band || '').toLowerCase();
    if (band === 'high' || band === 'critical' || band === 'offline' || (hasRamPct && Number(hs.ram_pct) >= 88)) {
      dom.hostBadge.classList.add('is-crit');
    } else if (band === 'elevated' || band === 'medium' || band === 'warn' || band === 'tight' || (hasRamPct && Number(hs.ram_pct) >= 75)) {
      dom.hostBadge.classList.add('is-warn');
    }
  }

  function updateOfflineBanner(snap) {
    if (!snap) {
      dom.offlineBanner.classList.add('hidden');
      dom.offlineBanner.classList.remove('is-subtle');
      return;
    }
    let msg = '';
    let subtle = false;
    if (snap.online === false) {
      const label = getMachineLabel(snap.machine);
      const detail = snap.error ? ' (' + snap.error + ')' : '';
      const seen = snap.last_seen_at ? ' Last seen ' + formatRelativeTime(snap.last_seen_at) + '.' : '';
      msg = label + ' is currently offline' + detail + '.' + seen;
    } else if (state.machine === 'all' && state.machineMeta.peer && state.machineMeta.peer.online === false) {
      msg = getMachineLabel('peer') + ' is offline or asleep \u2014 showing live ' + getMachineLabel('local') + ' data.';
      subtle = true;
    }
    if (msg) {
      dom.offlineBannerText.textContent = msg;
      dom.offlineBanner.classList.toggle('is-subtle', subtle);
      dom.offlineBanner.classList.remove('hidden');
    } else {
      dom.offlineBanner.classList.add('hidden');
      dom.offlineBanner.classList.remove('is-subtle');
    }
  }

  function rebuildIndexes(snap) {
    const nodeById = new Map();
    const childrenById = new Map();
    const projectById = new Map();

    for (const p of (snap && snap.projects) || []) {
      if (p.id) projectById.set(p.id, p);
      if (p.project_id && !projectById.has(p.project_id)) projectById.set(p.project_id, p);
    }

    const nodes = (snap && snap.nodes) || [];
    for (const n of nodes) {
      nodeById.set(n.id, n);
      childrenById.set(n.id, []);
    }
    for (const n of nodes) {
      if (n.parent_id && childrenById.has(n.parent_id) && n.parent_id !== n.id) {
        childrenById.get(n.parent_id).push(n.id);
      }
    }

    state.nodeById = nodeById;
    state.childrenById = childrenById;
    state.projectById = projectById;
  }

  function syncMachineMetaFromSnapshot(snap) {
    if (!snap) return;
    const m = snap.machine || state.machine;
    const activeCount = ((snap.nodes) || []).filter((n) => {
      if (n.kind === 'root' || n.kind === 'project') return false;
      if (n.archived) return false;
      if (n.status === 'settled' || n.status === 'snoozed' || n.settled || n.snoozed) return false;
      if (hasInactiveAncestor(n)) return false;
      return true;
    }).length;
    if (state.machineMeta[m]) {
      state.machineMeta[m].online = snap.online !== false;
      state.machineMeta[m].count = activeCount;
    }
    if (snap.machines && typeof snap.machines === 'object') {
      let anyOnline = false;
      let totalCount = 0;
      for (const key of Object.keys(snap.machines)) {
        if (key === 'all') continue;
        const info = snap.machines[key];
        if (!state.machineMeta[key]) state.machineMeta[key] = { online: null, count: 0 };
        if (info && typeof info === 'object') {
          if (typeof info.online === 'boolean') state.machineMeta[key].online = info.online;
          if (typeof info.active_count === 'number') state.machineMeta[key].count = info.active_count;
          else if (typeof info.total_nodes === 'number') state.machineMeta[key].count = info.total_nodes;
        }
        anyOnline = anyOnline || Boolean(state.machineMeta[key].online);
        totalCount += state.machineMeta[key].count || 0;
      }
      state.machineMeta.all.online = anyOnline;
      state.machineMeta.all.count = totalCount;
    }
    updateMachineTabsUI();
  }

  function applySnapshot(snap, opts) {
    if (!snap || typeof snap !== 'object') return;
    const options = opts || {};
    state.snapshot = snap;
    rebuildIndexes(snap);
    syncMachineMetaFromSnapshot(snap);
    updateHostBadge(snap);
    updateOfflineBanner(snap);
    renderFilterBar();
    recomputeAndRender({ autoFit: Boolean(options.resetView) });
    if (state.selectedId) {
      if (state.nodeById.has(state.selectedId)) {
        renderInspector(state.nodeById.get(state.selectedId));
      } else {
        closeInspector();
      }
    }
  }

  function applyDiff(diff) {
    if (!diff || typeof diff !== 'object') return;
    if (!state.snapshot || diff.type === 'snapshot' || (Array.isArray(diff.nodes) && diff.machine)) {
      applySnapshot(diff, { resetView: !state.hasFitted });
      return;
    }

    const snap = state.snapshot;
    if (typeof snap.revision === 'number' && typeof diff.revision === 'number') {
      if (diff.revision <= snap.revision) return;
      if (diff.revision > snap.revision + 1) {
        state.pendingResyncRevision = Math.max(state.pendingResyncRevision || 0, diff.revision);
        if (state.resyncInFlight) return;
        const runResync = (reqMachine) => {
          state.resyncInFlight = true;
          let failed = false;
          fetch('/api/snapshot?machine=' + encodeURIComponent(reqMachine), { cache: 'no-store' })
            .then((r) => (r.ok ? r.json() : Promise.reject(new Error('resync_http'))))
            .then((data) => {
              if (data && state.machine === reqMachine && (!state.snapshot || typeof data.revision !== 'number' || typeof state.snapshot.revision !== 'number' || data.revision > state.snapshot.revision)) {
                applySnapshot(data, { resetView: false });
              }
            })
            .catch(() => { failed = true; })
            .finally(() => {
              state.resyncInFlight = false;
              if (state.machine !== reqMachine) return;
              const curRev = state.snapshot && typeof state.snapshot.revision === 'number' ? state.snapshot.revision : 0;
              if (curRev < (state.pendingResyncRevision || 0)) {
                if (failed) setTimeout(() => { if (state.machine === reqMachine && !state.resyncInFlight) runResync(reqMachine); }, 1000);
                else runResync(reqMachine);
              }
            });
        };
        runResync(state.machine);
        return;
      }
    }
    const nodeMap = new Map((snap.nodes || []).map((n) => [n.id, n]));

    const removedNodes = diff.removed_node_ids || diff.nodes_removed || diff.removed_nodes || [];
    for (const item of removedNodes) {
      const id = typeof item === 'string' ? item : item && item.id;
      if (id) nodeMap.delete(id);
    }
    const addedNodes = diff.nodes_added || diff.added_nodes || [];
    for (const n of addedNodes) {
      if (n && n.id) nodeMap.set(n.id, n);
    }
    const updatedNodes = diff.nodes_updated || diff.updated_nodes || [];
    for (const n of updatedNodes) {
      if (n && n.id) nodeMap.set(n.id, Object.assign({}, nodeMap.get(n.id) || {}, n));
    }
    snap.nodes = Array.from(nodeMap.values());

    if (Array.isArray(diff.edges)) {
      snap.edges = diff.edges;
    } else if (
      diff.edges_added || diff.added_edges ||
      diff.removed_edge_ids || diff.edges_removed || diff.removed_edges
    ) {
      const edgeKey = (e) => e.id || ((e.source || e.from) + '->' + (e.target || e.to));
      const edgeMap = new Map((snap.edges || []).map((e) => [edgeKey(e), e]));
      for (const e of (diff.removed_edge_ids || diff.edges_removed || diff.removed_edges || [])) {
        if (typeof e === 'string') edgeMap.delete(e);
        else if (e) edgeMap.delete(edgeKey(e));
      }
      for (const e of (diff.edges_added || diff.added_edges || [])) {
        if (e) edgeMap.set(edgeKey(e), e);
      }
      snap.edges = Array.from(edgeMap.values());
    }

    if (typeof diff.revision === 'number') snap.revision = diff.revision;

    if (Array.isArray(diff.projects)) snap.projects = diff.projects;
    if (diff.stats) snap.stats = diff.stats;
    if (diff.host_status) snap.host_status = diff.host_status;
    if (typeof diff.online === 'boolean') snap.online = diff.online;
    if ('error' in diff) snap.error = diff.error;
    if ('last_seen_at' in diff) snap.last_seen_at = diff.last_seen_at;
    if (diff.generated_at) snap.generated_at = diff.generated_at;
    if (diff.hash) snap.hash = diff.hash;
    if (diff.root_id) snap.root_id = diff.root_id;
    if (diff.machines) snap.machines = diff.machines;

    rebuildIndexes(snap);
    syncMachineMetaFromSnapshot(snap);
    updateHostBadge(snap);
    updateOfflineBanner(snap);
    renderFilterBar();
    recomputeAndRender({ autoFit: false });
    if (state.selectedId) {
      if (state.nodeById.has(state.selectedId)) {
        renderInspector(state.nodeById.get(state.selectedId));
      } else {
        closeInspector();
      }
    }
  }

  function connectSSE(machine) {
    if (state.sseReconnectTimer) {
      clearTimeout(state.sseReconnectTimer);
      state.sseReconnectTimer = null;
    }
    if (state.sse) {
      state.sse.close();
      state.sse = null;
    }
    setSseState('connecting', 'Connecting');
    const url = '/api/events?machine=' + encodeURIComponent(machine);
    const es = new EventSource(url);
    state.sse = es;

    es.onopen = () => {
      if (state.sse !== es) return;
      state.sseBackoffMs = 1000;
      setSseState('live', 'Live');
    };

    es.addEventListener('snapshot', (evt) => {
      if (state.sse !== es) return;
      setSseState('live', 'Live');
      try {
        const data = JSON.parse(evt.data);
        applySnapshot(data, { resetView: !state.hasFitted });
      } catch (_err) {
        // Ignore malformed SSE frame
      }
    });

    es.addEventListener('diff', (evt) => {
      if (state.sse !== es) return;
      setSseState('live', 'Live');
      try {
        const data = JSON.parse(evt.data);
        applyDiff(data);
      } catch (_err) {
        // Ignore malformed SSE frame
      }
    });

    es.addEventListener('ping', () => {
      if (state.sse !== es) return;
      setSseState('live', 'Live');
    });

    es.onerror = () => {
      if (state.sse !== es) return;
      setSseState('reconnecting', 'Reconnecting');
      if (es.readyState === EventSource.CLOSED) {
        const delay = state.sseBackoffMs;
        state.sseBackoffMs = Math.min(10000, Math.round(state.sseBackoffMs * 1.7));
        state.sseReconnectTimer = setTimeout(() => connectSSE(state.machine), delay);
      }
    };
  }

  async function pollHealth() {
    try {
      const res = await fetch('/health', { cache: 'no-store' });
      if (!res.ok) return;
      const data = await res.json();
      const machines = data && data.machines;
      if (machines && typeof machines === 'object') {
        let anyOnline = false;
        let totalCount = 0;
        for (const key of Object.keys(machines)) {
          if (key === 'all') continue;
          const m = machines[key];
          if (!state.machineMeta[key]) state.machineMeta[key] = { online: null, count: 0 };
          if (m && typeof m === 'object') {
            if (typeof m.online === 'boolean') state.machineMeta[key].online = m.online;
            if (typeof m.active_count === 'number') state.machineMeta[key].count = m.active_count;
            else if (typeof m.live_nodes === 'number') state.machineMeta[key].count = m.live_nodes;
            else if (typeof m.total_nodes === 'number') state.machineMeta[key].count = m.total_nodes;
            else if (typeof m.nodes === 'number') state.machineMeta[key].count = m.nodes;
          }
          anyOnline = anyOnline || Boolean(state.machineMeta[key].online);
          totalCount += state.machineMeta[key].count || 0;
        }
        state.machineMeta.all.online = anyOnline;
        state.machineMeta.all.count = totalCount;
        updateMachineTabsUI();
        updateOfflineBanner(state.snapshot);
      }
    } catch (_err) {
      // Ignore transient health poll errors
    }
  }

  function getProjectMeta(node) {
    if (node.project_id && state.projectById.has(node.project_id)) {
      const p = state.projectById.get(node.project_id);
      return {
        id: p.id || p.project_id || node.project_id,
        name: p.title || p.name || node.project_title || node.project_name || node.project_id,
        color: p.color || node.project_color || '#60a5fa',
        emoji: p.emoji || p.badge || node.project_badge || node.project_emoji || '',
      };
    }
    if (node.project_id || node.project_color || node.project_title || node.project_name) {
      return {
        id: node.project_id || '',
        name: node.project_title || node.project_name || node.project_id || 'General',
        color: node.project_color || '#60a5fa',
        emoji: node.project_badge || node.project_emoji || '',
      };
    }
    return { id: '', name: 'General', color: '#71717a', emoji: '' };
  }

  function getAncestors(nodeId) {
    const out = new Set();
    let cur = state.nodeById.get(nodeId);
    while (cur && cur.parent_id) {
      if (out.has(cur.parent_id)) break;
      out.add(cur.parent_id);
      cur = state.nodeById.get(cur.parent_id);
    }
    return out;
  }

  function getDescendants(nodeId) {
    const out = new Set();
    const stack = (state.childrenById.get(nodeId) || []).slice();
    while (stack.length) {
      const id = stack.pop();
      if (out.has(id)) continue;
      out.add(id);
      const kids = state.childrenById.get(id);
      if (kids) {
        for (const k of kids) stack.push(k);
      }
    }
    return out;
  }

  function isCoordinatorNode(node) {
    return Boolean(node && node.kind === 'root' && node.machine === 'local' && node.id !== 'root:all' && !String(node.id || '').startsWith('root:'));
  }

  function hasInactiveAncestor(node, opts) {
    if (!node || node.kind !== 'subagent') return false;
    if (node.status === 'running' || node.status === 'waiting') return false;
    const checkArchived = !(opts && opts.showArchived);
    const checkSettled = !(opts && opts.showSettled);
    const checkSnoozed = !(opts && opts.showSnoozed);
    const ancestors = getAncestors(node.id);
    for (const ancId of ancestors) {
      const anc = state.nodeById.get(ancId);
      if (!anc || anc.kind === 'root' || anc.kind === 'project') continue;
      if (checkArchived && anc.archived) return true;
      if (checkSettled && (anc.settled || anc.status === 'settled')) return true;
      if (checkSnoozed && (anc.snoozed || anc.status === 'snoozed')) return true;
    }
    return false;
  }

  function nodeMatchesBaseVisibility(node) {
    if (node.kind === 'root') return true;
    if (node.archived && !state.showArchived) return false;
    if ((node.settled || node.status === 'settled') && !state.showSettled) return false;
    if ((node.snoozed || node.status === 'snoozed') && !state.showSnoozed) return false;
    if (hasInactiveAncestor(node, { showArchived: state.showArchived, showSettled: state.showSettled, showSnoozed: state.showSnoozed })) return false;
    return true;
  }

  function nodeMatchesSearch(node, query) {
    if (!query) return true;
    const proj = getProjectMeta(node);
    const haystack = [
      node.title,
      node.model,
      node.provider,
      node.id,
      node.raw_id,
      node.status,
      node.kind,
      proj.name,
      node.machine,
      getMachineLabel(node.machine),
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase();
    return haystack.includes(query);
  }

  function computeVisibleGraph() {
    const snap = state.snapshot;
    if (!snap || !Array.isArray(snap.nodes) || !snap.nodes.length) {
      state.visibleNodes = [];
      state.visibleEdges = [];
      return;
    }

    const q = state.searchQuery.trim().toLowerCase();
    const hasStatusFilter = state.activeStatuses.size > 0;
    const hasProjectFilter = state.activeProjects.size > 0;
    const hasExplicitFilter = Boolean(q || hasStatusFilter || hasProjectFilter);

    const matchedIds = new Set();
    for (const node of snap.nodes) {
      if (!nodeMatchesBaseVisibility(node)) continue;
      const isRoot = node.kind === 'root';
      const isProject = node.kind === 'project';
      if (isRoot) {
        if (!hasExplicitFilter) {
          matchedIds.add(node.id);
        } else if (q && !hasStatusFilter && !hasProjectFilter && nodeMatchesSearch(node, q)) {
          matchedIds.add(node.id);
        }
        continue;
      }
      if (isProject) {
        if (q && !hasStatusFilter && (!hasProjectFilter || state.activeProjects.has(node.project_id)) && nodeMatchesSearch(node, q)) {
          matchedIds.add(node.id);
        }
        continue;
      }
      if (hasStatusFilter && !state.activeStatuses.has(node.status)) continue;
      if (hasProjectFilter && !state.activeProjects.has(node.project_id)) continue;
      if (q && !nodeMatchesSearch(node, q)) continue;
      matchedIds.add(node.id);
    }

    const keptIds = new Set(matchedIds);
    for (const id of matchedIds) {
      const anc = getAncestors(id);
      for (const a of anc) {
        if (state.nodeById.has(a)) keptIds.add(a);
      }
    }

    const keptChildrenById = new Map();
    for (const id of keptIds) {
      const node = state.nodeById.get(id);
      if (node && node.parent_id && node.parent_id !== id && keptIds.has(node.parent_id)) {
        if (!keptChildrenById.has(node.parent_id)) keptChildrenById.set(node.parent_id, []);
        keptChildrenById.get(node.parent_id).push(id);
      }
    }
    state.keptChildrenById = keptChildrenById;

    const hiddenByCollapse = new Set();
    if (state.viewMode !== 'office') {
      for (const cid of state.collapsed) {
        if (!keptIds.has(cid)) continue;
        const desc = getDescendants(cid);
        for (const d of desc) hiddenByCollapse.add(d);
      }
    }

    const visibleSet = new Set();
    for (const id of keptIds) {
      if (!hiddenByCollapse.has(id)) visibleSet.add(id);
    }

    const visibleNodes = [];
    for (const node of snap.nodes) {
      if (visibleSet.has(node.id)) visibleNodes.push(node);
    }

    const edgeSet = new Set();
    const visibleEdges = [];
    for (const e of snap.edges || []) {
      const src = e.source || e.from;
      const tgt = e.target || e.to;
      if (src && tgt && src !== tgt && visibleSet.has(src) && visibleSet.has(tgt)) {
        const key = src + '->' + tgt;
        if (!edgeSet.has(key)) {
          edgeSet.add(key);
          visibleEdges.push({ source: src, target: tgt, kind: e.kind || 'lineage' });
        }
      }
    }
    for (const node of visibleNodes) {
      if (node.parent_id && node.parent_id !== node.id && visibleSet.has(node.parent_id)) {
        const key = node.parent_id + '->' + node.id;
        if (!edgeSet.has(key)) {
          edgeSet.add(key);
          visibleEdges.push({ source: node.parent_id, target: node.id, kind: 'lineage' });
        }
      }
    }

    state.visibleNodes = visibleNodes;
    state.visibleEdges = visibleEdges;
  }

  function renderFilterBar() {
    const snap = state.snapshot;
    const nodes = (snap && snap.nodes) || [];

    const statusCounts = {};
    for (const st of STATUS_ORDER) statusCounts[st] = 0;
    for (const n of nodes) {
      if (n.kind === 'root' || n.kind === 'project') continue;
      if (n.archived && !state.showArchived) continue;
      const st = n.status || 'idle';
      if (st in statusCounts) statusCounts[st] += 1;
    }

    clearEl(dom.statusPills);
    for (const st of STATUS_ORDER) {
      const count = statusCounts[st] || 0;
      const btn = el('button', 'status-pill' + (state.activeStatuses.has(st) ? ' is-active' : ''));
      btn.type = 'button';
      btn.dataset.status = st;
      btn.setAttribute('aria-pressed', state.activeStatuses.has(st) ? 'true' : 'false');
      const dot = el('span', 'status-dot');
      dot.style.background = statusColor(st);
      btn.appendChild(dot);
      btn.appendChild(el('span', '', statusLabel(st)));
      btn.appendChild(el('span', 'status-count', String(count)));
      btn.addEventListener('click', () => {
        if (state.activeStatuses.has(st)) {
          state.activeStatuses.delete(st);
        } else {
          state.activeStatuses.add(st);
          if (st === 'settled' && !state.showSettled) {
            state.showSettled = true;
            dom.toggleSettled.checked = true;
          }
          if (st === 'snoozed' && !state.showSnoozed) {
            state.showSnoozed = true;
            dom.toggleSnoozed.checked = true;
          }
        }
        renderFilterBar();
        recomputeAndRender({ autoFit: false });
      });
      dom.statusPills.appendChild(btn);
    }

    const projCounts = new Map();
    for (const n of nodes) {
      if (n.kind === 'root' || n.kind === 'project' || !n.project_id) continue;
      if (!nodeMatchesBaseVisibility(n)) continue;
      projCounts.set(n.project_id, (projCounts.get(n.project_id) || 0) + 1);
    }

    const projects = ((snap && snap.projects) || []).slice().sort((a, b) => {
      const aid = a.id || a.project_id;
      const bid = b.id || b.project_id;
      const diff = (projCounts.get(bid) || 0) - (projCounts.get(aid) || 0);
      if (diff !== 0) return diff;
      return String(a.title || a.name || aid).localeCompare(String(b.title || b.name || bid));
    });

    clearEl(dom.projectLegend);
    for (const p of projects) {
      const pid = p.id || p.project_id;
      if (!pid) continue;
      const count = projCounts.get(pid) || 0;
      if (count === 0 && !state.activeProjects.has(pid)) continue;
      const active = state.activeProjects.has(pid);
      const btn = el('button', 'project-pill' + (active ? ' is-active' : ''));
      btn.type = 'button';
      btn.dataset.project = pid;
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      btn.style.setProperty('--pill-color', p.color || '#60a5fa');
      const dot = el('span', 'project-dot');
      dot.style.background = p.color || '#60a5fa';
      btn.appendChild(dot);
      if (p.emoji || p.badge) {
        btn.appendChild(el('span', 'project-badge', p.emoji || p.badge));
      }
      btn.appendChild(el('span', '', truncate(p.title || p.name || pid, 26)));
      if (state.machine === 'all' && state.machines.length > 1 && p.machine && p.machine !== 'all') {
        btn.appendChild(el('span', 'project-host-tag is-' + p.machine, getMachineLabel(p.machine)));
      }
      btn.appendChild(el('span', 'project-count', String(count)));
      btn.addEventListener('click', () => {
        if (state.activeProjects.has(pid)) {
          state.activeProjects.delete(pid);
        } else {
          state.activeProjects.add(pid);
        }
        renderFilterBar();
        recomputeAndRender({ autoFit: false });
      });
      dom.projectLegend.appendChild(btn);
    }
  }

  function computeTreeLayout() {
    const positions = new Map();
    const visibleSet = new Set(state.visibleNodes.map((n) => n.id));
    const visChildren = new Map();
    for (const n of state.visibleNodes) visChildren.set(n.id, []);
    for (const n of state.visibleNodes) {
      if (n.parent_id && n.parent_id !== n.id && visibleSet.has(n.parent_id)) {
        visChildren.get(n.parent_id).push(n.id);
      }
    }

    const sortOrder = (aId, bId) => {
      const a = state.nodeById.get(aId);
      const b = state.nodeById.get(bId);
      if (!a || !b) return 0;
      const rank = { running: 0, waiting: 1, failed: 2, idle: 3, completed: 4, snoozed: 5, settled: 6 };
      const ra = rank[a.status] ?? 9;
      const rb = rank[b.status] ?? 9;
      if (ra !== rb) return ra - rb;
      return String(a.title || '').localeCompare(String(b.title || ''));
    };
    for (const kids of visChildren.values()) kids.sort(sortOrder);

    const roots = state.visibleNodes
      .filter((n) => !n.parent_id || !visibleSet.has(n.parent_id) || n.parent_id === n.id)
      .sort((a, b) => {
        if (a.id === (state.snapshot && state.snapshot.root_id)) return -1;
        if (b.id === (state.snapshot && state.snapshot.root_id)) return 1;
        if (a.kind === 'root' && b.kind !== 'root') return -1;
        if (b.kind === 'root' && a.kind !== 'root') return 1;
        if (a.machine !== b.machine) return a.machine === 'local' ? -1 : 1;
        return sortOrder(a.id, b.id);
      });

    if (state.viewMode === 'tree' && state.treeOrientation === 'vertical') {
      const visitedVert = new Set();
      let cursorY = 0;
      function placeVertical(id, depth) {
        if (visitedVert.has(id)) return;
        visitedVert.add(id);
        const node = state.nodeById.get(id);
        if (!node) return;
        const dims = nodeDims(node);
        const indentStep = window.innerWidth <= 768 ? 16 : 26;
        const indentX = depth * indentStep;
        const rowY = cursorY;
        const cx = indentX + dims.w / 2;
        const cy = rowY + dims.h / 2;
        positions.set(id, { x: cx, y: cy, w: dims.w, h: dims.h });
        cursorY += dims.h + 14;
        const kids = visChildren.get(id) || [];
        for (const kid of kids) {
          placeVertical(kid, depth + 1);
        }
      }
      for (let i = 0; i < roots.length; i += 1) {
        if (i > 0) cursorY += 28;
        placeVertical(roots[i].id, 0);
      }
      state.treePositions = positions;
      return;
    }

    const subtreeWidths = new Map();
    const visitedMeasure = new Set();
    function measure(id) {
      if (visitedMeasure.has(id)) return LAYOUT.nodeW;
      visitedMeasure.add(id);
      const node = state.nodeById.get(id);
      const dims = nodeDims(node);
      const kids = visChildren.get(id) || [];
      if (!kids.length) {
        subtreeWidths.set(id, dims.w);
        return dims.w;
      }
      let sum = 0;
      for (let i = 0; i < kids.length; i += 1) {
        if (i > 0) sum += LAYOUT.hGap;
        sum += measure(kids[i]);
      }
      const width = Math.max(dims.w, sum);
      subtreeWidths.set(id, width);
      return width;
    }

    const visitedPlace = new Set();
    function place(id, leftX, topY) {
      if (visitedPlace.has(id)) return;
      visitedPlace.add(id);
      const node = state.nodeById.get(id);
      const dims = nodeDims(node);
      const subW = subtreeWidths.get(id) || dims.w;
      const cx = leftX + subW / 2;
      const cy = topY + dims.h / 2;
      positions.set(id, { x: cx, y: cy, w: dims.w, h: dims.h });

      const kids = visChildren.get(id) || [];
      if (!kids.length) return;
      let totalKidsW = 0;
      for (let i = 0; i < kids.length; i += 1) {
        if (i > 0) totalKidsW += LAYOUT.hGap;
        totalKidsW += subtreeWidths.get(kids[i]) || LAYOUT.nodeW;
      }
      let cursorX = cx - totalKidsW / 2;
      const childTopY = topY + dims.h + LAYOUT.vGap;
      for (const kid of kids) {
        const kw = subtreeWidths.get(kid) || LAYOUT.nodeW;
        place(kid, cursorX, childTopY);
        cursorX += kw + LAYOUT.hGap;
      }
    }

    let rootCursorX = 0;
    for (let i = 0; i < roots.length; i += 1) {
      if (i > 0) rootCursorX += LAYOUT.rootGap;
      const w = measure(roots[i].id);
      place(roots[i].id, rootCursorX, 0);
      rootCursorX += w;
    }

    state.treePositions = positions;
  }

  function stopForceSimulation() {
    if (state.forceRaf !== null) {
      cancelAnimationFrame(state.forceRaf);
      state.forceRaf = null;
    }
  }

  function syncForceNodes() {
    const nextMap = new Map();
    const count = state.visibleNodes.length;
    for (let i = 0; i < count; i += 1) {
      const n = state.visibleNodes[i];
      const dims = nodeDims(n);
      const prev = state.forceNodes.get(n.id);
      const treePos = state.treePositions.get(n.id);
      if (prev) {
        prev.w = dims.w;
        prev.h = dims.h;
        nextMap.set(n.id, prev);
      } else {
        const angle = (i / Math.max(1, count)) * Math.PI * 2;
        const radius = 120 + (n.depth || 0) * 95;
        nextMap.set(n.id, {
          id: n.id,
          x: treePos ? treePos.x : Math.cos(angle) * radius,
          y: treePos ? treePos.y : Math.sin(angle) * radius,
          vx: 0,
          vy: 0,
          w: dims.w,
          h: dims.h,
          pinned: n.kind === 'root',
        });
      }
    }
    state.forceNodes = nextMap;
  }

  function startForceSimulation(alpha) {
    stopForceSimulation();
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      for (let i = 0; i < 12; i += 1) stepForceSimulation();
      updateSvgPositions();
      return;
    }
    state.forceAlpha = Math.max(state.forceAlpha, alpha || 0.75);
    const tick = () => {
      if (state.viewMode !== 'graph' || document.hidden) {
        state.forceRaf = null;
        return;
      }
      stepForceSimulation();
      updateSvgPositions();
      state.forceAlpha *= 0.965;
      if (state.forceAlpha > 0.015 || state.dragNodeId) {
        state.forceRaf = requestAnimationFrame(tick);
      } else {
        state.forceRaf = null;
      }
    };
    state.forceRaf = requestAnimationFrame(tick);
  }

  function stepForceSimulation() {
    const list = Array.from(state.forceNodes.values());
    const n = list.length;
    if (!n) return;
    const alpha = Math.max(0.04, state.forceAlpha);
    const repulsion = n > 120 ? 18000 : 28000;
    const springLen = 170;
    const springK = 0.055;
    const gravity = 0.012;
    const damping = 0.82;

    for (let i = 0; i < n; i += 1) {
      const a = list[i];
      for (let j = i + 1; j < n; j += 1) {
        const b = list[j];
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let distSq = dx * dx + dy * dy;
        if (distSq < 1) {
          dx = (Math.random() - 0.5) * 4;
          dy = (Math.random() - 0.5) * 4;
          distSq = dx * dx + dy * dy;
        }
        if (distSq > 900000) continue;
        const dist = Math.sqrt(distSq);
        const minDist = (a.w + b.w) * 0.42;
        let force = (repulsion / distSq) * alpha;
        if (dist < minDist) {
          force += (minDist - dist) * 0.16;
        }
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        if (!a.pinned && a.id !== state.dragNodeId) {
          a.vx -= fx;
          a.vy -= fy;
        }
        if (!b.pinned && b.id !== state.dragNodeId) {
          b.vx += fx;
          b.vy += fy;
        }
      }
    }

    for (const e of state.visibleEdges) {
      const a = state.forceNodes.get(e.source);
      const b = state.forceNodes.get(e.target);
      if (!a || !b) continue;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.sqrt(dx * dx + dy * dy) || 1;
      const pull = (dist - springLen) * springK * alpha;
      const fx = (dx / dist) * pull;
      const fy = (dy / dist) * pull;
      if (!a.pinned && a.id !== state.dragNodeId) {
        a.vx += fx;
        a.vy += fy;
      }
      if (!b.pinned && b.id !== state.dragNodeId) {
        b.vx -= fx;
        b.vy -= fy;
      }
    }

    let cx = 0;
    let cy = 0;
    let rootCount = 0;
    for (const node of list) {
      if (node.pinned) {
        cx += node.x;
        cy += node.y;
        rootCount += 1;
      }
    }
    if (rootCount > 0) {
      cx /= rootCount;
      cy /= rootCount;
    }
    for (const node of list) {
      if (node.pinned || node.id === state.dragNodeId) {
        node.vx = 0;
        node.vy = 0;
        continue;
      }
      node.vx = (node.vx - (node.x - cx) * gravity * alpha) * damping;
      node.vy = (node.vy - (node.y - cy) * gravity * alpha) * damping;
      node.x += clamp(node.vx, -28, 28);
      node.y += clamp(node.vy, -28, 28);
    }
  }

  function getNodePos(id) {
    if (state.viewMode === 'graph') return state.forceNodes.get(id) || state.treePositions.get(id);
    return state.treePositions.get(id);
  }

  function buildEdgePath(srcPos, tgtPos) {
    if (state.viewMode === 'graph') {
      const mx = (srcPos.x + tgtPos.x) / 2;
      const my = (srcPos.y + tgtPos.y) / 2;
      const dx = tgtPos.x - srcPos.x;
      const dy = tgtPos.y - srcPos.y;
      const cx = mx - dy * 0.08;
      const cy = my + dx * 0.08;
      return 'M ' + srcPos.x.toFixed(1) + ' ' + srcPos.y.toFixed(1) +
        ' Q ' + cx.toFixed(1) + ' ' + cy.toFixed(1) +
        ' ' + tgtPos.x.toFixed(1) + ' ' + tgtPos.y.toFixed(1);
    }
    if (state.viewMode === 'tree' && state.treeOrientation === 'vertical') {
      const x1 = srcPos.x - srcPos.w / 2 + 14;
      const y1 = srcPos.y + srcPos.h / 2;
      const x2 = tgtPos.x - tgtPos.w / 2;
      const y2 = tgtPos.y;
      const dx = x2 - x1;
      const dy = y2 - y1;
      const r = Math.min(8, Math.abs(dx), Math.abs(dy));
      const sx = dx >= 0 ? 1 : -1;
      const sy = dy >= 0 ? 1 : -1;
      return 'M ' + x1.toFixed(1) + ' ' + y1.toFixed(1) +
        ' L ' + x1.toFixed(1) + ' ' + (y2 - sy * r).toFixed(1) +
        ' Q ' + x1.toFixed(1) + ' ' + y2.toFixed(1) +
        ', ' + (x1 + sx * r).toFixed(1) + ' ' + y2.toFixed(1) +
        ' L ' + x2.toFixed(1) + ' ' + y2.toFixed(1);
    }
    const x1 = srcPos.x;
    const y1 = srcPos.y + srcPos.h / 2;
    const x2 = tgtPos.x;
    const y2 = tgtPos.y - tgtPos.h / 2;
    const midY = y1 + (y2 - y1) * 0.5;
    return 'M ' + x1.toFixed(1) + ' ' + y1.toFixed(1) +
      ' C ' + x1.toFixed(1) + ' ' + midY.toFixed(1) +
      ', ' + x2.toFixed(1) + ' ' + midY.toFixed(1) +
      ', ' + x2.toFixed(1) + ' ' + y2.toFixed(1);
  }

  function applyWorldTransform() {
    const t = state.transform;
    dom.graphWorld.setAttribute(
      'transform',
      'translate(' + t.x.toFixed(2) + ',' + t.y.toFixed(2) + ') scale(' + t.k.toFixed(4) + ')'
    );
  }

  function updateSvgPositions() {
    const edgeGroups = dom.edgesLayer.children;
    for (let i = 0; i < edgeGroups.length; i += 1) {
      const g = edgeGroups[i];
      const src = getNodePos(g.dataset.source);
      const tgt = getNodePos(g.dataset.target);
      if (!src || !tgt) continue;
      const d = buildEdgePath(src, tgt);
      const paths = g.children;
      for (let j = 0; j < paths.length; j += 1) paths[j].setAttribute('d', d);
    }
    const nodeGroups = dom.nodesLayer.children;
    for (let i = 0; i < nodeGroups.length; i += 1) {
      const g = nodeGroups[i];
      const pos = getNodePos(g.dataset.id);
      if (!pos) continue;
      g.setAttribute('transform', 'translate(' + pos.x.toFixed(1) + ',' + pos.y.toFixed(1) + ')');
    }
  }

  function applyHoverHighlight(hoverId) {
    state.hoveredId = hoverId || null;
    if (!hoverId) {
      for (const g of dom.nodesLayer.children) g.classList.remove('is-dimmed', 'is-highlighted');
      for (const g of dom.edgesLayer.children) g.classList.remove('is-dimmed', 'is-highlighted');
      return;
    }
    const pathIds = new Set([hoverId]);
    for (const a of getAncestors(hoverId)) pathIds.add(a);
    for (const d of getDescendants(hoverId)) pathIds.add(d);

    for (const g of dom.nodesLayer.children) {
      const inPath = pathIds.has(g.dataset.id);
      g.classList.toggle('is-highlighted', inPath);
      g.classList.toggle('is-dimmed', !inPath);
    }
    for (const g of dom.edgesLayer.children) {
      const inPath = pathIds.has(g.dataset.source) && pathIds.has(g.dataset.target);
      g.classList.toggle('is-highlighted', inPath);
      g.classList.toggle('is-dimmed', !inPath);
    }
  }

  function showTooltip(node, evt) {
    if (!node || !evt) return;
    clearEl(dom.hoverTooltip);
    dom.hoverTooltip.appendChild(el('div', 'tooltip-title', node.title || node.id));
    const row = el('div', 'tooltip-row');
    const stDot = el('span', 'status-dot');
    stDot.style.background = statusColor(node.status);
    row.appendChild(stDot);
    row.appendChild(el('span', '', statusLabel(node.status)));
    if (state.machines.length > 1 && node.machine && node.machine !== 'all') {
      row.appendChild(el('span', 'tooltip-machine is-' + node.machine, getMachineLabel(node.machine)));
    }
    if (node.model) row.appendChild(el('span', '', formatShortModel(node.model)));
    const dur = formatDuration(getNodeDurationSec(node));
    if (dur) row.appendChild(el('span', '', dur));
    dom.hoverTooltip.appendChild(row);
    dom.hoverTooltip.classList.remove('hidden');
    positionTooltip(evt);
  }

  function positionTooltip(evt) {
    if (dom.hoverTooltip.classList.contains('hidden')) return;
    const rect = dom.stage.getBoundingClientRect();
    const tipW = dom.hoverTooltip.offsetWidth || 240;
    const tipH = dom.hoverTooltip.offsetHeight || 54;
    let x = evt.clientX - rect.left + 14;
    let y = evt.clientY - rect.top + 14;
    if (x + tipW > rect.width - 10) x = Math.max(10, evt.clientX - rect.left - tipW - 14);
    if (y + tipH > rect.height - 10) y = Math.max(10, evt.clientY - rect.top - tipH - 14);
    dom.hoverTooltip.style.left = x + 'px';
    dom.hoverTooltip.style.top = y + 'px';
  }

  function hideTooltip() {
    dom.hoverTooltip.classList.add('hidden');
  }

  function renderGraph() {
    state.dragNodeId = null;
    state.dragMoved = false;
    clearEl(dom.edgesLayer);
    clearEl(dom.nodesLayer);

    const isEmpty = state.visibleNodes.length === 0;
    dom.emptyState.classList.toggle('hidden', !isEmpty);
    if (isEmpty) return;

    const edgeFrag = document.createDocumentFragment();
    for (const edge of state.visibleEdges) {
      const srcPos = getNodePos(edge.source);
      const tgtPos = getNodePos(edge.target);
      if (!srcPos || !tgtPos) continue;
      const tgtNode = state.nodeById.get(edge.target);
      const proj = tgtNode ? getProjectMeta(tgtNode) : { color: '#64748b' };
      const isRunning = tgtNode && tgtNode.status === 'running';
      const g = svgEl('g', {
        class: 'edge-group' + (isRunning ? ' is-active' : ''),
        'data-source': edge.source,
        'data-target': edge.target,
      });
      const d = buildEdgePath(srcPos, tgtPos);
      g.appendChild(svgEl('path', { class: 'edge-line', d, stroke: proj.color }));
      edgeFrag.appendChild(g);
    }
    dom.edgesLayer.appendChild(edgeFrag);

    const nodeFrag = document.createDocumentFragment();
    for (const node of state.visibleNodes) {
      const pos = getNodePos(node.id);
      if (!pos) continue;
      const dims = nodeDims(node);
      const halfW = dims.w / 2;
      const halfH = dims.h / 2;
      const proj = getProjectMeta(node);
      const stColor = statusColor(node.status);
      const isRunning = node.status === 'running';
      const isSelected = state.selectedId === node.id;
      const forceNode = state.forceNodes.get(node.id);
      const isPinned = state.viewMode === 'graph' && forceNode && forceNode.pinned && !dims.isRoot;
      const allKids = state.keptChildrenById.get(node.id) || [];
      const hasKids = allKids.length > 0;
      const isCollapsed = state.collapsed.has(node.id);

      const classes = ['node-group'];
      if (dims.isRoot) classes.push('is-root');
      if (isRunning) classes.push('is-running');
      if (isSelected) classes.push('is-selected');
      if (isPinned) classes.push('is-pinned');

      const g = svgEl('g', {
        class: classes.join(' '),
        'data-id': node.id,
        'data-host': node.machine || '',
        transform: 'translate(' + pos.x.toFixed(1) + ',' + pos.y.toFixed(1) + ')',
      });

      g.appendChild(svgEl('rect', {
        class: 'node-card',
        x: -halfW,
        y: -halfH,
        width: dims.w,
        height: dims.h,
        rx: 8,
      }));

      g.appendChild(svgEl('rect', {
        class: 'node-accent-bar',
        x: -halfW + 1,
        y: -halfH + 6,
        width: 3.5,
        height: dims.h - 12,
        rx: 2,
        fill: proj.color,
      }));

      const isCoordRoot = isCoordinatorNode(node);
      if (isCoordRoot) {
        g.appendChild(svgEl('image', {
          href: '/static/favicon.svg',
          x: -halfW + 10,
          y: -15,
          width: 30,
          height: 30,
          preserveAspectRatio: 'xMidYMid meet',
          class: 'node-coordinator-avatar',
        }));
        g.appendChild(svgEl('circle', {
          cx: -halfW + 47,
          cy: -7,
          r: 4,
          fill: stColor,
        }));
      } else {
        g.appendChild(svgEl('circle', {
          cx: -halfW + 15,
          cy: -7,
          r: 4,
          fill: stColor,
        }));
      }

      const titlePrefix = (!isCoordRoot && proj.emoji) ? proj.emoji + ' ' : '';
      const titleEl = svgEl('text', {
        class: 'node-title',
        x: isCoordRoot ? -halfW + 57 : -halfW + 25,
        y: -3,
      });
      titleEl.textContent = truncate(titlePrefix + (node.title || node.id), isCoordRoot ? 22 : (dims.isRoot ? 26 : 24));
      g.appendChild(titleEl);

      const showNodeMachineTag =
        state.machine === 'all' &&
        state.machines.length > 1 &&
        node.kind !== 'root' &&
        node.machine &&
        node.machine !== 'all';
      const metaParts = [statusLabel(node.status)];
      if (node.model) metaParts.push(formatShortModel(node.model));
      const dur = formatDuration(getNodeDurationSec(node));
      if (dur) metaParts.push(dur);
      const metaEl = svgEl('text', {
        class: 'node-meta',
        x: isCoordRoot ? -halfW + 45 : -halfW + 13,
        y: 14,
      });
      if (showNodeMachineTag) {
        const tagSpan = svgEl('tspan', {
          class: 'node-machine-tag is-' + node.machine,
        });
        tagSpan.textContent = getMachineLabel(node.machine);
        metaEl.appendChild(tagSpan);
        const restSpan = svgEl('tspan', {});
        restSpan.textContent = ' \u00b7 ' + truncate(metaParts.join(' \u00b7 '), 24);
        metaEl.appendChild(restSpan);
      } else {
        metaEl.textContent = truncate(metaParts.join(' \u00b7 '), 30);
      }
      g.appendChild(metaEl);

      if (hasKids && state.viewMode === 'tree') {
        const pillTransform = state.treeOrientation === 'vertical'
          ? 'translate(' + halfW + ',0)'
          : 'translate(0,' + halfH + ')';
        const pillG = svgEl('g', {
          class: 'node-collapse-hit',
          transform: pillTransform,
        });
        pillG.appendChild(svgEl('rect', {
          class: 'node-collapse-bg',
          x: -16,
          y: -8,
          width: 32,
          height: 16,
          rx: 8,
        }));
        const pillText = svgEl('text', { class: 'node-collapse-text', x: 0, y: 0 });
        pillText.textContent = isCollapsed ? '+' + allKids.length : '\u2212';
        pillG.appendChild(pillText);
        pillG.addEventListener('pointerdown', (evt) => evt.stopPropagation());
        pillG.addEventListener('click', (evt) => {
          evt.stopPropagation();
          toggleCollapseNode(node.id);
        });
        g.appendChild(pillG);
      }

      g.addEventListener('pointerenter', (evt) => {
        if (state.isPanning || state.dragNodeId) return;
        applyHoverHighlight(node.id);
        showTooltip(node, evt);
      });
      g.addEventListener('pointermove', (evt) => {
        if (state.isPanning || state.dragNodeId) return;
        positionTooltip(evt);
      });
      g.addEventListener('pointerleave', () => {
        if (state.dragNodeId) return;
        applyHoverHighlight(null);
        hideTooltip();
      });
      g.addEventListener('pointerdown', (evt) => {
        if (state.viewMode !== 'graph' || evt.button !== 0) return;
        evt.stopPropagation();
        const fn = state.forceNodes.get(node.id);
        if (!fn) return;
        state.dragNodeId = node.id;
        state.dragMoved = false;
        const worldPt = screenToWorld(evt.clientX, evt.clientY);
        state.dragOffset = { x: fn.x - worldPt.x, y: fn.y - worldPt.y };
        g.classList.add('is-dragging');
        try { g.setPointerCapture(evt.pointerId); } catch (_e) { /* ignore */ }
        startForceSimulation(0.35);
      });
      g.addEventListener('pointermove', (evt) => {
        if (state.dragNodeId !== node.id) return;
        const fn = state.forceNodes.get(node.id);
        if (!fn) return;
        const worldPt = screenToWorld(evt.clientX, evt.clientY);
        fn.x = worldPt.x + state.dragOffset.x;
        fn.y = worldPt.y + state.dragOffset.y;
        fn.pinned = true;
        state.dragMoved = true;
        g.classList.add('is-pinned');
        updateSvgPositions();
      });
      const endDrag = (evt, allowSelect) => {
        if (state.dragNodeId !== node.id) return;
        g.classList.remove('is-dragging');
        try { g.releasePointerCapture(evt.pointerId); } catch (_e) { /* ignore */ }
        const moved = state.dragMoved;
        state.dragNodeId = null;
        state.dragMoved = false;
        if (allowSelect && !moved) selectNode(node.id);
      };
      g.addEventListener('pointerup', (evt) => endDrag(evt, true));
      g.addEventListener('pointercancel', (evt) => endDrag(evt, false));
      g.addEventListener('click', (evt) => {
        evt.stopPropagation();
        if (state.viewMode === 'graph') return;
        selectNode(node.id);
      });

      nodeFrag.appendChild(g);
    }
    dom.nodesLayer.appendChild(nodeFrag);

    if (state.hoveredId && state.nodeById.has(state.hoveredId)) {
      applyHoverHighlight(state.hoveredId);
    }
  }

  function renderOfficeView() {
    const officeEl = dom.officeViewport;
    if (!officeEl || !state.snapshot) return;
    if (window.OfficeView && typeof window.OfficeView.render === 'function') {
      window.OfficeView.render(officeEl, {
        snapshot: state.snapshot,
        visibleNodes: state.visibleNodes,
        visibleEdges: state.visibleEdges,
        projects: state.snapshot.projects,
        selectedId: state.selectedId,
        activeMachine: state.machine,
        machineLabels: state.machineLabels,
        onSelectNode: (id) => selectNode(id),
        onHoverNode: (node, evt) => showTooltip(node, evt),
        onLeaveNode: () => hideTooltip(),
      });
    } else {
      clearEl(officeEl);
      const empty = el('div', 'empty-state');
      empty.appendChild(el('p', 'empty-state-title', 'Office view unavailable'));
      empty.appendChild(el('p', 'empty-state-sub', 'office.js did not register window.OfficeView.render.'));
      officeEl.appendChild(empty);
    }
  }

  function updateCollapseButtonLabel() {
    dom.btnCollapseAll.textContent = state.collapsed.size > 0 ? 'Expand' : 'Collapse';
  }

  function updateTreeOrientUI() {
    const isTree = state.viewMode === 'tree';
    const isVert = state.treeOrientation === 'vertical';
    dom.graphViewport.dataset.orient = state.treeOrientation;
    if (!dom.btnTreeOrient) return;
    dom.btnTreeOrient.classList.toggle('hidden', !isTree);
    dom.btnTreeOrient.classList.toggle('is-active', isVert);
    dom.btnTreeOrient.setAttribute('aria-pressed', isVert ? 'true' : 'false');
    dom.btnTreeOrient.dataset.orient = state.treeOrientation;
    dom.btnTreeOrient.textContent = isVert ? 'Vertical' : 'Horizontal';
  }

  function toggleTreeOrientation() {
    if (state.viewMode !== 'tree') return;
    state.treeOrientation = state.treeOrientation === 'vertical' ? 'horizontal' : 'vertical';
    updateTreeOrientUI();
    recomputeAndRender({ autoFit: true });
  }

  function syncViewModeUI() {
    const mode = state.viewMode;
    const isOffice = mode === 'office';
    for (const btn of dom.viewBtns) {
      const active = btn.dataset.view === mode;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    }
    if (dom.graphViewport) dom.graphViewport.classList.toggle('hidden', isOffice);
    if (dom.canvasControls) dom.canvasControls.classList.toggle('hidden', isOffice);
    if (dom.officeViewport) dom.officeViewport.classList.toggle('hidden', !isOffice);
    updateTreeOrientUI();
  }

  function recomputeAndRender(opts) {
    const options = opts || {};
    computeVisibleGraph();
    updateCollapseButtonLabel();
    syncViewModeUI();

    const isOffice = state.viewMode === 'office';

    if (isOffice) {
      stopForceSimulation();
      renderOfficeView();
      return;
    }

    computeTreeLayout();
    if (state.viewMode === 'graph') {
      syncForceNodes();
      renderGraph();
      startForceSimulation(0.65);
    } else {
      stopForceSimulation();
      renderGraph();
    }

    if (options.autoFit || !state.hasFitted) {
      fitGraphToViewport();
      state.hasFitted = true;
    } else {
      applyWorldTransform();
    }
  }

  function selectNode(id) {
    const node = state.nodeById.get(id);
    if (!node) return;
    state.selectedId = id;
    for (const g of dom.nodesLayer.children) {
      g.classList.toggle('is-selected', g.dataset.id === id);
    }
    renderInspector(node);
    if (state.viewMode === 'office') renderOfficeView();
  }

  function closeInspector() {
    state.selectedId = null;
    dom.inspector.classList.add('is-closed');
    for (const g of dom.nodesLayer.children) g.classList.remove('is-selected');
    if (state.viewMode === 'office') renderOfficeView();
  }

  function renderInspector(node) {
    dom.inspector.classList.remove('is-closed');
    clearEl(dom.inspectorBadges);
    clearEl(dom.inspectorBody);

    const proj = getProjectMeta(node);

    const kindBadge = el('span', 'badge', (node.kind || 'thread').toUpperCase());
    dom.inspectorBadges.appendChild(kindBadge);

    const stBadge = el('span', 'badge');
    const stDot = el('span', 'status-dot');
    stDot.style.background = statusColor(node.status);
    stBadge.appendChild(stDot);
    stBadge.appendChild(el('span', '', statusLabel(node.status)));
    dom.inspectorBadges.appendChild(stBadge);

    if (node.model) {
      dom.inspectorBadges.appendChild(el('span', 'badge badge-mono', node.model));
    }

    if (isCoordinatorNode(node)) {
      const titleRow = el('div', 'inspector-title-row');
      const av = el('img', 'inspector-coordinator-avatar');
      av.src = '/static/favicon.svg';
      av.alt = 'Coordinator';
      titleRow.appendChild(av);
      titleRow.appendChild(el('h2', 'inspector-title', node.title || node.id));
      dom.inspectorBody.appendChild(titleRow);
    } else {
      dom.inspectorBody.appendChild(el('h2', 'inspector-title', node.title || node.id));
    }

    const projChip = el('span', 'badge');
    const projDot = el('span', 'project-dot');
    projDot.style.background = proj.color;
    projChip.appendChild(projDot);
    projChip.appendChild(el('span', '', (proj.emoji ? proj.emoji + ' ' : '') + proj.name));
    const chipRow = el('div', 'inspector-actions');
    chipRow.appendChild(projChip);
    if (node.machine) {
      const machineLabel = getMachineLabel(node.machine);
      chipRow.appendChild(el('span', 'badge badge-mono badge-machine is-' + node.machine, machineLabel));
    }
    dom.inspectorBody.appendChild(chipRow);

    if (isSafeT3Link(node.t3_link)) {
      const actions = el('div', 'inspector-actions');
      const openLink = el('a', 'action-link', 'Open in T3');
      openLink.href = node.t3_link;
      actions.appendChild(openLink);

      const copyBtn = el('button', 'action-btn', 'Copy Link');
      copyBtn.type = 'button';
      copyBtn.addEventListener('click', async () => {
        let copied = false;
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(node.t3_link);
            copied = true;
          }
        } catch (_e) {
          copied = false;
        }
        if (!copied) {
          const ta = document.createElement('textarea');
          ta.value = node.t3_link;
          ta.setAttribute('readonly', '');
          ta.style.position = 'fixed';
          ta.style.opacity = '0';
          document.body.appendChild(ta);
          ta.select();
          try { copied = document.execCommand('copy'); } catch (_e) { copied = false; }
          document.body.removeChild(ta);
        }
        copyBtn.textContent = copied ? 'Copied' : 'Copy failed';
        copyBtn.classList.toggle('is-copied', copied);
        setTimeout(() => {
          copyBtn.textContent = 'Copy Link';
          copyBtn.classList.remove('is-copied');
        }, 1600);
      });
      actions.appendChild(copyBtn);
      dom.inspectorBody.appendChild(actions);
    }

    const grid = el('div', 'inspector-grid');
    const addRow = (label, value) => {
      grid.appendChild(el('div', 'inspector-label', label));
      grid.appendChild(el('div', 'inspector-value', value));
    };
    addRow('Duration', formatDuration(getNodeDurationSec(node)) || 'n/a');
    addRow('Updated', formatRelativeTime(node.updated_at));
    addRow('Depth', String(node.depth ?? 0));
    if (node.provider) addRow('Provider', String(node.provider));
    addRow('ID', String(node.raw_id || node.id));
    dom.inspectorBody.appendChild(grid);

    if (node.parent_id && state.nodeById.has(node.parent_id)) {
      const parentNode = state.nodeById.get(node.parent_id);
      const sec = el('div', 'inspector-section');
      sec.appendChild(el('h3', 'inspector-section-title', 'Parent'));
      const btn = el('button', 'node-link-btn');
      btn.type = 'button';
      btn.appendChild(el('span', 'node-link-title', parentNode.title || parentNode.id));
      btn.appendChild(el('span', 'status-count', statusLabel(parentNode.status)));
      btn.addEventListener('click', () => focusAndSelectNode(parentNode.id));
      sec.appendChild(btn);
      dom.inspectorBody.appendChild(sec);
    }

    const childIds = state.childrenById.get(node.id) || [];
    const childSec = el('div', 'inspector-section');
    childSec.appendChild(el('h3', 'inspector-section-title', 'Children (' + childIds.length + ')'));
    if (childIds.length) {
      const list = el('div', 'child-list');
      const maxShow = 24;
      for (let i = 0; i < Math.min(childIds.length, maxShow); i += 1) {
        const child = state.nodeById.get(childIds[i]);
        if (!child) continue;
        const btn = el('button', 'node-link-btn');
        btn.type = 'button';
        btn.appendChild(el('span', 'node-link-title', child.title || child.id));
        btn.appendChild(el('span', 'status-count', statusLabel(child.status)));
        btn.addEventListener('click', () => focusAndSelectNode(child.id));
        list.appendChild(btn);
      }
      childSec.appendChild(list);
      if (childIds.length > maxShow) {
        childSec.appendChild(el('div', 'child-more', '+' + (childIds.length - maxShow) + ' more children'));
      }
    } else {
      childSec.appendChild(el('div', 'child-more', 'No child agents'));
    }
    dom.inspectorBody.appendChild(childSec);

    if (node.snippet) {
      const snipSec = el('div', 'inspector-section');
      snipSec.appendChild(el('h3', 'inspector-section-title', 'Latest activity'));
      const pre = el('pre', 'snippet-box');
      pre.textContent = String(node.snippet);
      snipSec.appendChild(pre);
      dom.inspectorBody.appendChild(snipSec);
    }
  }

  function focusAndSelectNode(id) {
    const target = state.nodeById.get(id);
    let needsRender = false;
    if (target) {
      if (target.archived && !state.showArchived) {
        state.showArchived = true;
        dom.toggleArchived.checked = true;
        needsRender = true;
      }
      if (target.status === 'settled' && !state.showSettled) {
        state.showSettled = true;
        dom.toggleSettled.checked = true;
        needsRender = true;
      }
      if (target.status === 'snoozed' && !state.showSnoozed) {
        state.showSnoozed = true;
        dom.toggleSnoozed.checked = true;
        needsRender = true;
      }
      if (state.activeStatuses.size > 0 && target.kind !== 'root' && target.kind !== 'project' && !state.activeStatuses.has(target.status)) {
        state.activeStatuses.clear();
        needsRender = true;
      }
      if (state.activeProjects.size > 0 && target.project_id && !state.activeProjects.has(target.project_id)) {
        state.activeProjects.clear();
        needsRender = true;
      }
      if (state.searchQuery.trim() && !nodeMatchesSearch(target, state.searchQuery.trim().toLowerCase())) {
        state.searchQuery = '';
        dom.searchInput.value = '';
        dom.searchClear.classList.add('hidden');
        dom.searchKbd.classList.remove('hidden');
        needsRender = true;
      }
    }
    const anc = getAncestors(id);
    for (const a of anc) {
      if (state.collapsed.delete(a)) needsRender = true;
    }
    if (needsRender) {
      renderFilterBar();
      recomputeAndRender({ autoFit: false });
    }
    selectNode(id);
    if (state.viewMode !== 'office') centerOnNode(id);
  }

  function screenToWorld(clientX, clientY) {
    const rect = dom.graphViewport.getBoundingClientRect();
    const sx = clientX - rect.left;
    const sy = clientY - rect.top;
    return {
      x: (sx - state.transform.x) / state.transform.k,
      y: (sy - state.transform.y) / state.transform.k,
    };
  }

  function zoomAt(clientX, clientY, factor) {
    const rect = dom.graphViewport.getBoundingClientRect();
    const sx = clientX - rect.left;
    const sy = clientY - rect.top;
    const oldK = state.transform.k;
    const nextK = clamp(oldK * factor, LAYOUT.minZoom, LAYOUT.maxZoom);
    const ratio = nextK / oldK;
    state.transform.x = sx - (sx - state.transform.x) * ratio;
    state.transform.y = sy - (sy - state.transform.y) * ratio;
    state.transform.k = nextK;
    applyWorldTransform();
  }

  function zoomByCenter(factor) {
    const rect = dom.graphViewport.getBoundingClientRect();
    zoomAt(rect.left + rect.width / 2, rect.top + rect.height / 2, factor);
  }

  function fitGraphToViewport() {
    const rect = dom.graphViewport.getBoundingClientRect();
    if (!rect.width || !rect.height || !state.visibleNodes.length) return;
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const node of state.visibleNodes) {
      const pos = getNodePos(node.id);
      if (!pos) continue;
      minX = Math.min(minX, pos.x - pos.w / 2);
      maxX = Math.max(maxX, pos.x + pos.w / 2);
      minY = Math.min(minY, pos.y - pos.h / 2);
      maxY = Math.max(maxY, pos.y + pos.h / 2);
    }
    if (!Number.isFinite(minX)) return;
    const pad = (state.viewMode === 'tree' && state.treeOrientation === 'vertical' && rect.width <= 768) ? 14 : 48;
    const contentW = Math.max(1, maxX - minX);
    const contentH = Math.max(1, maxY - minY);
    if (state.viewMode === 'tree' && state.treeOrientation === 'vertical') {
      const k = clamp((rect.width - pad * 2) / contentW, 0.65, 1.05);
      const scaledW = contentW * k;
      const scaledH = contentH * k;
      state.transform.k = k;
      state.transform.x = scaledW <= rect.width - pad * 2
        ? rect.width / 2 - ((minX + maxX) / 2) * k
        : pad - minX * k;
      state.transform.y = scaledH > rect.height - pad * 2
        ? pad - minY * k
        : rect.height / 2 - ((minY + maxY) / 2) * k;
      applyWorldTransform();
      return;
    }
    const scaleX = (rect.width - pad * 2) / contentW;
    const scaleY = (rect.height - pad * 2) / contentH;
    const k = clamp(Math.min(scaleX, scaleY, 1.15), LAYOUT.minZoom, LAYOUT.maxZoom);
    state.transform.k = k;
    state.transform.x = rect.width / 2 - ((minX + maxX) / 2) * k;
    state.transform.y = rect.height / 2 - ((minY + maxY) / 2) * k;
    applyWorldTransform();
  }

  function centerOnNode(id) {
    const rect = dom.graphViewport.getBoundingClientRect();
    const pos = getNodePos(id);
    if (!rect.width || !rect.height || !pos) return;
    state.transform.x = rect.width / 2 - pos.x * state.transform.k;
    state.transform.y = rect.height / 2 - pos.y * state.transform.k;
    applyWorldTransform();
  }

  function centerOnRoot() {
    const rootId = (state.snapshot && state.snapshot.root_id) ||
      (state.visibleNodes[0] && state.visibleNodes[0].id);
    if (rootId) centerOnNode(rootId);
  }

  function toggleCollapseNode(id) {
    if (state.collapsed.has(id)) state.collapsed.delete(id);
    else state.collapsed.add(id);
    recomputeAndRender({ autoFit: false });
  }

  function toggleCollapseAll() {
    if (state.collapsed.size > 0) {
      state.collapsed.clear();
    } else {
      for (const n of state.visibleNodes) {
        const kids = state.keptChildrenById.get(n.id) || [];
        if (kids.length > 0 && n.kind !== 'root' && n.depth >= 1) {
          state.collapsed.add(n.id);
        }
      }
      if (state.collapsed.size === 0) {
        for (const n of state.visibleNodes) {
          const kids = state.keptChildrenById.get(n.id) || [];
          if (kids.length > 0) state.collapsed.add(n.id);
        }
      }
    }
    recomputeAndRender({ autoFit: false });
  }

  function setViewMode(mode) {
    if (!VALID_VIEW_MODES.includes(mode) || mode === state.viewMode) return;
    state.viewMode = mode;
    try {
      localStorage.setItem('atv.viewMode', mode);
    } catch (_) {}
    try {
      const url = new URL(window.location.href);
      url.searchParams.set('view', mode);
      history.replaceState(null, '', url.pathname + url.search + url.hash);
    } catch (_) {}
    syncViewModeUI();
    hideTooltip();
    applyHoverHighlight(null);
    recomputeAndRender({ autoFit: mode !== 'office' && !state.hasFitted });
  }

  function switchMachine(machine) {
    const validIds = state.machines.map((m) => m.id);
    if (!validIds.includes(machine) || machine === state.machine) return;
    state.machine = machine;
    try {
      localStorage.setItem('atv.machine', machine);
    } catch (_) {}
    try {
      const url = new URL(window.location.href);
      url.searchParams.set('machine', machine);
      history.replaceState(null, '', url.pathname + url.search + url.hash);
    } catch (_) {}
    state.snapshot = null;
    state.resyncInFlight = false;
    state.pendingResyncRevision = 0;
    state.hasFitted = false;
    state.collapsed.clear();
    state.activeProjects.clear();
    state.forceNodes.clear();
    stopForceSimulation();
    rebuildIndexes(null);
    closeInspector();
    hideTooltip();
    updateHostBadge(null);
    updateOfflineBanner(null);
    renderFilterBar();
    clearEl(dom.edgesLayer);
    clearEl(dom.nodesLayer);
    if (window.OfficeView && typeof window.OfficeView.reset === 'function') {
      window.OfficeView.reset();
    } else {
      clearEl(dom.officeViewport);
    }
    updateMachineTabsUI();
    connectSSE(machine);
  }

  function resetFilters() {
    state.searchQuery = '';
    dom.searchInput.value = '';
    dom.searchClear.classList.add('hidden');
    dom.searchKbd.classList.remove('hidden');
    state.activeStatuses.clear();
    state.activeProjects.clear();
    state.showSettled = false;
    state.showSnoozed = false;
    state.showArchived = false;
    dom.toggleSettled.checked = false;
    dom.toggleSnoozed.checked = false;
    dom.toggleArchived.checked = false;
    state.collapsed.clear();
    renderFilterBar();
    recomputeAndRender({ autoFit: true });
  }

  function bindViewportInteractions() {
    const vp = dom.graphViewport;

    vp.addEventListener('wheel', (evt) => {
      evt.preventDefault();
      const factor = evt.deltaY < 0 ? 1.12 : 1 / 1.12;
      zoomAt(evt.clientX, evt.clientY, factor);
    }, { passive: false });

    vp.addEventListener('pointerdown', (evt) => {
      if (evt.target.closest && evt.target.closest('.canvas-controls, .empty-state')) return;
      if (evt.button !== 0 && evt.pointerType === 'mouse') return;
      state.pointers.set(evt.pointerId, { x: evt.clientX, y: evt.clientY });

      if (state.pointers.size === 1) {
        state.isPanning = true;
        state.panStart = {
          x: evt.clientX,
          y: evt.clientY,
          tx: state.transform.x,
          ty: state.transform.y,
          captured: false,
          pointerId: evt.pointerId,
        };
      } else if (state.pointers.size === 2) {
        state.isPanning = false;
        vp.classList.remove('is-panning');
        try { vp.setPointerCapture(evt.pointerId); } catch (_e) { /* ignore */ }
        const pts = Array.from(state.pointers.values());
        const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y) || 1;
        state.pinchStart = {
          dist,
          midX: (pts[0].x + pts[1].x) / 2,
          midY: (pts[0].y + pts[1].y) / 2,
          k: state.transform.k,
          tx: state.transform.x,
          ty: state.transform.y,
        };
      }
    });

    vp.addEventListener('pointermove', (evt) => {
      if (!state.pointers.has(evt.pointerId)) return;
      state.pointers.set(evt.pointerId, { x: evt.clientX, y: evt.clientY });

      if (state.pointers.size === 2 && state.pinchStart) {
        const pts = Array.from(state.pointers.values());
        const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y) || 1;
        const midX = (pts[0].x + pts[1].x) / 2;
        const midY = (pts[0].y + pts[1].y) / 2;
        const rect = vp.getBoundingClientRect();
        const nextK = clamp(state.pinchStart.k * (dist / state.pinchStart.dist), LAYOUT.minZoom, LAYOUT.maxZoom);
        const ratio = nextK / state.pinchStart.k;
        const sx0 = state.pinchStart.midX - rect.left;
        const sy0 = state.pinchStart.midY - rect.top;
        const sx1 = midX - rect.left;
        const sy1 = midY - rect.top;
        state.transform.k = nextK;
        state.transform.x = sx1 - (sx0 - state.pinchStart.tx) * ratio;
        state.transform.y = sy1 - (sy0 - state.pinchStart.ty) * ratio;
        applyWorldTransform();
        return;
      }

      if (state.isPanning) {
        const dx = evt.clientX - state.panStart.x;
        const dy = evt.clientY - state.panStart.y;
        if (!state.panStart.captured) {
          if (Math.hypot(dx, dy) < 4) return;
          state.panStart.captured = true;
          vp.classList.add('is-panning');
          try { vp.setPointerCapture(evt.pointerId); } catch (_e) { /* ignore */ }
        }
        state.transform.x = state.panStart.tx + dx;
        state.transform.y = state.panStart.ty + dy;
        applyWorldTransform();
      }
    });

    const endPointer = (evt) => {
      state.pointers.delete(evt.pointerId);
      if (state.pointers.size < 2) state.pinchStart = null;
      if (state.pointers.size === 0) {
        state.isPanning = false;
        vp.classList.remove('is-panning');
      }
    };
    vp.addEventListener('pointerup', endPointer);
    vp.addEventListener('pointercancel', endPointer);
  }

  function bindUIEvents() {
    for (const btn of dom.machineTabs) {
      btn.addEventListener('click', () => switchMachine(btn.dataset.machine));
    }
    for (const btn of dom.viewBtns) {
      btn.addEventListener('click', () => setViewMode(btn.dataset.view));
    }

    dom.mobileFiltersBtn.addEventListener('click', () => {
      const open = dom.filterBar.classList.toggle('is-open');
      dom.mobileFiltersBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });

    dom.searchInput.addEventListener('input', () => {
      state.searchQuery = dom.searchInput.value;
      const hasVal = state.searchQuery.length > 0;
      dom.searchClear.classList.toggle('hidden', !hasVal);
      dom.searchKbd.classList.toggle('hidden', hasVal);
      recomputeAndRender({ autoFit: false });
    });

    dom.searchClear.addEventListener('click', () => {
      state.searchQuery = '';
      dom.searchInput.value = '';
      dom.searchClear.classList.add('hidden');
      dom.searchKbd.classList.remove('hidden');
      recomputeAndRender({ autoFit: false });
      dom.searchInput.focus();
    });

    dom.toggleSettled.addEventListener('change', () => {
      state.showSettled = dom.toggleSettled.checked;
      if (!state.showSettled) state.activeStatuses.delete('settled');
      renderFilterBar();
      recomputeAndRender({ autoFit: false });
    });
    dom.toggleSnoozed.addEventListener('change', () => {
      state.showSnoozed = dom.toggleSnoozed.checked;
      if (!state.showSnoozed) state.activeStatuses.delete('snoozed');
      renderFilterBar();
      recomputeAndRender({ autoFit: false });
    });
    dom.toggleArchived.addEventListener('change', () => {
      state.showArchived = dom.toggleArchived.checked;
      renderFilterBar();
      recomputeAndRender({ autoFit: false });
    });

    dom.resetFiltersBtn.addEventListener('click', resetFilters);
    dom.inspectorClose.addEventListener('click', closeInspector);

    dom.btnZoomIn.addEventListener('click', () => zoomByCenter(1.2));
    dom.btnZoomOut.addEventListener('click', () => zoomByCenter(1 / 1.2));
    dom.btnFit.addEventListener('click', fitGraphToViewport);
    dom.btnCenterRoot.addEventListener('click', centerOnRoot);
    dom.btnCollapseAll.addEventListener('click', toggleCollapseAll);
    if (dom.btnTreeOrient) {
      dom.btnTreeOrient.addEventListener('click', toggleTreeOrientation);
    }

    document.addEventListener('keydown', (evt) => {
      const tag = document.activeElement && document.activeElement.tagName;
      const inInput = tag === 'INPUT' || tag === 'TEXTAREA';
      if (evt.key === '/' && !inInput) {
        evt.preventDefault();
        dom.searchInput.focus();
        return;
      }
      if (evt.key === 'Escape') {
        if (inInput && document.activeElement === dom.searchInput) {
          if (dom.searchInput.value) {
            state.searchQuery = '';
            dom.searchInput.value = '';
            dom.searchClear.classList.add('hidden');
            dom.searchKbd.classList.remove('hidden');
            recomputeAndRender({ autoFit: false });
          }
          dom.searchInput.blur();
        } else if (state.selectedId) {
          closeInspector();
        }
        return;
      }
      if (inInput || state.viewMode === 'office') return;
      if (evt.key === 'f' || evt.key === 'F') fitGraphToViewport();
      else if (evt.key === 'r' || evt.key === 'R') centerOnRoot();
      else if (evt.key === '+' || evt.key === '=') zoomByCenter(1.2);
      else if (evt.key === '-') zoomByCenter(1 / 1.2);
    });
  }

  async function init() {
    bindUIEvents();
    bindViewportInteractions();
    await loadConfig();
    syncViewModeUI();
    connectSSE(state.machine);
    pollHealth();
    state.healthTimer = setInterval(pollHealth, 10000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
