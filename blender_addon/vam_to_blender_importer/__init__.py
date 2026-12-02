bl_info = {
    "name": "VaM to Blender & UE5 Suite (VaM2Blender v3.0)",
    "author": "VaM2Blender",
    "version": (3, 0, 0),
    "blender": (4, 2, 0),
    "location": "File > Import > VaM Person Bundle (manifest.json) | View3D > Sidebar > VaM Import",
    "description": "VaM <-> Blender 5.1 -> Unreal Engine 5 full character pipeline: VaM Morph Shape Keys & UI, Quick Texture Studio, Clothing Auto-Refit, lossless VaM round-trip, and modular UE5 export (FBX/GLB + ARKit 52 + Groom).",
    "category": "Import-Export",
}

import json
import math
import os
import struct
from array import array

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    StringProperty,
)
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix, Vector

from . import vam_core_math
from . import vam_lookdev
from . import vam_morphs
from . import vam_roundtrip
from . import vam_textures
from . import vam_ue_export


# =============================================================================
# Coordinate Conversion: Unity (LH, Y-up, +Z front) <-> Blender (RH, Z-up, -Y front)
# Basis matrix P: (x, y, z) -> (-x, -z, y), det(P) = -1, P^-1 = P.
# For any rigid matrix M_unity (det=+1): M_blender = P @ M_unity @ P (det=+1).
# Because det(P) = -1, polygon winding MUST be reversed to keep outward normals.
# =============================================================================

UNITY_TO_BLENDER_P = Matrix((
    (-1.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, -1.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
))


def as_float(val, default=0.0):
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return float(val)
    try:
        return float(str(val).strip())
    except Exception:
        return default


def as_int(val, default=0):
    if val is None:
        return default
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    try:
        return int(float(str(val).strip()))
    except Exception:
        return default


def as_bool(val, default=False):
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    s = str(val).strip().lower()
    if s in ("true", "1", "yes"):
        return True
    if s in ("false", "0", "no", ""):
        return False
    return default


def as_float_list(val, expected_len=None, default=None):
    if val is None:
        return list(default) if default is not None else []
    if isinstance(val, str):
        parts = val.replace(",", " ").split()
        out = [as_float(p, 0.0) for p in parts]
    elif isinstance(val, (list, tuple)):
        out = [as_float(p, 0.0) for p in val]
    else:
        out = [as_float(val, 0.0)]
    if expected_len is not None and len(out) < expected_len:
        if default is not None:
            out.extend(default[len(out):expected_len])
        else:
            out.extend([0.0] * (expected_len - len(out)))
    return out


def srgb_to_linear(c):
    """Convert a single sRGB channel [0..1] (Unity Color) to Blender Linear RGB."""
    c = max(0.0, min(1.0, float(c)))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def srgb_rgba_to_linear(rgba):
    return (
        srgb_to_linear(rgba[0]),
        srgb_to_linear(rgba[1]),
        srgb_to_linear(rgba[2]),
        float(rgba[3]) if len(rgba) > 3 else 1.0,
    )


def unity_mat_to_blender(flat16):
    f = as_float_list(flat16, 16)
    m_u = Matrix((
        (f[0], f[1], f[2], f[3]),
        (f[4], f[5], f[6], f[7]),
        (f[8], f[9], f[10], f[11]),
        (f[12], f[13], f[14], f[15]),
    ))
    return UNITY_TO_BLENDER_P @ m_u @ UNITY_TO_BLENDER_P


def unity_pt_to_blender(x, y, z):
    return (-x, -z, y)


def unity_vec3_buffer_to_blender_list(floats_arr):
    """Convert flat Unity [x0,y0,z0,...] float array to list of Blender (-x,-z,y) tuples."""
    n = len(floats_arr) // 3
    out = [None] * n
    for i in range(n):
        idx = i * 3
        out[i] = (-floats_arr[idx], -floats_arr[idx + 2], floats_arr[idx + 1])
    return out


# =============================================================================
# Binary Readers (.v2bm mesh & .v2bh sim hair)
# =============================================================================

def read_v2bm(filepath):
    with open(filepath, "rb") as f:
        data = f.read()

    if len(data) < 24 or data[0:4] != b"V2BM":
        raise ValueError(f"Invalid V2BM mesh file: {filepath}")

    version, flags, v_count, f_count, idx_count = struct.unpack_from("<5I", data, 4)
    if version != 1:
        raise ValueError(f"Unsupported V2BM version {version} in {filepath}")

    offset = 24
    has_rest = bool(flags & 1)
    has_posed = bool(flags & 2)
    has_norm = bool(flags & 4)
    has_uv = bool(flags & 8)
    has_wgt = bool(flags & 16)

    def read_floats(count):
        nonlocal offset
        arr = array("f")
        byte_len = count * 4
        arr.frombytes(data[offset:offset + byte_len])
        offset += byte_len
        return arr

    rest_verts = read_floats(v_count * 3) if has_rest else None
    posed_verts = read_floats(v_count * 3) if has_posed else None
    normals = read_floats(v_count * 3) if has_norm else None
    uvs = read_floats(v_count * 2) if has_uv else None

    face_counts = array("B")
    face_counts.frombytes(data[offset:offset + f_count])
    offset += f_count

    face_mats = array("h")
    face_mats.frombytes(data[offset:offset + f_count * 2])
    offset += f_count * 2

    face_indices = array("I")
    face_indices.frombytes(data[offset:offset + idx_count * 4])
    offset += idx_count * 4

    w_bone_idx = None
    w_bone_wgt = None
    if has_wgt:
        w_bone_idx = array("H")
        w_bone_idx.frombytes(data[offset:offset + v_count * 4 * 2])
        offset += v_count * 4 * 2
        w_bone_wgt = read_floats(v_count * 4)

    return {
        "vertex_count": v_count,
        "face_count": f_count,
        "rest_verts": rest_verts,
        "posed_verts": posed_verts,
        "normals": normals,
        "uvs": uvs,
        "face_counts": face_counts,
        "face_mats": face_mats,
        "face_indices": face_indices,
        "w_bone_idx": w_bone_idx,
        "w_bone_wgt": w_bone_wgt,
    }


def read_v2bh(filepath):
    with open(filepath, "rb") as f:
        data = f.read()

    if len(data) < 20 or data[0:4] != b"V2BH":
        raise ValueError(f"Invalid V2BH hair file: {filepath}")

    version, strand_count, segments, flags = struct.unpack_from("<4I", data, 4)
    if version != 1:
        raise ValueError(f"Unsupported V2BH version {version} in {filepath}")

    offset = 20
    total_pts = strand_count * segments
    has_rest = bool(flags & 1)
    has_posed = bool(flags & 2)
    has_tris = bool(flags & 4)

    def read_floats(count):
        nonlocal offset
        arr = array("f")
        byte_len = count * 4
        arr.frombytes(data[offset:offset + byte_len])
        offset += byte_len
        return arr

    rest_pts = read_floats(total_pts * 3) if has_rest else None
    posed_pts = read_floats(total_pts * 3) if has_posed else None

    tri_indices = None
    if has_tris and offset + 4 <= len(data):
        tri_idx_count = struct.unpack_from("<I", data, offset)[0]
        offset += 4
        byte_len = tri_idx_count * 4
        if offset + byte_len <= len(data):
            tri_indices = array("I")
            tri_indices.frombytes(data[offset:offset + byte_len])
            offset += byte_len

    return {
        "strand_count": strand_count,
        "segments": segments,
        "rest_pts": rest_pts,
        "posed_pts": posed_pts,
        "tri_indices": tri_indices,
    }


# =============================================================================
# Blender 5.1 Safe Helpers (Materials, Nodes, Collections)
# =============================================================================

def set_bsdf_input(bsdf, names, value):
    for name in names:
        sock = bsdf.inputs.get(name)
        if sock is not None:
            try:
                sock.default_value = value
            except Exception:
                pass
            return sock
    return None


def get_bsdf_input(bsdf, names):
    for name in names:
        sock = bsdf.inputs.get(name)
        if sock is not None:
            return sock
    return None


def set_material_alpha_mode(mat, mode="BLENDED"):
    """Blender 4.2+/5.1 uses surface_render_method; older Blender uses blend_method."""
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED" if mode == "BLENDED" else "DITHERED"
    elif hasattr(mat, "blend_method"):
        mat.blend_method = "BLEND" if mode == "BLENDED" else "HASHED"


def make_collection(name, parent=None):
    col = bpy.data.collections.new(name)
    if parent is None:
        bpy.context.scene.collection.children.link(col)
    else:
        parent.children.link(col)
    return col


def link_object_to_collection(obj, col):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)


# =============================================================================
# Texture & PBR Material Builder
# =============================================================================

