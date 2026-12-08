#!/usr/bin/env python3
"""
Automated mobile (390x844 iPhone) functional + screenshot test suite for Poker Calc.
Zero external dependencies: uses Python stdlib + local Google Chrome via CDP.

Usage:
    python3 tests/screenshot_tests.py
"""

import base64
import hashlib
import http.server
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SCREENSHOT_DIR = ROOT_DIR / "tests" / "screenshots"

CHROME_CANDIDATES = [
    os.environ.get("CHROME_BIN", ""),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
    shutil.which("chromium-browser") or "",
]


def find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if candidate and Path(candidate).exists():
            return candidate
    raise RuntimeError(
        "Chrome/Chromium not found. Set CHROME_BIN to your browser binary."
    )


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT_DIR), **kwargs)

    def log_message(self, format, *args):
        pass


class SimpleCDPClient:
    """Minimal RFC 6455 WebSocket client for Chrome DevTools Protocol."""

    def __init__(self, ws_url: str):
        assert ws_url.startswith("ws://")
        rest = ws_url[len("ws://") :]
        host_port, path = rest.split("/", 1)
        host, port_s = host_port.split(":")
        self.sock = socket.create_connection((host, int(port_s)), timeout=15)
        self.sock.settimeout(15)
        self.buf = bytearray()
        self.next_id = 1

        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())

        header_data = b""
        while b"\r\n\r\n" not in header_data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake failed")
            header_data += chunk
        header_end = header_data.index(b"\r\n\r\n") + 4
        headers = header_data[:header_end].decode()
        self.buf.extend(header_data[header_end:])

        expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode()
        if "101" not in headers.splitlines()[0] or expected not in headers:
            raise RuntimeError(f"Unexpected WebSocket response:\n{headers}")

    def _recv_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("WebSocket connection closed")
            self.buf.extend(chunk)
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _send_text(self, text: str):
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_frame(self) -> tuple[int, bytes]:
        b1, b2 = self._recv_exact(2)
        opcode = b1 & 0x0F
        masked = (b2 & 0x80) != 0
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8))[0]
        mask = self._recv_exact(4) if masked else b""
        payload = self._recv_exact(length)
        if masked:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return opcode, payload

    def send(self, method: str, params: dict | None = None) -> dict:
        msg_id = self.next_id
        self.next_id += 1
        self._send_text(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        while True:
            opcode, payload = self._recv_frame()
            if opcode == 0x9:  # ping -> pong
                self.sock.sendall(b"\x8a\x80" + os.urandom(4))
                continue
            if opcode == 0x8:
                raise RuntimeError("WebSocket closed by browser")
            if opcode != 0x1:
                continue
            data = json.loads(payload.decode("utf-8"))
            if data.get("id") == msg_id:
                if "error" in data:
                    raise RuntimeError(f"CDP error for {method}: {data['error']}")
                return data.get("result", {})

    def eval_js(self, expression: str):
        res = self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in res:
            raise AssertionError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def screenshot(self, filename: str):
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        res = self.send("Page.captureScreenshot", {"format": "png"})
        path = SCREENSHOT_DIR / filename
        path.write_bytes(base64.b64decode(res["data"]))
        return path

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def start_browser(debug_port: int, user_data_dir: str):
    chrome = find_chrome()
    proc = subprocess.Popen(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--remote-allow-origins=*",
            f"--remote-debugging-port={debug_port}",
            f"--user-data-dir={user_data_dir}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=1) as r:
                targets = json.loads(r.read().decode())
                for t in targets:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        return proc, t["webSocketDebuggerUrl"]
        except Exception:
            if proc.poll() is not None:
                break
            time.sleep(0.15)
    proc.terminate()
    raise RuntimeError("Timed out waiting for headless Chrome DevTools endpoint")


def run_tests():
    http_port = free_port()
    debug_port = free_port()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", http_port), QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    url = f"http://127.0.0.1:{http_port}/"
    user_data_dir = tempfile.mkdtemp(prefix="poker_calc_chrome_")
    proc = None
    cdp = None

    try:
        proc, ws_url = start_browser(debug_port, user_data_dir)
        cdp = SimpleCDPClient(ws_url)

        cdp.send("Page.enable")
        cdp.send("Page.bringToFront")
        cdp.send("Runtime.enable")
        cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": 390,
                "height": 844,
                "deviceScaleFactor": 2,
                "mobile": True,
            },
        )

        # Navigate and wait for load
        cdp.send("Page.navigate", {"url": url})
        time.sleep(0.6)

        # Verify default Amount is pre-populated with 100 on startup
        default_amt = cdp.eval_js("document.getElementById('amount-input').value")
        assert default_amt == "100", f"Expected default amount '100', got {default_amt!r}"

        # Clear any existing storage and reload cleanly
        cdp.eval_js("localStorage.clear(); window.PokerCalc.reloadFromStorage();")

        # 1. Add transactions via UI buttons and verify Player Focus + Recent Players + Non-Zero Balances
        cdp.eval_js(
            """
            (() => {
              const add = (player, amount, btnId) => {
                const p = document.getElementById('player-input');
                const a = document.getElementById('amount-input');
                p.value = player;
                p.dispatchEvent(new Event('input'));
                a.value = String(amount);
                a.dispatchEvent(new Event('input'));
                document.getElementById(btnId).click();
              };
              add('ZeroPlayer', 100, 'buyin-btn');
              add('ZeroPlayer', 100, 'cashout-btn');
              add('David', 150, 'buyin-btn');
              add('Alex', 100, 'buyin-btn');
              add('Minh', 250, 'cashout-btn');
              add('Sarah', 100, 'buyin-btn');
              add('Chris', 180, 'cashout-btn');
              add('Sarah', 100, 'buyin-btn');

              // Verify Amount resets back to default 100 after recording a transaction
              if (document.getElementById('amount-input').value !== '100') {
                throw new Error('Expected amount to reset to 100 after submit');
              }

              const p = document.getElementById('player-input');
              const a = document.getElementById('amount-input');
              p.value = 'Alex';
              a.value = '100';
              p.dispatchEvent(new Event('input'));
              a.dispatchEvent(new Event('input'));
              p.focus();
            })()
            """
        )
        time.sleep(0.2)

        state1 = cdp.eval_js(
            """
            (() => ({
              label: document.getElementById('suggestion-label').textContent,
              chips: [...document.querySelectorAll('#suggestion-chips .chip')].map(el => el.textContent),
              balances: [...document.querySelectorAll('#balances-strip .balance-pill')].map(el => el.textContent),
              txCount: document.querySelectorAll('#tx-list .tx-row').length,
              deleteCount: document.querySelectorAll('#tx-list .tx-delete').length,
              firstRow: document.querySelector('#tx-list .tx-row .tx-player')?.textContent
            }))()
            """
        )
        assert state1["label"] == "Recent Players", f"Expected Recent Players, got {state1}"
        assert "Sarah" in state1["chips"] and "Alex" in state1["chips"], state1
        assert not any("ZeroPlayer" in b for b in state1["balances"]), f"Zero balance player should be hidden: {state1['balances']}"
        assert "Minh+$250" in state1["balances"], state1["balances"]
        assert "Sarah-$200" in state1["balances"], state1["balances"]
        assert state1["txCount"] == 8, state1
        assert state1["deleteCount"] == 0, f"Current tab should not render delete buttons: {state1}"
        assert state1["firstRow"] == "Sarah", state1

        p1 = cdp.screenshot("01_player_focus.png")
        print(f"PASS [1] Player focus + non-zero balances -> {p1.relative_to(ROOT_DIR)}")

        # 2. Focus Amount input -> Quick Amounts bar ($50, $100, $150, $200) and tap $150
        cdp.eval_js("document.getElementById('amount-input').focus();")
        time.sleep(0.15)
        cdp.eval_js(
            """
            (() => {
              const chip150 = [...document.querySelectorAll('#suggestion-chips .chip')]
                .find(el => el.textContent === '$150');
              chip150.click();
            })()
            """
        )
        time.sleep(0.15)

        state2 = cdp.eval_js(
            """
            (() => ({
              label: document.getElementById('suggestion-label').textContent,
              chips: [...document.querySelectorAll('#suggestion-chips .chip')].map(el => el.textContent),
              selected: document.querySelector('#suggestion-chips .chip.selected')?.textContent,
              amount: document.getElementById('amount-input').value
            }))()
            """
        )
        assert state2["label"] == "Quick Amounts", state2
        assert state2["chips"] == ["$50", "$100", "$150", "$200"], state2
        assert state2["selected"] == "$150" and state2["amount"] == "150", state2

        p2 = cdp.screenshot("02_amount_focus.png")
        print(f"PASS [2] Amount focus + quick amounts -> {p2.relative_to(ROOT_DIR)}")

        # 3. Tap history row & tap balance pill auto-populate Player and Amount
        row_pop = cdp.eval_js(
            """
            (() => {
              const minhRow = [...document.querySelectorAll('#tx-list .tx-row')]
                .find(r => r.querySelector('.tx-player').textContent === 'Minh');
              minhRow.click();
              return {
                player: document.getElementById('player-input').value,
                amount: document.getElementById('amount-input').value
              };
            })()
            """
        )
        assert row_pop == {"player": "Minh", "amount": "250"}, row_pop

        bal_pop = cdp.eval_js(
            """
            (() => {
              const sarahPill = [...document.querySelectorAll('#balances-strip .balance-pill')]
                .find(p => p.textContent.startsWith('Sarah'));
              sarahPill.click();
              return {
                player: document.getElementById('player-input').value,
                amount: document.getElementById('amount-input').value
              };
            })()
            """
        )
        assert bal_pop == {"player": "Sarah", "amount": "200"}, bal_pop

        clear_check = cdp.eval_js(
            """
            (() => {
              const btn = document.getElementById('player-clear-btn');
              const visibleBefore = !btn.hidden;
              btn.click();
              return {
                visibleBefore,
                hiddenAfter: btn.hidden,
                valueAfter: document.getElementById('player-input').value
              };
            })()
            """
        )
        assert clear_check == {"visibleBefore": True, "hiddenAfter": True, "valueAfter": ""}, clear_check
        print("PASS [3] Tap history row, balance pill, and player clear (x) button")

        # 4. Shared scroll area scrolls balances + history without moving fixed top controls or bottom tab bar
        scroll_check = cdp.eval_js(
            """
            (() => {
              const add = (player, amount) => {
                document.getElementById('player-input').value = player;
                document.getElementById('amount-input').value = String(amount);
                document.getElementById('buyin-btn').click();
              };
              for (let i = 1; i <= 10; i++) add('Player' + i, 50 * ((i % 4) + 1));

              const topBefore = document.querySelector('.top-controls').getBoundingClientRect().top;
              const tabBefore = document.querySelector('.tab-bar').getBoundingClientRect().bottom;
              const area = document.getElementById('scroll-area');
              const balTopBefore = document.getElementById('balances-strip').getBoundingClientRect().top;
              area.scrollTop = 180;
              const topAfter = document.querySelector('.top-controls').getBoundingClientRect().top;
              const tabAfter = document.querySelector('.tab-bar').getBoundingClientRect().bottom;
              const balTopAfter = document.getElementById('balances-strip').getBoundingClientRect().top;
              return {
                scrollTop: area.scrollTop,
                topBefore, topAfter,
                tabBefore, tabAfter,
                balMoved: balTopAfter < balTopBefore
              };
            })()
            """
        )
        assert scroll_check["scrollTop"] > 0, scroll_check
        assert scroll_check["topBefore"] == scroll_check["topAfter"], scroll_check
        assert scroll_check["tabBefore"] == scroll_check["tabAfter"], scroll_check
        assert scroll_check["balMoved"] is True, scroll_check

        p3 = cdp.screenshot("03_shared_scroll.png")
        print(f"PASS [4] Shared internal scroll keeps top/bottom fixed -> {p3.relative_to(ROOT_DIR)}")

        # 5. Test 10-day Current tab vs 6-month Full History tab AND 6-month auto-collapse on JSON load
        collapse_check = cdp.eval_js(
            """
            (() => {
              const now = new Date();
              const daysAgo = (d) => new Date(now.getTime() - d * 86400000).toISOString();
              const seeded = {
                version: 1,
                updatedAt: now.toISOString(),
                transactions: [
                  // Last 10 days (Current tab)
                  { id: 'c1', player: 'Sarah', type: 'buy_in', amount: 100, timestamp: daysAgo(0) },
                  { id: 'c2', player: 'Minh', type: 'cash_out', amount: 250, timestamp: daysAgo(2) },
                  // Between 10 days and 6 months (Full History tab only)
                  { id: 'm1', player: 'Alex', type: 'buy_in', amount: 150, timestamp: daysAgo(35) },
                  // Older than 6 months (~210-240 days): Bob nets +$120, Eve nets $0 (dropped)
                  { id: 'o1', player: 'Bob', type: 'buy_in', amount: 100, timestamp: daysAgo(240) },
                  { id: 'o2', player: 'Bob', type: 'cash_out', amount: 300, timestamp: daysAgo(220) },
                  { id: 'o3', player: 'Bob', type: 'buy_in', amount: 80, timestamp: daysAgo(205) },
                  { id: 'e1', player: 'Eve', type: 'buy_in', amount: 100, timestamp: daysAgo(230) },
                  { id: 'e2', player: 'Eve', type: 'cash_out', amount: 100, timestamp: daysAgo(215) }
                ]
              };
              localStorage.setItem(window.PokerCalc.STORAGE_KEY, JSON.stringify(seeded));
              const loaded = window.PokerCalc.reloadFromStorage(now);

              document.getElementById('tab-current').click();
              const currentCount = document.querySelectorAll('#tx-list .tx-row').length;

              document.getElementById('tab-full').click();
              const fullDeleteCount = document.querySelectorAll('#tx-list .tx-delete').length;
              const topHiddenOnFull = document.getElementById('top-controls').hidden;
              const balancesHiddenOnFull = document.getElementById('balances-strip').hidden;
              const fullRows = [...document.querySelectorAll('#tx-list .tx-row')].map(r => ({
                player: r.querySelector('.tx-player').textContent,
                badge: r.querySelector('.tx-badge').textContent,
                amount: r.querySelector('.tx-amount').textContent
              }));
              const persisted = JSON.parse(localStorage.getItem(window.PokerCalc.STORAGE_KEY));
              return {
                currentCount,
                fullDeleteCount,
                topHiddenOnFull,
                balancesHiddenOnFull,
                fullRows,
                persistedCount: persisted.transactions.length,
                bobEntries: persisted.transactions.filter(t => t.player === 'Bob'),
                eveEntries: persisted.transactions.filter(t => t.player === 'Eve')
              };
            })()
            """
        )
        assert collapse_check["currentCount"] == 2, collapse_check
        assert collapse_check["fullDeleteCount"] == 4, collapse_check
        assert collapse_check["topHiddenOnFull"] is True, collapse_check
        assert collapse_check["balancesHiddenOnFull"] is True, collapse_check
        assert collapse_check["persistedCount"] == 4, collapse_check
        assert len(collapse_check["eveEntries"]) == 0, collapse_check
        assert len(collapse_check["bobEntries"]) == 1, collapse_check
        assert collapse_check["bobEntries"][0]["type"] == "cash_out", collapse_check
        assert collapse_check["bobEntries"][0]["amount"] == 120, collapse_check
        assert collapse_check["bobEntries"][0]["collapsed"] is True, collapse_check

        p4 = cdp.screenshot("04_full_history_collapsed.png")
        print(f"PASS [5] 6-month collapse + 10d/6m tabs -> {p4.relative_to(ROOT_DIR)}")

        print("\nAll 5 mobile screenshot tests passed!")
    finally:
        if cdp:
            cdp.close()
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        server.shutdown()
        shutil.rmtree(user_data_dir, ignore_errors=True)


if __name__ == "__main__":
    run_tests()
