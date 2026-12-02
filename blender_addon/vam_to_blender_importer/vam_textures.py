"""
VaM2Blender & UE v3.0 — Blender Quick Texture Studio (便捷贴图工作台)
=====================================================================
One-stop sidebar UI for VaM character textures (Face/Torso/Limbs/Genitals/Lips/
Irises/Sclera/Eyelashes/Clothing):
- One-click Replace Image (auto-syncs Face UDIM materials: Face/Lips/Nostrils/Ears/EyeSocket/Head)
- One-click Quick Texture Paint mode setup
- Live non-destructive Color/Makeup adjustments (Hue/Sat/Val, Bright/Contrast, Tint Mix)
  + Fast NumPy Bake directly into a live editable Image buffer for VaM round-trip & UE5 export
- External image editor launch + Reload All Modified Textures
- One-click Restore Original VaM texture
"""

import os
import subprocess
import sys

import bpy
import numpy as np
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    StringProperty,
)
from bpy_extras.io_utils import ImportHelper

from . import vam_core_math as vcm
from . import vam_lookdev
from . import vam_roundtrip


FACE_UDIM_MATS = {"face", "lips", "nostrils", "ears", "eyesocket", "head"}
EYES_LIPS_MATS = {"lips", "irises", "sclera", "pupils", "eyelashes"}
SKIN_MATS = {"face", "torso", "limbs", "genitals"}

ROLE_LABELS = {
    "diffuse": "底色 (Diffuse)",
    "decal": "妆容叠加 (Decal)",
    "normal": "法线 (Normal)",
    "specular": "高光 (Specular)",
    "gloss": "粗糙 (Gloss)",
    "alpha": "透明 (Alpha)",
}


# =============================================================================
# 1. Material / Image Slot Discovery & Live Adjust Node Graph Helpers
# =============================================================================

def _find_tex_node_for_role(mat, role):
    """Locate the primary TEX_IMAGE node feeding the given semantic role in mat."""
    if mat is None or mat.node_tree is None:
        return None
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return None

    def trace(sock, visited=None):
        if visited is None:
            visited = set()
        out = []
        if sock is None or not sock.is_linked:
            return out
        for lk in sock.links:
            fn = lk.from_node
            if fn in visited:
                continue
            visited.add(fn)
            if fn.type == "TEX_IMAGE":
                out.append(fn)
            else:
                for inp in fn.inputs:
                    out.extend(trace(inp, visited))
        return out

    if role == "diffuse":
        bc = bsdf.inputs.get("Base Color")
        if bc and bc.is_linked:
            fn = bc.links[0].from_node
            if fn.type == "MIX" and getattr(fn, "blend_type", "") == "MIX" and fn.inputs.get("Factor") and fn.inputs["Factor"].is_linked:
                a_nodes = trace(fn.inputs.get("A"))
                if a_nodes:
                    return a_nodes[0]
            nodes = trace(bc)
            return nodes[0] if nodes else None
    elif role == "decal":
        bc = bsdf.inputs.get("Base Color")
        if bc and bc.is_linked:
            fn = bc.links[0].from_node
            if fn.type == "MIX" and getattr(fn, "blend_type", "") == "MIX" and fn.inputs.get("Factor") and fn.inputs["Factor"].is_linked:
                b_nodes = trace(fn.inputs.get("B"))
                return b_nodes[0] if b_nodes else None
    elif role == "normal":
        nodes = trace(bsdf.inputs.get("Normal"))
        return nodes[0] if nodes else None
    elif role == "gloss":
        nodes = trace(bsdf.inputs.get("Roughness"))
        return nodes[0] if nodes else None
    elif role == "specular":
        nodes = trace(bsdf.inputs.get("Specular IOR Level") or bsdf.inputs.get("Specular"))
        return nodes[0] if nodes else None
    elif role == "alpha":
        nodes = trace(bsdf.inputs.get("Alpha"))
        return nodes[0] if nodes else None
    return None


