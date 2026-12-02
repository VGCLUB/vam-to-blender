"""
VaM2Blender v2.0 Round-Trip Module (Blender -> Virt-A-Mate)
===========================================================
Captures baseline rest geometry, UV-to-base vertex map, and original texture hashes
on import, then exports any Blender edits (face/body sculpting, Shape Keys, Texture Paint,
replaced skin/eye/clothing PNGs, and material color tweaks) directly back into VaM's
native Custom/Atom/Person/Morphs (.vmi + .vmb), Custom/Atom/Person/Textures (.png),
and Saves/PluginData/VaM2Blender_Return/<EditName>/return_manifest.json!
"""

import base64
import hashlib
import json
import os
import re
import struct
import time
import zlib
from array import array

import bpy
import numpy as np
from mathutils import Vector

from . import vam_core_math as vcm


# =============================================================================
# Genesis 2 Material -> VaM Region & Texture Slot Classification
# =============================================================================

HEAD_MATERIALS = {
    "face", "lips", "nostrils", "ears", "head", "eyesocket", "irises", "sclera",
    "pupils", "cornea", "eyereflection", "eyemoisture", "tear", "lacrimals",
    "eyelashes", "teeth", "tongue", "innermouth", "gums",
}

SKIN_REGION_BY_MAT = {
    # Face UDIM
    "face": "face",
    "lips": "face",
    "nostrils": "face",
    "ears": "face",
    "eyesocket": "face",
    "head": "face",
    # Torso UDIM
    "torso": "torso",
    "neck": "torso",
    "nipples": "torso",
    "hips": "torso",
    "shoulders": "torso",
    # Limbs UDIM
    "limbs": "limbs",
    "legs": "limbs",
    "arms": "limbs",
    "forearms": "limbs",
    "hands": "limbs",
    "feet": "limbs",
    "fingernails": "limbs",
    "toenails": "limbs",
    # Genitals UDIM
    "genitals": "genitals",
    "anus": "genitals",
}

VAM_SKIN_URL_MAP = {
    ("face", "diffuse"): "faceDiffuseUrl",
    ("torso", "diffuse"): "torsoDiffuseUrl",
    ("limbs", "diffuse"): "limbsDiffuseUrl",
    ("genitals", "diffuse"): "genitalsDiffuseUrl",
    ("face", "decal"): "faceDecalUrl",
    ("torso", "decal"): "torsoDecalUrl",
    ("limbs", "decal"): "limbsDecalUrl",
    ("genitals", "decal"): "genitalsDecalUrl",
    ("face", "normal"): "faceNormalUrl",
    ("torso", "normal"): "torsoNormalUrl",
    ("limbs", "normal"): "limbsNormalUrl",
    ("genitals", "normal"): "genitalsNormalUrl",
    ("face", "specular"): "faceSpecularUrl",
    ("torso", "specular"): "torsoSpecularUrl",
    ("limbs", "specular"): "limbsSpecularUrl",
    ("genitals", "specular"): "genitalsSpecularUrl",
    ("face", "gloss"): "faceGlossUrl",
    ("torso", "gloss"): "torsoGlossUrl",
    ("limbs", "gloss"): "limbsGlossUrl",
    ("genitals", "gloss"): "genitalsGlossUrl",
}


def sanitize_name(name):
    s = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", (name or "").strip())
    s = s.strip("_")
    return s or "BlenderEdit"


def sanitize_ascii_id(name):
    """Create a safe ASCII filename/ID (VaM custom morph paths work best without spaces/symbols)."""
    s = re.sub(r"[^A-Za-z0-9_\-]+", "_", (name or "").strip())
    s = s.strip("_")
    if not s:
        s = "BlenderEdit_" + time.strftime("%H%M%S")
    return s


def detect_vam_root_from_bundle(bundle_dir):
    """Walk up from <VaM>/Saves/PluginData/VaM2Blender/<CharName> to find <VaM> root."""
    cur = os.path.abspath(bundle_dir)
    for _ in range(6):
        if (
            os.path.isfile(os.path.join(cur, "VaM.exe"))
            or os.path.isdir(os.path.join(cur, "Custom", "Atom", "Person"))
            or os.path.isdir(os.path.join(cur, "Saves", "PluginData"))
        ):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return ""


def _compress_bytes_b64(raw_bytes):
    return base64.b64encode(zlib.compress(raw_bytes, level=6)).decode("ascii")


def _decompress_bytes_b64(b64_str):
    return zlib.decompress(base64.b64decode(b64_str.encode("ascii")))


def _get_image_file_stat(img):
    """Return (norm_abspath, mtime_int, file_size, packed_size) in <0.1ms without reading 4K pixels."""
    if img is None:
        return ("", 0, 0, 0)
    raw_fp = getattr(img, "filepath", "") or ""
    abs_p = ""
    if raw_fp:
        try:
            abs_p = os.path.normcase(os.path.abspath(bpy.path.abspath(raw_fp)))
        except Exception:
            abs_p = raw_fp
    mtime = 0
    fsize = 0
    if abs_p and os.path.isfile(abs_p):
        try:
            st = os.stat(abs_p)
            mtime = int(st.st_mtime * 1000)
            fsize = int(st.st_size)
        except Exception:
            pass
    packed_sz = 0
    if getattr(img, "packed_file", None) is not None:
        try:
            packed_sz = int(img.packed_file.size)
        except Exception:
            packed_sz = 1
    return (abs_p, mtime, fsize, packed_sz)


