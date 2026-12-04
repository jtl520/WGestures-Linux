from __future__ import print_function, unicode_literals

import json
import os
import platform
import re
import subprocess

from . import __version__
from .settings import Settings
from .storage import ConfigStore, runtime_status_path


DEPENDENCY_LABELS = {
    "giCairo": "python3-gi-cairo",
}


def _gi_cairo_available():
    try:
        import gi
        gi.require_foreign("cairo")
        return True
    except (ImportError, ValueError):
        return False


def dependency_status():
    dependencies = {}
    for name, module_name in (
            ("gi", "gi"), ("pythonXlib", "Xlib"), ("cairo", "cairo")):
        try:
            __import__(module_name)
            dependencies[name] = True
        except ImportError:
            dependencies[name] = False
    dependencies["giCairo"] = (
        dependencies["gi"] and dependencies["cairo"] and
        _gi_cairo_available())
    return dependencies


def _os_release():
    values = {}
    try:
        with open("/etc/os-release", "r") as stream:
            for raw_line in stream:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key] = value.strip().strip('"')
    except OSError:
        pass
    return values


def _command_output(command):
    try:
        return subprocess.check_output(
            command, stderr=subprocess.STDOUT,
            universal_newlines=True, timeout=3).strip()
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return ""


def gnome_shell_major():
    output = _command_output(["gnome-shell", "--version"])
    match = re.search(r"(\d+)(?:\.\d+)?", output)
    return int(match.group(1)) if match else None


UUID = "wgestures@yingdev.com"
CAPABILITY_PATH = "/org/gnome/Shell/Extensions/CrossGestures"
CAPABILITY_INTERFACE = "org.gnome.Shell.Extensions.CrossGestures"


def _dbus_call(destination, path, interface, method, signature=None, values=(), timeout=2000):
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    reply = bus.call_sync(destination, path, interface, method,
                          GLib.Variant(signature, values) if signature else None,
                          None, Gio.DBusCallFlags.NONE, timeout, None)
    return reply.unpack()


def probe_gnome():
    """Discovery is separate from the extension's in-process capability probe."""
    result = {"available": False, "extension": {}, "runtime": None, "error": None}
    try:
        result["extension"] = _dbus_call(
            "org.gnome.Shell.Extensions", "/org/gnome/Shell/Extensions",
            "org.gnome.Shell.Extensions", "GetExtensionInfo", "(s)", (UUID,))[0]
        result["available"] = True
    except Exception as error:
        result["error"] = str(error)
        return result
    try:
        runtime = json.loads(_dbus_call(
            "org.gnome.Shell", CAPABILITY_PATH, CAPABILITY_INTERFACE,
            "GetCapabilities")[0])
        if not isinstance(runtime, dict) or runtime.get("schemaVersion") != 1:
            raise ValueError("Unknown capability report format")
        result["runtime"] = runtime
    except Exception as error:
        result["error"] = str(error)
    return result


def select_backend(session_type=None, desktop=None, shell_major=None, capabilities=None):
    # shell_major remains a diagnostic/legacy-call argument, never a selector.
    session_type = (session_type or os.environ.get("XDG_SESSION_TYPE") or "").lower()
    capabilities = capabilities or {}
    if session_type == "x11":
        return "x11", None
    if session_type == "wayland":
        return "evdev", None
    return "unsupported", "无法识别图形会话；请在桌面登录会话中运行"


def backend_readiness(backend, gnome, x11, dependencies, settings_available, evdev=None):
    problems = []
    if not settings_available:
        problems.append("GSettings schema 不可用")
    if backend == "evdev":
        problems.extend((evdev or {}).get("errors") or ([] if (evdev or {}).get("available") else ["设备输入能力未就绪"]))
        daemon = (evdev or {}).get("daemon") or {}
        if daemon.get("active") and not daemon.get("inputReady"):
            problems.append(daemon.get("lastError") or "输入进程尚未成功抓取鼠标")
    elif backend == "gnome-wayland":
        info, runtime = gnome.get("extension", {}), gnome.get("runtime")
        if not info:
            problems.append("GNOME Shell 尚未发现扩展；安装后需重新登录或加载扩展")
        elif info.get("state") != 1:
            problems.append("GNOME 扩展未运行：{0}".format(info.get("error") or info.get("state")))
        if not runtime or runtime.get("ready") is not True:
            problems.extend((runtime or {}).get("errors") or ["尚未取得扩展运行时能力报告"])
    elif backend == "x11":
        for key, value in dependencies.items():
            if not value:
                problems.append("缺少依赖：{0}".format(DEPENDENCY_LABELS.get(key, key)))
        if not x11.get("connected"):
            problems.append("无法连接 X11 显示服务")
        elif not x11.get("xtest"):
            problems.append("X11 显示服务缺少 XTEST 输入注入能力")
        if x11.get("error"):
            problems.append(x11["error"])
    else:
        problems.append("没有可用后端")
    return not problems, problems