class MaterialBuilder:
    def __init__(self, bundle_dir, manifest):
        self.bundle_dir = bundle_dir
        self.tex_meta = {t["id"]: t for t in manifest.get("textures", [])}
        self.mat_meta = {m["id"]: m for m in manifest.get("materials", [])}
        self.loaded_images = {}
        self.built_materials = {}

    def get_image(self, tex_id, non_color=False):
        key = (tex_id, non_color)
        if key in self.loaded_images:
            return self.loaded_images[key]

        meta = self.tex_meta.get(tex_id)
        if not meta:
            return None

        img_path = os.path.normpath(os.path.join(self.bundle_dir, meta["file"]))
        if not os.path.isfile(img_path):
            return None

        # Reuse image data-block if same path & colorspace
        img = bpy.data.images.load(img_path, check_existing=True)
        if non_color or as_bool(meta.get("isNormal")) or as_bool(meta.get("isLinear")):
            try:
                img.colorspace_settings.name = "Non-Color"
            except Exception:
                pass
        else:
            try:
                img.colorspace_settings.name = "sRGB"
            except Exception:
                pass

        self.loaded_images[key] = img
        vam_roundtrip.tag_image_for_roundtrip(img, tex_id, meta.get("file", ""))
        return img

    def get_material(self, mat_id, category="clothing"):
        if not mat_id:
            return None
        cache_key = (mat_id, category)
        if cache_key in self.built_materials:
            return self.built_materials[cache_key]

        meta = self.mat_meta.get(mat_id)
        if not meta:
            return None

        mat_name = meta.get("name", mat_id)
        shader_name = meta.get("shader", "")
        shader_lower = shader_name.lower()
        name_lower = mat_name.lower()

        mat = bpy.data.materials.new(name=mat_name)
        mat.use_nodes = True
        nt = mat.node_tree
        nodes = nt.nodes
        links = nt.links
        nodes.clear()

        colors = meta.get("colors", {})
        floats = meta.get("floats", {})
        textures = meta.get("textures", {})

        out_node = nodes.new("ShaderNodeOutputMaterial")
        out_node.location = (820, 0)

        base_color_srgb = as_float_list(colors.get("_Color"), 4, [1.0, 1.0, 1.0, 1.0])
        base_color_lin = srgb_rgba_to_linear(base_color_srgb)
        alpha_adjust = as_float(floats.get("_AlphaAdjust"), 0.0)
        is_separate_alpha = "separatealpha" in shader_lower
        shader_is_alpha = any(k in shader_lower for k in ("alpha", "transparent", "cutout", "fade", "glass", "lash", "hair"))

        # Detect completely invisible VaM hidden slots (_AlphaAdjust <= -0.99 always clamps to 0 even with _AlphaTex)
        if shader_is_alpha and (
            alpha_adjust <= -0.99
            or (("_AlphaTex" not in textures) and (base_color_srgb[3] + alpha_adjust) <= 0.005)
        ):
            transp = nodes.new("ShaderNodeBsdfTransparent")
            transp.location = (450, 0)
            links.new(transp.outputs["BSDF"], out_node.inputs["Surface"])
            set_material_alpha_mode(mat, "BLENDED")
            self.built_materials[cache_key] = mat
            return mat

        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (250, 0)
        links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

        # Helper to add an image texture node with optional tiling/offset
        def add_tex_node(prop_name, loc, non_color=False):
            t_info = textures.get(prop_name)
            if not t_info:
                return None
            img = self.get_image(t_info.get("id", ""), non_color=non_color)
            if img is None:
                return None

            tex_node = nodes.new("ShaderNodeTexImage")
            tex_node.image = img
            tex_node.location = loc

            scale = as_float_list(t_info.get("scale"), 2, [1.0, 1.0])
            offset = as_float_list(t_info.get("offset"), 2, [0.0, 0.0])
            if (abs(scale[0] - 1.0) > 1e-4 or abs(scale[1] - 1.0) > 1e-4 or
                    abs(offset[0]) > 1e-4 or abs(offset[1]) > 1e-4):
                tc = nodes.new("ShaderNodeTexCoord")
                tc.location = (loc[0] - 420, loc[1])
                mp = nodes.new("ShaderNodeMapping")
                mp.location = (loc[0] - 220, loc[1])
                mp.inputs["Location"].default_value = (offset[0], offset[1], 0.0)
                mp.inputs["Scale"].default_value = (scale[0], scale[1], 1.0)
                links.new(tc.outputs["UV"], mp.inputs["Vector"])
                links.new(mp.outputs["Vector"], tex_node.inputs["Vector"])
            return tex_node

        def bypass_shadow_rays():
            """Allow light rays through translucent glass/cornea/sheer silk so they don't cast dark shadows."""
            lp = nodes.new("ShaderNodeLightPath")
            lp.location = (380, 260)
            tr = nodes.new("ShaderNodeBsdfTransparent")
            tr.location = (380, -220)
            mix_sh = nodes.new("ShaderNodeMixShader")
            mix_sh.location = (600, 0)
            links.new(lp.outputs["Is Shadow Ray"], mix_sh.inputs["Fac"])
            links.new(bsdf.outputs["BSDF"], mix_sh.inputs[1])
            links.new(tr.outputs["BSDF"], mix_sh.inputs[2])
            links.new(mix_sh.outputs["Shader"], out_node.inputs["Surface"])

        # Detect special eye moisture / cornea / iris / lips / real body skin surfaces
        is_eye_moisture = any(k in name_lower for k in ("eyemoisture", "cornea", "eyereflection", "tear"))
        is_eyelash = "eyelash" in name_lower or "lash" in name_lower
        is_iris_or_pupil = any(k in name_lower for k in ("iris", "pupil"))
        is_lips = (category == "body") and ("lip" in name_lower)
        is_non_skin_part = is_iris_or_pupil or is_lips or any(k in name_lower for k in ("sclera", "teeth", "mouth", "gum", "nail", "tongue"))
        is_skin = (category == "body") and ("subsurface" in shader_lower) and not is_eye_moisture and not is_eyelash and not is_non_skin_part
        is_hair_scalp = (category == "hair_mesh") or ("scalp" in name_lower) or ("hair" in shader_lower)
        spec_int = as_float(floats.get("_SpecInt", floats.get("_SpecularIntensity")), 0.5)
        is_metal_ornament = (category == "clothing") and (
            any(k in name_lower for k in ("jinshu", "metal", "gold", "silver", "chrome", "shipin", "erzhui", "fenghuang", "etou", "xianglian"))
            or (spec_int >= 2.5 and ("_MainTex" not in textures))
        )

        base_col_rgba = (base_color_lin[0], base_color_lin[1], base_color_lin[2], 1.0)
        set_bsdf_input(bsdf, ("Base Color",), base_col_rgba)

        # Base Color + optional sRGB->Linear Tint + optional Decal overlay (VaM makeup/tattoos)
        main_tex = add_tex_node("_MainTex", (-520, 320), non_color=False)
        decal_tex = add_tex_node("_DecalTex", (-520, 40), non_color=False)

        color_out_sock = None
        if main_tex is not None:
            color_out_sock = main_tex.outputs["Color"]
            # Multiply by linear _Color tint if not pure white
            if any(abs(base_color_srgb[c] - 1.0) > 0.015 for c in range(3)):
                tint_mix = nodes.new("ShaderNodeMix")
                tint_mix.data_type = "RGBA"
                tint_mix.blend_type = "MULTIPLY"
                tint_mix.inputs["Factor"].default_value = 1.0
                tint_mix.location = (-200, 320)
                links.new(color_out_sock, tint_mix.inputs["A"])
                tint_mix.inputs["B"].default_value = base_col_rgba
                color_out_sock = tint_mix.outputs["Result"]

        if decal_tex is not None:
            if color_out_sock is not None:
                decal_mix = nodes.new("ShaderNodeMix")
                decal_mix.data_type = "RGBA"
                decal_mix.blend_type = "MIX"
                decal_mix.location = (0, 260)
                links.new(decal_tex.outputs["Alpha"], decal_mix.inputs["Factor"])
                links.new(color_out_sock, decal_mix.inputs["A"])
                links.new(decal_tex.outputs["Color"], decal_mix.inputs["B"])
                color_out_sock = decal_mix.outputs["Result"]
            else:
                color_out_sock = decal_tex.outputs["Color"]

        if color_out_sock is not None:
            links.new(color_out_sock, bsdf.inputs["Base Color"])

        # Roughness / Gloss (maps VaM _Shininess / _Gloss / _GlossTex accurately without plastic sheen)
        gloss_tex = add_tex_node("_GlossTex", (-520, -240), non_color=True)
        metallic_gloss_tex = add_tex_node("_MetallicGlossMap", (-520, -240), non_color=True) if gloss_tex is None else None

        if is_iris_or_pupil:
            # Iris & pupil sit BEHIND the glossy cornea: keep them diffuse so lights don't wash them out white!
            if "pupil" in name_lower:
                set_bsdf_input(bsdf, ("Base Color",), (0.005, 0.005, 0.005, 1.0))
                set_bsdf_input(bsdf, ("Roughness",), 0.92)
                set_bsdf_input(bsdf, ("Specular IOR Level", "Specular"), 0.0)
            else:
                set_bsdf_input(bsdf, ("Roughness",), 0.65)
                set_bsdf_input(bsdf, ("Specular IOR Level", "Specular"), 0.10)
            set_bsdf_input(bsdf, ("Coat Weight", "Clearcoat"), 0.0)
        elif gloss_tex is not None:
            inv_node = nodes.new("ShaderNodeInvert")
            inv_node.location = (-180, -220)
            links.new(gloss_tex.outputs["Color"], inv_node.inputs["Color"])
            map_r = nodes.new("ShaderNodeMapRange")
            map_r.location = (20, -220)
            if is_lips:
                map_r.inputs["To Min"].default_value = 0.20
                map_r.inputs["To Max"].default_value = 0.52
            elif is_skin:
                map_r.inputs["To Min"].default_value = 0.30
                map_r.inputs["To Max"].default_value = 0.78
            else:
                map_r.inputs["To Min"].default_value = 0.22
                map_r.inputs["To Max"].default_value = 0.88
            links.new(inv_node.outputs["Color"], map_r.inputs["Value"])
            links.new(map_r.outputs["Result"], bsdf.inputs["Roughness"])
        elif metallic_gloss_tex is not None:
            inv_node = nodes.new("ShaderNodeInvert")
            inv_node.location = (-180, -220)
            links.new(metallic_gloss_tex.outputs["Alpha"], inv_node.inputs["Color"])
            links.new(inv_node.outputs["Color"], bsdf.inputs["Roughness"])
            links.new(metallic_gloss_tex.outputs["Color"], bsdf.inputs["Metallic"])
        else:
            if "_Glossiness" in floats:
                rough = max(0.08, min(0.95, 1.0 - as_float(floats["_Glossiness"], 0.5)))
            elif "_Shininess" in floats or "_Gloss" in floats:
                g = as_float(floats.get("_Shininess", floats.get("_Gloss")), 4.0)
                rough = max(0.14, min(0.88, 1.0 - (g - 1.5) / 7.5))
                if category == "clothing" and not is_metal_ornament:
                    rough = max(rough, 0.52)
            elif is_metal_ornament:
                rough = 0.24
            elif is_hair_scalp:
                rough = 0.75
            elif category == "clothing":
                rough = 0.68
            else:
                rough = 0.46 if is_skin else (0.34 if is_lips else 0.55)
            set_bsdf_input(bsdf, ("Roughness",), rough)

        if "_Metallic" in floats and metallic_gloss_tex is None:
            set_bsdf_input(bsdf, ("Metallic",), max(0.0, min(1.0, as_float(floats["_Metallic"], 0.0))))
        elif is_metal_ornament:
            set_bsdf_input(bsdf, ("Metallic",), 0.45)
            set_bsdf_input(bsdf, ("Coat Weight", "Clearcoat"), 0.25)

        # Specular color & map (scale _SpecTex by VaM _SpecInt so clothing/skin never look like glossy plastic!)
        if "_SpecColor" in colors:
            sc_lin = srgb_rgba_to_linear(as_float_list(colors.get("_SpecColor"), 4, [1.0, 1.0, 1.0, 1.0]))
            set_bsdf_input(bsdf, ("Specular Tint",), (sc_lin[0], sc_lin[1], sc_lin[2], 1.0))

        spec_tex = add_tex_node("_SpecTex", (-520, -480), non_color=True)
        if not is_iris_or_pupil:
            spec_sock = get_bsdf_input(bsdf, ("Specular IOR Level", "Specular"))
            if is_hair_scalp:
                set_bsdf_input(bsdf, ("Specular IOR Level", "Specular"), 0.08)
            elif spec_tex is not None and spec_sock is not None:
                mul_s = nodes.new("ShaderNodeMath")
                mul_s.operation = "MULTIPLY"
                mul_s.use_clamp = True
                mul_s.location = (-160, -460)
                links.new(spec_tex.outputs["Color"], mul_s.inputs[0])
                scale_k = 0.28 if is_lips else (0.24 if is_skin else 0.18)
                mul_s.inputs[1].default_value = max(0.0, min(0.60, spec_int * scale_k))
                links.new(mul_s.outputs["Value"], spec_sock)
            elif "_SpecInt" in floats or "_SpecularIntensity" in floats:
                scale_k = 0.28 if is_metal_ornament else (0.25 if is_lips else 0.20)
                spec_val = max(0.0, min(0.80, spec_int * scale_k))
                set_bsdf_input(bsdf, ("Specular IOR Level", "Specular"), spec_val)

        # Normal map
        bump_tex = add_tex_node("_BumpMap", (-520, -760), non_color=True)
        if bump_tex is not None:
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (-80, -740)
            strength = as_float(floats.get("_DiffuseBumpiness", floats.get("_BumpScale", 0.8)), 0.8)
            nmap.inputs["Strength"].default_value = max(0.0, min(1.2, strength))
            links.new(bump_tex.outputs["Color"], nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

        # Emission
        em_tex = add_tex_node("_EmissionMap", (-520, -1020), non_color=False)
        if em_tex is not None:
            em_sock = get_bsdf_input(bsdf, ("Emission Color", "Emission"))
            if em_sock is not None:
                links.new(em_tex.outputs["Color"], em_sock)
                set_bsdf_input(bsdf, ("Emission Strength",), 1.0)
        elif "_EmissionColor" in colors:
            ec = srgb_rgba_to_linear(as_float_list(colors.get("_EmissionColor"), 4, [0.0, 0.0, 0.0, 1.0]))
            if ec[0] > 0.005 or ec[1] > 0.005 or ec[2] > 0.005:
                set_bsdf_input(bsdf, ("Emission Color", "Emission"), (ec[0], ec[1], ec[2], 1.0))
                set_bsdf_input(bsdf, ("Emission Strength",), 1.0)

        # Alpha / Transparency (faithful VaM SeparateAlpha + _AlphaAdjust logic!)
        alpha_tex = add_tex_node("_AlphaTex", (-520, 600), non_color=True)
        needs_alpha = (
            alpha_tex is not None
            or is_eye_moisture
            or is_eyelash
            or base_color_srgb[3] < 0.99
            or alpha_adjust < -0.02
            or (shader_is_alpha and not is_separate_alpha)
        )

        if is_eye_moisture:
            # Crystal-clear cornea/moisture: 96% transparent + 4% sharp pinpoint catchlight (zero white fog, zero shadow)
            nodes.clear()
            out_node = nodes.new("ShaderNodeOutputMaterial")
            out_node.location = (600, 0)
            tr_bsdf = nodes.new("ShaderNodeBsdfTransparent")
            tr_bsdf.location = (0, 120)
            if ("eyereflection" in name_lower or "tear" in name_lower) and base_color_srgb[3] <= 0.02:
                links.new(tr_bsdf.outputs["BSDF"], out_node.inputs["Surface"])
            else:
                gl_bsdf = nodes.new("ShaderNodeBsdfGlossy")
                gl_bsdf.location = (0, -80)
                gl_bsdf.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
                gl_bsdf.inputs["Roughness"].default_value = 0.02
                mix_eye = nodes.new("ShaderNodeMixShader")
                mix_eye.location = (220, 40)
                mix_eye.inputs["Fac"].default_value = 0.03
                links.new(tr_bsdf.outputs["BSDF"], mix_eye.inputs[1])
                links.new(gl_bsdf.outputs["BSDF"], mix_eye.inputs[2])

                lp = nodes.new("ShaderNodeLightPath")
                lp.location = (220, 240)
                mix_sh = nodes.new("ShaderNodeMixShader")
                mix_sh.location = (420, 40)
                links.new(lp.outputs["Is Shadow Ray"], mix_sh.inputs["Fac"])
                links.new(mix_eye.outputs["Shader"], mix_sh.inputs[1])
                links.new(tr_bsdf.outputs["BSDF"], mix_sh.inputs[2])
                links.new(mix_sh.outputs["Shader"], out_node.inputs["Surface"])
            set_material_alpha_mode(mat, "BLENDED")
            self.built_materials[cache_key] = mat
            return mat
        elif needs_alpha:
            if alpha_tex is not None:
                alpha_sock = alpha_tex.outputs["Color"]
                if abs(alpha_adjust) > 0.01:
                    add_a = nodes.new("ShaderNodeMath")
                    add_a.operation = "ADD"
                    add_a.use_clamp = True
                    add_a.location = (-160, 560)
                    links.new(alpha_sock, add_a.inputs[0])
                    add_a.inputs[1].default_value = alpha_adjust
                    links.new(add_a.outputs["Value"], bsdf.inputs["Alpha"])
                else:
                    links.new(alpha_sock, bsdf.inputs["Alpha"])
                if is_hair_scalp:
                    set_material_alpha_mode(mat, "BLENDED")
                    bypass_shadow_rays()
                else:
                    set_material_alpha_mode(mat, "DITHERED")
            elif (not is_separate_alpha) and main_tex is not None and (shader_is_alpha or is_eyelash):
                if abs(alpha_adjust) > 0.01:
                    add_a = nodes.new("ShaderNodeMath")
                    add_a.operation = "ADD"
                    add_a.use_clamp = True
                    add_a.location = (-160, 560)
                    links.new(main_tex.outputs["Alpha"], add_a.inputs[0])
                    add_a.inputs[1].default_value = alpha_adjust
                    links.new(add_a.outputs["Value"], bsdf.inputs["Alpha"])
                else:
                    links.new(main_tex.outputs["Alpha"], bsdf.inputs["Alpha"])
                set_material_alpha_mode(mat, "DITHERED")
            else:
                # SeparateAlpha without _AlphaTex -> uniform sheer translucency (e.g. silk stockings!)
                alpha_val = max(0.0, min(1.0, base_color_srgb[3] + alpha_adjust))
                set_bsdf_input(bsdf, ("Alpha",), alpha_val)
                if alpha_val < 0.98:
                    set_material_alpha_mode(mat, "BLENDED")
                    bypass_shadow_rays()

        # Subtle warm human skin SSS ONLY on actual body skin (never bleach crimson lips!)
        if is_skin:
            set_bsdf_input(bsdf, ("Subsurface Weight", "Subsurface"), 0.05)
            set_bsdf_input(bsdf, ("Subsurface Scale",), 0.004)
            set_bsdf_input(bsdf, ("Subsurface Radius",), (1.0, 0.30, 0.18))
        elif is_lips:
            set_bsdf_input(bsdf, ("Subsurface Weight", "Subsurface"), 0.015)
            set_bsdf_input(bsdf, ("Subsurface Scale",), 0.003)
            set_bsdf_input(bsdf, ("Subsurface Radius",), (1.0, 0.25, 0.15))

        self.built_materials[cache_key] = mat
        vam_roundtrip.tag_material_for_roundtrip(mat, meta, category)
        # Apply v3.1 VaM LookDev calibration automatically on import!
        obj_role = "body" if category == "body" else ("hair_mesh" if category == "hair_mesh" else "clothing")
        try:
            vam_lookdev.upgrade_material_to_vam_lookdev(mat, obj_role=obj_role)
        except Exception:
            pass
        return mat

    def build_sim_hair_material(self, sh_meta):
        name = "HairMat_" + sh_meta.get("name", sh_meta.get("id", "SimHair"))
        mat = bpy.data.materials.new(name=name)
        mat.use_nodes = True
        nt = mat.node_tree
        nodes = nt.nodes
        links = nt.links
        nodes.clear()

        out_node = nodes.new("ShaderNodeOutputMaterial")
        out_node.location = (550, 0)

        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (220, 0)
        links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

        root_c = srgb_rgba_to_linear(as_float_list(sh_meta.get("rootColor"), 4, [0.1, 0.06, 0.04, 1.0]))
        tip_c = srgb_rgba_to_linear(as_float_list(sh_meta.get("tipColor"), 4, [0.22, 0.14, 0.09, 1.0]))
        spec_c = srgb_rgba_to_linear(as_float_list(sh_meta.get("specularColor"), 4, [0.8, 0.75, 0.7, 1.0]))
        rolloff = as_float(sh_meta.get("colorRolloff"), 0.0)
        diffuse = max(0.0, min(1.5, as_float(sh_meta.get("diffuse"), 0.5)))
        primary_spec = max(4.0, min(512.0, as_float(sh_meta.get("primarySpecular"), 64.0)))

        # Respect VaM hair diffuse darkness (e.g. diffuse=0.1 produces deep silky obsidian-navy hair)
        diff_mul = 0.22 + 0.78 * min(1.0, diffuse) if diffuse < 0.85 else 1.0
        root_eff = [root_c[i] * diff_mul for i in range(3)]
        tip_eff = [tip_c[i] * diff_mul for i in range(3)]

        # In VaM, colorRolloff <= 0.05 means pure rootColor (tipColor unused)
        if rolloff <= 0.05:
            set_bsdf_input(bsdf, ("Base Color",), (root_eff[0], root_eff[1], root_eff[2], 1.0))
        else:
            t_blend = max(0.0, min(1.0, rolloff))
            eff_tip = [root_eff[i] * (1.0 - t_blend) + tip_eff[i] * t_blend for i in range(3)]
            hair_info = nodes.new("ShaderNodeHairInfo")
            hair_info.location = (-400, 160)

            ramp = nodes.new("ShaderNodeValToRGB")
            ramp.location = (-120, 160)
            ramp.color_ramp.elements[0].position = 0.0
            ramp.color_ramp.elements[0].color = (root_eff[0], root_eff[1], root_eff[2], 1.0)
            ramp.color_ramp.elements[1].position = 1.0
            ramp.color_ramp.elements[1].color = (eff_tip[0], eff_tip[1], eff_tip[2], 1.0)

            links.new(hair_info.outputs["Intercept"], ramp.inputs["Fac"])
            links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])

        # Tight silky highlight matching VaM Kajiya-Kay without chalky white Sheen dust or bright white crown glare!
        hair_rough = max(0.28, min(0.55, 0.50 - 0.14 * min(1.0, primary_spec / 200.0)))
        # Tint specular toward hair base color so dark/black hair shows realistic silky sheen instead of white rim glare
        spec_tint = [spec_c[i] * 0.45 + root_c[i] * 0.55 for i in range(3)]
        set_bsdf_input(bsdf, ("Roughness",), hair_rough)
        set_bsdf_input(bsdf, ("Specular IOR Level", "Specular"), 0.06)
        set_bsdf_input(bsdf, ("Specular Tint",), (spec_tint[0], spec_tint[1], spec_tint[2], 1.0))
        set_bsdf_input(bsdf, ("Coat Weight", "Clearcoat"), 0.0)
        set_bsdf_input(bsdf, ("Sheen Weight", "Sheen"), 0.0)

        try:
            vam_lookdev.upgrade_material_to_vam_lookdev(mat, obj_role="hair_curve")
        except Exception:
            pass
        return mat


