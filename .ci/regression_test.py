# -*- coding: utf-8 -*-
"""修复版 v1.35.1 发布后回归测试（桩环境，不依赖 PySide6/网络）。

覆盖：
  1. pcl_updater：批处理生成（ASCII / UTF-8 / % 转义 / 无 taskkill）、断点标记读写、启动方式
  2. _apply_update：正常 / SHA 不匹配 / 新包缺失 / 纯 ASCII 路径
  3. _schedule_pending_update_recovery 与 _resume_auto_update_check：断点恢复各边界
  4. DownloadManager.finish / _on_thread_finished
  5. UpdateDownloadThread.run：校验顺序、失败清理、取消优先
  6. _segment_download：分片续传（超长脏分片重置、精确完成跳过、200 忽略 Range、短读失败、取消）
"""
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from test_patched import install_stubs  # noqa: E402

PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  PASS {name}")
    else:
        FAIL.append((name, detail))
        print(f"  FAIL {name}: {detail}")


def load_fixed():
    install_stubs()
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    spec = importlib.util.spec_from_file_location("fixed_main", str(HERE / "fixed_main.py"))
    m = importlib.util.module_from_spec(spec)
    sys.modules["fixed_main"] = m
    spec.loader.exec_module(m)
    return m


class Recorder:
    def __init__(self):
        self.calls = []

    def emit(self, *a):
        self.calls.append(a)

    def connect(self, *a, **k):
        pass


# ---------------------------------------------------------------- 1. pcl_updater
def test_pcl_updater(mod):
    import pcl_updater as pu
    print("\n[1] pcl_updater")
    tmp = Path(tempfile.mkdtemp(prefix="pclu_"))
    try:
        # ASCII 路径：不切 65001，% 转义，无 taskkill
        new = tmp / "100%dir" / "PCLDownloader_new.exe"
        cur = tmp / "100%dir" / "PCLDownloader.exe"
        new.parent.mkdir(parents=True, exist_ok=True)
        cur.write_bytes(b"MZ old")
        new.write_bytes(b"MZ new")
        bat = pu.build_windows_update_bat(new_exe=new, current_exe=cur, update_dir=tmp / "upd", pid=123)
        check("ascii bat: chcp 437", "chcp 437" in bat and "chcp 65001" not in bat)
        check("ascii bat: %% escaped", "100%%dir" in bat)
        check("bat: no taskkill", "taskkill" not in bat.lower())
        check("bat: copies from NEW to CUR", 'copy /Y "%NEW%" "%CUR%"' in bat)

        # 中文路径：追加 chcp 65001
        cn_dir = tmp / "用户 目录 100% & (x) ^"
        cn_dir.mkdir(parents=True, exist_ok=True)
        cn_cur = cn_dir / "PCLDownloader.exe"
        cn_new = cn_dir / "PCLDownloader_new.exe"
        cn_cur.write_bytes(b"MZ old")
        cn_new.write_bytes(b"MZ new")
        bat2 = pu.build_windows_update_bat(new_exe=cn_new, current_exe=cn_cur, update_dir=tmp / "更新 目录", pid=456)
        check("non-ascii bat: chcp 65001 after 437",
              "chcp 437" in bat2 and "chcp 65001" in bat2 and bat2.index("chcp 65001") > bat2.index("chcp 437"))
        check("non-ascii bat: chinese path kept", "用户 目录" in bat2 and "更新 目录" in bat2)
        check("non-ascii bat: %% escaped", "100%%" in bat2)

        # cur_name 里含 % 也要转义，避免 ren 目标与 %CUR%.old 不一致
        pct_cur = tmp / "pct" / "PCL 100% Loader.exe"
        pct_cur.parent.mkdir(parents=True, exist_ok=True)
        pct_cur.write_bytes(b"MZ")
        bat3 = pu.build_windows_update_bat(new_exe=pct_cur.with_name("new.exe"), current_exe=pct_cur,
                                           update_dir=tmp / "u", pid=1)
        check("cur_name: % escaped", "PCL 100%% Loader.exe" in bat3 and "PCL 100% Loader.exe" not in bat3.replace("%%", ""))

        # 原子写标记 + dismissed + clear + files_identical
        upd = tmp / "upd"
        marker = pu.write_pending_update(upd, new, "ABC123", "1.35.1")
        data = pu.read_pending_update(upd)
        check("pending marker written", data and data["sha256"] == "abc123" and data["version"] == "1.35.1"
              and data["dismissed"] is False and Path(data["path"]) == new.resolve())
        check("atomic tmp cleaned", not (upd / "update_pending.json.tmp").exists())
        pu.mark_pending_dismissed(upd)
        check("mark dismissed", pu.read_pending_update(upd).get("dismissed") is True)
        pu.clear_pending_update(upd)
        check("clear marker", pu.read_pending_update(upd) is None and not marker.exists())
        (upd / "update_pending.json").write_text("{broken json", encoding="utf-8")
        check("corrupt marker returns None", pu.read_pending_update(upd) is None)
        check("corrupt marker cleaned", not (upd / "update_pending.json").exists())
        check("files_identical same", pu.files_identical(new, new) is True)
        check("files_identical diff", pu.files_identical(new, cur) is False)

        # launch_windows_updater：普通路径用绝对路径，特殊字符目录用相对文件名
        launched = {}

        class FakePopen:
            def __init__(self, args, **kw):
                launched["args"] = args
                launched["cwd"] = kw.get("cwd")
                launched["flags"] = kw.get("creationflags")

        orig = subprocess.Popen
        subprocess.Popen = FakePopen
        try:
            normal_dir = tmp / "normal"
            normal_dir.mkdir()
            nb = normal_dir / "apply_update.bat"
            nb.write_text("@echo off\n", encoding="ascii")
            mode = pu.launch_windows_updater(nb)
            check("launch normal: abs path", launched["args"] == ["cmd", "/c", str(nb)] and launched["cwd"] == str(normal_dir))
            flags = launched.get("flags") or 0
            check("launch flags: no DETACHED_PROCESS",
                  (flags & pu.DETACHED_PROCESS) == 0 and (flags & pu.CREATE_NO_WINDOW) and (flags & pu.CREATE_BREAKAWAY_FROM_JOB),
                  f"flags=0x{flags:08x}")

            sp_dir = tmp / "A & B (x) ^ C"
            sp_dir.mkdir()
            sb = sp_dir / "apply_update.bat"
            sb.write_text("@echo off\n", encoding="ascii")
            mode2 = pu.launch_windows_updater(sb)
            check("launch special: relative name", launched["args"] == ["cmd", "/c", "apply_update.bat"]
                  and launched["cwd"] == str(sp_dir), f"args={launched.get('args')} cwd={launched.get('cwd')}")
        finally:
            subprocess.Popen = orig
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 2. _apply_update
class FakeMsgBox:
    def __init__(self):
        self.events = []

    def warning(self, *a, **k):
        self.events.append(("warning", a[1] if len(a) > 1 else ""))

    def information(self, *a, **k):
        self.events.append(("info", a[1] if len(a) > 1 else ""))


