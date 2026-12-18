# -*- coding: utf-8 -*-
"""把更新流程修复应用到指定版本的源码目录。

用法:
    python apply_fixes.py <src_dir> --fixed-dir <main_checkout> --version <tag>

- v1.35.1: 直接用 main 分支已修复的 main.py / pcl_updater.py 覆盖。
- 旧版本: 拷贝 main 分支的 pcl_updater.py，并把 main.py 中更新相关的
  UpdateDownloadThread.run / PCLDownloader._apply_update /
  PCLDownloader._start_update_download / PCLDownloader._check_updates /
  DownloadManager.finish / DownloadManager._on_thread_finished 替换为修复版，
  同时修正 _segment_download 的分片续传判断，并替换为平台感知的
  _pick_release_asset（避免 macOS/Linux 误选其他平台资产）。
"""
from __future__ import annotations

import argparse
import ast
import shutil
import sys
from pathlib import Path


# ---------------------------------------------------------------- 修复模板

PICK_ASSET_TEMPLATE = '''def _pick_release_asset(assets):
    """从 GitHub Release 资产列表里挑出当前平台的更新包。

    规则（从严到宽，命中即返回）：
      1. 文件名以 UPDATE_ASSET_PREFIX 开头，排除源码包
      2. 必须匹配当前平台（win / mac / linux 关键词），并排除其他平台资产；
         Windows 只认 .exe，macOS 认 .zip/.dmg/.pkg/.app，Linux 认含 linux 的
         可执行文件（优先不带 .tar.gz/.zip 的裸二进制）
      3. 固定文件名资产优先；多个候选时优先带 sha256 digest 的

    旧实现只按后缀白名单筛选，macOS 的 .zip 不在白名单里，导致没有固定名资产
    的 Release 会按资产列表顺序误选 Linux 二进制（或 Windows 的 .exe）。
    返回 (download_url, sha256_hex) 或 ("", "")。
    """
    plat = "win" if IS_WIN else "mac" if IS_MAC else "linux"
    plat_tokens = {
        "win": ("win", "windows"),
        "mac": ("mac", "macos", "osx", "darwin"),
        "linux": ("linux",),
    }[plat]
    other_tokens = {
        "win": ("mac", "macos", "osx", "darwin", "linux"),
        "mac": ("win", "windows", "linux"),
        "linux": ("win", "windows", "mac", "macos", "osx", "darwin"),
    }[plat]
    suffixes = {
        "win": (".exe",),
        "mac": (".zip", ".dmg", ".pkg", ".app"),
        "linux": (),
    }[plat]
    preferred_name = {
        "win": "pcldownloader.exe",
        "mac": "pcldownloader-macos.zip",
        "linux": "pcldownloader-linux",
    }[plat]
    preferred_item = ("", "")
    suffix_ok, plat_ok, suffix_weak = [], [], []
    for a in assets or []:
        aname = str(a.get("name", "") or "")
        low = aname.lower()
        if not low:
            continue
        # 硬排除 GitHub 自动生成的源码包与手工上传的源码包
        if low.startswith("source code") or "source" in low or low.startswith("src"):
            continue
        if not low.startswith(UPDATE_ASSET_PREFIX):
            continue
        has_plat = any(t in low for t in plat_tokens)
        has_other = any(t in low for t in other_tokens)
        if has_other and not has_plat:
            continue
        if plat != "win" and low.endswith(".exe"):
            # .exe 永远是 Windows 程序，macOS/Linux 不能拿它当更新包
            continue
        if plat == "win" and low.endswith((".zip", ".tar.gz", ".dmg", ".pkg")):
            continue
        digest = str(a.get("digest") or "")
        sha = ""
        if digest.lower().startswith("sha256:"):
            sha = digest.split(":", 1)[1].strip().lower()
        url = a.get("browser_download_url") or ""
        if not url:
            continue
        item = (url, sha)
        if low == preferred_name and not preferred_item[0]:
            preferred_item = item
        is_archive = low.endswith((".tar.gz", ".zip"))
        if any(low.endswith(s) for s in suffixes):
            suffix_ok.append(item)
        elif has_plat and not is_archive:
            plat_ok.append(item)
        else:
            suffix_weak.append(item)
    # 固定名资产最优先（内容与版本名资产一致，仅文件名不同）
    if preferred_item[0]:
        return preferred_item
    # 先选带校验的；都带校验则取第一个
    for bucket in (suffix_ok, plat_ok, suffix_weak):
        if not bucket:
            continue
        verified = [x for x in bucket if x[1]]
        return verified[0] if verified else bucket[0]
    return "", ""
'''