# =============================================================================
# Armature Builder (Rest Pose + Exact Current Pose Alignment)
# =============================================================================

def build_armature(char_name, bones_meta, apply_current_pose, target_col):
    if not bones_meta:
        return None, {}, {}

    arm_data = bpy.data.armatures.new(char_name + "_Armature")
    arm_data.display_type = "STICK"
    arm_obj = bpy.data.objects.new(char_name + "_Armature", arm_data)
    link_object_to_collection(arm_obj, target_col)

    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")

    edit_bones = arm_data.edit_bones
    rest_mats = {}
    pose_mats = {}
    children_map = {b["id"]: [] for b in bones_meta}
    parent_map = {}

    for b in bones_meta:
        bid = b["id"]
        rest_mats[bid] = unity_mat_to_blender(b["restMatrix"])
        pose_mats[bid] = unity_mat_to_blender(b["poseMatrix"])
        pid = b.get("parentId", "")
        parent_map[bid] = pid
        if pid in children_map:
            children_map[pid].append(bid)

    # Pass 1: Create bones at exact rest head positions
    created = {}
    for b in bones_meta:
        bid = b["id"]
        r_mat = rest_mats[bid]
        eb = edit_bones.new(bid)
        eb.head = r_mat.translation.copy()
        # Temporary tail
        y_dir = r_mat.to_3x3().col[1]
        if y_dir.length < 1e-5:
            y_dir = Vector((0.0, 0.0, 1.0))
        else:
            y_dir = y_dir.normalized()
        eb.tail = eb.head + y_dir * 0.05
        created[bid] = eb

    # Pass 2: Assign parents & orient visual bone tails toward children
    for b in bones_meta:
        bid = b["id"]
        eb = created[bid]
        pid = parent_map.get(bid, "")
        if pid and pid in created:
            eb.parent = created[pid]
            eb.use_connect = False

        kids = children_map.get(bid, [])
        r_mat = rest_mats[bid]
        tail_set = False
        if kids:
            avg_child = Vector((0.0, 0.0, 0.0))
            for cid in kids:
                avg_child += rest_mats[cid].translation
            avg_child /= float(len(kids))
            diff = avg_child - eb.head
            if diff.length > 0.005:
                length = max(0.015, min(0.25, diff.length))
                eb.tail = eb.head + diff.normalized() * length
                tail_set = True

        if not tail_set:
            if pid and pid in created:
                p_diff = eb.head - created[pid].head
                if p_diff.length > 0.005:
                    eb.tail = eb.head + p_diff.normalized() * max(0.015, min(0.08, p_diff.length * 0.5))
                    tail_set = True

        if not tail_set:
            y_dir = r_mat.to_3x3().col[1]
            y_dir = y_dir.normalized() if y_dir.length > 1e-5 else Vector((0.0, 0.0, 1.0))
            eb.tail = eb.head + y_dir * 0.04

        # Align roll cleanly
        z_ref = r_mat.to_3x3().col[2]
        if z_ref.length > 1e-5:
            eb.align_roll(z_ref)

    bpy.ops.object.mode_set(mode="OBJECT")

    # Compute exact rigid deformation D_b = C_b @ R_b^-1 for each bone
    deform_mats = {}
    local_edit_mats = {}
    for b in bones_meta:
        bid = b["id"]
        bone_obj = arm_data.bones.get(bid)
        if bone_obj is None:
            continue
        e_mat = bone_obj.matrix_local.copy()
        local_edit_mats[bid] = e_mat
        try:
            deform_mats[bid] = pose_mats[bid] @ rest_mats[bid].inverted()
        except Exception:
            deform_mats[bid] = Matrix.Identity(4)

    # Apply VaM current pose in Pose Mode using exact matrix_basis derivation
    if apply_current_pose:
        bpy.ops.object.mode_set(mode="POSE")
        pose_bones = arm_obj.pose.bones
        for b in bones_meta:
            bid = b["id"]
            pb = pose_bones.get(bid)
            if pb is None or bid not in local_edit_mats:
                continue

            e_b = local_edit_mats[bid]
            d_b = deform_mats[bid]
            m_target = d_b @ e_b
            pid = parent_map.get(bid, "")

            try:
                if pid and pid in local_edit_mats:
                    e_p = local_edit_mats[pid]
                    d_p = deform_mats[pid]
                    m_local_e = e_p.inverted() @ e_b
                    m_parent_target = d_p @ e_p
                    pb.matrix_basis = m_local_e.inverted() @ m_parent_target.inverted() @ m_target
                else:
                    pb.matrix_basis = e_b.inverted() @ m_target
            except Exception:
                pass
        bpy.ops.object.mode_set(mode="OBJECT")

    return arm_obj, deform_mats, rest_mats