def _ensure_adjust_nodes_on_material(mat, role="diffuse"):
    """Ensure tagged VaM_HSV, VaM_BC, VaM_Tint nodes sit right after the role's TEX_IMAGE node."""
    if mat is None or mat.node_tree is None:
        return None
    tex_node = _find_tex_node_for_role(mat, role)
    if tex_node is None:
        return None

    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    prefix = f"VaM_Adj_{role}_"
    hsv = nodes.get(prefix + "HSV")
    bc = nodes.get(prefix + "BC")
    tint = nodes.get(prefix + "Tint")

    if hsv and bc and tint:
        return (tex_node, hsv, bc, tint)

    # Record existing outgoing links from tex_node.outputs["Color"]
    out_sock = tex_node.outputs["Color"]
    downstream = [(lk.to_node, lk.to_socket) for lk in list(out_sock.links)]
    for lk in list(out_sock.links):
        links.remove(lk)

    hsv = nodes.new("ShaderNodeHueSaturation")
    hsv.name = prefix + "HSV"
    hsv.location = (tex_node.location.x + 220, tex_node.location.y)
    hsv.inputs["Hue"].default_value = 0.5
    hsv.inputs["Saturation"].default_value = 1.0
    hsv.inputs["Value"].default_value = 1.0

    bc = nodes.new("ShaderNodeBrightContrast")
    bc.name = prefix + "BC"
    bc.location = (tex_node.location.x + 410, tex_node.location.y)
    bc.inputs["Bright"].default_value = 0.0
    bc.inputs["Contrast"].default_value = 0.0

    tint = nodes.new("ShaderNodeMix")
    tint.name = prefix + "Tint"
    tint.data_type = "RGBA"
    tint.blend_type = "MIX"
    tint.location = (tex_node.location.x + 600, tex_node.location.y)
    tint.inputs["Factor"].default_value = 0.0
    tint.inputs["B"].default_value = (1.0, 1.0, 1.0, 1.0)

    links.new(out_sock, hsv.inputs["Color"])
    links.new(hsv.outputs["Color"], bc.inputs["Color"])
    links.new(bc.outputs["Color"], tint.inputs["A"])

    if downstream:
        for _, dst_sock in downstream:
            links.new(tint.outputs["Result"], dst_sock)
    else:
        bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None and role == "diffuse":
            links.new(tint.outputs["Result"], bsdf.inputs["Base Color"])

    return (tex_node, hsv, bc, tint)


def get_material_adjust_params(mat, role="diffuse"):
    """Read live adjust parameters from a material's VaM_Adj nodes, or return None if neutral."""
    if mat is None or mat.node_tree is None:
        return None
    nodes = mat.node_tree.nodes
    prefix = f"VaM_Adj_{role}_"
    hsv = nodes.get(prefix + "HSV")
    bc = nodes.get(prefix + "BC")
    tint = nodes.get(prefix + "Tint")
    if not (hsv and bc and tint):
        return None
    hue = float(hsv.inputs["Hue"].default_value)
    sat = float(hsv.inputs["Saturation"].default_value)
    val = float(hsv.inputs["Value"].default_value)
    bright = float(bc.inputs["Bright"].default_value)
    contrast = float(bc.inputs["Contrast"].default_value)
    tf = float(tint.inputs["Factor"].default_value)
    tc = tuple(float(c) for c in tint.inputs["B"].default_value[:4])
    is_neutral = (
        abs(hue - 0.5) < 1e-4
        and abs(sat - 1.0) < 1e-4
        and abs(val - 1.0) < 1e-4
        and abs(bright) < 1e-4
        and abs(contrast) < 1e-4
        and tf < 1e-4
    )
    if is_neutral:
        return None
    return {
        "hue": hue,
        "saturation": sat,
        "value": val,
        "brightness": bright,
        "contrast": contrast,
        "tint_rgba": tc,
        "tint_factor": tf,
    }


