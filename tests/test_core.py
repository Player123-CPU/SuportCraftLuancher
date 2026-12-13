# -*- coding: utf-8 -*-
"""核心逻辑回归测试：不依赖 PySide6 / 网络，直接验证被改动的纯函数。

覆盖：
  1. 分片区间均分（ceil 均分，余数不再全压最后一片）
  2. dir_size 与 os.walk 结果一致
  3. normalize_search_query 别名命中与全角归一
  4. 限速器在多线程下不再串行化
"""
import os
import re
import sys
import math
import time
import tempfile
import threading
from pathlib import Path

FAILED = []


def check(name, cond, extra=""):
    if cond:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name}  {extra}")
        FAILED.append(name)


# ---------- 1. 分片均分 ----------
def split_bounds(size, segments):
    bounds = []
    base = size // segments
    rem = size % segments
    start = 0
    for i in range(segments):
        length = base + (1 if i < rem else 0)
        if length <= 0:
            continue
        end = start + length - 1
        bounds.append((len(bounds), start, end))
        start = end + 1
    return bounds


print("[1] 分片区间")
for size, seg in [(100, 8), (1000, 8), (2 << 20, 8), (7, 8), (1, 1)]:
    b = split_bounds(size, seg)
    covered = sum(e - s + 1 for _i, s, e in b)
    check(f"size={size} seg={seg} 全覆盖", covered == size, f"covered={covered}")
    check(f"size={size} seg={seg} 无重叠",
          all(b[i][2] + 1 == b[i + 1][1] for i in range(len(b) - 1)))
    if len(b) > 1:
        sizes = [e - s + 1 for _i, s, e in b]
        # 最大片不应超过最小片太多（旧实现余数全压最后一片）
        check(f"size={size} seg={seg} 片长均衡",
              max(sizes) - min(sizes) <= 1, f"sizes={sizes}")

# 旧算法对照：证明它确实不均衡
def split_bounds_old(size, segments):
    bounds = []
    step = size // segments
    for i in range(segments):
        start = i * step
        end = size - 1 if i == segments - 1 else (i + 1) * step - 1
        bounds.append((i, start, end))
    return bounds


size, seg = 1003, 8
old_sizes = [e - s + 1 for _i, s, e in split_bounds_old(size, seg)]
new_sizes = [e - s + 1 for _i, s, e in split_bounds(size, seg)]
print(f"  旧算法片长: {old_sizes}  (max-min={max(old_sizes)-min(old_sizes)})")
print(f"  新算法片长: {new_sizes}  (max-min={max(new_sizes)-min(new_sizes)})")
check("旧算法确实不均衡（对照组）", max(old_sizes) - min(old_sizes) > 1)
check("新算法片长差 ≤ 1", max(new_sizes) - min(new_sizes) <= 1)


