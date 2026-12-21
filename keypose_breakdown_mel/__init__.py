import re

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import Operator, Panel, PropertyGroup, UIList

KEYPOSE_TRACK_NAME = "Keypose"
KEYPOSE_INTERP = 'CONSTANT'    # interpolation of the keys made by Create Keypose Layer
ADDED_INTERP = 'CONSTANT'    # interpolation of every key added afterwards (breakdowns, extend)
SOURCE_TAG = "kpb_source"  # custom property on a Keypose action -> source track name

_BONE_RE = re.compile(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]')


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

class ToolError(Exception):
    """Raised for user-facing validation errors."""


def bone_name_from_path(data_path):
    m = _BONE_RE.match(data_path)
    if not m:
        return None
    return m.group(1).replace('\\"', '"').replace("\\\\", "\\")


def get_channelbag(action, slot, ensure=False):
    """Return the channelbag of `action` for `slot` (Blender 4.4+/5.x layered actions)."""
    if action is None or slot is None:
        return None
    for layer in action.layers:
        for strip in layer.strips:
            if strip.type == 'KEYFRAME':
                cb = strip.channelbag(slot, ensure=ensure)
                if cb is not None:
                    return cb
    return None


def strip_slot(strip):
    """The action slot used by an NLA strip (falls back to the first slot)."""
    slot = getattr(strip, "action_slot", None)
    if slot is None and strip.action is not None and len(strip.action.slots):
        slot = strip.action.slots[0]
    return slot


