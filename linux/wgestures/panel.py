from __future__ import unicode_literals

import io
import copy
from contextlib import contextmanager
import fcntl
import json
import os
import re
import shlex
import shutil
import tempfile
import threading
import uuid

try:
    from urllib.parse import urlparse
    from urllib.request import url2pathname
except ImportError:  # pragma: no cover - Python 2 compatibility is not required.
    from urlparse import urlparse
    from urllib import url2pathname

from .config import UnsupportedConfigVersion
from .storage import config_directory, preserve_invalid_config


PANEL_SCHEMA_VERSION = 2
PANEL_SLOT_COUNT = 16
PANEL_ITEM_TYPES = ("application", "file", "folder", "url", "command")


def panel_page_numbers(current, count):
    """Five one-based page tokens at most; None marks omitted pages."""
    if count <= 5:
        return list(range(1, count + 1))
    if current <= 3:
        return [1, 2, 3, None, count]
    if current >= count - 2:
        return [1, None, count - 2, count - 1, count]
    return [1, None, current, None, count]


def visible_panel_rows(slots, expanded=False):
    """Keep slot positions, reserve an add position, trim only trailing rows."""
    if expanded:
        return 4
    last = max((index for index, item in enumerate(slots[:PANEL_SLOT_COUNT])
                if item is not None), default=-1)
    return min(4, max(1, (last + 5) // 4))


def create_default_panel():
    return {"schemaVersion": PANEL_SCHEMA_VERSION, "activePageId": "page-1",
            "pages": [{"id": "page-1", "name": "第 1 页",
                       "slots": [None for _index in range(PANEL_SLOT_COUNT)]}]}


def panel_page(config, page_id=None):
    """Resolve a page; an explicitly requested deleted page must never fall back."""
    identity = config.get("activePageId") if page_id is None else page_id
    for page in config["pages"]:
        if page["id"] == identity:
            return page
    if page_id is not None:
        raise ValueError("该面板页面已不存在，请重新打开面板。")
    return config["pages"][0]


def panel_slots(config, page_id=None):
    return panel_page(config, page_id)["slots"]


def select_panel_page(config, page_id):
    page = panel_page(config, page_id)
    config["activePageId"] = page["id"]
    return page


def add_panel_page(config):
    names = {page["name"] for page in config["pages"]}
    number = 1
    while "第 {0} 页".format(number) in names:
        number += 1
    page = {"id": "page-" + uuid.uuid4().hex,
            "name": "第 {0} 页".format(number),
            "slots": [None for _index in range(PANEL_SLOT_COUNT)]}
    config["pages"].append(page)
    select_panel_page(config, page["id"])
    return page


def remove_panel_page(config, page_id):
    page = panel_page(config, page_id)
    if len(config["pages"]) == 1:
        raise ValueError("至少保留一页面板。")
    index = config["pages"].index(page)
    config["pages"].remove(page)
    if config.get("activePageId") == page_id:
        config["activePageId"] = config["pages"][max(0, index - 1)]["id"]
    return page


def capture_panel_item(config, page_id, index):
    if type(index) is not int or not 0 <= index < PANEL_SLOT_COUNT:
        raise ValueError("面板格子索引必须在 0 到 15 之间。")
    page = panel_page(config, page_id)
    return {"pageId": page["id"], "index": index,
            "item": copy.deepcopy(page["slots"][index])}


def ensure_panel_item(config, snapshot):
    current = capture_panel_item(config, snapshot["pageId"], snapshot["index"])
    if current["item"] != snapshot["item"]:
        raise ValueError("格子已被修改，请重新选择后操作。")
    return current["item"]


def replace_panel_item(config, snapshot, item):
    current = ensure_panel_item(config, snapshot)
    if current == item:
        return False
    panel_slots(config, snapshot["pageId"])[snapshot["index"]] = copy.deepcopy(item)
    return True


def transfer_panel_item(config, source, target_page_id, target_index, mode,
                        expected_target, replace=False):
    """Apply one validated move/swap or clipboard operation to a fresh config.

    Copies use an immutable snapshot. Cuts/moves require the source to still
    exist unchanged. No source is cleared until all validations have passed.
    """
    if mode not in ("move", "copy", "cut"):
        raise ValueError("未知的格子操作。")
    if expected_target["pageId"] != target_page_id or expected_target["index"] != target_index:
        raise ValueError("粘贴目标已变化，请重新选择。")
    target_item = ensure_panel_item(config, expected_target)
    if not isinstance(source.get("item"), dict):
        raise ValueError("空格子不能复制或移动。")
    if mode != "copy":
        ensure_panel_item(config, source)
        if source["pageId"] == target_page_id and source["index"] == target_index:
            return False
    if mode != "move" and target_item is not None and not replace:
        raise ValueError("目标格子已有快捷项，请确认替换。")
    moved = copy.deepcopy(source["item"])
    target_slots = panel_slots(config, target_page_id)
    reserved = {item["id"] for index, item in enumerate(target_slots)
                if item is not None and index != target_index and
                not (mode != "copy" and source["pageId"] == target_page_id and
                     index == source["index"])}
    if mode == "copy" or not moved.get("id") or moved["id"] in reserved:
        moved["id"] = "item-" + uuid.uuid4().hex
    swapped = copy.deepcopy(target_item) if mode == "move" else None
    if mode != "copy":
        source_slots = panel_slots(config, source["pageId"])
        if swapped is not None:
            source_ids = {item["id"] for index, item in enumerate(source_slots)
                          if item is not None and index != source["index"] and
                          not (source["pageId"] == target_page_id and index == target_index)}
            if not swapped.get("id") or swapped["id"] in source_ids:
                swapped["id"] = "item-" + uuid.uuid4().hex
        source_slots[source["index"]] = swapped
    target_slots[target_index] = moved
    return True


def _unique_panel_id(value, base, seen, reserved):
    if value and value not in seen:
        result = value
    else:
        result = base
        suffix = 2
        while result in seen or result in reserved:
            result = "{0}-{1}".format(base, suffix)
            suffix += 1
    seen.add(result)
    return result


def _valid_target(item_type, target):
    if not target:
        return False
    if item_type == "application":
        # Accept an installed Desktop ID, a command on PATH, an absolute
        # executable path, or a relative path resolved against
        # workingDirectory by the launcher.
        return "\\" not in target
    if item_type in ("file", "folder"):
        return os.path.isabs(target)
    if item_type == "url":
        parsed = urlparse(target)
        return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)
    if item_type == "command":
        return bool(target.strip()) and '\0' not in target
    return False


def normalize_panel(raw):
    if not isinstance(raw, dict):
        raise ValueError("Panel configuration must be an object")
    version = raw.get("schemaVersion")
    if type(version) is not int or version not in (1, PANEL_SCHEMA_VERSION):
        raise UnsupportedConfigVersion("Unsupported panel configuration schema: {0}".format(version))
    if version == 1:
        raw_pages = [{"id": "page-1", "name": "第 1 页", "slots": raw.get("slots")}]
    else:
        raw_pages = raw.get("pages")
    if not isinstance(raw_pages, list) or not raw_pages:
        raise ValueError("Panel pages must be a non-empty array")
    if any(not isinstance(page, dict) or not isinstance(page.get("slots"), list)
           for page in raw_pages):
        raise ValueError("Panel page slots must be an array")
    warnings, pages, seen = [], [], set()
    reserved = {str(page.get("id") or "").strip() for page in raw_pages}
    for index, page in enumerate(raw_pages):
        identity = _unique_panel_id(str(page.get("id") or "").strip(),
                                    "page-{0}".format(index + 1), seen, reserved)
        slots, slot_warnings = _normalize_panel_slots(page["slots"])
        pages.append({"id": identity,
                      "name": str(page.get("name") or "").strip() or "第 {0} 页".format(index + 1),
                      "slots": slots})
        warnings.extend(slot_warnings)
    active = raw.get("activePageId") if version == 2 else pages[0]["id"]
    if not isinstance(active, str) or active not in seen:
        active = pages[0]["id"]
    return {"config": {"schemaVersion": PANEL_SCHEMA_VERSION,
                       "activePageId": active, "pages": pages}, "warnings": warnings}


def _normalize_panel_slots(raw_slots):
    warnings = []
    slots = []
    seen_ids = set()
    reserved_ids = {str(item.get("id") or "").strip() for item in raw_slots[:PANEL_SLOT_COUNT]
                    if isinstance(item, dict)}
    for index in range(PANEL_SLOT_COUNT):
        item = raw_slots[index] if index < len(raw_slots) else None
        if item is None:
            slots.append(None)
            continue
        if not isinstance(item, dict):
            warnings.append("已忽略第 {0} 个无效面板格子".format(index + 1))
            slots.append(None)
            continue
        item_type = str(item.get("type") or "").strip()
        target = str(item.get("target") or "")
        if item_type != "command":
            target = target.strip()
        if item_type not in PANEL_ITEM_TYPES or not _valid_target(item_type, target):
            warnings.append("已忽略第 {0} 个目标无效的面板格子".format(index + 1))
            slots.append(None)
            continue
        if item_type == "command":
            # Dropping an invalid file/cwd would change what the command does.
            paths = (item.get("commandFile"), item.get("workingDirectory"))
            if (not isinstance(item.get("target"), str) or any(value and
                    (not isinstance(value, str) or not os.path.isabs(value) or '\0' in value)
                    for value in paths)):
                warnings.append("已忽略第 {0} 个命令或文件配置无效的面板格子".format(index + 1))
                slots.append(None)
                continue
        item_id = _unique_panel_id(str(item.get("id") or "").strip(),
                                   "slot-{0}".format(index + 1), seen_ids, reserved_ids)
        label = str(item.get("label") or "").strip()
        normalized_item = {
            "id": item_id,
            "label": label or default_panel_label(item_type, target),
            "type": item_type,
            "target": target,
        }
        for key in ("description", "arguments", "workingDirectory", "browser"):
            value = str(item.get(key) or "").strip()
            if item_type == "command" and key == "workingDirectory":
                value = item.get(key) or ""
            if value:
                normalized_item[key] = value
        working_directory = normalized_item.get("workingDirectory")
        if working_directory and not os.path.isabs(working_directory):
            warnings.append("已忽略第 {0} 个格子的无效工作目录".format(index + 1))
            normalized_item.pop("workingDirectory", None)
        browser = normalized_item.get("browser")
        if browser and "/" in browser and not os.path.isabs(browser):
            warnings.append("已忽略第 {0} 个格子的无效浏览器".format(index + 1))
            normalized_item.pop("browser", None)
        if bool(item.get("runAsAdministrator")):
            normalized_item["runAsAdministrator"] = True
        if bool(item.get("activateIfRunning")):
            normalized_item["activateIfRunning"] = True
        if item_type == "command":
            if item.get("commandFile"):
                normalized_item["commandFile"] = item["commandFile"]
            normalized_item["keepTerminalOpen"] = (item["keepTerminalOpen"]
                if type(item.get("keepTerminalOpen")) is bool else True)
        slots.append(normalized_item)
    if len(raw_slots) != PANEL_SLOT_COUNT:
        warnings.append("面板格子数量已调整为 16 个")
    return slots, warnings


def default_panel_label(item_type, target):
    if item_type == "command":
        return "运行命令"
    if item_type == "url":
        return urlparse(target).netloc or target
    if item_type == "application":
        if "/" in target:
            return os.path.basename(target.rstrip(os.sep)) or target
        value = target[:-8] if target.endswith(".desktop") else target
        return value.rsplit(".", 1)[-1] or target
    value = target.rstrip(os.sep)
    return os.path.basename(value) or target


def _default_process_scan():
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with io.open("/proc/" + entry + "/comm", "r",
                         encoding="utf-8", errors="replace") as stream:
                name = stream.read().strip()
        except OSError:
            continue
        if name:
            yield int(entry), name


def find_running_process_pid(executable, scan=None):
    # /proc comm is truncated by the kernel to 15 visible characters, so a
    # long executable name only ever matches its prefix.
    name = os.path.basename(str(executable or "").strip())
    if not name:
        return None
    for pid, process_name in (scan if scan is not None
                              else _default_process_scan()):
        if process_name == name[:15]:
            return pid
    return None


def panel_config_path():
    return os.path.join(config_directory(), "panel-v1.json")


def desktop_exec_argv(commandline, name="", icon="", filename=""):
    """Expand a desktop entry's Exec for a launch with no files or URLs.

    Keep its fixed arguments (including env/Flatpak wrappers). Field-code
    substitutions remain argv entries, never shell syntax.
    """
    tokens = shlex.split(str(commandline or ""))
    if not tokens:
        raise ValueError("应用启动命令为空")
    command = []
    for token in tokens:
        if token in ("%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%v", "%m"):
            continue
        if token == "%i":
            if icon:
                command.extend(["--icon", icon])
            continue

        def expand(match):
            code = match.group(1)
            if not code:
                raise ValueError("应用启动命令包含不完整的字段码")
            if code == "%": return "%"
            if code == "c": return name
            if code == "k": return filename
            if code in "fudDnNvm": return ""
            raise ValueError("应用启动命令包含不支持的字段码：%" + code)

        # Match even a trailing percent so malformed Exec values fail explicitly.
        command.append(re.sub(r"%(.)|%$", expand, token))
    if not command or not command[0]:
        raise ValueError("应用启动命令缺少可执行文件")
    return command
def panel_item_from_drop_uri(uri, desktop_lookup=None):
    """Turn one text/uri-list entry into a panel item dict, or None.

    Directories become folder targets, .desktop launchers become their
    Desktop ID (validated through desktop_lookup when provided), regular
    files become file targets, and HTTP/HTTPS links become url targets.
    """
    value = str(uri or "").strip()
    if not value:
        return None
    parsed = urlparse(value)
    scheme = parsed.scheme.lower()
    if scheme in ("http", "https"):
        return {"type": "url", "target": value} if _valid_target(
            "url", value) else None
    if scheme not in ("", "file"):
        return None
    path = os.path.normpath(
        value if scheme == "" else url2pathname(parsed.path))
    if not os.path.isabs(path):
        return None
    if os.path.isdir(path):
        return {"type": "folder", "target": path}
    if path.endswith(".desktop"):
        if not os.path.isfile(path):
            return None
        desktop_id = os.path.basename(path)
        if desktop_lookup is not None and not desktop_lookup(desktop_id):
            return None
        return {"type": "application", "target": desktop_id}
    if os.path.isfile(path):
        return {"type": "file", "target": path}
    return None


class PanelStore(object):
    def __init__(self, path=None):
        self.path = os.path.abspath(path or panel_config_path())
        self.directory = os.path.dirname(self.path)
        self._mutex = threading.RLock()
        self._lock_depth = 0

    @contextmanager
    def _locked(self):
        # The GNOME Shell store uses flock(1) on this same persistent inode.
        # Never unlink the lock file: a replaced inode would allow two owners.
        if not self._mutex.acquire(False):
            raise ValueError("面板配置正在被修改，请稍后重试。")
        descriptor = None
        try:
            if self._lock_depth == 0:
                os.makedirs(self.directory, mode=0o700, exist_ok=True)
                descriptor = os.open(self.path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError("面板配置正在被修改，请稍后重试。")
            self._lock_depth += 1
            try:
                yield
            finally:
                self._lock_depth -= 1
        finally:
            if descriptor is not None:
                os.close(descriptor)
            self._mutex.release()

    @staticmethod
    def _read(path):
        with io.open(path, "r", encoding="utf-8") as stream:
            return json.load(stream)

    def load(self):
        with self._locked():
            return self._load_unlocked()

    def _load_unlocked(self):
        if not os.path.isdir(self.directory):
            os.makedirs(self.directory, 0o700)
        if not os.path.exists(self.path):
            defaults = create_default_panel()
            self.save(defaults, create_backup=False)
            return {"config": defaults, "warnings": [], "source": "defaults"}
        try:
            result = normalize_panel(self._read(self.path))
            result["source"] = "primary"
            return result
        except (OSError, UnsupportedConfigVersion):
            raise
        except (ValueError, TypeError) as primary_error:
            backup_path = self.path + ".bak"
            result = None
            if os.path.exists(backup_path):
                try:
                    result = normalize_panel(self._read(backup_path))
                except UnsupportedConfigVersion:
                    raise
                except (OSError, ValueError, TypeError):
                    pass
            saved = preserve_invalid_config(self.path)
            if result is not None:
                result["warnings"].insert(
                    0, "面板主配置损坏，已从备份恢复；原文件保存在 {0}：{1}".format(saved, primary_error))
                result["source"] = "backup"
                self.save(result["config"], create_backup=False)
                return result
            defaults = create_default_panel()
            self.save(defaults, create_backup=False)
            return {"config": defaults,
                    "warnings": ["面板配置损坏，已恢复为空面板；原文件保存在 {0}：{1}".format(saved, primary_error)],
                    "source": "defaults-recovery"}

    def save(self, config, create_backup=True):
        with self._locked():
            return self._save_unlocked(config, create_backup)

    def update(self, mutator):
        """Read, validate and write under one cross-process lock.

        A callback returning False represents a cancelled/no-op operation and
        leaves both the primary file and its backup untouched.
        """
        with self._locked():
            config = self._load_unlocked()["config"]
            if mutator(config) is False:
                return config
            return self._save_unlocked(config)

    def _save_unlocked(self, config, create_backup=True):
        normalized = normalize_panel(config)["config"]
        if not os.path.isdir(self.directory):
            os.makedirs(self.directory, 0o700)
        if create_backup and os.path.exists(self.path):
            try:
                normalize_panel(self._read(self.path))
                backup_temp = self.path + ".bak.tmp"
                shutil.copyfile(self.path, backup_temp)
                os.replace(backup_temp, self.path + ".bak")
            except (OSError, UnsupportedConfigVersion):
                raise
            except (ValueError, TypeError):
                preserve_invalid_config(self.path)
        descriptor, temporary = tempfile.mkstemp(
            prefix="panel-v1.", suffix=".tmp", dir=self.directory)
        try:
            with io.open(descriptor, "w", encoding="utf-8", closefd=True) as stream:
                json.dump(normalized, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return normalized

FAVICON_MAX_BYTES = 256 * 1024

_FAVICON_MAGICS = (
    bytes((0x89, 0x50, 0x4E, 0x47)),   # PNG
    bytes((0x00, 0x00, 0x01, 0x00)),   # ICO
    bytes((0xFF, 0xD8, 0xFF)),         # JPEG
    bytes((0x47, 0x49, 0x46)),         # GIF
    bytes((0x42, 0x4D)),               # BMP
)


def favicon_url(target):
    # 站点图标地址：直接向目标网站请求 /favicon.ico，不经第三方服务。
    parsed = urlparse(str(target or "").strip())
    host = (parsed.netloc or "").strip().lower()
    if parsed.scheme.lower() not in ("http", "https") or not host:
        return None
    return "https://" + host + "/favicon.ico"


def is_valid_favicon(data):
    # 校验下载内容：常见图片格式且大小合理，防止把错误页存成图标。
    if not isinstance(data, (bytes, bytearray)):
        return False
    if len(data) < 24 or len(data) > FAVICON_MAX_BYTES:
        return False
    prefix = bytes(data[:4])
    return any(prefix.startswith(magic) for magic in _FAVICON_MAGICS)


def favicon_cache_path(cache_directory, target):
    parsed = urlparse(str(target or "").strip())
    host = (parsed.netloc or "").strip().lower()
    if parsed.scheme.lower() not in ("http", "https") or not host:
        return None
    return os.path.join(cache_directory, host + ".ico")
