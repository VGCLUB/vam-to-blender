"""
VaM2UE v3.1 — Programmatic UE 5.3-5.8 LookDev Master Materials & MaterialInstanceConstant Builder
=================================================================================================
Constructs 9 production VaM-Fidelity LookDev Master Materials + 2 MetaHuman-style SubsurfaceProfiles
lazily under /Game/VaM2UE/MasterMaterials/ via unreal.MaterialEditingLibrary (zero binary .uasset lock!):
  - SP_VaM_Skin / SP_VaM_Lips (Burley + Dual-Lobe Specular SubsurfaceProfiles for porcelain skin & wet lips)
  - M_VaM_Skin                (MSM_SUBSURFACE_PROFILE + Fresnel rim + GlossTex/SpecTex/NormalStrength)
  - M_VaM_Lips                (MSM_SUBSURFACE_PROFILE wet dual-lobe lip gloss + GlossTex/SpecTex/Normal)
  - M_VaM_EyeCornea           (Translucent Surface Fresnel watery catchlight cornea)
  - M_VaM_IrisPupil           (Jewel-like luminous iris/pupil PBR with subtle EmissiveBoost)
  - M_VaM_Eyelash             (Two-sided Masked alpha-cutout eyelashes with calibrated clip=0.20)
  - M_VaM_ClothOpaque         (Two-sided PBR silk/cloth/metal with Fresnel sheen + SpecTex/Gloss/Normal)
  - M_VaM_ClothMasked         (Two-sided Alpha-cutout lace/embroidery PBR with Fresnel sheen)
  - M_VaM_ClothTranslucent    (Two-sided Translucent Surface sheer fabrics/stockings)
  - M_VaM_HairCard            (Two-sided Masked Hair Cards with Root->Tip gradient + Kajiya-Kay silk sheen)

Every Master Material explicitly enables MATUSAGE_SKELETAL_MESH and MATUSAGE_MORPH_TARGETS,
binds type-matched built-in Engine default textures (sRGB Color / Normal / Linear), flips the OpenGL +Y
normal green channel to DirectX -Y on import (flip_green_channel=True), and converts manifest sRGB
colors accurately to Unreal LinearColor.
"""

import os
import unreal

MASTER_MAT_DIR = "/Game/VaM2UE/MasterMaterials"
MASTER_SCHEMA_TAG = "v3_2_lookdev"
MEL = unreal.MaterialEditingLibrary
EAL = unreal.EditorAssetLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()

_DEFAULT_TEX_CACHE = {}


def _srgb_to_linear(c):
    c = max(0.0, min(1.0, float(c)))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _get_engine_default_tex(kind):
    """Return a valid built-in UE5 Engine Texture2D whose compression/sRGB matches sampler_type."""
    if kind in _DEFAULT_TEX_CACHE and _DEFAULT_TEX_CACHE[kind] is not None:
        return _DEFAULT_TEX_CACHE[kind]

    candidates = {
        "color": [
            "/Engine/EngineResources/WhiteSquareTexture",
            "/Engine/EngineResources/DefaultTexture",
        ],
        "normal": [
            "/Engine/EngineMaterials/DefaultNormal",
        ],
        "linear": [
            "/Engine/EngineMaterials/DefaultNormal_Uncompressed",
            "/Engine/EngineResources/WhiteSquareTexture",
        ],
    }.get(kind, ["/Engine/EngineResources/WhiteSquareTexture"])

    tex = None
    for path in candidates:
        tex = unreal.load_asset(path)
        if tex is not None:
            break
    _DEFAULT_TEX_CACHE[kind] = tex
    return tex


def _ensure_subsurface_profile(name, cfg, force_rebuild=False):
    """Create or update a MetaHuman-style Burley + Dual-Lobe Specular SubsurfaceProfile asset."""
    asset_path = f"{MASTER_MAT_DIR}/{name}"
    sp = None
    if EAL.does_asset_exist(asset_path):
        sp = unreal.load_asset(asset_path)
        if sp is not None and not force_rebuild:
            return sp

    if sp is None:
        if not hasattr(unreal, "SubsurfaceProfileFactory"):
            return None
        factory = unreal.SubsurfaceProfileFactory()
        sp = AT.create_asset(name, MASTER_MAT_DIR, unreal.SubsurfaceProfile, factory)
        if sp is None:
            return None

    try:
        settings = sp.get_editor_property("settings")
        for key, val in cfg.items():
            try:
                settings.set_editor_property(key, val)
            except Exception:
                pass
        sp.set_editor_property("settings", settings)
        sp.modify()
        try:
            sp.post_edit_change()
        except Exception:
            pass
        EAL.save_asset(asset_path, only_if_is_dirty=False)
    except Exception as exc:
        unreal.log_warning(f"[VaM2UE] SubsurfaceProfile setup note ({name}): {exc}")
    return sp


