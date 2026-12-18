#!/usr/bin/env python3
"""Clash 纯净度检测 - Clash Party (mihomo) 本地伴侣服务

只依赖 Python 3 标准库：
- 自动发现 Clash Party 的 mihomo Unix 控制套接字（/tmp/mihomo-party-<uid>-<pid>.sock），
  也支持环境变量 CLASH_CTL=http://127.0.0.1:9090 + CLASH_SECRET=xxx
- 通过 Clash 的 mixed-port 访问 Ping0 / IPPure / ipwho.is，检测出口 IP 纯净度
- 批量检测时临时切 GLOBAL 模式逐节点检测，结束/退出/信号时恢复原模式与原节点
"""
import atexit
import glob
import html
import http.client
import json
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, 'static')
DATA_DIR = os.path.join(BASE_DIR, 'data')
RESULTS_FILE = os.path.join(DATA_DIR, 'results.json')
PORT = int(os.environ.get('PURITY_PORT', '8787'))
UID = os.getuid()
UA = ('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36')

INFO_PSEUDO_RE = re.compile(r'(剩余流量|套餐到期|到期|距离重置|流量重置|官网|expire|reset|traffic)', re.I)
GROUP_TYPES = ('Selector', 'URLTest', 'Fallback', 'LoadBalancer', 'Relay')
NON_NODE_TYPES = ('Selector', 'URLTest', 'Fallback', 'LoadBalancer', 'Relay',
                  'Direct', 'Reject', 'RejectDrop', 'Compatible', 'Pass', 'Dns')


def log(*args):
    print(f'[{datetime.now().strftime("%H:%M:%S")}]', *args, flush=True)


class CoreError(Exception):
    pass


class DetectionError(Exception):
    pass


# --------------------------------------------------------------------------- #
# mihomo 控制面
# --------------------------------------------------------------------------- #

class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, sock_path, timeout=6):
        super().__init__('localhost', timeout=timeout)
        self._sock_path = sock_path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._sock_path)
        self.sock = s


class Core:
    def __init__(self, kind, addr, secret=''):
        self.kind = kind          # 'unix' | 'tcp'
        self.addr = addr
        self.secret = secret
        self.version = ''

    @property
    def label(self):
        return f'{self.kind}:{self.addr}'

    def request(self, method, path, body=None, timeout=6):
        headers = {'Accept': 'application/json'}
        if self.secret:
            headers['Authorization'] = f'Bearer {self.secret}'
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        conn = None
        try:
            if self.kind == 'unix':
                conn = UnixHTTPConnection(self.addr, timeout=timeout)
            else:
                u = urllib.parse.urlsplit(self.addr)
                if u.scheme == 'https':
                    conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout)
                else:
                    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, raw
        except (OSError, http.client.HTTPException) as e:
            raise CoreError(f'无法连接内核控制接口 ({self.label}): {e}')
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def get_json(self, path):
        status, raw = self.request('GET', path)
        if status != 200:
            raise CoreError(f'内核接口 GET {path} 返回 HTTP {status}')
        try:
            return json.loads(raw.decode('utf-8'))
        except Exception as e:
            raise CoreError(f'内核接口返回无法解析: {e}')

    def patch_json(self, path, body):
        status, raw = self.request('PATCH', path, body)
        if status not in (200, 204):
            raise CoreError(f'内核接口 PATCH {path} 返回 HTTP {status}: {raw[:200]!r}')
        return True

    def put_json(self, path, body):
        status, raw = self.request('PUT', path, body)
        if status not in (200, 204):
            raise CoreError(f'内核接口 PUT {path} 返回 HTTP {status}: {raw[:200]!r}')
        return True


_core_lock = threading.Lock()
_core = None


def _probe(core):
    try:
        status, raw = core.request('GET', '/version', timeout=2)
        if status == 200:
            core.version = json.loads(raw.decode('utf-8')).get('version', '')
            return True
    except Exception:
        pass
    return False


def discover_core():
    global _core
    with _core_lock:
        cands = []
        env = os.environ.get('CLASH_CTL')
        if env:
            cands.append(Core('tcp', env.rstrip('/'), os.environ.get('CLASH_SECRET', '')))
        socks = glob.glob(f'/tmp/mihomo-party-{UID}-*.sock')
        socks.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for p in socks:
            cands.append(Core('unix', p))
        for c in cands:
            if _probe(c):
                _core = c
                log(f'已连接内核: {c.label} ({c.version})')
                return c
        _core = None
        raise CoreError('未找到运行中的 Clash Party / mihomo 内核（未发现可用的控制套接字）')