def test_apply_update(mod):
    print("\n[2] _apply_update")
    orig_mb = mod.QMessageBox
    orig_popen = subprocess.Popen
    orig_launch = mod.launch_windows_updater
    try:
        # 2.1 正常：中文+特殊字符路径
        tmp = Path(tempfile.mkdtemp(prefix="pclau_"))
        install = tmp / "安装 & (x) ^ 100% 目录"
        install.mkdir()
        cur = install / "PCLDownloader.exe"
        cur.write_bytes(b"MZ old")
        upd = tmp / "upd 100%"
        upd.mkdir()
        new = upd / "PCLDownloader_new.exe"
        payload = b"MZ" + b"x" * 5000
        new.write_bytes(payload)
        (upd / "PCLDownloader_new.exe.part").write_bytes(b"junk")
        (upd / "PCLDownloader_new.exe.parts").mkdir()
        (upd / "PCLDownloader_new.exe.parts" / "0.part").write_bytes(b"junk")

        mod.UPDATE_DIR = upd
        mod.IS_WIN = True
        mod.sys.frozen = True
        mod.sys.executable = str(cur)
        mod.QMessageBox = FakeMsgBox()
        launched = {}

        class FakePopen:
            def __init__(self, args, **kw):
                launched["args"] = args
                launched["cwd"] = kw.get("cwd")

        subprocess.Popen = FakePopen
        mod.launch_windows_updater = orig_launch
        closed = {"v": False}

        class FakeSelf:
            def close(self):
                closed["v"] = True

        sha = hashlib.sha256(payload).hexdigest()
        mod.PCLDownloader._apply_update(FakeSelf(), str(new), sha.upper(), " 1.35.2 ")
        check("apply ok: new kept", new.exists() and new.read_bytes() == payload)
        check("apply ok: .part/.parts cleaned",
              not (upd / "PCLDownloader_new.exe.part").exists() and not (upd / "PCLDownloader_new.exe.parts").exists())
        bat = upd / "apply_update.bat"
        text = bat.read_bytes().decode("utf-8") if bat.exists() else ""
        check("apply ok: bat utf-8 + chcp 65001", "chcp 65001" in text)
        check("apply ok: bat %% escaped", "100%%" in text)
        check("apply ok: bat no taskkill", "taskkill" not in text.lower())
        check("apply ok: launched relative", launched.get("args", [None])[-1] == "apply_update.bat")
        mk = mod.read_pending_update(upd)
        check("apply ok: marker written with norm sha/version",
              mk and mk["sha256"] == sha and mk["version"] == "1.35.2")
        check("apply ok: closed", closed["v"] is True)
        check("apply ok: no warning", not mod.QMessageBox.events)

        # 2.2 SHA 不匹配：删除坏包 + 清标记 + 不启动 + 不关闭
        upd2 = tmp / "upd2"
        upd2.mkdir()
        new2 = upd2 / "PCLDownloader_new.exe"
        new2.write_bytes(payload)
        mod.UPDATE_DIR = upd2
        mod.QMessageBox = FakeMsgBox()
        launched.clear()
        closed["v"] = False
        mod.PCLDownloader._apply_update(FakeSelf(), str(new2), "0" * 64, "1.35.2")
        check("apply badsha: bad deleted", not new2.exists())
        check("apply badsha: marker cleared", mod.read_pending_update(upd2) is None)
        check("apply badsha: not launched", not launched)
        check("apply badsha: not closed", closed["v"] is False)
        check("apply badsha: warning shown", any(e[0] == "warning" for e in mod.QMessageBox.events))

        # 2.3 新包缺失：清标记 + 警告 + 不启动
        upd3 = tmp / "upd3"
        upd3.mkdir()
        mod.write_pending_update(upd3, upd3 / "ghost.exe", "a" * 64, "1.35.2")
        mod.UPDATE_DIR = upd3
        mod.QMessageBox = FakeMsgBox()
        launched.clear()
        mod.PCLDownloader._apply_update(FakeSelf(), str(upd3 / "ghost.exe"), "", "")
        check("apply missing: marker cleared", mod.read_pending_update(upd3) is None)
        check("apply missing: warning shown", any(e[0] == "warning" for e in mod.QMessageBox.events))
        check("apply missing: not launched", not launched)

        # 2.4 纯 ASCII 路径：bat 用 ascii 写、不切 65001
        asc = tmp / "ascii_install"
        asc.mkdir()
        acur = asc / "PCLDownloader.exe"
        acur.write_bytes(b"MZ old")
        aupd = tmp / "ascii_upd"
        aupd.mkdir()
        anew = aupd / "PCLDownloader_new.exe"
        anew.write_bytes(payload)
        mod.UPDATE_DIR = aupd
        mod.sys.executable = str(acur)
        mod.QMessageBox = FakeMsgBox()
        launched.clear()
        closed["v"] = False
        mod.PCLDownloader._apply_update(FakeSelf(), str(anew), "", "1.0")
        abat = aupd / "apply_update.bat"
        raw = abat.read_bytes()
        atext = raw.decode("ascii", "replace")
        check("apply ascii: ascii-encoded bat", "chcp 65001" not in atext and "chcp 437" in atext)
        check("apply ascii: launched", bool(launched))
        shutil.rmtree(tmp, ignore_errors=True)
    finally:
        mod.QMessageBox = orig_mb
        subprocess.Popen = orig_popen
        mod.launch_windows_updater = orig_launch


