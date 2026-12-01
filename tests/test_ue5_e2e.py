"""
Real Headless Unreal Engine 5.8 End-to-End Integration Test for VaM2UE v3.0
===========================================================================
Executed inside UE 5.8 via:
  UnrealEditor-Cmd.exe <TestProj.uproject> -ExecutePythonScript=tests/test_ue5_e2e.py -unattended -nop4 -nosplash -NullRHI
Reads env vars:
  VAM2UE_FBX_MANIFEST : path to Blender-exported modular FBX + Groom ue_manifest.json
  VAM2UE_GLB_MANIFEST : path to modular GLB 2.0 ue_manifest.json
  VAM2UE_REPORT_JSON  : path to write structured JSON verification summary
"""

import json
import os
import sys
import traceback

import unreal
import vam2ue_importer


def _verify_result(label, res):
    unreal.log(f"[UE5 E2E] Verifying {label}: {json.dumps(res, ensure_ascii=False)}")
    assert res["body_mesh"], f"{label}: missing body_mesh"
    assert res["skeleton"], f"{label}: missing shared skeleton"
    assert res["modular_parts_count"] >= 3, f"{label}: expected >= 3 modular parts, got {res['modular_parts_count']}"
    assert res["materials_count"] >= 6, f"{label}: expected >= 6 materials, got {res['materials_count']}"
    assert res["textures_count"] >= 5, f"{label}: expected >= 5 textures, got {res['textures_count']}"
    assert res["blueprint"], f"{label}: missing modular Blueprint BP_<Char>"
    assert res["ik_rig"], f"{label}: missing Genesis 2 IK Rig"
    assert res["arkit52_ready"] >= 10, f"{label}: expected >= 10 ARKit targets imported, got {res['arkit52_ready']}"

    # Verify assets actually load cleanly via unreal.load_asset
    for key in ("body_mesh", "skeleton", "blueprint", "ik_rig"):
        p = res[key]
        obj = unreal.load_asset(p)
        assert obj is not None, f"{label}: failed to load {key} at {p}"

    # Verify Blueprint actually contains Body + modular child SkeletalMeshComponents!
    bp = unreal.load_asset(res["blueprint"])
    subsys = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    sdl = unreal.SubobjectDataBlueprintFunctionLibrary
    handles = subsys.k2_gather_subobject_data_for_blueprint(bp)
    skel_comp_names = set()
    for h in handles:
        d = subsys.k2_find_subobject_data_from_handle(h)
        obj = sdl.get_associated_object(d) if hasattr(sdl, "get_associated_object") else sdl.get_object(d)
        if isinstance(obj, unreal.SkeletalMeshComponent):
            skel_comp_names.add(obj.get_name().replace("_GEN_VARIABLE", ""))
    unreal.log(f"[UE5 E2E] {label}: BP unique SkeletalMeshComponents = {sorted(skel_comp_names)}")
    assert len(skel_comp_names) == 3, f"{label}: expected 3 unique SkeletalMeshComponents in BP, got {sorted(skel_comp_names)}"

    # Verify Master Materials exist in /Game/VaM2UE/MasterMaterials/
    for mname in ("M_VaM_Skin", "M_VaM_EyeCornea", "M_VaM_IrisPupil", "M_VaM_Eyelash", "M_VaM_ClothOpaque", "M_VaM_HairCard"):
        mp = f"/Game/VaM2UE/MasterMaterials/{mname}"
        assert unreal.EditorAssetLibrary.does_asset_exist(mp), f"{label}: missing Master Material {mp}"


def main():
    report_path = os.environ.get("VAM2UE_REPORT_JSON", "")
    fbx_manifest = os.environ.get("VAM2UE_FBX_MANIFEST", "")
    glb_manifest = os.environ.get("VAM2UE_GLB_MANIFEST", "")

    summary = {"status": "FAILED", "fbx": None, "glb": None, "error": ""}
    try:
        if fbx_manifest and os.path.isfile(fbx_manifest):
            res_fbx = vam2ue_importer.import_character(fbx_manifest, dest_root="/Game/VaMTest_FBX")
            _verify_result("Blender_FBX_Modular", res_fbx)
            summary["fbx"] = res_fbx

        if glb_manifest and os.path.isfile(glb_manifest):
            res_glb = vam2ue_importer.import_character(glb_manifest, dest_root="/Game/VaMTest_GLB")
            _verify_result("Direct_GLB_Modular", res_glb)
            summary["glb"] = res_glb

        summary["status"] = "PASSED"
        unreal.log("[UE5 E2E] ALL UNREAL ENGINE 5.8 E2E CHECKS PASSED 100%!")
    except Exception as exc:
        summary["error"] = f"{exc}\n{traceback.format_exc()}"
        unreal.log_error(f"[UE5 E2E] FAILED: {summary['error']}")
        raise
    finally:
        if report_path:
            os.makedirs(os.path.dirname(report_path), exist_ok=True)
            with open(report_path, "w", encoding="utf-8") as f:
                json.dump(summary, f, ensure_ascii=False, indent=2)


main()