APPLY_UPDATE_TEMPLATE = '''    def _apply_update(self, new_exe, expected_sha256="", new_version=""):
        """等本进程退出后，用新版 exe 原地覆盖当前 exe，然后重启。

        修复点：
        - 清理旧残留时跳过本次新包（旧实现用 PCLDownloader_new* 通配会把新包删掉，
          导致后续 copy 源文件不存在、更新必然失败）；
        - 批处理由 pcl_updater 生成：% 转义、非 ASCII 路径切 UTF-8 代码页、
          含元字符路径改用相对文件名启动、失败不删除新包并保留回滚；
        - 启动前再次校验 SHA256，坏包直接删除。
        """
        if not getattr(sys, "frozen", False):
            QMessageBox.information(self, "更新", "源码模式下不自动替换，请重新打包后分发。")
            return
        if not IS_WIN:
            QMessageBox.information(
                self, "更新",
                "当前平台暂不支持自动覆盖替换，新版本已下载到更新目录，请手动替换后重启。")
            return
        current = Path(sys.executable).resolve()
        new = Path(new_exe).resolve()
        expected_sha256 = str(expected_sha256 or "").strip().lower()
        if not new.exists():
            QMessageBox.warning(self, "更新", "新版文件不存在，请重新下载。")
            return
        if expected_sha256:
            try:
                actual = _pcl_updater.sha256_file(new)
            except OSError as e:
                QMessageBox.warning(self, "更新", f"无法校验更新包：{str(e)[:120]}")
                return
            if actual != expected_sha256:
                try:
                    new.unlink()
                except OSError:
                    pass
                QMessageBox.warning(self, "更新", "更新包校验失败，已停止替换。请重新下载。")
                return

        pid = os.getpid()
        UPDATE_DIR.mkdir(parents=True, exist_ok=True)
        bat = UPDATE_DIR / "apply_update.bat"
        log = UPDATE_DIR / "apply_update.log"
        try:
            # 清理上一轮残留，但绝不能删除本次刚下载完成的新包。
            new_resolved = new.resolve()
            for stale in UPDATE_DIR.glob("PCLDownloader_new*"):
                try:
                    if stale.resolve() == new_resolved:
                        continue
                    if stale.is_dir():
                        shutil.rmtree(stale, ignore_errors=True)
                    else:
                        stale.unlink()
                except Exception:
                    pass

            content = _pcl_updater.build_windows_update_bat(
                new_exe=new,
                current_exe=current,
                update_dir=UPDATE_DIR,
                pid=pid,
                marker_path=None,
            )
            try:
                content.encode("ascii")
                bat.write_text(content, encoding="ascii")
            except UnicodeEncodeError:
                bat.write_text(content, encoding="utf-8")
            _pcl_updater.launch_windows_updater(bat)
        except Exception as e:
            QMessageBox.warning(self, "更新", f"启动更新程序失败：{str(e)[:160]}")
            return
        self.close()
'''

CHECK_UPDATES_TEMPLATE = '''    def _check_updates(self, auto=False):
        """查询 GitHub 最新 Release；auto=True 为启动后静默检查，失败不弹窗。"""
        repo = str(CONFIG.get("update_repo", "") or "").strip()
        self._stop_thread("update_check_thread")
        self.update_check_thread = None
        if not repo:
            self._set_update_status("未配置更新仓库")
            if not auto:
                QMessageBox.information(self, "检查更新", "请先在下方填写 GitHub 仓库（owner/name）。")
            return
        self._set_update_status("正在检查更新…")
        th = UpdateCheckThread(repo, APP_VERSION, self)
        self.update_check_thread = th

        def _stale():
            # 已被新一次检查替换掉的旧线程，即使还有排队的信号也直接忽略
            return getattr(self, "update_check_thread", None) is not th

        def _available(info):
            if _stale():
                return
            self._update_info = info
            self._set_update_status(f"发现新版本 v{info['version']}")
            self._prompt_update(info)

        def _latest():
            if _stale():
                return
            self._set_update_status("✓ 当前已是最新版本")

        def _fail(msg):
            if _stale():
                return
            self._set_update_status("✗ " + msg)
            if not auto:
                QMessageBox.warning(self, "检查更新", msg)

        th.available.connect(_available)
        th.up_to_date.connect(_latest)
        th.failed.connect(_fail)
        th.start()
'''

