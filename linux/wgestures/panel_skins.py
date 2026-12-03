"""Shared, bundled quick-panel palettes; never read theme code from user data."""
import json
import os


def _load_catalog():
    paths = (
        os.path.join(os.path.dirname(__file__), "..", "defaults", "panel-skins.json"),
        os.path.join(os.path.dirname(__file__), "..", "..", "gnome-extension",
                     "defaults", "panel-skins.json"),
        "/usr/share/gnome-shell/extensions/wgestures@yingdev.com/defaults/panel-skins.json",
    )
    for path in paths:
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as stream:
                return json.load(stream)
    raise RuntimeError("缺少内置面板皮肤，请重新安装 CrossGestures。")


CATALOG = _load_catalog()
SKINS = dict((skin["id"], skin) for skin in CATALOG["skins"])
SKIN_CHOICES = [{"id": "system", "name": "跟随系统"}] + [
    {"id": skin["id"], "name": skin["name"]} for skin in CATALOG["skins"]]


def resolve_skin(identity, dark=False):
    return SKINS.get(identity, CATALOG["systemDark" if dark else "systemLight"])
