let FONT_INDEX = {};   // font name -> idx
let FONT_STATE = {};   // font name -> {bold, italic}
let PAGE_SPANS = [];    // [{width,height,spans:[...],grid:Map}] indexed by page
let GLOBAL_TOGGLES = { entity: true, underline: true, sup: true, sub: true, reference: true };
const TOGGLE_CLASS = { entity: 'hl-entity', underline: 'hl-underline', sup: 'hl-sup', sub: 'hl-sub', reference: 'hl-reference' };
const GRID_ROW_PX = 20; // bucket height for hover lookup, in PDF-point units scaled by page height below

function pct(v, total) { return (v / total) * 100; }

function fontClass(idx, style) {
  return `f${idx}-${style}`; // e.g. f3-bold
}

function buildDynamicCSS() {
  let rules = [];
  Object.keys(FONT_INDEX).forEach(name => {
    const idx = FONT_INDEX[name];
    const state = FONT_STATE[name];
    const bold = !!state.bold, italic = !!state.italic;
    let bg = 'transparent', opacity = '0';
    if (bold && italic) {
      bg = 'linear-gradient(135deg, #FFEB3B 50%, #7DE87D 50%)';
      opacity = '0.55';
    } else if (bold) {
      bg = '#FFEB3B'; opacity = '0.55';
    } else if (italic) {
      bg = '#7DE87D'; opacity = '0.55';
    }
    rules.push(`.${fontClass(idx, 'combo')} { background: ${bg}; opacity: ${opacity}; }`);
  });
  Object.keys(TOGGLE_CLASS).forEach(key => {
    rules.push(`.${TOGGLE_CLASS[key]} { display: ${GLOBAL_TOGGLES[key] ? 'block' : 'none'}; }`);
  });
  document.getElementById('dynamicStyles').textContent = rules.join('\n');
}

function setupSidebarToggle() {
  const sidebar = document.getElementById('sidebar');
  const layout = document.querySelector('.layout');
  const btn = document.getElementById('sidebarToggle');
  if (!sidebar || !btn) return;

  const apply = (collapsed) => {
    sidebar.classList.toggle('sidebar-collapsed', collapsed);
    layout.classList.toggle('sidebar-collapsed-layout', collapsed);
    btn.textContent = collapsed ? '▶' : '◀';
  };

  apply(localStorage.getItem('sidebarCollapsed') === 'true');

  btn.addEventListener('click', () => {
    const collapsed = !sidebar.classList.contains('sidebar-collapsed');
    apply(collapsed);
    localStorage.setItem('sidebarCollapsed', collapsed ? 'true' : 'false');
  });
}

function setupHighlightSettings() {
  const header = document.getElementById('hsHeader');
  const body = document.getElementById('hsBody');
  const chevron = document.getElementById('hsChevron');
  header.addEventListener('click', () => {
    const open = body.style.display !== 'none';
    body.style.display = open ? 'none' : 'block';
    chevron.textContent = open ? '▸' : '▾';
  });

  Object.keys(TOGGLE_CLASS).forEach(key => {
    document.getElementById(`toggle-${key}`).addEventListener('change', (e) => {
      GLOBAL_TOGGLES[key] = e.target.checked;
      buildDynamicCSS();
    });
  });
}

function setupFontListPanel() {
  const header = document.getElementById('flHeader');
  const body = document.getElementById('flBody');
  const chevron = document.getElementById('flChevron');
  header.addEventListener('click', () => {
    const open = body.style.display !== 'none';
    body.style.display = open ? 'none' : 'block';
    chevron.textContent = open ? '▸' : '▾';
  });

  document.getElementById('clearAllBtn').addEventListener('click', clearAllStyles);
}