def linear_to_srgb(c):
    c = max(0.0, min(1.0, float(c)))
    if c <= 0.0031308:
        return c * 12.92
    return 1.055 * (c ** (1.0 / 2.4)) - 0.055


# =============================================================================
# 1. Import-Time Metadata Capture Hooks
# =============================================================================

def read_roundtrip_bin(filepath):
    """Read meshes/body_roundtrip.bin (magic V2BR) exported by VaM2BlenderExporter v2.0."""
    if not filepath or not os.path.isfile(filepath):
        return None
    with open(filepath, "rb") as f:
        data = f.read()
    if len(data) < 16 or data[0:4] != b"V2BR":
        return None
    version, num_base, num_uv = struct.unpack_from("<3I", data, 4)
    if version != 1:
        return None
    off = 16
    map_bytes = num_uv * 4
    if off + map_bytes > len(data):
        return None
    uv_to_base = np.frombuffer(data[off : off + map_bytes], dtype=np.int32).copy()
    return {
        "num_base_verts": int(num_base),
        "num_uv_verts": int(num_uv),
        "uv_to_base": uv_to_base,
    }


def capture_body_roundtrip_metadata(body_obj, mesh_meta, bundle_dir, manifest):
    """Store exact post-import rest coordinates & UV->Base vertex map on the Body object."""
    if body_obj is None or body_obj.type != "MESH":
        return
    me = body_obj.data
    v_count = len(me.vertices)
    if v_count == 0:
        return

    coords = np.empty(v_count * 3, dtype=np.float32)
    me.vertices.foreach_get("co", coords)

    body_obj["vam_is_body"] = True
    body_obj["vam_character_name"] = str(manifest.get("characterName") or "Person")
    gender_raw = str(manifest.get("gender") or "Female").strip().lower()
    body_obj["vam_gender"] = "male" if "male" in gender_raw and "female" not in gender_raw else "female"
    body_obj["vam_bundle_dir"] = os.path.abspath(bundle_dir)
    body_obj["vam_manifest_path"] = os.path.abspath(os.path.join(bundle_dir, "manifest.json"))
    vam_root = detect_vam_root_from_bundle(bundle_dir)
    if vam_root:
        body_obj["vam_root_dir"] = vam_root

    body_obj["vam_baseline_vcount"] = int(v_count)
    body_obj["vam_baseline_verts_b64"] = _compress_bytes_b64(coords.tobytes())

    rt_rel = mesh_meta.get("roundtripFile") or "meshes/body_roundtrip.bin"
    rt_path = os.path.normpath(os.path.join(bundle_dir, rt_rel))
    rt = read_roundtrip_bin(rt_path)
    if rt is not None and rt["num_uv_verts"] == v_count:
        body_obj["vam_num_base_verts"] = int(rt["num_base_verts"])
        body_obj["vam_uv_to_base_b64"] = _compress_bytes_b64(rt["uv_to_base"].tobytes())


def tag_image_for_roundtrip(img, tex_id, rel_file):
    if img is None:
        return
    if not img.get("vam_orig_abspath"):
        abs_p, mtime, fsize, packed_sz = _get_image_file_stat(img)
        img["vam_orig_abspath"] = abs_p
        img["vam_orig_mtime"] = str(mtime)
        img["vam_orig_fsize"] = str(fsize)
        img["vam_orig_packed"] = str(packed_sz)
    img["vam_tex_id"] = str(tex_id or "")
    img["vam_orig_file"] = str(rel_file or "")


def tag_material_for_roundtrip(mat, meta, category, item_uid=""):
    if mat is None:
        return
    mat["vam_mat_name"] = str(meta.get("name") or mat.name)
    mat["vam_category"] = str(category or "clothing")
    if item_uid:
        mat["vam_item_uid"] = str(item_uid)
    colors = meta.get("colors", {})
    if "_Color" in colors:
        mat["vam_orig_color_json"] = json.dumps(colors["_Color"])
    texs = meta.get("textures", {})
    if texs:
        mat["vam_orig_tex_ids_json"] = json.dumps({k: v.get("id", "") for k, v in texs.items() if isinstance(v, dict)})


# =============================================================================
# 2. Scene Helpers (Find Body, Toggle Rest Pose, Reset Sculpt)
# =============================================================================

