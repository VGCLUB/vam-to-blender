"""
VaM2Blender & UE v3.0 — VaM Morphs -> Blender Shape Keys, UI Panel & Clothing Refit
===================================================================================
- Reads meshes/body_morphs.v2bmk (V2BK v1) and reconstructs zero-drift Basis so the
  imported character matches VaM identically on frame 0 while every slider sits at its
  exact VaM value (min..max).
- Provides a categorized, Chinese/English searchable Shape Key UIList panel in
  View3D > Sidebar > VaM Import.
- Provides fast NumPy nearest-triangle Clothing Auto-Refit so body proportion edits
  in Blender never clip through clothing when exporting to UE5.
"""

import base64
import json
import os
import zlib

import bpy
import numpy as np
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    StringProperty,
)

from . import vam_core_math as vcm
from . import vam_roundtrip


# =============================================================================
# 1. Import V2BK Morphs onto Body Mesh with Zero-Drift Basis Reconstruction
# =============================================================================

def _compress_b64(raw_bytes):
    return base64.b64encode(zlib.compress(raw_bytes, level=6)).decode("ascii")


def _decompress_b64(b64_str):
    return zlib.decompress(base64.b64decode(b64_str.encode("ascii")))


def import_body_morphs_v3(body_obj, bundle_dir, manifest):
    """Load V2BK sparse morphs from a v3 bundle onto body_obj as Blender Shape Keys."""
    if body_obj is None or body_obj.type != "MESH":
        return 0

    morphs_rel = manifest.get("morphsFile") or ""
    morphs_meta = manifest.get("morphs") or []
    if not morphs_rel or not morphs_meta:
        return 0

    v2bk_path = os.path.normpath(os.path.join(bundle_dir, morphs_rel))
    if not os.path.isfile(v2bk_path):
        return 0

    v2bk = vcm.read_v2bk(v2bk_path)
    sparse_list = v2bk["morphs"]
    num_base = int(v2bk["num_base_verts"])

    me = body_obj.data
    v_count = len(me.vertices)
    if v_count == 0:
        return 0

    uv_to_base_b64 = body_obj.get("vam_uv_to_base_b64", "")
    if uv_to_base_b64:
        uv_to_base = np.frombuffer(_decompress_b64(uv_to_base_b64), dtype=np.int32)
    else:
        uv_to_base = np.arange(v_count, dtype=np.int32)

    p_morphed = np.empty(v_count * 3, dtype=np.float32)
    me.vertices.foreach_get("co", p_morphed)
    p_morphed = p_morphed.reshape((v_count, 3))

    # Build UV-space Blender deltas for each morph record
    entries = []
    for meta in morphs_meta:
        idx = int(meta.get("index", -1))
        if idx < 0 or idx >= len(sparse_list):
            continue
        sp = sparse_list[idx]
        if sp is None or len(sp) == 0:
            continue
        delta_uv = vcm.base_deltas_to_uv_deltas_blender(sp, uv_to_base, num_base)
        if float(np.max(np.abs(delta_uv))) < 1e-6:
            continue
        is_arkit = bool(meta.get("isArkit", False))
        init_val = 0.0 if is_arkit else float(meta.get("value", 0.0))
        entries.append({
            "meta": meta,
            "delta_uv": delta_uv,
            "value": init_val,
            "is_arkit": is_arkit,
        })

    if not entries:
        return 0

    # Zero-drift Basis reconstruction: Basis + sum(v0 * delta_uv) == p_morphed
    basis_co = vcm.compute_zero_drift_basis(p_morphed, entries)

    # Ensure Basis shape key exists (preserving existing non-VaM keys like VaM_LiveSim if any)
    if me.shape_keys is None:
        basis_kb = body_obj.shape_key_add(name="Basis", from_mix=False)
    else:
        basis_kb = me.shape_keys.reference_key or me.shape_keys.key_blocks[0]

    # If VaM_LiveSim existed before Basis was shifted, adjust its delta relative to new Basis
    old_basis_co = np.empty(v_count * 3, dtype=np.float32)
    basis_kb.data.foreach_get("co", old_basis_co)
    old_basis_co = old_basis_co.reshape((v_count, 3))
    basis_shift = basis_co - old_basis_co
    if me.shape_keys is not None:
        for existing_kb in me.shape_keys.key_blocks:
            if existing_kb == basis_kb:
                continue
            ex_co = np.empty(v_count * 3, dtype=np.float32)
            existing_kb.data.foreach_get("co", ex_co)
            ex_co = ex_co.reshape((v_count, 3)) + basis_shift
            existing_kb.data.foreach_set("co", ex_co.ravel())

    basis_kb.data.foreach_set("co", basis_co.ravel())
    me.vertices.foreach_set("co", basis_co.ravel())

    catalog = []
    used_names = {kb.name for kb in me.shape_keys.key_blocks}

    for entry in entries:
        meta = entry["meta"]
        is_arkit = entry["is_arkit"]
        raw_name = str(meta.get("id") if is_arkit else (meta.get("displayName") or meta.get("id") or "Morph")).strip()
        sk_name = raw_name[:60]
        if sk_name in used_names:
            suffix = 2
            while f"{sk_name[:55]}_{suffix}" in used_names:
                suffix += 1
            sk_name = f"{sk_name[:55]}_{suffix}"
        used_names.add(sk_name)

        kb = body_obj.shape_key_add(name=sk_name, from_mix=False)
        target_co = basis_co + entry["delta_uv"]
        kb.data.foreach_set("co", target_co.ravel())

        s_min = float(meta.get("min", 0.0 if is_arkit else 0.0))
        s_max = float(meta.get("max", 1.0))
        if s_max <= s_min:
            s_max = s_min + 1.0
        val = float(entry["value"])
        # Respect VaM's exact [min, max] bounds so [0..1] morphs cannot be dragged negative & inverted!
        kb.slider_min = min(s_min, val)
        kb.slider_max = max(s_max, val)
        kb.value = val

        catalog.append({
            "key_name": kb.name,
            "id": str(meta.get("id") or ""),
            "uid": str(meta.get("uid") or ""),
            "display_name": str(meta.get("displayName") or kb.name),
            "region": str(meta.get("region") or "Head"),
            "group": str(meta.get("group") or ""),
            "category": "arkit" if is_arkit else str(meta.get("category") or "body"),
            "is_arkit": is_arkit,
            "min": s_min,
            "max": s_max,
            "initial_value": val,
        })

    me.update()
    body_obj["vam_morph_catalog_json"] = json.dumps(catalog, ensure_ascii=False)
    return len(catalog)