def get_core():
    global _core
    with _core_lock:
        cur = _core
    if cur is not None and _probe(cur):
        return cur
    return discover_core()


def snapshot(core):
    cfg = core.get_json('/configs')
    proxies = core.get_json('/proxies').get('proxies', {})
    g = proxies.get('GLOBAL') or {}
    return {
        'mode': cfg.get('mode', 'rule'),
        'global_now': g.get('now'),
        'mixed_port': int(cfg.get('mixed-port') or cfg.get('port') or 7890),
    }


def restore(core, snap):
    errors = []
    try:
        core.patch_json('/configs', {'mode': snap['mode']})
    except Exception as e:
        errors.append(f'mode: {e}')
    if snap.get('global_now'):
        try:
            core.put_json('/proxies/GLOBAL', {'name': snap['global_now']})
        except Exception as e:
            errors.append(f'GLOBAL: {e}')
    if errors:
        log('恢复原状态时出错:', '; '.join(errors))
    else:
        log(f'已恢复 mode={snap["mode"]} GLOBAL={snap["global_now"]}')
    return errors


def select_global(core, node):
    core.put_json('/proxies/GLOBAL', {'name': node})


# --------------------------------------------------------------------------- #
# 通过代理出口拉取检测数据
# --------------------------------------------------------------------------- #

def fetch_via_proxy(port, url, timeout=9, headers=None):
    p = urllib.parse.urlsplit(url)
    path = p.path or '/'
    if p.query:
        path += '?' + p.query
    hdrs = {
        'User-Agent': UA,
        'Accept': 'text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        'Cache-Control': 'no-cache',
    }
    if headers:
        hdrs.update(headers)
    conn = None
    try:
        if p.scheme == 'https':
            ctx = ssl.create_default_context()
            conn = http.client.HTTPSConnection('127.0.0.1', port, timeout=timeout, context=ctx)
            conn.set_tunnel(p.hostname, p.port or 443)
        else:
            conn = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
        conn.request('GET', path, headers=hdrs)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, body
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def fetch_via_curl(port, url, timeout=9):
    """Python ssl 被部分节点/Cloudflare 断开时的兜底，用系统 curl（HTTP/2 + 完整 TLS）。"""
    curl = shutil.which('curl')
    if not curl:
        raise RuntimeError('curl 不存在')
    cmd = [
        curl, '-sS', '--compressed', '--noproxy', '',
        '-x', f'http://127.0.0.1:{port}', '--max-time', str(timeout),
        '-A', UA, '-H', 'Accept-Language: zh-CN,zh;q=0.9,en;q=0.8',
        '-w', '\n%{http_code}', url,
    ]
    p = subprocess.run(cmd, capture_output=True, timeout=timeout + 4)
    if p.returncode != 0:
        err = p.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise RuntimeError(err[-1] if err else f'curl exit {p.returncode}')
    body, _, code = p.stdout.rpartition(b'\n')
    return int(code or 0), body


def http_get(port, url, timeout=9, prefer_curl=False):
    fns = [fetch_via_proxy, fetch_via_curl]
    if prefer_curl and shutil.which('curl'):
        fns.reverse()
    last = None
    for fn in fns:
        try:
            return fn(port, url, timeout)
        except Exception as e:
            last = e
    raise RuntimeError(str(last))


def flag_emoji(code):
    code = (code or '').strip().upper()
    if len(code) != 2 or not code.isalpha():
        return '🌐'
    return ''.join(chr(0x1F1E6 + ord(c) - 65) for c in code)


def _label_text(segment):
    m = re.search(r'<div class="content">\s*<span[^>]*class="label[^"]*"[^>]*>(.*?)</span>', segment, re.S)
    if not m:
        m = re.search(r'<div class="content">(.*?)</div>', segment, re.S)
    if not m:
        return None
    txt = re.sub(r'<[^>]+>', ' ', m.group(1))
    txt = html.unescape(re.sub(r'\s+', ' ', txt)).strip()
    return txt or None