def find_vam_body_object(context):
    obj = getattr(context, "active_object", None)
    if obj is None and getattr(context, "view_layer", None) is not None:
        obj = context.view_layer.objects.active
    if obj is not None:
        if obj.type == "MESH" and obj.get("vam_is_body"):
            return obj
        if obj.type == "ARMATURE":
            for o in context.scene.objects:
                if o.type == "MESH" and o.parent == obj and o.get("vam_is_body"):
                    return o
        if obj.parent is not None and obj.parent.type == "ARMATURE":
            for o in context.scene.objects:
                if o.type == "MESH" and o.parent == obj.parent and o.get("vam_is_body"):
                    return o
    for o in context.scene.objects:
        if o.type == "MESH" and o.get("vam_is_body"):
            return o
    # Fallback for legacy v1.0 .blend files without vam_is_body tag
    for o in context.scene.objects:
        if o.type == "MESH" and o.name.lower().startswith("body") and len(o.data.vertices) >= 20000:
            return o
    return None


def toggle_armature_rest_pose(context):
    body = find_vam_body_object(context)
    arm = body.parent if (body is not None and body.parent and body.parent.type == "ARMATURE") else None
    if arm is None:
        for o in context.scene.objects:
            if o.type == "ARMATURE" and (o.name.endswith("_Armature") or "hip" in o.data.bones):
                arm = o
                break
    if arm is None:
        raise ValueError("未找到 VaM 人物骨架。")
    if arm.data.pose_position == "POSE":
        arm.data.pose_position = "REST"
        return "REST"
    else:
        arm.data.pose_position = "POSE"
        return "POSE"


def reset_body_sculpt(context):
    body = find_vam_body_object(context)
    if body is None or not body.get("vam_baseline_verts_b64"):
        raise ValueError("未找到含原始基线数据的 VaM Body 网格。")
    raw = _decompress_bytes_b64(body["vam_baseline_verts_b64"])
    coords = np.frombuffer(raw, dtype=np.float32)
    if len(coords) != len(body.data.vertices) * 3:
        raise ValueError("Body 顶点数已被拓扑修改（请勿增删顶点，仅使用雕刻/移动/形态键修改形态）。")
    if body.data.shape_keys:
        for kb in body.data.shape_keys.key_blocks:
            if kb.name == "Basis":
                kb.data.foreach_set("co", coords)
            else:
                kb.value = 0.0
    body.data.vertices.foreach_set("co", coords)
    body.data.update()
    return body.name


# =============================================================================
# 3. Sculpt Delta & Native VaM .vmi + .vmb Writer
# =============================================================================

def _evaluate_rest_sculpted_coords(body_obj):
    """Return Nx3 float32 coordinates of Body in REST space (including Basis edits + active Shape Keys,
    explicitly EXCLUDING Armature pose deformation so bone poses never corrupt morphs!)."""
    me = body_obj.data
    v_count = len(me.vertices)
    if me.shape_keys and len(me.shape_keys.key_blocks) > 0:
        basis_kb = me.shape_keys.reference_key or me.shape_keys.key_blocks[0]
        base_co = np.empty(v_count * 3, dtype=np.float32)
        basis_kb.data.foreach_get("co", base_co)
        out = base_co.copy()
        tmp = np.empty(v_count * 3, dtype=np.float32)
        for kb in me.shape_keys.key_blocks:
            if kb == basis_kb or kb.mute or abs(kb.value) < 1e-6:
                continue
            kb.data.foreach_get("co", tmp)
            out += (tmp - base_co) * float(kb.value)
        return out.reshape((v_count, 3))
    else:
        coords = np.empty(v_count * 3, dtype=np.float32)
        me.vertices.foreach_get("co", coords)
        return coords.reshape((v_count, 3))


def _classify_head_vertices(body_obj):
    """Return boolean mask (len = v_count) marking vertices belonging to Head/Face material slots."""
    me = body_obj.data
    v_count = len(me.vertices)
    is_head = np.zeros(v_count, dtype=bool)
    head_mat_indices = set()
    for idx, mat in enumerate(me.materials):
        if mat is None:
            continue
        mname = (mat.get("vam_mat_name") or mat.name).split(".")[0].strip().lower()
        if mname in HEAD_MATERIALS:
            head_mat_indices.add(idx)
    if not head_mat_indices:
        return is_head
    for poly in me.polygons:
        if poly.material_index in head_mat_indices:
            for vi in poly.vertices:
                is_head[vi] = True
    return is_head


def _write_vam_morph_files(vmi_path, vmb_path, morph_id, display_name, region, deltas_list, min_val=-1.0, max_val=2.0):
    """Write 100% native VaM .vmi (JSON metadata) + .vmb (binary int32 count + N*(int32 vert, float32 dx,dy,dz))."""
    os.makedirs(os.path.dirname(vmi_path), exist_ok=True)
    # Sort deltas by vertex index cleanly (matches official VaM .vmb files)
    deltas_list.sort(key=lambda item: item[0])
    n = len(deltas_list)

    # Write binary .vmb
    buf = bytearray(4 + n * 16)
    struct.pack_into("<i", buf, 0, n)
    off = 4
    for vi, dx, dy, dz in deltas_list:
        struct.pack_into("<ifff", buf, off, int(vi), float(dx), float(dy), float(dz))
        off += 16
    with open(vmb_path, "wb") as f:
        f.write(buf)

    # Write .vmi metadata JSON
    vmi_obj = {
        "id": morph_id,
        "displayName": display_name,
        "group": "Custom/VaM2Blender",
        "region": region,
        "min": str(min_val),
        "max": str(max_val),
        "numDeltas": str(n),
        "isPoseControl": "false",
        "formulas": [],
    }
    with open(vmi_path, "w", encoding="utf-8") as f:
        json.dump(vmi_obj, f, ensure_ascii=False, indent=3)