def bake_material_adjust_to_image(mat, role="diffuse", sync_udim=True):
    """Fast NumPy bake of live VaM_Adj color adjustments directly into a new editable Image buffer."""
    params = get_material_adjust_params(mat, role=role)
    tex_node = _find_tex_node_for_role(mat, role)
    if tex_node is None or tex_node.image is None:
        return None
    img = tex_node.image
    if params is None:
        return img

    w, h = img.size[0], img.size[1]
    if w <= 0 or h <= 0:
        return img

    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    rgba = px.reshape((h, w, 4))
    baked = vcm.apply_color_adjust_rgba(
        rgba,
        hue=params["hue"],
        saturation=params["saturation"],
        value=params["value"],
        brightness=params["brightness"],
        contrast=params["contrast"],
        tint_rgba=params["tint_rgba"],
        tint_factor=params["tint_factor"],
    )

    # Create or reuse an in-memory edited image so the original VaM bundle file stays untouched!
    new_name = img.name if img.get("vam_is_baked_copy") else f"{img.name}_Edited"
    new_img = bpy.data.images.new(name=new_name, width=w, height=h, alpha=True)
    try:
        new_img.colorspace_settings.name = img.colorspace_settings.name
    except Exception:
        pass
    new_img.pixels.foreach_set(baked.ravel())
    new_img.pack()
    new_img["vam_is_baked_copy"] = True
    new_img["vam_orig_file"] = img.get("vam_orig_file", "")
    new_img["vam_tex_id"] = img.get("vam_tex_id", "")
    # Leave vam_orig_abspath blank so vam_roundtrip._is_image_modified() immediately flags it modified!

    _rebind_image_on_material(mat, role, new_img, sync_udim=sync_udim)

    # Reset adjust nodes back to identity so colors aren't double-applied
    nodes = mat.node_tree.nodes
    prefix = f"VaM_Adj_{role}_"
    hsv = nodes.get(prefix + "HSV")
    bc = nodes.get(prefix + "BC")
    tint = nodes.get(prefix + "Tint")
    if hsv:
        hsv.inputs["Hue"].default_value = 0.5
        hsv.inputs["Saturation"].default_value = 1.0
        hsv.inputs["Value"].default_value = 1.0
    if bc:
        bc.inputs["Bright"].default_value = 0.0
        bc.inputs["Contrast"].default_value = 0.0
    if tint:
        tint.inputs["Factor"].default_value = 0.0

    return new_img


def _rebind_image_on_material(mat, role, new_img, sync_udim=True):
    """Bind new_img to mat's role TEX_IMAGE node, optionally syncing Face UDIM sibling materials."""
    tex_node = _find_tex_node_for_role(mat, role)
    if tex_node is not None:
        tex_node.image = new_img
    elif role == "diffuse" and mat.node_tree:
        nt = mat.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            tn = nt.nodes.new("ShaderNodeTexImage")
            tn.image = new_img
            tn.location = (-520, 320)
            nt.links.new(tn.outputs["Color"], bsdf.inputs["Base Color"])

    if not sync_udim:
        return

    raw_name = (mat.get("vam_mat_name") or mat.name).split(".")[0].strip().lower()
    if raw_name in FACE_UDIM_MATS:
        body = vam_roundtrip.find_vam_body_object(bpy.context)
        if body is not None:
            for sib in body.data.materials:
                if sib is None or sib == mat:
                    continue
                s_low = (sib.get("vam_mat_name") or sib.name).split(".")[0].strip().lower()
                if s_low in FACE_UDIM_MATS:
                    stn = _find_tex_node_for_role(sib, role)
                    if stn is not None:
                        stn.image = new_img


# =============================================================================
# 2. Scene Collection & UIList for Quick Texture Studio
# =============================================================================

class VAM_PG_tex_slot(bpy.types.PropertyGroup):
    label: StringProperty(name="Label")
    group: StringProperty(name="Group", default="SKIN")  # SKIN | FACE_DETAIL | CLOTH
    object_name: StringProperty(name="Object")
    material_name: StringProperty(name="Material")
    role: StringProperty(name="Role", default="diffuse")
    image_name: StringProperty(name="Image")


def populate_scene_texture_slots(context):
    scene = context.scene
    if not hasattr(scene, "vam_tex_slots"):
        return 0
    slots = scene.vam_tex_slots
    slots.clear()

    body = vam_roundtrip.find_vam_body_object(context)
    if body is None:
        return 0

    seen_keys = set()

    def scan_object(obj, is_body):
        for mat in obj.data.materials:
            if mat is None or mat.node_tree is None:
                continue
            raw_m = (mat.get("vam_mat_name") or mat.name).split(".")[0].strip()
            low_m = raw_m.lower()
            info = vam_roundtrip._find_connected_images_in_material(mat)
            if is_body:
                if low_m in SKIN_MATS:
                    grp = "SKIN"
                elif low_m in EYES_LIPS_MATS:
                    grp = "FACE_DETAIL"
                else:
                    continue
            else:
                grp = "CLOTH"

            for role in ("diffuse", "decal", "normal", "specular", "gloss", "alpha"):
                img = info["images"].get(role)
                if img is None and not (role == "diffuse" and low_m in ("face", "lips", "irises")):
                    continue
                dedup = (mat.name, role)
                if dedup in seen_keys:
                    continue
                seen_keys.add(dedup)
                it = slots.add()
                it.group = grp
                it.object_name = obj.name
                it.material_name = mat.name
                it.role = role
                it.image_name = img.name if img is not None else "(无贴图)"
                it.label = f"{raw_m} · {ROLE_LABELS.get(role, role)}"

    scan_object(body, True)
    arm = body.parent if (body.parent and body.parent.type == "ARMATURE") else None
    if arm is not None:
        for o in context.scene.objects:
            if o.type == "MESH" and o != body and o.parent == arm:
                scan_object(o, False)

    scene.vam_tex_slot_index = 0
    return len(slots)