function renderFontList(fonts) {
  const list = document.getElementById('fontList');
  list.innerHTML = '';
  if (!fonts.length) {
    const hint = document.createElement('p');
    hint.className = 'hint';
    hint.textContent = 'No fonts found.';
    list.appendChild(hint);
    return;
  }

  const table = document.createElement('table');
  table.className = 'font-table';
  const thead = document.createElement('thead');
  thead.innerHTML = '<tr><th>Font Name</th><th>Bold</th><th>Italic</th><th>B &amp; I</th></tr>';
  table.appendChild(thead);
  const tbody = document.createElement('tbody');
  table.appendChild(tbody);

  fonts.forEach((font, i) => {
    FONT_INDEX[font.name] = i;
    FONT_STATE[font.name] = { bold: font.bold, italic: font.italic };

    const tr = document.createElement('tr');
    tr.className = 'font-row';
    tr.dataset.font = font.name;

    const tdName = document.createElement('td');
    tdName.className = 'font-name';
    tdName.appendChild(document.createTextNode(font.name));
    const countSpan = document.createElement('span');
    countSpan.className = 'font-count';
    countSpan.textContent = `${font.count} spans`;
    tdName.appendChild(countSpan);
    tr.appendChild(tdName);

    const mkCb = (style, checked) => {
      const td = document.createElement('td');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.dataset.font = font.name;
      cb.dataset.style = style;
      cb.checked = checked;
      td.appendChild(cb);
      tr.appendChild(td);
      return cb;
    };
    mkCb('bold', font.bold);
    mkCb('italic', font.italic);
    mkCb('both', font.bold && font.italic);

    tbody.appendChild(tr);
  });

  list.appendChild(table);

  table.querySelectorAll('input[data-style="bold"], input[data-style="italic"]').forEach(cb => {
    cb.addEventListener('change', onToggle);
  });
  table.querySelectorAll('input[data-style="both"]').forEach(cb => {
    cb.addEventListener('change', onToggleBoth);
  });
}

function syncBothCheckbox(fontName) {
  const state = FONT_STATE[fontName];
  const bothCb = document.querySelector(`input[data-style="both"][data-font="${CSS.escape(fontName)}"]`);
  if (bothCb) bothCb.checked = !!(state.bold && state.italic);
}

function onToggle(e) {
  const fontName = e.target.dataset.font;
  const style = e.target.dataset.style;
  const value = e.target.checked;

  // instant visual update, no reload, no waiting on the server
  FONT_STATE[fontName][style] = value;
  buildDynamicCSS();
  syncBothCheckbox(fontName);

  // harmless fire-and-forget persistence; download no longer depends on this
  fetch('/set_style', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ font: fontName, style: style, value: value })
  });
}

function onToggleBoth(e) {
  const fontName = e.target.dataset.font;
  const value = e.target.checked;

  FONT_STATE[fontName].bold = value;
  FONT_STATE[fontName].italic = value;
  buildDynamicCSS();

  const boldCb = document.querySelector(`input[data-style="bold"][data-font="${CSS.escape(fontName)}"]`);
  const italicCb = document.querySelector(`input[data-style="italic"][data-font="${CSS.escape(fontName)}"]`);
  if (boldCb) boldCb.checked = value;
  if (italicCb) italicCb.checked = value;

  fetch('/set_style', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ font: fontName, style: 'bold', value: value })
  });
  fetch('/set_style', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ font: fontName, style: 'italic', value: value })
  });
}

function clearAllStyles() {
  Object.keys(FONT_STATE).forEach(name => {
    FONT_STATE[name].bold = false;
    FONT_STATE[name].italic = false;
  });
  buildDynamicCSS();

  document.querySelectorAll('.font-table input[type=checkbox]').forEach(cb => {
    cb.checked = false;
  });

  fetch('/clear_all_styles', { method: 'POST' });
}

function pointInBox(px, py, bbox) {
  return px >= bbox[0] && px <= bbox[2] && py >= bbox[1] && py <= bbox[3];
}

