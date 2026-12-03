from __future__ import unicode_literals

import io
import json
import os
import shutil
import tempfile

from .config import UnsupportedConfigVersion, create_default_config, normalize_config


def config_directory():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config")
    return os.path.join(base, "wgestures")


def config_path():
    return os.path.join(config_directory(), "gestures-v1.json")


def runtime_directory():
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        return os.path.join(base, "wgestures")
    identity = os.getuid() if hasattr(os, "getuid") else os.environ.get("USERNAME", "user")
    return os.path.join(tempfile.gettempdir(), "wgestures-{0}".format(identity))


def runtime_status_path():
    return os.path.join(runtime_directory(), "x11-status.json")


def preserve_invalid_config(path):
    """Keep the exact failed input before replacing it during recovery.

    A unique, private file also preserves earlier recovery attempts. If the
    original cannot be read or the copy cannot be persisted, recovery aborts.
    """
    descriptor, saved = tempfile.mkstemp(
        prefix=os.path.basename(path) + ".invalid-", dir=os.path.dirname(path))
    try:
        with io.open(descriptor, "wb", closefd=True) as target:
            with io.open(path, "rb") as source:
                shutil.copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())
    except BaseException:
        os.unlink(saved)
        raise
    return saved


class ConfigStore(object):
    def __init__(self, path=None):
        self.path = path or config_path()
        self.directory = os.path.dirname(self.path)

    @staticmethod
    def _read(path):
        with io.open(path, "r", encoding="utf-8") as stream:
            value = json.load(stream)
        if not isinstance(value, dict):
            raise ValueError("配置根节点必须是对象")
        return value

    def load(self):
        if not os.path.isdir(self.directory):
            os.makedirs(self.directory, 0o700)
        if not os.path.exists(self.path):
            defaults = create_default_config()
            self.save(defaults, create_backup=False)
            return {"config": defaults, "warnings": [], "source": "defaults"}
        try:
            result = normalize_config(self._read(self.path))
            result["source"] = "primary"
            return result
        except (OSError, UnsupportedConfigVersion):
            # Permission/I/O errors and newer formats are not corrupt data.
            raise
        except (ValueError, TypeError) as primary_error:
            backup_path = self.path + ".bak"
            result = None
            if os.path.exists(backup_path):
                try:
                    result = normalize_config(self._read(backup_path))
                except (OSError, ValueError, TypeError):
                    pass
            saved = preserve_invalid_config(self.path)
            if result is not None:
                result["warnings"].insert(
                    0, "主配置损坏，已从备份恢复；原文件保存在 {0}：{1}".format(saved, primary_error))
                result["source"] = "backup"
                self.save(result["config"], create_backup=False)
                return result
            defaults = create_default_config()
            self.save(defaults, create_backup=False)
            return {
                "config": defaults,
                "warnings": ["配置损坏，已恢复默认值；原文件保存在 {0}：{1}".format(saved, primary_error)],
                "source": "defaults-recovery",
            }

    def save(self, config, create_backup=True):
        normalized = normalize_config(config)["config"]
        if not os.path.isdir(self.directory):
            os.makedirs(self.directory, 0o700)
        if create_backup and os.path.exists(self.path):
            try:
                normalize_config(self._read(self.path))
                backup_temp = self.path + ".bak.tmp"
                shutil.copyfile(self.path, backup_temp)
                os.replace(backup_temp, self.path + ".bak")
            except (OSError, UnsupportedConfigVersion):
                raise
            except (ValueError, TypeError):
                preserve_invalid_config(self.path)
        descriptor, temp_path = tempfile.mkstemp(
            prefix="gestures-v1.", suffix=".tmp", dir=self.directory)
        try:
            with io.open(descriptor, "w", encoding="utf-8", closefd=True) as stream:
                json.dump(normalized, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.path)
            try:
                directory_fd = os.open(self.directory, os.O_DIRECTORY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except (AttributeError, OSError):
                pass
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
        return normalized