def _enable_skeletal_and_morph_usage(mat, enable_hair_strands=False):
    """Ensure UE5 compiles SkeletalMesh & MorphTarget shader permutations (prevents WorldGrid checkerboard!)."""
    usages = [
        unreal.MaterialUsage.MATUSAGE_SKELETAL_MESH,
        unreal.MaterialUsage.MATUSAGE_MORPH_TARGETS,
    ]
    if enable_hair_strands and hasattr(unreal.MaterialUsage, "MATUSAGE_HAIR_STRANDS"):
        usages.append(unreal.MaterialUsage.MATUSAGE_HAIR_STRANDS)

    for u in usages:
        try:
            MEL.set_material_usage(mat, u)
        except Exception:
            pass

    for prop in ("used_with_skeletal_mesh", "used_with_morph_targets"):
        try:
            mat.set_editor_property(prop, True)
        except Exception:
            pass


def _material_needs_rebuild(mat, required_param=None):
    """Detect legacy Master Materials missing SkeletalMesh/MorphTargets usage, v3.1 LookDev params, or valid shaders."""
    try:
        if not mat.get_editor_property("used_with_skeletal_mesh"):
            return True
        if not mat.get_editor_property("used_with_morph_targets"):
            return True
    except Exception:
        return True
    if required_param:
        try:
            sc_names = [str(n) for n in MEL.get_scalar_parameter_names(mat)]
            if required_param not in sc_names:
                return True
        except Exception:
            return True
    try:
        stats = MEL.get_statistics(mat)
        if stats is not None and int(stats.num_pixel_shader_instructions) == 0:
            return True
    except Exception:
        pass
    return False


def _create_or_load_master(name, build_fn, force_rebuild=False, enable_hair_strands=False, required_param="FresnelStrength"):
    asset_path = f"{MASTER_MAT_DIR}/{name}"
    mat = None
    if EAL.does_asset_exist(asset_path):
        mat = unreal.load_asset(asset_path)
        if mat is not None and not force_rebuild and not _material_needs_rebuild(mat, required_param=required_param):
            return mat

    if mat is None:
        factory = unreal.MaterialFactoryNew()
        mat = AT.create_asset(name, MASTER_MAT_DIR, unreal.Material, factory)
        if mat is None:
            raise RuntimeError(f"Failed to create Master Material: {asset_path}")
    else:
        try:
            MEL.delete_all_material_expressions(mat)
        except Exception:
            pass

    _enable_skeletal_and_morph_usage(mat, enable_hair_strands=enable_hair_strands)
    build_fn(mat)
    _enable_skeletal_and_morph_usage(mat, enable_hair_strands=enable_hair_strands)
    MEL.recompile_material(mat)
    try:
        mat.post_edit_change()
    except Exception:
        pass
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


def _add_tex_param(mat, name, x, y, sampler_type=None, default_kind="color"):
    node = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureSampleParameter2D, x, y)
    node.set_editor_property("parameter_name", name)
    def_tex = _get_engine_default_tex(default_kind)
    if def_tex is not None:
        try:
            node.set_editor_property("texture", def_tex)
        except Exception:
            pass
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


def _add_fresnel_node(mat, exponent, base_reflect, x, y):
    fr = MEL.create_material_expression(mat, unreal.MaterialExpressionFresnel, x, y)
    try:
        fr.set_editor_property("exponent", float(exponent))
        fr.set_editor_property("base_reflect_fraction", float(base_reflect))
    except Exception:
        pass
    return fr