def map_frame(strip, frame):
    """Scene frame -> action frame for an NLA strip. None if outside the strip."""
    if frame < strip.frame_start or frame > strip.frame_end:
        return None
    a0, a1 = strip.action_frame_start, strip.action_frame_end
    scale = strip.scale or 1.0
    cycle = (a1 - a0) * scale
    local = frame - strip.frame_start
    if cycle > 0.0:
        n = int(local // cycle)
        if n >= strip.repeat:
            local = cycle
        else:
            local -= n * cycle
    t = local / scale
    return (a1 - t) if strip.use_reverse else (a0 + t)


def sample_track(track, frame, bone_filter=None):
    """
    Evaluate the F-Curves of the strips of `track` that cover `frame`.
    bone_filter: None = all channels, otherwise a set of bone names (bone channels only).
    Returns {(data_path, index): (value, group_name)} or None if no strip covers it.
    """
    result = None
    for strip in track.strips:
        if strip.type != 'CLIP' or strip.mute or strip.action is None:
            continue
        action_frame = map_frame(strip, frame)
        if action_frame is None:
            continue
        cb = get_channelbag(strip.action, strip_slot(strip))
        if cb is None:
            continue
        if result is None:
            result = {}
        for fc in cb.fcurves:
            if len(fc.keyframe_points) == 0:
                continue
            if bone_filter is not None:
                if bone_name_from_path(fc.data_path) not in bone_filter:
                    continue
            group = fc.group.name if fc.group else ""
            result[(fc.data_path, fc.array_index)] = (fc.evaluate(action_frame), group)
    return result or None


def insert_key(cb, data_path, index, group, frame, value, key_type, interp='CONSTANT'):
    fc = cb.fcurves.find(data_path, index=index)
    if fc is None:
        fc = cb.fcurves.new(data_path, index=index, group_name=group)
    kp = fc.keyframe_points.insert(frame, value, options={'FAST'})
    kp.interpolation = interp
    kp.type = key_type
    fc.update()


def existing_key_frames(cb):
    frames = set()
    for fc in cb.fcurves:
        for kp in fc.keyframe_points:
            frames.add(round(kp.co[0], 4))
    return frames


def keypose_tracks(anim_data):
    """All Keypose layers on the rig as [(track, strip)], bottom to top."""
    found = []
    for track in anim_data.nla_tracks:
        for strip in track.strips:
            if strip.type == 'CLIP' and strip.action and SOURCE_TAG in strip.action:
                found.append((track, strip))
                break
    return found


def keypose_for_source(ad, source):
    """Newest Keypose layer that was built from `source`."""
    matches = [(t, s) for t, s in keypose_tracks(ad) if s.action[SOURCE_TAG] == source.name]
    if not matches:
        raise ToolError(f"No Keypose layer found for '{source.name}'. "
                        "Create a Keypose Layer first.")
    return matches[-1]


def frame_types(cb):
    """{action frame: set of keyframe types} for every key in the channelbag."""
    result = {}
    for fc in cb.fcurves:
        for kp in fc.keyframe_points:
            result.setdefault(round(kp.co[0], 4), set()).add(kp.type)
    return result


def identity_strip(strip):
    return strip.scale == 1.0 and strip.repeat == 1.0 and not strip.use_reverse


def frame_to_action(strip, frame, allow_extend):
    """Scene frame -> action frame. With allow_extend, frames outside the strip are
    mapped too (only for unscaled, unrepeated, unreversed strips)."""
    af = map_frame(strip, frame)
    if af is not None:
        return af
    if allow_extend and identity_strip(strip):
        return frame - (strip.frame_start - strip.action_frame_start)
    return None


def refit_strip(track, strip, action, slot):
    """Resize `strip` in place so it covers the action's current frame range.

    The strip is never removed/recreated: Blender keeps internal pointers to NLA strips
    (tweak mode, active strip, depsgraph), and deleting one under it can crash."""
    new0, new1 = action.frame_range
    if (abs(new0 - strip.action_frame_start) < 1e-4
            and abs(new1 - strip.action_frame_end) < 1e-4):
        return strip

    offset = strip.frame_start - strip.action_frame_start
    was_locked = track.lock
    track.lock = False
    try:
        # order matters: each setter clamps against the other end
        if new0 >= strip.action_frame_end:
            strip.action_frame_end = new1
            strip.action_frame_start = new0
        else:
            strip.action_frame_start = new0
            strip.action_frame_end = new1
        strip.frame_start_ui = new0 + offset  # moves the strip, end frame follows
    finally:
        track.lock = was_locked
    return strip


def unique_track_name(ad, base):
    names = {t.name for t in ad.nla_tracks}
    if base not in names:
        return base
    i = 1
    while f"{base}.{i:03d}" in names:
        i += 1
    return f"{base}.{i:03d}"


def validate(context):
    """Checks shared by both create operators. Returns (obj, anim_data, settings, bones)."""
    obj = context.object
    if obj is None or obj.type != 'ARMATURE' or not obj.select_get():
        raise ToolError("Select a rig (armature object).")
    if obj.mode != 'POSE':
        raise ToolError("The rig must be in Pose Mode.")

    ad = obj.animation_data
    layers = []
    if ad:
        layers = [t for t in ad.nla_tracks if any(s.action for s in t.strips)]
    if not layers:
        raise ToolError("The rig has no animation layer (NLA track with an action).")

    if ad.use_tweak_mode:
        raise ToolError("Exit NLA Tweak Mode first (Tab in the NLA editor), then try again.")

    settings = context.scene.keypose_tool
    if len(settings.items) == 0:
        raise ToolError("Add at least one keyframe to the set.")

    bones = None
    if settings.selected_bones_only:
        bones = {pb.name for pb in (context.selected_pose_bones or [])}
        if not bones:
            raise ToolError("'Selected bones only' is on, but no bones are selected.")
    return obj, ad, settings, bones


def resolve_source_track(ad, settings):
    track = ad.nla_tracks.get(settings.source_track) if settings.source_track else None
    if track is None:
        track = ad.nla_tracks.active
    if track is None or not any(s.action for s in track.strips):
        raise ToolError("Choose a source animation layer that contains an action.")
    return track


def sample_set(track, frames, bones):
    """Sample every frame; returns ({frame: samples}, [skipped frames])."""
    samples, skipped = {}, []
    for f in frames:
        s = sample_track(track, f, bones)
        if s:
            samples[f] = s
        else:
            skipped.append(f)
    return samples, skipped


# ----------------------------------------------------------------------------
# Data
# ----------------------------------------------------------------------------

class KPB_Frame(PropertyGroup):
    frame: IntProperty(name="Frame")


class KPB_Settings(PropertyGroup):
    source_track: StringProperty(
        name="Source Layer",
        description="Animation layer (NLA track) the keyframe set is read from. "
                    "Defaults to the active NLA track",
    )
    selected_bones_only: BoolProperty(
        name="Selected Bones Only",
        description="Only key the currently selected bones instead of the full pose",
        default=False,
    )
    items: CollectionProperty(type=KPB_Frame)
    index: IntProperty(default=0)


# ----------------------------------------------------------------------------
# Operators
# ----------------------------------------------------------------------------

class KPB_OT_add_frame(Operator):
    bl_idname = "kpb.add_frame"
    bl_label = "Add to Set"
    bl_description = "Add the current frame to the keyframe set"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        s = context.scene.keypose_tool
        frame = context.scene.frame_current
        frames = {i.frame for i in s.items}
        if frame in frames:
            self.report({'INFO'}, f"Frame {frame} is already in the set.")
            return {'CANCELLED'}
        frames.add(frame)
        s.items.clear()
        for f in sorted(frames):
            s.items.add().frame = f
        return {'FINISHED'}


class KPB_OT_remove_frame(Operator):
    bl_idname = "kpb.remove_frame"
    bl_label = "Remove"
    bl_description = "Remove the selected frame from the set"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        s = context.scene.keypose_tool
        if 0 <= s.index < len(s.items):
            s.items.remove(s.index)
            s.index = max(0, min(s.index, len(s.items) - 1))
        return {'FINISHED'}


class KPB_OT_clear_set(Operator):
    bl_idname = "kpb.clear_set"
    bl_label = "Clear"
    bl_description = "Empty the keyframe set"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        context.scene.keypose_tool.items.clear()
        return {'FINISHED'}


class KPB_OT_create_keypose(Operator):
    bl_idname = "kpb.create_keypose"
    bl_label = "Create Keypose Layer"
    bl_description = ("Create a new NLA layer from the keyframe set (linear, Replace) "
                      "and lock the source layer. With Selected Bones Only the source "
                      "stays enabled so unselected bones keep playing")
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            obj, ad, settings, bones = validate(context)
            source = resolve_source_track(ad, settings)

            frames = sorted(i.frame for i in settings.items)
            samples, skipped = sample_set(source, frames, bones)
            if not samples:
                raise ToolError(
                    f"Nothing to key: the set's frames are outside '{source.name}'"
                    + (" or the selected bones have no animation there." if bones else "."))

            # --- build the action (slotted/layered action, Blender 5.x) ---
            action = bpy.data.actions.new(f"{obj.name}_Keypose")
            slot = action.slots.new('OBJECT', obj.name)
            layer = action.layers.new("Layer")
            kstrip = layer.strips.new(type='KEYFRAME')
            cb = kstrip.channelbag(slot, ensure=True)

            for f, chans in samples.items():
                for (path, idx), (value, group) in chans.items():
                    insert_key(cb, path, idx, group, f, value, 'KEYFRAME', KEYPOSE_INTERP)
            action[SOURCE_TAG] = source.name

            # --- new NLA track on top, Replace ---
            name = unique_track_name(ad, KEYPOSE_TRACK_NAME)
            track = ad.nla_tracks.new(prev=ad.nla_tracks[-1])
            track.name = name
            start = int(action.frame_range[0])
            nla_strip = track.strips.new(name, start, action)
            try:
                nla_strip.action_slot = slot
            except Exception:
                pass
            nla_strip.blend_type = 'REPLACE'
            nla_strip.extrapolation = 'HOLD'

            # --- lock source; mute it only when the layer replaces the full pose ---
            source.lock = True
            if bones is None:
                source.mute = True

            ad.nla_tracks.active = track
            settings.source_track = source.name  # breakdown pass reads from the same layer
            settings.items.clear()
        except ToolError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}

        msg = f"'{track.name}' created with {len(samples)} keyframe(s)"
        msg += f" on {len(bones)} bone(s)." if bones else "."
        if skipped:
            msg += f" Skipped (no data in source layer): {', '.join(map(str, skipped))}."
            self.report({'WARNING'}, msg)
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}