def parse_ping0(text):
    out = {}
    m = re.search(r"window\.ip\s*=\s*'([^']+)'", text)
    if not m:
        m = re.search(r'href="[^"]*?/ping/([0-9a-fA-F:.]+)"', text)
    if m:
        out['ip'] = m.group(1).strip()

    m = re.search(
        r'class="riskitem[^"]*riskcurrent"[^>]*title="([^"]*)"[^>]*>\s*'
        r'<span class="value">\s*(\d+)\s*%\s*</span>'
        r'(?:\s*<span class="lab">\s*([^<]*?)\s*</span>)?', text)
    if m:
        out['riskRange'] = m.group(1).strip()
        out['risk'] = int(m.group(2))
        out['riskLabel'] = (m.group(3) or m.group(1)).strip()
    else:
        i = text.find('riskcurrent')
        if i >= 0:
            seg = text[i:i + 600]
            mv = re.search(r'class="value">\s*(\d+)\s*%', seg)
            ml = re.search(r'class="lab">\s*([^<]*)<', seg)
            if mv:
                out['risk'] = int(mv.group(1))
            if ml:
                out['riskLabel'] = html.unescape(ml.group(1)).strip()

    i = text.find('line line-iptype')
    if i >= 0:
        val = _label_text(text[i:i + 3000])
        if val:
            out['ipType'] = val

    i = text.find('line line-nativeip')
    if i >= 0:
        val = _label_text(text[i:i + 1200])
        if val:
            out['native'] = val

    m = re.search(r'usecount="([^"]+)"', text)
    if m:
        out['shared'] = html.unescape(m.group(1)).strip()
    else:
        i = text.find('line line-usecount')
        if i >= 0:
            m = re.search(r'<div class="usecountbar"[^>]*>(.*?)</div>', text[i:i + 2500], re.S)
            if m:
                out['shared'] = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', m.group(1))).strip()
    return out


def fetch_ping0(port):
    try:
        status, body = http_get(port, 'https://ping0.cc/', timeout=10, prefer_curl=True)
        text = body.decode('utf-8', 'replace')
        if status != 200:
            return {'error': f'HTTP {status}'}
        if '<title>Just a moment...</title>' in text or 'cf-turnstile' in text:
            return {'error': '被 Cloudflare 拦截'}
        data = parse_ping0(text)
        if not data.get('ip') and data.get('risk') is None:
            return {'error': '页面解析失败'}
        data['source'] = 'ping0'
        return data
    except Exception as e:
        return {'error': f'{type(e).__name__}: {e}'}


def fetch_ippure(port):
    try:
        status, body = http_get(port, 'https://my.123169.xyz/v1/info', timeout=9)
        if status != 200:
            return {'error': f'HTTP {status}'}
        d = json.loads(body.decode('utf-8'))
        if not d.get('ip'):
            return {'error': '返回无 IP'}
        fs = d.get('fraudScore')
        purity = round(100 - fs) if isinstance(fs, (int, float)) else None
        return {
            'source': 'ippure',
            'ip': d.get('ip'),
            'fraudScore': fs,
            'purity': purity,
            'isResidential': d.get('isResidential'),
            'isBroadcast': d.get('isBroadcast'),
            'asn': d.get('asn'),
            'org': d.get('asOrganization'),
            'country': d.get('country'),
            'countryCode': d.get('countryCode'),
            'city': d.get('city'),
            'region': d.get('region'),
        }
    except Exception as e:
        return {'error': f'{type(e).__name__}: {e}'}


def fetch_ipwho(port):
    try:
        status, body = http_get(port, 'https://ipwho.is/', timeout=8)
        if status != 200:
            return {'error': f'HTTP {status}'}
        d = json.loads(body.decode('utf-8'))
        if not d.get('success'):
            return {'error': '查询失败'}
        conn = d.get('connection') or {}
        return {
            'ip': d.get('ip'),
            'country': d.get('country'),
            'countryCode': d.get('country_code'),
            'city': d.get('city'),
            'region': d.get('region'),
            'asn': conn.get('asn'),
            'org': conn.get('org') or conn.get('isp'),
            'isp': conn.get('isp'),
        }
    except Exception as e:
        return {'error': f'{type(e).__name__}: {e}'}


def rating_of(score):
    if score is None:
        return {'key': 'unknown', 'label': '未知'}
    if score >= 80:
        return {'key': 'excellent', 'label': '极佳'}
    if score >= 60:
        return {'key': 'good', 'label': '良好'}
    if score >= 40:
        return {'key': 'fair', 'label': '一般'}
    if score >= 20:
        return {'key': 'poor', 'label': '较差'}
    return {'key': 'bad', 'label': '极差'}