def _wire_common_pbr(
    mat,
    subsurface_profile=None,
    two_sided=False,
    blend_mode=None,
    is_masked=False,
    is_translucent=False,
    default_tint=(1.0, 1.0, 1.0, 1.0),
    default_roughness=0.44,
    default_rough_min=0.22,
    default_rough_max=0.68,
    default_specular=0.44,
    default_normal_strength=0.80,
    default_fresnel_strength=0.12,
    fresnel_exponent=3.8,
    default_sss_weight=0.72,
    enable_emissive_boost=False,
    default_emissive_boost=0.0,
    clip_value=0.33,
):
    mat.set_editor_property("two_sided", bool(two_sided))
    if blend_mode is not None:
        mat.set_editor_property("blend_mode", blend_mode)
    else:
        mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_OPAQUE)

    if is_translucent:
        try:
            mat.set_editor_property(
                "translucency_lighting_mode",
                unreal.TranslucencyLightingMode.TLM_SURFACE,
            )
        except Exception:
            pass

    use_sss_profile = (subsurface_profile is not None) and (not is_masked) and (not is_translucent)
    if use_sss_profile:
        try:
            mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_SUBSURFACE_PROFILE)
            mat.set_editor_property("subsurface_profile", subsurface_profile)
        except Exception:
            use_sss_profile = False
            try:
                mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_DEFAULT_LIT)
            except Exception:
                pass
    else:
        try:
            mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_DEFAULT_LIT)
        except Exception:
            pass

    # 1. BaseColor: Optional DiffuseTex * TintColor + Optional DecalTex + Subtle Fresnel Rim/Sheen
    tint = _add_vector_param(mat, "TintColor", default_tint, -960, -340)
    diff_tex = _add_tex_param(mat, "DiffuseTex", -960, -580, unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, "color")
    mul_bc = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -680, -460)
    MEL.connect_material_expressions(diff_tex, "RGB", mul_bc, "A")
    MEL.connect_material_expressions(tint, "", mul_bc, "B")

    sw_diff = _add_switch_param(mat, "UseDiffuseTex", False, -520, -520)
    MEL.connect_material_expressions(mul_bc, "", sw_diff, "True")
    MEL.connect_material_expressions(tint, "", sw_diff, "False")

    decal_tex = _add_tex_param(mat, "DecalTex", -960, -140, unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, "color")
    lerp_decal = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -320, -300)
    MEL.connect_material_expressions(sw_diff, "", lerp_decal, "A")
    MEL.connect_material_expressions(decal_tex, "RGB", lerp_decal, "B")
    MEL.connect_material_expressions(decal_tex, "A", lerp_decal, "Alpha")

    sw_decal = _add_switch_param(mat, "UseDecalTex", False, -180, -360)
    MEL.connect_material_expressions(lerp_decal, "", sw_decal, "True")
    MEL.connect_material_expressions(sw_diff, "", sw_decal, "False")

    # Grazing Fresnel sheen / soft porcelain skin rim (adds silk sheen on cloth & velvety light wrap on skin)
    fr_node = _add_fresnel_node(mat, fresnel_exponent, 0.025, -480, -120)
    fr_str = _add_scalar_param(mat, "FresnelStrength", default_fresnel_strength, -480, -20)
    fr_mul_s = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -240, -80)
    MEL.connect_material_expressions(fr_node, "", fr_mul_s, "A")
    MEL.connect_material_expressions(fr_str, "", fr_mul_s, "B")

    fr_tinted = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -80, -140)
    MEL.connect_material_expressions(sw_decal, "", fr_tinted, "A")
    MEL.connect_material_expressions(fr_mul_s, "", fr_tinted, "B")

    bc_final = MEL.create_material_expression(mat, unreal.MaterialExpressionAdd, 120, -280)
    MEL.connect_material_expressions(sw_decal, "", bc_final, "A")
    MEL.connect_material_expressions(fr_tinted, "", bc_final, "B")
    MEL.connect_material_property(bc_final, "", unreal.MaterialProperty.MP_BASE_COLOR)

    # 2. Optional Luminous Iris Emissive Boost
    if enable_emissive_boost:
        em_sc = _add_scalar_param(mat, "EmissiveBoost", default_emissive_boost, -80, -20)
        em_mul = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, 140, -100)
        MEL.connect_material_expressions(sw_decal, "", em_mul, "A")
        MEL.connect_material_expressions(em_sc, "", em_mul, "B")
        MEL.connect_material_property(em_mul, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)

    # 3. Metallic
    metallic = _add_scalar_param(mat, "Metallic", 0.0, -220, 40)
    MEL.connect_material_property(metallic, "", unreal.MaterialProperty.MP_METALLIC)

    # 4. Specular (supports optional recovered VaM SpecTex!)
    spec_sc = _add_scalar_param(mat, "Specular", default_specular, -560, 120)
    spec_tex = _add_tex_param(mat, "SpecTex", -960, 160, unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR, "linear")
    # Remap SpecTex [0..1] -> [0.35..1.25] * Specular so skin/cloth micro-specular reads richly without dead spots
    sp_lo = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant, -740, 220)
    sp_lo.set_editor_property("r", 0.38)
    sp_hi = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant, -740, 280)
    sp_hi.set_editor_property("r", 1.25)
    sp_lerp = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -560, 220)
    MEL.connect_material_expressions(sp_lo, "", sp_lerp, "A")
    MEL.connect_material_expressions(sp_hi, "", sp_lerp, "B")
    MEL.connect_material_expressions(spec_tex, "R", sp_lerp, "Alpha")

    sp_mul = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -380, 180)
    MEL.connect_material_expressions(sp_lerp, "", sp_mul, "A")
    MEL.connect_material_expressions(spec_sc, "", sp_mul, "B")

    sp_clamp = MEL.create_material_expression(mat, unreal.MaterialExpressionClamp, -240, 180)
    sp_clamp.set_editor_property("min_default", 0.08)
    sp_clamp.set_editor_property("max_default", 0.95)
    MEL.connect_material_expressions(sp_mul, "", sp_clamp, "")

    sw_spec = _add_switch_param(mat, "UseSpecTex", False, -100, 140)
    MEL.connect_material_expressions(sp_clamp, "", sw_spec, "True")
    MEL.connect_material_expressions(spec_sc, "", sw_spec, "False")
    MEL.connect_material_property(sw_spec, "", unreal.MaterialProperty.MP_SPECULAR)

    # 5. Roughness (GlossTex -> 1 - Gloss -> Lerp(RoughnessMin, RoughnessMax))
    rough_sc = _add_scalar_param(mat, "Roughness", default_roughness, -520, 360)
    r_min = _add_scalar_param(mat, "RoughnessMin", default_rough_min, -740, 420)
    r_max = _add_scalar_param(mat, "RoughnessMax", default_rough_max, -740, 490)
    gloss_tex = _add_tex_param(mat, "GlossTex", -960, 440, unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR, "linear")
    om = MEL.create_material_expression(mat, unreal.MaterialExpressionOneMinus, -680, 560)
    MEL.connect_material_expressions(gloss_tex, "R", om, "")

    lerp_r = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -460, 460)
    MEL.connect_material_expressions(r_min, "", lerp_r, "A")
    MEL.connect_material_expressions(r_max, "", lerp_r, "B")
    MEL.connect_material_expressions(om, "", lerp_r, "Alpha")

    clamp_r = MEL.create_material_expression(mat, unreal.MaterialExpressionClamp, -280, 460)
    clamp_r.set_editor_property("min_default", 0.05)
    clamp_r.set_editor_property("max_default", 0.96)
    MEL.connect_material_expressions(lerp_r, "", clamp_r, "")

    sw_gloss = _add_switch_param(mat, "UseGlossTex", False, -120, 400)
    MEL.connect_material_expressions(clamp_r, "", sw_gloss, "True")
    MEL.connect_material_expressions(rough_sc, "", sw_gloss, "False")
    MEL.connect_material_property(sw_gloss, "", unreal.MaterialProperty.MP_ROUGHNESS)

    # 6. Normal Map with adjustable NormalStrength (blends cleanly toward flat (0,0,1))
    norm_tex = _add_tex_param(mat, "NormalTex", -960, 680, unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL, "normal")
    norm_str = _add_scalar_param(mat, "NormalStrength", default_normal_strength, -740, 820)
    flat_n = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -740, 720)
    flat_n.set_editor_property("constant", unreal.LinearColor(0.0, 0.0, 1.0, 1.0))

    lerp_n = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -480, 720)
    MEL.connect_material_expressions(flat_n, "", lerp_n, "A")
    MEL.connect_material_expressions(norm_tex, "RGB", lerp_n, "B")
    MEL.connect_material_expressions(norm_str, "", lerp_n, "Alpha")

    sw_norm = _add_switch_param(mat, "UseNormalTex", False, -240, 700)
    MEL.connect_material_expressions(lerp_n, "", sw_norm, "True")
    MEL.connect_material_expressions(flat_n, "", sw_norm, "False")
    MEL.connect_material_property(sw_norm, "", unreal.MaterialProperty.MP_NORMAL)

    # 7. SubsurfaceProfile Weight (MP_OPACITY drives scatter weight when MSM_SUBSURFACE_PROFILE is active!)
    if use_sss_profile:
        sss_w = _add_scalar_param(mat, "SSSWeight", default_sss_weight, -220, 860)
        MEL.connect_material_property(sss_w, "", unreal.MaterialProperty.MP_OPACITY)

    # 8. Masked / Translucent Alpha
    if is_masked or is_translucent:
        op_sc = _add_scalar_param(mat, "Opacity", 1.0, -520, 960)
        alpha_tex = _add_tex_param(mat, "AlphaTex", -800, 1000, unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR, "linear")
        mul_a = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -440, 1000)
        MEL.connect_material_expressions(alpha_tex, "R", mul_a, "A")
        MEL.connect_material_expressions(op_sc, "", mul_a, "B")
        sw_alpha = _add_switch_param(mat, "UseAlphaTex", False, -240, 980)
        MEL.connect_material_expressions(mul_a, "", sw_alpha, "True")
        MEL.connect_material_expressions(op_sc, "", sw_alpha, "False")
        if is_masked:
            mat.set_editor_property("opacity_mask_clip_value", float(clip_value))
            MEL.connect_material_property(sw_alpha, "", unreal.MaterialProperty.MP_OPACITY_MASK)
        else:
            MEL.connect_material_property(sw_alpha, "", unreal.MaterialProperty.MP_OPACITY)