def get_morph_catalog(body_obj):
    if body_obj is None:
        return []
    raw = body_obj.get("vam_morph_catalog_json", "")
    if not raw:
        return []
    try:
        return json.loads(raw)
    except Exception:
        return []


# =============================================================================
# 2. Fast NumPy Body-to-Clothing Auto-Refit
# =============================================================================

def _extract_mesh_triangles(mesh_data):
    """Triangulate polygons of a Blender Mesh into an Mx3 int32 array."""
    tris = []
    for poly in mesh_data.polygons:
        verts = poly.vertices
        n = len(verts)
        if n == 3:
            tris.append((verts[0], verts[1], verts[2]))
        elif n > 3:
            v0 = verts[0]
            for k in range(1, n - 1):
                tris.append((v0, verts[k], verts[k + 1]))
    if not tris:
        return np.zeros((0, 3), dtype=np.int32)
    return np.asarray(tris, dtype=np.int32)


def find_character_clothing_objects(context, body_obj):
    if body_obj is None:
        return []
    arm = body_obj.parent if (body_obj.parent and body_obj.parent.type == "ARMATURE") else None
    out = []
    for obj in context.scene.objects:
        if obj.type != "MESH" or obj == body_obj:
            continue
        if obj.get("vam_is_body"):
            continue
        same_rig = (arm is not None and obj.parent == arm)
        if not same_rig:
            continue
        cat = str(obj.get("vam_category", "")).lower()
        # Exclude hair meshes / scalp unless tagged clothing
        if cat == "hair_mesh" or "hair" in obj.name.lower() or "scalp" in obj.name.lower():
            continue
        out.append(obj)
    return out


