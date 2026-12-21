"""
Bluefaces Studio Updater

Looks at the extension repository called "Bluefaces studio addons" (on startup, then every
30 minutes) and tells the animator when an installed studio add-on has a newer version:

  * 3D Viewport sidebar (N) > "Studio" tab: "1 update waiting" / "All up to date", with
    Update buttons, the installed versions and a Check Now button
  * red notice in the top bar and the status bar while updates are waiting
  * Help > Check Studio Add-on Updates
"""

import functools
import json
import os
import re
import threading
import time
import urllib.request

import bpy
from bpy.props import StringProperty
from bpy.types import Operator, Panel

REPO_NAME = "Bluefaces studio addons"       # name of the repository in Preferences
REPO_URL_HINT = "bluefaces-studio-addons"   # fallback: match on the repository URL
CHECK_INTERVAL = 30 * 60                    # seconds between checks while Blender is open
RETRY_AFTER_FAILURE = 120                   # seconds before retrying a failed download
TICK = 5.0                                  # seconds between local re-checks / redraws
UPDATING_TIMEOUT = 120                      # stop showing "Updating..." after this long

_state = {
    "index": None,      # {pkg_id: (name, latest_version)} from the last remote check
    "outdated": {},     # {pkg_id: (name, installed_version, latest_version)}
    "running": False,   # a remote check is in progress
    "ran_at": None,     # time of the last finished remote check
    "failed": False,    # the last remote check could not download the index
    "updating": {},     # {pkg_id: start time}
}


def _log(*args):
    print("[Bluefaces updater]", *args)


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

def _online():
    return getattr(bpy.app, "online_access", True)


def _norm(text):
    return re.sub(r"\s+", " ", text.strip().lower())


def _version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v))


def _find_repo(prefs):
    """(index, repo) of the studio repository in Preferences > Get Extensions, or None."""
    want = _norm(REPO_NAME)
    for i, repo in enumerate(prefs.extensions.repos):
        if not getattr(repo, "use_remote_url", False) or not getattr(repo, "enabled", True):
            continue
        url = (repo.remote_url or "").lower()
        if _norm(repo.name) == want or REPO_URL_HINT in url:
            return i, repo
    return None


def _index_url(repo):
    url = (repo.remote_url or "").strip().split("?")[0]
    if not url.endswith(".json"):
        url = url.rstrip("/") + "/index.json"
    return url


def _local_version(repo, pkg_id):
    """Installed version of an extension from `repo`, read from its manifest on disk."""
    import tomllib
    path = os.path.join(repo.directory, pkg_id, "blender_manifest.toml")
    try:
        with open(path, "rb") as f:
            return tomllib.load(f).get("version")
    except Exception:
        return None


def _redraw_all():
    try:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                area.tag_redraw()
    except Exception:
        pass


def _open_extensions_prefs():
    try:
        bpy.ops.screen.userpref_show(section='EXTENSIONS')
    except Exception:
        pass


# ----------------------------------------------------------------------------
# Remote check (background thread: no bpy access in here)
# ----------------------------------------------------------------------------

def _fetch_index(url):
    index = None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "bluefaces-updater"})
        with urllib.request.urlopen(req, timeout=8) as response:
            data = json.load(response)
        found = {}
        for entry in data.get("data", []):
            pkg_id, version = entry.get("id"), entry.get("version")
            if not pkg_id or not version:
                continue
            if pkg_id not in found or _version_tuple(version) > _version_tuple(found[pkg_id][1]):
                found[pkg_id] = (entry.get("name") or pkg_id, version)
        index = found
    except Exception as e:
        _log("download failed:", e)
    finally:
        if index is not None:
            _state["index"] = index
        _state["failed"] = index is None
        _state["ran_at"] = time.time()
        _state["running"] = False


def _start_check(repo):
    if _state["running"]:
        return
    url = _index_url(repo)
    _log("checking", url)
    _state["running"] = True
    threading.Thread(target=_fetch_index, args=(url,), daemon=True).start()


# ----------------------------------------------------------------------------
# Main-thread logic
# ----------------------------------------------------------------------------

