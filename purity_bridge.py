#!/usr/bin/env python3
"""Clash Party 节点卡片纯净度注入桥。

前提：Clash Party 以 `--remote-debugging-port=9222` 启动（由 launch-clash-party.sh 负责）。
本桥轮询本机调试端口上的页面目标，通过 CDP 把 static/inject.js 注入渲染进程，
并把本地服务 /api/results 的精简结果推给页面，在节点卡片的延迟数字旁显示纯净度徽标。

只依赖 Python 标准库（内含最小 WebSocket 客户端），单实例由文件锁保证。
"""
import base64
import fcntl
import json
import os
import socket
import struct
import sys
import time
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
DEBUG_HOST = os.environ.get('CLASH_DEBUG_HOST', '127.0.0.1')
DEBUG_PORT = int(os.environ.get('CLASH_DEBUG_PORT', '9222'))
PURITY_URL = os.environ.get('PURITY_URL', 'http://127.0.0.1:8787').rstrip('/')
LOCK_PATH = '/tmp/clash-purity-bridge.lock'

# 不走系统代理（环境里可能有 http_proxy 指向 7890）
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def log(msg):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), msg, flush=True)


def http_json(url, timeout=2.0):
    with _OPENER.open(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8', 'replace'))


class WebSocket:
    """只够用的 WebSocket 客户端：文本帧、ping/pong、分片接收。"""

    def __init__(self, host, port, path, timeout=10.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b''
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        req = (
            'GET ' + path + ' HTTP/1.1\r\n'
            'Host: ' + host + ':' + str(port) + '\r\n'
            'Upgrade: websocket\r\n'
            'Connection: Upgrade\r\n'
            'Sec-WebSocket-Key: ' + key + '\r\n'
            'Sec-WebSocket-Version: 13\r\n\r\n'
        )
        self.sock.sendall(req.encode('ascii'))
        while b'\r\n\r\n' not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError('WebSocket 握手被关闭')
            self.buf += chunk
        head, self.buf = self.buf.split(b'\r\n\r\n', 1)
        status = head.split(b'\r\n', 1)[0]
        if b' 101 ' not in status:
            raise ConnectionError('WebSocket 握手失败: ' + status.decode('latin1', 'replace')[:120])

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buf)))
            if not chunk:
                raise ConnectionError('WebSocket 连接已关闭')
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode, payload):
        mask = os.urandom(4)
        n = len(payload)
        header = bytearray([0x80 | opcode])
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack('>H', n)
        else:
            header.append(0x80 | 127)
            header += struct.pack('>Q', n)
        header += mask
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send_text(self, text):
        self._send_frame(0x1, text.encode('utf-8'))

    def recv_text(self):
        fragments = []
        while True:
            h = self._recv_exact(2)
            fin = bool(h[0] & 0x80)
            opcode = h[0] & 0x0F
            masked = bool(h[1] & 0x80)
            ln = h[1] & 0x7F
            if ln == 126:
                ln = struct.unpack('>H', self._recv_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack('>Q', self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else None
            data = self._recv_exact(ln)
            if mask:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if opcode == 0x9:  # ping
                self._send_frame(0xA, data)
                continue
            if opcode == 0x8:  # close
                raise ConnectionError('WebSocket 收到 close')
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x0:
                fragments.append(data)
                if fin:
                    return b''.join(fragments).decode('utf-8', 'replace')
                continue
            if opcode in (0x1, 0x2):
                if fin:
                    return data.decode('utf-8', 'replace')
                fragments = [data]


class CDP:
    def __init__(self, ws_url):
        u = urllib.parse.urlsplit(ws_url)
        path = (u.path or '/') + (('?' + u.query) if u.query else '')
        self.ws = WebSocket(u.hostname or DEBUG_HOST, u.port or DEBUG_PORT, path)
        self.seq = 0

    def close(self):
        self.ws.close()

    def call(self, method, params=None, timeout=10.0):
        self.seq += 1
        mid = self.seq
        self.ws.send_text(json.dumps({'id': mid, 'method': method, 'params': params or {}}, ensure_ascii=False))
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise TimeoutError('CDP 超时: ' + method)
            self.ws.sock.settimeout(left)
            try:
                raw = self.ws.recv_text()
            except socket.timeout:
                raise TimeoutError('CDP 超时: ' + method)
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if msg.get('id') != mid:
                continue
            if 'error' in msg:
                raise RuntimeError('CDP 错误: ' + json.dumps(msg['error'], ensure_ascii=False)[:200])
            return msg.get('result') or {}


def find_target():
    try:
        targets = http_json('http://%s:%d/json/list' % (DEBUG_HOST, DEBUG_PORT), timeout=1.5)
    except Exception:
        return None
    if not isinstance(targets, list):
        return None
    for t in targets:
        if not isinstance(t, dict) or t.get('type') != 'page' or not t.get('webSocketDebuggerUrl'):
            continue
        url = (t.get('url') or '').lower()
        title = t.get('title') or ''
        if 'index.html' in url or 'clash party' in title.lower() or 'clash-party' in url:
            return t
    return None


def slim_results(obj):
    """只保留前端徽标和 tooltip 需要的字段，减小每次推送体积。"""
    out = {}
    for name, r in (obj or {}).items():
        if not isinstance(r, dict):
            continue
        p0 = r.get('ping0') if isinstance(r.get('ping0'), dict) else {}
        pu = r.get('ippure') if isinstance(r.get('ippure'), dict) else {}
        out[str(name)] = {
            'compositePurity': r.get('compositePurity'),
            'ip': r.get('ip'),
            'ping0': {k: p0[k] for k in ('risk', 'riskLabel', 'ipType', 'native', 'shared') if p0.get(k) is not None},
            'ippure': {k: pu[k] for k in ('purity', 'fraudScore', 'isResidential', 'isBroadcast') if pu.get(k) is not None},
        }
    return out


def main():
    inject_path = os.path.join(BASE, 'static', 'inject.js')
    if not os.path.exists(inject_path):
        log('缺少 ' + inject_path)
        return 1
    with open(inject_path, encoding='utf-8') as f:
        inject_src = f.read()

    lock = open(LOCK_PATH, 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # 已有实例在跑
    lock.write(str(os.getpid()))
    lock.flush()

    log('bridge 启动 (debug=%s:%d, api=%s)' % (DEBUG_HOST, DEBUG_PORT, PURITY_URL))
    cdp = None
    target_id = None
    last_payload = None
    last_push = 0.0

    while True:
        try:
            t = find_target()
            if t is None:
                if cdp is not None:
                    log('调试目标消失，等待 Clash Party 带 --remote-debugging-port 启动…')
                cdp = None
                target_id = None
                last_payload = None
                time.sleep(1.5)
                continue

            def inject_now():
                cdp.call('Runtime.evaluate', {
                    'expression': 'window.__clashPurityApiBase=' + json.dumps(PURITY_URL),
                    'returnByValue': True,
                })
                return cdp.call('Runtime.evaluate', {'expression': inject_src, 'returnByValue': True})

            tid = str(t.get('id') or t.get('webSocketDebuggerUrl'))
            if cdp is None or tid != target_id:
                if cdp is not None:
                    cdp.close()
                cdp = CDP(t['webSocketDebuggerUrl'])
                target_id = tid
                last_payload = None
                log('已连接页面: ' + ((t.get('url') or t.get('title') or tid)[:150]))
                res = inject_now()
                if res.get('exceptionDetails'):
                    raise RuntimeError('注入脚本异常: ' + json.dumps(res['exceptionDetails'], ensure_ascii=False)[:300])
                log('inject.js 注入成功')

            # 页面刷新/重载会清掉注入的函数，发现后自动补注
            ready = cdp.call('Runtime.evaluate', {
                'expression': '!!(window.__clashPurity && window.__clashPurity.ready)',
                'returnByValue': True
            })
            if not (ready.get('result') or {}).get('value'):
                inject_now()
                last_payload = None
                log('页面已刷新，重新注入')

            data = http_json(PURITY_URL + '/api/results', timeout=2.0)
            payload = json.dumps(slim_results(data.get('results')), ensure_ascii=False, separators=(',', ':'))
            updated = data.get('updated') or 0
            now = time.time()
            if payload != last_payload or (now - last_push) >= 20:
                expr = ('window.__clashPurity && window.__clashPurity.apply('
                        + payload + ',' + json.dumps(updated) + ')')
                res = cdp.call('Runtime.evaluate', {'expression': expr, 'returnByValue': True}, timeout=8.0)
                if res.get('exceptionDetails'):
                    raise RuntimeError('推送数据异常: ' + json.dumps(res['exceptionDetails'], ensure_ascii=False)[:300])
                if last_payload is None:
                    log('已推送 ' + str(len(json.loads(payload))) + ' 个节点的纯净度数据')
                last_payload = payload
                last_push = now
            time.sleep(2.0)
        except Exception as e:
            log('重连: ' + repr(e)[:300])
            if cdp is not None:
                cdp.close()
            cdp = None
            target_id = None
            last_payload = None
            time.sleep(1.5)


if __name__ == '__main__':
    try:
        sys.exit(main() or 0)
    except KeyboardInterrupt:
        sys.exit(0)
