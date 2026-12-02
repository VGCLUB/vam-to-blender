"""
VaM2Blender & UE v3.1 — Dedicated VaM-Fidelity LookDev & Shader Optimization Engine
===================================================================================
Closes the visual quality gap between Virt-A-Mate's custom Unity PBR shaders and
Blender 4.2-5.1 (EEVEE / Cycles):
  1. Perceptual gamma recovery for linear-blitted VaM _GlossTex / _SpecTex / _AlphaTex
     (prevents dead chalky matte skin & vanishing eyelash tips).
  2. Dual-lobe dewy skin shading: warm porcelain Subsurface Scattering + subtle Clearcoat
     micro-oil sheen + Fresnel grazing rim + calibrated skin roughness (0.28..0.56).
  3. Glossy moist lips (Clearcoat + fine roughness) instead of dry flat lipstick.
  4. Sparkling anime/realistic eyes: Fresnel watery Cornea catchlight + jewel-like
     luminous Iris + moist Sclera + crisp gamma-recovered Eyelashes.
  5. Silk/Cloth grazing Sheen & crisp Metallic jewelry ornaments.
  6. Silky anisotropic Kajiya-Kay hair sheen on Blender Hair Curves.
  7. One-click VaM Portrait Studio 3-Point Lighting + Color Management calibration.
"""

import math
import bpy
import numpy as np
from mathutils import Euler

from . import vam_roundtrip


def _set_input(node, names, value):
    for n in names:
        sock = node.inputs.get(n)
        if sock is not None and not sock.is_linked:
            try:
                sock.default_value = value
                return True
            except Exception:
                pass
    return False


def _get_input(node, names):
    for n in names:
        sock = node.inputs.get(n)
        if sock is not None:
            return sock
    return None


