/* Clash 纯净度检测 - 前端逻辑（无依赖） */
(function () {
  'use strict';

  var $ = function (s) { return document.querySelector(s); };
  var RATING_COLORS = {
    excellent: '#16a34a',
    good: '#65a30d',
    fair: '#f59e0b',
    poor: '#f97316',
    bad: '#dc2626',
    unknown: '#c7cbd9'
  };
  var MODE_LABEL = { rule: '规则', global: '全局', direct: '直连' };

  var savedResults = {};      // node -> result
  var currentResult = null;
  var pollTimer = null;
  var toastTimer = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
    });
  }

  function fmtTime(ts) {
    if (!ts) return '';
    var d = new Date(ts);
    var p = function (n) { return n < 10 ? '0' + n : '' + n; };
    return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }

  function toast(msg, isError) {
    var el = $('#toast');
    el.textContent = msg;
    el.className = 'toast' + (isError ? ' error' : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.className = 'toast hidden'; }, 3600);
  }

  function api(path, opts) {
    return fetch(path, opts || {}).then(function (r) {
      return r.json().catch(function () { return { ok: false, error: '响应解析失败' }; }).then(function (j) {
        if (!r.ok || j.ok === false) throw new Error(j.error || ('HTTP ' + r.status));
        return j;
      });
    }, function (e) {
      throw new Error('无法连接本地检测服务：' + e.message);
    });
  }

  // ------------------------------------------------------------------ 状态
  function loadStatus(silent) {
    return api('/api/status').then(function (j) {
      $('#coreDot').className = 'dot ok';
      $('#coreText').textContent = '内核 ' + j.core.version + ' · ' + (MODE_LABEL[j.core.mode] || j.core.mode) + '模式 · 混合端口 ' + j.core.mixedPort;
      var sel = $('#groupSelect');
      var prev = sel.value;
      var groups = j.groups || [];
      sel.innerHTML = groups.map(function (g) {
        return '<option value="' + esc(g.name) + '">' + esc(g.label) + ' · ' + g.count + ' 个节点</option>';
      }).join('');
      if (groups.some(function (g) { return g.name === prev; })) sel.value = prev;
      sel.disabled = !groups.length;
      $('#btnScan').disabled = !groups.length;
      return j;
    }).catch(function (e) {
      $('#coreDot').className = 'dot err';
      $('#coreText').textContent = '未连接内核：' + e.message;
      $('#groupSelect').disabled = true;
      $('#btnScan').disabled = true;
      if (!silent) toast(e.message, true);
      throw e;
    });
  }

  // ------------------------------------------------------------------ 当前出口
  function riskClass(v) {
    if (v == null) return '';
    if (v < 25) return 'good';
    if (v < 50) return 'warn';
    return 'bad';
  }

  function purityClass(v) {
    if (v == null) return '';
    if (v >= 70) return 'good';
    if (v >= 40) return 'warn';
    return 'bad';
  }

  function typeClass(t) {
    if (!t) return '';
    if (/家庭|住宅|家宽/.test(t)) return 'good';
    if (/机房|IDC|数据中心/i.test(t)) return 'warn';
    return '';
  }

  function nativeClass(t) {
    if (!t) return '';
    if (/原生/.test(t)) return 'good';
    if (/广播/.test(t)) return 'warn';
    return '';
  }

  function sharedClass(s) {
    if (!s) return '';
    if (/极度风险|高危|极高/.test(s)) return 'bad';
    if (/风险/.test(s)) return 'warn';
    if (/极好|一般/.test(s)) return 'good';
    return '';
  }

  function kv(label, value, cls) {
    if (value == null || value === '') return '';
    return '<div class="kv"><span class="k">' + esc(label) + '</span><span class="v ' + (cls || '') + '">' + esc(value) + '</span></div>';
  }

  function splitShared(s) {
    s = String(s || '').trim();
    var m = s.match(/^(.*?)\s*(\(.*\))\s*$/);
    return m ? { main: m[1].trim(), sub: m[2].trim() } : { main: s, sub: '' };
  }

  function renderCurrent(res) {
    var score = res.compositePurity;
    var rating = res.rating || { key: 'unknown', label: '未知' };
    var color = RATING_COLORS[rating.key] || RATING_COLORS.unknown;
    var p0 = res.ping0 || {};
    var pu = res.ippure || {};
    var geo = [res.country, res.city].filter(Boolean).join(' · ');
    var org = [res.org, res.asn ? ('AS' + res.asn) : ''].filter(Boolean).join(' · ');
    var v4 = (res.ips && res.ips.ippure) || '';
    var v6 = (res.ips && res.ips.ping0) || '';
    var dual = v4 && v6 && v4 !== v6;

    var ping0Html;
    if (p0.risk == null && p0.error) {
      ping0Html = '<div class="source-error">Ping0 不可用：' + esc(p0.error) + '</div>';
    } else {
      ping0Html =
        kv('风险值', (p0.risk != null ? p0.risk + '%' : '—') + (p0.riskLabel ? ' · ' + p0.riskLabel : ''), riskClass(p0.risk)) +
        kv('IP 类型', p0.ipType || '—', typeClass(p0.ipType)) +
        kv('原生 / 广播', p0.native || '—', nativeClass(p0.native)) +
        kv('共享人数', p0.shared || '—', sharedClass(p0.shared)) +
        (p0.error ? '<div class="source-error">Ping0 异常：' + esc(p0.error) + '</div>' : '');
    }

    var pureHtml;
    if (pu.purity == null && pu.fraudScore == null && pu.error) {
      pureHtml = '<div class="source-error">IPPure 不可用：' + esc(pu.error) + '</div>';
    } else {
      var attr = pu.isResidential == null ? null : (pu.isResidential ? '住宅 IP' : '机房 / IDC IP');
      var src = pu.isBroadcast == null ? null : (pu.isBroadcast ? '广播 IP' : '原生 IP');
      pureHtml =
        kv('纯净度', pu.purity != null ? pu.purity + '%' : '—', purityClass(pu.purity)) +
        kv('欺诈分', pu.fraudScore != null ? String(pu.fraudScore) : '—', riskClass(pu.fraudScore)) +
        kv('IP 属性', attr || '—', pu.isResidential === true ? 'good' : (pu.isResidential === false ? 'warn' : '')) +
        kv('来源属性', src || '—', pu.isBroadcast === true ? 'warn' : (pu.isBroadcast === false ? 'good' : '')) +
        (pu.error ? '<div class="source-error">IPPure 异常：' + esc(pu.error) + '</div>' : '');
    }

    $('#currentBody').innerHTML =
      '<div class="current-grid">' +
        '<div class="gauge-panel">' +
          '<div class="gauge" style="--score:' + (score == null ? 0 : score) + ';--ring:' + color + '">' +
            '<div class="gauge-inner">' +
              '<div class="gauge-num" style="color:' + color + '">' + (score == null ? '—' : score) + '</div>' +
              '<div class="gauge-unit">综合纯净度 / 100</div>' +
            '</div>' +
          '</div>' +
          '<div class="rating ' + esc(rating.key) + '">' + esc(rating.label) + '</div>' +
          '<div class="gauge-caption">100 − 各来源风险均值</div>' +
        '</div>' +
        '<div class="detail-panel">' +
          '<div class="ip-block">' +
            '<span class="flag">' + esc(res.flag || '🌐') + '</span>' +
            '<div class="ip-main">' +
              '<div class="ip-value">' + esc(res.ip || '未知 IP') + '</div>' +
              '<div class="ip-sub">' + esc(geo || '位置未知') + (org ? ' · ' + esc(org) : '') + '</div>' +
              (dual ? '<div class="dual-note">IPv4 ' + esc(v4) + ' 与 IPv6 ' + esc(v6) + ' 出口不同，两项检测可能来自不同协议族</div>' : '') +
            '</div>' +
            '<span class="elapsed">' + res.elapsedMs + ' ms</span>' +
          '</div>' +
          '<div class="source-grid">' +
            '<div class="source-card"><div class="source-title"><span>Ping0</span><small>ping0.cc</small></div>' + ping0Html + '</div>' +
            '<div class="source-card"><div class="source-title"><span>IPPure</span><small>my.123169.xyz</small></div>' + pureHtml + '</div>' +
          '</div>' +
        '</div>' +
      '</div>';
  }

  function checkCurrent() {
    var btn = $('#btnCheckCurrent');
    btn.disabled = true;
    $('#currentBody').innerHTML = '<div class="empty">正在通过 Clash 出口查询 Ping0 / IPPure / ipwho.is…</div>';
    return api('/api/check').then(function (j) {
      currentResult = j.result;
      renderCurrent(j.result);
    }).catch(function (e) {
      $('#currentBody').innerHTML = '<div class="empty" style="color:var(--bad)">检测失败：' + esc(e.message) + '</div>';
      toast(e.message, true);
    }).then(function () {
      btn.disabled = false;
    });
  }

  // ------------------------------------------------------------------ 结果列表
  function renderResults(entries) {
    var sortByScore = $('#sortByScore').checked;
    var list = entries.slice();
    if (sortByScore) {
      list.sort(function (a, b) {
        var sa = a.compositePurity == null ? -1 : a.compositePurity;
        var sb = b.compositePurity == null ? -1 : b.compositePurity;
        if (sb !== sa) return sb - sa;
        return String(a.node || '').localeCompare(String(b.node || ''), 'zh-CN');
      });
    } else {
      list.sort(function (a, b) { return (b.checkedAt || 0) - (a.checkedAt || 0); });
    }

    var box = $('#resultList');
    if (!list.length) {
      box.innerHTML = '<div class="empty">暂无检测结果，点击「检测全部节点」或重新检测当前出口。</div>';
      return;
    }

    box.innerHTML = list.map(function (r) {
      var node = r.node || '';
      var retest = '<button class="retest-btn" data-node="' + esc(node) + '" title="重新检测此节点" aria-label="重新检测此节点">' +
        '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/></svg></button>';

      if (r.ok === false || (r.compositePurity == null && r.error)) {
        return '<div class="rrow">' +
          '<div class="cell"><div class="node-name" title="' + esc(node) + '">' + esc(node) + '</div></div>' +
          '<div class="row-error" style="grid-column:2 / -2">检测失败：' + esc(r.error || '未知错误') + '</div>' +
          '<div class="cell" style="justify-self:end">' + retest + '</div>' +
        '</div>';
      }

      var p0 = r.ping0 || {};
      var pu = r.ippure || {};
      var rating = r.rating || { key: 'unknown', label: '未知' };
      var score = r.compositePurity;
      var sh = splitShared(p0.shared);
      var geoText = [r.country, r.city].filter(Boolean).join(' · ');
      var orgText = r.org || '';
      var v6 = (r.ips && r.ips.ping0) || '';
      var v4 = (r.ips && r.ips.ippure) || '';
      var ipWeak = [geoText, orgText].filter(Boolean).join(' · ');
      var dual = v4 && v6 && v4 !== v6;

      return '<div class="rrow">' +
        '<div class="cell">' +
          '<div class="node-name" title="' + esc(node) + '">' + esc(node) + '</div>' +
          '<div class="node-sub">' + esc(fmtTime(r.checkedAt)) + (r.elapsedMs ? ' · ' + r.elapsedMs + ' ms' : '') + '</div>' +
        '</div>' +
        '<div class="cell">' +
          '<div class="ip-strong">' + esc(r.ip || '—') + '</div>' +
          '<div class="ip-weak" title="' + esc(ipWeak) + '">' + esc(ipWeak || '—') + '</div>' +
          (dual ? '<div class="ip-weak" title="IPv6 ' + esc(v6) + '">IPv6 ' + esc(v6) + '</div>' : '') +
        '</div>' +
        '<div class="cell">' +
          '<div class="score-cell">' +
            '<span class="score-pill ' + esc(rating.key) + '">' + (score == null ? '—' : score) + '</span>' +
            '<span class="score-label">' + esc(rating.label) + '</span>' +
          '</div>' +
        '</div>' +
        '<div class="cell">' + (p0.ipType ? '<span class="tag ' + typeClass(p0.ipType) + '">' + esc(p0.ipType) + '</span>' : '<span class="tag">—</span>') + '</div>' +
        '<div class="cell">' + (p0.native ? '<span class="tag ' + nativeClass(p0.native) + '">' + esc(p0.native) + '</span>' : '<span class="tag">—</span>') + '</div>' +
        '<div class="cell">' +
          (sh.main ? '<div class="value-main v ' + sharedClass(p0.shared) + '">' + esc(sh.main) + '</div>' : '<div class="value-main">—</div>') +
          (sh.sub ? '<div class="value-sub">' + esc(sh.sub) + '</div>' : '') +
        '</div>' +
        '<div class="cell">' +
          '<div class="value-main">' + (p0.risk != null ? p0.risk + '%' : '—') + '</div>' +
          '<div class="value-sub">' + esc(p0.riskLabel || '') + '</div>' +
        '</div>' +
        '<div class="cell">' +
          '<div class="value-main">' + (pu.purity != null ? pu.purity + '%' : '—') + '</div>' +
          '<div class="value-sub">' + (pu.fraudScore != null ? '欺诈分 ' + pu.fraudScore : '') + '</div>' +
        '</div>' +
        '<div class="cell" style="justify-self:end">' + retest + '</div>' +
      '</div>';
    }).join('');
  }

  function loadResults() {
    return api('/api/results').then(function (j) {
      savedResults = j.results || {};
      renderResults(Object.values(savedResults));
      $('#updatedText').textContent = j.updated ? '上次更新：' + fmtTime(j.updated) : '';
    }).catch(function () { /* 忽略首次加载失败 */ });
  }

  // ------------------------------------------------------------------ 批量检测
  function showProgress(job) {
    $('#progressWrap').classList.remove('hidden');
    $('#btnScan').disabled = true;
    $('#btnCancel').classList.remove('hidden');
    $('#btnCancel').disabled = false;
    var pct = job.total ? Math.round(job.done / job.total * 100) : 0;
    $('#progressPct').textContent = pct + '%';
    $('#progressBar').style.width = pct + '%';
    var text = '正在检测 ' + job.done + ' / ' + job.total;
    if (job.current) text += ' · 当前：' + job.current;
    $('#progressText').textContent = text;
  }

  function hideProgress() {
    $('#progressWrap').classList.add('hidden');
    $('#btnCancel').classList.add('hidden');
    $('#btnScan').disabled = !$('#groupSelect').value;
  }

  function mergeEntries(entries) {
    (entries || []).forEach(function (r) {
      if (r && r.node) savedResults[r.node] = r;
    });
    renderResults(Object.values(savedResults));
  }

  function pollScan() {
    clearTimeout(pollTimer);
    api('/api/scan/status').then(function (j) {
      var job = j.job;
      if (job.running) {
        showProgress(job);
        mergeEntries(job.results);
        pollTimer = setTimeout(pollScan, 650);
        return;
      }
      hideProgress();
      if (job.finishedAt) {
        mergeEntries(job.results);
        if (job.error) {
          toast('批量检测出错：' + job.error, true);
        } else if (job.cancelled) {
          toast('已取消检测，原模式与原节点已恢复');
        } else {
          var msg = '检测完成：' + job.done + ' / ' + job.total;
          if (job.restoreErrors && job.restoreErrors.length) msg += '（恢复模式时出错，请检查 Clash Party）';
          toast(msg, !!(job.restoreErrors && job.restoreErrors.length));
        }
        loadResults();
        loadStatus(true).catch(function () {});
      }
    }).catch(function (e) {
      hideProgress();
      toast(e.message, true);
    });
  }

  function startScan() {
    var group = $('#groupSelect').value;
    if (!group) return;
    $('#btnScan').disabled = true;
    api('/api/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ group: group })
    }).then(function (j) {
      toast('开始检测 ' + j.total + ' 个节点');
      showProgress(j.job);
      pollTimer = setTimeout(pollScan, 500);
    }).catch(function (e) {
      $('#btnScan').disabled = false;
      toast(e.message, true);
    });
  }

  function cancelScan() {
    $('#btnCancel').disabled = true;
    api('/api/scan/cancel', { method: 'POST' }).then(function () {
      toast('已请求取消，当前节点检测结束后自动恢复');
    }).catch(function (e) {
      $('#btnCancel').disabled = false;
      toast(e.message, true);
    });
  }

  function retestNode(btn) {
    var node = btn.getAttribute('data-node');
    if (!node) return;
    btn.disabled = true;
    api('/api/check?node=' + encodeURIComponent(node)).then(function (j) {
      var r = j.result;
      savedResults[node] = r;
      renderResults(Object.values(savedResults));
      toast('已重测：' + node + ' · 纯净度 ' + (r.compositePurity == null ? '—' : r.compositePurity));
    }).catch(function (e) {
      btn.disabled = false;
      toast(e.message, true);
    });
  }

  // ------------------------------------------------------------------ 绑定
  function init() {
    $('#btnCheckCurrent').addEventListener('click', checkCurrent);
    $('#btnRefreshStatus').addEventListener('click', function () { loadStatus(false).catch(function () {}); });
    $('#btnScan').addEventListener('click', startScan);
    $('#btnCancel').addEventListener('click', cancelScan);
    $('#sortByScore').addEventListener('change', function () { renderResults(Object.values(savedResults)); });
    $('#resultList').addEventListener('click', function (ev) {
      var btn = ev.target.closest('.retest-btn');
      if (btn) retestNode(btn);
    });

    loadStatus(true).catch(function () {});
    loadResults();
    api('/api/scan/status').then(function (j) {
      if (j.job.running) {
        showProgress(j.job);
        pollTimer = setTimeout(pollScan, 500);
      } else {
        checkCurrent();
      }
    }).catch(function () { checkCurrent(); });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
