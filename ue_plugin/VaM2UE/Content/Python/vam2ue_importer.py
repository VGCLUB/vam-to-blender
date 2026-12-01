"""
VaM2UE v3.0 — Unified Modular Character Importer (VaM Direct GLB & Blender FBX/GLB)
===================================================================================
Consumes ue_manifest.json v3 produced by either:
- VaM2BlenderExporter.cs (Direct VaM -> UE5 modular GLB 2.0)
- Blender VaM2Blender v3.0 Add-on (Blender -> UE5 modular FBX/GLB + optional Groom)
"""

import json
import os
import unreal

import vam2ue_blueprint
import vam2ue_materials
import vam2ue_rigging

AT = unreal.AssetToolsHelpers.get_asset_tools()
EAL = unreal.EditorAssetLibrary


def _build_fbx_import_options(is_primary, shared_skeleton=None, import_morphs=True):
    opts = unreal.FbxImportUI()
    opts.set_editor_property("import_mesh", True)
    opts.set_editor_property("import_as_skeletal", True)
    opts.set_editor_property("import_animations", False)
    opts.set_editor_property("import_materials", False)
    opts.set_editor_property("import_textures", False)
    opts.set_editor_property("create_physics_asset", bool(is_primary))
    opts.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_SKELETAL_MESH)
    if shared_skeleton is not None:
        opts.set_editor_property("skeleton", shared_skeleton)

    sdata = opts.skeletal_mesh_import_data
    sdata.set_editor_property("import_morph_targets", bool(import_morphs))
    sdata.set_editor_property("update_skeleton_reference_pose", False)
    sdata.set_editor_property("convert_scene", True)
    sdata.set_editor_property("convert_scene_unit", True)
    return opts


def _import_skeletal_part(mesh_abs_path, dest_dir, asset_name, is_primary, shared_skeleton=None, import_morphs=True):
    """Import one modular FBX or GLB SkeletalMesh part and return (SkeletalMesh, Skeleton)."""
    ext = os.path.splitext(mesh_abs_path)[1].lower()
    task = unreal.AssetImportTask()
    task.set_editor_property("automated", True)
    task.set_editor_property("filename", mesh_abs_path)
    task.set_editor_property("destination_path", dest_dir)
    task.set_editor_property("destination_name", asset_name)
    task.set_editor_property("replace_existing", True)
    task.set_editor_property("save", False)

    if ext == ".fbx":
        task.set_editor_property("options", _build_fbx_import_options(is_primary, shared_skeleton, import_morphs))
    elif ext in (".glb", ".gltf"):
        # Configure Interchange glTF pipeline if exposed in UE 5.3-5.8, otherwise automated Interchange defaults
        try:
            if hasattr(unreal, "InterchangeGenericAssetsPipeline"):
                pass  # UE 5.4-5.8 Interchange auto-imports glTF skins + morph targets cleanly
        except Exception:
            pass

    AT.import_asset_tasks([task])

    # Locate imported SkeletalMesh (Interchange may place it directly at dest_dir/asset_name or with a suffix)
    skel_mesh = None
    imported_paths = list(task.get_editor_property("imported_object_paths") or [])
    for p in imported_paths:
        obj = unreal.load_asset(p)
        if isinstance(obj, unreal.SkeletalMesh):
            skel_mesh = obj
            break

    if skel_mesh is None:
        candidate = f"{dest_dir}/{asset_name}"
        if EAL.does_asset_exist(candidate):
            obj = unreal.load_asset(candidate)
            if isinstance(obj, unreal.SkeletalMesh):
                skel_mesh = obj

    if skel_mesh is None:
        for ap in EAL.list_assets(dest_dir, recursive=False, include_folder=False):
            obj = unreal.load_asset(ap)
            if isinstance(obj, unreal.SkeletalMesh) and asset_name.lower() in obj.get_name().lower():
                skel_mesh = obj
                break

    if skel_mesh is None:
        return None, None

    # For GLB parts imported via Interchange, bind shared canonical Skeleton if supported
    if shared_skeleton is not None:
        try:
            cur_skel = skel_mesh.get_editor_property("skeleton")
            if cur_skel != shared_skeleton and hasattr(skel_mesh, "set_skeleton"):
                skel_mesh.set_skeleton(shared_skeleton)
                try:
                    skel_mesh.modify()
                except Exception:
                    pass
        except Exception:
            pass

    skel = skel_mesh.get_editor_property("skeleton")
    return skel_mesh, skel