# =============================================================================
# Mesh Importer (Body, Clothing, Hair Meshes + Weights + Sim Snapshot ShapeKey)
# =============================================================================

def import_mesh_entry(
    mesh_meta,
    bundle_dir,
    mat_builder,
    arm_obj,
    bones_meta,
    deform_mats,
    import_mode,
    add_sim_shapekey,
    target_col,
):
    filepath = os.path.normpath(os.path.join(bundle_dir, mesh_meta["file"]))
    if not os.path.isfile(filepath):
        return None

    mdata = read_v2bm(filepath)
    v_count = mdata["vertex_count"]
    f_count = mdata["face_count"]
    if v_count == 0 or f_count == 0:
        return None

    use_static_posed = (import_mode == "STATIC_SNAPSHOT") and (mdata["posed_verts"] is not None)
    if use_static_posed:
        verts = unity_vec3_buffer_to_blender_list(mdata["posed_verts"])
        # Guard against stale unposed T-pose snapshots on non-cloth items when bones moved
        if mdata["rest_verts"] is not None and mdata["w_bone_idx"] is not None and deform_mats and bones_meta:
            bone_names_chk = [b["id"] for b in bones_meta]
            lbs_verts = _eval_lbs_verts(mdata["rest_verts"], mdata["w_bone_idx"], mdata["w_bone_wgt"], bone_names_chk, deform_mats)
            sample_n = min(len(verts), 64)
            step = max(1, len(verts) // sample_n)
            avg_d = sum((Vector(verts[i]) - Vector(lbs_verts[i])).length for i in range(0, len(verts), step)) / max(1, len(range(0, len(verts), step)))
            if avg_d > 0.25:
                verts = lbs_verts
    elif import_mode == "STATIC_SNAPSHOT" and mdata["rest_verts"] is not None and mdata["w_bone_idx"] is not None and deform_mats and bones_meta:
        bone_names_chk = [b["id"] for b in bones_meta]
        verts = _eval_lbs_verts(mdata["rest_verts"], mdata["w_bone_idx"], mdata["w_bone_wgt"], bone_names_chk, deform_mats)
    elif mdata["rest_verts"] is not None:
        verts = unity_vec3_buffer_to_blender_list(mdata["rest_verts"])
    elif mdata["posed_verts"] is not None:
        verts = unity_vec3_buffer_to_blender_list(mdata["posed_verts"])
    else:
        return None

    # Build polygons with reversed winding (LH -> RH basis flip)
    fc = mdata["face_counts"]
    fm = mdata["face_mats"]
    fi = mdata["face_indices"]

    faces = []
    valid_face_mats = []
    cursor = 0
    seen_faces = set()
    for f_i in range(f_count):
        n = fc[f_i]
        raw_poly = fi[cursor:cursor + n]
        cursor += n
        # Unity LH front faces are CW; reflecting by det(P) = -1 maps CW directly to Blender RH CCW!
        # Do NOT reverse winding (reversing twice would turn every mesh inside-out).
        poly = tuple(raw_poly)
        # Deduplicate degenerate faces (Blender rejects faces with repeated vertices)
        if len(set(poly)) < 3:
            continue
        key = frozenset(poly)
        if key in seen_faces:
            continue
        seen_faces.add(key)
        faces.append(poly)
        valid_face_mats.append(fm[f_i])

    obj_name = mesh_meta.get("name", mesh_meta["id"])
    me = bpy.data.meshes.new(obj_name)
    me.from_pydata(verts, [], faces)

    # Smooth shading
    if len(me.polygons) > 0:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))

    # Assign materials
    mat_ids = mesh_meta.get("materialIds", [])
    mesh_cat = mesh_meta.get("category", "clothing")
    item_uid = mesh_meta.get("itemUid", "")
    slot_map = {}  # original mat index -> blender material slot index
    for orig_idx, mid in enumerate(mat_ids):
        if not mid:
            continue
        bmat = mat_builder.get_material(mid, category=mesh_cat)
        if bmat is not None:
            if item_uid and not bmat.get("vam_item_uid"):
                bmat["vam_item_uid"] = str(item_uid)
            slot_map[orig_idx] = len(me.materials)
            me.materials.append(bmat)

    if slot_map and len(me.polygons) == len(valid_face_mats):
        mat_indices = [slot_map.get(m_idx, 0) for m_idx in valid_face_mats]
        me.polygons.foreach_set("material_index", mat_indices)

    # Assign UVs
    uvs = mdata["uvs"]
    if uvs is not None and len(uvs) >= v_count * 2 and len(me.loops) > 0:
        uv_layer = me.uv_layers.new(name="UVMap")
        loop_uvs = [0.0] * (len(me.loops) * 2)
        for li, loop in enumerate(me.loops):
            vi = loop.vertex_index
            loop_uvs[li * 2] = uvs[vi * 2]
            loop_uvs[li * 2 + 1] = uvs[vi * 2 + 1]
        uv_layer.data.foreach_set("uv", loop_uvs)

    me.update(calc_edges=True)

    obj = bpy.data.objects.new(obj_name, me)
    link_object_to_collection(obj, target_col)

    # Skinning & Rigging
    if arm_obj is not None and import_mode != "STATIC_SNAPSHOT":
        w_idx = mdata["w_bone_idx"]
        w_wgt = mdata["w_bone_wgt"]
        rigid_bone_id = mesh_meta.get("rigidBoneId", "")

        if w_idx is not None and w_wgt is not None and len(bones_meta) > 0:
            # Create vertex groups lazily per used bone
            vgroups = {}
            bone_names = [b["id"] for b in bones_meta]
            num_bones = len(bone_names)

            for vi in range(v_count):
                base = vi * 4
                for slot in range(4):
                    bi = w_idx[base + slot]
                    bw = w_wgt[base + slot]
                    if bi != 0xFFFF and bi < num_bones and bw > 0.0001:
                        vg = vgroups.get(bi)
                        if vg is None:
                            vg = obj.vertex_groups.new(name=bone_names[bi])
                            vgroups[bi] = vg
                        vg.add((vi,), bw, "REPLACE")

            obj.parent = arm_obj
            arm_mod = obj.modifiers.new(name="Armature", type="ARMATURE")
            arm_mod.object = arm_obj
            arm_mod.use_vertex_groups = True

            # Optional VaM_LiveSim (inverse-skinned posed/morph/cloth-sim vertices!)
            if add_sim_shapekey and mdata["posed_verts"] is not None and mdata["rest_verts"] is not None and deform_mats:
                # For Body and non-cloth Hair Scalps: bake exact inverse-skinned VaM sculpt directly into base mesh
                # so Rest Pose, Animation, and Hair Scalps ALWAYS match the character's morphed head/face 100%!
                has_cloth_sim = as_bool(mesh_meta.get("hasClothSim"), False)
                bake_to_basis = (mesh_cat == "body") or (mesh_cat == "hair_mesh" and not has_cloth_sim)
                add_inverse_skinned_shapekey(
                    obj,
                    mdata["posed_verts"],
                    w_idx,
                    w_wgt,
                    bone_names,
                    deform_mats,
                    activate=(import_mode == "RIGGED_POSED" and mesh_cat in ("clothing", "hair_mesh")),
                    bake_to_basis=bake_to_basis,
                )

        elif rigid_bone_id and rigid_bone_id in arm_obj.data.bones:
            vg = obj.vertex_groups.new(name=rigid_bone_id)
            vg.add(list(range(v_count)), 1.0, "REPLACE")
            obj.parent = arm_obj
            arm_mod = obj.modifiers.new(name="Armature", type="ARMATURE")
            arm_mod.object = arm_obj
            arm_mod.use_vertex_groups = True
        else:
            obj.parent = arm_obj

    return obj