# ---------------------------------------------------------------- 3. pending recovery
class FakeRecoveryApp:
    def __init__(self, mod):
        self.mod = mod
        self._closing = False
        self.prompted = []
        self.resumed = 0

    def _prompt_pending_update(self, new_exe, marker):
        self.prompted.append((str(new_exe), dict(marker)))

    def _resume_auto_update_check(self):
        self.resumed += 1


def test_pending_recovery(mod):
    print("\n[3] pending recovery / auto check")
    tmp = Path(tempfile.mkdtemp(prefix="pclrec_"))
    orig_qtimer = mod.QTimer
    try:
        mod.IS_WIN = True
        mod.sys.frozen = True
        events = []

        class FakeQTimer:
            @staticmethod
            def singleShot(ms, fn):
                events.append(("singleShot", ms))
                if getattr(FakeQTimer, "run", False):
                    fn()

        mod.QTimer = FakeQTimer
        payload = b"MZ" + b"y" * 3000
        sha = hashlib.sha256(payload).hexdigest()

        def setup(name):
            upd = tmp / name
            upd.mkdir()
            cur = upd / "PCLDownloader.exe"
            cur.write_bytes(b"MZ old")
            new = upd / "PCLDownloader_new.exe"
            new.write_bytes(payload)
            mod.UPDATE_DIR = upd
            mod.sys.executable = str(cur)
            app = FakeRecoveryApp(mod)
            return upd, cur, new, app

        # 3.1 有效且未 dismissed → 只弹恢复提示，不自动检查
        FakeQTimer.run = True
        upd, cur, new, app = setup("a")
        mod.write_pending_update(upd, new, sha, "1.35.2")
        mod.PCLDownloader._schedule_pending_update_recovery(app)
        FakeQTimer.run = False
        check("recovery valid: prompt scheduled", len(app.prompted) == 1 and app.prompted[0][0] == str(new)
              and app.resumed == 0 and events and events[0][0] == "singleShot")

        # 3.2 dismissed → 不提示，但恢复自动检查
        events.clear()
        upd, cur, new, app = setup("b")
        mod.write_pending_update(upd, new, sha, "1.35.2")
        mod.mark_pending_dismissed(upd)
        mod.PCLDownloader._schedule_pending_update_recovery(app)
        check("recovery dismissed: no prompt", not app.prompted)
        check("recovery dismissed: auto check resumed", app.resumed == 1)
        check("recovery dismissed: marker kept", mod.read_pending_update(upd) is not None)

        # 3.3 新包缺失 → 清标记 + 恢复自动检查
        events.clear()
        upd, cur, new, app = setup("c")
        mod.write_pending_update(upd, new, sha, "1.35.2")
        new.unlink()
        mod.PCLDownloader._schedule_pending_update_recovery(app)
        check("recovery missing: marker cleared + resumed",
              mod.read_pending_update(upd) is None and app.resumed == 1 and not app.prompted)

        # 3.4 新包哈希不符 → 清标记 + 删坏包 + 恢复自动检查
        events.clear()
        upd, cur, new, app = setup("d")
        mod.write_pending_update(upd, new, "f" * 64, "1.35.2")
        mod.PCLDownloader._schedule_pending_update_recovery(app)
        check("recovery badsha: marker cleared + bad deleted + resumed",
              mod.read_pending_update(upd) is None and not new.exists() and app.resumed == 1 and not app.prompted)

        # 3.5 当前 exe 已与新包一致 → 清标记 + 删新包 + 恢复自动检查
        events.clear()
        upd, cur, new, app = setup("e")
        cur.write_bytes(payload)
        mod.write_pending_update(upd, new, sha, "1.35.2")
        mod.PCLDownloader._schedule_pending_update_recovery(app)
        check("recovery identical: marker cleared + new removed + resumed",
              mod.read_pending_update(upd) is None and not new.exists() and app.resumed == 1 and not app.prompted)

        # 3.6 无标记 → 什么也不做
        events.clear()
        upd, cur, new, app = setup("f")
        mod.PCLDownloader._schedule_pending_update_recovery(app)
        check("recovery none: no-op", app.resumed == 0 and not app.prompted and not events)

        # 3.6b 源码模式（非 frozen）遗留标记 → 不吞掉自动检查
        events.clear()
        upd, cur, new, app = setup("g")
        mod.write_pending_update(upd, new, sha, "1.35.2")
        mod.sys.frozen = False
        mod.PCLDownloader._schedule_pending_update_recovery(app)
        mod.sys.frozen = True
        check("recovery non-frozen: auto check resumed", app.resumed == 1 and not app.prompted)

        # 3.7 _resume_auto_update_check 真实实现
        events.clear()
        FakeQTimer.run = False
        calls = []

        class FakeApp2:
            _closing = False

            def _check_updates(self, auto=False):
                calls.append(auto)

        app2 = FakeApp2()
        orig_conf = mod.CONFIG
        try:
            mod.CONFIG = {"update_repo": "owner/repo"}
            mod.PCLDownloader._resume_auto_update_check(app2)
            check("resume: scheduled when repo set", len(events) == 1 and events[0][0] == "singleShot")
            FakeQTimer.run = True
            events.clear()
            mod.PCLDownloader._resume_auto_update_check(app2)
            check("resume: triggers silent auto check", calls == [True])

            events.clear()
            FakeQTimer.run = False
            mod.CONFIG = {"update_repo": ""}
            mod.PCLDownloader._resume_auto_update_check(app2)
            check("resume: skipped when repo empty", not events)

            mod.CONFIG = {"update_repo": "owner/repo"}
            app2._closing = True
            mod.PCLDownloader._resume_auto_update_check(app2)
            check("resume: skipped when closing", not events)
        finally:
            mod.CONFIG = orig_conf
            FakeQTimer.run = False
    finally:
        mod.QTimer = orig_qtimer
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 4. DownloadManager
def test_download_manager(mod):
    print("\n[4] DownloadManager")
    if not hasattr(mod, "DownloadManager"):
        check("DownloadManager exists", False)
        return

    def make_dm(task):
        dm = object.__new__(mod.DownloadManager)
        dm._lock = threading.RLock()
        dm.task_changed = types.SimpleNamespace(emit=lambda *a: None)
        dm._emit_overall = lambda: None
        dm.cleaned = []
        dm._cleanup_temp = lambda t: dm.cleaned.append(t)
        dm._tasks = {"t1": task}
        return dm

    t = types.SimpleNamespace(status="stopping", cancel_flag=True, cleanup_on_cancel=True,
                              finished_at=0, error="", speed=1.0, done=0)
    dm = make_dm(t)
    dm.finish("t1", True, "ok")
    check("finish cancel priority", t.status == "cancelled" and len(dm.cleaned) == 1)

    t = types.SimpleNamespace(status="downloading", cancel_flag=True, cleanup_on_cancel=False,
                              finished_at=0, error="", speed=1.0, done=0)
    dm = make_dm(t)
    dm.finish("t1", True, "ok")
    check("finish cancel_flag priority", t.status == "cancelled")

    t = types.SimpleNamespace(status="downloading", cancel_flag=False, cleanup_on_cancel=False,
                              finished_at=0, error="", speed=1.0, done=0)
    dm = make_dm(t)
    dm.finish("t1", True, "ok")
    check("finish normal success", t.status == "done" and t.speed == 0.0)

    t = types.SimpleNamespace(status="downloading", cancel_flag=False, cleanup_on_cancel=False,
                              finished_at=0, error="", speed=1.0, done=0)
    dm = make_dm(t)
    dm.finish("t1", False, "boom")
    check("finish error msg", t.status == "error" and t.error == "boom")

    t = types.SimpleNamespace(status="downloading", cancel_flag=False, cleanup_on_cancel=False,
                              finished_at=0, error="", speed=1.0, done=0)
    dm = make_dm(t)
    dm._on_thread_finished("t1")
    check("thread finished w/o finish -> error not done", t.status == "error" and t.error == "下载中断")

    t = types.SimpleNamespace(status="stopping", cancel_flag=True, cleanup_on_cancel=False,
                              finished_at=0, error="", speed=1.0, done=0)
    dm = make_dm(t)
    dm._on_thread_finished("t1")
    check("thread finished cancelled -> cancelled", t.status == "cancelled")