def x11_daemon_status():
    try:
        with open(runtime_status_path(), "r") as stream:
            status = json.load(stream)
        pid = int(status["pid"])
        if pid <= 0:
            return None
        os.kill(pid, 0)
        if status.get("processStart"):
            with open("/proc/{0}/stat".format(pid)) as stream:
                if stream.read().rsplit(")", 1)[1].split()[19] != status["processStart"]:
                    return None
        return status
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def collect_diagnostics(probe_x11=True):
    release = _os_release()
    session_type = os.environ.get("XDG_SESSION_TYPE", "")
    if not session_type or session_type in ("tty", "unspecified"):
        if os.environ.get("WAYLAND_DISPLAY"):
            session_type = "wayland"
        elif os.environ.get("DISPLAY"):
            session_type = "x11"
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    shell_major = gnome_shell_major() if "gnome" in desktop.lower() else None
    from .evdev_backend import ctrl_panel_notice, probe_evdev
    evdev = probe_evdev() if session_type == "wayland" else {}
    gnome = probe_gnome() if session_type == "wayland" else {"available": False}
    backend, unsupported_reason = select_backend(
        session_type, desktop, shell_major, {"gnome": gnome})
    settings = Settings()
    configuration_error = None
    try:
        loaded = ConfigStore().load()
    except (OSError, ValueError, TypeError) as error:
        # Diagnostics and --disable/--pause must remain usable even when the
        # configuration cannot safely be read or belongs to a newer version.
        configuration_error = str(error)
        loaded = {"source": "unreadable", "warnings": []}
    dependencies = dependency_status()
    x11 = {
        "display": os.environ.get("DISPLAY", ""),
        "connected": False,
        "xtest": False,
        "triggerGrabStatus": "not-probed",
        "error": None,
        "daemon": None,
    }
    if probe_x11 and backend == "x11" and dependencies.get("pythonXlib"):
        try:
            from Xlib import display
            connection = display.Display()
            extension = connection.query_extension("XTEST")
            x11["connected"] = True
            x11["xtest"] = bool(extension and getattr(extension, "present", False))
            x11["triggerGrabStatus"] = "checked-when-daemon-starts"
            connection.close()
        except Exception as error:  # Xlib uses several protocol exception types.
            x11["error"] = str(error)
    status = x11_daemon_status()
    if status:
        x11["daemon"] = status
        x11["triggerGrabStatus"] = status.get("triggerGrabStatus", "active")
    ready, problems = backend_readiness(backend, gnome, x11, dependencies, settings.available, evdev)
    warnings = []
    if backend == 'evdev':
        evdev['ctrlPanelEnabled'] = bool(settings.get('ctrl-panel-enabled'))
        notice = ctrl_panel_notice(evdev, evdev['ctrlPanelEnabled'])
        evdev['ctrlPanelNotice'] = notice
        if notice:
            warnings.append(notice)
    if configuration_error:
        ready = False
        problems.append("配置无法读取（原文件已保留）：" + configuration_error)
    return {
        "ready": ready,
        "problems": problems,
        "warnings": warnings,
        "gnome": gnome,
        "evdev": evdev,
        "version": __version__,
        "distribution": release.get("ID", platform.system().lower()),
        "distributionVersion": release.get("VERSION_ID", ""),
        "distributionName": release.get("PRETTY_NAME", ""),
        "sessionType": session_type or "unknown",
        "desktop": desktop or "unknown",
        "gnomeShellMajor": shell_major,
        "backend": backend,
        "unsupportedReason": unsupported_reason,
        "dependencies": dependencies,
        "gsettings": {"available": settings.available, "error": settings.error},
        "configuration": {
            "path": ConfigStore().path,
            "status": loaded.get("source", "unknown"),
            "warnings": loaded.get("warnings", []),
            "error": configuration_error,
        },
        "x11": x11,
    }


def format_diagnostics(data):
    lines = [
        "CrossGestures {0}".format(data["version"]),
        "系统: {0}".format(data["distributionName"] or data["distribution"]),
        "桌面/会话: {0} / {1}".format(data["desktop"], data["sessionType"]),
        "后端: {0}".format(data["backend"]),
        "配置: {0} ({1})".format(
            data["configuration"]["path"], data["configuration"]["status"]),
        "GSettings: {0}".format("正常" if data["gsettings"]["available"] else "不可用"),
    ]
    readiness = "就绪" if data.get("ready") else "未就绪"
    if data.get('ready') and data.get('warnings'):
        readiness += '（部分功能不可用）'
    lines.append("运行能力: {0}".format(readiness))
    lines.extend("能力检查: " + problem for problem in data.get("problems", []))
    if data.get("unsupportedReason"):
        lines.append("不支持原因: {0}".format(data["unsupportedReason"]))
    if data["backend"] == "evdev":
        device_status = data.get("evdev", {}).get("daemon") or {}
        lines.append("设备输入: {0}".format("运行中" if device_status.get("inputReady") else "未捕获"))
        lines.append("桌面集成: {0}".format("可用" if (data.get("gnome", {}).get("runtime") or {}).get("integrationReady") else "基础手势模式"))
        ctrl = data.get('evdev', {})
        if not ctrl.get('ctrlPanelEnabled', device_status.get('ctrlPanelEnabled', True)):
            ctrl_status = '已关闭'
        elif ctrl.get('ctrlPanelNotice'):
            ctrl_status = ctrl['ctrlPanelNotice']
        elif device_status.get('ctrlPanelReady'):
            ctrl_status = '可用'
        else:
            ctrl_status = device_status.get('ctrlPanelError') or ctrl.get('ctrlPanelError') or '未就绪'
        lines.append('单击 Ctrl 面板: ' + ctrl_status)
    if data["backend"] == "x11":
        lines.append("X11/XTEST: {0}/{1}".format(
            "已连接" if data["x11"]["connected"] else "未连接",
            "可用" if data["x11"]["xtest"] else "不可用"))
        lines.append("按钮抓取: {0}".format(data["x11"]["triggerGrabStatus"]))
    missing = [DEPENDENCY_LABELS.get(key, key)
               for key, value in data["dependencies"].items() if not value]
    if missing:
        lines.append("缺少依赖: {0}".format(", ".join(missing)))
    for warning in data["configuration"]["warnings"]:
        lines.append("配置警告: {0}".format(warning))
    return "\n".join(lines)


def diagnostics_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