def _eval_lbs_verts(rest_floats, w_idx, w_wgt, bone_names, deform_mats):
    v_count = len(rest_floats) // 3
    num_bones = len(bone_names)
    d_list = [deform_mats.get(bn, Matrix.Identity(4)) for bn in bone_names]
    out = [None] * v_count
    for vi in range(v_count):
        p_rest = Vector((-rest_floats[vi * 3], -rest_floats[vi * 3 + 2], rest_floats[vi * 3 + 1]))
        base = vi * 4
        acc = Vector((0.0, 0.0, 0.0))
        w_sum = 0.0
        for slot in range(4):
            bi = w_idx[base + slot]
            bw = w_wgt[base + slot]
            if bi != 0xFFFF and bi < num_bones and bw > 0.0001:
                acc += (d_list[bi] @ p_rest) * bw
                w_sum += bw
        p_out = acc if w_sum > 0.01 else p_rest
        out[vi] = (p_out.x, p_out.y, p_out.z)
    return out


def add_inverse_skinned_shapekey(obj, posed_floats, w_idx, w_wgt, bone_names, deform_mats, activate=False, bake_to_basis=False):
    """Inverse-skin VaM live posed/morph/cloth-simulated vertices back into Rest Space."""
    me = obj.data
    v_count = len(me.vertices)
    if len(posed_floats) < v_count * 3:
        return

    num_bones = len(bone_names)
    d_list = [deform_mats.get(bn, Matrix.Identity(4)) for bn in bone_names]
    coords = [0.0] * (v_count * 3)
    total_shift = 0.0

    for vi in range(v_count):
        p_posed = Vector((
            -posed_floats[vi * 3],
            -posed_floats[vi * 3 + 2],
            posed_floats[vi * 3 + 1],
        ))
        base = vi * 4
        # Compute LBS matrix S = sum(w_k * D_k)
        s00 = s01 = s02 = s03 = 0.0
        s10 = s11 = s12 = s13 = 0.0
        s20 = s21 = s22 = s23 = 0.0
        w_sum = 0.0
        for slot in range(4):
            bi = w_idx[base + slot]
            bw = w_wgt[base + slot]
            if bi != 0xFFFF and bi < num_bones and bw > 0.0001:
                dm = d_list[bi]
                s00 += bw * dm[0][0]; s01 += bw * dm[0][1]; s02 += bw * dm[0][2]; s03 += bw * dm[0][3]
                s10 += bw * dm[1][0]; s11 += bw * dm[1][1]; s12 += bw * dm[1][2]; s13 += bw * dm[1][3]
                s20 += bw * dm[2][0]; s21 += bw * dm[2][1]; s22 += bw * dm[2][2]; s23 += bw * dm[2][3]
                w_sum += bw

        if w_sum > 0.01:
            skin_m = Matrix((
                (s00, s01, s02, s03),
                (s10, s11, s12, s13),
                (s20, s21, s22, s23),
                (0.0, 0.0, 0.0, 1.0),
            ))
            try:
                p_rest = skin_m.inverted() @ p_posed
            except Exception:
                p_rest = me.vertices[vi].co
        else:
            p_rest = p_posed

        total_shift += (p_rest - me.vertices[vi].co).length
        coords[vi * 3] = p_rest.x
        coords[vi * 3 + 1] = p_rest.y
        coords[vi * 3 + 2] = p_rest.z

    # Reject stale unposed T-pose snapshots (avg shift > 25cm means posed_verts was not live-deformed)
    avg_shift = total_shift / max(1, v_count)
    if avg_shift > 0.25:
        return

    if bake_to_basis:
        me.vertices.foreach_set("co", coords)
        me.update()
    else:
        if obj.data.shape_keys is None:
            obj.shape_key_add(name="Basis", from_mix=False)
        sk = obj.shape_key_add(name="VaM_LiveSim", from_mix=False)
        sk.data.foreach_set("co", coords)
        sk.value = 1.0 if activate else 0.0


# =============================================================================
# VaM Sim Hair Importer (3D Beveled Curves | Blender Hair Curves | Tube Mesh)
# =============================================================================