def _build_eye_cornea_master(mat):
    """Watery Fresnel catchlight cornea: nearly crystal-clear dead-on, sparkling rim & bright highlights."""
    mat.set_editor_property("two_sided", False)
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_TRANSLUCENT)
    try:
        mat.set_editor_property(
            "translucency_lighting_mode",
            unreal.TranslucencyLightingMode.TLM_SURFACE,
        )
    except Exception:
        pass
    bc = _add_vector_param(mat, "TintColor", (1.0, 1.0, 1.0, 1.0), -420, -240)
    MEL.connect_material_property(bc, "", unreal.MaterialProperty.MP_BASE_COLOR)
    spec = _add_scalar_param(mat, "Specular", 1.0, -420, -80)
    MEL.connect_material_property(spec, "", unreal.MaterialProperty.MP_SPECULAR)
    rough = _add_scalar_param(mat, "Roughness", 0.015, -420, 20)
    MEL.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)

    op_center = _add_scalar_param(mat, "Opacity", 0.025, -520, 140)
    op_edge = _add_scalar_param(mat, "FresnelStrength", 0.30, -520, 220)
    fr = _add_fresnel_node(mat, 3.5, 0.02, -520, 300)
    lerp_op = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -220, 180)
    MEL.connect_material_expressions(op_center, "", lerp_op, "A")
    MEL.connect_material_expressions(op_edge, "", lerp_op, "B")
    MEL.connect_material_expressions(fr, "", lerp_op, "Alpha")
    MEL.connect_material_property(lerp_op, "", unreal.MaterialProperty.MP_OPACITY)


