/* Clash 纯净度：注入到 Clash Party 渲染进程，在节点卡片延迟数字旁显示纯净度徽标。
 * 由 purity_bridge.py 通过 CDP 注入；也可被测试页直接引入。
 * 数据来自本地服务 /api/results，经桥推送到 window.__clashPurity.apply(results, updated)。
 */
(function () {
  if (window.__clashPurity && window.__clashPurity.ready) return;

  var STYLE_ID = 'cp-purity-style';
  var API_BASE = (window.__clashPurityApiBase || 'http://127.0.0.1:8787').replace(/\/+$/, '');
  var state = { data: {}, updated: 0 };
  var lastFire = {};
  var TEST_TITLES = { '测试': 1, '測試': 1, 'Test': 1 };

  function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    var css = [
      '.cp-purity-badge{display:inline-flex;align-items:center;justify-content:center;',
      'line-height:1.35;padding:0 4px;margin-right:4px;border-radius:5px;',
      'font-size:10px;font-weight:700;letter-spacing:.2px;white-space:nowrap;',
      'color:#fff;font-family:inherit;vertical-align:middle;flex:0 0 auto;}'
    ];
    var colors = {
      excellent: '#16a34a',
      good: '#65a30d',
      fair: '#ca8a04',
      poor: '#ea580c',
      bad: '#dc2626'
    };
    Object.keys(colors).forEach(function (k) {
      css.push('.cp-purity-badge.cp-' + k + '{background:' + colors[k] + ';}');
    });
    var s = document.createElement('style');
    s.id = STYLE_ID;
    s.textContent = css.join('\n');
    (document.head || document.documentElement).appendChild(s);
  }

  function ratingClass(score) {
    if (score == null) return 'cp-fair';
    if (score >= 80) return 'cp-excellent';
    if (score >= 60) return 'cp-good';
    if (score >= 40) return 'cp-fair';
    if (score >= 20) return 'cp-poor';
    return 'cp-bad';
  }

  function ratingLabel(score) {
    if (score == null) return '';
    if (score >= 80) return '极佳';
    if (score >= 60) return '良好';
    if (score >= 40) return '一般';
    if (score >= 20) return '较差';
    return '极差';
  }

  function tipOf(r) {
    var parts = [];
    var s = r.compositePurity;
    parts.push('综合纯净度 ' + (s == null ? '未知' : s + '/100（' + ratingLabel(s) + '）'));
    var p0 = r.ping0 || {};
    var pu = r.ippure || {};
    if (p0.risk != null) parts.push('Ping0 风险 ' + p0.risk + '%' + (p0.riskLabel ? '（' + p0.riskLabel + '）' : ''));
    if (p0.ipType) parts.push(p0.ipType);
    if (p0.native) parts.push(p0.native);
    if (p0.shared) parts.push('共享 ' + p0.shared);
    if (pu.purity != null) parts.push('IPPure 纯净度 ' + pu.purity + '%');
    if (pu.fraudScore != null) parts.push('欺诈分 ' + pu.fraudScore);
    if (r.ip) parts.push('IP ' + r.ip);
    return parts.join(' · ');
  }

  // 从节点名元素向上找它所属的卡片根元素（含延迟按钮、且只包含一个节点名）。
  function findCard(flag) {
    var p = flag.parentElement;
    for (var depth = 0; p && p !== document.body && p !== document.documentElement && depth < 8; depth++) {
      if (p.querySelector && p.querySelector('button')) {
        var flags = p.querySelectorAll('.flag-emoji');
        if (flags.length === 1) return p;
        // 包住了多张卡片，说明已经爬到列表容器，停止
        return null;
      }
      p = p.parentElement;
    }
    return null;
  }

  // 卡片里最后一个 button 是延迟/测速按钮（另一个可能是取消固定的图钉）。
  function findDelayButton(card) {
    var btns = card.querySelectorAll('button');
    if (!btns.length) return null;
    for (var i = btns.length - 1; i >= 0; i--) {
      var b = btns[i];
      var cls = b.className || '';
      if (cls.indexOf('w-min') !== -1 || b.querySelector('div.flex.items-center.justify-end')) return b;
    }
    return btns[btns.length - 1];
  }

  function removeBadge(badge) {
    if (badge && badge.parentNode) badge.parentNode.removeChild(badge);
  }

  function run() {
    try { ensureStyle(); } catch (e) {}
    var data = state.data || {};
    var flags = document.querySelectorAll('.flag-emoji');
    for (var i = 0; i < flags.length; i++) {
      var flag = flags[i];
      if (!(flag.getAttribute && flag.getAttribute('title') !== null)) continue;
      var name = (flag.getAttribute('title') || flag.textContent || '').trim();
      if (!name) continue;
      var card = findCard(flag);
      var existing = card ? card.querySelector('.cp-purity-badge') : null;
      if (!card) { continue; }
      var r = data[name];
      if (!r || r.compositePurity == null) {
        removeBadge(existing);
        continue;
      }
      var btn = findDelayButton(card);
      if (!btn) { removeBadge(existing); continue; }
      var host = btn.querySelector('div.flex.items-center.justify-end') || btn.querySelector('div') || btn;
      var badge = existing;
      if (!badge || badge.parentNode !== host) {
        removeBadge(existing);
        badge = document.createElement('span');
        badge.setAttribute('data-cp-node', name);
        host.insertBefore(badge, host.firstChild);
      }
      var label = '纯' + r.compositePurity;
      if (badge.textContent !== label) badge.textContent = label;
      var cls = 'cp-purity-badge ' + ratingClass(r.compositePurity);
      if (badge.className !== cls) badge.className = cls;
      var tip = tipOf(r);
      if (badge.getAttribute('title') !== tip) badge.setAttribute('title', tip);
    }
  }

  var scheduled = false;
  var applying = false;
  var dirty = false;

  function schedule() {
    if (applying) { dirty = true; return; }
    if (scheduled) return;
    scheduled = true;
    window.requestAnimationFrame(function () {
      scheduled = false;
      if (applying) { dirty = true; return; }
      applying = true;
      try { run(); } finally {
        window.setTimeout(function () {
          applying = false;
          if (dirty) { dirty = false; schedule(); }
        }, 60);
      }
    });
  }

  var mo = null;
  function startObserver() {
    if (mo || !document.body) return;
    mo = new MutationObserver(function () { schedule(); });
    mo.observe(document.body, { childList: true, subtree: true, characterData: true });
  }

  function apply(results, updated) {
    state.data = results || {};
    state.updated = updated || 0;
    try { ensureStyle(); } catch (e) {}
    startObserver();
    applying = true;
    try { run(); } finally {
      window.setTimeout(function () {
        applying = false;
        if (dirty) { dirty = false; schedule(); }
      }, 60);
    }
  }

  // ------------------------------------------------------------------ //
  // 联动刷新：用户在 Clash Party 里点“测试/刷新延迟”时，同步让本地服务重测纯度
  // ------------------------------------------------------------------ //

  function fireRefresh(params, key) {
    var now = new Date().getTime();
    if (lastFire[key] && now - lastFire[key] < 1200) return; // 防连点
    lastFire[key] = now;
    var pairs = [];
    for (var k in params) {
      if (Object.prototype.hasOwnProperty.call(params, k) && params[k]) {
        pairs.push(k + '=' + encodeURIComponent(params[k]));
      }
    }
    pairs.push('_=' + now);
    try {
      // 用 Image 发 GET：不受页面 CSP connect-src 限制（img-src * 允许）
      var img = new Image();
      img.src = API_BASE + '/api/refresh?' + pairs.join('&');
    } catch (e) {}
  }

  // 从分组标题栏的“测试”按钮向上找到分组名（标题栏第一个 flag-emoji）
  function groupNameOfButton(btn) {
    var p = btn.parentElement;
    for (var depth = 0; p && p !== document.body && depth < 8; depth++) {
      var flags = p.querySelectorAll ? p.querySelectorAll('.flag-emoji') : [];
      if (flags.length) {
        var name = (flags[0].getAttribute('title') || flags[0].textContent || '').trim();
        if (name) return name;
      }
      p = p.parentElement;
    }
    return '';
  }

  // 从节点卡片里的延迟按钮向上找到它所属的节点（只含一个 flag 的卡片）
  function nodeInfoOfButton(btn) {
    var p = btn.parentElement;
    for (var depth = 0; p && p !== document.body && depth < 8; depth++) {
      var flags = p.querySelectorAll ? p.querySelectorAll('.flag-emoji') : [];
      if (flags.length === 1) {
        var title = flags[0].getAttribute('title');
        if (title == null) return null;
        return { card: p, name: (title || flags[0].textContent || '').trim() };
      }
      if (flags.length > 1) return null;
      p = p.parentElement;
    }
    return null;
  }

  function onDocumentClick(ev) {
    try {
      var t = ev.target;
      var btn = t && t.closest ? t.closest('button') : null;
      if (!btn) return;
      var title = (btn.getAttribute('title') || '').trim();
      if (TEST_TITLES[title]) {
        var group = groupNameOfButton(btn);
        if (group) fireRefresh({ group: group }, 'g:' + group);
        return;
      }
      // 节点卡片右下角的延迟/测速按钮
      if (btn.querySelector('div.flex.items-center.justify-end')) {
        var info = nodeInfoOfButton(btn);
        if (info && info.name) fireRefresh({ node: info.name }, 'n:' + info.name);
      }
    } catch (e) {}
  }

  function startClickHook() {
    if (window.__clashPurityClickHook) return;
    window.__clashPurityClickHook = true;
    document.addEventListener('click', onDocumentClick, true);
  }

  window.__clashPurity = {
    ready: true,
    apply: apply,
    refresh: function () { schedule(); },
    state: state
  };

  startClickHook();

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { startObserver(); schedule(); });
  } else {
    startObserver();
    schedule();
  }
})();