def _recompute():
    """Compare installed versions with the last remote index. Returns True if it changed."""
    outdated = {}
    index = _state["index"]
    found = _find_repo(bpy.context.preferences)
    if index and found:
        _, repo = found
        for pkg_id, (name, latest) in index.items():
            installed = _local_version(repo, pkg_id)  # None = not installed -> ignore
            if installed and _version_tuple(latest) > _version_tuple(installed):
                outdated[pkg_id] = (name, installed, latest)

    now = time.time()
    for pkg_id, started in list(_state["updating"].items()):
        if pkg_id not in outdated or now - started > UPDATING_TIMEOUT:
            del _state["updating"][pkg_id]

    changed = outdated != _state["outdated"]
    _state["outdated"] = outdated
    return changed


def _timer():
    try:
        if _online() and not _state["running"]:
            wait = RETRY_AFTER_FAILURE if _state["failed"] else CHECK_INTERVAL
            due = _state["ran_at"] is None or time.time() - _state["ran_at"] >= wait
            found = _find_repo(bpy.context.preferences) if due else None
            if found:
                _start_check(found[1])

        changed = _recompute()
        if changed:
            _log("out of date:", _state["outdated"] or "nothing")
        if changed or _state["outdated"] or _state["running"]:
            _redraw_all()
    except Exception:
        import traceback
        traceback.print_exc()  # keep the timer alive
    return TICK


def _poll_check():
    """After Check Now: wait for the download, then refresh the UI."""
    if _state["running"]:
        return 0.5
    _recompute()
    _redraw_all()
    return None


def _install_after_sync(repo_index, pkg_id):
    try:
        window = bpy.context.window_manager.windows[0]
        with bpy.context.temp_override(window=window):
            bpy.ops.extensions.package_install(
                'INVOKE_DEFAULT', repo_index=repo_index, pkg_id=pkg_id)
    except Exception as e:
        _log("install failed:", e)
        _state["updating"].pop(pkg_id, None)
        _open_extensions_prefs()
    _redraw_all()
    return None  # run once


# ----------------------------------------------------------------------------
# Operators
# ----------------------------------------------------------------------------

class BFU_OT_update_addon(Operator):
    bl_idname = "bfu.update_addon"
    bl_label = "Update"
    bl_description = "Download and install the newest version of this add-on"

    pkg_id: StringProperty(options={'HIDDEN'})

    def execute(self, context):
        if not _online():
            self.report({'ERROR'}, "Turn on Preferences > System > Network > "
                                   "Allow Online Access, then try again.")
            return {'CANCELLED'}

        found = _find_repo(context.preferences)
        if found is None:
            self.report({'ERROR'}, f"Repository '{REPO_NAME}' not found in "
                                   "Preferences > Get Extensions.")
            _open_extensions_prefs()
            return {'CANCELLED'}
        repo_index = found[0]

        _state["updating"][self.pkg_id] = time.time()
        try:
            bpy.ops.extensions.repo_sync('INVOKE_DEFAULT', repo_index=repo_index)
        except Exception:
            pass  # the install still works from the last known index
        # give the repository sync a moment, then install
        bpy.app.timers.register(
            functools.partial(_install_after_sync, repo_index, self.pkg_id),
            first_interval=5.0)
        return {'FINISHED'}


class BFU_OT_check_now(Operator):
    bl_idname = "bfu.check_now"
    bl_label = "Check Studio Add-on Updates"
    bl_description = "Check the Bluefaces studio repository for add-on updates now"

    def execute(self, context):
        if not _online():
            self.report({'ERROR'}, "Online access is off. Turn on Preferences > System > "
                                   "Network > Allow Online Access.")
            return {'CANCELLED'}
        found = _find_repo(context.preferences)
        if found is None:
            names = ", ".join(r.name for r in context.preferences.extensions.repos)
            self.report({'ERROR'}, f"Repository '{REPO_NAME}' not found. "
                                   f"Repositories in Preferences: {names}")
            return {'CANCELLED'}
        _start_check(found[1])
        bpy.app.timers.register(_poll_check, first_interval=0.5)
        self.report({'INFO'}, "Checking for studio add-on updates...")
        _redraw_all()
        return {'FINISHED'}


class BFU_OT_open_prefs(Operator):
    bl_idname = "bfu.open_prefs"
    bl_label = "Open Extensions Preferences"

    def execute(self, context):
        _open_extensions_prefs()
        return {'FINISHED'}


# ----------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------