def _import_groom_part(abc_abs_path, dest_hair_dir, asset_name, body_skel_mesh):
    """Optionally import Alembic Groom (.abc) and create GroomBindingAsset if HairStrands is enabled."""
    if not os.path.isfile(abc_abs_path) or not hasattr(unreal, "GroomAsset"):
        return None, None
    try:
        task = unreal.AssetImportTask()
        task.set_editor_property("automated", True)
        task.set_editor_property("filename", abc_abs_path)
        task.set_editor_property("destination_path", dest_hair_dir)
        task.set_editor_property("destination_name", asset_name)
        task.set_editor_property("replace_existing", True)
        task.set_editor_property("save", False)
        if hasattr(unreal, "GroomImportOptions"):
            g_opts = unreal.GroomImportOptions()
            task.set_editor_property("options", g_opts)
        AT.import_asset_tasks([task])

        groom_asset = None
        for p in list(task.get_editor_property("imported_object_paths") or []):
            obj = unreal.load_asset(p)
            if isinstance(obj, unreal.GroomAsset):
                groom_asset = obj
                break
        if groom_asset is None:
            return None, None

        binding = None
        if body_skel_mesh is not None and hasattr(unreal, "GroomBlueprintLibrary"):
            try:
                binding = unreal.GroomBlueprintLibrary.create_new_groom_binding_asset(
                    f"{dest_hair_dir}/{asset_name}_Binding",
                    groom_asset,
                    body_skel_mesh,
                    100,
                    body_skel_mesh,
                )
            except Exception as exc:
                unreal.log_warning(f"[VaM2UE] Groom binding note ({asset_name}): {exc}")
        return groom_asset, binding
    except Exception as exc:
        unreal.log_warning(f"[VaM2UE] Groom import skipped ({asset_name}): {exc}")
        return None, None