# ---------------------------------------------------------------- 5. UpdateDownloadThread
class FakeDM:
    def __init__(self):
        self.calls = []
        self.cancelled = False
        self.events = []

    def begin(self, name, **kw):
        self.calls.append(("begin", name))
        self.events.append("begin")
        return "tid1"

    def report(self, tid, **kw):
        pass

    def check(self, tid, extra=None):
        return self.cancelled or bool(extra and extra())

    def is_cancelled(self, tid):
        return self.cancelled

    def finish(self, tid, ok, msg=""):
        self.calls.append(("finish", ok, msg))
        self.events.append(("finish", ok, msg))


class FakeThread:
    def __init__(self, url="https://example.com/releases/download/v1/x.exe", sha=""):
        self.url = url
        self.expected_sha256 = sha
        self.progress = Recorder()
        self.done = Recorder()
        self.failed = Recorder()
        self._interrupt = False

    def requestInterruption(self):
        self._interrupt = True

    def isInterruptionRequested(self):
        return self._interrupt


def run_download_thread(mod, th):
    mod.UpdateDownloadThread.run(th)


def test_update_download_thread(mod):
    print("\n[5] UpdateDownloadThread.run")
    tmp = Path(tempfile.mkdtemp(prefix="pclud_"))
    orig = (mod.UPDATE_DIR, mod.download_manager, mod.fast_download, mod._is_expected_binary,
            mod.UPDATE_BIN_SUFFIX, mod.clear_pending_update)
    try:
        mod.UPDATE_DIR = tmp / "upd"
        mod.UPDATE_BIN_SUFFIX = ".exe"
        mod._is_expected_binary = lambda p: True
        cleared = []
        mod.clear_pending_update = lambda d: cleared.append(Path(d))

        payload = b"MZ" + os.urandom(1_000_200)
        sha = hashlib.sha256(payload).hexdigest()

        def make_fast(writer=None, ok=True, raises=None):
            def fast_download(urls, dest, **kw):
                dm = mod.download_manager()
                dm.events.append("dl_start")
                if raises:
                    raise raises
                if writer:
                    writer(Path(dest))
                dm.events.append("dl_done")
                return ok
            return fast_download

        # 5.1 成功
        dm = FakeDM()
        mod.download_manager = lambda: dm
        mod.fast_download = make_fast(writer=lambda p: p.write_bytes(payload))
        th = FakeThread(sha=sha)
        run_download_thread(mod, th)
        fin = [c for c in dm.calls if c[0] == "finish"]
        check("udl ok: single finish True", fin == [("finish", True, "更新包下载完成")])
        check("udl ok: done emitted", len(th.done.calls) == 1 and th.done.calls[0][0].endswith("PCLDownloader_new.exe"))
        check("udl ok: no failed", not th.failed.calls)
        check("udl ok: finish after dl_done", dm.events.index(("finish", True, "更新包下载完成")) > dm.events.index("dl_done"))
        check("udl ok: pending marker cleared before download", cleared == [mod.UPDATE_DIR])
        check("udl ok: file kept", (mod.UPDATE_DIR / "PCLDownloader_new.exe").exists())

        # 5.2 文件过小
        dm = FakeDM()
        mod.download_manager = lambda: dm
        mod.fast_download = make_fast(writer=lambda p: p.write_bytes(b"MZ" + b"a" * 100))
        upd = mod.UPDATE_DIR
        (upd / "PCLDownloader_new.exe.part").write_bytes(b"junk")
        (upd / "PCLDownloader_new.exe.parts").mkdir()
        (upd / "PCLDownloader_new.exe.parts" / "0.part").write_bytes(b"junk")
        th = FakeThread(sha=sha)
        run_download_thread(mod, th)
        fin = [c for c in dm.calls if c[0] == "finish"]
        check("udl small: finish False", fin == [("finish", False, "下载文件不完整，请重试")])
        check("udl small: dest/.part/.parts discarded",
              not (upd / "PCLDownloader_new.exe").exists() and not (upd / "PCLDownloader_new.exe.part").exists()
              and not (upd / "PCLDownloader_new.exe.parts").exists())
        check("udl small: failed emitted + no done", len(th.failed.calls) == 1 and not th.done.calls)

        # 5.3 非可执行文件
        dm = FakeDM()
        mod.download_manager = lambda: dm
        mod._is_expected_binary = lambda p: False
        mod.fast_download = make_fast(writer=lambda p: p.write_bytes(payload))
        th = FakeThread(sha=sha)
        run_download_thread(mod, th)
        fin = [c for c in dm.calls if c[0] == "finish"]
        check("udl badbin: finish False + discarded", len(fin) == 1 and fin[0][1] is False
              and not (mod.UPDATE_DIR / "PCLDownloader_new.exe").exists() and len(th.failed.calls) == 1)

        # 5.4 SHA 不匹配
        dm = FakeDM()
        mod.download_manager = lambda: dm
        mod._is_expected_binary = lambda p: True
        mod.fast_download = make_fast(writer=lambda p: p.write_bytes(payload))
        th = FakeThread(sha="0" * 64)
        run_download_thread(mod, th)
        fin = [c for c in dm.calls if c[0] == "finish"]
        check("udl badsha: only finish False", len(fin) == 1 and fin[0][1] is False and "校验失败" in fin[0][2])
        check("udl badsha: discarded + failed", not (mod.UPDATE_DIR / "PCLDownloader_new.exe").exists()
              and len(th.failed.calls) == 1 and not th.done.calls)

        # 5.5 下载过程中取消（返回 False 且 cancelled=True）
        dm = FakeDM()
        mod.download_manager = lambda: dm

        def cancel_fast(urls, dest, **kw):
            dm.cancelled = True
            return False

        mod.fast_download = cancel_fast
        th = FakeThread(sha=sha)
        run_download_thread(mod, th)
        fin = [c for c in dm.calls if c[0] == "finish"]
        check("udl cancelled: finish False 已停止", fin == [("finish", False, "已停止")] and not th.done.calls)

        # 5.6 下载成功但校验前被取消
        dm = FakeDM()
        mod.download_manager = lambda: dm

        def ok_then_cancel(urls, dest, **kw):
            Path(dest).write_bytes(payload)
            dm.cancelled = True
            return True

        mod.fast_download = ok_then_cancel
        th = FakeThread(sha=sha)
        run_download_thread(mod, th)
        fin = [c for c in dm.calls if c[0] == "finish"]
        check("udl cancel after dl: finish False, no done",
              fin == [("finish", False, "已停止")] and not th.done.calls and not th.failed.calls)
        check("udl cancel after dl: dest discarded", not (mod.UPDATE_DIR / "PCLDownloader_new.exe").exists())

        # 5.7 下载抛异常
        dm = FakeDM()
        mod.download_manager = lambda: dm
        mod.fast_download = make_fast(raises=RuntimeError("net down"))
        th = FakeThread(sha=sha)
        run_download_thread(mod, th)
        fin = [c for c in dm.calls if c[0] == "finish"]
        check("udl exception: finish False + failed", len(fin) == 1 and fin[0][1] is False and len(th.failed.calls) == 1)
    finally:
        (mod.UPDATE_DIR, mod.download_manager, mod.fast_download, mod._is_expected_binary,
         mod.UPDATE_BIN_SUFFIX, mod.clear_pending_update) = orig
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 6. _segment_download
class FakeResp:
    def __init__(self, status, body, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}

    def iter_content(self, chunk):
        for i in range(0, len(self._body), chunk):
            yield self._body[i:i + chunk]

    def raise_for_status(self):
        if self.status_code >= 400:
            raise IOError(f"http {self.status_code}")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    def __init__(self, data, mode="normal", short_by=0):
        self.data = data
        self.mode = mode
        self.short_by = short_by
        self.ranges = []

    def get(self, url, stream=True, headers=None, timeout=None):
        rng = (headers or {}).get("Range")
        self.ranges.append(rng)
        if rng and self.mode != "ignore_range":
            a, b = rng.split("=")[1].split("-")
            a, b = int(a), int(b)
            body = self.data[a:b + 1]
            if self.short_by:
                body = body[:-self.short_by] if len(body) > self.short_by else b""
            return FakeResp(206, body)
        return FakeResp(200, self.data)