def run_check(port):
    """通过当前 Clash 出口并发查询三个数据源，返回结构化结果。"""
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_ping0 = ex.submit(fetch_ping0, port)
        f_pure = ex.submit(fetch_ippure, port)
        f_who = ex.submit(fetch_ipwho, port)
        ping0 = f_ping0.result()
        pure = f_pure.result()
        who = f_who.result()

    if ping0.get('error') and pure.get('error'):
        raise DetectionError(f'检测失败：Ping0 {ping0["error"]}；IPPure {pure["error"]}')

    risks = []
    if isinstance(ping0.get('risk'), (int, float)):
        risks.append(float(ping0['risk']))
    if isinstance(pure.get('fraudScore'), (int, float)):
        risks.append(float(pure['fraudScore']))

    composite = round(100 - sum(risks) / len(risks)) if risks else None
    ip = pure.get('ip') or ping0.get('ip') or who.get('ip')

    country = pure.get('country') or who.get('country')
    country_code = pure.get('countryCode') or who.get('countryCode')
    city = pure.get('city') or who.get('city')
    org = pure.get('org') or who.get('org')
    asn = pure.get('asn') or who.get('asn')

    return {
        'ip': ip,
        'ips': {'ippure': pure.get('ip'), 'ping0': ping0.get('ip')},
        'country': country,
        'countryCode': country_code,
        'flag': flag_emoji(country_code),
        'city': city,
        'org': org,
        'asn': asn,
        'ping0': ping0,
        'ippure': pure,
        'whois': who,
        'compositePurity': composite,
        'rating': rating_of(composite),
        'elapsedMs': int((time.time() - t0) * 1000),
        'checkedAt': int(time.time() * 1000),
    }


# --------------------------------------------------------------------------- #
# 结果持久化与任务状态
# --------------------------------------------------------------------------- #

op_lock = threading.Lock()          # 同一时间只允许一个会切换节点的操作
pending_restore = None              # (core, snap) 用于异常退出时兜底恢复
pending_lock = threading.Lock()
JOB = {
    'running': False,
    'total': 0,
    'done': 0,
    'current': None,
    'group': None,
    'results': [],
    'error': None,
    'cancelled': False,
    'startedAt': None,
    'finishedAt': None,
    'restoreErrors': [],
}
JOB_LOCK = threading.Lock()
cancel_event = threading.Event()

# 联动刷新队列：Clash Party 里点“测试/刷新延迟”时由注入脚本触发，后台串行执行
REFRESH_FRESH_MS = 12000
refresh_lock = threading.Lock()
pending_refresh = {'nodes': [], 'label': None}


def now_ms():
    return int(time.time() * 1000)


def load_results():
    try:
        with open(RESULTS_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get('results'), dict):
            return data
    except Exception:
        pass
    return {'updated': None, 'results': {}}


def save_results(data):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = RESULTS_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, RESULTS_FILE)


def record_result(node, result):
    store = load_results()
    result = dict(result)
    result['node'] = node
    # 刷新失败时保留上一次成功结果，避免瞬时失败把已有徽标抹掉
    if result.get('compositePurity') is None and (result.get('ok') is False or result.get('error')):
        prev = store.get('results', {}).get(node)
        if isinstance(prev, dict) and prev.get('compositePurity') is not None:
            kept = dict(prev)
            kept['lastError'] = result.get('error') or '检测失败'
            kept['lastErrorAt'] = result.get('checkedAt') or now_ms()
            store['results'][node] = kept
            store['updated'] = now_ms()
            save_results(store)
            return
    store['results'][node] = result
    store['updated'] = now_ms()
    save_results(store)


def is_concrete_node(proxies, name):
    if not name or name in ('DIRECT', 'REJECT', 'REJECT-DROP', 'PASS', 'COMPATIBLE', 'GLOBAL'):
        return False
    if INFO_PSEUDO_RE.search(name):
        return False
    info = proxies.get(name)
    if not info:
        return False
    return info.get('type') not in NON_NODE_TYPES