def _get_active_tex_slot(context):
    scene = context.scene
    if not hasattr(scene, "vam_tex_slots") or len(scene.vam_tex_slots) == 0:
        return None, None, None
    idx = max(0, min(scene.vam_tex_slot_index, len(scene.vam_tex_slots) - 1))
    slot = scene.vam_tex_slots[idx]
    mat = bpy.data.materials.get(slot.material_name)
    obj = bpy.data.objects.get(slot.object_name)
    return slot, mat, obj


def _sync_adjust_from_scene(self, context):
    slot, mat, _ = _get_active_tex_slot(context)
    if slot is None or mat is None:
        return
    bundle = _ensure_adjust_nodes_on_material(mat, role=slot.role)
    if bundle is None:
        return
    _, hsv, bc, tint = bundle
    hsv.inputs["Hue"].default_value = context.scene.vam_tex_hue
    hsv.inputs["Saturation"].default_value = context.scene.vam_tex_sat
    hsv.inputs["Value"].default_value = context.scene.vam_tex_val
    bc.inputs["Bright"].default_value = context.scene.vam_tex_bright
    bc.inputs["Contrast"].default_value = context.scene.vam_tex_contrast
    c = context.scene.vam_tex_tint_color
    tint.inputs["B"].default_value = (c[0], c[1], c[2], 1.0)
    tint.inputs["Factor"].default_value = context.scene.vam_tex_tint_factor


class VAM_UL_tex_slot_list(bpy.types.UIList):
    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        grp = getattr(context.scene, "vam_tex_filter_group", "ALL")
        flags = [0] * len(items)
        for i, it in enumerate(items):
            if grp == "ALL" or it.group == grp:
                flags[i] = self.bitflag_filter_item
        return flags, []

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        img = bpy.data.images.get(item.image_name)
        is_mod = vam_roundtrip._is_image_modified(img) if img is not None else False
        row.label(text=item.label, icon="IMAGE_DATA" if not is_mod else "BRUSH_DATA")
        row.label(text=item.image_name[:22])


# =============================================================================
# 3. Quick Texture Studio Operators
# =============================================================================

class VAM_OT_tex_refresh_slots(bpy.types.Operator):
    """刷新当前人物的所有可编辑贴图槽位"""
    bl_idname = "vam2blender.tex_refresh_slots"
    bl_label = "刷新贴图槽位"

    def execute(self, context):
        n = populate_scene_texture_slots(context)
        self.report({"INFO"}, f"已识别 {n} 个贴图槽位")
        return {"FINISHED"}


class VAM_OT_tex_replace_image(bpy.types.Operator, ImportHelper):
    """一键替换为本地新贴图（人脸贴图自动同步 Face/Lips/Ears 等同组材质）"""
    bl_idname = "vam2blender.tex_replace_image"
    bl_label = "一键替换贴图"
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: StringProperty(default="*.png;*.jpg;*.jpeg;*.tga;*.webp;*.bmp;*.exr", options={"HIDDEN"})
    sync_udim_materials: BoolProperty(
        name="自动同步人脸 UDIM 同组材质",
        description="替换 Face 贴图时，自动同步 Lips / Ears / Nostrils / EyeSocket / Head 材质",
        default=True,
    )

    def execute(self, context):
        slot, mat, _ = _get_active_tex_slot(context)
        if slot is None or mat is None:
            self.report({"WARNING"}, "请先在列表中选中一个贴图槽位")
            return {"CANCELLED"}

        img = bpy.data.images.load(self.filepath, check_existing=False)
        non_color = slot.role in ("normal", "specular", "gloss", "alpha")
        try:
            img.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
        except Exception:
            pass
        # Keep vam_orig_abspath empty so round-trip & UE export recognize it as newly replaced!
        _rebind_image_on_material(mat, slot.role, img, sync_udim=self.sync_udim_materials)
        slot.image_name = img.name
        self.report({"INFO"}, f"已替换 [{slot.label}] -> {os.path.basename(self.filepath)}")
        return {"FINISHED"}


