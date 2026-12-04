from __future__ import print_function, unicode_literals

import argparse
import json
import os
import subprocess
import sys
import time

from .diagnostics import collect_diagnostics, diagnostics_json, format_diagnostics, x11_daemon_status
from .settings import Settings


UUID = "wgestures@yingdev.com"


def _detach_background_gui_stdio():
    """Keep a background-launched GTK window out of terminal job control.

    ``wgestures --settings &`` is a common way to open the preferences from
    a root Kali terminal.  GTK and its image helpers inherit that terminal;
    if any helper reads it, the shell stops the entire background process
    group with SIGTTIN and the already drawn window appears frozen.  Desktop
    launchers have no controlling terminal, and foreground terminal launches
    keep their streams unchanged.
    """
    try:
        stdin_fd = sys.stdin.fileno()
        if (not os.isatty(stdin_fd) or not hasattr(os, "tcgetpgrp") or
                os.tcgetpgrp(stdin_fd) == os.getpgrp()):
            return False
    except (AttributeError, OSError, ValueError):
        return False

    descriptors = (
        (stdin_fd, os.O_RDONLY),
        (sys.stdout.fileno(), os.O_WRONLY),
        (sys.stderr.fileno(), os.O_WRONLY),
    )
    for descriptor, flags in descriptors:
        null_fd = os.open(os.devnull, flags)
        try:
            os.dup2(null_fd, descriptor)
        finally:
            os.close(null_fd)
    return True


def _run_quiet(command):
    try:
        return subprocess.call(command) == 0
    except OSError:
        return False


def _can_wait_for_mouse(diagnostics):
    devices = diagnostics.get("evdev", {})
    return (diagnostics["backend"] == "evdev" and devices.get("module") and
            devices.get("uinput") and diagnostics.get("gsettings", {}).get("available") and
            not diagnostics.get("configuration", {}).get("error"))


def _set_enabled(value, diagnostics):
    settings = Settings()
    if not settings.available:
        print("GSettings 不可用：{0}".format(settings.error), file=sys.stderr)
        return 4
    if value and diagnostics["backend"] == "unsupported":
        print(diagnostics["unsupportedReason"], file=sys.stderr)
        return 3
    if value and diagnostics["backend"] in ("x11", "evdev") and not diagnostics.get("ready") and not _can_wait_for_mouse(diagnostics):
        print("\n".join(diagnostics.get("problems", [])), file=sys.stderr)
        return 3
    if diagnostics["backend"] == "evdev" and diagnostics.get("gnome", {}).get("available"):
        if value:
            from .gnome import prepare_extension
            try:
                prepare_extension()
                if not _run_quiet(["gnome-extensions", "enable", UUID]):
                    print("GNOME 集成等待重新登录；基础设备手势仍可启动。", file=sys.stderr)
            except (OSError, ValueError, RuntimeError) as error:
                print("GNOME 集成：" + str(error), file=sys.stderr)
        else:
            _run_quiet(["gnome-extensions", "disable", UUID])
    runtime = diagnostics.get("evdev", {}) if diagnostics["backend"] == "evdev" else diagnostics["x11"]
    settings.set("enabled", value)
    if value and diagnostics["backend"] in ("x11", "evdev") and runtime.get("daemon") is None:
        main_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "main.py")
        from .storage import runtime_directory
        os.makedirs(runtime_directory(), mode=0o700, exist_ok=True)
        with open(os.devnull, "rb") as source, open(os.path.join(runtime_directory(), "backend.log"), "ab") as log:
            subprocess.Popen([sys.executable, main_path, "--daemon"], stdin=source,
                             stdout=log, stderr=log, close_fds=True, start_new_session=True)
    if value and diagnostics["backend"] == "x11":
        expected = "paused" if settings.get("paused") else "active"
        for _ in range(30):
            status = x11_daemon_status() or {}
            if status.get("triggerGrabStatus") == expected:
                return 0
            if status.get("triggerGrabStatus") == "error":
                print(status.get("message") or "无法抓取 X11 手势按钮。", file=sys.stderr)
                return 3
            time.sleep(0.1)
        print("X11 手势后端未就绪，请检查运行目录中的 backend.log。", file=sys.stderr)
        return 3
    if value and diagnostics["backend"] == "evdev":
        from .evdev_backend import ctrl_panel_notice, probe_evdev
        for _ in range(30):
            probe = probe_evdev()
            status = probe.get("daemon")
            if status:
                if status.get("inputReady"):
                    notice = ctrl_panel_notice(probe, settings.get('ctrl-panel-enabled'))
                    if notice:
                        print(notice, file=sys.stderr)
                    return 0
                if settings.get("paused"):
                    return 0
            time.sleep(0.1)
        print("设备后端未就绪，请检查 --diagnose 和运行目录中的 backend.log", file=sys.stderr)
        return 3
    return 0


