# -*- coding: utf-8 -*-
"""真机端到端：用真实的 launch_windows_updater 启动更新批处理并验证替换结果。

覆盖：纯 ASCII 目录、含 % & ( ) ^ 的目录、中文目录（UTF-8 批处理）。
依赖 Windows + cmd + tasklist/ping；schtasks 若被环境拦截不影响 breakaway 路径。
"""
import hashlib
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pcl_updater as pu  # noqa: E402


def main():
    payload = Path(r"C:\Windows\System32\whoami.exe").read_bytes()
    base = Path(tempfile.mkdtemp(prefix="pcl_e2e_"))
    ok_all = True
    try:
        cases = [
            ("ascii", "inst_ascii", "upd_ascii"),
            ("special", "inst 100% & (x) ^", "upd 100% & (y) ^"),
            ("chinese", "安装目录 100% 测试", "更新 目录 100%"),
        ]
        for label, install_name, upd_name in cases:
            install = base / install_name
            upd = base / upd_name
            install.mkdir()
            upd.mkdir()
            cur = install / "PCLDownloader.exe"
            cur.write_bytes(b"MZ-OLD" + b"o" * 500)
            new = upd / "PCLDownloader_new.exe"
            new.write_bytes(payload)
            marker = pu.write_pending_update(upd, new, hashlib.sha256(payload).hexdigest(), "1.35.2")
            bat = upd / "apply_update.bat"
            content = pu.build_windows_update_bat(
                new_exe=new, current_exe=cur, update_dir=upd, pid=999999, marker_path=marker)
            try:
                content.encode("ascii")
                bat.write_text(content, encoding="ascii")
                enc = "ascii"
            except UnicodeEncodeError:
                bat.write_text(content, encoding="utf-8")
                enc = "utf-8"
            t0 = time.time()
            try:
                mode = pu.launch_windows_updater(bat)
            except Exception as e:
                print(f"[{label}] LAUNCH FAILED: {type(e).__name__}: {e}")
                ok_all = False
                continue
            ok = False
            for _ in range(60):
                time.sleep(0.5)
                if cur.read_bytes() == payload:
                    ok = True
                    break
            dt = time.time() - t0
            old_left = (install / "PCLDownloader.exe.old").exists()
            new_left = new.exists()
            marker_left = marker.exists()
            print(f"[{label}] enc={enc} mode={mode} replaced={ok} dt={dt:.1f}s "
                  f"old_left={old_left} new_left={new_left} marker_left={marker_left}")
            if not (ok and not old_left and not new_left and not marker_left):
                ok_all = False
                log = (upd / "apply_update.log")
                if log.exists():
                    print("   log:", log.read_text("ascii", "replace").replace("\r\n", " | ")[-300:])
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("E2E UPDATE TEST:", "PASS" if ok_all else "FAIL")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