class VAM_OT_tex_start_paint(bpy.types.Operator):
    """一键切换到纹理绘制模式并锁定当前选中的贴图作为画布"""
    bl_idname = "vam2blender.tex_start_paint"
    bl_label = "一键进入手绘 (Texture Paint)"

    def execute(self, context):
        slot, mat, obj = _get_active_tex_slot(context)
        if slot is None or mat is None or obj is None:
            self.report({"WARNING"}, "请先选中一个贴图槽位")
            return {"CANCELLED"}

        tex_node = _find_tex_node_for_role(mat, slot.role)
        if tex_node is None or tex_node.image is None:
            self.report({"WARNING"}, "该槽位暂无贴图可手绘，请先替换一张贴图")
            return {"CANCELLED"}

        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except Exception:
                pass
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        context.view_layer.objects.active = obj

        try:
            bpy.ops.object.mode_set(mode="TEXTURE_PAINT")
            ip = context.tool_settings.image_paint
            ip.mode = "IMAGE"
            ip.canvas = tex_node.image
            for area in context.screen.areas:
                if area.type == "VIEW_3D":
                    for sp in area.spaces:
                        if sp.type == "VIEW_3D":
                            sp.shading.type = "MATERIAL"
        except Exception as exc:
            self.report({"WARNING"}, f"切换手绘模式提示: {exc}")
            return {"CANCELLED"}

        self.report({"INFO"}, f"已进入纹理绘制模式，画布锁定为: {tex_node.image.name}")
        return {"FINISHED"}


class VAM_OT_tex_bake_adjust(bpy.types.Operator):
    """快速将当前调色/润妆节点烘焙进贴图像素（供导回 VaM 或导出 UE5）"""
    bl_idname = "vam2blender.tex_bake_adjust"
    bl_label = "烘焙调色到贴图"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        slot, mat, _ = _get_active_tex_slot(context)
        if slot is None or mat is None:
            return {"CANCELLED"}
        new_img = bake_material_adjust_to_image(mat, role=slot.role, sync_udim=True)
        if new_img is None:
            self.report({"WARNING"}, "该槽位没有可烘焙的贴图")
            return {"CANCELLED"}
        slot.image_name = new_img.name
        # Reset UI sliders cleanly
        s = context.scene
        s.vam_tex_hue = 0.5
        s.vam_tex_sat = 1.0
        s.vam_tex_val = 1.0
        s.vam_tex_bright = 0.0
        s.vam_tex_contrast = 0.0
        s.vam_tex_tint_factor = 0.0
        self.report({"INFO"}, f"已完成调色烘焙 -> {new_img.name}（导回 VaM / 导出 UE5 自动生效）")
        return {"FINISHED"}


class VAM_OT_tex_open_external(bpy.types.Operator):
    """用外部修图软件（Photoshop / 系统默认看图编辑）打开当前贴图"""
    bl_idname = "vam2blender.tex_open_external"
    bl_label = "外部软件打开"

    def execute(self, context):
        slot, mat, _ = _get_active_tex_slot(context)
        if slot is None or mat is None:
            return {"CANCELLED"}
        tex_node = _find_tex_node_for_role(mat, slot.role)
        if tex_node is None or tex_node.image is None:
            self.report({"WARNING"}, "该槽位无关联贴图")
            return {"CANCELLED"}
        img = tex_node.image
        fp = bpy.path.abspath(img.filepath) if img.filepath else ""
        if not fp or not os.path.isfile(fp):
            body = vam_roundtrip.find_vam_body_object(context)
            bdir = body.get("vam_bundle_dir", "") if body else ""
            out_dir = os.path.join(bdir or bpy.app.tempdir, "edited_textures")
            os.makedirs(out_dir, exist_ok=True)
            fp = os.path.join(out_dir, f"{vam_roundtrip.sanitize_ascii_id(img.name)}.png")
            vam_roundtrip._save_blender_image_png(img, fp)
            img.filepath = fp
        try:
            editor = context.preferences.filepaths.image_editor
            if editor and os.path.isfile(editor):
                subprocess.Popen([editor, fp])
            elif sys.platform == "win32":
                os.startfile(fp)
            else:
                subprocess.Popen(["xdg-open", fp])
            self.report({"INFO"}, f"已打开贴图: {os.path.basename(fp)}，保存后点「刷新全部贴图」即可生效")
        except Exception as exc:
            self.report({"WARNING"}, f"无法启动外部编辑器: {exc}")
            return {"CANCELLED"}
        return {"FINISHED"}