# ---------- 2. dir_size ----------
def dir_size(path):
    total = 0
    stack = [str(path)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for ent in it:
                    try:
                        if ent.is_dir(follow_symlinks=False):
                            stack.append(ent.path)
                        elif ent.is_file(follow_symlinks=False):
                            total += ent.stat(follow_symlinks=False).st_size
                    except (OSError, ValueError):
                        continue
        except (OSError, ValueError):
            continue
    return total


def dir_size_walk(path):
    total = 0
    for root, _d, files in os.walk(path):
        for f in files:
            total += (Path(root) / f).stat().st_size
    return total


print("[2] dir_size")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    expect = 0
    for i in range(5):
        d = root / f"sub{i}" / "deep"
        d.mkdir(parents=True)
        for j in range(20):
            p = d / f"f{j}.bin"
            p.write_bytes(b"x" * (j * 7 + 1))
            expect += j * 7 + 1
    (root / "top.txt").write_bytes(b"y" * 33)
    expect += 33
    got = dir_size(root)
    check("目录总大小正确", got == expect, f"got={got} expect={expect}")
    check("与 os.walk 结果一致", got == dir_size_walk(root))

    # 性能对照
    t0 = time.perf_counter()
    for _ in range(20):
        dir_size(root)
    t_new = time.perf_counter() - t0
    t0 = time.perf_counter()
    for _ in range(20):
        dir_size_walk(root)
    t_old = time.perf_counter() - t0
    print(f"  scandir={t_new*1000:.1f}ms  walk={t_old*1000:.1f}ms  "
          f"提速 {t_old/max(t_new,1e-9):.2f}x")


# ---------- 3. normalize_search_query ----------
print("[3] 搜索词规范化")
SEARCH_ALIASES = [
    ("优化", "performance optimization"),
    ("性能", "performance optimization"),
    ("帧率", "fps performance"),
    ("小地图", "minimap"),
    ("盔甲", "armor"),
    ("整合包", "modpack"),
    ("模组", "mod"),
]


def _build_alias_index():
    index = {}
    for zh, en in SEARCH_ALIASES:
        if not zh:
            continue
        index.setdefault(zh[0], []).append((zh, en))
    return index


_ALIAS_INDEX = _build_alias_index()


def _to_halfwidth(text):
    out = []
    for ch in str(text):
        code = ord(ch)
        if code == 0x3000:
            code = 0x20
        elif 0xFF01 <= code <= 0xFF5E:
            code -= 0xFEE0
        out.append(chr(code))
    return "".join(out)


def normalize(query):
    if not query:
        return ""
    text = re.sub(r"\s+", " ", _to_halfwidth(query).strip().lower())
    if not re.search(r"[\u4e00-\u9fff]", text):
        return text
    english_tokens = re.findall(r"[a-z0-9_]+", text)
    mapped = []
    seen_chars = set(text)
    for zh, en in SEARCH_ALIASES:
        if zh[0] not in seen_chars:
            continue
        if zh in text:
            mapped.extend(en.split())
    if not mapped:
        return text
    return " ".join(dict.fromkeys(english_tokens + mapped))


def normalize_old(query):
    if not query:
        return ""
    text = re.sub(r"\s+", " ", _to_halfwidth(query).strip().lower())
    if not re.search(r"[\u4e00-\u9fff]", text):
        return text
    english_tokens = re.findall(r"[a-z0-9_]+", text)
    mapped = []
    for zh, en in SEARCH_ALIASES:
        if zh in text:
            mapped.extend(en.split())
    if not mapped:
        return text
    return " ".join(dict.fromkeys(english_tokens + mapped))


cases = ["优化", "性能优化", "帧率", "小地图", "盔甲 优化", "整合包", "模组",
         "Optimization", "ＭＯＤ", "  性能  ", "不存在的词"]
for c in cases:
    a, b = normalize(c), normalize_old(c)
    check(f"与旧实现等价: {c!r}", a == b, f"new={a!r} old={b!r}")

check("空输入", normalize("") == "")
check("全角转半角", normalize("ＭＯＤ") == "mod")


# ---------- 4. 限速器并发 ----------
print("[4] 限速器（锁外 sleep）")
_rate_lock = threading.Lock()
_rate_bucket = {"bytes": 0.0, "ts": time.time()}


def throttle_new(nbytes, limit_bps):
    sleep_for = 0.0
    with _rate_lock:
        now = time.time()
        window = now - _rate_bucket["ts"]
        if window >= 1.0:
            _rate_bucket["bytes"] = 0.0
            _rate_bucket["ts"] = now
            window = 0.0
        allowed = limit_bps * window
        if _rate_bucket["bytes"] > allowed:
            sleep_for = min(1.0, (_rate_bucket["bytes"] - allowed) / limit_bps)
        _rate_bucket["bytes"] += nbytes
    if sleep_for > 0:
        time.sleep(sleep_for)


def throttle_old(nbytes, limit_bps):
    now = time.time()
    with _rate_lock:
        window = now - _rate_bucket["ts"]
        if window >= 1.0:
            _rate_bucket["bytes"] = 0.0
            _rate_bucket["ts"] = now
        allowed = limit_bps * window
        if _rate_bucket["bytes"] > allowed:
            time.sleep(min(1.0, (_rate_bucket["bytes"] - allowed) / limit_bps))
        _rate_bucket["bytes"] += nbytes


def run_throttle(fn, n_threads=8, rounds=40, chunk=32768, limit=1024 * 1024):
    _rate_bucket["bytes"] = 0.0
    _rate_bucket["ts"] = time.time()
    t0 = time.perf_counter()

    def work():
        for _ in range(rounds):
            fn(chunk, limit)

    ts = [threading.Thread(target=work) for _ in range(n_threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return time.perf_counter() - t0


t_old = run_throttle(throttle_old)
t_new = run_throttle(throttle_new)
print(f"  旧(锁内 sleep)={t_old:.3f}s  新(锁外 sleep)={t_new:.3f}s")
check("新实现不慢于旧实现", t_new <= t_old * 1.05, f"old={t_old:.3f} new={t_new:.3f}")


# ---------- 5. list_worlds / list_regions 等价性 ----------
print("[5] 存档扫描（scandir 版 vs 旧实现）")


def _saves_candidates(minecraft_dir):
    root = Path(minecraft_dir)
    candidates = []
    direct = root / "saves"
    if direct.is_dir():
        candidates.append(direct)
    versions = root / "versions"
    if versions.is_dir():
        try:
            for ver in versions.iterdir():
                if ver.is_dir():
                    candidates.append(ver / "saves")
        except Exception:
            pass
    try:
        direct_world = (root / "level.dat").exists()
        child_world = any((d / "level.dat").exists() for d in root.iterdir() if d.is_dir())
        if direct_world or child_world:
            candidates.insert(0, root)
    except Exception:
        pass
    return candidates


def list_worlds_new(minecraft_dir):
    out, seen = [], set()
    for root in _saves_candidates(minecraft_dir):
        if not root.is_dir():
            continue
        try:
            entries = list(root.iterdir())
        except Exception:
            continue
        if (root / "level.dat").exists():
            resolved = str(root.resolve())
            if resolved not in seen:
                seen.add(resolved)
                out.append({"name": root.name, "path": str(root)})
        try:
            with os.scandir(root) as it:
                subdirs = [(ent.name, ent.path) for ent in it if ent.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for name, dpath in subdirs:
            if not os.path.exists(os.path.join(dpath, "level.dat")):
                continue
            resolved = str(Path(dpath).resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            version = ""
            if root.parent.parent.name == "versions":
                version = root.parent.name
            out.append({"name": f"{version} / {name}" if version else name, "path": dpath})
    out.sort(key=lambda w: w["name"].lower())
    return out


def list_worlds_old(minecraft_dir):
    out, seen = [], set()
    for root in _saves_candidates(minecraft_dir):
        if not root.is_dir():
            continue
        try:
            entries = list(root.iterdir())
        except Exception:
            continue
        if (root / "level.dat").exists():
            resolved = str(root.resolve())
            if resolved not in seen:
                seen.add(resolved)
                out.append({"name": root.name, "path": str(root)})
        for d in entries:
            if not d.is_dir() or not (d / "level.dat").exists():
                continue
            resolved = str(d.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            version = ""
            if root.parent.parent.name == "versions":
                version = root.parent.name
            out.append({"name": f"{version} / {d.name}" if version else d.name, "path": str(d)})
    out.sort(key=lambda w: w["name"].lower())
    return out


def _collect_region_dirs_new(world_path, max_depth=4):
    wp = Path(world_path)
    found = []
    stack = [(wp, 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            with os.scandir(cur) as it:
                for ent in it:
                    try:
                        if not ent.is_dir(follow_symlinks=False):
                            continue
                        if ent.name == "region":
                            found.append(Path(ent.path))
                            continue
                        if depth < max_depth:
                            stack.append((Path(ent.path), depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue
    return sorted(set(found))


def _collect_region_dirs_old(world_path):
    wp = Path(world_path)
    return sorted({p for p in wp.rglob("region") if p.is_dir()})


with tempfile.TemporaryDirectory() as td:
    mc = Path(td) / ".minecraft"
    mc.mkdir()
    # 根 saves：2 个世界
    for nm in ("World A", "World B"):
        d = mc / "saves" / nm
        d.mkdir(parents=True)
        (d / "level.dat").write_bytes(b"\x00")
    # 一个没有 level.dat 的目录（应被过滤）
    (mc / "saves" / "not_a_world").mkdir()
    # versions 下两个版本各带 saves
    for ver, nm in (("1.20.1", "PackWorld"), ("1.19.2", "OldWorld")):
        d = mc / "versions" / ver / "saves" / nm
        d.mkdir(parents=True)
        (d / "level.dat").write_bytes(b"\x00")

    a = [(w["name"], Path(w["path"]).name) for w in list_worlds_new(mc)]
    b = [(w["name"], Path(w["path"]).name) for w in list_worlds_old(mc)]
    check("list_worlds 与旧实现等价", a == b, f"new={a} old={b}")
    check("list_worlds 过滤掉无 level.dat 目录",
          all(n != "not_a_world" for _l, n in a), f"got={a}")
    check("list_worlds 含版本前缀", any(" / " in l for l, _n in a), f"got={a}")

    # 世界目录布局：主世界 + 下界 + 末地 + 新版 dimensions 嵌套 + 干扰目录
    w = mc / "saves" / "World A"
    for rel in ("region", "DIM-1/region", "DIM1/region",
                "dimensions/minecraft/the_nether/region",
                "data", "playerdata", "region_backup", "foo/bar/baz/region"):
        (w / rel).mkdir(parents=True, exist_ok=True)
    for i in range(3):
        (w / "region" / f"r.{i}.0.mca").write_bytes(b"\x00" * 4096)
    (w / "DIM-1" / "region" / "r.0.0.mca").write_bytes(b"\x00" * 4096)

    new_dirs = _collect_region_dirs_new(w)
    old_dirs = _collect_region_dirs_old(w)
    check("region 目录集合与 rglob 一致", new_dirs == old_dirs,
          f"new={[p.name for p in new_dirs]} old={[p.name for p in old_dirs]}")
    check("命中主世界/下界/末地",
          {p.parent.name for p in new_dirs} >= {"World A", "DIM-1", "DIM1"},
          f"got={[p.parent.name for p in new_dirs]}")
    check("未误入 region_backup", all(p.name == "region" for p in new_dirs))


# ---------- 6. 备份占用统计（跨平台） ----------
print("[6] 备份占用统计")


def _stat_disk_bytes(st):
    b = getattr(st, "st_blocks", None)
    return st.st_size if b is None else b * 512


def _backup_file_key(st, path_str):
    ino = getattr(st, "st_ino", 0) or 0
    dev = getattr(st, "st_dev", 0) or 0
    return (dev, ino) if ino else ("path", path_str)


def _backup_disk_usage(path):
    seen, total = set(), 0
    stack = [str(path)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for ent in it:
                    try:
                        st = ent.stat(follow_symlinks=False)
                        if ent.is_dir(follow_symlinks=False):
                            stack.append(ent.path)
                        elif ent.is_file(follow_symlinks=False):
                            k = _backup_file_key(st, ent.path)
                            if k not in seen:
                                seen.add(k)
                                total += _stat_disk_bytes(st)
                    except (OSError, ValueError):
                        continue
        except (OSError, ValueError):
            continue
    return total


with tempfile.TemporaryDirectory() as td:
    r = Path(td)
    (r / "a" / "b").mkdir(parents=True)
    (r / "a" / "b" / "x.bin").write_bytes(b"x" * 10000)
    (r / "c.bin").write_bytes(b"y" * 5000)
    (r / "empty").mkdir()
    n = _backup_disk_usage(r)
    check("占用统计不为 0（Windows 无 st_blocks 也要有值）", n > 0, f"got={n}")
    check("占用统计覆盖全部文件", n >= 15000, f"got={n} 期望>=15000")
    # st_ino 缺失时必须退回路径键，否则所有文件会被当成同一个 inode
    fake = type("S", (), {"st_ino": 0, "st_dev": 0, "st_size": 1, "st_blocks": None})()
    check("inode 缺失时按路径去重",
          _backup_file_key(fake, "p1") != _backup_file_key(fake, "p2"))
    real = type("S", (), {"st_ino": 7, "st_dev": 1, "st_size": 1, "st_blocks": 8})()
    check("inode 可用时按 inode 去重",
          _backup_file_key(real, "p1") == _backup_file_key(real, "p2"))


print()
if FAILED:
    print(f"FAILED {len(FAILED)}:")
    for f in FAILED:
        print("  -", f)
    sys.exit(1)
print("ALL PASSED")
