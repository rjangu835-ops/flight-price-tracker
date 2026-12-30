/* Flight Price Tracker Dashboard — GitHub Pages Client */
(() => {
  'use strict';

  const ROUTE_META = {
    'IMF-DEL': { origin: 'IMF', destination: 'DEL', cityPair: 'Imphal → New Delhi', colorVar: '--route-imf-del' },
    'DEL-IMF': { origin: 'DEL', destination: 'IMF', cityPair: 'New Delhi → Imphal', colorVar: '--route-del-imf' },
    'IMF-JAI': { origin: 'IMF', destination: 'JAI', cityPair: 'Imphal → Jaipur', colorVar: '--route-imf-jai' },
    'JAI-IMF': { origin: 'JAI', destination: 'IMF', cityPair: 'Jaipur → Imphal', colorVar: '--route-jai-imf' },
  };

  const state = {
    data: null,
    config: null,
    selectedRoute: 'ALL',
    rangeDays: 30,
    showTargets: true,
    belowOnly: false,
    sortKey: 'date',
    sortDir: 'desc',
    chart: null,
  };

  const inrFormatter = new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: 0,
  });

  function formatINR(value) {
    if (value == null || Number.isNaN(Number(value))) return '—';
    return inrFormatter.format(Number(value));
  }

  function formatDuration(minutes) {
    if (!minutes || minutes <= 0) return '—';
    const h = Math.floor(minutes / 60);
    const m = minutes % 60;
    return h > 0 ? `${h}h ${m}m` : `${m}m`;
  }

  function formatStops(stops) {
    if (stops === 0) return 'Non-stop';
    if (stops === 1) return '1 stop';
    if (typeof stops === 'number') return `${stops} stops`;
    return '—';
  }

  function formatShortDate(isoDate) {
    if (!isoDate) return '—';
    const parts = isoDate.split('-');
    if (parts.length !== 3) return isoDate;
    const d = new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2])));
    return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' });
  }

  function formatTimestamp(ts) {
    if (!ts) return '—';
    const d = new Date(ts);
    if (Number.isNaN(d.getTime())) return ts;
    return d.toLocaleString('en-IN', {
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hour12: true,
      timeZone: 'Asia/Kolkata',
    }) + ' IST';
  }

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function escapeHtml(str) {
    return String(str ?? '')
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;')
      .replaceAll("'", '&#39;');
  }

  function safeUrl(url) {
    if (!url || typeof url !== 'string') return '';
    try {
      const parsed = new URL(url);
      return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : '';
    } catch {
      return '';
    }
  }

  function getRouteIds() {
    if (state.config?.routes?.length) {
      return state.config.routes.map((r) => r.id);
    }
    if (state.data?.routes) {
      return Object.keys(state.data.routes);
    }
    return Object.keys(ROUTE_META);
  }

  function getRouteConfig(routeId) {
    const cfg = state.config?.routes?.find((r) => r.id === routeId);
    const meta = ROUTE_META[routeId] || {};
    const routeData = state.data?.routes?.[routeId] || {};
    return {
      id: routeId,
      origin: cfg?.origin || routeData.origin || meta.origin || routeId.split('-')[0],
      destination: cfg?.destination || routeData.destination || meta.destination || routeId.split('-')[1],
      cityPair: cfg?.origin_city && cfg?.destination_city
        ? `${cfg.origin_city} → ${cfg.destination_city}`
        : routeData.label || meta.cityPair || routeId,
      target: cfg?.target_price_inr ?? null,
      colorVar: meta.colorVar || '--route-imf-del',
      history: Array.isArray(routeData.history) ? routeData.history : [],
    };
  }

  function filterByRange(entries) {
    if (!state.rangeDays || state.rangeDays <= 0) return entries;
    const dates = entries.map((e) => e.date).filter(Boolean).sort();
    if (!dates.length) return entries;
    // Anchor range to the latest recorded date so historical/sample views still slice cleanly
    const latest = new Date(`${dates[dates.length - 1]}T00:00:00Z`);
    const cutoff = new Date(latest.getTime() - (state.rangeDays - 1) * 86400000);
    return entries.filter((e) => new Date(`${e.date}T00:00:00Z`) >= cutoff);
  }

  function getAllRows() {
    const rows = [];
    for (const id of getRouteIds()) {
      const info = getRouteConfig(id);
      for (const entry of info.history) {
        if (entry.price_inr == null) continue;
        rows.push({
          ...entry,
          route: id,
          target_price_inr: entry.target_price_inr ?? info.target,
        });
      }
    }
    return rows;
  }

  function getFilteredRows() {
    let rows = getAllRows();
    if (state.selectedRoute !== 'ALL') {
      rows = rows.filter((r) => r.route === state.selectedRoute);
    }
    rows = filterByRange(rows);
    return rows;
  }

  function buildSparklineSvg(values, color, target) {
    if (!values.length) return '';
    const w = 220;
    const h = 36;
    const pad = 4;
    const allVals = target != null ? [...values, target] : values;
    const min = Math.min(...allVals);
    const max = Math.max(...allVals);
    const span = max - min || 1;

    const toX = (i) => (values.length === 1 ? w / 2 : (i / (values.length - 1)) * w);
    const toY = (v) => h - pad - ((v - min) / span) * (h - pad * 2);

    const points = values.map((v, i) => `${toX(i).toFixed(1)},${toY(v).toFixed(1)}`);
    const linePath = `M ${points.join(' L ')}`;
    const areaPath = `${linePath} L ${toX(values.length - 1).toFixed(1)},${h} L ${toX(0).toFixed(1)},${h} Z`;
    const lastX = toX(values.length - 1).toFixed(1);
    const lastY = toY(values[values.length - 1]).toFixed(1);
    const targetLine = target != null
      ? `<line x1="0" y1="${toY(target).toFixed(1)}" x2="${w}" y2="${toY(target).toFixed(1)}" stroke="currentColor" stroke-opacity="0.28" stroke-dasharray="3 3" stroke-width="1" />`
      : '';

    return `
      <svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
        ${targetLine}
        <path d="${areaPath}" fill="${color}" fill-opacity="0.10" />
        <path d="${linePath}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        <circle cx="${lastX}" cy="${lastY}" r="3" fill="${color}" />
      </svg>
    `;
  }

  function renderRouteCards() {
    const grid = document.getElementById('routes-grid');
    const routeIds = getRouteIds();

    grid.innerHTML = routeIds.map((id) => {
      const info = getRouteConfig(id);
      const color = cssVar(info.colorVar);
      const valid = info.history
        .filter((e) => e.price_inr != null)
        .sort((a, b) => a.date.localeCompare(b.date));
      const latest = valid[valid.length - 1] || null;
      const prev = valid.length >= 2 ? valid[valid.length - 2] : null;
      const target = latest?.target_price_inr ?? info.target;

      let deltaHtml = '<span class="route-delta flat">No prior day</span>';
      if (latest && prev) {
        const diff = latest.price_inr - prev.price_inr;
        if (diff < 0) {
          deltaHtml = `<span class="route-delta down">▼ ${formatINR(Math.abs(diff))}</span>`;
        } else if (diff > 0) {
          deltaHtml = `<span class="route-delta up">▲ ${formatINR(diff)}</span>`;
        } else {
          deltaHtml = `<span class="route-delta flat">— No change</span>`;
        }
      }

      let badgeHtml = '<span class="status-badge empty">Waiting</span>';
      if (latest && target != null) {
        if (latest.price_inr <= target) {
          badgeHtml = '<span class="status-badge below">Below target</span>';
        } else {
          badgeHtml = `<span class="status-badge above">+${formatINR(latest.price_inr - target)}</span>`;
        }
      }

      const recentPrices = valid.slice(-20).map((e) => e.price_inr);
      const isActive = state.selectedRoute === id;
      const footLeft = latest
        ? `${escapeHtml(latest.airline || '—')} · ${formatShortDate(latest.travel_date)}`
        : 'Not tracked yet';

      return `
        <button type="button" class="route-card ${isActive ? 'active' : ''}" data-route-card="${escapeHtml(id)}" aria-pressed="${isActive}">
          <div class="route-card-top">
            <div>
              <div class="route-title-wrap">
                <span class="route-dot" style="background:${color}"></span>
                <span class="route-code">${escapeHtml(info.origin)} → ${escapeHtml(info.destination)}</span>
              </div>
              <div class="route-cities">${escapeHtml(info.cityPair)}</div>
            </div>
            ${badgeHtml}
          </div>

          <div class="route-price-row">
            <span class="route-price">${latest ? formatINR(latest.price_inr) : '—'}</span>
            ${deltaHtml}
          </div>

          <div class="sparkline-wrap" style="color:${cssVar('--text-muted')}">
            ${buildSparklineSvg(recentPrices, color, target)}
          </div>

          <div class="route-card-foot">
            <span>${footLeft}</span>
            <span>Target <span class="target-val mono">${target != null ? formatINR(target) : '—'}</span></span>
          </div>
        </button>
      `;
    }).join('');

    grid.querySelectorAll('[data-route-card]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const routeId = btn.dataset.routeCard;
        state.selectedRoute = state.selectedRoute === routeId ? 'ALL' : routeId;
        syncRouteTabActive();
        renderAll();
      });
    });
  }

  function syncRouteTabActive() {
    document.querySelectorAll('#route-tabs .seg-btn').forEach((btn) => {
      const active = btn.dataset.route === state.selectedRoute;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', String(active));
    });
  }

  function renderInsights(rows) {
    const minEl = document.getElementById('stat-min');
    const minSub = document.getElementById('stat-min-sub');
    const avgEl = document.getElementById('stat-avg');
    const avgSub = document.getElementById('stat-avg-sub');
    const maxEl = document.getElementById('stat-max');
    const maxSub = document.getElementById('stat-max-sub');
    const alertsEl = document.getElementById('stat-alerts');
    const alertsSub = document.getElementById('stat-alerts-sub');

    if (!rows.length) {
      minEl.textContent = avgEl.textContent = maxEl.textContent = alertsEl.textContent = '—';
      minSub.textContent = avgSub.textContent = maxSub.textContent = alertsSub.textContent = 'No entries in range';
      return;
    }

    const sortedByPrice = [...rows].sort((a, b) => a.price_inr - b.price_inr);
    const minRow = sortedByPrice[0];
    const maxRow = sortedByPrice[sortedByPrice.length - 1];
    const avg = rows.reduce((sum, r) => sum + r.price_inr, 0) / rows.length;
    const hits = rows.filter((r) => r.target_price_inr != null && r.price_inr <= r.target_price_inr).length;

    minEl.textContent = formatINR(minRow.price_inr);
    minSub.textContent = `${minRow.route.replace('-', '→')} on ${formatShortDate(minRow.date)}`;
    avgEl.textContent = formatINR(Math.round(avg));
    avgSub.textContent = `Across ${rows.length} fare snapshot${rows.length === 1 ? '' : 's'}`;
    maxEl.textContent = formatINR(maxRow.price_inr);
    maxSub.textContent = `${maxRow.route.replace('-', '→')} on ${formatShortDate(maxRow.date)}`;
    alertsEl.textContent = `${hits} / ${rows.length}`;
    alertsSub.textContent = hits > 0
      ? `${Math.round((hits / rows.length) * 100)}% of snapshots hit target`
      : 'No fares below target yet';
  }

  function renderChart() {
    const canvas = document.getElementById('price-chart');
    const container = document.getElementById('chart-container');
    const emptyEl = document.getElementById('chart-empty');
    const subtitle = document.getElementById('chart-subtitle');

    const activeRouteIds = state.selectedRoute === 'ALL' ? getRouteIds() : [state.selectedRoute];
    const allRangeRows = getFilteredRows();

    subtitle.textContent = state.selectedRoute === 'ALL'
      ? 'Comparing daily lowest one-way fares across all 4 routes'
      : `Daily lowest one-way fare for ${getRouteConfig(state.selectedRoute).cityPair}`;

    if (!allRangeRows.length || typeof Chart === 'undefined') {
      container.classList.add('hidden');
      emptyEl.classList.remove('hidden');
      if (state.chart) {
        state.chart.destroy();
        state.chart = null;
      }
      return;
    }

    container.classList.remove('hidden');
    emptyEl.classList.add('hidden');

    const dateSet = new Set(allRangeRows.map((r) => r.date));
    const labels = [...dateSet].sort();

    const datasets = [];
    for (const id of activeRouteIds) {
      const info = getRouteConfig(id);
      const color = cssVar(info.colorVar);
      const byDate = new Map(
        allRangeRows.filter((r) => r.route === id).map((r) => [r.date, r])
      );
      const series = labels.map((d) => byDate.get(d)?.price_inr ?? null);
      const metaRows = labels.map((d) => byDate.get(d) ?? null);

      datasets.push({
        label: `${info.origin} → ${info.destination}`,
        data: series,
        metaRows,
        borderColor: color,
        backgroundColor: state.selectedRoute === 'ALL' ? color : `${color}1A`,
        borderWidth: state.selectedRoute === 'ALL' ? 2.2 : 2.6,
        tension: 0.28,
        fill: state.selectedRoute !== 'ALL',
        pointRadius: labels.length <= 14 ? 4 : 2.5,
        pointHoverRadius: 6,
        pointBackgroundColor: color,
        pointBorderColor: cssVar('--surface'),
        pointBorderWidth: 1.5,
        spanGaps: true,
      });

      if (state.showTargets && info.target != null) {
        datasets.push({
          label: `${info.origin} → ${info.destination} target`,
          data: labels.map(() => info.target),
          borderColor: color,
          borderWidth: 1.3,
          borderDash: [5, 5],
          pointRadius: 0,
          pointHoverRadius: 0,
          fill: false,
          tension: 0,
          isTargetLine: true,
        });
      }
    }

    const gridColor = cssVar('--chart-grid');
    const tickColor = cssVar('--chart-tick');
    const tooltipBg = cssVar('--tooltip-bg');
    const tooltipText = cssVar('--tooltip-text');

    if (state.chart) {
      state.chart.destroy();
    }

    state.chart = new Chart(canvas, {
      type: 'line',
      data: {
        labels: labels.map(formatShortDate),
        datasets,
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: {
          mode: 'index',
          intersect: false,
        },
        plugins: {
          legend: {
            display: true,
            position: 'top',
            align: 'end',
            labels: {
              color: tickColor,
              usePointStyle: true,
              boxWidth: 8,
              boxHeight: 8,
              padding: 14,
              font: {
                family: "'Plus Jakarta Sans', sans-serif",
                size: 12,
                weight: '600',
              },
              filter: (item, data) => !data.datasets[item.datasetIndex]?.isTargetLine,
            },
          },
          tooltip: {
            backgroundColor: tooltipBg,
            titleColor: tooltipText,
            bodyColor: tooltipText,
            padding: 12,
            cornerRadius: 10,
            titleFont: { family: "'Plus Jakarta Sans', sans-serif", size: 12, weight: '700' },
            bodyFont: { family: "'JetBrains Mono', monospace", size: 12 },
            filter: (ctx) => !ctx.dataset.isTargetLine,
            callbacks: {
              label: (ctx) => {
                const entry = ctx.dataset.metaRows?.[ctx.dataIndex];
                if (!entry) return `${ctx.dataset.label}: —`;
                const airline = entry.airline ? ` (${entry.airline})` : '';
                return ` ${ctx.dataset.label}: ${formatINR(entry.price_inr)}${airline}`;
              },
              afterLabel: (ctx) => {
                const entry = ctx.dataset.metaRows?.[ctx.dataIndex];
                if (!entry) return '';
                const parts = [];
                if (entry.travel_date) parts.push(`Travel: ${formatShortDate(entry.travel_date)}`);
                if (entry.stops != null) parts.push(formatStops(entry.stops));
                if (entry.target_price_inr != null) {
                  parts.push(entry.price_inr <= entry.target_price_inr ? '✓ Below target' : `Target: ${formatINR(entry.target_price_inr)}`);
                }
                return parts.length ? `   ${parts.join(' · ')}` : '';
              },
            },
          },
        },
        scales: {
          x: {
            grid: { display: false },
            ticks: {
              color: tickColor,
              maxRotation: 0,
              autoSkipPadding: 14,
              font: { family: "'JetBrains Mono', monospace", size: 11 },
            },
          },
          y: {
            grid: { color: gridColor },
            border: { display: false },
            ticks: {
              color: tickColor,
              font: { family: "'JetBrains Mono', monospace", size: 11 },
              callback: (val) => `₹${Number(val).toLocaleString('en-IN')}`,
            },
          },
        },
      },
    });
  }

  function getTableRows() {
    let rows = getFilteredRows();
    if (state.belowOnly) {
      rows = rows.filter((r) => r.target_price_inr != null && r.price_inr <= r.target_price_inr);
    }

    const dir = state.sortDir === 'asc' ? 1 : -1;
    rows.sort((a, b) => {
      const av = a[state.sortKey];
      const bv = b[state.sortKey];
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir;
      return String(av).localeCompare(String(bv)) * dir;
    });
    return rows;
  }

  function renderTable() {
    const tbody = document.getElementById('history-tbody');
    const countEl = document.getElementById('table-count');
    const rows = getTableRows();

    countEl.textContent = `${rows.length} entr${rows.length === 1 ? 'y' : 'ies'}`;

    if (!rows.length) {
      tbody.innerHTML = `
        <tr>
          <td colspan="9" style="text-align:center; padding: 28px; color: var(--text-muted);">
            No matching fare records found.
          </td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = rows.map((row) => {
      const meta = ROUTE_META[row.route] || {};
      const color = cssVar(meta.colorVar || '--route-imf-del');
      const isBelow = row.target_price_inr != null && row.price_inr <= row.target_price_inr;
      const badge = row.target_price_inr == null
        ? '<span class="status-badge empty">—</span>'
        : isBelow
          ? '<span class="status-badge below">Below target</span>'
          : `<span class="status-badge above">+${formatINR(row.price_inr - row.target_price_inr)}</span>`;
      const href = safeUrl(row.booking_url);
      const linkHtml = href
        ? `<a class="book-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">View ↗</a>`
        : '<span class="cell-muted">—</span>';

      return `
        <tr>
          <td class="mono">${escapeHtml(row.date)}</td>
          <td>
            <span class="cell-route">
              <span class="route-dot" style="background:${color}"></span>
              ${escapeHtml(row.route.replace('-', ' → '))}
            </span>
          </td>
          <td class="cell-price">${formatINR(row.price_inr)}</td>
          <td class="mono">${row.target_price_inr != null ? formatINR(row.target_price_inr) : '—'}</td>
          <td>${badge}</td>
          <td class="mono">${formatShortDate(row.travel_date)}</td>
          <td>
            <div class="cell-airline">${escapeHtml(row.airline || '—')}</div>
            ${row.flight_number ? `<div class="cell-muted mono">${escapeHtml(row.flight_number)}</div>` : ''}
          </td>
          <td>
            <div>${formatStops(row.stops)}</div>
            <div class="cell-muted mono">${formatDuration(row.duration_minutes)}</div>
          </td>
          <td>${linkHtml}</td>
        </tr>
      `;
    }).join('');
  }

  function exportCsv() {
    const rows = getTableRows();
    if (!rows.length) return;
    const headers = [
      'date',
      'route',
      'price_inr',
      'target_price_inr',
      'below_target',
      'travel_date',
      'airline',
      'flight_number',
      'stops',
      'duration_minutes',
      'source',
      'booking_url',
    ];
    const escapeCsv = (val) => {
      const s = val == null ? '' : String(val);
      return /[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
    };
    const lines = [
      headers.join(','),
      ...rows.map((r) => headers.map((h) => escapeCsv(r[h])).join(',')),
    ];
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `flight-prices-${state.selectedRoute.toLowerCase()}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function renderAll() {
    renderRouteCards();
    const filtered = getFilteredRows();
    renderInsights(filtered);
    renderChart();
    renderTable();
  }

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    const moon = document.getElementById('theme-icon-moon');
    const sun = document.getElementById('theme-icon-sun');
    const isDark = theme === 'dark';
    moon.classList.toggle('hidden', isDark);
    sun.classList.toggle('hidden', !isDark);
    try {
      localStorage.setItem('fpt-theme', theme);
    } catch {
      // Ignore storage restrictions
    }
    if (state.data) renderChart();
  }

  function initTheme() {
    let saved = null;
    try {
      saved = localStorage.getItem('fpt-theme');
    } catch {
      // Ignore storage restrictions
    }
    const prefersDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    applyTheme(saved || (prefersDark ? 'dark' : 'light'));
  }

  function bindEvents() {
    document.getElementById('theme-toggle').addEventListener('click', () => {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      applyTheme(next);
    });

    document.querySelectorAll('#route-tabs .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.selectedRoute = btn.dataset.route;
        syncRouteTabActive();
        renderAll();
      });
    });

    document.querySelectorAll('#range-tabs .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.rangeDays = Number(btn.dataset.range);
        document.querySelectorAll('#range-tabs .seg-btn').forEach((b) => b.classList.toggle('active', b === btn));
        renderAll();
      });
    });

    const targetToggle = document.getElementById('target-toggle');
    targetToggle.addEventListener('click', () => {
      state.showTargets = !state.showTargets;
      targetToggle.classList.toggle('active', state.showTargets);
      targetToggle.setAttribute('aria-pressed', String(state.showTargets));
      renderChart();
    });

    const belowToggle = document.getElementById('below-only-toggle');
    belowToggle.addEventListener('click', () => {
      state.belowOnly = !state.belowOnly;
      belowToggle.classList.toggle('active', state.belowOnly);
      belowToggle.setAttribute('aria-pressed', String(state.belowOnly));
      renderTable();
    });

    document.getElementById('export-csv-btn').addEventListener('click', exportCsv);

    document.querySelectorAll('#history-table th.sortable').forEach((th) => {
      th.addEventListener('click', () => {
        const key = th.dataset.sort;
        if (state.sortKey === key) {
          state.sortDir = state.sortDir === 'asc' ? 'desc' : 'asc';
        } else {
          state.sortKey = key;
          state.sortDir = key === 'date' || key === 'travel_date' ? 'desc' : 'asc';
        }
        renderTable();
      });
    });
  }

  async function init() {
    initTheme();
    bindEvents();

    try {
      const cacheBust = `?v=${Date.now()}`;
      const [pricesRes, configRes] = await Promise.all([
        fetch(`./data/prices.json${cacheBust}`),
        fetch(`./config.json${cacheBust}`),
      ]);

      if (!pricesRes.ok) {
        throw new Error(`Could not load data/prices.json (HTTP ${pricesRes.status})`);
      }

      state.data = await pricesRes.json();
      state.config = configRes.ok ? await configRes.json() : null;

      document.getElementById('last-updated').textContent = formatTimestamp(state.data?.metadata?.last_updated);
      const currency = state.data?.metadata?.currency || state.config?.currency || 'INR';
      document.getElementById('currency-value').textContent = currency === 'INR' ? 'INR (₹)' : currency;

      if (state.data?.metadata?.source === 'sample') {
        document.getElementById('sample-banner').classList.remove('hidden');
      }

      renderAll();
    } catch (err) {
      const banner = document.getElementById('error-banner');
      const msg = document.getElementById('error-message');
      banner.classList.remove('hidden');
      msg.innerHTML = window.location.protocol === 'file:'
        ? '<strong>Local preview tip:</strong> Browsers block <code>fetch()</code> from <code>file://</code> URLs. Run <code>python3 -m http.server 8000</code> inside the project folder and open <code>http://localhost:8000</code>, or deploy to GitHub Pages.'
        : `<strong>Failed to load flight data:</strong> ${escapeHtml(err.message)}`;
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