def list_groups(proxies):
    out = []
    glob = proxies.get('GLOBAL') or {}
    g_all = glob.get('all') or []
    if g_all:
        names = [n for n in g_all if is_concrete_node(proxies, n)]
        out.append({'name': 'GLOBAL', 'label': '全部节点', 'count': len(names), 'current': glob.get('now')})
    for name, info in proxies.items():
        if name == 'GLOBAL' or info.get('type') not in GROUP_TYPES:
            continue
        allv = info.get('all') or []
        names = [n for n in allv if is_concrete_node(proxies, n) and (not g_all or n in g_all)]
        if names:
            out.append({'name': name, 'label': name, 'count': len(names), 'current': info.get('now'),
                        'type': info.get('type')})
    return out


def nodes_of_group(proxies, group):
    glob = proxies.get('GLOBAL') or {}
    g_all = set(glob.get('all') or [])
    if group == 'GLOBAL':
        source = glob.get('all') or []
    else:
        info = proxies.get(group)
        if not info:
            raise CoreError(f'代理组不存在: {group}')
        source = info.get('all') or []
    names = []
    seen = set()
    for n in source:
        if n in seen:
            continue
        seen.add(n)
        if is_concrete_node(proxies, n) and (not g_all or n in g_all):
            names.append(n)
    return names


def set_pending(core, snap):
    global pending_restore
    with pending_lock:
        pending_restore = (core, snap) if snap else None


def emergency_restore():
    with pending_lock:
        pending = pending_restore
    if pending:
        core, snap = pending
        restore(core, snap)


def _run_scan(core, snap, group, nodes):
    global JOB
    restore_errors = []
    results = []
    try:
        for idx, node in enumerate(nodes):
            if cancel_event.is_set():
                break
            with JOB_LOCK:
                JOB['current'] = node
                JOB['done'] = idx
            t0 = time.time()
            entry = {'node': node, 'index': idx}
            try:
                select_global(core, node)
                time.sleep(0.35)
                res = run_check(snap['mixed_port'])
                entry.update(res)
                entry['ok'] = True
            except Exception as e:
                entry.update({'ok': False, 'error': str(e), 'checkedAt': now_ms(),
                              'elapsedMs': int((time.time() - t0) * 1000)})
            results.append(entry)
            record_result(node, entry)
            with JOB_LOCK:
                JOB['done'] = idx + 1
                JOB['results'] = list(results)
    except Exception as e:
        with JOB_LOCK:
            JOB['error'] = str(e)
    finally:
        restore_errors = restore(core, snap)
        set_pending(None, None)
        try:
            op_lock.release()
        except RuntimeError:
            pass
        with JOB_LOCK:
            JOB['running'] = False
            JOB['current'] = None
            JOB['finishedAt'] = now_ms()
            JOB['restoreErrors'] = restore_errors
            JOB['cancelled'] = cancel_event.is_set()
            JOB['results'] = list(results)
            if JOB['done'] < JOB['total'] and not JOB['error'] and not JOB['cancelled']:
                JOB['done'] = len(results)
        log(f'批量检测结束: {len(results)}/{len(nodes)}，模式已恢复')


def start_scan(group):
    core = get_core()
    proxies = core.get_json('/proxies').get('proxies', {})
    nodes = nodes_of_group(proxies, group or 'GLOBAL')
    if not nodes:
        raise CoreError('该代理组没有可检测的节点')
    if not op_lock.acquire(blocking=False):
        raise CoreError('已有检测任务正在进行中，请稍候')
    try:
        snap = snapshot(core)
        cancel_event.clear()
        with JOB_LOCK:
            JOB.update({
                'running': True, 'total': len(nodes), 'done': 0, 'current': None,
                'group': group or 'GLOBAL', 'results': [], 'error': None,
                'cancelled': False, 'startedAt': now_ms(), 'finishedAt': None,
                'restoreErrors': [],
            })
        set_pending(core, snap)
        core.patch_json('/configs', {'mode': 'global'})
        log(f'开始批量检测: 组={group or "GLOBAL"} 共 {len(nodes)} 个节点（临时全局模式）')
        th = threading.Thread(target=_run_scan, args=(core, snap, group or 'GLOBAL', nodes), daemon=True)
        th.start()
    except Exception:
        set_pending(None, None)
        try:
            op_lock.release()
        except RuntimeError:
            pass
        raise
    return len(nodes)