START_UPDATE_DOWNLOAD_TEMPLATE = '''    def _start_update_download(self):
        info = self._update_info
        if not info or not info.get("url"):
            QMessageBox.warning(self, "更新", "未在 Release 中找到当前平台可下载的安装包。")
            return
        if getattr(self, "_closing", False):
            return
        old = getattr(self, "update_download_thread", None)
        if old is not None:
            # 先让旧线程收尾，避免两个下载线程同时写同一个 PCLDownloader_new.* /
            # .parts，导致更新包损坏或旧线程的完成信号误触发替换。
            self._stop_thread("update_download_thread")
            self.update_download_thread = None
            if old.isRunning():
                try:
                    still_running = not old.wait(3000)
                except Exception:
                    still_running = False
                if still_running:
                    self._set_update_status("上一轮更新下载正在停止，请稍后重试")
                    return
        sha = str(info.get("sha256") or "").strip().lower()
        version = str(info.get("version") or "").strip()
        self._set_update_status("正在下载新版本…")
        th = UpdateDownloadThread(info["url"], self, expected_sha256=sha)
        self.update_download_thread = th

        def _stale():
            return getattr(self, "update_download_thread", None) is not th

        def _prog(text, pct):
            if _stale():
                return
            self._set_update_status(text)
            try:
                self.download_progress_bar.setValue(pct)
            except Exception:
                pass

        def _done(path):
            if _stale():
                return
            self._apply_update(path, expected_sha256=sha, new_version=version)

        def _fail(msg):
            if _stale():
                return
            self._set_update_status("✗ " + msg)
            QMessageBox.warning(self, "更新", msg)

        th.progress.connect(_prog)
        th.done.connect(_done)
        th.failed.connect(_fail)
        th.start()
'''

FINISH_TEMPLATE = '''    def finish(self, tid, ok, msg=""):
        with self._lock:
            t = self._tasks.get(tid)
            if t is None or t.status in ("done", "error", "cancelled"):
                return
            t.finished_at = time.time()
            # 用户已点击停止（或线程被外部中断）时，即使下载函数刚好返回成功，
            # 也必须按取消收尾，不能把状态改成 done 并继续应用更新。
            if ok and (t.cancel_flag or t.status == "stopping"):
                ok = False
            if not ok:
                if t.cancel_flag or t.status == "stopping":
                    t.status = "cancelled"
                    if t.cleanup_on_cancel:
                        self._cleanup_temp(t)
                else:
                    t.status = "error"
                    t.error = msg or "下载失败"
            else:
                t.status = "done"
                t.speed = 0.0
        self.task_changed.emit(tid)
        self._emit_overall()
'''

ON_THREAD_FINISHED_TEMPLATE = '''    def _on_thread_finished(self, tid):
        """外部 QThread 结束的兜底：若任务仍未收尾，按取消/中断处理。"""
        with self._lock:
            t = self._tasks.get(tid)
            if t is None or t.status in ("done", "error", "cancelled"):
                return
            cancelled = t.cancel_flag or t.status == "stopping"
        # 线程没有显式 finish 就结束，说明是异常退出/中断，绝不能按成功（done）收尾。
        self.finish(tid, False, "已停止" if cancelled else "下载中断")
'''