function buildGrid(page) {
  // bucket spans into rows of GRID_ROW_PX (in page-point units) for fast hover lookup
  const grid = new Map();
  const rowH = GRID_ROW_PX;
  page.spans.forEach(span => {
    const [, y0, , y1] = span.bbox;
    const rowStart = Math.floor(y0 / rowH);
    const rowEnd = Math.floor(y1 / rowH);
    for (let r = rowStart; r <= rowEnd; r++) {
      if (!grid.has(r)) grid.set(r, []);
      grid.get(r).push(span);
    }
  });
  return grid;
}

function findSpanAt(pageIdx, xPct, yPct) {
  const page = PAGE_SPANS[pageIdx];
  if (!page) return null;
  const px = (xPct / 100) * page.width;
  const py = (yPct / 100) * page.height;
  const row = Math.floor(py / GRID_ROW_PX);
  const bucket = page.grid.get(row);
  if (!bucket) return null;
  for (let i = bucket.length - 1; i >= 0; i--) {
    if (pointInBox(px, py, bucket[i].bbox)) return bucket[i];
  }
  return null;
}

function jumpToFont(fontName) {
  const row = document.querySelector(`.font-row[data-font="${CSS.escape(fontName)}"]`);
  if (!row) return;
  row.scrollIntoView({ behavior: 'smooth', block: 'center' });
  row.classList.remove('font-row-flash');
  // restart animation on repeated clicks
  void row.offsetWidth;
  row.classList.add('font-row-flash');
  setTimeout(() => row.classList.remove('font-row-flash'), 1200);
}

function setupHoverTooltip() {
  const tooltip = document.createElement('div');
  tooltip.id = 'fontTooltip';
  tooltip.style.display = 'none';
  document.body.appendChild(tooltip);

  document.getElementById('viewer').addEventListener('mousemove', (e) => {
    const wrap = e.target.closest('.page-wrap');
    if (!wrap) { tooltip.style.display = 'none'; return; }
    const pageIdx = parseInt(wrap.dataset.page, 10);
    const rect = wrap.getBoundingClientRect();
    const xPct = ((e.clientX - rect.left) / rect.width) * 100;
    const yPct = ((e.clientY - rect.top) / rect.height) * 100;

    const span = findSpanAt(pageIdx, xPct, yPct);
    if (!span) { tooltip.style.display = 'none'; return; }

    const state = FONT_STATE[span.font] || { bold: false, italic: false };
    const tags = [];
    if (state.bold) tags.push('Bold');
    if (state.italic) tags.push('Italic');
    if (span.underline) tags.push('Underline');
    if (span.sup) tags.push('Superscript');
    if (span.sub) tags.push('Subscript');

    tooltip.innerHTML = '';
    const strong = document.createElement('strong');
    strong.textContent = span.font;
    tooltip.appendChild(strong);
    if (tags.length) {
      tooltip.appendChild(document.createElement('br'));
      tooltip.appendChild(document.createTextNode(tags.join(', ')));
    }
    tooltip.style.left = (e.clientX + 14) + 'px';
    tooltip.style.top = (e.clientY + 14) + 'px';
    tooltip.style.display = 'block';
  });

  document.getElementById('viewer').addEventListener('mouseleave', () => {
    tooltip.style.display = 'none';
  });
}