def check_single_node(node):
    core = get_core()
    proxies = core.get_json('/proxies').get('proxies', {})
    g_all = set((proxies.get('GLOBAL') or {}).get('all') or [])
    if node not in g_all or not is_concrete_node(proxies, node):
        raise CoreError('节点不存在或不可用于切换检测')
    if not op_lock.acquire(blocking=False):
        raise CoreError('正在批量检测中，请等当前任务结束或点击取消')
    snap = None
    try:
        snap = snapshot(core)
        set_pending(core, snap)
        core.patch_json('/configs', {'mode': 'global'})
        select_global(core, node)
        time.sleep(0.35)
        res = run_check(snap['mixed_port'])
        res['node'] = node
        record_result(node, res)
        return res
    finally:
        if snap is not None:
            restore(core, snap)
        set_pending(None, None)
        try:
            op_lock.release()
        except RuntimeError:
            pass


def request_refresh(group=None, node=None, nodes=None):
    """联动刷新：把要重测的节点加入队列（不阻塞请求线程），由 refresh_worker 串行执行。"""
    core = get_core()
    proxies = core.get_json('/proxies').get('proxies', {})
    g_all = set((proxies.get('GLOBAL') or {}).get('all') or [])
    if node:
        targets = [node]
    elif group:
        targets = nodes_of_group(proxies, group)
    elif nodes:
        targets = list(nodes)
    else:
        targets = []
    targets = [n for n in targets if n in g_all and is_concrete_node(proxies, n)]
    if not targets:
        raise CoreError('没有可联动刷新的节点')
    label = ('联动刷新 · ' + group) if group else '联动刷新'
    with refresh_lock:
        queued = pending_refresh['nodes']
        added = 0
        for n in targets:
            if n not in queued:
                queued.append(n)
                added += 1
        pending_refresh['label'] = label
        total = len(queued)
    log(f'{label}: 新增 {added} 个（待检测 {total} 个）')
    return {'added': added, 'queued': total, 'label': label}


def refresh_worker():
    """后台执行联动刷新：等当前任务/切换操作结束后，按结果新鲜度去重并跑扫描。"""
    while True:
        time.sleep(0.25)
        try:
            with refresh_lock:
                if not pending_refresh['nodes']:
                    continue
            if not op_lock.acquire(blocking=False):
                continue
            try:
                with refresh_lock:
                    if not pending_refresh['nodes']:
                        op_lock.release()
                        continue
                    nodes = pending_refresh['nodes']
                    pending_refresh['nodes'] = []
                    label = pending_refresh['label'] or '联动刷新'
                    pending_refresh['label'] = None
                core = get_core()
                proxies = core.get_json('/proxies').get('proxies', {})
                g_all = set((proxies.get('GLOBAL') or {}).get('all') or [])
                store = load_results().get('results', {})
                now = now_ms()
                todo = []
                for n in nodes:
                    if n not in g_all or not is_concrete_node(proxies, n):
                        continue
                    r = store.get(n) or {}
                    # 刚测过的节点跳过，避免连点/与刚完成的扫描重复
                    if r.get('checkedAt') and now - r['checkedAt'] < REFRESH_FRESH_MS:
                        continue
                    todo.append(n)
                if not todo:
                    op_lock.release()
                    continue
                snap = snapshot(core)
                cancel_event.clear()
                with JOB_LOCK:
                    JOB.update({
                        'running': True, 'total': len(todo), 'done': 0, 'current': None,
                        'group': label, 'results': [], 'error': None, 'cancelled': False,
                        'startedAt': now_ms(), 'finishedAt': None, 'restoreErrors': [],
                    })
                set_pending(core, snap)
                core.patch_json('/configs', {'mode': 'global'})
                log(f'开始{label}: 共 {len(todo)} 个节点（临时全局模式）')
                _run_scan(core, snap, label, todo)  # 内部 finally 会恢复并释放 op_lock
            except Exception:
                set_pending(None, None)
                try:
                    op_lock.release()
                except RuntimeError:
                    pass
                raise
        except Exception as e:
            log('联动刷新异常:', repr(e))
            time.sleep(1.0)


# --------------------------------------------------------------------------- #
# HTTP 服务
# --------------------------------------------------------------------------- #

MIME = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.json': 'application/json; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.ico': 'image/x-icon',
}


