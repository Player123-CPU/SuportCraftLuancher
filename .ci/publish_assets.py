# -*- coding: utf-8 -*-
"""把构建产物覆盖上传到对应 tag 的 GitHub Release 同名资产。

- 仅覆盖 release 里已存在的同名资产（不新增资产名），符合“覆盖”的要求；
- 若 release 存在 SHA256SUMS.txt，则同步更新被覆盖资产的哈希；
- 若 release 存在 linux.tar.gz 资产，则用新的 Linux 二进制重新打包后覆盖。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = os.environ.get("REPO") or os.environ.get("GITHUB_REPOSITORY") or "Player123-CPU/SuportCraftLuancher"
TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
API = "https://api.github.com"


def api_json(path, method="GET"):
    req = urllib.request.Request(API + path, method=method, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github+json",
        "User-Agent": "pcl-fix-publisher",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8") or "null")


def api_bytes(path):
    req = urllib.request.Request(API + path, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/octet-stream",
        "User-Agent": "pcl-fix-publisher",
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def ver_key(tag: str):
    parts = []
    for x in tag.lstrip("vV").split("."):
        num = ""
        for ch in x:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num or 0))
    return tuple(parts)


def gh_upload(tag: str, path: Path, name: str):
    # gh release upload --clobber 会用新文件替换同名旧资产
    tmp_dir = Path(tempfile.mkdtemp(prefix="upl_"))
    try:
        target = tmp_dir / name
        shutil.copy2(path, target)
        cmd = ["gh", "release", "upload", tag, str(target), "--clobber", "--repo", REPO]
        print("UPLOAD:", tag, name, target.stat().st_size, flush=True)
        for attempt in range(1, 4):
            r = subprocess.run(cmd, capture_output=True, text=True, env=os.environ.copy())
            if r.returncode == 0:
                return
            print(f"  attempt {attempt} failed: {r.stdout[-300:]} {r.stderr[-500:]}", flush=True)
            time.sleep(5)
        raise RuntimeError(f"upload failed: {tag} {name}: {r.stderr[-500:]}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def make_tar_gz(linux_bin: Path, out: Path):
    # 保持与原资产一致：包内文件名 PCLDownloader-linux
    stage = out.parent / "PCLDownloader-linux"
    shutil.copy2(linux_bin, stage)
    os.chmod(stage, 0o755)
    with tarfile.open(out, "w:gz") as tf:
        tf.add(stage, arcname="PCLDownloader-linux")
    stage.unlink()


def main():
    artifacts_dir = Path(sys.argv[1]).resolve()
    legacy_tag = None
    if "--legacy-tag" in sys.argv:
        legacy_tag = sys.argv[sys.argv.index("--legacy-tag") + 1]

    # 收集产物：tag -> {platform: Path}
    built: dict[str, dict[str, Path]] = {}
    for d in sorted(artifacts_dir.iterdir()):
        if not d.is_dir() or not d.name.startswith("out-"):
            continue
        rest = d.name[len("out-"):]
        for plat, fname in (("windows", "PCLDownloader.exe"),
                            ("linux", "PCLDownloader-linux"),
                            ("macos", "PCLDownloader-macos.zip")):
            suffix = "-" + plat
            if rest.endswith(suffix):
                ver = rest[: -len(suffix)]
                f = d / fname
                if f.is_file():
                    built.setdefault(ver, {})[plat] = f
                break
    print("built versions:", sorted(built, key=ver_key), flush=True)

    # 拉取全部 release
    releases = []
    page = 1
    while True:
        batch = api_json(f"/repos/{REPO}/releases?per_page=100&page={page}")
        if not batch:
            break
        releases += batch
        page += 1
    rel_by_tag = {r["tag_name"]: r for r in releases}

    summary = {}
    for tag in sorted(built, key=ver_key):
        rel = rel_by_tag.get(tag)
        if not rel:
            print(f"[{tag}] release not found, skip", flush=True)
            continue
        assets = {a["name"]: a for a in rel["assets"]}
        files = built[tag]
        uploads: list[tuple[str, Path]] = []  # (asset_name, local_path)
        tmp_root = Path(tempfile.mkdtemp(prefix="pub_"))

        if "windows" in files:
            w = files["windows"]
            for name in ("PCLDownloader.exe", f"PCLDownloader-{tag}-windows.exe"):
                if name in assets:
                    uploads.append((name, w))
        if "linux" in files:
            lx = files["linux"]
            for name in ("PCLDownloader-linux", f"PCLDownloader-{tag}-linux"):
                if name in assets:
                    uploads.append((name, lx))
            for name in ("PCLDownloader-linux.tar.gz", f"PCLDownloader-{tag}-linux.tar.gz"):
                if name in assets:
                    tgz = tmp_root / name
                    make_tar_gz(lx, tgz)
                    uploads.append((name, tgz))
        if "macos" in files:
            mc = files["macos"]
            for name in ("PCLDownloader-macos.zip", f"PCLDownloader-{tag}-macos.zip"):
                if name in assets:
                    uploads.append((name, mc))

        if not uploads:
            print(f"[{tag}] no matching asset to overwrite", flush=True)
            shutil.rmtree(tmp_root, ignore_errors=True)
            continue

        new_hashes = {}
        for name, path in uploads:
            gh_upload(tag, path, name)
            new_hashes[name] = sha256_file(path)

        # 更新 SHA256SUMS.txt
        if "SHA256SUMS.txt" in assets:
            old_txt = api_bytes(f"/repos/{REPO}/releases/assets/{assets['SHA256SUMS.txt']['id']}").decode("utf-8", errors="replace")
            lines_out = []
            seen = set()

            def _norm(name: str) -> str:
                name = name.strip().lstrip("*")
                while name.startswith("./"):
                    name = name[2:]
                return name

            for raw in old_txt.splitlines():
                line = raw.strip()
                if not line:
                    continue
                parts = line.split(None, 1)
                if len(parts) != 2:
                    lines_out.append(raw)
                    continue
                raw_fname = parts[1].strip()
                fname = _norm(raw_fname)
                if fname in new_hashes:
                    if fname in seen:
                        continue
                    lines_out.append(f"{new_hashes[fname]}  {raw_fname}")
                    seen.add(fname)
                else:
                    lines_out.append(raw)
            for fname, h in new_hashes.items():
                if fname not in seen and fname != "SHA256SUMS.txt":
                    lines_out.append(f"{h}  ./{fname}")
            sums = tmp_root / "SHA256SUMS.txt"
            sums.write_text("\n".join(lines_out) + "\n", encoding="utf-8")
            gh_upload(tag, sums, "SHA256SUMS.txt")
            summary[tag] = {"overwritten": sorted(new_hashes), "sha256sums_updated": True}
        else:
            summary[tag] = {"overwritten": sorted(new_hashes), "sha256sums_updated": False}
        print(f"[{tag}] done: {sorted(new_hashes)}", flush=True)
        shutil.rmtree(tmp_root, ignore_errors=True)

    # 无源码 tag（v1.26.4_on_publish）：用已修复的 v1.35.1 Windows 产物覆盖其 PCLDownloader.exe
    if legacy_tag and legacy_tag in rel_by_tag and "v1.35.1" in built and "windows" in built["v1.35.1"]:
        assets = {a["name"]: a for a in rel_by_tag[legacy_tag]["assets"]}
        if "PCLDownloader.exe" in assets:
            gh_upload(legacy_tag, built["v1.35.1"]["windows"], "PCLDownloader.exe")
            summary[legacy_tag] = {"overwritten": ["PCLDownloader.exe"],
                                   "note": "no source tag; replaced with fixed v1.35.1 build"}
            print(f"[{legacy_tag}] legacy asset overwritten with fixed v1.35.1 build", flush=True)

    print("SUMMARY_JSON=" + json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
