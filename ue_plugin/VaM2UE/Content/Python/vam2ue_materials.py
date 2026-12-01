"""
VaM2UE v3.0 — Programmatic UE 5.3-5.8 Master Materials & MaterialInstanceConstant Builder
=========================================================================================
Constructs 7 clean Master Materials lazily under /Game/VaM2UE/MasterMaterials/ via
unreal.MaterialEditingLibrary (zero binary .uasset version lock!), imports PNG textures
with exact sRGB/Normal/Mask settings, and builds & assigns MaterialInstanceConstants for
every modular SkeletalMesh part.
"""

import os
import unreal

MASTER_MAT_DIR = "/Game/VaM2UE/MasterMaterials"
MEL = unreal.MaterialEditingLibrary
EAL = unreal.EditorAssetLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()


def _create_or_load_master(name, build_fn):
    asset_path = f"{MASTER_MAT_DIR}/{name}"
    if EAL.does_asset_exist(asset_path):
        mat = unreal.load_asset(asset_path)
        if mat is not None:
            return mat

    factory = unreal.MaterialFactoryNew()
    mat = AT.create_asset(name, MASTER_MAT_DIR, unreal.Material, factory)
    if mat is None:
        raise RuntimeError(f"Failed to create Master Material: {asset_path}")

    build_fn(mat)
    MEL.recompile_material(mat)
    EAL.save_asset(asset_path, only_if_is_dirty=False)
    return mat


def _add_scalar_param(mat, name, default_val, x, y):
    node = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter, x, y)
    node.set_editor_property("parameter_name", name)
    node.set_editor_property("default_value", float(default_val))
    return node


def _add_vector_param(mat, name, rgba, x, y):
    node = MEL.create_material_expression(mat, unreal.MaterialExpressionVectorParameter, x, y)
    node.set_editor_property("parameter_name", name)
    node.set_editor_property("default_value", unreal.LinearColor(rgba[0], rgba[1], rgba[2], rgba[3]))
    return node


def _add_tex_param(mat, name, x, y, sampler_type=None):
    node = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, x, y)
    node.set_editor_property("parameter_name", name)
    if sampler_type is not None:
        try:
            node.set_editor_property("sampler_type", sampler_type)
        except Exception:
            pass
    return node


def _add_switch_param(mat, name, default_val, x, y):
    node = MEL.create_material_expression(mat, unreal.MaterialExpressionStaticBoolParameter, x, y)
    node.set_editor_property("parameter_name", name)
    node.set_editor_property("default_value", bool(default_val))
    sw = MEL.create_material_expression(mat, unreal.MaterialExpressionStaticSwitch, x + 180, y)
    MEL.connect_material_expressions(node, "", sw, "Value")
    return sw