def import_sim_hair_entry(
    sh_meta,
    bundle_dir,
    mat_builder,
    arm_obj,
    import_mode,
    hair_mode,
    hair_width_scale,
    target_col,
    hair_density_scale=1.0,
):
    filepath = os.path.normpath(os.path.join(bundle_dir, sh_meta["file"]))
    if not os.path.isfile(filepath):
        return None

    hdata = read_v2bh(filepath)
    strand_count = hdata["strand_count"]
    segments = hdata["segments"]
    if strand_count == 0 or segments < 2:
        return None

    use_posed = (import_mode == "STATIC_SNAPSHOT") and (hdata["posed_pts"] is not None)
    pts_raw = hdata["posed_pts"] if use_posed else (hdata["rest_pts"] if hdata["rest_pts"] is not None else hdata["posed_pts"])
    if pts_raw is None:
        return None

    name = sh_meta.get("name", sh_meta["id"])
    tri_indices = hdata.get("tri_indices")
    raw_width = as_float(sh_meta.get("strandWidth"), 0.0010)
    max_spread = min(0.025, max(0.003, as_float(sh_meta.get("maxSpread"), 0.012) * 0.45))
    vam_density = max(4, as_int(sh_meta.get("density"), 16))
    interp_root = max(0.0, min(1.0, as_float(sh_meta.get("interpRoot"), 1.0)))
    interp_mid = max(0.0, min(1.0, as_float(sh_meta.get("interpMid"), 1.0)))
    interp_tip = max(0.0, min(1.0, as_float(sh_meta.get("interpTip"), 0.5)))

    # Build interpolated strands using VaM's barycentric scalp triangles + interpRoot/Mid/Tip clumping!
    if hair_mode == "HAIR_CURVES":
        max_budget = int(12000 * hair_density_scale)
        strands = _expand_vam_hair_strands(
            strand_count, segments, pts_raw, tri_indices, max_spread,
            vam_density=vam_density, density_scale=hair_density_scale,
            interp_root=interp_root, interp_mid=interp_mid, interp_tip=interp_tip,
            max_budget=max_budget,
        )
    elif hair_mode == "MESH_TUBE":
        max_budget = int(1200 * hair_density_scale)
        strands = _expand_vam_hair_strands(
            strand_count, segments, pts_raw, tri_indices, max_spread,
            vam_density=vam_density, density_scale=hair_density_scale * 0.30,
            interp_root=interp_root, interp_mid=interp_mid, interp_tip=interp_tip,
            max_budget=max_budget,
        )
    else:
        max_budget = int(3200 * hair_density_scale)
        strands = _expand_vam_hair_strands(
            strand_count, segments, pts_raw, tri_indices, max_spread,
            vam_density=vam_density, density_scale=hair_density_scale * 0.60,
            interp_root=interp_root, interp_mid=interp_mid, interp_tip=interp_tip,
            max_budget=max_budget,
        )

    # Scale strand thickness cleanly to match VaM's fine hair width and interpolated density
    total_strands = len(strands)
    if hair_mode == "HAIR_CURVES":
        if total_strands >= 6000:
            eff_width = max(0.00038, min(0.00080, raw_width * 3.5))
        elif total_strands >= 1500:
            eff_width = max(0.00046, min(0.00090, raw_width * 4.0))
        else:
            eff_width = max(0.00055, min(0.00100, raw_width * 4.5))
    else:
        if total_strands >= 1500:
            eff_width = max(0.00034, raw_width * 1.8)
        elif total_strands >= 500:
            eff_width = max(0.00044, raw_width * 2.0)
        else:
            eff_width = max(0.00058, raw_width * 2.2)
    base_width = eff_width * float(hair_width_scale)

    raw_profile = as_float_list(sh_meta.get("widthProfile"))
    width_profile = []
    for k in range(segments):
        t = float(k) / float(max(1, segments - 1))
        natural_taper = max(0.05, 1.0 - 0.90 * (t ** 1.5))
        p_val = raw_profile[k] if k < len(raw_profile) else 1.0
        width_profile.append(max(0.05, p_val * natural_taper))

    hair_mat = mat_builder.build_sim_hair_material(sh_meta)
    obj = None

    if hair_mode == "HAIR_CURVES" and hasattr(bpy.data, "hair_curves"):
        obj = _create_blender_hair_curves(name, segments, strands, base_width, width_profile, hair_mat, target_col)
    elif hair_mode == "MESH_TUBE":
        obj = _create_hair_ribbon_mesh(name, segments, strands, base_width, width_profile, hair_mat, target_col)
    else:
        obj = _create_3d_bevel_curves(name, segments, strands, base_width, width_profile, hair_mat, target_col)

    if obj is None:
        return None

    # Attach to head (or pelvis) bone in Armature so Sim Hair follows poses/animations!
    attach_bone = sh_meta.get("attachBoneId", "head")
    if arm_obj is not None and import_mode != "STATIC_SNAPSHOT":
        if obj.type == "MESH" and attach_bone in arm_obj.data.bones:
            vg = obj.vertex_groups.new(name=attach_bone)
            vg.add(list(range(len(obj.data.vertices))), 1.0, "REPLACE")
            obj.parent = arm_obj
            arm_mod = obj.modifiers.new(name="Armature", type="ARMATURE")
            arm_mod.object = arm_obj
        elif attach_bone in arm_obj.data.bones:
            bone_local = arm_obj.data.bones[attach_bone].matrix_local.copy()
            obj.parent = arm_obj
            obj.parent_type = "BONE"
            obj.parent_bone = attach_bone
            bone_len = arm_obj.data.bones[attach_bone].length
            tail_offset = Matrix.Translation((0.0, bone_len, 0.0))
            obj.matrix_parent_inverse = (bone_local @ tail_offset).inverted()
        else:
            obj.parent = arm_obj

    return obj


def _expand_vam_hair_strands(
    strand_count,
    segments,
    pts_raw,
    tri_indices,
    max_spread,
    vam_density=16,
    density_scale=1.0,
    interp_root=1.0,
    interp_mid=1.0,
    interp_tip=0.5,
    max_budget=12000,
):
    """Expand guide strands using VaM's Barycentric Scalp Triangle Interpolation + Root/Mid/Tip Clumping."""
    guides = []
    for s in range(strand_count):
        base_pt = s * segments
        g = [None] * segments
        for k in range(segments):
            idx = (base_pt + k) * 3
            g[k] = (-pts_raw[idx], -pts_raw[idx + 2], pts_raw[idx + 1])
        guides.append(g)

    out_strands = list(guides)
    if density_scale <= 0.05:
        return out_strands

    # Mode 1: VaM-exact Barycentric interpolation across valid scalp triangles (i0, i1, i2)
    valid_tris = []
    if tri_indices is not None and len(tri_indices) >= 3:
        num_t = len(tri_indices) // 3
        max_root_sq = 0.042 * 0.042
        # Check mid separation so sharp center partings aren't bridged, while keeping sweeping bangs & long locks!
        max_mid_dist = max(0.055, min(0.110, max_spread * 5.0))
        max_mid_sq = max_mid_dist * max_mid_dist
        mid_k = max(1, segments // 3)
        for t in range(num_t):
            a = tri_indices[t * 3]
            b = tri_indices[t * 3 + 1]
            c = tri_indices[t * 3 + 2]
            if a < strand_count and b < strand_count and c < strand_count:
                ra, rb, rc = guides[a][0], guides[b][0], guides[c][0]
                d_root = max(
                    (ra[0]-rb[0])**2 + (ra[1]-rb[1])**2 + (ra[2]-rb[2])**2,
                    (rb[0]-rc[0])**2 + (rb[1]-rc[1])**2 + (rb[2]-rc[2])**2,
                    (rc[0]-ra[0])**2 + (rc[1]-ra[1])**2 + (rc[2]-ra[2])**2,
                )
                if d_root > max_root_sq:
                    continue
                ma, mb, mc = guides[a][mid_k], guides[b][mid_k], guides[c][mid_k]
                d_mid = max(
                    (ma[0]-mb[0])**2 + (ma[1]-mb[1])**2 + (ma[2]-mb[2])**2,
                    (mb[0]-mc[0])**2 + (mb[1]-mc[1])**2 + (mb[2]-mc[2])**2,
                    (mc[0]-ma[0])**2 + (mc[1]-ma[1])**2 + (mc[2]-ma[2])**2,
                )
                if d_mid <= max_mid_sq:
                    valid_tris.append((a, b, c))

    if len(valid_tris) >= 4:
        # Precompute VaM per-segment clumping factor (interpRoot -> interpMid -> interpTip)
        interp_curve = [1.0] * segments
        for k in range(segments):
            t = float(k) / float(max(1, segments - 1))
            if t <= 0.5:
                u = t * 2.0
                interp_curve[k] = interp_root + (interp_mid - interp_root) * u
            else:
                u = (t - 0.5) * 2.0
                interp_curve[k] = interp_mid + (interp_tip - interp_mid) * u

        desired_total = int(len(valid_tris) * vam_density * density_scale)
        target_extra = max(len(valid_tris), min(int(max_budget), desired_total))
        per_tri = max(1, min(int(vam_density), int(round(target_extra / float(len(valid_tris))))))

        # Low-discrepancy quasi-random barycentric samples inside each triangle
        phi1 = 0.7548776662
        phi2 = 0.5698402909
        for ti, (a, b, c) in enumerate(valid_tris):
            ga, gb, gc = guides[a], guides[b], guides[c]
            for j in range(per_tri):
                idx_seed = ti * 37 + j + 1
                r1 = (idx_seed * phi1) % 1.0
                r2 = (idx_seed * phi2) % 1.0
                if r1 + r2 > 1.0:
                    r1 = 1.0 - r1
                    r2 = 1.0 - r2
                w0 = 1.0 - r1 - r2
                w1 = r1
                w2 = r2
                if w0 > 0.94 or w1 > 0.94 or w2 > 0.94:
                    continue
                # Dominant corner guide for smooth VaM-style tip clumping
                if w0 >= w1 and w0 >= w2:
                    g_dom = ga
                elif w1 >= w2:
                    g_dom = gb
                else:
                    g_dom = gc

                child = [None] * segments
                for k in range(segments):
                    pa, pb, pc = ga[k], gb[k], gc[k]
                    bx = w0 * pa[0] + w1 * pb[0] + w2 * pc[0]
                    by = w0 * pa[1] + w1 * pb[1] + w2 * pc[1]
                    bz = w0 * pa[2] + w1 * pb[2] + w2 * pc[2]
                    ic = interp_curve[k]
                    if ic < 0.999:
                        pd = g_dom[k]
                        om = 1.0 - ic
                        child[k] = (
                            pd[0] * om + bx * ic,
                            pd[1] * om + by * ic,
                            pd[2] * om + bz * ic,
                        )
                    else:
                        child[k] = (bx, by, bz)
                out_strands.append(child)
        return out_strands

    # Mode 2: Fallback multi-ring silky clump interpolation (for small hairpieces/braids without scalp triangles)
    clump_children = max(1, min(14, int(round((10 if strand_count < 80 else (6 if strand_count < 400 else 3)) * density_scale))))
    golden_angle = 2.39996323
    for s, guide in enumerate(guides):
        if segments < 2:
            continue
        t0 = Vector(guide[1]) - Vector(guide[0])
        if t0.length < 1e-6:
            t0 = Vector((0.0, 0.0, -1.0))
        else:
            t0.normalize()
        ref = Vector((1.0, 0.0, 0.0)) if abs(t0.x) < 0.85 else Vector((0.0, 1.0, 0.0))
        u_ax = t0.cross(ref).normalized()
        v_ax = t0.cross(u_ax).normalized()

        for c in range(clump_children):
            ang = (s * 1.618 + c + 1) * golden_angle
            r_frac = math.sqrt((c + 0.5) / float(clump_children))
            ox = math.cos(ang) * r_frac
            oy = math.sin(ang) * r_frac
            child = [None] * segments
            for k in range(segments):
                t = float(k) / float(max(1, segments - 1))
                spread = max_spread * (0.20 + 0.80 * math.sin(t * math.pi * 0.80))
                gx, gy, gz = guide[k]
                child[k] = (
                    gx + (u_ax.x * ox + v_ax.x * oy) * spread,
                    gy + (u_ax.y * ox + v_ax.y * oy) * spread,
                    gz + (u_ax.z * ox + v_ax.z * oy) * spread,
                )
            out_strands.append(child)
    return out_strands


def _create_3d_bevel_curves(name, segments, strands, base_width, width_profile, hair_mat, target_col):
    curve_data = bpy.data.curves.new(name=name, type="CURVE")
    curve_data.dimensions = "3D"
    curve_data.resolution_u = 3
    curve_data.bevel_depth = base_width * 0.5
    curve_data.bevel_resolution = 1
    curve_data.use_fill_caps = False
    curve_data.materials.append(hair_mat)

    radii = [max(0.05, float(width_profile[k])) for k in range(segments)]
    nurbs_order = min(4, segments)

    for pts in strands:
        spline = curve_data.splines.new("NURBS")
        spline.points.add(segments - 1)
        co_flat = [0.0] * (segments * 4)
        for k in range(segments):
            px, py, pz = pts[k]
            co_flat[k * 4] = px
            co_flat[k * 4 + 1] = py
            co_flat[k * 4 + 2] = pz
            co_flat[k * 4 + 3] = 1.0
        spline.points.foreach_set("co", co_flat)
        spline.points.foreach_set("radius", radii)
        spline.use_endpoint_u = True
        spline.order_u = nurbs_order

    obj = bpy.data.objects.new(name, curve_data)
    link_object_to_collection(obj, target_col)
    return obj


def _create_blender_hair_curves(name, segments, strands, base_width, width_profile, hair_mat, target_col):
    total_strands = len(strands)
    curves_data = bpy.data.hair_curves.new(name=name)
    curves_data.add_curves([segments] * total_strands)

    total_pts = total_strands * segments
    pos_flat = [0.0] * (total_pts * 3)
    radii = [0.0] * total_pts

    for s, pts in enumerate(strands):
        base_pt = s * segments
        for k in range(segments):
            p_i = base_pt + k
            idx = p_i * 3
            px, py, pz = pts[k]
            pos_flat[idx] = px
            pos_flat[idx + 1] = py
            pos_flat[idx + 2] = pz
            radii[p_i] = max(0.0001, base_width * 0.5 * float(width_profile[k]))

    curves_data.points.foreach_set("position", pos_flat)

    radius_attr = curves_data.attributes.get("radius")
    if radius_attr is None:
        radius_attr = curves_data.attributes.new(name="radius", type="FLOAT", domain="POINT")
    radius_attr.data.foreach_set("value", radii)

    curves_data.materials.append(hair_mat)
    obj = bpy.data.objects.new(name, curves_data)
    link_object_to_collection(obj, target_col)
    return obj


def _create_hair_ribbon_mesh(name, segments, strands, base_width, width_profile, hair_mat, target_col):
    """Build lightweight camera/head-oriented ribbon strips (2 verts per segment) with root-to-tip UV."""
    verts = []
    faces = []
    uvs = []
    half_w_base = base_width * 0.8

    for pts in strands:
        v_start = len(verts)
        prev_side = Vector((1.0, 0.0, 0.0))
        strand_pts = [Vector(p) for p in pts]

        for k in range(segments):
            p = strand_pts[k]
            if k == 0:
                tangent = strand_pts[1] - p
            elif k == segments - 1:
                tangent = p - strand_pts[k - 1]
            else:
                tangent = strand_pts[k + 1] - strand_pts[k - 1]

            if tangent.length < 1e-6:
                tangent = Vector((0.0, 0.0, -1.0))
            else:
                tangent.normalize()

            # Stable ribbon width axis perpendicular to tangent
            ref = Vector((0.0, 1.0, 0.0)) if abs(tangent.y) < 0.9 else Vector((1.0, 0.0, 0.0))
            side = tangent.cross(ref)
            if side.length < 1e-6:
                side = prev_side
            else:
                side.normalize()
                if side.dot(prev_side) < 0.0:
                    side = -side
            prev_side = side

            hw = half_w_base * max(0.08, float(width_profile[k]))
            p_l = p - side * hw
            p_r = p + side * hw
            verts.append((p_l.x, p_l.y, p_l.z))
            verts.append((p_r.x, p_r.y, p_r.z))

            v_coord = float(k) / float(max(1, segments - 1))
            uvs.append((0.0, v_coord))
            uvs.append((1.0, v_coord))

        for k in range(segments - 1):
            a = v_start + k * 2
            b = a + 1
            c = a + 3
            d = a + 2
            faces.append((a, b, c, d))

    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    if len(me.polygons) > 0:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))

    uv_layer = me.uv_layers.new(name="UVMap")
    loop_uvs = [0.0] * (len(me.loops) * 2)
    for li, loop in enumerate(me.loops):
        u, v = uvs[loop.vertex_index]
        loop_uvs[li * 2] = u
        loop_uvs[li * 2 + 1] = v
    uv_layer.data.foreach_set("uv", loop_uvs)

    me.materials.append(hair_mat)
    me.update(calc_edges=True)
    obj = bpy.data.objects.new(name, me)
    link_object_to_collection(obj, target_col)
    return obj


