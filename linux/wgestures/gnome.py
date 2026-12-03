"""Maintain only our user extension's loader metadata, never Shell-wide settings."""
from __future__ import unicode_literals

import json
import os
import shutil
import tempfile

from .diagnostics import UUID, _dbus_call, gnome_shell_major


def prepare_extension():
    """Admit the running Shell to the loader; runtime probes still decide readiness.

    Shell requires an explicit version list before it will execute any JS probe.
    A user override lets future releases reach our checks without disabling
    version validation for unrelated extensions. Existing user code is preserved.
    """
    major = gnome_shell_major()
    if major is None:
        raise RuntimeError("无法取得 Shell 加载器版本；未修改扩展")
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    target = os.path.join(data_home, "gnome-shell", "extensions", UUID)
    metadata_path = os.path.join(target, "metadata.json")
    if not os.path.isfile(metadata_path):
        source = os.path.join("/usr/share/gnome-shell/extensions", UUID)
        source_metadata = os.path.join(source, "metadata.json")
        if not os.path.isfile(source_metadata):
            raise RuntimeError("未安装 GNOME 扩展文件")
        with open(source_metadata) as stream:
            metadata = json.load(stream)
        if not metadata.get("x-crossgestures-capability-probe"):
            raise RuntimeError("已安装扩展不包含能力检测，请先安装新版")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copytree(source, target)
    with open(metadata_path) as stream:
        metadata = json.load(stream)
    if not metadata.get("x-crossgestures-capability-probe"):
        raise RuntimeError("用户扩展不包含能力检测，保留现有文件；请先更新扩展")
    versions = metadata.setdefault("shell-version", [])
    if str(major) in versions:
        return False
    versions.append(str(major))
    descriptor, temporary = tempfile.mkstemp(dir=target, prefix="metadata-", suffix=".json")
    try:
        with os.fdopen(descriptor, "w") as stream:
            json.dump(metadata, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temporary, metadata_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    # A known but out-of-date extension can be reloaded in this session. New
    # installations may still need one logout for Shell to discover the path.
    try:
        _dbus_call("org.gnome.Shell.Extensions", "/org/gnome/Shell/Extensions",
                   "org.gnome.Shell.Extensions", "ReloadExtension", "(s)", (UUID,))
    except Exception:
        pass
    return True