def _build_hair_card_master(mat):
    """Silky VaM Hair Card shader with Root->Tip gradient, Kajiya-Kay-style grazing silk sheen, and AlphaTex."""
    mat.set_editor_property("two_sided", True)
    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
    mat.set_editor_property("opacity_mask_clip_value", 0.28)

    uv = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -920, -200)
    cm_v = MEL.create_material_expression(mat, unreal.MaterialExpressionComponentMask, -720, -200)
    cm_v.set_editor_property("r", False)
    cm_v.set_editor_property("g", True)
    cm_v.set_editor_property("b", False)
    cm_v.set_editor_property("a", False)
    MEL.connect_material_expressions(uv, "", cm_v, "")

    root_c = _add_vector_param(mat, "RootColor", (0.015, 0.012, 0.022, 1.0), -720, -440)
    tip_c = _add_vector_param(mat, "TipColor", (0.036, 0.030, 0.052, 1.0), -720, -320)
    lerp_h = MEL.create_material_expression(mat, unreal.MaterialExpressionLinearInterpolate, -460, -340)
    MEL.connect_material_expressions(root_c, "", lerp_h, "A")
    MEL.connect_material_expressions(tip_c, "", lerp_h, "B")
    MEL.connect_material_expressions(cm_v, "", lerp_h, "Alpha")

    diff_tex = _add_tex_param(mat, "DiffuseTex", -720, -40, unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, "color")
    sw_d = _add_switch_param(mat, "UseDiffuseTex", False, -280, -260)
    MEL.connect_material_expressions(diff_tex, "RGB", sw_d, "True")
    MEL.connect_material_expressions(lerp_h, "", sw_d, "False")

    # Silky Kajiya-Kay-inspired Fresnel rim highlight tinted by SpecColor
    spec_col = _add_vector_param(mat, "SpecColor", (0.16, 0.18, 0.26, 1.0), -720, 120)
    fr_hair = _add_fresnel_node(mat, 3.0, 0.02, -720, 240)
    fr_str = _add_scalar_param(mat, "FresnelStrength", 0.22, -720, 320)
    fr_mul_s = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -460, 240)
    MEL.connect_material_expressions(fr_hair, "", fr_mul_s, "A")
    MEL.connect_material_expressions(fr_str, "", fr_mul_s, "B")

    sheen_col = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -260, 160)
    MEL.connect_material_expressions(spec_col, "", sheen_col, "A")
    MEL.connect_material_expressions(fr_mul_s, "", sheen_col, "B")

    bc_hair = MEL.create_material_expression(mat, unreal.MaterialExpressionAdd, -40, -140)
    MEL.connect_material_expressions(sw_d, "", bc_hair, "A")
    MEL.connect_material_expressions(sheen_col, "", bc_hair, "B")
    MEL.connect_material_property(bc_hair, "", unreal.MaterialProperty.MP_BASE_COLOR)

    # Very subtle rim luster in Emissive (0.12x sheen) so obsidian hair keeps visible strand depth in shadow
    em_gain = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant, -260, 60)
    em_gain.set_editor_property("r", 0.12)
    em_hair = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -40, 80)
    MEL.connect_material_expressions(sheen_col, "", em_hair, "A")
    MEL.connect_material_expressions(em_gain, "", em_hair, "B")
    MEL.connect_material_property(em_hair, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)

    rough = _add_scalar_param(mat, "Roughness", 0.36, -240, 280)
    MEL.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    spec = _add_scalar_param(mat, "Specular", 0.42, -240, 360)
    MEL.connect_material_property(spec, "", unreal.MaterialProperty.MP_SPECULAR)

    op_sc = _add_scalar_param(mat, "Opacity", 1.0, -520, 460)
    alpha_tex = _add_tex_param(mat, "AlphaTex", -760, 500, unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR, "linear")
    mul_a = MEL.create_material_expression(mat, unreal.MaterialExpressionMultiply, -440, 500)
    MEL.connect_material_expressions(alpha_tex, "R", mul_a, "A")
    MEL.connect_material_expressions(op_sc, "", mul_a, "B")
    sw_a = _add_switch_param(mat, "UseAlphaTex", False, -240, 480)
    MEL.connect_material_expressions(mul_a, "", sw_a, "True")
    MEL.connect_material_expressions(op_sc, "", sw_a, "False")
    MEL.connect_material_property(sw_a, "", unreal.MaterialProperty.MP_OPACITY_MASK)