def _estimate_image_mean_rgb(img):
    """Fast subsampled RGB mean estimation (checks if a linear-blitted VaM map was gamma-crushed)."""
    if img is None or img.size[0] <= 0 or img.size[1] <= 0:
        return 0.5
    try:
        total = img.size[0] * img.size[1]
        if total > 262144:
            # Fast sample via numpy on full array (~12ms for 4K) — cached on image custom prop!
            cached = img.get("vam_cached_mean_luma")
            if cached is not None:
                return float(cached)
        px = np.empty(total * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        arr = px.reshape((total, 4))
        rgb = arr[:: max(1, total // 16384), :3]
        # Ignore pure-black UV background padding when estimating active texel mean
        luma = 0.299 * rgb[:, 0] + 0.587 * rgb[:, 1] + 0.114 * rgb[:, 2]
        nz = luma[luma > 0.004]
        val = float(np.mean(nz)) if len(nz) > 32 else float(np.mean(luma))
        img["vam_cached_mean_luma"] = val
        return val
    except Exception:
        return 0.5


def _insert_gamma_recovery_before(nt, src_sock, dst_sock, power_exp=0.46, tag_name="VaM_LookDev_Gamma"):
    """Insert a Math POWER node (x^power_exp) to recover perceptual midtones from linear-blitted maps."""
    # Remove any previous node with same tag
    for n in list(nt.nodes):
        if n.name == tag_name:
            nt.nodes.remove(n)
    pw = nt.nodes.new("ShaderNodeMath")
    pw.name = tag_name
    pw.operation = "POWER"
    pw.use_clamp = True
    pw.inputs[1].default_value = float(power_exp)
    pw.location = (src_sock.node.location.x + 170, src_sock.node.location.y)
    nt.links.new(src_sock, pw.inputs[0])
    nt.links.new(pw.outputs["Value"], dst_sock)
    return pw


def _classify_material_slot(mat, obj_role):
    name = (mat.get("vam_mat_name") or mat.name).split(".")[0].strip().lower()
    if any(k in name for k in ("eyemoisture", "cornea", "eyereflection", "tear")):
        return "eye_cornea"
    if "eyelash" in name or "lash" in name:
        return "eyelash"
    if "pupil" in name:
        return "pupil"
    if "iris" in name:
        return "iris"
    if "sclera" in name:
        return "sclera"
    if obj_role == "body" and "lip" in name:
        return "lips"
    if obj_role == "body" and any(k in name for k in ("teeth", "gum", "tongue", "innermouth", "nail")):
        return "body_other"
    if obj_role == "body":
        return "skin"
    if obj_role == "hair_curve" or "hairmat_" in mat.name.lower():
        return "hair_curve"
    if obj_role == "hair_mesh" or "scalp" in name:
        return "hair_scalp"
    if any(k in name for k in ("jinshu", "metal", "gold", "silver", "chrome", "shipin", "erzhui", "xianglian", "toushi")):
        return "metal"
    return "clothing"


def _upgrade_cornea_material(mat):
    """Build Fresnel-driven watery anime/realistic Cornea catchlight (crystal clear + crisp rim highlight)."""
    nt = mat.node_tree
    if nt is None:
        return
    name_low = (mat.get("vam_mat_name") or mat.name).split(".")[0].lower()
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (720, 0)
    tr = nodes.new("ShaderNodeBsdfTransparent")
    tr.location = (60, 140)

    # Keep Tear/EyeReflection ultra-subtle so they never cloud the eye
    if "eyereflection" in name_low or "tear" in name_low:
        gl = nodes.new("ShaderNodeBsdfGlossy")
        gl.location = (60, -80)
        gl.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        gl.inputs["Roughness"].default_value = 0.015
        mix_eye = nodes.new("ShaderNodeMixShader")
        mix_eye.location = (300, 40)
        mix_eye.inputs["Fac"].default_value = 0.03
        links.new(tr.outputs["BSDF"], mix_eye.inputs[1])
        links.new(gl.outputs["BSDF"], mix_eye.inputs[2])
    else:
        gl = nodes.new("ShaderNodeBsdfGlossy")
        gl.location = (60, -80)
        gl.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
        gl.inputs["Roughness"].default_value = 0.015

        lw = nodes.new("ShaderNodeLayerWeight")
        lw.location = (-220, 260)
        lw.inputs["Blend"].default_value = 0.14
        mr = nodes.new("ShaderNodeMapRange")
        mr.location = (20, 260)
        mr.clamp = True
        mr.inputs["To Min"].default_value = 0.045
        mr.inputs["To Max"].default_value = 0.34
        links.new(lw.outputs["Fresnel"], mr.inputs["Value"])

        mix_eye = nodes.new("ShaderNodeMixShader")
        mix_eye.location = (300, 40)
        links.new(mr.outputs["Result"], mix_eye.inputs["Fac"])
        links.new(tr.outputs["BSDF"], mix_eye.inputs[1])
        links.new(gl.outputs["BSDF"], mix_eye.inputs[2])

    lp = nodes.new("ShaderNodeLightPath")
    lp.location = (300, 260)
    mix_sh = nodes.new("ShaderNodeMixShader")
    mix_sh.location = (520, 40)
    links.new(lp.outputs["Is Shadow Ray"], mix_sh.inputs["Fac"])
    links.new(mix_eye.outputs["Shader"], mix_sh.inputs[1])
    links.new(tr.outputs["BSDF"], mix_sh.inputs[2])
    links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])

    if hasattr(mat, "surface_render_method"):
        try:
            mat.surface_render_method = "BLENDED"
        except Exception:
            pass


def upgrade_material_to_vam_lookdev(mat, obj_role="clothing"):
    """Upgrade a single Blender material in-place to VaM v3.1 LookDev quality."""
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return False

    kind = _classify_material_slot(mat, obj_role)
    if kind == "eye_cornea":
        _upgrade_cornea_material(mat)
        mat["vam_lookdev_v31"] = True
        return True

    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return False

    info = vam_roundtrip._find_connected_images_in_material(mat)
    imgs = info.get("images") or {}

    # Helper: locate connected image texture node for a BSDF input
    def find_img_node(sock, visited=None):
        if visited is None:
            visited = set()
        if sock is None or not sock.is_linked:
            return None
        for lk in sock.links:
            fn = lk.from_node
            if fn in visited:
                continue
            visited.add(fn)
            if fn.type == "TEX_IMAGE" and fn.image is not None:
                return fn
            for inp in fn.inputs:
                hit = find_img_node(inp, visited)
                if hit is not None:
                    return hit
        return None

    # 1. Calibrate Roughness / GlossTex (recover crushed linear-blitted VaM Gloss maps!)
    r_sock = bsdf.inputs.get("Roughness")
    gloss_node = find_img_node(r_sock)
    if kind == "skin":
        if gloss_node is not None:
            mean_g = _estimate_image_mean_rgb(gloss_node.image)
            # Rewire cleanly: Gloss -> (Power 0.48 if crushed) -> Invert -> MapRange(0.28..0.58) -> Roughness
            # Remove old intermediate invert/maprange if present cleanly by creating tagged LookDev chain
            for tag in ("VaM_LD_GlossPow", "VaM_LD_GlossInv", "VaM_LD_GlossMap"):
                old = nt.nodes.get(tag)
                if old:
                    nt.nodes.remove(old)
            src = gloss_node.outputs["Color"]
            if mean_g < 0.36:
                pw = nt.nodes.new("ShaderNodeMath")
                pw.name = "VaM_LD_GlossPow"
                pw.operation = "POWER"
                pw.use_clamp = True
                pw.inputs[1].default_value = 0.46
                pw.location = (gloss_node.location.x + 190, gloss_node.location.y)
                nt.links.new(src, pw.inputs[0])
                src = pw.outputs["Value"]
            inv = nt.nodes.new("ShaderNodeMath")
            inv.name = "VaM_LD_GlossInv"
            inv.operation = "SUBTRACT"
            inv.use_clamp = True
            inv.inputs[0].default_value = 1.0
            inv.location = (gloss_node.location.x + 350, gloss_node.location.y)
            nt.links.new(src, inv.inputs[1])
            mr = nt.nodes.new("ShaderNodeMapRange")
            mr.name = "VaM_LD_GlossMap"
            mr.clamp = True
            mr.inputs["To Min"].default_value = 0.28
            mr.inputs["To Max"].default_value = 0.56
            mr.location = (gloss_node.location.x + 510, gloss_node.location.y)
            nt.links.new(inv.outputs["Value"], mr.inputs["Value"])
            nt.links.new(mr.outputs["Result"], r_sock)
        else:
            _set_input(bsdf, ("Roughness",), 0.42)

        # Recover SpecTex so skin regains VaM's luminous micro-specular sheen
        s_sock = _get_input(bsdf, ("Specular IOR Level", "Specular"))
        spec_node = find_img_node(s_sock)
        if spec_node is not None and s_sock is not None:
            mean_s = _estimate_image_mean_rgb(spec_node.image)
            for tag in ("VaM_LD_SpecPow", "VaM_LD_SpecMap"):
                old = nt.nodes.get(tag)
                if old:
                    nt.nodes.remove(old)
            src = spec_node.outputs["Color"]
            if mean_s < 0.22:
                pw = nt.nodes.new("ShaderNodeMath")
                pw.name = "VaM_LD_SpecPow"
                pw.operation = "POWER"
                pw.use_clamp = True
                pw.inputs[1].default_value = 0.45
                pw.location = (spec_node.location.x + 190, spec_node.location.y)
                nt.links.new(src, pw.inputs[0])
                src = pw.outputs["Value"]
            mr_s = nt.nodes.new("ShaderNodeMapRange")
            mr_s.name = "VaM_LD_SpecMap"
            mr_s.clamp = True
            mr_s.inputs["To Min"].default_value = 0.26
            mr_s.inputs["To Max"].default_value = 0.54
            mr_s.location = (spec_node.location.x + 360, spec_node.location.y)
            nt.links.new(src, mr_s.inputs["Value"])
            nt.links.new(mr_s.outputs["Result"], s_sock)
        else:
            _set_input(bsdf, ("Specular IOR Level", "Specular"), 0.44)

        # Warm porcelain SSS + subtle dewy micro-coat + Fresnel grazing skin velvet sheen
        _set_input(bsdf, ("Subsurface Weight", "Subsurface"), 0.12)
        _set_input(bsdf, ("Subsurface Scale",), 0.004)
        _set_input(bsdf, ("Subsurface Radius",), (1.0, 0.42, 0.28))
        _set_input(bsdf, ("Coat Weight", "Clearcoat"), 0.08)
        _set_input(bsdf, ("Coat Roughness", "Clearcoat Roughness"), 0.24)
        _set_input(bsdf, ("Sheen Weight", "Sheen"), 0.08)
        _set_input(bsdf, ("Sheen Roughness",), 0.55)

        # Refine skin pore normal map strength so face stays silky smooth
        for n in nt.nodes:
            if n.type == "NORMAL_MAP":
                n.inputs["Strength"].default_value = min(float(n.inputs["Strength"].default_value), 0.55)

    elif kind == "lips":
        if gloss_node is not None:
            for tag in ("VaM_LD_GlossPow", "VaM_LD_GlossInv", "VaM_LD_GlossMap"):
                old = nt.nodes.get(tag)
                if old:
                    nt.nodes.remove(old)
            pw = nt.nodes.new("ShaderNodeMath")
            pw.name = "VaM_LD_GlossPow"
            pw.operation = "POWER"
            pw.use_clamp = True
            pw.inputs[1].default_value = 0.46
            pw.location = (gloss_node.location.x + 190, gloss_node.location.y)
            nt.links.new(gloss_node.outputs["Color"], pw.inputs[0])
            inv = nt.nodes.new("ShaderNodeMath")
            inv.name = "VaM_LD_GlossInv"
            inv.operation = "SUBTRACT"
            inv.use_clamp = True
            inv.inputs[0].default_value = 1.0
            inv.location = (gloss_node.location.x + 350, gloss_node.location.y)
            nt.links.new(pw.outputs["Value"], inv.inputs[1])
            mr = nt.nodes.new("ShaderNodeMapRange")
            mr.name = "VaM_LD_GlossMap"
            mr.clamp = True
            mr.inputs["To Min"].default_value = 0.16
            mr.inputs["To Max"].default_value = 0.36
            mr.location = (gloss_node.location.x + 510, gloss_node.location.y)
            nt.links.new(inv.outputs["Value"], mr.inputs["Value"])
            nt.links.new(mr.outputs["Result"], r_sock)
        else:
            _set_input(bsdf, ("Roughness",), 0.24)

        _set_input(bsdf, ("Specular IOR Level", "Specular"), 0.55)
        _set_input(bsdf, ("Coat Weight", "Clearcoat"), 0.48)
        _set_input(bsdf, ("Coat Roughness", "Clearcoat Roughness"), 0.08)
        _set_input(bsdf, ("Subsurface Weight", "Subsurface"), 0.06)
        _set_input(bsdf, ("Subsurface Scale",), 0.004)

    elif kind == "iris":
        _set_input(bsdf, ("Roughness",), 0.28)
        _set_input(bsdf, ("Specular IOR Level", "Specular"), 0.20)
        _set_input(bsdf, ("Coat Weight", "Clearcoat"), 0.20)
        _set_input(bsdf, ("Coat Roughness", "Clearcoat Roughness"), 0.05)
        # Subtle iris inner glow so eyes stay crystal-clear & jewel-like even in shadow
        bc_sock = bsdf.inputs.get("Base Color")
        em_sock = _get_input(bsdf, ("Emission Color", "Emission"))
        if bc_sock is not None and bc_sock.is_linked and em_sock is not None:
            nt.links.new(bc_sock.links[0].from_socket, em_sock)
            _set_input(bsdf, ("Emission Strength",), 0.05)

    elif kind == "pupil":
        _set_input(bsdf, ("Base Color",), (0.004, 0.004, 0.004, 1.0))
        _set_input(bsdf, ("Roughness",), 0.90)
        _set_input(bsdf, ("Specular IOR Level", "Specular"), 0.0)

    elif kind == "sclera":
        _set_input(bsdf, ("Roughness",), 0.14)
        _set_input(bsdf, ("Specular IOR Level", "Specular"), 0.55)
        _set_input(bsdf, ("Coat Weight", "Clearcoat"), 0.40)
        _set_input(bsdf, ("Coat Roughness", "Clearcoat Roughness"), 0.04)

    elif kind == "eyelash":
        _set_input(bsdf, ("Base Color",), (0.015, 0.012, 0.015, 1.0))
        _set_input(bsdf, ("Roughness",), 0.52)
        _set_input(bsdf, ("Specular IOR Level", "Specular"), 0.15)
        a_sock = bsdf.inputs.get("Alpha")
        a_node = find_img_node(a_sock)
        if a_node is not None and a_sock is not None:
            mean_a = _estimate_image_mean_rgb(a_node.image)
            if mean_a < 0.28:
                _insert_gamma_recovery_before(nt, a_node.outputs["Color"], a_sock, power_exp=0.45, tag_name="VaM_LD_LashAlphaPow")

    elif kind == "hair_curve":
        _set_input(bsdf, ("Roughness",), 0.34)
        _set_input(bsdf, ("Specular IOR Level", "Specular"), 0.34)
        _set_input(bsdf, ("Anisotropic",), 0.65)
        _set_input(bsdf, ("Coat Weight", "Clearcoat"), 0.18)
        _set_input(bsdf, ("Coat Roughness", "Clearcoat Roughness"), 0.22)
        _set_input(bsdf, ("Sheen Weight", "Sheen"), 0.05)

    elif kind == "metal":
        _set_input(bsdf, ("Metallic",), 0.72)
        _set_input(bsdf, ("Roughness",), 0.22)
        _set_input(bsdf, ("Specular IOR Level", "Specular"), 0.70)
        _set_input(bsdf, ("Coat Weight", "Clearcoat"), 0.28)
        _set_input(bsdf, ("Coat Roughness", "Clearcoat Roughness"), 0.08)

    elif kind == "clothing":
        if not r_sock.is_linked:
            cur_r = float(r_sock.default_value)
            _set_input(bsdf, ("Roughness",), max(0.36, min(0.68, cur_r)))
        _set_input(bsdf, ("Specular IOR Level", "Specular"), 0.38)
        _set_input(bsdf, ("Sheen Weight", "Sheen"), 0.28)
        _set_input(bsdf, ("Sheen Roughness",), 0.42)
        for n in nt.nodes:
            if n.type == "NORMAL_MAP":
                n.inputs["Strength"].default_value = max(0.65, min(1.0, float(n.inputs["Strength"].default_value)))

    mat["vam_lookdev_v31"] = True
    return True


def setup_vam_portrait_studio(context, add_lights=True):
    """Configure Khronos PBR Neutral color management, EEVEE SSS quality, and optional 3-point VaM Portrait lights."""
    scene = context.scene
    try:
        scene.view_settings.view_transform = "Khronos PBR Neutral"
        scene.view_settings.look = "None"
        scene.view_settings.exposure = -0.18
    except Exception:
        try:
            scene.view_settings.view_transform = "AgX"
        except Exception:
            pass

    if hasattr(scene, "eevee"):
        for prop, val in (
            ("use_raytracing", True),
            ("taa_render_samples", 32),
            ("taa_samples", 16),
        ):
            if hasattr(scene.eevee, prop):
                try:
                    setattr(scene.eevee, prop, val)
                except Exception:
                    pass

    if not add_lights:
        return 0

    # Ensure World has a soft studio dark-neutral ambient fill so eyes/hair/metal reflect cleanly
    if scene.world is None:
        scene.world = bpy.data.worlds.new("VaM_Studio_World")
    try:
        scene.world.use_nodes = True
        bg = next((n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND"), None)
        if bg is not None:
            col = bg.inputs["Color"].default_value
            if (col[0] + col[1] + col[2]) < 0.03 or float(bg.inputs["Strength"].default_value) < 0.05:
                bg.inputs["Color"].default_value = (0.045, 0.050, 0.062, 1.0)
                bg.inputs["Strength"].default_value = 0.65
    except Exception:
        pass

    # Create or update dedicated VaM_LookDev_Studio collection so lights never clutter user's scene
    col_name = "VaM_LookDev_Studio"
    col = bpy.data.collections.get(col_name)
    if col is None:
        col = bpy.data.collections.new(col_name)
        scene.collection.children.link(col)

    light_specs = [
        ("VaM_KeyLight", (1.25, -1.65, 2.05), (66, 0, 34), 78.0, 1.45, (1.0, 0.96, 0.93)),
        ("VaM_FillLight", (-1.45, -1.35, 1.55), (76, 0, -44), 32.0, 2.00, (0.86, 0.93, 1.0)),
        ("VaM_RimLight", (0.15, 1.45, 2.15), (114, 0, 176), 88.0, 1.20, (0.86, 0.92, 1.0)),
    ]
    created = 0
    for lname, loc, rot_deg, energy, size, color in light_specs:
        lo = bpy.data.objects.get(lname)
        if lo is None:
            ld = bpy.data.lights.new(lname, type="AREA")
            lo = bpy.data.objects.new(lname, ld)
            col.objects.link(lo)
            created += 1
        lo.data.energy = energy
        lo.data.size = size
        lo.data.color = color
        lo.location = loc
        lo.rotation_euler = Euler([math.radians(a) for a in rot_deg], "XYZ")

    return created


def upgrade_character_lookdev(context, setup_studio=False):
    """Upgrade every material on the active VaM character (Body, Clothing, Hair) to v3.1 VaM LookDev."""
    body = vam_roundtrip.find_vam_body_object(context)
    if body is None:
        return 0
    arm = body.parent if (body.parent and body.parent.type == "ARMATURE") else None

    upgraded = set()
    targets = [(body, "body")]
    for obj in context.scene.objects:
        if obj == body or obj == arm:
            continue
        if arm is not None and obj.parent != arm and obj.parent != body:
            continue
        if obj.type == "MESH":
            low = obj.name.lower()
            cat = str(obj.get("vam_category", "")).lower()
            role = "hair_mesh" if (cat == "hair_mesh" or "hair" in low or "scalp" in low) else "clothing"
            targets.append((obj, role))
        elif obj.type in ("CURVES", "CURVE"):
            targets.append((obj, "hair_curve"))

    for obj, role in targets:
        if not getattr(obj.data, "materials", None):
            continue
        for mat in obj.data.materials:
            if mat is None or mat.as_pointer() in upgraded:
                continue
            if upgrade_material_to_vam_lookdev(mat, obj_role=role):
                upgraded.add(mat.as_pointer())

    if setup_studio:
        setup_vam_portrait_studio(context, add_lights=True)

    return len(upgraded)