def test_segment_download(mod):
    print("\n[6] _segment_download")
    tmp = Path(tempfile.mkdtemp(prefix="pclseg_"))
    orig = (mod.HTTP_SESSION, mod._rate_throttle)
    try:
        mod._rate_throttle = lambda n: None
        size = 1_200_000
        data = os.urandom(size)
        dest = tmp / "pkg.bin"

        # 6.1 正常 4 分片
        sess = FakeSession(data)
        mod.HTTP_SESSION = sess
        ok = mod._segment_download("http://fake/x", dest, size, segments=4)
        check("seg normal: ok + content match", ok is True and dest.read_bytes() == data)
        check("seg normal: parts dir cleaned", not (tmp / "pkg.bin.parts").exists())
        check("seg normal: 4 range requests", len(sess.ranges) == 4 and all(r for r in sess.ranges))

        # 6.2 超长脏分片应被重置并重新下载（而不是当完成）
        dest2 = tmp / "pkg2.bin"
        part_dir = tmp / "pkg2.bin.parts"
        part_dir.mkdir()
        base = size // 4
        rem = size % 4
        # 分片 0 长度 base+1；写入超长脏数据
        want0 = base + (1 if 0 < rem else 0)
        (part_dir / "0.part").write_bytes(b"Z" * (want0 + 500))
        sess = FakeSession(data)
        mod.HTTP_SESSION = sess
        ok = mod._segment_download("http://fake/x", dest2, size, segments=4)
        check("seg oversize part: reset & redownload ok", ok is True and dest2.read_bytes() == data)
        check("seg oversize part: requested full seg0",
              any(r == f"bytes=0-{want0 - 1}" for r in sess.ranges), f"ranges={sess.ranges}")

        # 6.3 精确完整分片应跳过下载
        dest3 = tmp / "pkg3.bin"
        part_dir3 = tmp / "pkg3.bin.parts"
        part_dir3.mkdir()
        seg0_end = base + (1 if 0 < rem else 0) - 1
        (part_dir3 / "0.part").write_bytes(data[0:seg0_end + 1])
        sess = FakeSession(data)
        mod.HTTP_SESSION = sess
        ok = mod._segment_download("http://fake/x", dest3, size, segments=4)
        check("seg exact part: skipped + content match", ok is True and dest3.read_bytes() == data)
        check("seg exact part: seg0 not re-requested", len(sess.ranges) == 3, f"ranges={sess.ranges}")

        # 6.4 服务器忽略 Range 返回 200（已有部分分片）→ 失败且不拼接错位数据
        dest4 = tmp / "pkg4.bin"
        part_dir4 = tmp / "pkg4.bin.parts"
        part_dir4.mkdir()
        (part_dir4 / "0.part").write_bytes(b"Z" * 1000)
        sess = FakeSession(data, mode="ignore_range")
        mod.HTTP_SESSION = sess
        ok = mod._segment_download("http://fake/x", dest4, size, segments=4)
        check("seg 200 on resume: fails, no dest", ok is False and not dest4.exists())
        check("seg 200 on resume: bad part removed", not (part_dir4 / "0.part").exists())

        # 6.5 短读（返回字节不足）→ 失败并保留 parts 供续传
        dest5 = tmp / "pkg5.bin"
        sess = FakeSession(data, short_by=100)
        mod.HTTP_SESSION = sess
        ok = mod._segment_download("http://fake/x", dest5, size, segments=4)
        check("seg short read: fails, no dest", ok is False and not dest5.exists())
        check("seg short read: parts kept for resume", (tmp / "pkg5.bin.parts").is_dir())

        # 6.6 取消：抛 _Cancelled 或返回 False
        dest6 = tmp / "pkg6.bin"
        sess = FakeSession(data)
        mod.HTTP_SESSION = sess
        try:
            ok = mod._segment_download("http://fake/x", dest6, size, segments=4,
                                       cancel_check=lambda: True)
            res = ok
        except mod._Cancelled:
            res = "cancelled"
        check("seg cancel flag: not success", res is not True and not dest6.exists(), f"res={res}")
    finally:
        mod.HTTP_SESSION, mod._rate_throttle = orig
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 7. _pick_release_asset
def test_pick_release_asset(mod):
    print("\n[7] _pick_release_asset")
    latest_assets = [
        {"name": n, "browser_download_url": "https://x/" + n, "digest": ""}
        for n in ["PCLDownloader-linux", "PCLDownloader-macos.zip", "PCLDownloader-v1.35.1-linux",
                  "PCLDownloader-v1.35.1-macos.zip", "PCLDownloader-v1.35.1-windows.exe",
                  "PCLDownloader.exe", "PCLUpdateHelper.bat", "SHA256SUMS.txt",
                  "PCLDownloader-v1.35.1-source.zip"]
    ]
    old_assets = [
        {"name": n, "browser_download_url": "https://x/" + n, "digest": ""}
        for n in ["PCLDownloader-v1.28.0-linux", "PCLDownloader-v1.28.0-macos.zip",
                  "PCLDownloader.exe", "PCLDownloader-v1.28.0-source.zip"]
    ]
    win_only = [{"name": "PCLDownloader.exe", "browser_download_url": "https://x/PCLDownloader.exe", "digest": ""}]
    orig = (mod.IS_WIN, mod.IS_MAC, mod.IS_LINUX)
    try:
        def pick(plat, assets):
            mod.IS_WIN = plat == "win"
            mod.IS_MAC = plat == "mac"
            mod.IS_LINUX = plat == "linux"
            url, sha = mod._pick_release_asset(assets)
            return url.rsplit("/", 1)[-1] if url else ""

        check("pick win latest -> PCLDownloader.exe", pick("win", latest_assets) == "PCLDownloader.exe", pick("win", latest_assets))
        check("pick mac latest -> macos.zip", pick("mac", latest_assets) == "PCLDownloader-macos.zip", pick("mac", latest_assets))
        check("pick linux latest -> PCLDownloader-linux", pick("linux", latest_assets) == "PCLDownloader-linux", pick("linux", latest_assets))
        check("pick mac old -> versioned macos.zip", pick("mac", old_assets) == "PCLDownloader-v1.28.0-macos.zip", pick("mac", old_assets))
        check("pick linux old -> versioned linux", pick("linux", old_assets) == "PCLDownloader-v1.28.0-linux", pick("linux", old_assets))
        check("pick win old -> PCLDownloader.exe", pick("win", old_assets) == "PCLDownloader.exe", pick("win", old_assets))
        check("pick mac win-only -> empty", pick("mac", win_only) == "", pick("mac", win_only))
        check("pick linux win-only -> empty", pick("linux", win_only) == "", pick("linux", win_only))
        check("pick win win-only -> exe", pick("win", win_only) == "PCLDownloader.exe", pick("win", win_only))
        only_src = [{"name": "PCLDownloader-v1.35.1-source.zip", "browser_download_url": "https://x/s.zip", "digest": ""}]
        check("pick never source zip", pick("win", only_src) == "" and pick("mac", only_src) == "" and pick("linux", only_src) == "")
    finally:
        mod.IS_WIN, mod.IS_MAC, mod.IS_LINUX = orig


