"""
VaM2Blender & UE v3.0 — Direct Modular Unreal Engine 5 Exporter (Blender -> UE5)
================================================================================
Exports a VaM character edited in Blender (including modified Shape Keys, freehand
sculpts, auto-refitted clothing, edited/baked textures, floor-grounded root + Genesis 2
skeleton, ARKit 52 facial mocap Morph Targets, Game-Ready Hair Cards, and optional
Alembic Groom .abc) into the exact same unified modular UE5 package format consumed by
the VaM2UE pure-Python Unreal Engine Editor Plugin.

Non-destructive: operates on temporary copies and leaves the user's Blender scene clean.
"""

import json
import math
import os
import time

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, StringProperty
from mathutils import Vector

from . import vam_core_math as vcm
from . import vam_morphs
from . import vam_roundtrip
from . import vam_textures


# =============================================================================
# 1. Helper: Convert Blender Hair Curves / 3D Curves -> Game-Ready Hair Cards
# =============================================================================

def _convert_hair_object_to_ribbon_mesh(hair_obj, head_bone_name="head"):
    """Create a temporary skinned ribbon-card Mesh object from a Hair Curves or 3D Curve object."""
    strands = []
    radii_list = []

    if hair_obj.type == "CURVES":
        cd = hair_obj.data
        n_curves = len(cd.curves)
        if n_curves == 0:
            return None
        # Cap card count cleanly for game-ready performance (~2,500–4,000 cards max)
        step = max(1, n_curves // 2400)
        pts_attr = cd.attributes.get("position")
        rad_attr = cd.attributes.get("radius")
        if pts_attr is None:
            return None
        total_pts = len(cd.points)
        pos_flat = np.empty(total_pts * 3, dtype=np.float32)
        pts_attr.data.foreach_get("vector", pos_flat)
        pos_arr = pos_flat.reshape((total_pts, 3))
        if rad_attr is not None:
            rad_arr = np.empty(total_pts, dtype=np.float32)
            rad_attr.data.foreach_get("value", rad_arr)
        else:
            rad_arr = np.full(total_pts, 0.0025, dtype=np.float32)

        wm = hair_obj.matrix_world
        for ci in range(0, n_curves, step):
            c = cd.curves[ci]
            p0 = c.first_point_index
            cnt = c.points_length
            if cnt < 2:
                continue
            pts = [wm @ Vector(pos_arr[p0 + k]) for k in range(cnt)]
            rads = [max(0.0012, float(rad_arr[p0 + k]) * 2.2) for k in range(cnt)]
            strands.append(pts)
            radii_list.append(rads)
    elif hair_obj.type == "CURVE":
        wm = hair_obj.matrix_world
        splines = hair_obj.data.splines
        step = max(1, len(splines) // 2400)
        for si in range(0, len(splines), step):
            sp = splines[si]
            src = sp.points if len(sp.points) >= 2 else sp.bezier_points
            if len(src) < 2:
                continue
            pts = [wm @ Vector(p.co[:3]) for p in src]
            rads = [max(0.0015, getattr(p, "radius", 1.0) * 0.003) for p in src]
            strands.append(pts)
            radii_list.append(rads)
    else:
        return None

    if not strands:
        return None

    verts = []
    faces = []
    uvs = []
    for pts, rads in zip(strands, radii_list):
        v_start = len(verts)
        segs = len(pts)
        prev_side = Vector((1.0, 0.0, 0.0))
        for k in range(segs):
            p = pts[k]
            if k == 0:
                tang = pts[1] - p
            elif k == segs - 1:
                tang = p - pts[k - 1]
            else:
                tang = pts[k + 1] - pts[k - 1]
            if tang.length < 1e-6:
                tang = Vector((0.0, 0.0, -1.0))
            else:
                tang.normalize()
            ref = Vector((0.0, 1.0, 0.0)) if abs(tang.y) < 0.9 else Vector((1.0, 0.0, 0.0))
            side = tang.cross(ref)
            if side.length < 1e-6:
                side = prev_side
            else:
                side.normalize()
                if side.dot(prev_side) < 0.0:
                    side = -side
            prev_side = side
            hw = max(0.0012, rads[k])
            p_l = p - side * hw
            p_r = p + side * hw
            verts.append((p_l.x, p_l.y, p_l.z))
            verts.append((p_r.x, p_r.y, p_r.z))
            v_c = float(k) / float(max(1, segs - 1))
            uvs.append((0.0, v_c))
            uvs.append((1.0, v_c))
        for k in range(segs - 1):
            a = v_start + k * 2
            faces.append((a, a + 1, a + 3, a + 2))

    me = bpy.data.meshes.new(hair_obj.name + "_UECards")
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

    for mat in hair_obj.data.materials:
        if mat is not None:
            me.materials.append(mat)
    me.update(calc_edges=True)

    obj = bpy.data.objects.new(hair_obj.name + "_UECards", me)
    vg = obj.vertex_groups.new(name=head_bone_name)
    vg.add(list(range(len(verts))), 1.0, "REPLACE")
    return obj


def _classify_ue_archetype(mat, role):
    raw_name = (mat.get("vam_mat_name") or mat.name).split(".")[0].strip().lower()
    if any(k in raw_name for k in ("eyemoisture", "cornea", "eyereflection", "tear")):
        return "eye_cornea", False
    if "eyelash" in raw_name or "lash" in raw_name:
        return "eyelash", True
    if "pupil" in raw_name:
        return "pupil", False
    if "iris" in raw_name:
        return "iris", False
    if role == "body" and "lip" in raw_name:
        return "lips", False
    if role == "body" and not any(k in raw_name for k in ("sclera", "teeth", "mouth", "gum", "nail", "tongue")):
        return "skin", False
    if role == "hair_card" or "hair" in raw_name or "scalp" in raw_name:
        return "hair_card", True
    if any(k in raw_name for k in ("jinshu", "metal", "gold", "silver", "chrome", "shipin", "erzhui", "fenghuang", "etou", "xianglian")):
        return "metal", True
    # Check material transparency
    alpha_mode = getattr(mat, "surface_render_method", "DITHERED")
    if alpha_mode == "BLENDED":
        return "cloth_translucent", True
    return "cloth_opaque", True


def _extract_ue_material_entry(mat, slot_name, role, tex_dir, exported_tex_by_key, ue_textures_list, auto_bake_adjust=True):
    """Inspect a Blender material, export all referenced PNGs (auto-baking Texture Studio adjustments
    and recovering perceptual midtones from gamma-crushed VaM linear-blitted maps),
    and return a v3.1 LookDev ue_manifest.json material dict."""
    archetype, two_sided = _classify_ue_archetype(mat, role)
    info = vam_roundtrip._find_connected_images_in_material(mat)

    def save_tex(img, tex_role, is_normal=False, is_linear=False):
        if img is None:
            return ""
        # Check if material has live unbaked Texture Studio adjustments on this role
        adj = vam_textures.get_material_adjust_params(mat, role=tex_role) if auto_bake_adjust else None
        cache_key = (img.as_pointer(), tex_role, archetype, json.dumps(adj, sort_keys=True) if adj else "")
        if cache_key in exported_tex_by_key:
            return exported_tex_by_key[cache_key]

        tex_idx = len(ue_textures_list)
        tex_id = f"tex_{tex_idx:03d}"
        fname = f"{tex_id}_{vam_roundtrip.sanitize_ascii_id(slot_name)}_{tex_role}.png"
        abs_p = os.path.join(tex_dir, fname)
        rel_p = f"textures/{fname}"

        if tex_role == "alpha" and img.size[0] > 0 and img.size[1] > 0:
            # Normalize any RGBA or RGB/Green-channel VaM alpha image into a crisp grayscale mask
            # AND recover gamma-crushed eyelash/lace alpha masks so UE5 AlphaTex.R stays full & lush!
            w, h = img.size[0], img.size[1]
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            arr = px.reshape((h, w, 4))
            a_ch = arr[:, :, 3]
            if float(a_ch.min()) < 0.98 and float(a_ch.max()) > 0.02:
                mask = a_ch
            else:
                luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
                mask = np.maximum(luma, arr[:, :, 1])
            nz = mask[mask > 0.004]
            nz_mean = float(np.mean(nz)) if len(nz) > 32 else float(np.mean(mask))
            if archetype == "eyelash" or nz_mean < 0.28:
                mask = np.power(np.clip(mask, 0.0, 1.0), 0.45)
            out_rgba = np.ones((h, w, 4), dtype=np.float32)
            out_rgba[:, :, 0] = mask
            out_rgba[:, :, 1] = mask
            out_rgba[:, :, 2] = mask
            tmp_img = bpy.data.images.new(name="__vam_ue_tmp_alpha", width=w, height=h, alpha=True)
            try:
                tmp_img.pixels.foreach_set(out_rgba.ravel())
                vam_roundtrip._save_blender_image_png(tmp_img, abs_p)
            finally:
                bpy.data.images.remove(tmp_img)
        elif tex_role in ("gloss", "specular") and img.size[0] > 0 and img.size[1] > 0:
            # Recover perceptual range from gamma-crushed VaM linear-blitted Gloss / Specular maps!
            w, h = img.size[0], img.size[1]
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            arr = px.reshape((h, w, 4))
            luma = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
            nz = luma[luma > 0.004]
            nz_mean = float(np.mean(nz)) if len(nz) > 32 else float(np.mean(luma))
            thresh = 0.34 if tex_role == "gloss" else 0.22
            if nz_mean < thresh:
                out_rgba = arr.copy()
                out_rgba[:, :, :3] = np.power(np.clip(arr[:, :, :3], 0.0, 1.0), 0.46)
                out_rgba[:, :, 3] = 1.0
                tmp_img = bpy.data.images.new(name="__vam_ue_tmp_lin", width=w, height=h, alpha=True)
                try:
                    tmp_img.pixels.foreach_set(out_rgba.ravel())
                    vam_roundtrip._save_blender_image_png(tmp_img, abs_p)
                finally:
                    bpy.data.images.remove(tmp_img)
            else:
                vam_roundtrip._save_blender_image_png(img, abs_p)
        elif adj is not None and img.size[0] > 0 and img.size[1] > 0:
            w, h = img.size[0], img.size[1]
            px = np.empty(w * h * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            baked = vcm.apply_color_adjust_rgba(
                px.reshape((h, w, 4)),
                hue=adj["hue"],
                saturation=adj["saturation"],
                value=adj["value"],
                brightness=adj["brightness"],
                contrast=adj["contrast"],
                tint_rgba=adj["tint_rgba"],
                tint_factor=adj["tint_factor"],
            )
            tmp_img = bpy.data.images.new(name="__vam_ue_tmp_bake", width=w, height=h, alpha=True)
            try:
                tmp_img.pixels.foreach_set(baked.ravel())
                vam_roundtrip._save_blender_image_png(tmp_img, abs_p)
            finally:
                bpy.data.images.remove(tmp_img)
        else:
            vam_roundtrip._save_blender_image_png(img, abs_p)

        ue_textures_list.append({
            "id": tex_id,
            "file": rel_p,
            "srgb": not (is_normal or is_linear),
            "isNormal": bool(is_normal),
        })
        exported_tex_by_key[cache_key] = tex_id
        return tex_id

    imgs = info["images"]
    tex_refs = {
        "diffuse": save_tex(imgs.get("diffuse"), "diffuse", False, False),
        "decal": save_tex(imgs.get("decal"), "decal", False, False),
        "normal": save_tex(imgs.get("normal"), "normal", True, True),
        "specular": save_tex(imgs.get("specular"), "specular", False, True),
        "gloss": save_tex(imgs.get("gloss"), "gloss", False, True),
        "alpha": save_tex(imgs.get("alpha"), "alpha", False, True),
    }

    tint = info.get("base_color_srgb") or [1.0, 1.0, 1.0, 1.0]
    root_col = [0.025, 0.020, 0.032, 1.0]
    tip_col = [0.055, 0.045, 0.070, 1.0]
    spec_col = [0.42, 0.44, 0.56, 1.0]
    roughness = 0.44
    roughness_min = 0.12
    roughness_max = 0.85
    metallic = 0.0
    specular = 0.42
    opacity = 1.0
    normal_strength = 0.75
    coat_weight = 0.0
    coat_roughness = 0.15
    fresnel_strength = 0.08
    sss_weight = 0.72
    emissive_boost = 0.0

    if mat.node_tree:
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            if not bsdf.inputs["Roughness"].is_linked:
                roughness = float(bsdf.inputs["Roughness"].default_value)
            if not bsdf.inputs["Metallic"].is_linked:
                metallic = float(bsdf.inputs["Metallic"].default_value)
            if "Alpha" in bsdf.inputs and not bsdf.inputs["Alpha"].is_linked:
                opacity = float(bsdf.inputs["Alpha"].default_value)
            if role == "hair_card" and not bsdf.inputs["Base Color"].is_linked:
                c = bsdf.inputs["Base Color"].default_value
                rc = [vam_roundtrip.linear_to_srgb(c[0]), vam_roundtrip.linear_to_srgb(c[1]), vam_roundtrip.linear_to_srgb(c[2])]
                if max(rc) < 0.05:
                    root_col = [0.022, 0.018, 0.030, 1.0]
                    tip_col = [0.050, 0.042, 0.068, 1.0]
                else:
                    root_col = [rc[0], rc[1], rc[2], 1.0]
                    tip_col = [min(1.0, rc[0] * 1.4), min(1.0, rc[1] * 1.4), min(1.0, rc[2] * 1.4), 1.0]
        for n in mat.node_tree.nodes:
            if n.type == "VALTORGB" and len(n.color_ramp.elements) >= 2:
                e0 = n.color_ramp.elements[0].color
                e1 = n.color_ramp.elements[-1].color
                root_col = [vam_roundtrip.linear_to_srgb(e0[0]), vam_roundtrip.linear_to_srgb(e0[1]), vam_roundtrip.linear_to_srgb(e0[2]), 1.0]
                tip_col = [vam_roundtrip.linear_to_srgb(e1[0]), vam_roundtrip.linear_to_srgb(e1[1]), vam_roundtrip.linear_to_srgb(e1[2]), 1.0]
                break

    # Calibrate v3.1 VaM LookDev scalars per archetype
    if archetype == "skin":
        roughness = 0.42
        roughness_min = 0.30
        roughness_max = 0.58
        specular = 0.46
        normal_strength = 0.55
        fresnel_strength = 0.12
        sss_weight = 0.72
    elif archetype == "lips":
        roughness = 0.24
        roughness_min = 0.16
        roughness_max = 0.36
        specular = 0.55
        normal_strength = 0.58
        coat_weight = 0.52
        coat_roughness = 0.08
        fresnel_strength = 0.10
    elif archetype == "eye_cornea":
        opacity = 0.025
        roughness = 0.015
        specular = 1.0
        fresnel_strength = 0.30
    elif archetype == "iris":
        roughness = 0.24
        roughness_min = 0.16
        roughness_max = 0.36
        specular = 0.48
        emissive_boost = 0.08
    elif archetype == "pupil":
        tint = [0.012, 0.012, 0.014, 1.0]
        roughness = 0.20
        specular = 0.25
        emissive_boost = 0.0
    elif archetype == "eyelash":
        tint = [0.015, 0.012, 0.016, 1.0]
        roughness = 0.42
        specular = 0.28
    elif archetype == "hair_card":
        roughness = 0.36
        specular = 0.42
        fresnel_strength = 0.22
    elif archetype == "metal" or metallic >= 0.5:
        archetype = "metal"
        metallic = max(metallic, 0.74)
        roughness = min(roughness, 0.22)
        roughness_min = 0.10
        roughness_max = 0.36
        specular = 0.75
        normal_strength = 0.85
        fresnel_strength = 0.06
    elif archetype == "cloth_opaque":
        if opacity < 0.85:
            archetype = "cloth_translucent"
        elif tex_refs["alpha"]:
            archetype = "cloth_masked"
        roughness = min(max(roughness, 0.32), 0.62)
        roughness_min = 0.22
        roughness_max = 0.68
        specular = 0.42
        normal_strength = 0.85
        fresnel_strength = 0.16

    return {
        "archetype": archetype,
        "twoSided": two_sided,
        "textures": tex_refs,
        "colors": {
            "tint": [round(float(x), 4) for x in tint[:4]],
            "rootColor": [round(float(x), 4) for x in root_col[:4]],
            "tipColor": [round(float(x), 4) for x in tip_col[:4]],
            "specColor": [round(float(x), 4) for x in spec_col[:4]],
        },
        "scalars": {
            "roughness": round(float(roughness), 4),
            "roughnessMin": round(float(roughness_min), 4),
            "roughnessMax": round(float(roughness_max), 4),
            "metallic": round(float(metallic), 4),
            "specular": round(float(specular), 4),
            "normalStrength": round(float(normal_strength), 4),
            "opacity": round(float(opacity), 4),
            "alphaAdjust": 0.0,
            "coatWeight": round(float(coat_weight), 4),
            "coatRoughness": round(float(coat_roughness), 4),
            "fresnelStrength": round(float(fresnel_strength), 4),
            "sssWeight": round(float(sss_weight), 4),
            "emissiveBoost": round(float(emissive_boost), 4),
        },
    }


# =============================================================================
# 2. Helper: Build Temporary Floor-Grounded Armature with `root` Bone
# =============================================================================

def _build_temp_ue_armature(src_arm, floor_z, target_col):
    """Clone src_arm in clean REST pose with floor-level `root` bone prepended above `hip`
    and all bones shifted by -floor_z so feet rest cleanly on Z = 0."""
    arm_data = src_arm.data.copy()
    arm_data.name = src_arm.data.name + "_UE_Tmp"
    arm_data.pose_position = "REST"
    tmp_arm = bpy.data.objects.new(src_arm.name + "_UE_Tmp", arm_data)
    target_col.objects.link(tmp_arm)

    bpy.ops.object.select_all(action="DESELECT")
    tmp_arm.select_set(True)
    bpy.context.view_layer.objects.active = tmp_arm
    bpy.ops.object.mode_set(mode="EDIT")

    ebones = arm_data.edit_bones
    shift = Vector((0.0, 0.0, -floor_z))
    for eb in ebones:
        eb.head = eb.head + shift
        eb.tail = eb.tail + shift

    if "root" not in ebones:
        root_eb = ebones.new("root")
        root_eb.head = Vector((0.0, 0.0, 0.0))
        root_eb.tail = Vector((0.0, 0.0, 0.15))
        for eb in ebones:
            if eb != root_eb and eb.parent is None:
                eb.parent = root_eb
                eb.use_connect = False

    bpy.ops.object.mode_set(mode="OBJECT")
    return tmp_arm


def _prepare_temp_baked_body(src_body, tmp_arm, floor_z, morph_mode, bake_eye_look_morphs, target_col):
    """Build a non-destructive temporary Body copy with:
    - Baked-Identity Basis (active face/body Shape Keys + sculpts baked in; expressions/ARKit zeroed!)
    - Floor shift (-floor_z)
    - Clean 0.0-default Morph Targets (ARKit 52 + optional eyeLook* + optional relative morphs)
    Returns (tmp_body, baked_rest_orig_space_coords, arkit_names_list, all_target_names).
    """
    me = src_body.data.copy()
    me.name = src_body.data.name + "_UE_Tmp"
    tmp_body = bpy.data.objects.new("Body", me)
    target_col.objects.link(tmp_body)

    v_count = len(me.vertices)
    catalog = vam_morphs.get_morph_catalog(src_body)
    by_key = {c["key_name"]: c for c in catalog}

    def is_expr_or_arkit(kname):
        if kname in vcm.ARKIT_52_NAMES:
            return True
        meta = by_key.get(kname)
        if meta and (meta.get("is_arkit") or meta.get("category") in ("arkit", "expression")):
            return True
        return False

    # Compute Baked-Identity Base (evaluate non-expression Shape Keys + Basis edits, ZEROING expressions!)
    if me.shape_keys and len(me.shape_keys.key_blocks) > 0:
        basis_kb = me.shape_keys.reference_key or me.shape_keys.key_blocks[0]
        base_co = np.empty(v_count * 3, dtype=np.float32)
        basis_kb.data.foreach_get("co", base_co)
        baked_co = base_co.copy()
        orig_deltas = {}
        tmp_buf = np.empty(v_count * 3, dtype=np.float32)
        for kb in me.shape_keys.key_blocks:
            if kb == basis_kb:
                continue
            kb.data.foreach_get("co", tmp_buf)
            delta = (tmp_buf - base_co).reshape((v_count, 3))
            orig_deltas[kb.name] = (delta, float(kb.value))
            if not kb.mute and abs(kb.value) > 1e-6 and not is_expr_or_arkit(kb.name) and kb.name != "VaM_LiveSim":
                baked_co += (tmp_buf - base_co) * float(kb.value)
        baked_co = baked_co.reshape((v_count, 3))
    else:
        coords = np.empty(v_count * 3, dtype=np.float32)
        me.vertices.foreach_get("co", coords)
        baked_co = coords.reshape((v_count, 3))
        orig_deltas = {}

    baked_shifted = baked_co.copy()
    baked_shifted[:, 2] -= floor_z

    # Clear all old shape keys cleanly and rebuild around Baked-Identity Basis
    if me.shape_keys is not None:
        tmp_body.shape_key_clear()
    me.vertices.foreach_set("co", baked_shifted.ravel())

    # Assemble Morph Targets to export
    targets_to_add = {}  # name -> Nx3 delta
    arkit_present = set()

    if morph_mode != "NONE":
        # 1) Direct ARKit keys already on Body
        for kname, (delta, _) in orig_deltas.items():
            if kname in vcm.ARKIT_52_NAMES and float(np.max(np.abs(delta))) > 1e-6:
                targets_to_add[kname] = delta
                arkit_present.add(kname)

        # 2) Synthesize missing ARKit targets from VaM expression keys if present
        raw_expr_map = {k: d for k, (d, _) in orig_deltas.items()}
        if raw_expr_map:
            synth = vcm.build_arkit52_targets_from_morphs(baked_shifted, raw_expr_map, coord_space="blender")
            for aname, adelta in synth.items():
                if aname not in targets_to_add and float(np.max(np.abs(adelta))) > 1e-6:
                    targets_to_add[aname] = adelta
                    arkit_present.add(aname)

        # 3) Synthesize missing 8 eyeLook* Morph Targets around lEye / rEye bone pivots
        if bake_eye_look_morphs:
            l_vg = src_body.vertex_groups.get("lEye")
            r_vg = src_body.vertex_groups.get("rEye")
            l_bone = tmp_arm.data.bones.get("lEye") if tmp_arm else None
            r_bone = tmp_arm.data.bones.get("rEye") if tmp_arm else None
            if (l_vg and l_bone) or (r_vg and r_bone):
                lw = np.zeros(v_count, dtype=np.float32)
                rw = np.zeros(v_count, dtype=np.float32)
                l_idx = l_vg.index if l_vg else -1
                r_idx = r_vg.index if r_vg else -1
                for vi, v in enumerate(src_body.data.vertices):
                    for g in v.groups:
                        if g.group == l_idx:
                            lw[vi] = g.weight
                        elif g.group == r_idx:
                            rw[vi] = g.weight
                l_piv = np.array(l_bone.head_local[:], dtype=np.float32) if l_bone else np.zeros(3, dtype=np.float32)
                r_piv = np.array(r_bone.head_local[:], dtype=np.float32) if r_bone else np.zeros(3, dtype=np.float32)
                eye_targets = vcm.synthesize_eye_look_deltas(
                    baked_shifted, lw, rw, l_piv, r_piv, angle_deg=20.0, coord_space="blender"
                )
                for ename, edelta in eye_targets.items():
                    if ename not in targets_to_add and float(np.max(np.abs(edelta))) > 1e-6:
                        targets_to_add[ename] = edelta
                        arkit_present.add(ename)

        # 4) Optional extra non-ARKit Face/Body relative morph targets
        if morph_mode == "ALL":
            for kname, (delta, _) in orig_deltas.items():
                if kname in targets_to_add or kname == "VaM_LiveSim":
                    continue
                if float(np.max(np.abs(delta))) > 1e-6:
                    targets_to_add[kname] = delta

    if targets_to_add:
        basis_new = tmp_body.shape_key_add(name="Basis", from_mix=False)
        basis_new.data.foreach_set("co", baked_shifted.ravel())
        for tname, tdelta in targets_to_add.items():
            kb = tmp_body.shape_key_add(name=tname, from_mix=False)
            kb.data.foreach_set("co", (baked_shifted + tdelta).ravel())
            kb.value = 0.0

    # Copy vertex groups & bind to tmp_arm
    for vg in src_body.vertex_groups:
        nvg = tmp_body.vertex_groups.new(name=vg.name)
    for v in src_body.data.vertices:
        for g in v.groups:
            tmp_body.vertex_groups[g.group].add([v.index], g.weight, "REPLACE")

    tmp_body.parent = tmp_arm
    mod = tmp_body.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = tmp_arm
    me.update()

    return tmp_body, baked_co, sorted(arkit_present), list(targets_to_add.keys())


def _ensure_outward_winding(mesh_data, check_face_front=False, force_flip=False):
    """Ensure polygon winding points outward in Blender RH space (auto-repairs legacy v1/v2 inverted .blend meshes!).
    Returns True if normals were flipped."""
    if len(mesh_data.polygons) == 0:
        return False
    need_flip = bool(force_flip)
    if not need_flip and check_face_front:
        face_ids = {
            i for i, m in enumerate(mesh_data.materials)
            if m is not None and (m.get("vam_mat_name") or m.name).split(".")[0].strip().lower() == "face"
        }
        if face_ids:
            ny = [p.normal.y for p in mesh_data.polygons if p.material_index in face_ids]
            if ny and (sum(ny) / len(ny)) > 0.0:
                need_flip = True
    if not need_flip and not check_face_front:
        # Check outward radial orientation against mesh centroid for closed/semi-closed garments
        v_cnt = len(mesh_data.vertices)
        if v_cnt > 0:
            co = np.empty(v_cnt * 3, dtype=np.float32)
            mesh_data.vertices.foreach_get("co", co)
            center = co.reshape((v_cnt, 3)).mean(axis=0)
            out_n = 0
            in_n = 0
            step = max(1, len(mesh_data.polygons) // 500)
            for pi in range(0, len(mesh_data.polygons), step):
                p = mesh_data.polygons[pi]
                c = np.array(p.center[:], dtype=np.float32)
                n = np.array(p.normal[:], dtype=np.float32)
                if float(np.dot(n, c - center)) >= 0.0:
                    out_n += 1
                else:
                    in_n += 1
            if in_n > out_n * 1.4:
                need_flip = True
    if need_flip:
        mesh_data.flip_normals()
        mesh_data.update()
    return need_flip


def _export_single_modular_part(tmp_arm, part_obj, out_path, fmt="FBX"):
    """Export one modular SkeletalMesh part (tmp_arm + part_obj) cleanly to FBX or GLB."""
    bpy.ops.object.select_all(action="DESELECT")
    tmp_arm.select_set(True)
    part_obj.select_set(True)
    bpy.context.view_layer.objects.active = tmp_arm

    if fmt.upper() == "GLB":
        bpy.ops.export_scene.gltf(
            filepath=out_path,
            export_format="GLB",
            use_selection=True,
            export_apply=False,
            export_morph=True,
            export_skins=True,
            export_animations=False,
            export_materials="PLACEHOLDER",
            export_texcoords=True,
            export_normals=True,
        )
    else:
        bpy.ops.export_scene.fbx(
            filepath=out_path,
            use_selection=True,
            object_types={"ARMATURE", "MESH"},
            use_mesh_modifiers=False,  # Preserves all Shape Keys / Morph Targets!
            add_leaf_bones=False,
            primary_bone_axis="Y",
            secondary_bone_axis="X",
            armature_nodetype="NULL",
            bake_anim=False,
            mesh_smooth_type="FACE",
            path_mode="AUTO",
        )


def _export_hair_curves_alembic_groom(hair_obj, floor_z, out_abc_path, target_col):
    """Export a Blender Hair Curves object as UE5-compatible Alembic Groom (.abc)."""
    tmp_data = hair_obj.data.copy()
    tmp_obj = bpy.data.objects.new(hair_obj.name + "_GroomTmp", tmp_data)
    tmp_obj.matrix_world = hair_obj.matrix_world.copy()
    tmp_obj.location.z -= floor_z
    target_col.objects.link(tmp_obj)
    try:
        bpy.ops.object.select_all(action="DESELECT")
        tmp_obj.select_set(True)
        bpy.context.view_layer.objects.active = tmp_obj
        bpy.ops.wm.alembic_export(
            filepath=out_abc_path,
            selected=True,
            start=1,
            end=1,
            curves_as_mesh=False,
            export_hair=True,
            export_particles=False,
            global_scale=100.0,  # Blender meters -> UE5 cm for Groom!
        )
        return os.path.isfile(out_abc_path)
    except Exception:
        return False
    finally:
        bpy.data.objects.remove(tmp_obj, do_unlink=True)
        try:
            bpy.data.hair_curves.remove(tmp_data)
        except Exception:
            pass


# =============================================================================
# 3. Main Entry Point: export_character_to_ue5()
# =============================================================================

def export_character_to_ue5(
    context,
    export_dir="",
    mesh_format="FBX",
    morph_mode="ARKIT52",
    bake_eye_look_morphs=True,
    auto_refit_clothing=True,
    hair_mode="HAIR_CARDS",
    auto_bake_tex_adjust=True,
):
    """Non-destructively export the VaM character from Blender to a Modular UE5 Package."""
    t0 = time.perf_counter()
    if context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass

    body = vam_roundtrip.find_vam_body_object(context)
    if body is None:
        raise ValueError("场景中未找到 VaM 人物 Body 网格。")
    arm = body.parent if (body.parent and body.parent.type == "ARMATURE") else None
    if arm is None:
        raise ValueError("VaM 人物缺少 Armature 骨架，无法导出 UE5 SkeletalMesh。")

    char_name = vam_roundtrip.sanitize_ascii_id(body.get("vam_character_name") or "VaMChar")
    gender = str(body.get("vam_gender") or "female").lower()

    out_dir = (export_dir or "").strip()
    if not out_dir:
        vam_root = body.get("vam_root_dir") or ""
        if vam_root and os.path.isdir(vam_root):
            out_dir = os.path.join(vam_root, "Saves", "PluginData", "VaM2UE", f"{char_name}_Blender")
        else:
            bdir = body.get("vam_bundle_dir") or bpy.app.tempdir
            out_dir = os.path.join(os.path.dirname(bdir), f"{char_name}_UE5")
    out_dir = os.path.abspath(out_dir)

    mesh_dir = os.path.join(out_dir, "meshes")
    tex_dir = os.path.join(out_dir, "textures")
    hair_dir = os.path.join(out_dir, "hair")
    os.makedirs(mesh_dir, exist_ok=True)
    os.makedirs(tex_dir, exist_ok=True)
    if hair_mode in ("GROOM", "BOTH"):
        os.makedirs(hair_dir, exist_ok=True)

    # Save user's original Armature pose mode and restore afterwards
    orig_pose_pos = arm.data.pose_position
    arm.data.pose_position = "REST"

    tmp_col = bpy.data.collections.new("__VaM2UE_ExportTmp")
    context.scene.collection.children.link(tmp_col)
    created_objs = []
    created_meshes = []
    tmp_arm = None

    try:
        # Compute floor Z from Body rest vertices
        body_eval = vam_roundtrip._evaluate_rest_sculpted_coords(body)
        floor_z = float(body_eval[:, 2].min()) if len(body_eval) > 0 else 0.0

        # 1. Build temporary floor-grounded Armature with `root` bone
        tmp_arm = _build_temp_ue_armature(arm, floor_z, tmp_col)

        # 2. Prepare temporary Baked-Identity Body + ARKit 52 Morph Targets
        tmp_body, baked_body_co, arkit_names, all_targets = _prepare_temp_baked_body(
            body, tmp_arm, floor_z, morph_mode, bake_eye_look_morphs, tmp_col
        )
        created_objs.append(tmp_body)
        created_meshes.append(tmp_body.data)

        ext = "glb" if mesh_format.upper() == "GLB" else "fbx"
        ue_textures = []
        exported_tex_by_key = {}
        ue_materials = {}
        parts_list = []

        # Collect & sanitize Body material slot names so UE5 slot matching is exact
        body_slot_names = []
        for idx, mat in enumerate(tmp_body.data.materials):
            if mat is None:
                continue
            slot = vam_roundtrip.sanitize_ascii_id((mat.get("vam_mat_name") or mat.name).split(".")[0])
            # Clone material name on temp mesh only if needed (keep clean slot name)
            body_slot_names.append(slot)
            if slot not in ue_materials:
                ue_materials[slot] = _extract_ue_material_entry(
                    mat, slot, "body", tex_dir, exported_tex_by_key, ue_textures, auto_bake_adjust=auto_bake_tex_adjust
                )

        # Auto-repair legacy inverted winding on temporary export Body (never mutates user's scene!)
        body_was_flipped = _ensure_outward_winding(tmp_body.data, check_face_front=True)

        body_rel = f"meshes/body.{ext}"
        _export_single_modular_part(tmp_arm, tmp_body, os.path.join(out_dir, body_rel), fmt=mesh_format)
        parts_list.append({
            "id": "body",
            "name": "Body",
            "role": "body",
            "file": body_rel,
            "isPrimarySkeleton": True,
            "materialSlots": body_slot_names,
        })

        # 3. Export Modular Clothing & Mesh Hair parts (with optional Auto-Refit!)
        cloth_objs = []
        hair_mesh_objs = []
        hair_curve_objs = []
        for obj in context.scene.objects:
            if obj == body or obj == arm or obj.name in tmp_col.objects:
                continue
            if obj.hide_viewport or obj.hide_render:
                continue
            is_child = (obj.parent == arm) or (obj.parent == body)
            if not is_child:
                continue
            if obj.type == "MESH":
                cat = str(obj.get("vam_category", "")).lower()
                if cat == "hair_mesh" or "hair" in obj.name.lower() or "scalp" in obj.name.lower():
                    hair_mesh_objs.append(obj)
                else:
                    cloth_objs.append(obj)
            elif obj.type in ("CURVES", "CURVE"):
                hair_curve_objs.append(obj)

        # Filter out invisible VaM hair scalp emitter shells (e.g. "*_scalp" with no diffuse texture
        # or paired with a Hair Curves object) so solid scalp helmets never cover the head in UE5!
        curve_names_lower = [hc.name.lower() for hc in hair_curve_objs]
        filtered_hair_meshes = []
        for hobj in hair_mesh_objs:
            h_low = hobj.name.lower()
            mat_names_low = [(m.name.lower() if m else "") for m in hobj.data.materials]
            is_scalp_shell = any("scalp" in mn for mn in mat_names_low) or ("scalp" in h_low)
            has_paired_curves = any(h_low in cn for cn in curve_names_lower)
            if is_scalp_shell and has_paired_curves:
                continue
            filtered_hair_meshes.append(hobj)
        hair_mesh_objs = filtered_hair_meshes

        # Prepare body baseline for clothing refit
        baseline_b64 = body.get("vam_baseline_verts_b64", "")
        body_orig_co = (
            np.frombuffer(vam_morphs._decompress_b64(baseline_b64), dtype=np.float32).reshape((-1, 3))
            if baseline_b64 else None
        )
        body_tris = vam_morphs._extract_mesh_triangles(body.data) if (auto_refit_clothing and body_orig_co is not None) else None

        def export_mesh_part(src_obj, role, idx_num):
            c_me = src_obj.data.copy()
            c_obj = bpy.data.objects.new(src_obj.name, c_me)
            tmp_col.objects.link(c_obj)
            created_objs.append(c_obj)
            created_meshes.append(c_me)

            # Evaluate active shape keys (preserves VaM_LiveSim cloth-sim fit & user sculpts!)
            vc = len(c_me.vertices)
            if c_me.shape_keys and len(c_me.shape_keys.key_blocks) > 0:
                co = vam_roundtrip._evaluate_rest_sculpted_coords(src_obj).copy()
                c_obj.shape_key_clear()
            else:
                co = np.empty(vc * 3, dtype=np.float32)
                c_me.vertices.foreach_get("co", co)
                co = co.reshape((vc, 3))

            # Auto-refit clothing against Baked-Identity Body (preserving VaM_LiveSim offset!)
            if role == "clothing" and auto_refit_clothing and body_orig_co is not None and body_tris is not None and len(body_tris) > 0:
                if src_obj.get("vam_orig_cloth_verts_b64"):
                    base_cloth = np.frombuffer(vam_morphs._decompress_b64(src_obj["vam_orig_cloth_verts_b64"]), dtype=np.float32).reshape((-1, 3))
                    if base_cloth.shape[0] == vc:
                        # Preserve active non-Basis shape keys (such as VaM_LiveSim cloth fit!) on top of base_cloth
                        live_offset = np.zeros_like(base_cloth)
                        if src_obj.data.shape_keys and len(src_obj.data.shape_keys.key_blocks) > 1:
                            ref_kb = src_obj.data.shape_keys.reference_key or src_obj.data.shape_keys.key_blocks[0]
                            rb = np.empty(vc * 3, dtype=np.float32)
                            ref_kb.data.foreach_get("co", rb)
                            live_offset = co - rb.reshape((vc, 3))
                        co = base_cloth + live_offset
                co = vcm.refit_mesh_by_nearest_triangles(co, body_orig_co, baked_body_co, body_tris)

            co[:, 2] -= floor_z
            c_me.vertices.foreach_set("co", co.ravel())

            # Copy vertex groups & bind to tmp_arm
            for vg in src_obj.vertex_groups:
                c_obj.vertex_groups.new(name=vg.name)
            if len(src_obj.vertex_groups) > 0:
                for v in src_obj.data.vertices:
                    for g in v.groups:
                        c_obj.vertex_groups[g.group].add([v.index], g.weight, "REPLACE")
            else:
                # Rigid hair/cloth fallback -> bind 100% to head or hip
                bname = "head" if role == "hair_card" else "hip"
                nvg = c_obj.vertex_groups.new(name=bname)
                nvg.add(list(range(vc)), 1.0, "REPLACE")

            c_obj.parent = tmp_arm
            m = c_obj.modifiers.new(name="Armature", type="ARMATURE")
            m.object = tmp_arm
            c_me.update()
            _ensure_outward_winding(c_me, check_face_front=False, force_flip=body_was_flipped)

            safe_part = vam_roundtrip.sanitize_ascii_id(src_obj.name)
            prefix = "cloth" if role == "clothing" else "hair"
            part_id = f"{prefix}_{idx_num:02d}_{safe_part}"
            rel_file = f"meshes/{part_id}.{ext}"

            slot_names = []
            for mat in c_me.materials:
                if mat is None:
                    continue
                sn = vam_roundtrip.sanitize_ascii_id((mat.get("vam_mat_name") or mat.name).split(".")[0])
                slot_names.append(sn)
                if sn not in ue_materials:
                    ue_materials[sn] = _extract_ue_material_entry(
                        mat, sn, role, tex_dir, exported_tex_by_key, ue_textures, auto_bake_adjust=auto_bake_tex_adjust
                    )

            _export_single_modular_part(tmp_arm, c_obj, os.path.join(out_dir, rel_file), fmt=mesh_format)
            parts_list.append({
                "id": part_id,
                "name": src_obj.name,
                "role": role,
                "file": rel_file,
                "isPrimarySkeleton": False,
                "materialSlots": slot_names,
            })

        for ci, cobj in enumerate(cloth_objs):
            export_mesh_part(cobj, "clothing", ci)

        h_counter = 0
        for hobj in hair_mesh_objs:
            export_mesh_part(hobj, "hair_card", h_counter)
            h_counter += 1

        # 4. Export Hair Curves (Game-Ready Ribbon Cards and/or Alembic Groom .abc)
        for hc_obj in hair_curve_objs:
            safe_h = vam_roundtrip.sanitize_ascii_id(hc_obj.name)
            part_id = f"hair_{h_counter:02d}_{safe_h}"
            h_counter += 1
            groom_rel = ""

            if hair_mode in ("GROOM", "BOTH") and hc_obj.type == "CURVES":
                abc_rel = f"hair/{part_id}_groom.abc"
                if _export_hair_curves_alembic_groom(hc_obj, floor_z, os.path.join(out_dir, abc_rel), tmp_col):
                    groom_rel = abc_rel

            card_rel = ""
            slot_names = []
            if hair_mode in ("HAIR_CARDS", "BOTH"):
                card_obj = _convert_hair_object_to_ribbon_mesh(hc_obj, head_bone_name="head")
                if card_obj is not None:
                    tmp_col.objects.link(card_obj)
                    created_objs.append(card_obj)
                    created_meshes.append(card_obj.data)
                    # Shift card verts by -floor_z
                    vc = len(card_obj.data.vertices)
                    co = np.empty(vc * 3, dtype=np.float32)
                    card_obj.data.vertices.foreach_get("co", co)
                    co = co.reshape((vc, 3))
                    co[:, 2] -= floor_z
                    card_obj.data.vertices.foreach_set("co", co.ravel())
                    card_obj.parent = tmp_arm
                    mod = card_obj.modifiers.new(name="Armature", type="ARMATURE")
                    mod.object = tmp_arm
                    card_obj.data.update()

                    for mat in card_obj.data.materials:
                        if mat is None:
                            continue
                        sn = vam_roundtrip.sanitize_ascii_id(mat.name.split(".")[0])
                        slot_names.append(sn)
                        if sn not in ue_materials:
                            ue_materials[sn] = _extract_ue_material_entry(
                                mat, sn, "hair_card", tex_dir, exported_tex_by_key, ue_textures, auto_bake_adjust=auto_bake_tex_adjust
                            )

                    card_rel = f"meshes/{part_id}.{ext}"
                    _export_single_modular_part(tmp_arm, card_obj, os.path.join(out_dir, card_rel), fmt=mesh_format)

            if card_rel or groom_rel:
                entry = {
                    "id": part_id,
                    "name": hc_obj.name,
                    "role": "hair_card",
                    "file": card_rel,
                    "isPrimarySkeleton": False,
                    "materialSlots": slot_names,
                }
                if groom_rel:
                    entry["groomFile"] = groom_rel
                parts_list.append(entry)

        # 5. Write Unified ue_manifest.json
        manifest = {
            "format": "VaM2UE",
            "version": 3,
            "source": "Blender",
            "characterName": char_name,
            "gender": gender,
            "coordinateConvention": "glTF_RH_YUp_Meters" if mesh_format.upper() == "GLB" else "FBX_UE5",
            "skeleton": {
                "rootBone": "root",
                "retargetRoot": "hip",
                "preset": "Genesis2",
            },
            "arkit52": {
                "mappedCount": len(arkit_names),
                "hasEyeLookMorphs": bool(bake_eye_look_morphs),
                "targets": arkit_names,
            },
            "morphTargets": all_targets,
            "parts": parts_list,
            "textures": ue_textures,
            "materials": ue_materials,
        }
        manifest_path = os.path.join(out_dir, "ue_manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)

        return {
            "export_dir": out_dir,
            "manifest_path": manifest_path,
            "parts_count": len(parts_list),
            "arkit_count": len(arkit_names),
            "morph_count": len(all_targets),
            "materials_count": len(ue_materials),
            "textures_count": len(ue_textures),
            "elapsed": time.perf_counter() - t0,
        }

    finally:
        arm.data.pose_position = orig_pose_pos
        for o in created_objs:
            try:
                bpy.data.objects.remove(o, do_unlink=True)
            except Exception:
                pass
        for m in created_meshes:
            try:
                if m.users == 0:
                    bpy.data.meshes.remove(m)
            except Exception:
                pass
        if tmp_arm is not None:
            ad = tmp_arm.data
            try:
                bpy.data.objects.remove(tmp_arm, do_unlink=True)
            except Exception:
                pass
            try:
                if ad and ad.users == 0:
                    bpy.data.armatures.remove(ad)
            except Exception:
                pass
        try:
            bpy.data.collections.remove(tmp_col)
        except Exception:
            pass


# =============================================================================
# 4. Blender Operator & Panel Integration
# =============================================================================

class EXPORT_OT_vam_to_ue5(bpy.types.Operator):
    """将当前在 Blender 中精修完的 VaM 人物一键导出为模块化 UE5 资产包（含 ARKit 52、骨架、材质与头发）"""
    bl_idname = "vam2blender.export_to_ue5"
    bl_label = "一键导出到 UE5 (模块化资产包)"
    bl_options = {"REGISTER"}

    export_dir: StringProperty(
        name="导出目录 (留空自动生成)",
        description="保存 ue_manifest.json、模块化网格与贴图的文件夹",
        default="",
        subtype="DIR_PATH",
    )
    mesh_format: EnumProperty(
        name="导出格式",
        items=[
            ("FBX", "FBX (UE5 推荐 — 最稳保留全部形态键)", "标准 UE5 SkeletalMesh FBX 格式"),
            ("GLB", "GLB 2.0 (Interchange 直导)", "标准 glTF 2.0 Binary 格式"),
        ],
        default="FBX",
    )
    morph_mode: EnumProperty(
        name="导出 Morph Targets",
        items=[
            ("ARKIT52", "ARKit 52 面捕表情 (推荐)", "烘焙当前脸型/身材进基底，仅输出纯净 ARKit 52 表情 Morph Targets"),
            ("ALL", "ARKit 52 + 全部 Shape Keys", "同时导出额外脸/身形相对调节 Morph Targets"),
            ("NONE", "不导出 Morph Targets", "仅导出静态蒙皮模型（最小体积）"),
        ],
        default="ARKIT52",
    )
    bake_eye_look_morphs: BoolProperty(
        name="生成 ARKit 眼球转动 Morph (eyeLook*)",
        description="绕左右眼骨枢轴生成 8 个眼球转动形态键，让 Live Link Face 开箱即动（若在 UE AnimBP 手动驱动眼骨可关闭）",
        default=True,
    )
    auto_refit_clothing: BoolProperty(
        name="导出前自动贴合衣服 (防穿模)",
        description="自动将修改后的身材形变传递给衣服副本，确保导进 UE5 零穿模",
        default=True,
    )
    hair_mode: EnumProperty(
        name="UE5 头发模式",
        items=[
            ("HAIR_CARDS", "游戏友好发片网格 (默认, 高帧率)", "将动态发丝转为 UV 映射的发片网格并绑定头部骨骼"),
            ("GROOM", "电影级 Alembic Groom (.abc)", "将 Blender Hair Curves 导出为 UE5 HairStrands Groom"),
            ("BOTH", "双模式 (同时导出发片 + Groom)", "在 UE 中可自由切换性能模式与电影级毛发"),
        ],
        default="HAIR_CARDS",
    )
    auto_bake_tex_adjust: BoolProperty(
        name="自动烘焙贴图工作台调色",
        description="导出贴图 PNG 时自动应用便捷贴图工作台的色相/亮度/润色修改",
        default=True,
    )

    def invoke(self, context, event):
        body = vam_roundtrip.find_vam_body_object(context)
        if body is not None and not self.export_dir:
            cname = vam_roundtrip.sanitize_ascii_id(body.get("vam_character_name") or "VaMChar")
            vam_root = body.get("vam_root_dir") or ""
            if vam_root and os.path.isdir(vam_root):
                self.export_dir = os.path.join(vam_root, "Saves", "PluginData", "VaM2UE", f"{cname}_Blender")
        return context.window_manager.invoke_props_dialog(self, width=460)

    def execute(self, context):
        try:
            res = export_character_to_ue5(
                context=context,
                export_dir=self.export_dir,
                mesh_format=self.mesh_format,
                morph_mode=self.morph_mode,
                bake_eye_look_morphs=self.bake_eye_look_morphs,
                auto_refit_clothing=self.auto_refit_clothing,
                hair_mode=self.hair_mode,
                auto_bake_tex_adjust=self.auto_bake_tex_adjust,
            )
            self.report(
                {"INFO"},
                f"UE5 资产包导出成功 ({res['elapsed']:.2f}s): "
                f"{res['parts_count']} 个模块化部件, {res['arkit_count']}/52 ARKit 表情, "
                f"{res['textures_count']} 张贴图 -> {res['export_dir']}",
            )
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, f"导出 UE5 失败: {exc}")
            import traceback
            traceback.print_exc()
            return {"CANCELLED"}


CLASSES = (
    EXPORT_OT_vam_to_ue5,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