# =============================================================================
# 4. Texture & Material Inspection + PNG Saving
# =============================================================================

def _find_connected_images_in_material(mat):
    """Inspect a Blender material node tree and identify its Diffuse/Decal/Normal/Specular/Gloss/Alpha images
    plus any edited Base Color tint."""
    result = {
        "images": {},  # role -> bpy.types.Image
        "base_color_srgb": None,
    }
    if mat is None or mat.node_tree is None:
        return result

    nt = mat.node_tree
    bsdf = None
    for n in nt.nodes:
        if n.type == "BSDF_PRINCIPLED":
            bsdf = n
            break
    if bsdf is None:
        return result

    def trace_tex_nodes(sock, visited=None):
        if visited is None:
            visited = set()
        found = []
        if sock is None or not sock.is_linked:
            return found
        for link in sock.links:
            fn = link.from_node
            if fn in visited:
                continue
            visited.add(fn)
            if fn.type == "TEX_IMAGE" and fn.image is not None:
                found.append((fn, link.from_socket.name))
            else:
                for inp in fn.inputs:
                    found.extend(trace_tex_nodes(inp, visited))
        return found

    # Base Color -> diffuse (+ optional decal mix) & tint color
    bc_sock = bsdf.inputs.get("Base Color")
    if bc_sock is not None:
        if bc_sock.is_linked:
            texs = trace_tex_nodes(bc_sock)
            # Detect Mix node blending Decal over MainTex
            from_n = bc_sock.links[0].from_node
            if from_n.type == "MIX" and getattr(from_n, "blend_type", "") == "MIX" and from_n.inputs.get("Factor") and from_n.inputs["Factor"].is_linked:
                a_texs = trace_tex_nodes(from_n.inputs.get("A"))
                b_texs = trace_tex_nodes(from_n.inputs.get("B"))
                if a_texs:
                    result["images"]["diffuse"] = a_texs[0][0].image
                if b_texs:
                    result["images"]["decal"] = b_texs[0][0].image
            elif texs:
                result["images"]["diffuse"] = texs[0][0].image
            # Check Multiply tint color if present
            for n in nt.nodes:
                if n.type == "MIX" and getattr(n, "blend_type", "") == "MULTIPLY":
                    b_in = n.inputs.get("B")
                    if b_in is not None and not b_in.is_linked:
                        col = b_in.default_value
                        result["base_color_srgb"] = [linear_to_srgb(col[0]), linear_to_srgb(col[1]), linear_to_srgb(col[2]), 1.0]
                        break
        else:
            col = bc_sock.default_value
            result["base_color_srgb"] = [linear_to_srgb(col[0]), linear_to_srgb(col[1]), linear_to_srgb(col[2]), 1.0]

    # Normal Map
    n_sock = bsdf.inputs.get("Normal")
    if n_sock is not None and n_sock.is_linked:
        ntexs = trace_tex_nodes(n_sock)
        if ntexs:
            result["images"]["normal"] = ntexs[0][0].image

    # Roughness -> VaM Gloss map
    r_sock = bsdf.inputs.get("Roughness")
    if r_sock is not None and r_sock.is_linked:
        rtexs = trace_tex_nodes(r_sock)
        if rtexs:
            result["images"]["gloss"] = rtexs[0][0].image

    # Specular -> VaM Specular map
    s_sock = bsdf.inputs.get("Specular IOR Level") or bsdf.inputs.get("Specular")
    if s_sock is not None and s_sock.is_linked:
        stexs = trace_tex_nodes(s_sock)
        if stexs:
            result["images"]["specular"] = stexs[0][0].image

    # Alpha -> VaM Alpha map
    a_sock = bsdf.inputs.get("Alpha")
    if a_sock is not None and a_sock.is_linked:
        atexs = trace_tex_nodes(a_sock)
        if atexs:
            result["images"]["alpha"] = atexs[0][0].image

    return result


def _is_image_modified(img):
    """Instant (<0.1ms) detection of Texture Paint, saved edits, external Photoshop edits, or replaced images."""
    if img is None:
        return False
    if img.is_dirty:
        return True
    orig_abs = img.get("vam_orig_abspath", "")
    if not orig_abs:
        # Newly created or newly loaded replacement image in Blender
        return True
    cur_abs, cur_mtime, cur_fsize, cur_packed = _get_image_file_stat(img)
    if cur_abs != orig_abs:
        return True
    if str(cur_mtime) != str(img.get("vam_orig_mtime", "")) or str(cur_fsize) != str(img.get("vam_orig_fsize", "")):
        return True
    if str(cur_packed) != str(img.get("vam_orig_packed", "0")):
        return True
    return False