# ---------------------------------------------------------------- 8. _stream_download 416
class Resp416:
    status_code = 416
    headers = {}

    def iter_content(self, chunk):
        return iter(())

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_stream_416(mod):
    print("\n[8] _stream_download 416 retry")
    tmp = Path(tempfile.mkdtemp(prefix="pcl416_"))
    orig = (mod.HTTP_SESSION, mod._rate_throttle)
    try:
        mod._rate_throttle = lambda n: None
        data = os.urandom(500_000)
        dest = tmp / "pkg.bin"
        (tmp / "pkg.bin.part").write_bytes(b"Z" * 600_000)  # 比远端文件还大的脏断点

        class Sess:
            def __init__(self):
                self.ranges = []

            def get(self, url, stream=True, headers=None, timeout=None):
                rng = (headers or {}).get("Range")
                self.ranges.append(rng)
                if rng:
                    return Resp416()
                return FakeResp(200, data)

        sess = Sess()
        mod.HTTP_SESSION = sess
        ok = mod._stream_download("http://fake/x", dest, timeout=30)
        check("stream 416: retried without Range & ok", ok is True and dest.read_bytes() == data)
        check("stream 416: first Range then none",
              len(sess.ranges) == 2 and sess.ranges[0] and sess.ranges[1] is None, str(sess.ranges))
    finally:
        mod.HTTP_SESSION, mod._rate_throttle = orig
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 9. _segment_download 超长分片/合并清理
def test_segment_oversize(mod):
    print("\n[9] _segment_download oversize part")
    tmp = Path(tempfile.mkdtemp(prefix="pclover_"))
    orig = (mod.HTTP_SESSION, mod._rate_throttle)
    try:
        mod._rate_throttle = lambda n: None
        size = 1_200_000
        data = os.urandom(size)
        dest = tmp / "pkg.bin"

        class OverSess:
            def get(self, url, stream=True, headers=None, timeout=None):
                rng = headers.get("Range")
                a, b = rng.split("=")[1].split("-")
                a, b = int(a), int(b)
                # 模拟服务器忽略 end 边界，多返回 50 字节
                return FakeResp(206, data[a:b + 1] + b"X" * 50)

        mod.HTTP_SESSION = OverSess()
        ok = mod._segment_download("http://fake/x", dest, size, segments=4)
        check("seg oversize: fails", ok is False and not dest.exists())
        check("seg oversize: no stale merge .part", not (tmp / "pkg.bin.part").exists())
        check("seg oversize: no bad parts kept", not list((tmp / "pkg.bin.parts").glob("*.part")) if (tmp / "pkg.bin.parts").exists() else True)
    finally:
        mod.HTTP_SESSION, mod._rate_throttle = orig
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    mod = load_fixed()
    test_pcl_updater(mod)
    test_apply_update(mod)
    test_pending_recovery(mod)
    test_download_manager(mod)
    test_update_download_thread(mod)
    test_segment_download(mod)
    test_pick_release_asset(mod)
    test_stream_416(mod)
    test_segment_oversize(mod)
    print(f"\n==== SUMMARY: {len(PASS)} passed, {len(FAIL)} failed ====")
    for n, d in FAIL:
        print("  FAILED:", n, d)
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