# =============================================================================
# Core Import Entry Point
# =============================================================================

def import_vam_bundle(
    manifest_path,
    import_mode="RIGGED_POSED",
    hair_mode="HAIR_CURVES",
    hair_width_scale=1.0,
    hair_density_scale=1.0,
    add_sim_shapekey=True,
    organize_collections=True,
    match_vam_color_management=True,
):
    manifest_path = os.path.abspath(manifest_path)
    if os.path.isdir(manifest_path):
        manifest_path = os.path.join(manifest_path, "manifest.json")
    if not os.path.isfile(manifest_path):
        raise FileNotFoundError(f"manifest.json not found: {manifest_path}")

    bundle_dir = os.path.dirname(manifest_path)
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    if manifest.get("format") != "VaM2Blender":
        raise ValueError("Selected JSON is not a valid VaM2Blender manifest.json.")

    if match_vam_color_management and bpy.context.scene is not None:
        vs = bpy.context.scene.view_settings
        for vt in ("Khronos PBR Neutral", "Standard"):
            try:
                vs.view_transform = vt
                vs.look = "None"
                break
            except Exception:
                continue

    char_name = manifest.get("characterName") or "VaM_Person"
    root_col = make_collection(f"VaM_{char_name}") if organize_collections else bpy.context.scene.collection

    if organize_collections:
        col_rig = make_collection("Rig", root_col)
        col_body = make_collection("Body", root_col)
        col_cloth = make_collection("Clothing", root_col)
        col_hair = make_collection("Hair", root_col)
    else:
        col_rig = col_body = col_cloth = col_hair = root_col

    # Ensure Object Mode before creating objects
    if bpy.context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass

    mat_builder = MaterialBuilder(bundle_dir, manifest)
    bones_meta = manifest.get("bones", [])

    # 1. Build Armature (or compute deform matrices for STATIC_SNAPSHOT fallback)
    arm_obj = None
    deform_mats = {}
    if bones_meta:
        if import_mode != "STATIC_SNAPSHOT":
            arm_obj, deform_mats, _ = build_armature(
                char_name,
                bones_meta,
                apply_current_pose=(import_mode == "RIGGED_POSED"),
                target_col=col_rig,
            )
        else:
            for b in bones_meta:
                try:
                    rm = unity_mat_to_blender(b["restMatrix"])
                    pm = unity_mat_to_blender(b["poseMatrix"])
                    deform_mats[b["id"]] = pm @ rm.inverted()
                except Exception:
                    deform_mats[b["id"]] = Matrix.Identity(4)

    # 2. Import Meshes (Body, Clothing, Hair Meshes)
    imported_meshes = 0
    imported_morphs = 0
    for m_meta in manifest.get("meshes", []):
        cat = m_meta.get("category", "clothing")
        if cat == "body":
            tcol = col_body
        elif cat == "hair_mesh":
            tcol = col_hair
        else:
            tcol = col_cloth

        obj = import_mesh_entry(
            m_meta,
            bundle_dir,
            mat_builder,
            arm_obj,
            bones_meta,
            deform_mats,
            import_mode,
            add_sim_shapekey,
            tcol,
        )
        if obj is not None:
            imported_meshes += 1
            obj["vam_category"] = cat
            if cat == "body":
                vam_roundtrip.capture_body_roundtrip_metadata(obj, m_meta, bundle_dir, manifest)
                imported_morphs = vam_morphs.import_body_morphs_v3(obj, bundle_dir, manifest)

    # 3. Import Sim Hair Strands
    imported_hairs = 0
    for sh_meta in manifest.get("simHairs", []):
        obj = import_sim_hair_entry(
            sh_meta,
            bundle_dir,
            mat_builder,
            arm_obj,
            import_mode,
            hair_mode,
            hair_width_scale,
            col_hair,
            hair_density_scale=hair_density_scale,
        )
        if obj is not None:
            imported_hairs += 1

    # 4. Auto-populate v3.0 Morph & Texture Studio sidebar panels
    try:
        vam_morphs.populate_scene_morph_list(bpy.context)
        vam_textures.populate_scene_texture_slots(bpy.context)
    except Exception:
        pass

    return {
        "character": char_name,
        "bones": len(bones_meta),
        "meshes": imported_meshes,
        "morphs": imported_morphs,
        "sim_hairs": imported_hairs,
        "materials": len(mat_builder.built_materials),
        "textures": len(mat_builder.loaded_images),
    }


# =============================================================================
# Blender Operators & UI Panel
# =============================================================================