def import_character(manifest_path, dest_root="/Game/VaMCharacters"):
    """Full modular one-click UE5 import pipeline from ue_manifest.json."""
    manifest_path = os.path.abspath(manifest_path)
    if os.path.isdir(manifest_path):
        manifest_path = os.path.join(manifest_path, "ue_manifest.json")
    if not os.path.isfile(manifest_path):
        raise FileNotFoundError(f"ue_manifest.json not found: {manifest_path}")

    bundle_dir = os.path.dirname(manifest_path)
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    if manifest.get("format") != "VaM2UE":
        raise ValueError("Invalid ue_manifest.json (expected format='VaM2UE').")

    char_name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in str(manifest.get("characterName") or "VaMChar"))
    char_dir = f"{dest_root.rstrip('/')}/{char_name}"
    mesh_dir = f"{char_dir}/Meshes"
    tex_dir = f"{char_dir}/Textures"
    mat_dir = f"{char_dir}/Materials"
    rig_dir = f"{char_dir}/Rig"
    hair_dir = f"{char_dir}/Hair"

    unreal.log(f"[VaM2UE] Importing [{char_name}] (source={manifest.get('source')}) -> {char_dir}")

    # 1. Master Materials & Textures & Material Instances
    masters = vam2ue_materials.ensure_master_materials()
    imported_textures = vam2ue_materials.import_textures(manifest, bundle_dir, tex_dir)
    mat_instances = vam2ue_materials.create_material_instances(manifest, masters, imported_textures, mat_dir)

    # 2. Import Primary Body First -> establishes canonical shared Skeleton
    parts = manifest.get("parts") or []
    body_part = next((p for p in parts if p.get("isPrimarySkeleton") or p.get("role") == "body"), None)
    if body_part is None:
        raise ValueError("ue_manifest.json has no primary Body part.")

    body_file = os.path.normpath(os.path.join(bundle_dir, body_part["file"]))
    if not os.path.isfile(body_file):
        raise FileNotFoundError(f"Primary Body mesh missing: {body_file}")

    body_mesh, shared_skeleton = _import_skeletal_part(
        body_file, mesh_dir, f"SK_{char_name}_Body", is_primary=True, shared_skeleton=None, import_morphs=True
    )
    if body_mesh is None:
        raise RuntimeError(f"UE failed to import primary Body SkeletalMesh from {body_file}")

    vam2ue_materials.assign_materials_to_skeletal_mesh(
        body_mesh, body_part.get("materialSlots") or [], mat_instances
    )

    # 3. Import Modular Clothing & Hair Parts sharing canonical Skeleton
    child_parts = []
    groom_bindings = []

    for part in parts:
        if part is body_part:
            continue
        role = str(part.get("role") or "clothing")
        pid = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in str(part.get("id") or part.get("name") or "Part"))
        rel_mesh = part.get("file") or ""
        if rel_mesh:
            p_abs = os.path.normpath(os.path.join(bundle_dir, rel_mesh))
            if os.path.isfile(p_abs):
                sm, _ = _import_skeletal_part(
                    p_abs,
                    mesh_dir,
                    f"SK_{char_name}_{pid}",
                    is_primary=False,
                    shared_skeleton=shared_skeleton,
                    import_morphs=False,
                )
                if sm is not None:
                    vam2ue_materials.assign_materials_to_skeletal_mesh(
                        sm, part.get("materialSlots") or [], mat_instances
                    )
                    child_parts.append((pid, role, sm))

        rel_groom = part.get("groomFile") or ""
        if rel_groom:
            g_abs = os.path.normpath(os.path.join(bundle_dir, rel_groom))
            g_asset, g_bind = _import_groom_part(g_abs, hair_dir, f"Groom_{char_name}_{pid}", body_mesh)
            if g_asset is not None:
                groom_bindings.append((pid, g_asset, g_bind))

    # 4. Auto-assemble Modular Blueprint BP_<CharName>
    bp_asset = vam2ue_blueprint.create_modular_character_blueprint(
        char_name, body_mesh, child_parts, groom_bindings, char_dir
    )

    # 5. Auto-create Genesis 2 IK Rig (+ UE5 Mannequin Retargeter if present) & verify ARKit 52
    ik_rig = vam2ue_rigging.create_genesis2_ik_rig(char_name, body_mesh, rig_dir)
    retargeter = vam2ue_rigging.try_create_ue5_mannequin_retargeter(char_name, ik_rig, rig_dir)
    arkit_report = vam2ue_rigging.inspect_arkit52_morph_targets(body_mesh)

    # 6. Save all generated assets cleanly
    try:
        EAL.save_directory(char_dir, only_if_is_dirty=False, recursive=True)
    except Exception as exc:
        unreal.log_warning(f"[VaM2UE] Directory save note: {exc}")

    result = {
        "character": char_name,
        "source": manifest.get("source", ""),
        "content_dir": char_dir,
        "body_mesh": body_mesh.get_path_name(),
        "skeleton": shared_skeleton.get_path_name() if shared_skeleton else "",
        "modular_parts_count": 1 + len(child_parts),
        "groom_count": len(groom_bindings),
        "materials_count": len(mat_instances),
        "textures_count": len(imported_textures),
        "blueprint": bp_asset.get_path_name() if bp_asset else "",
        "ik_rig": ik_rig.get_path_name() if ik_rig else "",
        "retargeter": retargeter.get_path_name() if retargeter else "",
        "morph_targets_total": arkit_report["total_morphs"],
        "arkit52_ready": arkit_report["arkit_count"],
    }
    unreal.log(f"[VaM2UE] IMPORT COMPLETE: {json.dumps(result, ensure_ascii=False)}")
    return result