def _wire_common_pbr(mat, enable_sss=False, two_sided=False, blend_mode=None, is_masked=False, is_translucent=False):
    mat.set_editor_property("two_sided", bool(two_sided))
    if blend_mode is not None:
        mat.set_editor_property("blend_mode", blend_mode)
    if enable_sss:
        try:
            mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_SUBSURFACE)
        except Exception:
            pass

    # BaseColor: Optional DiffuseTex * TintColor (with optional DecalTex alpha lerp)
    tint = _add_vector_param(mat, "TintColor", (1.0, 1.0, 1.0, 1.0), -700, -280)
    diff_tex = _add_tex_param(mat, "DiffuseTex", -700, -520)
    mul_bc = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -420, -400)
    MEL.connect_material_expressions(diff_tex, "RGB", mul_bc, "A")
    MEL.connect_material_expressions(tint, "", mul_bc, "B")

    sw_diff = _add_switch_param(mat, "UseDiffuseTex", False, -260, -460)
    MEL.connect_material_expressions(mul_bc, "", sw_diff, "True")
    MEL.connect_material_expressions(tint, "", sw_diff, "False")

    # Optional Decal overlay
    decal_tex = _add_tex_param(mat, "DecalTex", -700, -80)
    lerp_decal = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -100, -240)
    MEL.connect_material_expressions(sw_diff, "", lerp_decal, "A")
    MEL.connect_material_expressions(decal_tex, "RGB", lerp_decal, "B")
    MEL.connect_material_expressions(decal_tex, "A", lerp_decal, "Alpha")

    sw_decal = _add_switch_param(mat, "UseDecalTex", False, 60, -300)
    MEL.connect_material_expressions(lerp_decal, "", sw_decal, "True")
    MEL.connect_material_expressions(sw_diff, "", sw_decal, "False")
    MEL.connect_material_property(sw_decal, "", unreal.MaterialProperty.MP_BASE_COLOR)

    # Metallic & Specular & Roughness
    metallic = _add_scalar_param(mat, "Metallic", 0.0, -220, -40)
    MEL.connect_material_property(metallic, "", unreal.MaterialProperty.MP_METALLIC)

    spec = _add_scalar_param(mat, "Specular", 0.35, -220, 40)
    MEL.connect_material_property(spec, "", unreal.MaterialProperty.MP_SPECULAR)

    rough_sc = _add_scalar_param(mat, "Roughness", 0.45, -520, 180)
    gloss_tex = _add_tex_param(mat, "GlossTex", -700, 260, unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR)
    om = MEL.create_material_expression(mat, unreal.MaterialExpressionOneMinus, -460, 260)
    MEL.connect_material_expressions(gloss_tex, "R", om, "")
    sw_gloss = _add_switch_param(mat, "UseGlossTex", False, -260, 220)
    MEL.connect_material_expressions(om, "", sw_gloss, "True")
    MEL.connect_material_expressions(rough_sc, "", sw_gloss, "False")
    MEL.connect_material_property(sw_gloss, "", unreal.MaterialProperty.MP_ROUGHNESS)

    # Normal Map (Optional)
    norm_tex = _add_tex_param(mat, "NormalTex", -700, 520, unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL)
    flat_n = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -460, 620)
    flat_n.set_editor_property("constant", unreal.LinearColor(0.0, 0.0, 1.0, 1.0))
    sw_norm = _add_switch_param(mat, "UseNormalTex", False, -260, 540)
    MEL.connect_material_expressions(norm_tex, "RGB", sw_norm, "True")
    MEL.connect_material_expressions(flat_n, "", sw_norm, "False")
    MEL.connect_material_property(sw_norm, "", unreal.MaterialProperty.MP_NORMAL)

    if enable_sss:
        sss_col = _add_vector_param(mat, "SubsurfaceColor", (0.85, 0.28, 0.22, 1.0), -220, 740)
        MEL.connect_material_property(sss_col, "", unreal.MaterialProperty.MP_SUBSURFACE_COLOR)
        sss_op = _add_scalar_param(mat, "SubsurfaceOpacity", 0.85, -220, 840)
        MEL.connect_material_property(sss_op, "", unreal.MaterialProperty.MP_OPACITY)

    if is_masked or is_translucent:
        op_sc = _add_scalar_param(mat, "Opacity", 1.0, -520, 920)
        alpha_tex = _add_tex_param(mat, "AlphaTex", -700, 960, unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR)
        mul_a = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -440, 960)
        MEL.connect_material_expressions(alpha_tex, "R", mul_a, "A")
        MEL.connect_material_expressions(op_sc, "", mul_a, "B")
        sw_alpha = _add_switch_param(mat, "UseAlphaTex", False, -240, 940)
        MEL.connect_material_expressions(mul_a, "", sw_alpha, "True")
        MEL.connect_material_expressions(op_sc, "", sw_alpha, "False")
        if is_masked:
            mat.set_editor_property("opacity_mask_clip_value", 0.33)
            MEL.connect_material_property(sw_alpha, "", unreal.MaterialProperty.MP_OPACITY_MASK)
        else:
            MEL.connect_material_property(sw_alpha, "", unreal.MaterialProperty.MP_OPACITY)


def _build_eye_cornea_master(mat):
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    try:
        mat.set_editor_property(
            "translucency_lighting_mode",
            unreal.TranslucencyLightingMode.TLM_SURFACE,
        )
    except Exception:
        pass
    bc = _add_vector_param(mat, "TintColor", (1.0, 1.0, 1.0, 1.0), -300, -200)
    MEL.connect_material_property(bc, "", unreal.MaterialProperty.MP_BASE_COLOR)
    spec = _add_scalar_param(mat, "Specular", 1.0, -300, -40)
    MEL.connect_material_property(spec, "", unreal.MaterialProperty.MP_SPECULAR)
    rough = _add_scalar_param(mat, "Roughness", 0.02, -300, 60)
    MEL.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    op = _add_scalar_param(mat, "Opacity", 0.04, -300, 160)
    MEL.connect_material_property(op, "", unreal.MaterialProperty.MP_OPACITY)