def ensure_master_materials(force_rebuild=False):
    """Ensure all 9 VaM2UE v3.1 LookDev Master Materials + 2 SubsurfaceProfiles exist and compile cleanly."""
    sp_skin = _ensure_subsurface_profile(
        "SP_VaM_Skin",
        {
            "enable_burley": True,
            "enable_mean_free_path": True,
            "surface_albedo": unreal.LinearColor(0.94, 0.78, 0.70, 1.0),
            "mean_free_path_color": unreal.LinearColor(1.0, 0.24, 0.16, 1.0),
            "mean_free_path_distance": 0.85,
            "scatter_radius": 0.75,
            "lobe_mix": 0.80,
            "roughness0": 0.65,
            "roughness1": 1.25,
            "normal_scale": 0.08,
            "extinction_scale": 1.0,
            "transmission_tint_color": unreal.LinearColor(1.0, 0.52, 0.38, 1.0),
        },
        force_rebuild=force_rebuild,
    )
    sp_lips = _ensure_subsurface_profile(
        "SP_VaM_Lips",
        {
            "enable_burley": True,
            "enable_mean_free_path": True,
            "surface_albedo": unreal.LinearColor(0.86, 0.36, 0.32, 1.0),
            "mean_free_path_color": unreal.LinearColor(1.0, 0.18, 0.14, 1.0),
            "mean_free_path_distance": 0.45,
            "scatter_radius": 0.50,
            "lobe_mix": 0.48,
            "roughness0": 0.22,
            "roughness1": 0.82,
            "normal_scale": 0.08,
            "extinction_scale": 1.0,
            "transmission_tint_color": unreal.LinearColor(1.0, 0.40, 0.32, 1.0),
        },
        force_rebuild=force_rebuild,
    )

    skin = _create_or_load_master(
        "M_VaM_Skin",
        lambda m: _wire_common_pbr(
            m,
            subsurface_profile=sp_skin,
            two_sided=False,
            default_roughness=0.42,
            default_rough_min=0.30,
            default_rough_max=0.58,
            default_specular=0.46,
            default_normal_strength=0.55,
            default_fresnel_strength=0.12,
            fresnel_exponent=4.0,
            default_sss_weight=0.72,
        ),
        force_rebuild=force_rebuild,
        required_param="SSSWeight",
    )
    lips = _create_or_load_master(
        "M_VaM_Lips",
        lambda m: _wire_common_pbr(
            m,
            subsurface_profile=sp_lips,
            two_sided=False,
            default_roughness=0.22,
            default_rough_min=0.16,
            default_rough_max=0.36,
            default_specular=0.58,
            default_normal_strength=0.58,
            default_fresnel_strength=0.10,
            fresnel_exponent=3.5,
            default_sss_weight=0.55,
        ),
        force_rebuild=force_rebuild,
        required_param="SSSWeight",
    )
    cornea = _create_or_load_master(
        "M_VaM_EyeCornea",
        _build_eye_cornea_master,
        force_rebuild=force_rebuild,
        required_param="FresnelStrength",
    )
    iris = _create_or_load_master(
        "M_VaM_IrisPupil",
        lambda m: _wire_common_pbr(
            m,
            subsurface_profile=None,
            two_sided=False,
            default_roughness=0.24,
            default_rough_min=0.16,
            default_rough_max=0.36,
            default_specular=0.48,
            default_normal_strength=0.60,
            default_fresnel_strength=0.05,
            enable_emissive_boost=True,
            default_emissive_boost=0.08,
        ),
        force_rebuild=force_rebuild,
        required_param="EmissiveBoost",
    )
    eyelash = _create_or_load_master(
        "M_VaM_Eyelash",
        lambda m: _wire_common_pbr(
            m,
            subsurface_profile=None,
            two_sided=True,
            blend_mode=unreal.BlendMode.BLEND_MASKED,
            is_masked=True,
            default_tint=(0.015, 0.012, 0.016, 1.0),
            default_roughness=0.42,
            default_specular=0.28,
            default_fresnel_strength=0.04,
            clip_value=0.20,
        ),
        force_rebuild=force_rebuild,
        required_param="FresnelStrength",
    )
    cloth_op = _create_or_load_master(
        "M_VaM_ClothOpaque",
        lambda m: _wire_common_pbr(
            m,
            subsurface_profile=None,
            two_sided=True,
            default_roughness=0.46,
            default_rough_min=0.22,
            default_rough_max=0.68,
            default_specular=0.44,
            default_normal_strength=0.85,
            default_fresnel_strength=0.16,
            fresnel_exponent=3.5,
        ),
        force_rebuild=force_rebuild,
        required_param="FresnelStrength",
    )
    cloth_mk = _create_or_load_master(
        "M_VaM_ClothMasked",
        lambda m: _wire_common_pbr(
            m,
            subsurface_profile=None,
            two_sided=True,
            blend_mode=unreal.BlendMode.BLEND_MASKED,
            is_masked=True,
            default_roughness=0.45,
            default_rough_min=0.22,
            default_rough_max=0.68,
            default_specular=0.44,
            default_normal_strength=0.85,
            default_fresnel_strength=0.16,
            fresnel_exponent=3.5,
            clip_value=0.28,
        ),
        force_rebuild=force_rebuild,
        required_param="FresnelStrength",
    )
    cloth_tr = _create_or_load_master(
        "M_VaM_ClothTranslucent",
        lambda m: _wire_common_pbr(
            m,
            subsurface_profile=None,
            two_sided=True,
            blend_mode=unreal.BlendMode.BLEND_TRANSLUCENT,
            is_translucent=True,
            default_roughness=0.40,
            default_rough_min=0.20,
            default_rough_max=0.65,
            default_specular=0.46,
            default_normal_strength=0.80,
            default_fresnel_strength=0.18,
            fresnel_exponent=3.5,
        ),
        force_rebuild=force_rebuild,
        required_param="FresnelStrength",
    )
    hair = _create_or_load_master(
        "M_VaM_HairCard",
        _build_hair_card_master,
        force_rebuild=force_rebuild,
        enable_hair_strands=True,
        required_param="FresnelStrength",
    )

    return {
        "skin": skin,
        "lips": lips,
        "eye_cornea": cornea,
        "iris": iris,
        "pupil": iris,
        "eyelash": eyelash,
        "cloth_opaque": cloth_op,
        "cloth_masked": cloth_mk,
        "cloth_translucent": cloth_tr,
        "hair_card": hair,
        "metal": cloth_op,
    }