class KPB_OT_create_breakdown(Operator):
    bl_idname = "kpb.create_breakdown"
    bl_label = "Create Breakdown Layer"
    bl_description = ("Add the set's frames as breakdown keyframes to the newest Keypose "
                      "layer built from the Source layer. Only channels the Keypose layer "
                      "already has are keyed")
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            obj, ad, settings, bones = validate(context)

            source = resolve_source_track(ad, settings)
            kp_track, kp_strip = keypose_for_source(ad, source)
            action = kp_strip.action

            cb = get_channelbag(action, strip_slot(kp_strip))
            if cb is None:
                raise ToolError("Keypose action has no animation data.")

            owned = {(fc.data_path, fc.array_index) for fc in cb.fcurves}
            a_start, a_end = action.frame_range
            taken = existing_key_frames(cb)

            frames = sorted(i.frame for i in settings.items)
            samples, no_source = sample_set(source, frames, bones)

            added, outside, clashes = [], [], []
            for f, chans in samples.items():
                af = map_frame(kp_strip, f)
                if af is None or af < a_start or af > a_end:
                    outside.append(f)
                    continue
                if round(af, 4) in taken:
                    clashes.append(f)
                    continue
                keys = {k: v for k, v in chans.items() if k in owned}
                if not keys:
                    continue
                for (path, idx), (value, group) in keys.items():
                    insert_key(cb, path, idx, group, af, value, 'BREAKDOWN', ADDED_INTERP)
                added.append(f)

            if not added:
                raise ToolError("No breakdown keys were created (frames were outside the "
                                "Keypose range, already keyposes, outside the source layer, "
                                "or the bones aren't part of this Keypose layer).")

            settings.items.clear()
        except ToolError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}

        msg = f"Added {len(added)} breakdown keyframe(s) to '{kp_track.name}'."
        notes = []
        if outside:
            notes.append(f"outside Keypose range: {', '.join(map(str, outside))}")
        if clashes:
            notes.append(f"already a keypose: {', '.join(map(str, clashes))}")
        if no_source:
            notes.append(f"outside source layer: {', '.join(map(str, no_source))}")
        if notes:
            self.report({'WARNING'}, msg + " Skipped - " + "; ".join(notes) + ".")
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}