class IMPORT_OT_vam2blender(bpy.types.Operator, ImportHelper):
    """Import a VaM Person Bundle (manifest.json) exported by VaM2BlenderExporter"""
    bl_idname = "import_scene.vam2blender"
    bl_label = "Import VaM Person Bundle"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".json"
    filter_glob: StringProperty(
        default="manifest.json;*.json",
        options={"HIDDEN"},
    )

    import_mode: EnumProperty(
        name="导入模式 (Rig / Pose)",
        items=[
            ("RIGGED_POSED", "完整骨架 + 还原VaM姿势 (推荐)", "以绑定姿态建骨架并绑定权重，同时在姿态模式还原 VaM 中的当前姿势"),
            ("RIGGED_REST", "完整骨架 + 初始绑定姿态 (Rest Pose)", "保留标准绑定姿势，方便做动画或权重编辑"),
            ("STATIC_SNAPSHOT", "静态当前姿势快照", "直接导入 VaM 实时蒙皮/物理模拟后的当前姿势网格（不含骨架）"),
        ],
        default="RIGGED_POSED",
    )

    hair_mode: EnumProperty(
        name="动态头发类型 (Sim Hair)",
        items=[
            ("HAIR_CURVES", "Blender 原生 Hair Curves (推荐, 超高密细腻发丝)", "生成 Blender 5.1 原生毛发曲线，支持数万根细腻发丝与 Cycles/EEVEE 丝滑渲染"),
            ("CURVE_3D", "3D 曲线发丝 (传统 Curve)", "生成带发梢渐变粗细的 3D 曲线对象，自动绑定头部骨骼"),
            ("MESH_TUBE", "发片多边形网格 (Mesh Ribbon)", "生成轻量发片网格并附带 UV，方便导出 FBX/GLB"),
        ],
        default="HAIR_CURVES",
    )

    hair_width_scale: FloatProperty(
        name="发丝粗细倍率",
        description="调整导入动态头发发丝的整体粗细",
        default=1.0,
        min=0.1,
        max=5.0,
    )

    hair_density_scale: FloatProperty(
        name="发丝密度倍率",
        description="基于 VaM 头皮三角形重心插值的发丝密度倍率（1.0=标准浓密，0.5=轻量，2.0=超浓密）",
        default=1.0,
        min=0.0,
        max=3.0,
    )

    add_sim_shapekey: BoolProperty(
        name="布料模拟保留为形态键 (VaM_LiveSim)",
        description="在骨架模式下，将 VaM 的实时布料/软体形变逆蒙皮保存为可开关的 Shape Key",
        default=True,
    )

    organize_collections: BoolProperty(
        name="自动按分类整理集合 (Outliner)",
        description="自动创建 Rig / Body / Clothing / Hair 子集合",
        default=True,
    )

    match_vam_color_management: BoolProperty(
        name="还原 VaM 色彩管理 (Khronos PBR Neutral)",
        description="避免 Blender 默认 AgX 将红唇与肤色发灰偏橙，精确还原 VaM 原始妆容色彩",
        default=True,
    )

    def execute(self, context):
        try:
            stats = import_vam_bundle(
                self.filepath,
                import_mode=self.import_mode,
                hair_mode=self.hair_mode,
                hair_width_scale=self.hair_width_scale,
                hair_density_scale=self.hair_density_scale,
                add_sim_shapekey=self.add_sim_shapekey,
                organize_collections=self.organize_collections,
                match_vam_color_management=self.match_vam_color_management,
            )
            self.report(
                {"INFO"},
                f"VaM 导入成功 [{stats['character']}]: "
                f"{stats['bones']} 骨骼, {stats['meshes']} 网格, {stats.get('morphs', 0)} 形态键, "
                f"{stats['sim_hairs']} 动态头发, {stats['materials']} 材质",
            )
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"VaM 导入失败: {exc}")
            import traceback
            traceback.print_exc()
            return {"CANCELLED"}


class VAM_OT_toggle_rest_pose(bpy.types.Operator):
    """在绑定 T-Pose（方便对称雕刻人脸/身材）与 VaM 导出姿势之间一键切换"""
    bl_idname = "vam2blender.toggle_rest_pose"
    bl_label = "切换 T-Pose 方便雕刻 / 还原姿势"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            mode = vam_roundtrip.toggle_armature_rest_pose(context)
            msg = "已切换为 T-Pose 绑定姿态（可开启 X 对称直接雕刻人脸/身体！）" if mode == "REST" else "已还原为 VaM 导出姿势"
            self.report({"INFO"}, msg)
            return {"FINISHED"}
        except Exception as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}


class VAM_OT_reset_body_sculpt(bpy.types.Operator):
    """清空 Blender 中的雕刻修改，还原回从 VaM 导入时的初始形态"""
    bl_idname = "vam2blender.reset_body_sculpt"
    bl_label = "还原回 VaM 初始形态"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            bname = vam_roundtrip.reset_body_sculpt(context)
            self.report({"INFO"}, f"已将 {bname} 还原回从 VaM 导入时的初始形态")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}


class EXPORT_OT_vam2blender_return(bpy.types.Operator):
    """将在 Blender 中修改的人脸/身体雕刻、纹理绘制/替换贴图与材质颜色一键导回 VaM"""
    bl_idname = "vam2blender.export_to_vam"
    bl_label = "一键导回 VaM (形态 + 贴图)"
    bl_options = {"REGISTER"}

    edit_name: StringProperty(
        name="修改名称 (Morph / 贴图名)",
        description="导出到 VaM 的自定义 Morph 滑条名与贴图目录名（建议使用英文/数字）",
        default="",
    )
    vam_root_dir: StringProperty(
        name="VaM 根目录 (留空自动识别)",
        description="包含 VaM.exe 的目录；从 VaM 默认导出目录导入时会自动识别，无需手动填写",
        default="",
        subtype="DIR_PATH",
    )
    export_sculpt: BoolProperty(
        name="导出人脸/身体雕刻形态 (.vmi + .vmb)",
        description="将 Blender 雕刻或形态键修改直接生成 VaM 原生自定义 Morph（保留完整绑定与保存持久性）",
        default=True,
    )
    split_face_body: BoolProperty(
        name="拆分人脸与身体为两个独立滑条",
        description="勾选后若同时改了脸和身体，会分别生成 _Head 与 _Body 两个 Morph 滑条便于在 VaM 中单独调节",
        default=False,
    )
    export_textures: BoolProperty(
        name="自动导出已修改/重绘的贴图 (PNG)",
        description="自动检测 Blender 纹理绘制、替换或修改的皮肤/妆容/眼球/服装贴图并写入 VaM 贴图目录",
        default=True,
    )
    force_export_all_textures: BoolProperty(
        name="强制导出全部皮肤贴图",
        description="即使像素未改动也导出全部 4 组皮肤贴图（一般无需勾选）",
        default=False,
    )
    export_colors: BoolProperty(
        name="导出修改后的材质颜色",
        description="同步在 Blender 中调色修改的皮肤/口红/服装染色参数",
        default=True,
    )
    morph_threshold_mm: FloatProperty(
        name="雕刻灵敏度阈值 (毫米)",
        description="忽略小于该距离的浮点微抖动（默认 0.05 毫米）",
        default=0.05,
        min=0.001,
        max=2.0,
    )

    def invoke(self, context, event):
        body = vam_roundtrip.find_vam_body_object(context)
        if body is not None:
            if not self.edit_name:
                cname = body.get("vam_character_name") or "Person"
                self.edit_name = f"{cname}_Edit"
            if not self.vam_root_dir and body.get("vam_root_dir"):
                self.vam_root_dir = body.get("vam_root_dir")
        return context.window_manager.invoke_props_dialog(self, width=440)

    def execute(self, context):
        try:
            res = vam_roundtrip.export_edits_to_vam(
                context=context,
                edit_name=self.edit_name,
                vam_root_override=self.vam_root_dir,
                export_sculpt=self.export_sculpt,
                split_face_body=self.split_face_body,
                export_textures=self.export_textures,
                force_export_all_textures=self.force_export_all_textures,
                export_colors=self.export_colors,
                morph_threshold_mm=self.morph_threshold_mm,
            )
            self.report(
                {"INFO"},
                f"已导回 VaM [{res['edit_id']}] ({res['elapsed']:.2f}s): "
                f"{res.get('native_slider_updates', 0)} 个原生滑条更新, {res['morph_count']} 个雕刻 Morph ({res['sculpt_verts']} 顶点), "
                f"{res['saved_pngs']} 张贴图, {res['color_count']} 项调色 — 请在 VaM 插件点「IMPORT EDITS FROM BLENDER」一键应用！",
            )
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"导回 VaM 失败: {exc}")
            import traceback
            traceback.print_exc()
            return {"CANCELLED"}


class VIEW3D_PT_vam2blender(bpy.types.Panel):
    bl_label = "VaM2Blender & UE5 工具 (v3.0)"
    bl_idname = "VIEW3D_PT_vam2blender"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "VaM Import"

    def draw(self, context):
        layout = self.layout
        box_in = layout.box()
        box_in.label(text="1. 从 VaM 导入人物 (v2/v3)", icon="IMPORT")
        box_in.operator(IMPORT_OT_vam2blender.bl_idname, text="选择 manifest.json 导入人物", icon="FILE_FOLDER")

        body = vam_roundtrip.find_vam_body_object(context)
        box_edit = layout.box()
        box_edit.label(text="2. 姿态与雕刻辅助", icon="SCULPTMODE_HLT")
        col_e = box_edit.column(align=True)
        col_e.enabled = body is not None
        col_e.operator(VAM_OT_toggle_rest_pose.bl_idname, icon="ARMATURE_DATA")
        col_e.operator(VAM_OT_reset_body_sculpt.bl_idname, icon="LOOP_BACK")

        box_out = layout.box()
        box_out.label(text="3. 导回 VaM (滑条 + 雕刻 + 贴图)", icon="EXPORT")
        col_o = box_out.column(align=True)
        col_o.enabled = body is not None
        col_o.operator(EXPORT_OT_vam2blender_return.bl_idname, text="一键导回 VaM (原生滑条 & 贴图)", icon="CHECKMARK")

        box_ue = layout.box()
        box_ue.label(text="4. 导出到 Unreal Engine 5", icon="OUTLINER_OB_ARMATURE")
        col_u = box_ue.column(align=True)
        col_u.enabled = body is not None
        col_u.operator(vam_ue_export.EXPORT_OT_vam_to_ue5.bl_idname, text="一键导出到 UE5 (模块化 + ARKit 52)", icon="EXPORT")
        if body is not None:
            cname = body.get("vam_character_name", body.name)
            box_ue.label(text=f"当前角色: {cname} ({body.get('vam_gender', 'female')})")
        else:
            box_ue.label(text="提示: 请先导入 VaM 人物再编辑/导出")


def menu_func_import(self, context):
    self.layout.operator(IMPORT_OT_vam2blender.bl_idname, text="VaM Person Bundle (manifest.json)")


CLASSES = (
    IMPORT_OT_vam2blender,
    VAM_OT_toggle_rest_pose,
    VAM_OT_reset_body_sculpt,
    EXPORT_OT_vam2blender_return,
    VIEW3D_PT_vam2blender,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    vam_morphs.register()
    vam_textures.register()
    vam_ue_export.register()
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    vam_ue_export.unregister()
    vam_textures.unregister()
    vam_morphs.unregister()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