RUN_DM_TEMPLATE = '''    def run(self):
        tid = None
        dm = None
        try:
            UPDATE_DIR.mkdir(parents=True, exist_ok=True)
            dest = UPDATE_DIR / f"PCLDownloader_new{UPDATE_BIN_SUFFIX}"

            def _discard_bad():
                # 校验失败时连同分片/单文件临时块一起清掉，避免损坏分片被反复续传复用
                import shutil as _shutil
                for _x in (dest,
                           dest.with_name(dest.name + ".part"),
                           dest.with_name(dest.name + ".parts")):
                    try:
                        if _x.is_dir():
                            _shutil.rmtree(_x, ignore_errors=True)
                        elif _x.exists():
                            _x.unlink()
                    except Exception:
                        pass

            # 删除上次残留，避免 fast_download 的幂等逻辑跳过无效旧文件
            try:
                if dest.exists():
                    dest.unlink()
            except Exception:
                pass

            dm = download_manager()
            tid = dm.begin("新版本更新包", dest=dest, kind="更新",
                           interrupt=lambda: self.requestInterruption(), thread=self)

            def _cb(done_bytes, total_bytes):
                dm.report(tid, done=done_bytes, total=total_bytes)
                pct = int(done_bytes * 100 / total_bytes) if total_bytes else 0
                self.progress.emit("正在下载新版本…", max(0, min(100, pct)))

            def _fail(msg, discard=False):
                if discard:
                    _discard_bad()
                dm.finish(tid, False, msg)
                self.failed.emit(msg)

            # GitHub 资产国内易被限速，优先走加速代理，再回退直连
            if "/releases/download/" in self.url:
                urls = ["https://ghfast.top/" + self.url,
                        "https://gh-proxy.com/" + self.url,
                        "https://ghproxy.net/" + self.url,
                        self.url]
            else:
                urls = [self.url]
            ok = fast_download(urls, dest, timeout=120,
                               on_progress=_cb,
                               cancel_check=lambda: dm.check(
                                   tid, extra=self.isInterruptionRequested))
            if dm.is_cancelled(tid) or self.isInterruptionRequested():
                _discard_bad()
                dm.finish(tid, False, "已停止")
                self.progress.emit("已停止下载更新", 0)
                return
            if not ok:
                dm.finish(tid, False, "更新包下载失败")
                self.failed.emit("新版下载失败，请检查网络后重试")
                return
            if not dest.exists() or dest.stat().st_size < 1_000_000:
                _fail("下载文件不完整，请重试", discard=True)
                return
            # 文件类型校验：确认下到的确实是本平台可执行文件，而不是源码包/错误页面。
            if not _is_expected_binary(dest):
                _fail(
                    "下载的文件不是有效的程序包（可能是源码包或错误内容），已删除并停止更新",
                    discard=True)
                return
            # SHA256 完整性校验：防止下载被劫持/截断/加速代理返回错误内容
            if self.expected_sha256:
                self.progress.emit("正在校验文件完整性…", 100)
                h = hashlib.sha256()
                try:
                    with open(dest, "rb") as f:
                        for chunk in iter(lambda: f.read(1024 * 1024), b""):
                            h.update(chunk)
                except Exception as e:
                    _fail("校验文件失败：" + str(e)[:120], discard=True)
                    return
                actual = h.hexdigest()
                if actual != self.expected_sha256:
                    _fail(
                        "文件校验失败，可能下载不完整或被篡改，已删除并停止更新"
                        f"（期望 {self.expected_sha256[:12]}… 实际 {actual[:12]}…）",
                        discard=True)
                    return
            # 校验大文件期间用户仍可能点停止；再次确认后再把任务标记为完成。
            if dm.is_cancelled(tid) or self.isInterruptionRequested():
                _discard_bad()
                dm.finish(tid, False, "已停止")
                self.progress.emit("已停止下载更新", 0)
                return
            # 只有全部校验通过才标记为已完成，失败时下载中心应显示错误而不是“已完成”。
            dm.finish(tid, True, "更新包下载完成")
            self.done.emit(str(dest))
        except Exception as e:
            msg = {ERR_EXPR}
            if dm is not None and tid is not None:
                try:
                    dm.finish(tid, False, msg)
                except Exception:
                    pass
            self.failed.emit(msg)
'''