# ----------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------

class KPB_OT_extend_keypose(Operator):
    bl_idname = "kpb.extend_keypose"
    bl_label = "Extend Keypose Layer"
    bl_description = ("Add the set's frames to the existing Keypose layer built from the "
                      "Source layer. Frames outside its current range extend the layer")
    bl_options = {'REGISTER', 'UNDO'}

    key_type: EnumProperty(
        items=[('KEYFRAME', "Keypose", ""), ('BREAKDOWN', "Breakdown", "")],
        default='KEYFRAME',
        options={'HIDDEN'},
    )

    def execute(self, context):
        is_pose = self.key_type == 'KEYFRAME'
        label = "keypose(s)" if is_pose else "breakdown(s)"
        try:
            obj, ad, settings, bones = validate(context)
            source = resolve_source_track(ad, settings)
            kp_track, kp_strip = keypose_for_source(ad, source)
            action = kp_strip.action
            slot = strip_slot(kp_strip)
            cb = get_channelbag(action, slot)
            if cb is None:
                raise ToolError("Keypose action has no animation data.")

            owned = {(fc.data_path, fc.array_index) for fc in cb.fcurves}
            types_at = frame_types(cb)

            frames = sorted(i.frame for i in settings.items)
            samples, no_source = sample_set(source, frames, bones)

            added, converted, clashes, unmappable = [], [], [], []
            for f, chans in samples.items():
                af = frame_to_action(kp_strip, f, True)
                if af is None:
                    unmappable.append(f)
                    continue
                existing = types_at.get(round(af, 4))
                if existing and (not is_pose or existing == {'KEYFRAME'}):
                    clashes.append(f)
                    continue
                # keyposes may bring in new bones; breakdowns only use existing channels
                keys = chans if is_pose else {k: v for k, v in chans.items() if k in owned}
                if not keys:
                    continue
                for (path, idx), (value, group) in keys.items():
                    insert_key(cb, path, idx, group, af, value, self.key_type, ADDED_INTERP)
                (converted if existing else added).append(f)

            if not added and not converted:
                raise ToolError("Nothing was added (frames were already keyposes, outside the "
                                "source layer, or the bones aren't part of this Keypose layer).")

            refit_strip(kp_track, kp_strip, action, slot)
            settings.items.clear()
        except ToolError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}

        msg = f"Added {len(added) + len(converted)} {label} to '{kp_track.name}'."
        notes = []
        if converted:
            notes.append(f"converted breakdown -> keypose: {', '.join(map(str, converted))}")
        if clashes:
            notes.append(f"already keyed: {', '.join(map(str, clashes))}")
        if unmappable:
            notes.append("can't extend a scaled/repeated/reversed strip: "
                         + ", ".join(map(str, unmappable)))
        if no_source:
            notes.append(f"outside source layer: {', '.join(map(str, no_source))}")
        if notes:
            self.report({'WARNING'}, msg + " " + "; ".join(notes) + ".")
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}