def _save_blender_image_png(img, out_path):
    """Save a Blender Image's live RAM buffer directly to PNG without corrupting the user's open scene settings."""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    # Use save_render or temporary filepath copy so dirty RAM texture-paint pixels are guaranteed written!
    scene = bpy.context.scene
    img_settings = scene.render.image_settings
    old_fmt = img_settings.file_format
    old_mode = img_settings.color_mode
    old_depth = img_settings.color_depth
    old_cs = getattr(img.colorspace_settings, "name", "sRGB")
    try:
        # Save raw pixel data cleanly using Image.filepath_raw + save() on a temp copy or save_render
        tmp_img = img.copy()
        try:
            tmp_img.filepath_raw = out_path
            tmp_img.file_format = "PNG"
            tmp_img.save()
        finally:
            bpy.data.images.remove(tmp_img)
    except Exception:
        img_settings.file_format = "PNG"
        img_settings.color_mode = "RGBA"
        img_settings.color_depth = "8"
        img.save_render(out_path, scene=scene)
    finally:
        img_settings.file_format = old_fmt
        img_settings.color_mode = old_mode
        img_settings.color_depth = old_depth


# =============================================================================
# 5. Main Export Back to VaM Function
# =============================================================================

def export_edits_to_vam(
    context,
    edit_name="",
    vam_root_override="",
    export_sculpt=True,
    split_face_body=False,
    export_textures=True,
    force_export_all_textures=False,
    export_colors=True,
    morph_threshold_mm=0.05,
):
    """Export all Blender edits (sculpted face/body morphs, painted/replaced textures, color tweaks)
    directly back into VaM's Custom/Atom/Person/Morphs, Custom/Atom/Person/Textures, and Return Manifest."""
    t0 = time.perf_counter()

    # Ensure Object Mode so sculpt/edit strokes are flushed to mesh data
    if context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass

    body = find_vam_body_object(context)
    if body is None:
        raise ValueError("场景中未找到由 VaM2Blender 导入的人物 Body 网格。")

    char_name = body.get("vam_character_name") or "Person"
    gender = body.get("vam_gender") or "female"

    vam_root = (vam_root_override or "").strip() or body.get("vam_root_dir", "")
    if not vam_root and body.get("vam_bundle_dir"):
        vam_root = detect_vam_root_from_bundle(body["vam_bundle_dir"])
    if not vam_root or not os.path.isdir(vam_root):
        raise ValueError("未自动检测到 VaM 根目录，请在导出选项中指定 VaM 安装根目录（包含 VaM.exe 的文件夹）。")

    ts = time.strftime("%Y%m%d_%H%M%S")
    clean_edit_display = (edit_name or "").strip() or f"{char_name}_BlenderEdit"
    clean_edit_id = sanitize_ascii_id(clean_edit_display)
    if not clean_edit_id or clean_edit_id.startswith("BlenderEdit_"):
        clean_edit_id = f"{sanitize_ascii_id(char_name)}_{ts}"

    return_dir = os.path.join(vam_root, "Saves", "PluginData", "VaM2Blender_Return", clean_edit_id)
    morphs_custom_rel_dir = f"Custom/Atom/Person/Morphs/{gender}/VaM2Blender"
    morphs_custom_abs_dir = os.path.join(vam_root, "Custom", "Atom", "Person", "Morphs", gender, "VaM2Blender")
    tex_custom_rel_dir = f"Custom/Atom/Person/Textures/VaM2Blender/{clean_edit_id}"
    tex_custom_abs_dir = os.path.join(vam_root, "Custom", "Atom", "Person", "Textures", "VaM2Blender", clean_edit_id)

    os.makedirs(return_dir, exist_ok=True)
    os.makedirs(morphs_custom_abs_dir, exist_ok=True)

    manifest_out = {
        "format": "VaM2Blender_Return",
        "version": 3,
        "editName": clean_edit_display,
        "editId": clean_edit_id,
        "characterName": char_name,
        "gender": gender,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "morphValueUpdates": [],  # v3.0: direct native VaM morph slider value updates
        "morphs": [],             # residual freehand sculpt / custom Shape Key .vmi/.vmb
        "skinTextures": {},       # e.g. "faceDiffuseUrl": "Custom/Atom/Person/Textures/..."
        "materialTextures": [],   # e.g. Irises, Eyelashes, Clothing custom texture overrides
        "materialColors": [],     # e.g. modified material tint colors
    }

    # -------------------------------------------------------------------------
    # A. Export Native VaM Slider Updates + Residual Sculpted Morphs (.vmi + .vmb)
    # -------------------------------------------------------------------------
    total_sculpt_verts = 0
    if export_sculpt:
        baseline_b64 = body.get("vam_baseline_verts_b64", "")
        if not baseline_b64:
            raise ValueError("该 Body 缺少导入基线数据（请使用 VaM2Blender v2.0+ 重新导入人物后再雕刻）。")
        baseline_co = np.frombuffer(_decompress_bytes_b64(baseline_b64), dtype=np.float32).reshape((-1, 3))
        cur_co = _evaluate_rest_sculpted_coords(body)
        if cur_co.shape != baseline_co.shape:
            raise ValueError(
                f"Body 顶点数已改变（原始 {baseline_co.shape[0]}，当前 {cur_co.shape[0]}）。"
                "VaM 形态要求保持拓扑顶点数一致，请勿在 Blender 中使用细分应用/重构网格/增删顶点。"
            )

        # v3.0 Smart Separation: detect mapped VaM morph sliders whose values changed,
        # emit them as direct morphValueUpdates, and subtract their expected delta so
        # ONLY freehand sculpts / custom Shape Keys become residual .vmi/.vmb morphs!
        raw_cat = body.get("vam_morph_catalog_json", "")
        catalog = []
        if raw_cat:
            try:
                catalog = json.loads(raw_cat)
            except Exception:
                catalog = []

        if catalog and body.data.shape_keys and len(body.data.shape_keys.key_blocks) > 0:
            v_cnt = cur_co.shape[0]
            basis_kb = body.data.shape_keys.reference_key or body.data.shape_keys.key_blocks[0]
            basis_live = np.empty(v_cnt * 3, dtype=np.float32)
            basis_kb.data.foreach_get("co", basis_live)
            basis_live = basis_live.reshape((v_cnt, 3))

            # Compare live Basis against original un-sculpted Basis (reconstructed from baseline_co & initial_values)
            tmp_k = np.empty(v_cnt * 3, dtype=np.float32)
            mapped_pairs_init = []
            mapped_pairs_cur = []
            for entry in catalog:
                if entry.get("is_arkit"):
                    continue
                kb = body.data.shape_keys.key_blocks.get(entry.get("key_name", ""))
                if kb is None:
                    continue
                kb.data.foreach_get("co", tmp_k)
                delta_k = tmp_k.reshape((v_cnt, 3)) - basis_live
                init_v = float(entry.get("initial_value", 0.0))
                cur_v = float(kb.value)
                mapped_pairs_init.append((delta_k, init_v))
                mapped_pairs_cur.append((delta_k, cur_v))
                if abs(cur_v - init_v) > 0.002:
                    manifest_out["morphValueUpdates"].append({
                        "uid": entry.get("uid", ""),
                        "id": entry.get("id", ""),
                        "displayName": entry.get("display_name", kb.name),
                        "value": round(cur_v, 4),
                    })

            # Original Basis before any Basis sculpting = baseline_co - sum(init_v * delta_k)
            orig_basis = baseline_co.copy()
            for dk, iv in mapped_pairs_init:
                if abs(iv) > 1e-6:
                    orig_basis -= iv * dk
            delta_b = vcm.compute_residual_sculpt_deltas(cur_co, orig_basis, mapped_pairs_cur)
        else:
            delta_b = cur_co - baseline_co  # Blender RH space (meters)
        # Exact inverse of unity_pt_to_blender(x_u, y_u, z_u) = (-x_u, -z_u, +y_u):
        # (dx_u, dy_u, dz_u) = (-dx_b, +dz_b, -dy_b)
        delta_u = np.empty_like(delta_b, dtype=np.float32)
        delta_u[:, 0] = -delta_b[:, 0]
        delta_u[:, 1] =  delta_b[:, 2]
        delta_u[:, 2] = -delta_b[:, 1]

        thr = float(morph_threshold_mm) * 0.001  # mm -> meters
        mags = np.linalg.norm(delta_u, axis=1)
        changed_uv_mask = mags > thr

        if np.any(changed_uv_mask):
            is_head_uv = _classify_head_vertices(body)
            uv_to_base_b64 = body.get("vam_uv_to_base_b64", "")
            has_base_map = bool(uv_to_base_b64)

            if has_base_map:
                uv_to_base = np.frombuffer(_decompress_bytes_b64(uv_to_base_b64), dtype=np.int32)
                num_base = int(body.get("vam_num_base_verts", int(uv_to_base.max()) + 1))

                def build_base_deltas(uv_mask):
                    """Average UV-seam duplicates into exact Genesis 2 base vertex indices (zero seam cracks!)."""
                    acc_sum = {}
                    acc_cnt = {}
                    idxs = np.nonzero(uv_mask)[0]
                    for uv_i in idxs.tolist():
                        bi = int(uv_to_base[uv_i])
                        if bi < 0 or bi >= num_base:
                            continue
                        du = delta_u[uv_i]
                        if bi in acc_sum:
                            acc_sum[bi][0] += float(du[0])
                            acc_sum[bi][1] += float(du[1])
                            acc_sum[bi][2] += float(du[2])
                            acc_cnt[bi] += 1
                        else:
                            acc_sum[bi] = [float(du[0]), float(du[1]), float(du[2])]
                            acc_cnt[bi] = 1
                    out = []
                    for bi, s in acc_sum.items():
                        c = float(acc_cnt[bi])
                        dx, dy, dz = s[0] / c, s[1] / c, s[2] / c
                        if (dx * dx + dy * dy + dz * dz) ** 0.5 > thr:
                            out.append((bi, dx, dy, dz))
                    return out

                head_deltas = build_base_deltas(changed_uv_mask & is_head_uv)
                body_deltas = build_base_deltas(changed_uv_mask & (~is_head_uv))

                morph_jobs = []
                if split_face_body and head_deltas and body_deltas:
                    morph_jobs.append((f"{clean_edit_id}_Head", f"{clean_edit_display} (Head)", "Head", head_deltas))
                    morph_jobs.append((f"{clean_edit_id}_Body", f"{clean_edit_display} (Body)", "Full Body", body_deltas))
                else:
                    all_deltas = build_base_deltas(changed_uv_mask)
                    region = "Head" if (head_deltas and not body_deltas) else ("Full Body" if body_deltas else "Head")
                    morph_jobs.append((clean_edit_id, clean_edit_display, region, all_deltas))

                for mid, mdisp, mreg, dlist in morph_jobs:
                    if not dlist:
                        continue
                    vmi_rel = f"{morphs_custom_rel_dir}/{mid}.vmi"
                    vmb_rel = f"{morphs_custom_rel_dir}/{mid}.vmb"
                    vmi_abs = os.path.join(morphs_custom_abs_dir, f"{mid}.vmi")
                    vmb_abs = os.path.join(morphs_custom_abs_dir, f"{mid}.vmb")
                    _write_vam_morph_files(vmi_abs, vmb_abs, mid, mdisp, mreg, dlist)
                    # Mirror copy inside return package for backup/portability
                    _write_vam_morph_files(
                        os.path.join(return_dir, "morphs", f"{mid}.vmi"),
                        os.path.join(return_dir, "morphs", f"{mid}.vmb"),
                        mid, mdisp, mreg, dlist,
                    )
                    manifest_out["morphs"].append({
                        "id": mid,
                        "displayName": mdisp,
                        "region": mreg,
                        "uid": vmi_rel,
                        "vmiPath": vmi_rel,
                        "vmbPath": vmb_rel,
                        "numDeltas": len(dlist),
                        "space": "base",
                        "value": 1.0,
                    })
                    total_sculpt_verts += len(dlist)
            else:
                # Legacy v1.0 fallback: export UV-space deltas; VaM C# plugin maps via dazMesh.uvVertToBaseVert!
                uv_deltas = []
                for uv_i in np.nonzero(changed_uv_mask)[0].tolist():
                    du = delta_u[uv_i]
                    uv_deltas.append((int(uv_i), float(du[0]), float(du[1]), float(du[2])))
                uv_bin_abs = os.path.join(return_dir, "morphs", f"{clean_edit_id}_uv.vmb")
                uv_vmi_abs = os.path.join(return_dir, "morphs", f"{clean_edit_id}_uv.vmi")
                _write_vam_morph_files(uv_vmi_abs, uv_bin_abs, clean_edit_id, clean_edit_display, "Head", uv_deltas)
                manifest_out["morphs"].append({
                    "id": clean_edit_id,
                    "displayName": clean_edit_display,
                    "region": "Head",
                    "uid": f"{morphs_custom_rel_dir}/{clean_edit_id}.vmi",
                    "vmiPath": f"Saves/PluginData/VaM2Blender_Return/{clean_edit_id}/morphs/{clean_edit_id}_uv.vmi",
                    "vmbPath": f"Saves/PluginData/VaM2Blender_Return/{clean_edit_id}/morphs/{clean_edit_id}_uv.vmb",
                    "numDeltas": len(uv_deltas),
                    "space": "uv",
                    "value": 1.0,
                })
                total_sculpt_verts += len(uv_deltas)

    # -------------------------------------------------------------------------
    # B. Export Modified / Painted / Replaced Textures & Material Colors
    # -------------------------------------------------------------------------
    saved_tex_count = 0
    saved_img_cache = {}  # bpy.Image -> rel_vam_path
    mod_img_cache = {}    # bpy.Image -> bool

    def is_img_mod_cached(img):
        if img not in mod_img_cache:
            mod_img_cache[img] = _is_image_modified(img)
        return mod_img_cache[img]

    def export_img_once(img, slot_tag):
        nonlocal saved_tex_count
        if img in saved_img_cache:
            return saved_img_cache[img]
        os.makedirs(tex_custom_abs_dir, exist_ok=True)
        fname = f"{sanitize_ascii_id(slot_tag)}_{ts}.png"
        abs_p = os.path.join(tex_custom_abs_dir, fname)
        rel_p = f"{tex_custom_rel_dir}/{fname}"
        _save_blender_image_png(img, abs_p)
        saved_img_cache[img] = rel_p
        saved_tex_count += 1
        return rel_p

    if export_textures or export_colors:
        # Auto-bake any live non-destructive Texture Studio adjustment nodes before scanning modified images
        if export_textures:
            try:
                from . import vam_textures
                for mat in body.data.materials:
                    if mat is not None:
                        for role_chk in ("diffuse", "decal"):
                            if vam_textures.get_material_adjust_params(mat, role=role_chk) is not None:
                                vam_textures.bake_material_adjust_to_image(mat, role=role_chk, sync_udim=True)
            except Exception:
                pass

        # 1) Body materials -> DAZCharacterTextureControl slots (Face/Torso/Limbs/Genitals) + Eye/Lash/Lip slots
        for mat in body.data.materials:
            if mat is None:
                continue
            raw_mname = (mat.get("vam_mat_name") or mat.name).split(".")[0].strip()
            low_mname = raw_mname.lower()
            info = _find_connected_images_in_material(mat)

            if export_textures:
                skin_reg = SKIN_REGION_BY_MAT.get(low_mname)
                for role, img in info["images"].items():
                    if not (force_export_all_textures or is_img_mod_cached(img)):
                        continue
                    url_key = VAM_SKIN_URL_MAP.get((skin_reg, role)) if skin_reg else None
                    if url_key:
                        if url_key not in manifest_out["skinTextures"]:
                            rel_p = export_img_once(img, f"{skin_reg}_{role}")
                            manifest_out["skinTextures"][url_key] = rel_p
                    else:
                        rel_p = export_img_once(img, f"body_{raw_mname}_{role}")
                        manifest_out["materialTextures"].append({
                            "category": "body",
                            "materialName": raw_mname,
                            "itemUid": "",
                            "role": role,
                            "textureUrl": rel_p,
                        })

            if export_colors and info["base_color_srgb"] is not None:
                orig_raw = mat.get("vam_orig_color_json")
                if orig_raw:
                    try:
                        orig_c = json.loads(orig_raw)
                        cur_c = info["base_color_srgb"]
                        if any(abs(float(orig_c[i]) - float(cur_c[i])) > 0.025 for i in range(3)):
                            manifest_out["materialColors"].append({
                                "category": "body",
                                "materialName": raw_mname,
                                "itemUid": "",
                                "color": [round(float(x), 4) for x in cur_c],
                            })
                    except Exception:
                        pass

        # 2) Clothing / Hair mesh materials attached to the same Armature
        arm = body.parent if (body.parent and body.parent.type == "ARMATURE") else None
        if arm is not None:
            for o in context.scene.objects:
                if o.type != "MESH" or o == body or o.parent != arm:
                    continue
                for mat in o.data.materials:
                    if mat is None:
                        continue
                    cat = mat.get("vam_category", "clothing")
                    raw_mname = (mat.get("vam_mat_name") or mat.name).split(".")[0].strip()
                    item_uid = mat.get("vam_item_uid", "")
                    info = _find_connected_images_in_material(mat)
                    if export_textures:
                        for role, img in info["images"].items():
                            if not (force_export_all_textures or is_img_mod_cached(img)):
                                continue
                            rel_p = export_img_once(img, f"{cat}_{raw_mname}_{role}")
                            manifest_out["materialTextures"].append({
                                "category": cat,
                                "materialName": raw_mname,
                                "itemUid": item_uid,
                                "role": role,
                                "textureUrl": rel_p,
                            })
                    if export_colors and info["base_color_srgb"] is not None:
                        orig_raw = mat.get("vam_orig_color_json")
                        if orig_raw:
                            try:
                                orig_c = json.loads(orig_raw)
                                cur_c = info["base_color_srgb"]
                                if any(abs(float(orig_c[i]) - float(cur_c[i])) > 0.025 for i in range(3)):
                                    manifest_out["materialColors"].append({
                                        "category": cat,
                                        "materialName": raw_mname,
                                        "itemUid": item_uid,
                                        "color": [round(float(x), 4) for x in cur_c],
                                    })
                            except Exception:
                                pass

    # -------------------------------------------------------------------------
    # C. Write return_manifest.json & latest.txt pointer
    # -------------------------------------------------------------------------
    ret_manifest_path = os.path.join(return_dir, "return_manifest.json")
    with open(ret_manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_out, f, ensure_ascii=False, indent=2)

    latest_ptr = os.path.join(vam_root, "Saves", "PluginData", "VaM2Blender_Return", "latest.txt")
    with open(latest_ptr, "w", encoding="utf-8") as f:
        f.write(clean_edit_id)

    return {
        "elapsed": time.perf_counter() - t0,
        "edit_id": clean_edit_id,
        "return_manifest": ret_manifest_path,
        "native_slider_updates": len(manifest_out["morphValueUpdates"]),
        "morph_count": len(manifest_out["morphs"]),
        "sculpt_verts": total_sculpt_verts,
        "skin_tex_count": len(manifest_out["skinTextures"]),
        "mat_tex_count": len(manifest_out["materialTextures"]),
        "color_count": len(manifest_out["materialColors"]),
        "saved_pngs": saved_tex_count,
    }
