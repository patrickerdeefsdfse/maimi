(() => {
  'use strict';

  const API = '/maimi/ai/heatsink/api/';
  const CLASS_LABEL = {A: 'A类优选', B: 'B类常规', C: 'C类慎用'};
  const MFR_ORDER = ['麦格米特', '示例厂家甲', '示例厂家乙', '示例厂家丙', '示例厂家丁'];
  const MFR_CLASS = {'麦格米特': 'mm', '示例厂家甲': 'demo1', '示例厂家乙': 'demo2', '示例厂家丙': 'demo3', '示例厂家丁': 'demo4'};
  const DIM_SOURCE_LABELS = {
    geometry: '截面几何1:1', geometry_repaired: '截面几何修复复核', dim_label: '尺寸标注',
    spec: '规格标注', spec_corrected: '规格标注校正', spec_unverified: '规格文字(未几何复核)',
    manual: '人工录入',
  };
  const AREA_CONF_SHORT = {
    high: '高', medium: '中', manual: '人工', geometry: '几何估算',
    vendor_title: '厂家标题栏', 'vendor_title+geometry': '标题栏+几何互校', vendor_title_low: '标题栏(低)',
  };
  const AREA_CONF_FULL = {
    high: '高（双法互校一致）', medium: '中（单法估算）', manual: '人工录入',
    geometry: '几何估算', vendor_title: '厂家标题栏', 'vendor_title+geometry': '标题栏+几何互校',
    vendor_title_low: '标题栏(低置信)',
  };
  const EMP_RE = /^M[0-9]{8}$/;

  const $ = id => document.getElementById(id);
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = String(text);
    if (cls) node.className = cls;
    return node;
  };
  const fmt = (v, d = 2) => (v === null || v === undefined || v === '' ? '—' :
    (typeof v === 'number' ? String(Number(v.toFixed(d))) : String(v)));
  const seriesOf = p => p.series || ((p.code || '').match(/MXC-([A-Z])/) || [])[1] || '';
  const isDep = p => (p.flags || []).includes('deprecated');
  const mfrOf = p => p.manufacturer || '麦格米特';
  const isVendor = p => p.source_type === 'vendor' || (Boolean(p.manufacturer) && p.manufacturer !== '麦格米特');
  const mfrClass = m => MFR_CLASS[m] || 'ot';
  const waveLabel = p => ({yes: '有波浪齿', no: '无波浪齿', unknown: '波浪齿未确定'})[p.wave_fin || 'unknown'] || '波浪齿未确定';
  const waveSourceLabel = p => {
    const src = p.wave_fin_source || '';
    if (src.startsWith('vendor_block')) return '厂家图面标记块';
    return ({
      note: '原图备注明确', geometry: '几何自动估算', no_fins: '无齿片/非齿片截面',
      note_question: '备注带问号', insufficient: '数据不足', not_analyzed: '新版导入未分析',
      manual: '人工录入', note_partial: '原图备注（局部）', vendor_no_mark: '厂家图面无明确标记',
    })[src] || '未注明来源';
  };
  const thicknessConfLabel = p => ({
    high: '高（与尺寸标注互校）', medium: '中（几何估算）', low: '低（须复核）',
    solid_overall: '实心件整体厚度', manual: '人工录入', none: '无可靠估算',
  })[p.thickness_conf || 'none'] || (p.thickness_conf || '—');

  let state = {
    me: null,
    revision: 0,
    meta: {},
    profiles: [],
    byId: new Map(),
    rivets: {cylinder: [], common_notes: [], sheet_asset_ids: []},
    summary: {},
    mfrKnown: null,
  };
  const sState = {page: 1, size: 24, lastItems: []};
  let matchState = {criteria: null, items: [], totalCount: 0, targetMeter: null, L: 100};
  const compareSet = new Set();
  let detailScale = 1;
  let toastTimer = null;
  let editingSnapshot = null;
  let aclBusy = false;
  let aclState = {revision: 0, admins: [], users: [], selected: new Set()};

  function showToast(msg) {
    const box = $('toast');
    box.textContent = msg;
    box.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { box.hidden = true; }, 3200);
  }

  function assetUrl(assetId, downloadName) {
    const base = API + 'asset/' + encodeURIComponent(assetId);
    if (!downloadName) return base;
    return base + '?download=1&name=' + encodeURIComponent(downloadName);
  }

  function createPreviewNode(p, tall = false) {
    const wrap = el('div', null, tall ? 'thumb tall' : 'thumb');
    wrap.title = '点击查看大图与完整参数';
    if (p.asset_id) {
      const img = document.createElement('img');
      img.src = assetUrl(p.asset_id);
      img.alt = p.code + ' 截面预览';
      img.loading = 'lazy';
      img.decoding = 'async';
      wrap.append(img);
    } else {
      wrap.append(el('span', '暂无截面预览', 'thumb-empty'));
    }
    return wrap;
  }

  function downloadFile(name, content, mime) {
    const blob = new Blob([content], {type: mime || 'text/plain;charset=utf-8'});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  function csvCell(v) {
    let s = String(v == null ? '' : v);
    if (typeof v !== 'number' && /^[=+\-@\t\r]/.test(s) && !/^[+-]\d+(?:\.\d+)?$/.test(s)) s = "'" + s;
    return /[",\n\r]/.test(s) ? ('"' + s.replace(/"/g, '""') + '"') : s;
  }

  function downloadCsv(name, header, rows) {
    const txt = '\uFEFF' + [header.map(csvCell).join(','), ...rows.map(r => r.map(csvCell).join(','))].join('\r\n');
    downloadFile(name, txt, 'text/csv;charset=utf-8');
  }

  async function apiGet(path) {
    const res = await fetch(API + path, {credentials: 'same-origin', cache: 'no-store'});
    let data = null;
    try { data = await res.json(); } catch {}
    if (!res.ok) {
      const err = new Error((data && data.detail) || '请求失败');
      err.status = res.status;
      throw err;
    }
    return data;
  }

  async function apiPost(path, payload) {
    const res = await fetch(API + path, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'X-Maimi-Heatsink': '1'},
      body: JSON.stringify(payload),
    });
    let data = null;
    try { data = await res.json(); } catch {}
    if (!res.ok) {
      if (res.status === 401) {
        showGate('登录已过期，请重新登录', '当前会话已失效，请重新登录公司账号后重试。', {showLogin: true, showBack: true});
      }
      const err = new Error((data && data.detail) || '操作失败，请稍后重试。');
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function switchTab(tab) {
    if (tab === 'update' && !(state.me && state.me.edit)) tab = 'match';
    for (const btn of document.querySelectorAll('.hs-tabs button')) {
      const on = btn.dataset.tab === tab;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', String(on));
    }
    for (const pane of document.querySelectorAll('.tab-pane')) {
      pane.classList.toggle('active', pane.id === 'tab-' + tab);
    }
  }

  function mfrList() {
    const map = (state.summary && state.summary.by_manufacturer) || {};
    const names = Object.keys(map);
    names.sort((a, b) => {
      const ia = MFR_ORDER.indexOf(a), ib = MFR_ORDER.indexOf(b);
      return ((ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib)) || a.localeCompare(b, 'zh');
    });
    return names.map(name => ({name, count: map[name]}));
  }

  function buildMfrControls() {
    const list = mfrList();
    const box = $('m-mfr-box');
    const prev = new Set(Array.from(box.querySelectorAll('.m-mfr:checked')).map(c => c.value));
    const known = state.mfrKnown;
    box.replaceChildren(...list.map(m => {
      const label = el('label', null, 'chk');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.className = 'm-mfr';
      cb.value = m.name;
      cb.checked = known ? (known.has(m.name) ? prev.has(m.name) : true) : true;
      const text = m.name + (m.name === '麦格米特' ? '（原厂 MXC）' : '');
      label.append(cb, text + ' ', el('span', String(m.count), 'hint'));
      return label;
    }));
    state.mfrKnown = new Set(list.map(m => m.name));

    const sel = $('s-mfr');
    const cur = sel.value;
    sel.replaceChildren(el('option', '全部厂家'));
    sel.firstChild.value = '';
    for (const m of list) {
      const opt = el('option', (m.name === '麦格米特' ? m.name + '（原厂 MXC）' : m.name) + '（' + m.count + '）');
      opt.value = m.name;
      sel.append(opt);
    }
    sel.value = list.some(m => m.name === cur) ? cur : '';
  }

  function refreshHeader() {
    const m = state.meta || {};
    const me = state.me || {};
    const roleLabel = me.admin ? '管理员' : (me.edit ? '维护权限' : '只读查看');
    $('who').textContent = (me.user || '') + ' · ' + roleLabel;
    $('open-access').hidden = !me.admin;
    $('tab-btn-update').hidden = !me.edit;
    const replaceOpt = $('u-mode-replace');
    if (replaceOpt) replaceOpt.hidden = !me.admin;
    $('actions').hidden = false;

    const srcParts = [
      '数据源：' + (m.source_file || '散热器型材库'),
      m.source_version ? '（' + m.source_version + '）' : '',
      m.generated_at ? ' · 更新日期：' + m.generated_at : '',
      ' · 修订版本 v' + state.revision,
    ];
    $('source-line').textContent = srcParts.join('');

    const internal = state.profiles.filter(p => !isVendor(p));
    const chips = [
      '唯一编码：' + (m.unique_codes || 0),
      '截面记录：' + (m.record_count || 0),
      ...mfrList().map(x => x.name + '：' + x.count),
      '原厂A/B/C：' + internal.filter(p => seriesOf(p) === 'A').length + '/' +
        internal.filter(p => seriesOf(p) === 'B').length + '/' +
        internal.filter(p => seriesOf(p) === 'C').length,
      '可估算米重：' + (m.meter_weight_count || 0) + ' 条',
      '齿厚估算：' + (m.fin_thickness_count || 0) + ' 条',
      '波浪齿有/无/未定：' + (m.wave_yes_count || 0) + '/' + (m.wave_no_count || 0) + '/' + (m.wave_unknown_count || 0),
    ];
    const chipBox = $('stat-chips');
    chipBox.replaceChildren(...chips.map(c => el('span', c, 'stat-chip')));
    chipBox.hidden = false;

    buildMfrControls();
    const formSel = $('s-form');
    const curForm = formSel.value;
    const forms = Array.from(new Set(state.profiles.map(p => p.form_group).filter(Boolean))).sort();
    formSel.replaceChildren(el('option', '全部形态分组'));
    formSel.firstChild.value = '';
    for (const f of forms) {
      const opt = el('option', f);
      opt.value = f;
      formSel.append(opt);
    }
    formSel.value = forms.includes(curForm) ? curForm : '';

    const storageStatus = $('u-storage-status');
    if (storageStatus) {
      storageStatus.textContent = '当前服务端共享库版本：v' + state.revision +
        ' · 共 ' + state.profiles.length + ' 条记录、' + (m.unique_codes || 0) + ' 个唯一编码' +
        (m.updated_by ? (' · 最近维护：' + m.updated_by + ' (' + (m.updated_at || '') + ')') : '');
    }
  }

  // ---------- Badges & Cards ----------
  function appendBadges(container, p) {
    const ser = seriesOf(p);
    const mfr = mfrOf(p);
    container.append(el('span', mfr, 'badge-pill b-mfr-' + mfrClass(mfr)));
    if (isVendor(p)) {
      container.append(el('span', p.vendor_series || '厂家型材', 'badge-pill b-gray'));
    } else {
      container.append(el('span', p.class_label || CLASS_LABEL[ser] || ser, 'badge-pill b-' + ser));
    }
    if (p.letter && p.letter !== ser) container.append(el('span', '格内标:' + p.letter, 'badge-pill b-gray'));
    const flags = p.flags || [];
    if (isDep(p)) container.append(el('span', '报废/不建议', 'badge-pill b-warn'));
    if (flags.includes('no_section')) container.append(el('span', '无截面图/占位', 'badge-pill b-warn'));
    if (flags.includes('no_dxf')) container.append(el('span', '未匹配到图纸', 'badge-pill b-warn'));
    if (flags.includes('no_cad')) container.append(el('span', '仅清单截图', 'badge-pill b-gray'));
    if (flags.includes('spec_anomaly')) container.append(el('span', '规格待核', 'badge-pill b-dup'));
    if (flags.includes('title_block_mismatch')) container.append(el('span', '型号待核', 'badge-pill b-dup'));
    if (flags.includes('no_title_block')) container.append(el('span', '无标题栏', 'badge-pill b-warn'));
    if (flags.includes('machined_part')) container.append(el('span', '买板加工', 'badge-pill b-gray'));
    if (flags.includes('dim_uncertain') || flags.includes('area_unreliable')) {
      container.append(el('span', '尺寸/米重待核', 'badge-pill b-dup'));
    }
    if (p.dup_code) container.append(el('span', '同码 · ID ' + p.id, 'badge-pill b-dup'));
    if (p.wave_fin === 'yes') {
      const b = el('span', '有波浪齿' + (p.wave_fin_source === 'geometry' ? '(估)' : ''), 'badge-pill b-dup');
      b.title = waveSourceLabel(p);
      container.append(b);
    } else if (p.wave_fin === 'no' && (p.wave_fin_source === 'note' || p.wave_fin_source === 'note_partial')) {
      container.append(el('span', '无波浪齿', 'badge-pill b-gray'));
    }
  }

  function createCard(p, rank) {
    const card = el('div', null, 'card');
    const inMatch = p._score !== undefined;

    const top = el('div', null, 'card-top');
    const codeBtn = el('button', null, 'code-btn');
    codeBtn.type = 'button';
    if (rank) codeBtn.append(el('span', '#' + rank, 'rank-num'));
    codeBtn.append(document.createTextNode(p.code));
    codeBtn.addEventListener('click', () => openDetail(p.id));
    top.append(codeBtn);
    if (inMatch) top.append(el('span', p._score + ' 分', 'score-pill'));
    card.append(top);

    const tags = el('div', null, 'tags');
    appendBadges(tags, p);
    card.append(tags);

    const thumb = createPreviewNode(p);
    thumb.addEventListener('click', () => openDetail(p.id));
    card.append(thumb);

    const kv = el('div', null, 'kv');
    const addKv = (k, v, full = false, extra = null) => {
      const item = el('div', null, full ? 'kv-full' : '');
      item.append(el('span', k, 'k'), el('strong', v));
      if (extra) item.append(' ', extra);
      kv.append(item);
    };
    const mw = p.meter_kg_m != null ? (p.meter_kg_m + ' kg/m') : '未算出';
    const confChip = p.area_conf ? el('span', '置信:' + (AREA_CONF_SHORT[p.area_conf] || '待核'), 'badge-pill b-gray') : null;
    addKv('厂家', mfrOf(p));
    addKv('截面 W×H', fmt(p.w) + ' × ' + fmt(p.h) + ' mm');
    addKv('截面积(估)', fmt(p.area_mm2, 1) + ' mm²');
    addKv('理论米重', mw, false, confChip);
    addKv('形态分组', p.form_group || '—');
    addKv('齿厚(估)', fmt(p.fin_thickness_mm, 2) + ' mm');
    addKv('基板厚(估)', fmt(p.base_thickness_mm, 2) + ' mm');
    addKv('波浪齿', waveLabel(p) + ' · ' + waveSourceLabel(p) +
      (p.thickness_conf === 'low' ? ' · 厚度低置信须复核' : ''), true);
    if (isVendor(p)) addKv('来源图面', p.source_file || '—', true);
    card.append(kv);

    if (inMatch) {
      const mbox = el('div', null, 'match-box');
      mbox.append(
        el('div', p._orient + ' · 宽偏差 ' + fmt(p._dw, 2) + '% · 高偏差 ' + fmt(p._dh, 2) + '%', 'match-box-head'),
        el('div', '米重偏差：' + (p._wmDev != null ? p._wmDev + '%' : '—') +
          ' · 估算单件重(按L)：' + fmt(p._estPiece, 1) + ' g')
      );
      card.append(mbox);
    }

    if (p.recommend_codes && p.recommend_codes.length) {
      const rbox = el('div', null, 'tags');
      for (const rc of p.recommend_codes) {
        const b = el('button', '建议:' + rc, 'mchip rec');
        b.type = 'button';
        b.title = '查看图面提及的相关/推荐编码';
        b.addEventListener('click', () => openDetailByCode(rc));
        rbox.append(b);
      }
      card.append(rbox);
    }

    const models = p.models || [];
    const mWrap = el('div');
    const supText = (p.suppliers && p.suppliers.length) ? (' · 供应商号: ' + p.suppliers.slice(0, 2).join(',')) : '';
    mWrap.append(el('div', '关联机种 ' + models.length + ' 个' + supText, 'models-meta'));
    const mTags = el('div', null, 'tags');
    if (models.length) {
      for (const mod of models.slice(0, 3)) {
        const b = el('button', mod, 'mchip');
        b.type = 'button';
        b.title = '点击搜索该机种关联的型材';
        b.addEventListener('click', () => searchByText(mod));
        mTags.append(b);
      }
      if (models.length > 3) {
        const more = el('button', '+' + (models.length - 3) + '个', 'mchip');
        more.type = 'button';
        more.addEventListener('click', () => openDetail(p.id));
        mTags.append(more);
      }
    } else {
      mTags.append(el('span', '原图未填机种', 'hint'));
    }
    mWrap.append(mTags);
    card.append(mWrap);

    if (p.notes && p.notes.length) {
      const joined = p.notes.join('；');
      const risky = /报废|废弃|不用|不建议|查不到/.test(joined) || seriesOf(p) === 'C';
      const alt = !risky && /优选|降本|优先/.test(joined);
      const nb = el('div', joined.length > 120 ? joined.slice(0, 120) + '…' : joined,
        'note-box' + (risky ? ' risk' : (alt ? ' alt' : '')));
      card.append(nb);
    }

    const actions = el('div', null, 'card-actions');
    const btnDetail = el('button', '详情/大图', 'btn small');
    btnDetail.type = 'button';
    btnDetail.addEventListener('click', () => openDetail(p.id));
    const btnSim = el('button', '找相似', 'btn small');
    btnSim.type = 'button';
    btnSim.addEventListener('click', () => similarFrom(p.id));
    const inCmp = compareSet.has(p.id);
    const btnCmp = el('button', inCmp ? '移出对比' : '+对比', 'btn small' + (inCmp ? ' active-toggle' : ''));
    btnCmp.type = 'button';
    btnCmp.addEventListener('click', () => toggleCompare(p.id));
    actions.append(btnDetail, btnSim, btnCmp);
    card.append(actions);
    return card;
  }

  // ---------- Matching Engine ----------
  function matchProfiles(opts) {
    const L = opts.L && opts.L > 0 ? opts.L : 100;
    const dtol = Math.max(0.01, opts.dtol || 0.15);
    const wtol = Math.max(0.01, opts.wtol || 0.25);
    const dwWeight = Math.min(1, Math.max(0, opts.dwWeight == null ? 0.5 : opts.dwWeight));
    const targetMeter = (opts.weight && opts.weight > 0) ? (opts.wunit === 'piece_g' ? opts.weight / L : opts.weight) : null;
    const classes = opts.classes || new Set(['A', 'B']);
    const mfrs = opts.mfrs || null;
    const incDep = Boolean(opts.incDep);
    const geo = opts.geo || {};
    const results = [];
    for (const p of state.profiles) {
      const ser = seriesOf(p);
      if (classes.size && !classes.has(ser)) continue;
      if (!incDep && isDep(p)) continue;
      if (mfrs && mfrs.size && !mfrs.has(mfrOf(p))) continue;
      const w = p.w != null ? p.w : p.spec_w;
      const h = p.h != null ? p.h : p.spec_h;
      if (w == null || h == null || (p.flags || []).includes('no_section')) continue;
      if (geo.fin != null) {
        if (p.fin_thickness_mm == null || Math.abs(p.fin_thickness_mm - geo.fin) / geo.fin > geo.finTol) continue;
      }
      if (geo.base != null) {
        if (p.base_thickness_mm == null || Math.abs(p.base_thickness_mm - geo.base) / geo.base > geo.baseTol) continue;
      }
      if (geo.area != null) {
        if (p.area_mm2 == null || Math.abs(p.area_mm2 - geo.area) / geo.area > geo.areaTol) continue;
      }
      if (geo.wave) {
        const wf = p.wave_fin || 'unknown';
        if (geo.wave === 'known') { if (wf !== 'yes' && wf !== 'no') continue; }
        else if (wf !== geo.wave) continue;
      }
      let orients;
      if (opts.orient === 'rot90') orients = [[h, w, '旋转90°']];
      else if (opts.orient === 'any') {
        orients = [[w, h, '正向']];
        if (Math.abs(w - h) > 1e-6) orients.push([h, w, '旋转90°']);
      } else orients = [[w, h, '正向']];
      let best = null;
      const hasDim = Boolean(opts.W || opts.H);
      for (const [pw, ph, oname] of orients) {
        const dw = (opts.W && pw != null) ? Math.abs(pw - opts.W) / opts.W : null;
        const dh = (opts.H && ph != null) ? Math.abs(ph - opts.H) / opts.H : null;
        let dimErr = 0;
        if (dw != null && dh != null) dimErr = 0.5 * (dw + dh);
        else if (dw != null) dimErr = dw;
        else if (dh != null) dimErr = dh;
        const dimScore = 100 * Math.exp(-2.5 * Math.pow(dimErr / dtol, 2));
        const meter = p.meter_kg_m;
        let wmDev = null, wmScore = null;
        if (targetMeter != null && meter != null && targetMeter > 0) {
          wmDev = Math.abs(meter - targetMeter) / targetMeter;
          wmScore = 100 * Math.exp(-2.5 * Math.pow(wmDev / wtol, 2));
        }
        let base;
        if (!hasDim && targetMeter != null) {
          if (wmScore == null) continue;
          base = wmScore;
        } else if (targetMeter != null && wmScore != null) {
          base = dwWeight * dimScore + (1 - dwWeight) * wmScore;
        } else if (targetMeter != null) {
          base = dimScore * 0.78;
        } else {
          base = dimScore;
        }
        const prefAdj = ser === 'A' ? 3 : (ser === 'C' ? -10 : 0);
        const rotPen = oname === '旋转90°' ? 1.5 : 0;
        const score = Math.round(Math.max(0, Math.min(100, base + prefAdj - rotPen)) * 100) / 100;
        const item = Object.assign({}, p, {
          _score: score, _orient: oname, _pw: pw, _ph: ph,
          _dw: dw != null ? Math.round(dw * 10000) / 100 : null,
          _dh: dh != null ? Math.round(dh * 10000) / 100 : null,
          _wmDev: wmDev != null ? Math.round(wmDev * 10000) / 100 : null,
          _estPiece: meter != null ? Math.round(meter * L * 100) / 100 : null,
        });
        if (!best || item._score > best._score) best = item;
      }
      if (best) results.push(best);
    }
    results.sort((a, b) => (b._score - a._score) || ((a.series === 'A' ? -1 : 1) - (b.series === 'A' ? -1 : 1)));
    return {items: results, targetMeter, L};
  }

  function getMatchInputs() {
    const num = id => { const n = parseFloat($(id).value); return Number.isFinite(n) ? n : null; };
    const pct = (id, def) => { const n = num(id); return (n == null ? def : n) / 100; };
    const classes = new Set(Array.from(document.querySelectorAll('.m-cls:checked')).map(c => c.value));
    const mfrs = new Set(Array.from(document.querySelectorAll('.m-mfr:checked')).map(c => c.value));
    const geo = {};
    const fin = num('m-fin'), base = num('m-base'), area = num('m-area');
    if (fin != null && fin > 0) { geo.fin = fin; geo.finTol = pct('m-fintol', 30); }
    if (base != null && base > 0) { geo.base = base; geo.baseTol = pct('m-basetol', 30); }
    if (area != null && area > 0) { geo.area = area; geo.areaTol = pct('m-areatol', 25); }
    if ($('m-wave').value) geo.wave = $('m-wave').value;
    return {
      L: num('m-L') || 100, W: num('m-W'), H: num('m-H'), weight: num('m-weight'),
      wunit: $('m-wunit').value, dtol: pct('m-dtol', 15), wtol: pct('m-wtol', 25),
      orient: $('m-orient').value, classes, mfrs, incDep: $('m-incdep').checked,
      dwWeight: (num('m-dw') == null ? 50 : num('m-dw')) / 100, geo,
    };
  }

  function geoDesc(geo) {
    const parts = [];
    if (geo.fin != null) parts.push('齿片厚度 ' + geo.fin + 'mm ±' + Math.round(geo.finTol * 100) + '%');
    if (geo.base != null) parts.push('基板厚度 ' + geo.base + 'mm ±' + Math.round(geo.baseTol * 100) + '%');
    if (geo.area != null) parts.push('截面面积 ' + geo.area + 'mm² ±' + Math.round(geo.areaTol * 100) + '%');
    if (geo.wave) parts.push('波浪齿 ' + ({yes: '有', no: '无', unknown: '仅未确定', known: '有明确判定'})[geo.wave]);
    return parts.length ? '几何条件：' + parts.join('、') + '（硬过滤：字段缺失的型材不进入结果）' : '';
  }

  function runMatch() {
    const inp = getMatchInputs();
    if (!inp.W && !inp.H && !inp.weight && !inp.geo.fin && !inp.geo.base && !inp.geo.area && !inp.geo.wave) {
      showToast('请至少输入截面宽 W、截面高 H、参考重量或任一几何条件。');
      return;
    }
    if (!inp.classes.size) { showToast('请至少勾选一个优选类别。'); return; }
    if (!inp.mfrs.size) { showToast('请至少勾选一个厂家来源。'); return; }
    const r = matchProfiles(inp);
    matchState = {criteria: inp, items: r.items.slice(0, 20), totalCount: r.items.length, targetMeter: r.targetMeter, L: r.L};
    renderMatchResults();
  }

  function renderMatchResults() {
    const box = $('match-results');
    const inp = matchState.criteria;
    if (!inp) {
      const empty = el('div', null, 'empty');
      empty.append(
        document.createTextNode('在左侧输入散热器长度、截面宽高和参考重量后点击「开始匹配相似型材」。'),
        document.createElement('br'),
        document.createTextNode('支持仅按尺寸匹配，也可点击任意型材卡片上的「找相似」快速比对。')
      );
      box.replaceChildren(empty);
      return;
    }
    const wdesc = inp.weight ? (inp.wunit === 'piece_g'
      ? ('单件重 ' + inp.weight + ' g（对应 L=' + matchState.L + 'mm）→ 目标米重 ' + fmt(matchState.targetMeter, 4) + ' kg/m')
      : ('米重 ' + inp.weight + ' kg/m')) : '未输入重量（纯尺寸匹配）';
    const clsText = Array.from(inp.classes).map(c => CLASS_LABEL[c]).join(' + ');
    const mfrText = Array.from(inp.mfrs).join(' + ');

    const hero = el('div', null, 'match-hero');
    hero.append(
      el('div', '匹配条件：L=' + matchState.L + 'mm · 截面 W=' + (inp.W || '—') + 'mm × H=' + (inp.H || '—') + 'mm · ' + wdesc, 'match-hero-title'),
      el('div', '参与类别：' + clsText + ' · 厂家：' + mfrText + ' · ' +
        (inp.incDep ? '含报废/不建议型材' : '已自动排除报废/废弃/不建议型材') +
        ' · 尺寸权重 ' + Math.round(inp.dwWeight * 100) + '% / 重量权重 ' + Math.round((1 - inp.dwWeight) * 100) +
        '% · 共匹配 ' + matchState.totalCount + ' 条，显示前 ' + matchState.items.length + ' 名')
    );
    const gtext = geoDesc(inp.geo);
    if (gtext) hero.append(el('div', gtext, 'match-hero-geo'));
    hero.append(el('div', '单位换算：1 kg/m = 1 g/mm；单件重量(g) = 理论米重(kg/m) × L(mm)。', 'hint'));

    const tb = el('div', null, 'toolbar');
    tb.append(el('strong', '相似型材 Top ' + matchState.items.length));
    const expBtn = el('button', '导出匹配结果 CSV', 'btn small');
    expBtn.type = 'button';
    expBtn.addEventListener('click', exportMatchCsv);
    tb.append(expBtn);

    const grid = el('div', null, 'grid-cards');
    if (matchState.items.length) {
      matchState.items.forEach((p, i) => grid.append(createCard(p, i + 1)));
    } else {
      grid.append(el('div', '没有符合当前几何/厂家条件的相似型材，请适当放宽容差或勾选更多厂家。', 'empty form-full'));
    }
    box.replaceChildren(hero, tb, grid);
  }

  function exportMatchCsv() {
    if (!matchState.items.length) { showToast('暂无匹配结果可导出'); return; }
    const header = ['排名','型材编码','厂家','厂家系列','优选分类','匹配度','方向','截面宽W(mm)','截面高H(mm)','宽偏差%','高偏差%','截面积(mm²)','理论米重(kg/m)','米重偏差%','估算单件重(g)','齿片厚度(mm)','基板厚度(mm)','波浪齿','波浪齿判定来源','适用机种数','来源图面','备注'];
    const rows = matchState.items.map((p, i) => [
      i + 1, p.code, mfrOf(p), p.vendor_series || '', p.class_label, p._score, p._orient,
      p.w, p.h, p._dw, p._dh, p.area_mm2, p.meter_kg_m, p._wmDev, p._estPiece,
      p.fin_thickness_mm, p.base_thickness_mm, waveLabel(p), waveSourceLabel(p),
      (p.models || []).length, p.source_file || '', (p.notes || []).join('；'),
    ]);
    downloadCsv('相似型材匹配结果.csv', header, rows);
  }

  // ---------- Search & Pagination ----------
  function tokScore(p, tok) {
    const u = tok.toUpperCase().replace(/[－—\s]/g, '-');
    const code = (p.code || '').toUpperCase();
    if (p.id.toUpperCase() === u) return 10;
    if (/^\d+$/.test(u)) {
      if (new RegExp('MXC-[A-Z]0*' + u + '$').test(code)) return 5;
      for (const sv of [p.w, p.h, p.spec_w, p.spec_h]) {
        if (sv != null && Math.abs(Number(sv) - parseFloat(u)) < 1e-6) return 1.5;
      }
      if (isVendor(p)) {
        if (code.split(/[-_]/).includes(u)) return 8;
        const vs = p.vendor_series || '';
        if (vs && (vs === u || vs.split('型材')[0] === u)) return 3;
      }
      return 0;
    }
    if (/^MXC/.test(u)) {
      const nu = u.replace(/^MXC-?/, 'MXC-');
      if (code === nu) return 10;
      if (code.startsWith(nu)) return 6;
      if (code.includes(nu)) return 4;
      const compact = u.replace('-', '');
      if (compact && code.replace('-', '').includes(compact)) return 3;
      return 0;
    }
    if (code === u) return 10;
    if (/^[ABC]?\d+$/.test(u)) {
      const nu = /^[A-Z]/.test(u) ? 'MXC-' + u : u;
      if (code === nu) return 9;
      if (code.startsWith(nu)) return 5;
    }
    if (u.length >= 4 && code.startsWith(u)) return 6;
    const m2 = u.match(/^(\d+(?:\.\d+)?)[*×X](\d+(?:\.\d+)?)$/);
    if (m2) {
      const a = parseFloat(m2[1]), b = parseFloat(m2[2]), w = p.w, h = p.h;
      if (w != null && h != null && ((Math.abs(w - a) < 0.5 && Math.abs(h - b) < 0.5) ||
        (Math.abs(w - b) < 0.5 && Math.abs(h - a) < 0.5))) return 7;
      if ((p.spec_raw || '').toUpperCase().replace(/\s+/g, '').includes(u.replace('×', '*'))) return 4;
      return 0;
    }
    const blob = [
      code, p.spec_raw || '', (p.models || []).join(' '), (p.suppliers || []).join(' '),
      (p.notes || []).join(' '), (p.ref_codes || []).join(' '), (p.recommend_codes || []).join(' '),
      p.form_group || '', p.class_label || '', mfrOf(p), p.vendor_series || '', p.source_file || '',
    ].join(' ').toUpperCase();
    return blob.includes(u) ? 2 : 0;
  }

  function computeSearch() {
    const q = $('s-q').value.trim();
    const tokens = q ? q.split(/[\s,，;；、]+/).filter(Boolean) : [];
    const cls = $('s-cls').value;
    const form = $('s-form').value;
    const gv = id => { const n = parseFloat($(id).value); return Number.isFinite(n) ? n : null; };
    const wmin = gv('s-wmin'), wmax = gv('s-wmax'), hmin = gv('s-hmin'), hmax = gv('s-hmax');
    const mmin = gv('s-mmin'), mmax = gv('s-mmax');
    const finmin = gv('s-finmin'), finmax = gv('s-finmax'), basemin = gv('s-basemin'), basemax = gv('s-basemax');
    const areamin = gv('s-areamin'), areamax = gv('s-areamax');
    const wave = $('s-wave').value, waveSource = $('s-wavesource').value;
    const mfr = $('s-mfr').value;
    const incdep = $('s-incdep').checked;
    const sort = $('s-sort').value;

    const out = [];
    for (const p of state.profiles) {
      if (cls && seriesOf(p) !== cls) continue;
      if (mfr && mfrOf(p) !== mfr) continue;
      if (!incdep && isDep(p)) continue;
      if (form && p.form_group !== form) continue;
      if (wmin != null && !(p.w != null && p.w >= wmin)) continue;
      if (wmax != null && !(p.w != null && p.w <= wmax)) continue;
      if (hmin != null && !(p.h != null && p.h >= hmin)) continue;
      if (hmax != null && !(p.h != null && p.h <= hmax)) continue;
      if (mmin != null && !(p.meter_kg_m != null && p.meter_kg_m >= mmin)) continue;
      if (mmax != null && !(p.meter_kg_m != null && p.meter_kg_m <= mmax)) continue;
      if (finmin != null && !(p.fin_thickness_mm != null && p.fin_thickness_mm >= finmin)) continue;
      if (finmax != null && !(p.fin_thickness_mm != null && p.fin_thickness_mm <= finmax)) continue;
      if (basemin != null && !(p.base_thickness_mm != null && p.base_thickness_mm >= basemin)) continue;
      if (basemax != null && !(p.base_thickness_mm != null && p.base_thickness_mm <= basemax)) continue;
      if (areamin != null && !(p.area_mm2 != null && p.area_mm2 >= areamin)) continue;
      if (areamax != null && !(p.area_mm2 != null && p.area_mm2 <= areamax)) continue;
      if (wave && (p.wave_fin || 'unknown') !== wave) continue;
      if (waveSource) {
        const src = p.wave_fin_source || '';
        if (waveSource === 'vendor_block') { if (!src.startsWith('vendor_block')) continue; }
        else if (src !== waveSource) continue;
      }
      let sc = 0, ok = true;
      for (const t of tokens) {
        const s = tokScore(p, t);
        if (!s) { ok = false; break; }
        sc += s;
      }
      if (!ok) continue;
      out.push({p, sc});
    }
    out.sort((a, b) => {
      if (sort === 'meter_asc') return (a.p.meter_kg_m == null ? 999 : a.p.meter_kg_m) - (b.p.meter_kg_m == null ? 999 : b.p.meter_kg_m);
      if (sort === 'meter_desc') return (b.p.meter_kg_m || 0) - (a.p.meter_kg_m || 0);
      if (sort === 'size_desc') return ((b.p.w || 0) * (b.p.h || 0)) - ((a.p.w || 0) * (a.p.h || 0));
      if (b.sc !== a.sc) return b.sc - a.sc;
      return a.p.code.localeCompare(b.p.code, undefined, {numeric: true});
    });
    return out.map(x => x.p);
  }

  function buildPager(pages) {
    const frag = document.createDocumentFragment();
    const cur = sState.page;
    const addBtn = (label, target, disabled, current) => {
      const b = el('button', label, 'btn small' + (current ? ' current' : ''));
      b.type = 'button';
      b.disabled = disabled;
      b.addEventListener('click', () => {
        sState.page = target;
        renderSearch();
        window.scrollTo({top: 0, behavior: 'smooth'});
      });
      frag.append(b);
    };
    addBtn('上一页', cur - 1, cur <= 1, false);
    const nums = Array.from(new Set([1, pages, cur - 1, cur, cur + 1].filter(x => x >= 1 && x <= pages))).sort((a, b) => a - b);
    let last = 0;
    for (const n of nums) {
      if (n - last > 1) frag.append(el('span', '…', 'hint'));
      addBtn(String(n), n, false, n === cur);
      last = n;
    }
    addBtn('下一页', cur + 1, cur >= pages, false);
    return frag;
  }

  function renderSearch() {
    const items = computeSearch();
    sState.lastItems = items;
    const total = items.length;
    const pages = Math.max(1, Math.ceil(total / sState.size));
    if (sState.page > pages) sState.page = pages;
    const start = (sState.page - 1) * sState.size;
    const slice = items.slice(start, start + sState.size);
    $('search-count').textContent = '共找到 ' + total + ' 条型材记录（当前第 ' + sState.page + ' / ' + pages + ' 页）';
    const grid = $('search-grid');
    if (slice.length) {
      grid.replaceChildren(...slice.map(p => createCard(p, 0)));
    } else {
      grid.replaceChildren(el('div', '未找到符合条件的型材，请放宽尺寸/重量范围或勾选更多类别。', 'empty form-full'));
    }
    $('search-top-pager').replaceChildren(buildPager(pages));
    $('search-pager').replaceChildren(buildPager(pages));
  }

  function resetSearchFilters(doRender = true) {
    for (const id of ['s-q','s-wmin','s-wmax','s-hmin','s-hmax','s-mmin','s-mmax',
      's-finmin','s-finmax','s-basemin','s-basemax','s-areamin','s-areamax']) {
      $(id).value = '';
    }
    $('s-cls').value = '';
    $('s-form').value = '';
    $('s-mfr').value = '';
    $('s-wave').value = '';
    $('s-wavesource').value = '';
    $('s-incdep').checked = false;
    $('s-sort').value = 'code';
    sState.page = 1;
    if (doRender) renderSearch();
  }

  function searchByText(txt) {
    switchTab('search');
    resetSearchFilters(false);
    $('s-q').value = txt;
    renderSearch();
  }

  function exportProfilesCsv(items, filename) {
    if (!items.length) { showToast('暂无可导出的型材记录'); return; }
    const header = ['型材编码','记录ID','厂家','厂家系列','优选分类','截面形态分组','截面宽W(mm)','截面高H(mm)','原图规格标注','截面积(mm²)','理论米重(kg/m)','齿片厚度(mm)','基板厚度(mm)','厚度置信度','波浪齿','波浪齿判定来源','适用机种','供应商编号','推荐/关联编码','来源图面','备注'];
    const rows = items.map(p => [
      p.code, p.id, mfrOf(p), p.vendor_series || '', p.class_label, p.form_group,
      p.w, p.h, p.spec_raw, p.area_mm2, p.meter_kg_m, p.fin_thickness_mm, p.base_thickness_mm,
      p.thickness_conf, waveLabel(p), waveSourceLabel(p), (p.models || []).join(' '),
      (p.suppliers || []).join(' '), (p.recommend_codes || []).join(' '),
      p.source_file || '', (p.notes || []).join('；'),
    ]);
    downloadCsv(filename, header, rows);
  }

  // ---------- Detail & Compare Modals ----------
  function applyZoom() {
    const img = document.querySelector('#detail-svg-box img');
    if (!img) return;
    if (detailScale === 1) {
      img.classList.remove('zoomed');
      img.style.width = '';
      img.style.height = '';
    } else {
      img.classList.add('zoomed');
      img.style.width = Math.round(detailScale * 100) + '%';
      img.style.height = 'auto';
    }
  }

  function openDetail(id) {
    const p = state.byId.get(id);
    if (!p) return;
    $('detail-title').textContent = p.code + '（' + p.id + '）';
    const body = $('detail-content');
    const tags = el('div', null, 'tags');
    appendBadges(tags, p);

    const grid = el('div', null, 'detail-grid');
    const left = el('div');
    const svgBox = el('div', null, 'detail-svg-box');
    svgBox.id = 'detail-svg-box';
    if (p.asset_id) {
      const img = document.createElement('img');
      img.src = assetUrl(p.asset_id);
      img.alt = p.code + ' 截面大图';
      svgBox.append(img);
    } else {
      svgBox.append(el('span', '暂无截面预览', 'thumb-empty'));
    }
    left.append(svgBox);

    const controls = el('div', null, 'toolbar mt-8');
    const zoomGroup = el('div', null, 'inline-group');
    const btnIn = el('button', '放大', 'btn small');
    const btnOut = el('button', '缩小', 'btn small');
    const btnReset = el('button', '适应', 'btn small');
    btnIn.type = btnOut.type = btnReset.type = 'button';
    btnIn.addEventListener('click', () => { detailScale = Math.min(5, detailScale * 1.25); applyZoom(); });
    btnOut.addEventListener('click', () => { detailScale = Math.max(0.4, detailScale * 0.8); applyZoom(); });
    btnReset.addEventListener('click', () => { detailScale = 1; applyZoom(); });
    zoomGroup.append(btnIn, btnOut, btnReset);

    const opGroup = el('div', null, 'inline-group');
    if (p.asset_id) {
      const dl = el('a', p.asset_kind === 'svg' ? '下载 SVG' : '下载预览图', 'btn small');
      dl.href = assetUrl(p.asset_id, p.code + '_截面预览');
      dl.download = '';
      opGroup.append(dl);
    }
    const sim = el('button', '以此为基准找相似', 'btn small');
    sim.type = 'button';
    sim.addEventListener('click', () => { $('detail-dialog').close(); similarFrom(p.id); });
    opGroup.append(sim);
    if (state.me && state.me.edit) {
      const editBtn = el('button', '编辑此条', 'btn small');
      editBtn.type = 'button';
      editBtn.addEventListener('click', () => { $('detail-dialog').close(); editProfile(p.id); });
      opGroup.append(editBtn);
    }
    controls.append(zoomGroup, opGroup);
    left.append(controls);

    if (p.cad_xy) {
      const [cx, cy] = p.cad_xy;
      const cadCmd = 'Z C ' + cx + ',' + cy + ' 160 ';
      const cad = el('div', null, 'cad-box');
      const d1 = el('div');
      d1.append(el('strong', '原 DWG 定位坐标：'), '中心 X=' + cx + ', Y=' + cy);
      const d2 = el('div', 'AutoCAD 命令行依次输入 Z → C → ');
      d2.append(el('code', cx + ',' + cy), ' → 高度 ', el('code', '160'));
      const copyBtn = el('button', '复制定位命令序列', 'btn small mt-8');
      copyBtn.type = 'button';
      copyBtn.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(cadCmd);
          const orig = copyBtn.textContent;
          copyBtn.textContent = '已复制 ✓';
          setTimeout(() => { if (copyBtn.isConnected) copyBtn.textContent = orig; }, 1800);
          showToast('已复制 AutoCAD 定位命令');
        } catch {
          copyBtn.textContent = '复制失败，请手动复制';
          showToast('复制失败，请手动复制坐标：' + cx + ',' + cy);
        }
      });
      cad.append(d1, d2, copyBtn);
      left.append(cad);
    }

    const right = el('div');
    const table = el('table', null, 'data');
    const addRow = (label, valueNode) => {
      const tr = table.insertRow();
      const th = document.createElement('th');
      th.textContent = label;
      tr.append(th);
      const td = tr.insertCell();
      if (valueNode instanceof Node) td.append(valueNode);
      else td.textContent = valueNode;
    };
    addRow('型材编码', p.code + (p.dup_code ? '（原图存在同码不同截面记录）' : ''));
    addRow('厂家 / 系列', mfrOf(p) + (p.vendor_series ? ' / ' + p.vendor_series : ''));
    addRow('优选分类', (p.class_label || '') + (p.letter ? '（格内标识 ' + p.letter + '）' : ''));
    addRow('截面宽 W × 高 H', fmt(p.w) + ' × ' + fmt(p.h) + ' mm（来源：' +
      (DIM_SOURCE_LABELS[p.dim_source] || p.dim_source || '—') + '）');
    addRow('原图规格字符串', p.spec_raw || '—');
    addRow('截面积（估算）', fmt(p.area_mm2, 1) + ' mm²');
    addRow('齿片厚度（估算）', fmt(p.fin_thickness_mm, 2) + ' mm（' + thicknessConfLabel(p) + '）');
    addRow('基板厚度（估算）', fmt(p.base_thickness_mm, 2) + ' mm' +
      (p.thickness_conf === 'solid_overall' ? '（实心件整体厚度）' : ''));
    addRow('波浪齿', waveLabel(p) + '；来源：' + waveSourceLabel(p) + '；置信度：' +
      (({high: '高', medium: '中', low: '低'})[p.wave_fin_conf] || '低'));
    addRow('理论米重（估算）', fmt(p.meter_kg_m, 4) + ' kg/m' +
      (p.area_conf ? '（' + (AREA_CONF_FULL[p.area_conf] || p.area_conf) + '）' : ''));
    addRow('截面形态分组', p.form_group || '—');
    addRow('主要尺寸标注', (p.dim_labels || []).slice(0, 16).join(', ') || '—');
    addRow('供应商编号', (p.suppliers || []).join(', ') || '—');
    if (p.source_file) addRow('来源图面', p.source_file);
    if (p.vendor_material || p.vendor_finish) {
      addRow('材质 / 表面处理', [p.vendor_material || '—', p.vendor_finish || '—'].join(' / '));
    }

    const chipList = (arr, cls, onClick) => {
      if (!arr || !arr.length) return '—';
      const box = el('div', null, 'tags');
      for (const item of arr) {
        const b = el('button', item, cls);
        b.type = 'button';
        b.addEventListener('click', () => onClick(item));
        box.append(b);
      }
      return box;
    };
    addRow('推荐/关联编码', chipList(p.recommend_codes, 'mchip rec', c => { $('detail-dialog').close(); openDetailByCode(c); }));
    addRow('同格参考编码', chipList(p.ref_codes, 'mchip', c => { $('detail-dialog').close(); openDetailByCode(c); }));
    addRow('图纸备注', (p.notes || []).join('；') || '无');
    addRow('适用机种 (' + (p.models || []).length + ')', chipList(p.models, 'mchip', m => { $('detail-dialog').close(); searchByText(m); }));

    const disclaimer = el('div', '提示：截面积、理论米重、齿厚、基板厚度及几何波浪齿判定仅供快速初筛，正式核价/开模前请以供应商实测米重和正式零件图为准。', 'callout mt-10 m-0');
    right.append(table, disclaimer);
    grid.append(left, right);
    body.replaceChildren(tags, grid);
    detailScale = 1;
    $('detail-dialog').showModal();
  }

  function openDetailByCode(code) {
    const u = String(code || '').trim().toUpperCase().replace(/[－—]/g, '-');
    const normalized = /^[ABC]\d+$/.test(u) ? 'MXC-' + u : u;
    const matches = state.profiles.filter(p => [u, normalized].includes(p.code.toUpperCase()));
    if (!matches.length) return searchByText(code);
    if (matches.length === 1) return openDetail(matches[0].id);
    $('detail-title').textContent = '找到 ' + matches.length + ' 条记录，请核对后选择';
    const choices = el('div', null, 'tags');
    for (const p of matches) {
      const label = [p.id, mfrOf(p), p.spec_raw, isDep(p) ? '报废/不建议' : ''].filter(Boolean).join(' · ');
      const button = el('button', label, 'btn');
      button.type = 'button';
      button.addEventListener('click', () => openDetail(p.id));
      choices.append(button);
    }
    $('detail-content').replaceChildren(choices);
    $('detail-dialog').showModal();
  }

  function similarFrom(id) {
    const p = state.byId.get(id);
    if (!p) return;
    const L = parseFloat($('m-L').value) || 100;
    $('m-W').value = p.w != null ? p.w : (p.spec_w != null ? p.spec_w : '');
    $('m-H').value = p.h != null ? p.h : (p.spec_h != null ? p.spec_h : '');
    $('m-wunit').value = 'piece_g';
    $('m-weight').value = p.meter_kg_m != null ? Math.round(p.meter_kg_m * L * 10) / 10 : '';
    for (const gid of ['m-fin', 'm-base', 'm-area']) $(gid).value = '';
    $('m-wave').value = '';
    const ser = seriesOf(p);
    const mf = mfrOf(p);
    for (const cb of document.querySelectorAll('.m-cls')) cb.checked = (cb.value === 'A' || cb.value === 'B' || cb.value === ser);
    for (const cb of document.querySelectorAll('.m-mfr')) { if (cb.value === mf) cb.checked = true; }
    if (isDep(p)) $('m-incdep').checked = true;
    switchTab('match');
    runMatch();
  }

  function toggleCompare(id) {
    if (compareSet.has(id)) compareSet.delete(id);
    else {
      if (compareSet.size >= 4) { showToast('最多同时对比 4 个型材，请先移除部分项'); return; }
      compareSet.add(id);
    }
    updateTray();
    renderSearch();
    if (matchState.criteria) renderMatchResults();
  }

  function updateTray() {
    const tray = $('compare-tray');
    tray.hidden = compareSet.size === 0;
    const box = $('compare-chips');
    box.replaceChildren(...Array.from(compareSet).map(id => {
      const p = state.byId.get(id);
      const chip = el('span', null, 'tray-chip');
      const rm = el('button', '×');
      rm.type = 'button';
      rm.setAttribute('aria-label', '移出 ' + (p ? p.code : id));
      rm.addEventListener('click', () => toggleCompare(id));
      chip.append(document.createTextNode(p ? p.code : id), rm);
      return chip;
    }));
  }

  function openCompareModal() {
    const ps = Array.from(compareSet).map(id => state.byId.get(id)).filter(Boolean);
    if (ps.length < 2) { showToast('请至少选择 2 个型材进行并排对比'); return; }
    const L = parseFloat($('m-L').value) || 100;
    const table = el('table', null, 'data');
    const head = table.createTHead().insertRow();
    head.append(el('th', '项目'));
    for (const p of ps) head.append(el('th', p.code + '（' + mfrOf(p) + '）', 'compare-col'));
    const tbody = table.createTBody();
    const imgRow = tbody.insertRow();
    imgRow.insertCell().append(el('strong', '截面预览'));
    for (const p of ps) {
      const td = imgRow.insertCell();
      const box = el('div', null, 'compare-thumb');
      if (p.asset_id) {
        const img = document.createElement('img');
        img.src = assetUrl(p.asset_id);
        img.alt = p.code;
        box.append(img);
      } else {
        box.append(el('span', '暂无截面预览', 'thumb-empty'));
      }
      td.append(box);
    }
    const specs = [
      ['厂家 / 系列', p => mfrOf(p) + (p.vendor_series ? ' / ' + p.vendor_series : '')],
      ['优选分类', p => p.class_label || '—'],
      ['截面宽 W (mm)', p => fmt(p.w)],
      ['截面高 H (mm)', p => fmt(p.h)],
      ['原规格标注', p => p.spec_raw || '—'],
      ['截面积 (mm²)', p => fmt(p.area_mm2, 1)],
      ['理论米重 (kg/m)', p => fmt(p.meter_kg_m, 4)],
      ['按 L=' + L + 'mm 估算单重 (g)', p => p.meter_kg_m != null ? fmt(p.meter_kg_m * L, 1) : '—'],
      ['齿片厚度 (mm)', p => fmt(p.fin_thickness_mm, 2)],
      ['基板厚度 (mm)', p => fmt(p.base_thickness_mm, 2)],
      ['波浪齿 / 来源', p => waveLabel(p) + ' / ' + waveSourceLabel(p)],
      ['形态分组', p => p.form_group || '—'],
      ['适用机种数', p => String((p.models || []).length)],
      ['供应商编号', p => (p.suppliers || []).join(', ') || '—'],
      ['备注 / 风险', p => (p.notes || []).join('；') || '无'],
    ];
    for (const [label, fn] of specs) {
      const tr = tbody.insertRow();
      tr.insertCell().append(el('strong', label));
      for (const p of ps) tr.insertCell().textContent = fn(p);
    }
    const wrap = el('div', null, 'table-scroll');
    wrap.append(table);
    $('compare-content').replaceChildren(wrap);
    $('compare-dialog').showModal();
  }

  // ---------- Summary Tab ----------
  function gotoSummaryFilter(form, cls) {
    switchTab('search');
    resetSearchFilters(false);
    if (form) $('s-form').value = form;
    if (cls) $('s-cls').value = cls;
    renderSearch();
  }

  function gotoMfrFilter(mfr, series = '') {
    switchTab('search');
    resetSearchFilters(false);
    $('s-mfr').value = mfr;
    if (series && series !== '未分系列') $('s-q').value = series;
    renderSearch();
  }

  function gotoWidthBand(label) {
    switchTab('search');
    resetSearchFilters(false);
    if (label.startsWith('≥')) {
      $('s-wmin').value = parseFloat(label.slice(1));
    } else {
      const [lo, hi] = label.split('–').map(Number);
      $('s-wmin').value = lo;
      $('s-wmax').value = hi - 0.001;
    }
    renderSearch();
  }

  function renderSummary() {
    const s = state.summary || {}, m = state.meta || {};
    const byS = s.by_series || {};
    const total = Math.max(1, state.profiles.length);
    const depList = state.profiles.filter(isDep);
    const altRows = state.profiles.filter(p => (p.recommend_codes && p.recommend_codes.length) ||
      (p.notes || []).some(n => /优选MXC|优先用|降本/.test(n))).slice(0, 60);
    const wBands = s.w_bands || {};
    const maxBand = Math.max(1, ...Object.values(wBands));

    const root = $('summary-content');
    const intro = el('div', null, 'info-callout');
    intro.append(
      el('strong', '数据口径与来源说明：'), document.createTextNode((m.drawing_title_claim || '') + ' '),
      document.createElement('br'),
      document.createTextNode(m.count_note || ''),
      document.createElement('br'),
      el('strong', '分类依据：'),
      document.createTextNode('优选分类（A/B/C）取自原图官方优选等级与编码系列；点击任意数字或条形图可直接下钻到搜索页。')
    );

    const grid = el('div', null, 'summary-grid');
    const left = el('div');
    const right = el('div');

    // 1. Official A/B/C table
    const p1 = el('div', null, 'panel mb-16');
    p1.append(el('div', '1. 优选等级分类汇总（原厂 MXC 官方）', 'panel-title'));
    const t1 = el('table', null, 'data');
    const h1 = t1.createTHead().insertRow();
    for (const k of ['优选分类', '记录数', '占比', '选用原则', '操作']) h1.append(el('th', k));
    const b1 = t1.createTBody();
    const defs = [
      ['A', 'A类优选', '优选标准截面，采购与开模优先在此池匹配'],
      ['B', 'B类常规', '常规在库截面，按截面尺寸与米重就近选型'],
      ['C', 'C类慎用', '原图标注“尽量不用/不建议选取”，仅特殊场景评估'],
    ];
    for (const [code, label, desc] of defs) {
      const cnt = byS[code] || 0;
      const tr = b1.insertRow();
      tr.insertCell().append(el('span', label, 'badge-pill b-' + code));
      tr.insertCell().textContent = String(cnt);
      tr.insertCell().textContent = ((cnt / total) * 100).toFixed(1) + '%';
      tr.insertCell().textContent = desc;
      const btn = el('button', '查看 ' + code + ' 类', 'btn small');
      btn.type = 'button';
      btn.addEventListener('click', () => gotoSummaryFilter('', code));
      tr.insertCell().append(btn);
    }
    const w1 = el('div', null, 'table-scroll');
    w1.append(t1);
    p1.append(w1);
    left.append(p1);

    // 2. Vendor summary
    const p2 = el('div', null, 'panel mb-16');
    p2.append(el('div', '2. 厂家来源汇总（保留真实厂家编码）', 'panel-title'));
    const t2 = el('table', null, 'data');
    const h2 = t2.createTHead().insertRow();
    for (const k of ['厂家 / 系列', '记录数', '有截面预览', '有面积', '有米重', '操作']) h2.append(el('th', k));
    const b2 = t2.createTBody();
    for (const [k, v] of Object.entries(s.by_vendor_series || {}).sort((a, b) => b[1] - a[1])) {
      const sepIdx = k.indexOf(' / ');
      const mf = sepIdx >= 0 ? k.slice(0, sepIdx) : k;
      const vs = sepIdx >= 0 ? k.slice(sepIdx + 3) : '未分系列';
      const rows = state.profiles.filter(p => isVendor(p) && mfrOf(p) === mf && (p.vendor_series || '未分系列') === vs);
      const tr = b2.insertRow();
      const c0 = tr.insertCell();
      c0.append(el('span', mf, 'badge-pill b-mfr-' + mfrClass(mf)), ' ', el('strong', vs));
      tr.insertCell().textContent = String(v);
      tr.insertCell().textContent = String(rows.filter(r => Boolean(r.asset_id)).length);
      tr.insertCell().textContent = String(rows.filter(r => r.area_mm2 != null).length);
      tr.insertCell().textContent = String(rows.filter(r => r.meter_kg_m != null).length);
      const btn = el('button', '查看', 'btn small');
      btn.type = 'button';
      btn.addEventListener('click', () => gotoMfrFilter(mf, vs));
      tr.insertCell().append(btn);
    }
    const w2 = el('div', null, 'table-scroll');
    w2.append(t2);
    p2.append(w2);
    if (m.vendor_note) p2.append(el('div', m.vendor_note, 'hint mt-8'));
    left.append(p2);

    // 3. Form group cross-tab
    const p3 = el('div', null, 'panel mb-16');
    p3.append(el('div', '3. 截面形态分组 × 优选等级交叉表（原厂 MXC，点击数字下钻）', 'panel-title'));
    const t3 = el('table', null, 'data');
    const h3 = t3.createTHead().insertRow();
    for (const k of ['截面形态分组', 'A类', 'B类', 'C类', '合计', '占比']) h3.append(el('th', k));
    const b3 = t3.createTBody();
    const formEntries = Object.entries(s.by_form || {}).sort((a, b) =>
      ((b[1].A || 0) + (b[1].B || 0) + (b[1].C || 0)) - ((a[1].A || 0) + (a[1].B || 0) + (a[1].C || 0)));
    for (const [grp, vals] of formEntries) {
      const sum = (vals.A || 0) + (vals.B || 0) + (vals.C || 0);
      const tr = b3.insertRow();
      tr.insertCell().append(el('strong', grp));
      for (const [cnt, cls] of [[vals.A || 0, 'A'], [vals.B || 0, 'B'], [vals.C || 0, 'C'], [sum, '']]) {
        const td = tr.insertCell();
        const btn = el('button', String(cnt), 'link-num');
        btn.type = 'button';
        btn.addEventListener('click', () => gotoSummaryFilter(grp, cls));
        td.append(btn);
      }
      tr.insertCell().textContent = ((sum * 100) / total).toFixed(1) + '%';
    }
    const w3 = el('div', null, 'table-scroll');
    w3.append(t3);
    p3.append(w3);
    left.append(p3);

    // 4. Risks & recommendations
    const p4 = el('div', null, 'panel');
    p4.append(el('div', '4. 风险提示与图面替代关系汇总', 'panel-title'));
    const depBox = el('div', null, 'callout');
    depBox.append(el('strong', '默认排除的风险型材（' + depList.length + ' 条）——模具报废 / 废弃不用 / 不建议：'));
    const depTags = el('div', null, 'tags mt-8');
    for (const dp of depList) {
      const b = el('button', dp.code, 'mchip risk');
      b.type = 'button';
      b.title = (dp.notes || []).join('；');
      b.addEventListener('click', () => openDetail(dp.id));
      depTags.append(b);
    }
    depBox.append(depTags);
    const dupBox = el('div', '同码不同截面记录：同码条目均独立保留并标注“同码多条目”，选用时请核对截面图尺寸而非只看编码。', 'callout purple');
    p4.append(depBox, dupBox, el('div', '图面注有“优选 / 降本 / 替代”关系的条目（前 ' + altRows.length + ' 条）：', 'panel-subtitle mt-10'));
    const t4 = el('table', null, 'data');
    const h4 = t4.createTHead().insertRow();
    for (const k of ['条目', '推荐/相关编码', '原图备注']) h4.append(el('th', k));
    const b4 = t4.createTBody();
    for (const ap of altRows) {
      const tr = b4.insertRow();
      const bCode = el('button', ap.code, 'link-num');
      bCode.type = 'button';
      bCode.addEventListener('click', () => openDetail(ap.id));
      tr.insertCell().append(bCode);
      const rcCell = tr.insertCell();
      if (ap.recommend_codes && ap.recommend_codes.length) {
        const tg = el('div', null, 'tags');
        for (const c of ap.recommend_codes) {
          const cb = el('button', c, 'mchip rec');
          cb.type = 'button';
          cb.addEventListener('click', () => openDetailByCode(c));
          tg.append(cb);
        }
        rcCell.append(tg);
      } else {
        rcCell.textContent = '—';
      }
      tr.insertCell().textContent = (ap.notes || []).filter(n => /优选|降本|优先/.test(n)).join('；') || '—';
    }
    const w4 = el('div', null, 'table-scroll capped');
    w4.append(t4);
    p4.append(w4);
    left.append(p4);

    // Right 1: Width bands
    const pr1 = el('div', null, 'panel mb-16');
    pr1.append(el('div', '截面宽 W 尺寸区间分布（点击下钻）', 'panel-title'));
    const tr1 = el('table', null, 'data');
    tr1.createTHead().insertRow().append(el('th', '截面宽度区间（点击条形筛选）'));
    const br1 = tr1.createTBody();
    for (const [band, cnt] of Object.entries(wBands)) {
      const tr = br1.insertRow();
      const btn = el('button', null, 'bar-btn');
      btn.type = 'button';
      const bg = el('div', null, 'bar-bg');
      const fg = el('div', null, 'bar-fg');
      fg.style.width = Math.round((cnt * 100) / maxBand) + '%';
      bg.append(fg);
      btn.append(el('span', band + ' mm', 'bar-label'), bg, el('span', String(cnt), 'bar-val'));
      btn.addEventListener('click', () => gotoWidthBand(band));
      tr.insertCell().append(btn);
    }
    pr1.append(tr1, el('div', '截面宽/高分布基于截面几何横向宽、纵向高统计。', 'hint mt-8'));
    right.append(pr1);

    // Right 2: Methodology
    const pr2 = el('div', null, 'panel');
    pr2.append(el('div', '米重与匹配评分说明', 'panel-title'));
    const ul = el('ul');
    for (const line of [
      '米重估算：' + (m.weight_disclaimer || '由截面面积按铝合金密度 2.7 g/cm³ 估算。'),
      '置信度分布：高置信（双法互校）' + (s.area_high || 0) + ' 条，中置信（单法估算）' + (s.area_medium || 0) + ' 条。',
      '几何筛选覆盖：齿厚 ' + (m.fin_thickness_count || 0) + ' 条、基板/整体厚度 ' + (m.base_thickness_count || 0) + ' 条；波浪齿有 ' +
        (m.wave_yes_count || 0) + '、无 ' + (m.wave_no_count || 0) + '、未确定 ' + (m.wave_unknown_count || 0) + ' 条。',
      '长度 L 用于把理论米重换算成单件重量（g = kg/m × mm），与输入的单件重量比对；输入米重时直接比对米重。',
      '尺寸与重量得分按设定权重加权，并叠加 A 类优选加分（+3 分）、C 类慎用降分（-10 分）及旋转 90° 扣分（-1.5 分）。',
    ]) {
      ul.append(el('li', line));
    }
    pr2.append(ul);
    right.append(pr2);

    grid.append(left, right);
    root.replaceChildren(intro, grid);
  }

  // ---------- Rivets Tab ----------
  function renderRivetAll() {
    const r = state.rivets || {cylinder: [], common_notes: [], sheet_asset_ids: []};
    const notesBox = $('rivet-notes');
    const ul = el('ul');
    for (const n of (r.common_notes || [])) ul.append(el('li', n));
    notesBox.replaceChildren(
      el('strong', '原图共性铆接要求：'), ul,
      el('div', '注：铆脚部分作为参考资料独立呈现，不参与散热器型材截面匹配。', 'hint mt-8')
    );
    $('rivet-region').textContent = r.source_region_hint || '';
    renderRivetTable();

    const imgs = $('rivet-imgs');
    imgs.replaceChildren(...(r.sheet_asset_ids || []).map((aid, i) => {
      const card = el('div', null, 'card');
      card.append(el('strong', '钣金件铆角参考零件图 ' + (i + 1)));
      const thumb = el('div', null, 'thumb tall');
      const img = document.createElement('img');
      img.src = assetUrl(aid);
      img.alt = '钣金件铆角参考零件图 ' + (i + 1);
      img.loading = 'lazy';
      thumb.append(img);
      thumb.addEventListener('click', () => {
        $('detail-title').textContent = '钣金件铆角参考零件图 ' + (i + 1);
        const box = el('div', null, 'detail-svg-box');
        const big = document.createElement('img');
        big.src = assetUrl(aid);
        big.alt = img.alt;
        box.append(big);
        $('detail-content').replaceChildren(box);
        $('detail-dialog').showModal();
      });
      card.append(thumb);
      return card;
    }));
  }

  function rivetFiltered() {
    const q = ($('rivet-q').value || '').trim().toUpperCase();
    const rows = (state.rivets && state.rivets.cylinder) || [];
    if (!q) return rows;
    return rows.filter(r => [r.code, r.name, r.A, r.B, r.C, r.D, r.L].join(' ').toUpperCase().includes(q));
  }

  function renderRivetTable() {
    const rows = rivetFiltered();
    const table = el('table', null, 'data');
    const head = table.createTHead().insertRow();
    for (const k of ['物料编码', '名称', '焊接部分 A', '支撑部分 B', '焊接长度 C', '支撑长度 D', '铆接长度 L']) {
      head.append(el('th', k));
    }
    const tbody = table.createTBody();
    for (const r of rows) {
      const tr = tbody.insertRow();
      tr.insertCell().append(el('strong', r.code || ''));
      for (const k of ['name', 'A', 'B', 'C', 'D', 'L']) tr.insertCell().textContent = r[k] || '';
    }
    $('rivet-table-box').replaceChildren(table);
  }

  // ---------- Server-backed Update Tab ----------
  function parseCsvText(text) {
    const rows = [];
    let row = [], cell = '', quoted = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (quoted) {
        if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; }
        else if (c === '"') quoted = false;
        else cell += c;
      } else if (c === '"') quoted = true;
      else if (c === ',') { row.push(cell); cell = ''; }
      else if (c === '\n' || c === '\r') {
        if (c === '\r' && text[i + 1] === '\n') i++;
        row.push(cell); cell = '';
        if (row.some(v => v !== '')) rows.push(row);
        row = [];
      } else cell += c;
    }
    if (quoted) throw new Error('CSV 引号未闭合，请检查文件。');
    row.push(cell);
    if (row.some(v => v !== '')) rows.push(row);
    return rows;
  }

  function csvToProfiles(text) {
    const rows = parseCsvText(text.replace(/^\uFEFF/, ''));
    if (rows.length < 2) return [];
    const heads = rows[0].map(x => x.trim());
    const named = heads.filter(Boolean);
    if (new Set(named).size !== named.length) throw new Error('CSV 包含重复列名，请检查文件。');
    return rows.slice(1).map(cols => {
      if (cols.length > heads.length) throw new Error('CSV 数据列超出表头，请检查文件。');
      const r = Object.create(null);
      heads.forEach((h, i) => { r[h] = cols[i] || ''; });
      const get = (...ns) => {
        for (const n of ns) {
          if (r[n] != null && String(r[n]).trim() !== '') {
            return String(r[n]).replace(/^'(?=[=+\-@\t\r])/, '');
          }
        }
        return '';
      };
      const waveText = get('波浪齿');
      const wave = /^有/.test(waveText) ? 'yes' : /^无/.test(waveText) ? 'no' : 'unknown';
      const srcText = get('波浪齿判定来源');
      const blk = srcText.match(/标记块[（(]([^）)]+)[）)]/);
      const src = blk ? 'vendor_block:' + blk[1] : /无(?:明确)?标记/.test(srcText) ? 'vendor_no_mark' :
        /部分|局部/.test(srcText) ? 'note_partial' : /存疑|问号/.test(srcText) ? 'note_question' :
        srcText.includes('备注') ? 'note' : srcText.includes('几何') ? 'geometry' :
        srcText.includes('无齿片') ? 'no_fins' : srcText.includes('人工') ? 'manual' :
        srcText.includes('未分析') ? 'not_analyzed' : srcText.includes('数据不足') ? 'insufficient' : '';
      const thickText = get('厚度置信度');
      const thick = thickText.includes('实心') ? 'solid_overall' : thickText === '高' ? 'high' :
        thickText === '中' ? 'medium' : thickText === '低' ? 'low' : thickText === '无' ? 'none' :
        (['high','medium','low','none','solid_overall'].includes(thickText) ? thickText :
          ((get('齿片厚度(mm)') || get('基板厚度(mm)')) ? 'manual' : 'none'));
      const risk = get('风险提示'), flags = [];
      if (/报废|不建议|废弃/.test(risk)) flags.push('deprecated');
      if (/无截面/.test(risk)) flags.push('no_section');
      if (/未匹配到图纸/.test(risk)) flags.push('no_dxf');
      if (/无CAD图纸/.test(risk)) flags.push('no_cad');
      if (/规格文本异常/.test(risk)) flags.push('spec_anomaly');
      if (/清单规格重复/.test(risk)) flags.push('dup_spec');
      if (/标题栏型号与文件名不一致/.test(risk)) flags.push('title_block_mismatch');
      if (/无挤压标题栏/.test(risk)) flags.push('no_title_block');
      if (/买板加工/.test(risk)) flags.push('machined_part');
      if (/尺寸待核/.test(risk)) flags.push('dim_uncertain');
      if (/面积\/米重不可靠/.test(risk)) flags.push('area_unreliable');
      if (/C类尽量不用/.test(risk)) flags.push('class_c_caution');
      const mfr = get('厂家');
      if (risk && mfr && mfr !== '麦格米特') flags.push('vendor_profile');
      const cx = Number(get('原图CAD中心坐标X') || NaN), cy = Number(get('原图CAD中心坐标Y') || NaN);
      const asset = get('预览文件') || get('SVG文件名') || '';
      const isSvg = /\.svg$/i.test(asset);
      const patch = {
        code: get('型材编码'), id: get('记录ID') || undefined,
        manufacturer: mfr,
        vendor_series: get('厂家系列') || '', source_file: get('来源图面') || '',
        vendor_material: get('材质') || null, vendor_finish: get('表面处理') || null,
        class_label: get('优选分类') || undefined, form_group: get('截面形态分组') || get('形态分组'),
        w: get('截面宽W(mm)'), h: get('截面高H(mm)'), spec_raw: get('原图规格标注') || get('原规格标注'),
        dim_source: get('尺寸来源'), area_mm2: get('截面积(mm²)'), area_conf: get('面积来源'),
        meter_kg_m: get('理论米重(kg/m)'), fin_thickness_mm: get('齿片厚度(mm)'),
        base_thickness_mm: get('基板厚度(mm)'), thickness_conf: thickText && thick,
        wave_fin: waveText && wave, wave_fin_source: srcText && src,
        models: get('适用机种/关联物料编码') || get('适用机种'),
        suppliers: get('供应商编号'), recommend_codes: get('推荐/替代编码') || get('推荐/关联编码'),
        notes: get('图纸备注') || get('备注'), flags: flags.length ? flags : undefined,
        cad_xy: (Number.isFinite(cx) && Number.isFinite(cy)) ? [cx, cy] : null,
        svg: isSvg ? asset : undefined, preview: (!isSvg && asset) ? asset : undefined,
      };
      // Keep a sparse patch. The server applies defaults only to new records.
      return Object.fromEntries(Object.entries(patch).filter(([, v]) => v != null && v !== ''));
    });
  }

  async function runImport() {
    const files = Array.from($('u-files').files || []);
    const status = $('u-import-status');
    if (!files.length) { showToast('请先选择 JSON、CSV 或 SVG 文件'); return; }
    const mode = $('u-mode').value;
    const records = [], svgMap = Object.create(null), imgMap = Object.create(null), logs = [];
    function collect(map, entries) {
      for (const [name, content] of Object.entries(entries)) {
        if (name in svgMap || name in imgMap) throw new Error('图纸文件名重复，请核对后再导入。');
        map[name] = content;
      }
    }
    let meta = null, jsonCount = 0;
    status.textContent = '正在读取并解析本地文件…';
    try {
      for (const f of files) {
        const ext = (f.name.split('.').pop() || '').toLowerCase();
        const text = await f.text();
        if (ext === 'json') {
          const obj = JSON.parse(text);
          const ps = Array.isArray(obj) ? obj : obj.profiles;
          if (!Array.isArray(ps)) throw new Error(f.name + '：未找到 profiles 数组');
          records.push(...ps);
          jsonCount++;
          if (obj.meta) meta = obj.meta;
          collect(svgMap, obj.svg_map || {});
          collect(imgMap, obj.image_map || {});
          logs.push(f.name + '：读取 ' + ps.length + ' 条记录');
        } else if (ext === 'csv') {
          const ps = csvToProfiles(text);
          records.push(...ps);
          logs.push(f.name + '：读取 ' + ps.length + ' 条记录');
        } else if (ext === 'svg') {
          collect(svgMap, {[f.name]: text});
          logs.push(f.name + '：准备上传 SVG');
        } else {
          logs.push(f.name + '：不支持的格式，已跳过');
        }
      }
      if (!records.length && !Object.keys(svgMap).length && !Object.keys(imgMap).length) {
        throw new Error('没有可导入的记录或预览图');
      }
      const effectiveMode = (mode === 'replace' && jsonCount > 0) ? 'replace' : 'merge';
      if (mode === 'replace' && jsonCount === 0) {
        logs.push('提示：仅 JSON 文件支持整库替换，本次 CSV/SVG 将按合并模式导入。');
        showToast('仅 JSON 文件支持整库替换，本次将按合并模式导入');
      }
      if (effectiveMode === 'replace' && !confirm('整库替换将只保留本次导入的记录，并同步给所有授权成员。建议先导出当前库 JSON 备份。是否继续？')) {
        status.textContent = '已取消整库替换。';
        return;
      }
      $('u-import-btn').disabled = true;
      status.textContent = logs.join('\n') + '\n正在提交到服务端共享库…';
      const res = await apiPost('import', {
        revision: state.revision, mode: effectiveMode,
        profiles: records, svg_map: svgMap, image_map: imgMap, meta,
      });
      $('u-files').value = '';
      await loadLibrary(true);
      status.textContent = logs.join('\n') + '\n服务端导入成功（v' + res.revision + '）：共写入 ' +
        res.imported_profiles + ' 条记录、' + res.imported_assets + ' 张预览图；当前总计 ' +
        res.record_count + ' 条记录、' + res.unique_codes + ' 个唯一编码。';
      showToast('已同步更新服务端型材库');
    } catch (err) {
      status.textContent = '导入失败：' + (err.message || err);
    } finally {
      $('u-import-btn').disabled = false;
    }
  }

  function clearManualForm() {
    editingSnapshot = null;
    for (const id of ['u-code','u-id','u-mfr','u-vseries','u-w','u-h','u-area','u-meter','u-fin','u-base','u-models','u-notes']) {
      $(id).value = '';
    }
    $('u-wave').value = 'unknown';
    $('u-wavesource').value = 'manual';
    $('u-svg').value = '';
  }

  function editProfile(id) {
    const p = state.byId.get(id);
    if (!p) return;
    clearManualForm();
    switchTab('update');
    const vals = {
      'u-code': p.code, 'u-id': p.id, 'u-mfr': p.manufacturer || '麦格米特', 'u-vseries': p.vendor_series || '',
      'u-w': p.w, 'u-h': p.h, 'u-area': p.area_mm2, 'u-meter': p.meter_kg_m,
      'u-fin': p.fin_thickness_mm, 'u-base': p.base_thickness_mm,
      'u-models': (p.models || []).join(' '), 'u-notes': (p.notes || []).join('；'),
    };
    for (const [k, v] of Object.entries(vals)) $(k).value = v == null ? '' : String(v);
    $('u-wave').value = p.wave_fin || 'unknown';
    const uiWaveSource = ['manual', 'note', 'geometry'].includes(p.wave_fin_source) ? p.wave_fin_source : 'manual';
    $('u-wavesource').value = uiWaveSource;
    editingSnapshot = {
      id: p.id,
      w: $('u-w').value.trim(), h: $('u-h').value.trim(),
      area: $('u-area').value.trim(), meter: $('u-meter').value.trim(),
      fin: $('u-fin').value.trim(), base: $('u-base').value.trim(),
      wave: $('u-wave').value, uiWaveSource,
      dim_source: p.dim_source, area_conf: p.area_conf,
      thickness_conf: p.thickness_conf, wave_fin_source: p.wave_fin_source,
    };
  }

  async function saveManualProfile(event) {
    event.preventDefault();
    const val = id => $(id).value.trim();
    const code = val('u-code');
    if (!code) { showToast('请填写型材编码'); return; }
    const id = val('u-id').toUpperCase();
    const normalized = code.toUpperCase().replace(/[－—]/g, '-').replace(/^([ABC]\d+)$/, 'MXC-$1');
    if (!id && (state.byId.has(normalized) || state.profiles.some(p => p.code.toUpperCase() === normalized))) {
      showToast('该编码已有记录。请从详情进入编辑，或填写新的记录 ID。');
      return;
    }
    if (state.byId.has(id) && !confirm('记录 ' + id + ' 已存在，是否覆盖服务端记录？')) return;
    const snap = (editingSnapshot && editingSnapshot.id === id) ? editingSnapshot : null;
    const wVal = val('u-w'), hVal = val('u-h'), areaVal = val('u-area'), meterVal = val('u-meter');
    const finVal = val('u-fin'), baseVal = val('u-base');
    const waveVal = $('u-wave').value, waveSrcVal = $('u-wavesource').value;
    const raw = {
      id, code, manufacturer: val('u-mfr') || '麦格米特', vendor_series: val('u-vseries'),
      w: wVal, h: hVal, area_mm2: areaVal, meter_kg_m: meterVal,
      fin_thickness_mm: finVal, base_thickness_mm: baseVal,
      wave_fin: waveVal,
      wave_fin_source: (snap && snap.wave === waveVal && snap.uiWaveSource === waveSrcVal && snap.wave_fin_source) ? snap.wave_fin_source : waveSrcVal,
      models: val('u-models'), notes: val('u-notes'),
      thickness_conf: (snap && snap.fin === finVal && snap.base === baseVal && snap.thickness_conf) ? snap.thickness_conf : 'manual',
      area_conf: (snap && snap.area === areaVal && snap.meter === meterVal && snap.area_conf) ? snap.area_conf : 'manual',
      dim_source: (snap && snap.w === wVal && snap.h === hVal && snap.dim_source) ? snap.dim_source : 'manual',
    };
    const body = {revision: state.revision, profile: raw};
    const svgFile = $('u-svg').files[0];
    if (svgFile) {
      body.svg_name = svgFile.name;
      body.svg_text = await svgFile.text();
    }
    $('u-save-btn').disabled = true;
    try {
      const res = await apiPost('profile', body);
      editingSnapshot = null;
      await loadLibrary(true);
      switchTab('search');
      resetSearchFilters(false);
      $('s-q').value = res.code;
      renderSearch();
      showToast('已保存 ' + res.id + ' 至服务端型材库（v' + res.revision + '）');
    } catch (err) {
      showToast('保存失败：' + (err.message || err));
    } finally {
      $('u-save-btn').disabled = false;
    }
  }

  // ---------- Admin Access Control Modal ----------
  function parseEmployeeList(text) {
    const tokens = String(text || '').toUpperCase().split(/[\s,，;；、]+/).filter(Boolean);
    const unique = Array.from(new Set(tokens));
    const invalid = unique.filter(t => !EMP_RE.test(t));
    return {users: unique, invalid};
  }

  function setAclFeedback(msg, isError = false) {
    const box = $('acl-feedback');
    box.textContent = msg;
    box.classList.toggle('error', isError);
  }

  function syncAclBulkButtons() {
    const n = aclState.selected.size;
    $('acl-sel-read').disabled = aclBusy || n === 0;
    $('acl-sel-edit').disabled = aclBusy || n === 0;
    $('acl-sel-remove').disabled = aclBusy || n === 0;
    for (const id of ['acl-add', 'acl-disable', 'acl-restore', 'acl-remove']) {
      if ($(id)) $(id).disabled = aclBusy;
    }
    for (const b of $('acl-tbody').querySelectorAll('button')) b.disabled = aclBusy;
    const base = $('acl-count').dataset.base || '';
    if (base) $('acl-count').textContent = n > 0 ? base + ' · 已勾选 ' + n + ' 人' : base;
  }

  function renderAclTable() {
    const q = ($('acl-filter').value || '').trim().toUpperCase();
    const filtered = aclState.users.filter(u =>
      !q || u.user.includes(q) || (u.note || '').toUpperCase().includes(q) ||
      (u.admin ? '管理员' : (u.role === 'edit' ? '维护' : '查看')).includes(q));
    const base = '共 ' + aclState.users.length + ' 人（当前显示 ' + filtered.length + ' 人）';
    $('acl-count').dataset.base = base;
    $('acl-count').textContent = base;
    const tbody = $('acl-tbody');
    tbody.replaceChildren(...filtered.map(u => {
      const tr = document.createElement('tr');
      const tdChk = tr.insertCell();
      tdChk.className = 'col-chk';
      if (!u.admin) {
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = aclState.selected.has(u.user);
        cb.setAttribute('aria-label', '选择 ' + u.user);
        cb.addEventListener('change', () => {
          if (cb.checked) aclState.selected.add(u.user);
          else aclState.selected.delete(u.user);
          syncAclBulkButtons();
        });
        tdChk.append(cb);
      }
      tr.insertCell().append(el('strong', u.user));
      const roleBadge = u.admin ? el('span', '固定管理员', 'badge-pill b-A') :
        (u.role === 'edit' ? el('span', '维护（可更新）', 'badge-pill b-B') : el('span', '查看（只读）', 'badge-pill b-gray'));
      tr.insertCell().append(roleBadge);
      tr.insertCell().append(u.disabled ? el('span', '已停用', 'badge-pill b-warn') : el('span', '正常', 'badge-pill b-A'));
      tr.insertCell().textContent = u.note || '—';
      const tdOp = tr.insertCell();
      if (u.admin) {
        tdOp.append(el('span', '受保护', 'hint'));
      } else {
        const ops = el('div', null, 'acl-row-actions');
        const toggleRole = el('button', u.role === 'edit' ? '改为查看' : '设为维护', 'btn small');
        toggleRole.type = 'button';
        toggleRole.addEventListener('click', () => submitAcl('set', [u.user], {role: u.role === 'edit' ? 'read' : 'edit'}));
        const toggleDis = el('button', u.disabled ? '恢复' : '停用', 'btn small');
        toggleDis.type = 'button';
        toggleDis.addEventListener('click', () => submitAcl(u.disabled ? 'restore' : 'disable', [u.user]));
        const rm = el('button', '移出', 'btn small danger');
        rm.type = 'button';
        rm.addEventListener('click', () => {
          if (confirm('确认将 ' + u.user + ' 移出散热器型材库授权名单？')) submitAcl('remove', [u.user]);
        });
        ops.append(toggleRole, toggleDis, rm);
        tdOp.append(ops);
      }
      return tr;
    }));
    $('acl-all').checked = false;
    syncAclBulkButtons();
  }

  async function refreshAcl() {
    setAclFeedback('正在加载权限名单…');
    try {
      const data = await apiGet('access');
      aclState = {revision: data.revision, admins: data.admins || [], users: data.users || [], selected: new Set()};
      renderAclTable();
      setAclFeedback('');
    } catch (err) {
      setAclFeedback('读取权限名单失败：' + (err.message || err), true);
    }
  }

  async function submitAcl(action, users, extra = {}) {
    if (aclBusy) return;
    if (!users.length) { setAclFeedback('请先填写或勾选至少一个工号。', true); return; }
    aclBusy = true;
    syncAclBulkButtons();
    setAclFeedback('正在保存权限变更…');
    try {
      await apiPost('access', Object.assign({action, users, revision: aclState.revision}, extra));
      await refreshAcl();
      const labels = {add: '已新增/更新', set: '已更新', disable: '已停用', restore: '已恢复', remove: '已移出'};
      setAclFeedback((labels[action] || '已更新') + ' ' + users.length + ' 个工号的权限。');
    } catch (err) {
      setAclFeedback(err.message || '权限更新失败，请刷新后重试。', true);
    } finally {
      aclBusy = false;
      syncAclBulkButtons();
    }
  }

  function runBatchAcl(action) {
    const parsed = parseEmployeeList($('acl-users').value);
    if (!parsed.users.length) { setAclFeedback('请输入至少一个工号（M 后接 8 位数字）。', true); return; }
    if (parsed.invalid.length) {
      setAclFeedback('工号格式无效（须为 M + 8 位数字）：' + parsed.invalid.slice(0, 8).join(', '), true);
      return;
    }
    if (parsed.users.length > 200) { setAclFeedback('单次批量操作最多支持 200 个工号。', true); return; }
    if (action === 'remove' && !confirm('确认批量移出这 ' + parsed.users.length + ' 个工号？')) return;
    const extra = {};
    if (action === 'add') {
      extra.role = $('acl-role').value;
      const note = $('acl-note').value.trim();
      if (note) extra.note = note;
    }
    submitAcl(action, parsed.users, extra).then(() => {
      if (!$('acl-feedback').classList.contains('error')) {
        $('acl-users').value = '';
        $('acl-note').value = '';
      }
    });
  }

  // ---------- Initial Load & Hash Navigation ----------
  function showGate(title, copy, {showLogin = false, showRetry = false, showBack = false} = {}) {
    $('desk').hidden = true;
    $('actions').hidden = true;
    $('stat-chips').hidden = true;
    $('gate').hidden = false;
    $('gate-title').textContent = title;
    $('gate-copy').textContent = copy;
    $('login').hidden = !showLogin;
    $('retry').hidden = !showRetry;
    $('gate-back').hidden = !showBack;
  }

  function applyHash() {
    const h = location.hash || '';
    if ($('detail-dialog').open) $('detail-dialog').close();
    let value;
    try {
      value = decodeURIComponent(h.slice(h.indexOf('=') + 1));
    } catch {
      showToast('链接格式不正确，请重新搜索型材。');
      return;
    }
    if (h.startsWith('#tab=')) {
      if (document.getElementById('tab-' + value)) switchTab(value);
    } else if (h.startsWith('#id=')) {
      if (state.byId.has(value)) openDetail(value);
      else showToast('找不到该记录 ID，请刷新或重新搜索。');
    } else if (h.startsWith('#code=')) {
      openDetailByCode(value);
    } else if (h.startsWith('#search=')) {
      searchByText(value);
    } else if (h.startsWith('#match=')) {
      const parts = h.slice(7).split(',').map(Number);
      if (parts.length >= 4 && parts.every(Number.isFinite)) {
        $('m-L').value = parts[0];
        $('m-W').value = parts[1];
        $('m-H').value = parts[2];
        $('m-weight').value = parts[3];
        switchTab('match');
        runMatch();
      }
    }
  }

  async function loadLibrary(isReload = false) {
    if (!isReload) showGate('正在核对访问权限', '正在验证公司账号与型材库授权名单…');
    try {
      const data = await apiGet('library');
      state.me = data.me;
      state.revision = data.revision || 1;
      state.meta = data.meta || {};
      state.profiles = data.profiles || [];
      state.byId = new Map(state.profiles.map(p => [p.id, p]));
      state.rivets = data.rivets || {cylinder: [], common_notes: [], sheet_asset_ids: []};
      state.summary = data.summary || {};
      for (const id of Array.from(compareSet)) {
        if (!state.byId.has(id)) compareSet.delete(id);
      }
      $('gate').hidden = true;
      $('desk').hidden = false;
      refreshHeader();
      renderSummary();
      renderRivetAll();
      renderMatchResults();
      renderSearch();
      updateTray();
      if (!isReload) applyHash();
      else showToast('已刷新至最新数据（v' + state.revision + '）');
    } catch (err) {
      if (err.status === 401) {
        showGate('请先登录公司账号', '使用麦格米特公司账号登录后即可访问散热器型材库。', {showLogin: true, showBack: true});
      } else if (err.status === 403) {
        showGate('当前账号暂无访问权限', err.message || '仅获授权的工号可以进入散热器型材库，请联系管理员开通。', {showBack: true});
      } else {
        showGate('暂时无法加载型材库', err.message || '请稍后重试，或联系管理员。', {showRetry: true, showBack: true});
      }
    }
  }

  // ---------- Event Wiring ----------
  for (const btn of document.querySelectorAll('.hs-tabs button')) {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  }
  for (const btn of document.querySelectorAll('[data-close]')) {
    btn.addEventListener('click', () => $(btn.dataset.close).close());
  }
  for (const dlg of document.querySelectorAll('dialog.hs-dialog')) {
    dlg.addEventListener('click', e => { if (e.target === dlg) dlg.close(); });
  }

  $('retry').addEventListener('click', () => loadLibrary(false));
  $('refresh-btn').addEventListener('click', () => loadLibrary(true));
  $('match-form').addEventListener('submit', e => { e.preventDefault(); runMatch(); });
  $('m-demo').addEventListener('click', () => {
    $('m-L').value = 100; $('m-W').value = 16; $('m-H').value = 30;
    $('m-weight').value = 38; $('m-wunit').value = 'piece_g';
    runMatch();
  });

  $('search-form').addEventListener('submit', e => { e.preventDefault(); sState.page = 1; renderSearch(); });
  for (const sid of ['s-sort', 's-cls', 's-form', 's-mfr', 's-wave', 's-wavesource', 's-incdep']) {
    $(sid).addEventListener('change', () => { sState.page = 1; renderSearch(); });
  }
  $('s-reset').addEventListener('click', () => resetSearchFilters(true));
  $('s-export').addEventListener('click', () => exportProfilesCsv(computeSearch(), '散热器型材搜索汇总.csv'));

  $('rivet-q').addEventListener('input', renderRivetTable);
  $('rivet-export').addEventListener('click', () => {
    downloadCsv('圆柱状散热器铆角汇总.csv',
      ['物料编码','名称','焊接部分A','支撑部分B','焊接长度C','支撑长度D','铆接长度L'],
      rivetFiltered().map(r => [r.code, r.name, r.A, r.B, r.C, r.D, r.L]));
  });

  $('compare-clear').addEventListener('click', () => {
    compareSet.clear(); updateTray(); renderSearch();
    if (matchState.criteria) renderMatchResults();
  });
  $('compare-open').addEventListener('click', openCompareModal);

  $('u-import-btn').addEventListener('click', runImport);
  $('u-tpl-btn').addEventListener('click', () => {
    downloadCsv('型材新增导入模板.csv',
      ['型材编码','记录ID','厂家','厂家系列','优选分类','截面形态分组','截面宽W(mm)','截面高H(mm)','原图规格标注','截面积(mm²)','面积来源','理论米重(kg/m)','齿片厚度(mm)','基板厚度(mm)','厚度置信度','波浪齿','波浪齿判定来源','适用机种/关联物料编码','供应商编号','推荐/替代编码','风险提示','图纸备注','材质','表面处理','来源图面','预览文件'], []);
  });
  $('manual-form').addEventListener('submit', saveManualProfile);
  $('u-clear-btn').addEventListener('click', clearManualForm);
  $('u-export-json').addEventListener('click', () => {
    const pkg = {
      format: 'megmeet-profile-update', version: 2, exported_at: new Date().toISOString(),
      meta: state.meta, profiles: state.profiles, summary: state.summary,
    };
    downloadFile('麦格米特散热器型材库_v' + state.revision + '.json', JSON.stringify(pkg), 'application/json;charset=utf-8');
  });
  $('u-export-csv').addEventListener('click', () => exportProfilesCsv(state.profiles, '麦格米特散热器型材库_全库.csv'));

  $('open-access').addEventListener('click', () => {
    $('access-dialog').showModal();
    refreshAcl();
  });
  $('acl-filter').addEventListener('input', renderAclTable);
  $('acl-all').addEventListener('change', e => {
    aclState.selected.clear();
    if (e.target.checked) {
      const q = ($('acl-filter').value || '').trim().toUpperCase();
      for (const u of aclState.users) {
        const roleText = u.admin ? '管理员' : (u.role === 'edit' ? '维护' : '查看');
        if (!u.admin && (!q || u.user.includes(q) || (u.note || '').toUpperCase().includes(q) || roleText.includes(q))) {
          aclState.selected.add(u.user);
        }
      }
    }
    renderAclTable();
    $('acl-all').checked = e.target.checked;
  });
  $('acl-add').addEventListener('click', () => runBatchAcl('add'));
  $('acl-disable').addEventListener('click', () => runBatchAcl('disable'));
  $('acl-restore').addEventListener('click', () => runBatchAcl('restore'));
  $('acl-remove').addEventListener('click', () => runBatchAcl('remove'));
  $('acl-sel-read').addEventListener('click', () => submitAcl('set', Array.from(aclState.selected), {role: 'read'}));
  $('acl-sel-edit').addEventListener('click', () => submitAcl('set', Array.from(aclState.selected), {role: 'edit'}));
  $('acl-sel-remove').addEventListener('click', () => {
    const list = Array.from(aclState.selected);
    if (list.length && confirm('确认批量移出所选 ' + list.length + ' 个工号？')) submitAcl('remove', list);
  });

  window.addEventListener('hashchange', () => { if (state.me) applyHash(); });
  loadLibrary(false);
})();