class VAM_OT_tex_reload_all(bpy.types.Operator):
    """从硬盘重载所有外部修改过的贴图并刷新视口"""
    bl_idname = "vam2blender.tex_reload_all"
    bl_label = "刷新外部修改贴图"

    def execute(self, context):
        reloaded = 0
        for img in bpy.data.images:
            if img.filepath and os.path.isfile(bpy.path.abspath(img.filepath)):
                try:
                    img.reload()
                    reloaded += 1
                except Exception:
                    pass
        self.report({"INFO"}, f"已重载 {reloaded} 张贴图")
        return {"FINISHED"}


class VAM_OT_tex_restore_original(bpy.types.Operator):
    """将当前槽位还原回 VaM 导出时的原始贴图并重置调色"""
    bl_idname = "vam2blender.tex_restore_original"
    bl_label = "还原原图"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        slot, mat, _ = _get_active_tex_slot(context)
        if slot is None or mat is None:
            return {"CANCELLED"}
        body = vam_roundtrip.find_vam_body_object(context)
        bdir = body.get("vam_bundle_dir", "") if body else ""
        tex_node = _find_tex_node_for_role(mat, slot.role)
        orig_rel = tex_node.image.get("vam_orig_file", "") if (tex_node and tex_node.image) else ""
        if not orig_rel or not bdir:
            self.report({"WARNING"}, "未记录该槽位的原始 VaM 贴图路径")
            return {"CANCELLED"}
        orig_abs = os.path.normpath(os.path.join(bdir, orig_rel))
        if not os.path.isfile(orig_abs):
            self.report({"WARNING"}, f"原始贴图文件不存在: {orig_abs}")
            return {"CANCELLED"}
        orig_img = bpy.data.images.load(orig_abs, check_existing=True)
        _rebind_image_on_material(mat, slot.role, orig_img, sync_udim=True)
        slot.image_name = orig_img.name
        self.report({"INFO"}, f"已还原 [{slot.label}] -> {orig_img.name}")
        return {"FINISHED"}


class VIEW3D_PT_vam_textures(bpy.types.Panel):
    bl_label = "便捷贴图工作台 (Textures)"
    bl_idname = "VIEW3D_PT_vam_textures"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "VaM Import"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        body = vam_roundtrip.find_vam_body_object(context)
        if body is None:
            layout.label(text="请先导入 VaM 人物", icon="INFO")
            return

        row_top = layout.row(align=True)
        row_top.prop(scene, "vam_tex_filter_group", text="")
        row_top.operator(VAM_OT_tex_refresh_slots.bl_idname, text="", icon="FILE_REFRESH")

        layout.template_list(
            "VAM_UL_tex_slot_list",
            "",
            scene,
            "vam_tex_slots",
            scene,
            "vam_tex_slot_index",
            rows=5,
        )

        row_op1 = layout.row(align=True)
        row_op1.operator(VAM_OT_tex_replace_image.bl_idname, icon="FILE_IMAGE")
        row_op1.operator(VAM_OT_tex_start_paint.bl_idname, icon="TPAINT_HLT")

        row_op2 = layout.row(align=True)
        row_op2.operator(VAM_OT_tex_open_external.bl_idname, icon="WINDOW")
        row_op2.operator(VAM_OT_tex_reload_all.bl_idname, icon="FILE_REFRESH")
        row_op2.operator(VAM_OT_tex_restore_original.bl_idname, text="", icon="LOOP_BACK")

        box_adj = layout.box()
        box_adj.label(text="实时调色 / 润妆微调", icon="COLOR")
        col = box_adj.column(align=True)
        col.prop(scene, "vam_tex_bright", slider=True)
        col.prop(scene, "vam_tex_contrast", slider=True)
        col.prop(scene, "vam_tex_hue", slider=True)
        col.prop(scene, "vam_tex_sat", slider=True)
        col.prop(scene, "vam_tex_val", slider=True)
        row_t = col.row(align=True)
        row_t.prop(scene, "vam_tex_tint_color", text="润色")
        row_t.prop(scene, "vam_tex_tint_factor", text="强度", slider=True)
        box_adj.operator(VAM_OT_tex_bake_adjust.bl_idname, icon="RENDER_STILL")

        box_ld = layout.box()
        box_ld.label(text="VaM 级材质与渲染优化 (v3.1)", icon="SHADING_RENDERED")
        row_ld = box_ld.row(align=True)
        op_m = row_ld.operator("vam2blender.upgrade_lookdev", text="一键优化全部材质", icon="MATERIAL")
        op_m.setup_studio = False
        op_s = row_ld.operator("vam2blender.upgrade_lookdev", text="+ 影棚打光", icon="LIGHT_SUN")
        op_s.setup_studio = True