def refit_clothing_objects(body_obj, cloth_objs, target_body_coords=None):
    """Refit each clothing object's rest vertices to match current Body morphs/sculpts."""
    if body_obj is None or not cloth_objs:
        return 0

    baseline_b64 = body_obj.get("vam_baseline_verts_b64", "")
    if not baseline_b64:
        return 0

    body_orig = np.frombuffer(_decompress_b64(baseline_b64), dtype=np.float32).reshape((-1, 3))
    if target_body_coords is None:
        body_cur = vam_roundtrip._evaluate_rest_sculpted_coords(body_obj)
    else:
        body_cur = np.asarray(target_body_coords, dtype=np.float32)

    if body_cur.shape != body_orig.shape:
        return 0

    body_tris = _extract_mesh_triangles(body_obj.data)
    if len(body_tris) == 0:
        return 0

    refitted = 0
    for c_obj in cloth_objs:
        c_me = c_obj.data
        vc = len(c_me.vertices)
        if vc == 0:
            continue

        # Cache original rest coordinates on first refit so repeated refits never accumulate error!
        if not c_obj.get("vam_orig_cloth_verts_b64"):
            if c_me.shape_keys and len(c_me.shape_keys.key_blocks) > 0:
                ref_kb = c_me.shape_keys.reference_key or c_me.shape_keys.key_blocks[0]
                orig_c = np.empty(vc * 3, dtype=np.float32)
                ref_kb.data.foreach_get("co", orig_c)
            else:
                orig_c = np.empty(vc * 3, dtype=np.float32)
                c_me.vertices.foreach_get("co", orig_c)
            c_obj["vam_orig_cloth_verts_b64"] = _compress_b64(orig_c.tobytes())
            cloth_orig = orig_c.reshape((vc, 3))
        else:
            cloth_orig = np.frombuffer(_decompress_b64(c_obj["vam_orig_cloth_verts_b64"]), dtype=np.float32).reshape((-1, 3))
            if cloth_orig.shape[0] != vc:
                continue

        new_co = vcm.refit_mesh_by_nearest_triangles(cloth_orig, body_orig, body_cur, body_tris)
        if c_me.shape_keys and len(c_me.shape_keys.key_blocks) > 0:
            ref_kb = c_me.shape_keys.reference_key or c_me.shape_keys.key_blocks[0]
            delta_c = new_co - cloth_orig
            # Shift Basis and preserve VaM_LiveSim offset
            old_b = np.empty(vc * 3, dtype=np.float32)
            ref_kb.data.foreach_get("co", old_b)
            old_b = old_b.reshape((vc, 3))
            step_shift = new_co - old_b
            for kb in c_me.shape_keys.key_blocks:
                kco = np.empty(vc * 3, dtype=np.float32)
                kb.data.foreach_get("co", kco)
                kco = kco.reshape((vc, 3)) + step_shift
                kb.data.foreach_set("co", kco.ravel())
        c_me.vertices.foreach_set("co", new_co.ravel())
        c_me.update()
        refitted += 1

    return refitted


# =============================================================================
# 3. Blender Morph Control Panel UI (Scene Properties, UIList & Operators)
# =============================================================================

def _get_morph_value(self):
    body = vam_roundtrip.find_vam_body_object(bpy.context)
    if body and body.data.shape_keys:
        kb = body.data.shape_keys.key_blocks.get(self.key_name)
        if kb is not None:
            return float(kb.value)
    return 0.0


def _set_morph_value(self, val):
    body = vam_roundtrip.find_vam_body_object(bpy.context)
    if body and body.data.shape_keys:
        kb = body.data.shape_keys.key_blocks.get(self.key_name)
        if kb is not None:
            kb.value = max(kb.slider_min, min(kb.slider_max, float(val)))


class VAM_PG_morph_item(bpy.types.PropertyGroup):
    key_name: StringProperty(name="Key Name")
    display_name: StringProperty(name="Display Name")
    category: StringProperty(name="Category", default="body")
    group: StringProperty(name="Group", default="")
    initial_value: FloatProperty(name="Initial Value", default=0.0)
    is_arkit: BoolProperty(name="Is ARKit", default=False)
    slider_value: FloatProperty(
        name="Value",
        min=-2.0,
        max=2.0,
        soft_min=-1.0,
        soft_max=1.0,
        get=_get_morph_value,
        set=_set_morph_value,
    )