def _draw_notice(layout):
    """Red 'X is out of date: [Update]' rows (top bar and status bar)."""
    for pkg_id, (name, installed, latest) in _state["outdated"].items():
        row = layout.row(align=True)
        if pkg_id in _state["updating"]:
            row.label(text=f"Updating {name}...", icon='SORTTIME')
            continue
        row.alert = True  # red
        row.label(text=f"{name} is out of date:", icon='ERROR')
        op = row.operator("bfu.update_addon", text="Update")
        op.pkg_id = pkg_id


def _topbar_draw(self, context):
    if context.region.alignment == 'RIGHT':
        _draw_notice(self.layout)


def _statusbar_draw(self, context):
    _draw_notice(self.layout)  # the status bar has no left/right split


def _help_menu(self, context):
    self.layout.separator()
    self.layout.operator("bfu.check_now", icon='FILE_REFRESH')


class BFU_PT_panel(Panel):
    bl_label = "Studio Updates"
    bl_idname = "BFU_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Studio"

    def draw_header(self, context):
        n = len(_state["outdated"])
        if n:
            self.layout.label(text=str(n), icon='ERROR')

    def draw(self, context):
        layout = self.layout

        if not _online():
            box = layout.box()
            box.alert = True
            box.label(text="Online access is off", icon='ERROR')
            box.label(text="Preferences > System > Network")
            box.label(text="> Allow Online Access")
            return

        found = _find_repo(context.preferences)
        if found is None:
            box = layout.box()
            box.alert = True
            box.label(text="Repository not found", icon='ERROR')
            box.label(text=f"Add '{REPO_NAME}'")
            box.label(text="in Preferences > Get Extensions")
            box.operator("bfu.open_prefs", icon='PREFERENCES')
            return
        repo = found[1]

        if _state["index"] is None:
            if _state["running"] or _state["ran_at"] is None:
                layout.label(text="Checking for updates...", icon='SORTTIME')
            else:
                box = layout.box()
                box.alert = True
                box.label(text="Could not reach the update server", icon='ERROR')
                box.label(text="Will retry automatically")
            layout.operator("bfu.check_now", icon='FILE_REFRESH')
            return

        outdated = _state["outdated"]
        if outdated:
            box = layout.box()
            box.alert = True
            n = len(outdated)
            box.label(text=f"{n} update{'s' if n != 1 else ''} waiting", icon='ERROR')
            for pkg_id, (name, installed, latest) in outdated.items():
                col = box.column(align=True)
                col.label(text=name)
                row = col.row(align=True)
                row.label(text=f"{installed} > {latest}")
                if pkg_id in _state["updating"]:
                    row.label(text="Updating...", icon='SORTTIME')
                else:
                    op = row.operator("bfu.update_addon", text="Update", icon='IMPORT')
                    op.pkg_id = pkg_id
        else:
            layout.label(text="No updates - all up to date", icon='CHECKMARK')

        col = layout.column(align=True)
        for pkg_id, (name, latest) in _state["index"].items():
            installed = _local_version(repo, pkg_id)
            if installed:
                col.label(text=f"{name}  {installed}")

        layout.operator("bfu.check_now", icon='FILE_REFRESH')
        if _state["ran_at"]:
            layout.label(text="Last checked " + time.strftime(
                "%H:%M", time.localtime(_state["ran_at"])))


# ----------------------------------------------------------------------------
# Registration
# ----------------------------------------------------------------------------

_classes = (BFU_OT_update_addon, BFU_OT_check_now, BFU_OT_open_prefs, BFU_PT_panel)

# (header class name, draw function): each is attached separately so that one missing
# UI class can never stop the rest of the add-on from loading
_HOOKS = (
    ("TOPBAR_HT_upper_bar", _topbar_draw),
    ("STATUSBAR_HT_header", _statusbar_draw),
    ("TOPBAR_MT_help", _help_menu),
)


def register():
    for c in _classes:
        bpy.utils.register_class(c)
    for name, fn in _HOOKS:
        try:
            getattr(bpy.types, name).append(fn)
        except Exception as e:
            _log(f"could not attach to {name}:", e)
    bpy.app.timers.register(_timer, first_interval=3.0, persistent=True)
    _log("loaded")


def unregister():
    if bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    for name, fn in _HOOKS:
        try:
            getattr(bpy.types, name).remove(fn)
        except Exception:
            pass
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
