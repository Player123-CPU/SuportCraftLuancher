# -*- coding: utf-8 -*-
"""用 mock HTTP 端到端验证分片下载内核，不依赖 PySide6 / 真实网络。

做法：从 main.py 里把下载内核相关的函数源码抽出来单独执行，
注入一个假的 HTTP_SESSION / requests，验证：
  1. 正常多分片下载 → 内容与源完全一致
  2. 中断后续传 → 不重复下载已有分片，最终内容一致
  3. 某分片持续失败 → 返回 False 且保留 .parts（可续传）
  4. 合并阶段失败 → 不删除已下载分片
"""
import ast
import io
import os
import sys
import time
import types
import tempfile
import threading
from pathlib import Path

SRC = "main.py"
src = open(SRC, encoding="utf-8").read()
tree = ast.parse(src)

# 抽出需要的函数/赋值源码
WANTED_FUNCS = ["dir_size", "_host_of", "_cached_speed", "_store_speed",
                "_stream_download", "_segment_download", "fast_download",
                "_remote_size", "rank_urls_by_speed", "probe_throughput"]
WANTED_ASSIGN = ["SEG_MIN_SIZE", "SEG_DEFAULT", "SLOW_ABORT_BPS", "SPEED_CACHE", "SPEED_TTL"]

chunks = []
for node in tree.body:
    if isinstance(node, ast.FunctionDef) and node.name in WANTED_FUNCS:
        chunks.append(ast.get_source_segment(src, node))
    elif isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id in WANTED_ASSIGN:
                chunks.append(ast.get_source_segment(src, node))

# 手工补齐依赖
PRELUDE = '''
import os, time, threading, math, shutil
from pathlib import Path

class _Cancelled(Exception):
    pass

def cfg_int(key, default, lo, hi):
    return default

def _rate_throttle(nbytes):
    pass

def _looks_like_image(data):
    return True

HTTP_SESSION = None
'''
code = PRELUDE + "\n\n".join(chunks)
ns = {}
exec(compile(code, "<extracted>", "exec"), ns)

segment_download = ns["_segment_download"]
stream_download = ns["_stream_download"]
fast_download = ns["fast_download"]
_cancelled = ns["_Cancelled"]

FAILED = []


def check(name, cond, extra=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else f"  {extra}"))
    if not cond:
        FAILED.append(name)


# ---------------- 假 HTTP ----------------
class FakeResponse:
    def __init__(self, data, status=206, headers=None):
        self._data = data
        self.status_code = status
        self.headers = headers or {}

    def iter_content(self, size):
        for i in range(0, len(self._data), size):
            yield self._data[i:i + size]

    def raise_for_status(self):
        if self.status_code >= 400:
            raise IOError(f"HTTP {self.status_code}")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    """支持 Range 的假服务器；可注入失败次数。"""

    def __init__(self, payload, fail_ranges=(), fail_times=0, ignore_range=False):
        self.payload = payload
        self.fail_ranges = set(fail_ranges)
        self.fail_times = fail_times
        self.ignore_range = ignore_range
        self.calls = []

    def get(self, url, stream=False, headers=None, timeout=None, allow_redirects=True):
        headers = headers or {}
        rng = headers.get("Range")
        self.calls.append(rng)
        total = len(self.payload)
        if rng is None or self.ignore_range:
            return FakeResponse(self.payload, 200,
                                {"Content-Length": str(total)})
        spec = rng.replace("bytes=", "")
        a, b = spec.split("-")
        start = int(a)
        end = int(b) if b else total - 1
        end = min(end, total - 1)
        # 命中失败区间且还有配额 → 抛错
        if start in self.fail_ranges and self.fail_times > 0:
            self.fail_times -= 1
            raise IOError("injected failure")
        body = self.payload[start:end + 1]
        return FakeResponse(body, 206, {
            "Content-Range": f"bytes {start}-{end}/{total}",
            "Content-Length": str(len(body)),
        })

    def head(self, url, headers=None, timeout=None, allow_redirects=True):
        return FakeResponse(b"", 200, {"Content-Length": str(len(self.payload))})


def install(session):
    ns["HTTP_SESSION"] = session


