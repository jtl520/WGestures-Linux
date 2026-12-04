from __future__ import unicode_literals

import os
import tempfile


AUTOSTART_FILENAME = "wgestures-autostart.desktop"


def autostart_path():
    config_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config")
    return os.path.join(config_home, "autostart", AUTOSTART_FILENAME)


def session_autostart_enabled(default=True):
    path = autostart_path()
    try:
        with open(path, "r") as stream:
            values = {}
            for raw_line in stream:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip().lower()] = value.strip().lower()
        if values.get("hidden") == "true":
            return False
        if values.get("x-gnome-autostart-enabled") == "false":
            return False
        return True
    except OSError:
        return bool(default)


def set_session_autostart(enabled):
    """Atomically write the per-user override for the system autostart entry."""
    path = autostart_path()
    directory = os.path.dirname(path)
    if not os.path.isdir(directory):
        os.makedirs(directory, 0o700)
    try:
        with open(path, encoding="utf-8") as stream:
            lines = stream.read().splitlines()
    except FileNotFoundError:
        lines = ["[Desktop Entry]", "Type=Application", "Name=CrossGestures Session Backend",
                 "Exec=wgestures --daemon", "TryExec=wgestures", "Icon=crossgestures",
                 "Terminal=false", "NoDisplay=true"]
    # A user installation may point to a different binary than the system package.
    # Only the visibility keys belong to the autostart setting.
    start = next((i + 1 for i, line in enumerate(lines) if line.strip() == "[Desktop Entry]"), None)
    if start is None:
        raise ValueError("启动项缺少 [Desktop Entry]。")
    end = next((i for i in range(start, len(lines)) if lines[i].strip().startswith("[")), len(lines))
    keys = {"Hidden": "false" if enabled else "true",
            "X-GNOME-Autostart-enabled": "true" if enabled else "false"}
    lines[start:end] = [line for line in lines[start:end] if line.partition("=")[0].strip() not in keys] + [
        key + "=" + value for key, value in keys.items()]
    contents = "\n".join(lines) + "\n"
    descriptor, temporary = tempfile.mkstemp(
        prefix=AUTOSTART_FILENAME + ".", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return path