function renderPages(pages, docId) {
  const viewer = document.getElementById('viewer');
  viewer.innerHTML = '';
  PAGE_SPANS = pages.map(p => ({ width: p.width, height: p.height, spans: p.spans, grid: buildGrid(p) }));

  pages.forEach((page, pageIdx) => {
    const wrap = document.createElement('div');
    wrap.className = 'page-wrap';
    wrap.dataset.page = pageIdx;
    wrap.style.aspectRatio = `${page.width} / ${page.height}`;

    const img = document.createElement('img');
    img.loading = 'lazy';
    img.decoding = 'async';
    img.src = `/page_image/${pageIdx}?v=${encodeURIComponent(docId)}`;
    wrap.appendChild(img);

    const W = page.width, H = page.height;

    const addBox = (bbox, cls) => {
      const div = document.createElement('div');
      div.className = `hl ${cls}`;
      div.style.left = pct(bbox[0], W) + '%';
      div.style.top = pct(bbox[1], H) + '%';
      div.style.width = pct(bbox[2] - bbox[0], W) + '%';
      div.style.height = pct(bbox[3] - bbox[1], H) + '%';
      wrap.appendChild(div);
    };

    page.spans.forEach(span => {
      const idx = FONT_INDEX[span.font];
      if (idx === undefined) return;
      // sup/sub spans never get a bold/italic overlay, and underline is
      // already mutually exclusive with sup/sub server-side
      if (!span.sup && !span.sub) {
        addBox(span.bbox, fontClass(idx, 'combo'));
        if (span.underline) addBox(span.bbox, 'hl-underline');
      }
      if (span.sup) addBox(span.bbox, 'hl-sup');
      if (span.sub) addBox(span.bbox, 'hl-sub');
    });

    (page.entities || []).forEach(bbox => addBox(bbox, 'hl-entity'));
    (page.references || []).forEach(bbox => addBox(bbox, 'hl-reference'));

    viewer.appendChild(wrap);
  });

  viewer.addEventListener('click', (e) => {
    const wrap = e.target.closest('.page-wrap');
    if (!wrap) return;
    const pageIdx = parseInt(wrap.dataset.page, 10);
    const rect = wrap.getBoundingClientRect();
    const xPct = ((e.clientX - rect.left) / rect.width) * 100;
    const yPct = ((e.clientY - rect.top) / rect.height) * 100;

    const span = findSpanAt(pageIdx, xPct, yPct);
    if (span) jumpToFont(span.font);
  });
}

function setupDownloadButton() {
  const btn = document.getElementById('downloadBtn');
  if (!btn) return;
  btn.addEventListener('click', async () => {
    const originalText = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Preparing...';
    try {
      const res = await fetch('/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ font_styles: FONT_STATE, toggles: GLOBAL_TOGGLES })
      });
      if (!res.ok) {
        let msg = 'Download failed.';
        try {
          const data = await res.json();
          if (data && data.error) msg = data.error;
        } catch (_) { /* non-JSON error body */ }
        alert(msg);
        return;
      }
      const blob = await res.blob();
      let filename = 'highlighted.pdf';
      const disposition = res.headers.get('Content-Disposition') || '';
      const match = /filename="?([^";]+)"?/.exec(disposition);
      if (match) filename = match[1];

      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      alert('Download failed: ' + (err && err.message ? err.message : 'network error'));
    } finally {
      btn.disabled = false;
      btn.textContent = originalText;
    }
  });
}

async function init() {
  let res, data;
  try {
    res = await fetch('/document_data');
    data = await res.json();
  } catch (err) {
    document.getElementById('fontList').textContent = 'Could not reach the server.';
    return;
  }
  if (data.error) {
    const list = document.getElementById('fontList');
    list.innerHTML = '';
    const p = document.createElement('p');
    p.className = 'hint';
    p.appendChild(document.createTextNode(data.error + ' '));
    const link = document.createElement('a');
    link.href = '/';
    link.textContent = 'Upload a PDF';
    p.appendChild(link);
    list.appendChild(p);
    return;
  }
  if (data.toggles) {
    GLOBAL_TOGGLES = Object.assign({}, GLOBAL_TOGGLES, data.toggles);
    Object.keys(TOGGLE_CLASS).forEach(key => {
      const cb = document.getElementById(`toggle-${key}`);
      if (cb) cb.checked = !!GLOBAL_TOGGLES[key];
    });
  }
  renderFontList(data.fonts);
  buildDynamicCSS();
  renderPages(data.pages, data.doc_id);
  setupHoverTooltip();
  setupHighlightSettings();
  setupFontListPanel();
  setupDownloadButton();
}

setupSidebarToggle();
init();