RUN_NODM_TEMPLATE = '''    def run(self):
        try:
            UPDATE_DIR.mkdir(parents=True, exist_ok=True)
            dest = UPDATE_DIR / f"PCLDownloader_new{UPDATE_BIN_SUFFIX}"

            def _discard_bad():
                import shutil as _shutil
                for _x in (dest,
                           dest.with_name(dest.name + ".part"),
                           dest.with_name(dest.name + ".parts")):
                    try:
                        if _x.is_dir():
                            _shutil.rmtree(_x, ignore_errors=True)
                        elif _x.exists():
                            _x.unlink()
                    except Exception:
                        pass

            # 删除上次残留，避免 fast_download 的幂等逻辑跳过无效旧文件
            try:
                if dest.exists():
                    dest.unlink()
            except Exception:
                pass

            def _cb(done_bytes, total_bytes):
                pct = int(done_bytes * 100 / total_bytes) if total_bytes else 0
                self.progress.emit("正在下载新版本…", max(0, min(100, pct)))

            # GitHub 资产国内易被限速，优先走加速代理，再回退直连
            if "/releases/download/" in self.url:
                urls = ["https://ghfast.top/" + self.url,
                        "https://gh-proxy.com/" + self.url,
                        "https://ghproxy.net/" + self.url,
                        self.url]
            else:
                urls = [self.url]
            ok = fast_download(urls, dest, timeout=120,
                               on_progress=_cb,
                               cancel_check=lambda: self.isInterruptionRequested())
            if self.isInterruptionRequested():
                _discard_bad()
                self.failed.emit("已停止下载更新")
                return
            if not ok:
                self.failed.emit("新版下载失败，请检查网络后重试")
                return
            if not dest.exists() or dest.stat().st_size < 1_000_000:
                _discard_bad()
                self.failed.emit("下载文件不完整，请重试")
                return
            # 文件类型校验：确认下到的确实是本平台可执行文件，而不是源码包/错误页面。
            if not _is_expected_binary(dest):
                _discard_bad()
                self.failed.emit(
                    "下载的文件不是有效的程序包（可能是源码包或错误内容），已删除并停止更新")
                return
            # SHA256 完整性校验：防止下载被劫持/截断/加速代理返回错误内容
            if self.expected_sha256:
                self.progress.emit("正在校验文件完整性…", 100)
                h = hashlib.sha256()
                try:
                    with open(dest, "rb") as f:
                        for chunk in iter(lambda: f.read(1024 * 1024), b""):
                            h.update(chunk)
                except Exception as e:
                    _discard_bad()
                    self.failed.emit("校验文件失败：" + str(e)[:120])
                    return
                actual = h.hexdigest()
                if actual != self.expected_sha256:
                    _discard_bad()
                    self.failed.emit(
                        "文件校验失败，可能下载不完整或被篡改，已删除并停止更新"
                        f"（期望 {self.expected_sha256[:12]}… 实际 {actual[:12]}…）")
                    return
            if self.isInterruptionRequested():
                _discard_bad()
                self.failed.emit("已停止下载更新")
                return
            self.done.emit(str(dest))
        except Exception as e:
            self.failed.emit({ERR_EXPR})
'''


def _find_node(tree: ast.AST, cls_name: str | None, func_name: str):
    for node in tree.body:
        if cls_name is None:
            if isinstance(node, ast.FunctionDef) and node.name == func_name:
                return node
        elif isinstance(node, ast.ClassDef) and node.name == cls_name:
            for sub in node.body:
                if isinstance(sub, ast.FunctionDef) and sub.name == func_name:
                    return sub
    raise LookupError(f"not found: {cls_name}.{func_name}")


def replace_func(src: str, cls_name: str | None, func_name: str, new_text: str) -> str:
    tree = ast.parse(src)
    node = _find_node(tree, cls_name, func_name)
    lines = src.splitlines(keepends=True)
    start = node.lineno - 1
    end = node.end_lineno
    new_lines = new_text.splitlines(keepends=True)
    if not new_lines[-1].endswith("\n"):
        new_lines[-1] += "\n"
    lines[start:end] = new_lines
    return "".join(lines)