def populate_scene_morph_list(context):
    scene = context.scene
    if not hasattr(scene, "vam_morph_items"):
        return 0
    items = scene.vam_morph_items
    items.clear()

    body = vam_roundtrip.find_vam_body_object(context)
    if body is None or body.data.shape_keys is None:
        return 0

    catalog = get_morph_catalog(body)
    by_key = {c["key_name"]: c for c in catalog}

    for kb in body.data.shape_keys.key_blocks:
        if kb.name == "Basis":
            continue
        meta = by_key.get(kb.name)
        it = items.add()
        it.key_name = kb.name
        if meta:
            it.display_name = meta.get("display_name") or kb.name
            it.category = meta.get("category") or "body"
            it.group = meta.get("group") or ""
            it.initial_value = float(meta.get("initial_value", 0.0))
            it.is_arkit = bool(meta.get("is_arkit", False))
        else:
            it.display_name = kb.name
            it.category = "arkit" if kb.name in vcm.ARKIT_52_NAMES else "custom"
            it.group = "Custom"
            it.initial_value = 0.0
            it.is_arkit = kb.name in vcm.ARKIT_52_NAMES

    scene.vam_morph_index = 0
    return len(items)


class VAM_UL_morph_list(bpy.types.UIList):
    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        cat_filter = getattr(context.scene, "vam_morph_filter_cat", "ALL")
        search_raw = getattr(context.scene, "vam_morph_search", "")
        tokens = vcm.expand_search_terms(search_raw)

        flags = [0] * len(items)
        for i, it in enumerate(items):
            show = True
            if cat_filter == "FACE":
                show = it.category == "face"
            elif cat_filter == "BODY":
                show = it.category == "body"
            elif cat_filter == "EXPR":
                show = it.category == "expression"
            elif cat_filter == "ARKIT":
                show = it.is_arkit or it.category == "arkit"
            elif cat_filter == "MODIFIED":
                show = abs(it.slider_value - it.initial_value) > 0.002

            if show and tokens:
                hay = f"{it.display_name} {it.key_name} {it.group}".lower()
                show = any(t in hay for t in tokens)

            if show:
                flags[i] = self.bitflag_filter_item

        return flags, []

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        modified = abs(item.slider_value - item.initial_value) > 0.002
        row.label(text=item.display_name, icon="DOT" if modified else "NONE")
        sub = row.row(align=True)
        sub.scale_x = 0.72
        sub.prop(item, "slider_value", text="", slider=True)
        op = row.operator("vam2blender.reset_single_morph", text="", icon="LOOP_BACK", emboss=False)
        op.key_name = item.key_name
        op.initial_value = item.initial_value


class VAM_OT_refresh_morph_list(bpy.types.Operator):
    """刷新当前人物的 VaM 形态键列表"""
    bl_idname = "vam2blender.refresh_morph_list"
    bl_label = "刷新形态键列表"

    def execute(self, context):
        n = populate_scene_morph_list(context)
        self.report({"INFO"}, f"已加载 {n} 个 VaM 形态键滑条")
        return {"FINISHED"}


class VAM_OT_reset_single_morph(bpy.types.Operator):
    """将该形态键还原到从 VaM 导入时的初始数值"""
    bl_idname = "vam2blender.reset_single_morph"
    bl_label = "重置单个形态键"
    bl_options = {"REGISTER", "UNDO"}

    key_name: StringProperty()
    initial_value: FloatProperty(default=0.0)

    def execute(self, context):
        body = vam_roundtrip.find_vam_body_object(context)
        if body and body.data.shape_keys:
            kb = body.data.shape_keys.key_blocks.get(self.key_name)
            if kb is not None:
                kb.value = self.initial_value
        return {"FINISHED"}


class VAM_OT_reset_category_morphs(bpy.types.Operator):
    """将当前筛选分类下的形态键全部还原到 VaM 初始值"""
    bl_idname = "vam2blender.reset_category_morphs"
    bl_label = "重置当前分类到初始值"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        body = vam_roundtrip.find_vam_body_object(context)
        if body is None or body.data.shape_keys is None:
            return {"CANCELLED"}
        cat_filter = getattr(context.scene, "vam_morph_filter_cat", "ALL")
        count = 0
        for it in context.scene.vam_morph_items:
            if cat_filter == "FACE" and it.category != "face":
                continue
            if cat_filter == "BODY" and it.category != "body":
                continue
            if cat_filter == "EXPR" and it.category != "expression":
                continue
            if cat_filter == "ARKIT" and not it.is_arkit:
                continue
            kb = body.data.shape_keys.key_blocks.get(it.key_name)
            if kb is not None:
                kb.value = it.initial_value
                count += 1
        self.report({"INFO"}, f"已重置 {count} 个形态键到 VaM 初始值")
        return {"FINISHED"}