def _build_hair_card_master(mat):
    mat.set_editor_property("two_sided", True)
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
    mat.set_editor_property("opacity_mask_clip_value", 0.33)

    uv = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -760, -200)
    cm_v = MEL.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -560, -200)
    cm_v.set_editor_property("r", False)
    cm_v.set_editor_property("g", True)
    cm_v.set_editor_property("b", False)
    cm_v.set_editor_property("a", False)
    MEL.connect_material_expressions(uv, "", cm_v, "")

    root_c = _add_vector_param(mat, "RootColor", (0.10, 0.06, 0.04, 1.0), -560, -420)
    tip_c = _add_vector_param(mat, "TipColor", (0.22, 0.14, 0.09, 1.0), -560, -300)
    lerp_h = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -280, -320)
    MEL.connect_material_expressions(root_c, "", lerp_h, "A")
    MEL.connect_material_expressions(tip_c, "", lerp_h, "B")
    MEL.connect_material_expressions(cm_v, "", lerp_h, "Alpha")

    diff_tex = _add_tex_param(mat, "DiffuseTex", -560, -40)
    sw_d = _add_switch_param(mat, "UseDiffuseTex", False, -100, -220)
    MEL.connect_material_expressions(diff_tex, "RGB", sw_d, "True")
    MEL.connect_material_expressions(lerp_h, "", sw_d, "False")
    MEL.connect_material_property(sw_d, "", unreal.MaterialProperty.MP_BASE_COLOR)

    rough = _add_scalar_param(mat, "Roughness", 0.38, -220, 60)
    MEL.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    spec = _add_scalar_param(mat, "Specular", 0.25, -220, 140)
    MEL.connect_material_property(spec, "", unreal.MaterialProperty.MP_SPECULAR)

    op_sc = _add_scalar_param(mat, "Opacity", 1.0, -460, 260)
    alpha_tex = _add_tex_param(mat, "AlphaTex", -660, 320, unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR)
    sw_a = _add_switch_param(mat, "UseAlphaTex", False, -220, 280)
    MEL.connect_material_expressions(alpha_tex, "R", sw_a, "True")
    MEL.connect_material_expressions(op_sc, "", sw_a, "False")
    MEL.connect_material_property(sw_a, "", unreal.MaterialProperty.MP_OPACITY_MASK)


def ensure_master_materials():
    """Ensure all 7 VaM2UE Master Materials exist in /Game/VaM2UE/MasterMaterials/."""
    return {
        "skin": _create_or_load_master("M_VaM_Skin", lambda m: _wire_common_pbr(m, enable_sss=True, two_sided=False)),
        "lips": _create_or_load_master("M_VaM_Skin", lambda m: _wire_common_pbr(m, enable_sss=True, two_sided=False)),
        "eye_cornea": _create_or_load_master("M_VaM_EyeCornea", _build_eye_cornea_master),
        "iris": _create_or_load_master("M_VaM_IrisPupil", lambda m: _wire_common_pbr(m, enable_sss=False, two_sided=False)),
        "pupil": _create_or_load_master("M_VaM_IrisPupil", lambda m: _wire_common_pbr(m, enable_sss=False, two_sided=False)),
        "eyelash": _create_or_load_master(
            "M_VaM_Eyelash",
            lambda m: _wire_common_pbr(m, enable_sss=False, two_sided=True, blend_mode=unreal.BlendMode.BLEND_MASKED, is_masked=True),
        ),
        "cloth_opaque": _create_or_load_master("M_VaM_ClothOpaque", lambda m: _wire_common_pbr(m, enable_sss=False, two_sided=True)),
        "cloth_translucent": _create_or_load_master(
            "M_VaM_ClothTranslucent",
            lambda m: _wire_common_pbr(m, enable_sss=False, two_sided=True, blend_mode=unreal.BlendMode.BLEND_TRANSLUCENT, is_translucent=True),
        ),
        "hair_card": _create_or_load_master("M_VaM_HairCard", _build_hair_card_master),
        "metal": _create_or_load_master("M_VaM_ClothOpaque", lambda m: _wire_common_pbr(m, enable_sss=False, two_sided=True)),
    }


def import_textures(manifest, bundle_dir, dest_tex_dir):
    """Import all PNG textures listed in ue_manifest.json with exact sRGB/Normal/Mask settings."""
    imported = {}
    tex_entries = manifest.get("textures") or []
    tasks = []
    meta_by_dest = {}

    for entry in tex_entries:
        tid = entry.get("id", "")
        rel = entry.get("file", "")
        abs_p = os.path.normpath(os.path.join(bundle_dir, rel))
        if not tid or not os.path.isfile(abs_p):
            continue
        asset_name = os.path.splitext(os.path.basename(abs_p))[0]
        asset_path = f"{dest_tex_dir}/{asset_name}"

        task = unreal.AssetImportTask()
        task.set_editor_property("automated", True)
        task.set_editor_property("filename", abs_p)
        task.set_editor_property("destination_path", dest_tex_dir)
        task.set_editor_property("destination_name", asset_name)
        task.set_editor_property("replace_existing", True)
        task.set_editor_property("save", False)
        tasks.append(task)
        meta_by_dest[asset_path] = (tid, entry)

    if tasks:
        AT.import_asset_tasks(tasks)

    for asset_path, (tid, entry) in meta_by_dest.items():
        tex_asset = unreal.load_asset(asset_path)
        if tex_asset is None:
            continue
        is_normal = bool(entry.get("isNormal", False))
        is_srgb = bool(entry.get("srgb", True))
        try:
            if is_normal:
                tex_asset.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
                tex_asset.set_editor_property("srgb", False)
            elif not is_srgb:
                tex_asset.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_MASKS)
                tex_asset.set_editor_property("srgb", False)
            else:
                tex_asset.set_editor_property("srgb", True)
            try:
                tex_asset.modify()
            except Exception:
                pass
        except Exception as exc:
            unreal.log_warning(f"[VaM2UE] Texture settings warning ({asset_path}): {exc}")
        imported[tid] = tex_asset

    return imported