def patch_main(src: str) -> str:
    has_dm = "class DownloadManager" in src
    has_friendly = "def friendly_error" in src
    err_expr = 'friendly_error(e, "更新下载失败")' if has_friendly else '"更新下载失败：" + str(e)[:160]'

    # 1) import pcl_updater
    if "import pcl_updater as _pcl_updater" not in src:
        anchor = "from pathlib import Path\n"
        if anchor not in src:
            raise RuntimeError("anchor import not found")
        src = src.replace(anchor, anchor + "import pcl_updater as _pcl_updater\n", 1)

    # 2) UpdateDownloadThread.run
    run_tpl = (RUN_DM_TEMPLATE if has_dm else RUN_NODM_TEMPLATE).replace("{ERR_EXPR}", err_expr)
    src = replace_func(src, "UpdateDownloadThread", "run", run_tpl)

    # 2.5) 平台感知的 Release 资产选择（旧实现会在 macOS/Linux 选错平台资产）
    src = replace_func(src, None, "_pick_release_asset", PICK_ASSET_TEMPLATE)

    # 3) PCLDownloader methods
    src = replace_func(src, "PCLDownloader", "_apply_update", APPLY_UPDATE_TEMPLATE)
    src = replace_func(src, "PCLDownloader", "_check_updates", CHECK_UPDATES_TEMPLATE)
    src = replace_func(src, "PCLDownloader", "_start_update_download", START_UPDATE_DOWNLOAD_TEMPLATE)

    # 4) DownloadManager fixes
    if has_dm:
        src = replace_func(src, "DownloadManager", "finish", FINISH_TEMPLATE)
        src = replace_func(src, "DownloadManager", "_on_thread_finished", ON_THREAD_FINISHED_TEMPLATE)

    # 5) _segment_download worker 续传判断修复
    old_block = (
        "        if have >= want:\n"
        "            with lock:\n"
        '                state["bytes"] += want\n'
        '                state["done"] += 1\n'
        "            return True\n"
    )
    new_block = (
        "        if have > want:\n"
        "            # 上次残留的分片比本次区间还长（例如更新包换了版本/大小），\n"
        "            # 不能当作“已完成分片”直接合并，否则合并体积不匹配会反复失败。\n"
        "            try:\n"
        "                pf.unlink()\n"
        "            except OSError:\n"
        "                pass\n"
        "            have = 0\n"
        "        if have == want:\n"
        "            with lock:\n"
        '                state["bytes"] += want\n'
        '                state["done"] += 1\n'
        "            return True\n"
    )
    if old_block not in src:
        raise RuntimeError("have>=want block not found")
    src = src.replace(old_block, new_block, 1)

    # 6) 服务器忽略 Range 返回 200 时，续传分片不能直接追加
    status_anchor = (
        "            if r.status_code not in (206, 200):\n"
        '                raise IOError(f"range {r.status_code}")\n'
        '            with open(pf, "ab") as f:\n'
    )
    guard = (
        "            if r.status_code not in (206, 200):\n"
        '                raise IOError(f"range {r.status_code}")\n'
        "            if r.status_code == 200 and have > 0:\n"
        "                # 服务器忽略 Range、返回的是整文件而非本片段区间；\n"
        "                # 追加会把全量数据拼到已有分片后造成错位/超长。丢弃坏分片并换源重试。\n"
        "                try:\n"
        "                    pf.unlink()\n"
        "                except Exception:\n"
        "                    pass\n"
        '                raise IOError("range ignored: full body on resume")\n'
        '            with open(pf, "ab") as f:\n'
    )
    if 'range ignored: full body on resume' not in src:
        if status_anchor not in src:
            raise RuntimeError("status anchor not found")
        src = src.replace(status_anchor, guard, 1)
    return src


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src_dir")
    ap.add_argument("--fixed-dir", required=True)
    ap.add_argument("--version", required=True)
    args = ap.parse_args()

    src = Path(args.src_dir).resolve()
    fixed = Path(args.fixed_dir).resolve()
    version = args.version.strip()

    if version == "v1.35.1":
        shutil.copy2(fixed / "main.py", src / "main.py")
        shutil.copy2(fixed / "pcl_updater.py", src / "pcl_updater.py")
        print(f"[{version}] copied fixed main.py + pcl_updater.py from main branch")
        return 0

    main_py = src / "main.py"
    text = main_py.read_text(encoding="utf-8")
    patched = patch_main(text)
    # 确认 APP_VERSION 没被改
    if 'APP_VERSION = "' not in patched:
        raise RuntimeError("APP_VERSION lost")
    main_py.write_text(patched, encoding="utf-8")
    shutil.copy2(fixed / "pcl_updater.py", src / "pcl_updater.py")
    print(f"[{version}] patched main.py, copied pcl_updater.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