class VAM_OT_upgrade_lookdev(bpy.types.Operator):
    """一键将当前 VaM 人物皮肤/唇妆/眼睛/睫毛/头发/衣服材质升级为 v3.1 高保真 VaM 级材质"""
    bl_idname = "vam2blender.upgrade_lookdev"
    bl_label = "一键优化 VaM 级材质"
    bl_options = {"REGISTER", "UNDO"}

    setup_studio: BoolProperty(name="配置 VaM 人像三点布光与色彩管理", default=False)

    def execute(self, context):
        n = vam_lookdev.upgrade_character_lookdev(context, setup_studio=self.setup_studio)
        if n <= 0:
            self.report({"WARNING"}, "未找到可优化的 VaM 人物材质")
            return {"CANCELLED"}
        extra = " + 人像影棚三点布光" if self.setup_studio else ""
        self.report({"INFO"}, f"已升级 {n} 个材质为 VaM v3.1 高保真质感{extra}")
        return {"FINISHED"}


CLASSES = (
    VAM_PG_tex_slot,
    VAM_UL_tex_slot_list,
    VAM_OT_tex_refresh_slots,
    VAM_OT_tex_replace_image,
    VAM_OT_tex_start_paint,
    VAM_OT_tex_bake_adjust,
    VAM_OT_tex_open_external,
    VAM_OT_tex_reload_all,
    VAM_OT_tex_restore_original,
    VAM_OT_upgrade_lookdev,
    VIEW3D_PT_vam_textures,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.vam_tex_slots = CollectionProperty(type=VAM_PG_tex_slot)
    bpy.types.Scene.vam_tex_slot_index = IntProperty(default=0)
    bpy.types.Scene.vam_tex_filter_group = EnumProperty(
        name="贴图分类",
        items=[
            ("ALL", "全部", "显示全部贴图槽位"),
            ("SKIN", "皮肤", "人脸/躯干/四肢/私处皮肤贴图"),
            ("FACE_DETAIL", "五官", "唇部/虹膜/眼白/睫毛"),
            ("CLOTH", "服装", "所有穿戴服装贴图"),
        ],
        default="ALL",
    )
    bpy.types.Scene.vam_tex_hue = FloatProperty(name="色相", default=0.5, min=0.0, max=1.0, update=_sync_adjust_from_scene)
    bpy.types.Scene.vam_tex_sat = FloatProperty(name="饱和度", default=1.0, min=0.0, max=2.0, update=_sync_adjust_from_scene)
    bpy.types.Scene.vam_tex_val = FloatProperty(name="明度", default=1.0, min=0.0, max=2.0, update=_sync_adjust_from_scene)
    bpy.types.Scene.vam_tex_bright = FloatProperty(name="亮度", default=0.0, min=-0.5, max=0.5, update=_sync_adjust_from_scene)
    bpy.types.Scene.vam_tex_contrast = FloatProperty(name="对比度", default=0.0, min=-0.5, max=0.5, update=_sync_adjust_from_scene)
    bpy.types.Scene.vam_tex_tint_color = FloatVectorProperty(
        name="润色颜色", subtype="COLOR", size=3, min=0.0, max=1.0, default=(1.0, 0.92, 0.90), update=_sync_adjust_from_scene
    )
    bpy.types.Scene.vam_tex_tint_factor = FloatProperty(name="润色强度", default=0.0, min=0.0, max=1.0, update=_sync_adjust_from_scene)


def unregister():
    for prop in (
        "vam_tex_tint_factor", "vam_tex_tint_color", "vam_tex_contrast", "vam_tex_bright",
        "vam_tex_val", "vam_tex_sat", "vam_tex_hue", "vam_tex_filter_group",
        "vam_tex_slot_index", "vam_tex_slots",
    ):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
