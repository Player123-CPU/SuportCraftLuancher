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
# .ci 目录内与本脚本同级的 apply_fixes.py（仓库 checkout 根目录）
FIXED_DIR = Path(__file__).resolve().parent.parent


def _gh_api(path: str, method: str = "GET", data: bytes | None = None,
            content_type: str | None = None, accept: str | None = None,
            raw: bool = False, base: str | None = None):
    """调用 GitHub REST API（带重试），用于不依赖 gh CLI 的简单请求。

    base 默认 https://api.github.com；上传 release 资产需用 https://uploads.github.com。
    """
    last = None
    for attempt in range(1, 4):
        try:
            headers = {
                "Authorization": "Bearer " + TOKEN,
                "Accept": accept or "application/vnd.github+json",
                "User-Agent": "pcl-fix-publisher",
            }
            if content_type:
                headers["Content-Type"] = content_type
            req = urllib.request.Request((base or API) + path, method=method, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=180) as r:
                body = r.read()
            if raw:
                return body
            return json.loads(body.decode("utf-8") or "null")
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"  gh api {method} {path} attempt {attempt} failed: {e}", flush=True)
            time.sleep(3)
    raise RuntimeError(f"gh api failed: {method} {path}: {last}")


def _download_codeload_zip(tag: str) -> bytes:
    urls = [
        f"https://codeload.github.com/{REPO}/zip/refs/tags/{tag}",
        f"https://gh-proxy.com/https://codeload.github.com/{REPO}/zip/refs/tags/{tag}",
        f"https://ghfast.top/https://codeload.github.com/{REPO}/zip/refs/tags/{tag}",
    ]
    last = None
    for u in urls:
        for _ in range(3):
            try:
                req = urllib.request.Request(u, headers={"User-Agent": "pcl-fix-publisher"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    data = r.read()
                if len(data) > 10000:
                    return data
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(2)
    raise RuntimeError(f"download tag zip failed {tag}: {last}")


def _build_fixed_source_zip(tag: str) -> bytes:
    """下载 tag 源码 zip -> 应用本轮修复补丁 -> 重新打包（格式 PCLDownloader-<tag>-source.zip）。"""
    import io
    import zipfile

    data = _download_codeload_zip(tag)
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = [n for n in zf.namelist() if not n.endswith("/")]
    top = names[0].split("/", 1)[0]
    tmp = Path(tempfile.mkdtemp(prefix=f"srczip_{tag}_"))
    try:
        for n in names:
            rel = n.split("/", 1)[1]
            dst = tmp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(zf.read(n))
        r = subprocess.run([sys.executable, str(FIXED_DIR / ".ci" / "apply_fixes.py"),
                            str(tmp), "--fixed-dir", str(FIXED_DIR), "--version", tag],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"apply_fixes failed {tag}: {r.stdout[-300:]} {r.stderr[-500:]}")
        root = f"PCLDownloader-{tag}"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
            out.writestr(root + "/", b"")
            for p in sorted(tmp.rglob("*")):
                if p.is_dir() or "__pycache__" in p.parts:
                    continue
                rel = p.relative_to(tmp).as_posix()
                out.writestr(f"{root}/{rel}", p.read_bytes())
        return buf.getvalue()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _norm_sum_name(name: str) -> str:
    name = name.strip().lstrip("*")
    while name.startswith("./"):
        name = name[2:]
    return name


def replace_asset(rel: dict, name: str, payload: bytes) -> dict:
    """删除同名旧资产后重新上传（GitHub API 上传，不依赖 gh CLI）。"""
    for a in rel["assets"]:
        if a["name"] == name:
            _gh_api(f"/repos/{REPO}/releases/assets/{a['id']}", method="DELETE")
            time.sleep(1)
    return _gh_api(f"/repos/{REPO}/releases/{rel['id']}/assets?name={name}", method="POST",
                   data=payload, content_type="application/octet-stream",
                   base="https://uploads.github.com")


def sync_source_zip(rel: dict) -> str | None:
    """若该 Release 带 source.zip，则用当前 main 的修复代码重新打包覆盖。"""
    tag = rel["tag_name"]
    name = f"PCLDownloader-{tag}-source.zip"
    assets = {a["name"]: a for a in rel["assets"]}
    if name not in assets:
        return None
    payload = _build_fixed_source_zip(tag)
    h = hashlib.sha256(payload).hexdigest()
    replace_asset(rel, name, payload)
    if "SHA256SUMS.txt" in assets:
        txt = _gh_api(f"/repos/{REPO}/releases/assets/{assets['SHA256SUMS.txt']['id']}", raw=True).decode("utf-8", "replace")
        out = []
        found = False
        for l in txt.splitlines():
            if not l.strip():
                continue
            sp = l.split(None, 1)
            if len(sp) == 2 and _norm_sum_name(sp[1]) == name:
                out.append(f"{h}  {sp[1].strip()}")
                found = True
            else:
                out.append(l)
        if not found:
            out.append(f"{h}  ./{name}")
        replace_asset(rel, "SHA256SUMS.txt", ("\n".join(out) + "\n").encode("utf-8"))
    return h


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
    dirs = sorted(artifacts_dir.iterdir()) if artifacts_dir.is_dir() else []
    for d in dirs:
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

    def _finish_tag(tag: str, rel: dict, assets: dict):
        """刷新该 Release 的 source.zip（若存在），失败不中断其它版本。"""
        if not any(n.endswith("-source.zip") for n in assets):
            return
        try:
            h = sync_source_zip(rel)
            summary[tag]["source_zip_updated"] = True
            summary[tag]["source_zip_sha256"] = h
            print(f"[{tag}] source.zip updated sha256={h[:12]}", flush=True)
        except Exception as e:  # noqa: BLE001
            summary[tag]["source_zip_updated"] = False
            print(f"[{tag}] source.zip update FAILED: {e}", flush=True)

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

        # 只有源码包需要刷新（未指定平台时也允许）
        src_zip_name = f"PCLDownloader-{tag}-source.zip"
        if not uploads and src_zip_name not in assets:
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
        _finish_tag(tag, rel, assets)

    # 无源码 tag（v1.26.4_on_publish）：用已修复的 v1.35.1 Windows 产物覆盖其 PCLDownloader.exe
    if legacy_tag and legacy_tag in rel_by_tag and "v1.35.1" in built and "windows" in built["v1.35.1"]:
        assets = {a["name"]: a for a in rel_by_tag[legacy_tag]["assets"]}
        if "PCLDownloader.exe" in assets:
            gh_upload(legacy_tag, built["v1.35.1"]["windows"], "PCLDownloader.exe")
            summary[legacy_tag] = {"overwritten": ["PCLDownloader.exe"],
                                   "note": "no source tag; replaced with fixed v1.35.1 build"}
            print(f"[{legacy_tag}] legacy asset overwritten with fixed v1.35.1 build", flush=True)

    # --source-only：只刷新带 source.zip 的 Release 源码包与对应 SHA256SUMS 行
    if "--source-only" in sys.argv:
        rels = [rel_by_tag[t] for t in sorted(built, key=ver_key) if t in rel_by_tag] if built else releases
        for rel in rels:
            assets = {a["name"]: a for a in rel["assets"]}
            if not any(n.endswith("-source.zip") for n in assets):
                continue
            summary.setdefault(rel["tag_name"], {"overwritten": [], "sha256sums_updated": True})
            _finish_tag(rel["tag_name"], rel, assets)

    print("SUMMARY_JSON=" + json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