def _daemon():
    diagnostics = collect_diagnostics()
    if diagnostics["backend"] not in ("x11", "evdev") or (not diagnostics.get("ready") and not _can_wait_for_mouse(diagnostics)):
        print(diagnostics["unsupportedReason"] or "\n".join(diagnostics["problems"]), file=sys.stderr)
        return 3
    try:
        import fcntl
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
        lock_path = os.path.join(runtime_dir, "wgestures-{0}.lock".format(os.getuid()))
        lock = open(lock_path, "w")
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except IOError:
            return 0
        if diagnostics["backend"] == "evdev":
            from .evdev_backend import EvdevBackend
            if diagnostics.get("gnome", {}).get("available") and Settings().get("enabled"):
                from .gnome import prepare_extension
                try:
                    prepare_extension()
                    _run_quiet(["gnome-extensions", "enable", UUID])
                except (OSError, ValueError, RuntimeError) as error:
                    print("GNOME 集成：" + str(error), file=sys.stderr)
            return EvdevBackend().run()
        from .x11_backend import X11Backend
        return X11Backend().run()
    except ImportError as error:
        print("输入后端缺少依赖：{0}".format(error), file=sys.stderr)
        return 4
    except Exception as error:
        print("输入后端启动失败：{0}".format(error), file=sys.stderr)
        return 5


def _settings(diagnostics):
    try:
        settings = Settings()
        if not settings.available:
            print("GSettings 不可用：{0}".format(settings.error), file=sys.stderr)
            return 4
        from .webprefs import run_preferences
        return run_preferences()
    except (ImportError, ValueError) as error:
        print("设置界面缺少 GTK3/PyGObject 或 WebKitGTK，请重新安装 CrossGestures 及其依赖：{0}".format(error), file=sys.stderr)
        return 4


def build_parser():
    parser = argparse.ArgumentParser(description="CrossGestures Linux control utility")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--daemon", action="store_true", help=argparse.SUPPRESS)
    group.add_argument("--settings", action="store_true", help="打开设置")
    group.add_argument("--enable", action="store_true", help="启用手势")
    group.add_argument("--disable", action="store_true", help="禁用手势")
    group.add_argument("--pause", action="store_true", help="临时暂停")
    group.add_argument("--resume", action="store_true", help="恢复")
    group.add_argument("--status", action="store_true", help="显示状态")
    group.add_argument("--diagnose", action="store_true", help="运行环境诊断")
    group.add_argument("--panel-edit", type=int, metavar="INDEX", help=argparse.SUPPRESS)
    group.add_argument("--panel-fetch-icon", metavar="URL", help=argparse.SUPPRESS)
    group.add_argument("--run-panel-command", metavar="JSON", help=argparse.SUPPRESS)
    parser.add_argument(
        "--panel-type", choices=("application", "file", "folder", "url", "command"),
        help=argparse.SUPPRESS)
    parser.add_argument("--panel-page", metavar="PAGE_ID", help=argparse.SUPPRESS)
    parser.add_argument("--json", action="store_true", help="诊断输出 JSON")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    opens_settings = args.settings or not any((
        args.daemon, args.enable, args.disable, args.pause, args.resume,
        args.status, args.diagnose, args.panel_edit is not None,
        args.panel_fetch_icon is not None, args.run_panel_command is not None))
    if opens_settings:
        _detach_background_gui_stdio()
    if args.daemon:
        return _daemon()
    if args.run_panel_command is not None:
        try:
            from .panel_command import launch_panel_command
            launch_panel_command(json.loads(args.run_panel_command))
            return 0
        except (ValueError, OSError) as error:
            print("无法运行面板命令：{0}".format(error), file=sys.stderr)
            return 4
    if args.panel_edit is not None:
        try:
            from .panel_ui import edit_panel_slot
            return edit_panel_slot(args.panel_edit, initial_type=args.panel_type,
                                   page_id=args.panel_page)
        except (ImportError, ValueError) as error:
            print("无法编辑面板格子：{0}".format(error), file=sys.stderr)
            return 4
    if args.panel_fetch_icon is not None:
        try:
            from .panel_ui import fetch_favicon
            return 0 if fetch_favicon(args.panel_fetch_icon) else 4
        except (ImportError, ValueError):
            return 4
    diagnostics = collect_diagnostics()
    settings = Settings()
    if args.enable:
        return _set_enabled(True, diagnostics)
    if args.disable:
        return _set_enabled(False, diagnostics)
    if args.pause:
        if not settings.available:
            print("GSettings 不可用：{0}".format(settings.error), file=sys.stderr)
            return 4
        settings.set("paused", True)
        return 0
    if args.resume:
        if not settings.available:
            print("GSettings 不可用：{0}".format(settings.error), file=sys.stderr)
            return 4
        settings.set("paused", False)
        return 0
    if args.status:
        grab_status = diagnostics["x11"]["triggerGrabStatus"]
        if diagnostics["backend"] == "evdev":
            device_status = diagnostics.get("evdev", {}).get("daemon") or {}
            grab_status = "active" if device_status.get("inputReady") else "idle"
        print("enabled={0} paused={1} backend={2} grab={3} ready={4}".format(
            str(settings.get("enabled")).lower(),
            str(settings.get("paused")).lower(), diagnostics["backend"],
            grab_status, str(diagnostics.get("ready", False)).lower()))
        if diagnostics['backend'] == 'evdev':
            ctrl = diagnostics.get('evdev', {})
            notice = ctrl.get('ctrlPanelNotice')
            ctrl_status = ('已关闭' if not settings.get('ctrl-panel-enabled') else
                           notice or ('可用' if device_status.get('ctrlPanelReady') else '未就绪'))
            print('单击 Ctrl 面板: ' + ctrl_status)
        return 0 if settings.available else 4
    if args.diagnose:
        print(diagnostics_json(diagnostics) if args.json else format_diagnostics(diagnostics))
        return 0 if diagnostics.get("ready") else 3
    return _settings(diagnostics)