class KPB_UL_frames(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        layout.label(text=f"Frame {item.frame}", icon='DECORATE_KEYFRAME')


class KPB_PT_panel(Panel):
    bl_label = "Keypose & Breakdown"
    bl_idname = "KPB_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Keypose"

    def draw(self, context):
        layout = self.layout
        obj = context.object
        s = context.scene.keypose_tool

        if obj is None or obj.type != 'ARMATURE':
            layout.label(text="Select a rig and enter Pose Mode", icon='INFO')
        elif obj.mode != 'POSE':
            layout.label(text="Enter Pose Mode", icon='INFO')

        # --- layers ---
        if obj and obj.animation_data:
            ad = obj.animation_data
            layout.prop_search(s, "source_track", ad, "nla_tracks",
                               text="Source", icon='NLA')
            layout.prop(s, "selected_bones_only")
            layout.operator("kpb.create_keypose", icon='KEYFRAME_HLT')
            layout.operator("kpb.create_breakdown", icon='KEYFRAME')
        else:
            layout.label(text="No animation layers on rig", icon='ERROR')

        # --- set ---
        layout.separator()
        row = layout.row(align=True)
        row.operator("kpb.add_frame", icon='ADD')
        row.operator("kpb.clear_set", icon='X')

        layout.label(text="Keyframes in set:")
        row = layout.row()
        row.template_list("KPB_UL_frames", "", s, "items", s, "index", rows=4)
        col = row.column(align=True)
        col.operator("kpb.remove_frame", icon='REMOVE', text="")


class KPB_PT_extend_panel(Panel):
    bl_label = "Extend Keypose Layer"
    bl_idname = "KPB_PT_extend_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Keypose"
    bl_parent_id = "KPB_PT_panel"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        layout.label(text="Adds the set above to the existing layer")
        op = layout.operator("kpb.extend_keypose", text="Add Keyposes", icon='KEYFRAME_HLT')
        op.key_type = 'KEYFRAME'
        op = layout.operator("kpb.extend_keypose", text="Add Breakdowns", icon='KEYFRAME')
        op.key_type = 'BREAKDOWN'


# ----------------------------------------------------------------------------
# Registration
# ----------------------------------------------------------------------------

classes = (
    KPB_Frame,
    KPB_Settings,
    KPB_OT_add_frame,
    KPB_OT_remove_frame,
    KPB_OT_clear_set,
    KPB_OT_create_keypose,
    KPB_OT_create_breakdown,
    KPB_OT_extend_keypose,
    KPB_UL_frames,
    KPB_PT_panel,
    KPB_PT_extend_panel,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.keypose_tool = PointerProperty(type=KPB_Settings)


def unregister():
    del bpy.types.Scene.keypose_tool
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


if __name__ == "__main__":
    try:
        unregister()
    except Exception:
        pass
    register()
#v3 update test 