def import_textures(manifest, bundle_dir, dest_tex_dir):
    """Import all PNG textures listed in ue_manifest.json with exact sRGB/Normal(DirectX -Y)/Linear settings."""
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
                # CRITICAL v3.1 FIX: VaM/Blender normal maps are OpenGL (+Y up); UE5 requires DirectX (-Y down)!
                try:
                    tex_asset.set_editor_property("flip_green_channel", True)
                except Exception:
                    pass
            elif not is_srgb:
                # Keep TC_DEFAULT + srgb=False so SAMPLERTYPE_LINEAR_COLOR compiles cleanly across UE 5.3-5.8!
                tex_asset.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_DEFAULT)
                tex_asset.set_editor_property("srgb", False)
            else:
                tex_asset.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_DEFAULT)
                tex_asset.set_editor_property("srgb", True)
            try:
                tex_asset.modify()
                tex_asset.post_edit_change()
            except Exception:
                pass
        except Exception as exc:
            unreal.log_warning(f"[VaM2UE] Texture settings warning ({asset_path}): {exc}")
        imported[tid] = tex_asset

    return imported


def create_material_instances(manifest, masters, imported_textures, dest_mat_dir):
    """Create one v3.1 LookDev MaterialInstanceConstant per material slot in ue_manifest.json."""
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
        # Clear stale overrides on re-import so switched archetypes never carry old static switches
        try:
            MEL.clear_all_material_instance_parameters(mi)
        except Exception:
            pass

        colors = meta.get("colors") or {}
        scalars = meta.get("scalars") or {}
        tex_map = meta.get("textures") or {}

        def set_vec_srgb(pname, arr):
            if arr and len(arr) >= 3:
                col = unreal.LinearColor(
                    _srgb_to_linear(arr[0]),
                    _srgb_to_linear(arr[1]),
                    _srgb_to_linear(arr[2]),
                    float(arr[3]) if len(arr) >= 4 else 1.0,
                )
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
                except Exception as exc:
                    unreal.log_warning(f"[VaM2UE] MI param warning ({mi_name}.{pname}): {exc}")

        set_vec_srgb("TintColor", colors.get("tint"))
        set_vec_srgb("RootColor", colors.get("rootColor"))
        set_vec_srgb("TipColor", colors.get("tipColor"))
        set_vec_srgb("SpecColor", colors.get("specColor"))

        set_sc("Roughness", scalars.get("roughness"))
        set_sc("RoughnessMin", scalars.get("roughnessMin"))
        set_sc("RoughnessMax", scalars.get("roughnessMax"))
        set_sc("Metallic", scalars.get("metallic"))
        set_sc("Specular", scalars.get("specular"))
        set_sc("NormalStrength", scalars.get("normalStrength"))
        set_sc("Opacity", scalars.get("opacity"))
        set_sc("FresnelStrength", scalars.get("fresnelStrength"))
        set_sc("SSSWeight", scalars.get("sssWeight"))
        set_sc("EmissiveBoost", scalars.get("emissiveBoost"))

        set_tex("DiffuseTex", "UseDiffuseTex", tex_map.get("diffuse", ""))
        set_tex("DecalTex", "UseDecalTex", tex_map.get("decal", ""))
        set_tex("NormalTex", "UseNormalTex", tex_map.get("normal", ""))
        set_tex("GlossTex", "UseGlossTex", tex_map.get("gloss", ""))
        set_tex("SpecTex", "UseSpecTex", tex_map.get("specular", ""))
        set_tex("AlphaTex", "UseAlphaTex", tex_map.get("alpha", ""))

        MEL.update_material_instance(mi)
        try:
            mi.post_edit_change()
        except Exception:
            pass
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
            skel_mesh.post_edit_change()
        except Exception:
            pass
    return assigned
