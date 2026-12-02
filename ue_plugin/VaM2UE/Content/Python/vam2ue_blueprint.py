"""
VaM2UE v3.0 — Modular Actor Blueprint Auto-Assembler (BP_<CharName>)
====================================================================
Builds a ready-to-drag Unreal Engine Actor Blueprint with:
- Root SkeletalMeshComponent (`Body`) set to SK_<Char>_Body
- Child SkeletalMeshComponents for each modular Clothing & Hair Card part
- Optional GroomComponent attached to Body when HairStrands Groom was imported
- Automatic LeaderPoseComponent synchronization on the CDO / component hierarchy
  so UE5 animations and games drive every outfit & hair part cleanly while allowing
  free outfit toggling / swapping inside UE!
"""

import unreal

AT = unreal.AssetToolsHelpers.get_asset_tools()
EAL = unreal.EditorAssetLibrary


def _safe_set_skeletal_mesh(comp, skel_mesh):
    for prop in ("skeletal_mesh_asset", "skeletal_mesh"):
        try:
            comp.set_editor_property(prop, skel_mesh)
            return True
        except Exception:
            continue
    try:
        comp.set_skeletal_mesh_asset(skel_mesh)
        return True
    except Exception:
        return False


def create_modular_character_blueprint(char_name, body_mesh, child_parts, groom_bindings, dest_dir):
    """Create BP_<char_name> in dest_dir assembling Body + modular Clothing/Hair + optional Groom.

    child_parts: list of (part_name, role, SkeletalMesh)
    groom_bindings: list of (part_name, GroomAsset, GroomBindingAsset)
    """
    if body_mesh is None:
        return None

    bp_name = f"BP_{char_name}"
    bp_path = f"{dest_dir}/{bp_name}"

    # Recreate cleanly on re-import so old/duplicate modular subobjects never accumulate
    if EAL.does_asset_exist(bp_path):
        try:
            EAL.delete_asset(bp_path)
        except Exception:
            pass

    if EAL.does_asset_exist(bp_path):
        bp = unreal.load_asset(bp_path)
    else:
        factory = unreal.BlueprintFactory()
        factory.set_editor_property("parent_class", unreal.Actor)
        bp = AT.create_asset(bp_name, dest_dir, unreal.Blueprint, factory)
    if bp is None:
        unreal.log_warning(f"[VaM2UE] Could not create or load Blueprint: {bp_path}")
        return None

    try:
        subsys = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
        sdl = unreal.SubobjectDataBlueprintFunctionLibrary
        handles = subsys.k2_gather_subobject_data_for_blueprint(bp)
        root_handle = handles[0] if handles else None

        def _get_obj(data):
            if hasattr(sdl, "get_associated_object"):
                return sdl.get_associated_object(data)
            return sdl.get_object(data)

        # Check for existing subobjects by display name so re-importing updates in place cleanly!
        existing_by_name = {}
        for h in handles:
            d = subsys.k2_find_subobject_data_from_handle(h)
            obj = _get_obj(d)
            if obj is not None:
                disp = str(sdl.get_display_name(d)) if hasattr(sdl, "get_display_name") else ""
                for key in (disp, obj.get_name().replace("_GEN_VARIABLE", "")):
                    if key:
                        existing_by_name[key] = (h, obj)

        # 1. Ensure Body SkeletalMeshComponent exists under DefaultSceneRoot
        if "Body" in existing_by_name:
            body_handle, body_comp = existing_by_name["Body"]
        else:
            body_params = unreal.AddNewSubobjectParams(
                parent_handle=root_handle,
                new_class=unreal.SkeletalMeshComponent,
                blueprint_context=bp,
            )
            body_handle, fail_reason = subsys.add_new_subobject(body_params)
            if not body_handle or not sdl.is_handle_valid(body_handle):
                unreal.log_warning(f"[VaM2UE] Add Body subobject failed: {fail_reason}")
                return bp
            subsys.rename_subobject(body_handle, unreal.Text("Body"))
            body_data = subsys.k2_find_subobject_data_from_handle(body_handle)
            body_comp = _get_obj(body_data)

        if body_comp is not None:
            _safe_set_skeletal_mesh(body_comp, body_mesh)

        # 2. Ensure each modular Clothing & Hair Card SkeletalMeshComponent exists as child of Body
        for pname, role, sm in child_parts:
            if sm is None:
                continue
            safe_comp_name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in pname) or "Part"
            if safe_comp_name in existing_by_name:
                c_handle, c_comp = existing_by_name[safe_comp_name]
            else:
                c_params = unreal.AddNewSubobjectParams(
                    parent_handle=body_handle,
                    new_class=unreal.SkeletalMeshComponent,
                    blueprint_context=bp,
                )
                c_handle, c_fail = subsys.add_new_subobject(c_params)
                if not c_handle or not sdl.is_handle_valid(c_handle):
                    unreal.log_warning(f"[VaM2UE] Add part subobject ({pname}) failed: {c_fail}")
                    continue
                subsys.rename_subobject(c_handle, unreal.Text(safe_comp_name))
                c_data = subsys.k2_find_subobject_data_from_handle(c_handle)
                c_comp = _get_obj(c_data)

            if c_comp is not None:
                _safe_set_skeletal_mesh(c_comp, sm)
                if body_comp is not None:
                    try:
                        c_comp.set_leader_pose_component(body_comp)
                    except Exception:
                        try:
                            c_comp.set_master_pose_component(body_comp)
                        except Exception:
                            pass

        # 3. Optional GroomComponents attached to Body
        if groom_bindings and hasattr(unreal, "GroomComponent"):
            for gname, g_asset, g_binding in groom_bindings:
                if g_asset is None:
                    continue
                g_comp_name = f"Groom_{gname}"
                if g_comp_name in existing_by_name:
                    g_handle, g_comp = existing_by_name[g_comp_name]
                else:
                    g_params = unreal.AddNewSubobjectParams(
                        parent_handle=body_handle,
                        new_class=unreal.GroomComponent,
                        blueprint_context=bp,
                    )
                    g_handle, _ = subsys.add_new_subobject(g_params)
                    if not (g_handle and sdl.is_handle_valid(g_handle)):
                        continue
                    subsys.rename_subobject(g_handle, unreal.Text(g_comp_name))
                    g_data = subsys.k2_find_subobject_data_from_handle(g_handle)
                    g_comp = _get_obj(g_data)
                if g_comp is not None:
                    try:
                        g_comp.set_groom_asset(g_asset)
                        if g_binding is not None:
                            g_comp.set_binding_asset(g_binding)
                    except Exception:
                        pass

        # Compile Blueprint cleanly
        try:
            unreal.BlueprintEditorLibrary.compile_blueprint(bp)
        except Exception:
            pass
        EAL.save_asset(bp_path, only_if_is_dirty=False)
        unreal.log(f"[VaM2UE] Created modular Blueprint {bp_path} (Body + {len(child_parts)} modular parts)")
    except Exception as exc:
        unreal.log_warning(f"[VaM2UE] Blueprint assembly warning: {exc}")

    return bp