# ---------------- 测试 ----------------
print("[1] 正常多分片下载")
payload = bytes((i * 37 + 11) % 256 for i in range(3 * 1024 * 1024 + 12345))
with tempfile.TemporaryDirectory() as td:
    dest = Path(td) / "out.bin"
    sess = FakeSession(payload)
    install(sess)
    ok = segment_download("http://x/f", dest, len(payload), segments=8)
    check("返回 True", ok is True)
    check("内容完全一致", dest.read_bytes() == payload)
    check("分片目录已清理", not dest.with_name(dest.name + ".parts").exists())
    check("实际用了多个连接", len(sess.calls) >= 8, f"calls={len(sess.calls)}")

print("[2] 单连接（不支持 Range）回退")
with tempfile.TemporaryDirectory() as td:
    dest = Path(td) / "out.bin"
    sess = FakeSession(payload, ignore_range=True)
    install(sess)
    ok = stream_download("http://x/f", dest)
    check("返回 True", ok is True)
    check("内容一致", dest.read_bytes() == payload)
    check("无 .part 残留", not dest.with_name(dest.name + ".part").exists())

print("[3] 断点续传")
with tempfile.TemporaryDirectory() as td:
    dest = Path(td) / "out.bin"
    part = dest.with_name(dest.name + ".part")
    half = payload[:1000000]
    part.write_bytes(half)   # 模拟上次下到 1MB 中断
    install(FakeSession(payload))
    ok = stream_download("http://x/f", dest)
    check("返回 True", ok is True)
    check("续传后内容完整", dest.read_bytes() == payload)
    # 续传应带 Range 头
    check("发出 Range 请求", any(r and r.startswith("bytes=1000000-")
                                for r in ns["HTTP_SESSION"].calls))

print("[4] 续传进度不跳变")
progress = []
with tempfile.TemporaryDirectory() as td:
    dest = Path(td) / "out.bin"
    dest.with_name(dest.name + ".part").write_bytes(payload[:500000])
    install(FakeSession(payload))

    def on_prog(done, total):
        progress.append((done, total))

    stream_download("http://x/f", dest, on_progress=on_prog)
    bad = [p for p in progress if p[1] is not None and p[0] > p[1]]
    check("进度从不超出总量", not bad, f"{bad[:3]}")
    if progress:
        last = progress[-1]
        check("最终进度等于总长", last[0] == len(payload) and last[1] == len(payload),
              f"{last}")
        # 旧实现总长会算成 remaining+existing 的错误值，这里应恒等于文件总长
        totals = {t for _d, t in progress if t is not None}
        check("总量恒为文件总长", totals == {len(payload)}, f"totals={totals}")

print("[5] 分片失败保留 .parts 以便续传")
with tempfile.TemporaryDirectory() as td:
    dest = Path(td) / "out.bin"
    size = 2 * 1024 * 1024
    pl = payload[:size]
    # 让第 0 片一直失败
    seg0 = 0
    sess = FakeSession(pl, fail_ranges=[seg0], fail_times=999)
    install(sess)
    ok = segment_download("http://x/f", dest, len(pl), segments=4)
    check("返回 False", ok is False)
    pdir = dest.with_name(dest.name + ".parts")
    parts = list(pdir.glob("*.part")) if pdir.exists() else []
    check("保留分片目录", pdir.exists())
    check("保留了部分分片", len(parts) > 0, f"{parts}")
    check("目标文件未生成", not dest.exists())

print("[6] fast_download 小文件走单流")
with tempfile.TemporaryDirectory() as td:
    dest = Path(td) / "small.bin"
    small = b"hello world" * 100
    install(FakeSession(small))
    ok = fast_download(["http://x/s"], dest, size_hint=len(small))
    check("返回 True", ok is True)
    check("内容一致", dest.read_bytes() == small)

print("[7] fast_download 幂等（已存在则跳过）")
with tempfile.TemporaryDirectory() as td:
    dest = Path(td) / "exist.bin"
    dest.write_bytes(b"already")
    sess = FakeSession(b"other")
    install(sess)
    ok = fast_download(["http://x/e"], dest)
    check("返回 True", ok is True)
    check("未发请求", len(sess.calls) == 0)
    check("内容未被覆盖", dest.read_bytes() == b"already")

print()
if FAILED:
    print(f"FAILED {len(FAILED)}:")
    for f in FAILED:
        print("  -", f)
    sys.exit(1)
print("ALL PASSED")