def create_material_instances(manifest, masters, imported_textures, dest_mat_dir):
    """Create one MaterialInstanceConstant per material slot in ue_manifest.json."""
    mat_instances = {}
    mats_dict = manifest.get("materials") or {}

    for slot_name, meta in mats_dict.items():
        archetype = str(meta.get("archetype") or "cloth_opaque").lower()
        parent_mat = masters.get(archetype) or masters["cloth_opaque"]

        mi_name = f"MI_{slot_name}"
        mi_path = f"{dest_mat_dir}/{mi_name}"
        if EAL.does_asset_exist(mi_path):
            mi = unreal.load_asset(mi_path)
        else:
            factory = unreal.MaterialInstanceConstantFactoryNew()
            mi = AT.create_asset(mi_name, dest_mat_dir, unreal.MaterialInstanceConstant, factory)
        if mi is None:
            continue

        MEL.set_material_instance_parent(mi, parent_mat)

        colors = meta.get("colors") or {}
        scalars = meta.get("scalars") or {}
        tex_map = meta.get("textures") or {}

        def set_vec(pname, arr):
            if arr and len(arr) >= 3:
                col = unreal.LinearColor(float(arr[0]), float(arr[1]), float(arr[2]), float(arr[3]) if len(arr) >= 4 else 1.0)
                try:
                    MEL.set_material_instance_vector_parameter_value(mi, pname, col)
                except Exception:
                    pass

        def set_sc(pname, val):
            if val is not None:
                try:
                    MEL.set_material_instance_scalar_parameter_value(mi, pname, float(val))
                except Exception:
                    pass

        def set_tex(pname, switch_name, tid):
            if tid and tid in imported_textures:
                try:
                    MEL.set_material_instance_texture_parameter_value(mi, pname, imported_textures[tid])
                    MEL.set_material_instance_static_switch_parameter_value(mi, switch_name, True)
                except Exception:
                    pass

        set_vec("TintColor", colors.get("tint"))
        set_vec("RootColor", colors.get("rootColor"))
        set_vec("TipColor", colors.get("tipColor"))

        set_sc("Roughness", scalars.get("roughness"))
        set_sc("Metallic", scalars.get("metallic"))
        set_sc("Specular", scalars.get("specular"))
        set_sc("Opacity", scalars.get("opacity"))

        set_tex("DiffuseTex", "UseDiffuseTex", tex_map.get("diffuse", ""))
        set_tex("DecalTex", "UseDecalTex", tex_map.get("decal", ""))
        set_tex("NormalTex", "UseNormalTex", tex_map.get("normal", ""))
        set_tex("GlossTex", "UseGlossTex", tex_map.get("gloss", ""))
        set_tex("AlphaTex", "UseAlphaTex", tex_map.get("alpha", ""))

        MEL.update_material_instance(mi)
        mat_instances[slot_name] = mi

    return mat_instances


def assign_materials_to_skeletal_mesh(skel_mesh, slot_names, mat_instances):
    """Assign MaterialInstanceConstants onto skel_mesh slots by exact or fallback index matching."""
    if skel_mesh is None or not mat_instances:
        return 0
    mats = list(skel_mesh.get_editor_property("materials"))
    assigned = 0

    by_lower = {k.lower(): v for k, v in mat_instances.items()}
    for idx, sm in enumerate(mats):
        cur_slot = str(sm.get_editor_property("material_slot_name") or "").strip()
        target_mi = mat_instances.get(cur_slot) or by_lower.get(cur_slot.lower())
        if target_mi is None and idx < len(slot_names):
            sn = slot_names[idx]
            target_mi = mat_instances.get(sn) or by_lower.get(sn.lower())
        if target_mi is not None:
            sm.set_editor_property("material_interface", target_mi)
            assigned += 1

    if assigned > 0:
        skel_mesh.set_editor_property("materials", mats)
        try:
            skel_mesh.modify()
        except Exception:
            pass
    return assigned