class Handler(BaseHTTPRequestHandler):
    server_version = 'ClashPurity/1.0'
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        line = args[0] if args else ''
        if any(p in line for p in ('/api/status', '/api/scan/status', '/api/refresh')):
            return
        log('HTTP', fmt % args)

    def _send_json(self, obj, status=200):
        raw = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(raw)

    def _send_static(self, rel):
        rel = rel.lstrip('/')
        full = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not full.startswith(STATIC_DIR + os.sep) or not os.path.isfile(full):
            self.send_error(404)
            return
        ext = os.path.splitext(full)[1].lower()
        with open(full, 'rb') as f:
            raw = f.read()
        self.send_response(200)
        self.send_header('Content-Type', MIME.get(ext, 'application/octet-stream'))
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode('utf-8'))
        except Exception:
            return {}

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        q = urllib.parse.parse_qs(parsed.query)
        try:
            if path in ('/', '/index.html'):
                return self._send_static('index.html')
            if path.startswith('/static/'):
                return self._send_static(path[len('/static/'):])
            if path == '/api/status':
                core = get_core()
                cfg = core.get_json('/configs')
                proxies = core.get_json('/proxies').get('proxies', {})
                return self._send_json({
                    'ok': True,
                    'core': {
                        'version': core.version,
                        'mode': cfg.get('mode'),
                        'mixedPort': int(cfg.get('mixed-port') or cfg.get('port') or 7890),
                        'via': core.label,
                    },
                    'groups': list_groups(proxies),
                    'globalNow': (proxies.get('GLOBAL') or {}).get('now'),
                })
            if path == '/api/results':
                return self._send_json({'ok': True, **load_results()})
            if path == '/api/check':
                node = (q.get('node') or [''])[0].strip()
                if not node:
                    core = get_core()
                    snap = snapshot(core)
                    res = run_check(snap['mixed_port'])
                    res['node'] = None
                    res['current'] = True
                    return self._send_json({'ok': True, 'result': res})
                res = check_single_node(node)
                return self._send_json({'ok': True, 'result': res})
            if path == '/api/scan/status':
                with JOB_LOCK:
                    return self._send_json({'ok': True, 'job': dict(JOB)})
            if path == '/api/refresh':
                group = (q.get('group') or [''])[0].strip()
                node = (q.get('node') or [''])[0].strip()
                res = request_refresh(group=group or None, node=node or None)
                return self._send_json({'ok': True, **res})
            return self._send_json({'ok': False, 'error': 'Not Found'}, 404)
        except (CoreError, DetectionError) as e:
            return self._send_json({'ok': False, 'error': str(e)}, 400)
        except Exception as e:
            log('ERROR', repr(e))
            return self._send_json({'ok': False, 'error': f'服务内部错误: {e}'}, 500)

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        try:
            if path == '/api/scan':
                body = self._read_json_body()
                group = (body.get('group') or 'GLOBAL').strip()
                total = start_scan(group)
                with JOB_LOCK:
                    job = dict(JOB)
                return self._send_json({'ok': True, 'total': total, 'job': job})
            if path == '/api/scan/cancel':
                cancel_event.set()
                with refresh_lock:
                    pending_refresh['nodes'] = []
                    pending_refresh['label'] = None
                return self._send_json({'ok': True})
            if path == '/api/refresh':
                body = self._read_json_body()
                group = (body.get('group') or '').strip() if isinstance(body.get('group'), str) else None
                node = (body.get('node') or '').strip() if isinstance(body.get('node'), str) else None
                nodes = body.get('nodes') if isinstance(body.get('nodes'), list) else None
                res = request_refresh(group=group or None, node=node or None, nodes=nodes)
                return self._send_json({'ok': True, **res})
            return self._send_json({'ok': False, 'error': 'Not Found'}, 404)
        except (CoreError, DetectionError) as e:
            return self._send_json({'ok': False, 'error': str(e)}, 400)
        except Exception as e:
            log('ERROR', repr(e))
            return self._send_json({'ok': False, 'error': f'服务内部错误: {e}'}, 500)


def _on_signal(signum, _frame):
    log(f'收到信号 {signum}，恢复内核状态后退出')
    emergency_restore()
    sys.exit(0)


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    atexit.register(emergency_restore)
    try:
        core = get_core()
        log(f'Clash 纯净度检测已启动: http://127.0.0.1:{PORT}  (内核 {core.version} @ {core.label})')
    except CoreError as e:
        log(f'警告: {e} —— 服务仍会启动，打开页面后会自动重试')
    threading.Thread(target=refresh_worker, daemon=True, name='refresh-worker').start()
    httpd = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    httpd.daemon_threads = True
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        emergency_restore()
        httpd.server_close()


if __name__ == '__main__':
    main()