class VAM_OT_zero_expressions(bpy.types.Operator):
    """一键归零全部表情与 ARKit 52 滑条（方便雕刻或导出中性表情）"""
    bl_idname = "vam2blender.zero_expressions"
    bl_label = "归零表情 / ARKit 52"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        body = vam_roundtrip.find_vam_body_object(context)
        if body is None or body.data.shape_keys is None:
            return {"CANCELLED"}
        count = 0
        for it in context.scene.vam_morph_items:
            if it.is_arkit or it.category in ("expression", "arkit"):
                kb = body.data.shape_keys.key_blocks.get(it.key_name)
                if kb is not None and abs(kb.value) > 1e-6:
                    kb.value = 0.0
                    count += 1
        self.report({"INFO"}, f"已归零 {count} 个表情 / ARKit 滑条")
        return {"FINISHED"}


class VAM_OT_refit_clothing(bpy.types.Operator):
    """根据当前修改后的身材/脸部形态，自动重算衣服顶点防止穿模"""
    bl_idname = "vam2blender.refit_clothing"
    bl_label = "衣服自动贴合当前身材 (Refit)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        body = vam_roundtrip.find_vam_body_object(context)
        if body is None:
            self.report({"WARNING"}, "未找到 VaM Body 网格")
            return {"CANCELLED"}
        clothes = find_character_clothing_objects(context, body)
        if not clothes:
            self.report({"INFO"}, "场景中未检测到需要贴合的衣服网格")
            return {"FINISHED"}
        n = refit_clothing_objects(body, clothes)
        self.report({"INFO"}, f"已完成 {n} 件衣服的身材贴合（无穿模）")
        return {"FINISHED"}


class VIEW3D_PT_vam_morphs(bpy.types.Panel):
    bl_label = "VaM 形态键控制 (Morphs)"
    bl_idname = "VIEW3D_PT_vam_morphs"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "VaM Import"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        body = vam_roundtrip.find_vam_body_object(context)
        if body is None:
            layout.label(text="请先导入 VaM v3 人物", icon="INFO")
            return

        row_top = layout.row(align=True)
        row_top.prop(scene, "vam_morph_filter_cat", text="")
        row_top.operator(VAM_OT_refresh_morph_list.bl_idname, text="", icon="FILE_REFRESH")

        layout.prop(scene, "vam_morph_search", text="", icon="VIEWZOOM")
        layout.template_list(
            "VAM_UL_morph_list",
            "",
            scene,
            "vam_morph_items",
            scene,
            "vam_morph_index",
            rows=7,
        )

        col_act = layout.column(align=True)
        row_b = col_act.row(align=True)
        row_b.operator(VAM_OT_reset_category_morphs.bl_idname, icon="LOOP_BACK")
        row_b.operator(VAM_OT_zero_expressions.bl_idname, icon="USER")
        col_act.operator(VAM_OT_refit_clothing.bl_idname, icon="MOD_CLOTH")


CLASSES = (
    VAM_PG_morph_item,
    VAM_UL_morph_list,
    VAM_OT_refresh_morph_list,
    VAM_OT_reset_single_morph,
    VAM_OT_reset_category_morphs,
    VAM_OT_zero_expressions,
    VAM_OT_refit_clothing,
    VIEW3D_PT_vam_morphs,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.vam_morph_items = CollectionProperty(type=VAM_PG_morph_item)
    bpy.types.Scene.vam_morph_index = IntProperty(default=0)
    bpy.types.Scene.vam_morph_filter_cat = EnumProperty(
        name="分类",
        items=[
            ("ALL", "全部", "显示所有形态键"),
            ("FACE", "脸部", "脸部五官形态键"),
            ("BODY", "身形", "身材体型形态键"),
            ("EXPR", "表情", "VaM 原生表情"),
            ("ARKIT", "ARKit 52", "Apple ARKit 52 面捕目标"),
            ("MODIFIED", "已修改", "仅显示数值偏离 VaM 初始值的形态键"),
        ],
        default="ALL",
    )
    bpy.types.Scene.vam_morph_search = StringProperty(
        name="搜索形态键",
        description="支持中英文关键词搜索（如 鼻、眼、嘴、胸、腰、臀、smile）",
        default="",
    )


def unregister():
    for prop in ("vam_morph_search", "vam_morph_filter_cat", "vam_morph_index", "vam_morph_items"):
        if hasattr(bpy.types.Scene, prop):
            delattr(bpy.types.Scene, prop)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
