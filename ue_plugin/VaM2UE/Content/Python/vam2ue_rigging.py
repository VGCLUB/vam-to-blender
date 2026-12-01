"""
VaM2UE v3.0 — Auto Genesis 2 IK Rig, UE5 Mannequin Retargeter & ARKit 52 Verification
=====================================================================================
Automatically creates IK_VaM_<Char> with standard UE5 retarget chains mapped to Genesis 2
bone names, builds RTG_UE5Manny_To_VaM_<Char> if UE5's IK_Mannequin exists in the project,
and verifies imported Apple ARKit 52 Morph Targets for Live Link Face.
"""

import unreal

AT = unreal.AssetToolsHelpers.get_asset_tools()
EAL = unreal.EditorAssetLibrary

ARKIT_52_SET = {
    "eyeBlinkLeft", "eyeBlinkRight",
    "eyeLookDownLeft", "eyeLookDownRight",
    "eyeLookInLeft", "eyeLookInRight",
    "eyeLookOutLeft", "eyeLookOutRight",
    "eyeLookUpLeft", "eyeLookUpRight",
    "eyeSquintLeft", "eyeSquintRight",
    "eyeWideLeft", "eyeWideRight",
    "jawForward", "jawLeft", "jawRight", "jawOpen",
    "mouthClose", "mouthFunnel", "mouthPucker",
    "mouthLeft", "mouthRight",
    "mouthSmileLeft", "mouthSmileRight",
    "mouthFrownLeft", "mouthFrownRight",
    "mouthDimpleLeft", "mouthDimpleRight",
    "mouthStretchLeft", "mouthStretchRight",
    "mouthRollLower", "mouthRollUpper",
    "mouthShrugLower", "mouthShrugUpper",
    "mouthPressLeft", "mouthPressRight",
    "mouthLowerDownLeft", "mouthLowerDownRight",
    "mouthUpperUpLeft", "mouthUpperUpRight",
    "browDownLeft", "browDownRight", "browInnerUp",
    "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight",
    "noseSneerLeft", "noseSneerRight",
    "tongueOut",
}

# Canonical UE5 Retarget Chain Name -> (Genesis2 Start Bone, Genesis2 End Bone)
GENESIS2_RETARGET_CHAINS = (
    ("Spine", "abdomen", "chest"),
    ("Head", "neck", "head"),
    ("LeftClavicle", "lCollar", "lCollar"),
    ("LeftArm", "lShldr", "lHand"),
    ("RightClavicle", "rCollar", "rCollar"),
    ("RightArm", "rShldr", "rHand"),
    ("LeftLeg", "lThigh", "lFoot"),
    ("RightLeg", "rThigh", "rFoot"),
    ("LeftThumb", "lThumb1", "lThumb3"),
    ("LeftIndex", "lIndex1", "lIndex3"),
    ("LeftMiddle", "lMid1", "lMid3"),
    ("LeftRing", "lRing1", "lRing3"),
    ("LeftPinky", "lPinky1", "lPinky3"),
    ("RightThumb", "rThumb1", "rThumb3"),
    ("RightIndex", "rIndex1", "rIndex3"),
    ("RightMiddle", "rMid1", "rMid3"),
    ("RightRing", "rRing1", "rRing3"),
    ("RightPinky", "rPinky1", "rPinky3"),
)


def _add_chain_safe(ctrl, chain_name, start_bone, end_bone):
    """Add an IK Rig retarget chain cleanly across UE 5.3 - 5.8 API variants."""
    try:
        # UE 5.4 - 5.8 signature: add_retarget_chain(chain_name, start_bone_name, end_bone_name, goal_name)
        ctrl.add_retarget_chain(chain_name, start_bone, end_bone, "")
        return True
    except TypeError:
        try:
            # Older signature without goal_name
            ctrl.add_retarget_chain(chain_name, start_bone, end_bone)
            return True
        except Exception:
            return False
    except Exception:
        return False


def create_genesis2_ik_rig(char_name, body_skel_mesh, dest_rig_dir):
    """Create IK_VaM_<char_name> configured with Genesis 2 retarget root & chains."""
    if body_skel_mesh is None:
        return None
    if not hasattr(unreal, "IKRigDefinition") or not hasattr(unreal, "IKRigController"):
        unreal.log_warning("[VaM2UE] IKRig plugin not available in this UE project; skipping IK Rig creation.")
        return None

    asset_name = f"IK_VaM_{char_name}"
    asset_path = f"{dest_rig_dir}/{asset_name}"
    if EAL.does_asset_exist(asset_path):
        ik_rig = unreal.load_asset(asset_path)
    else:
        factory = unreal.IKRigDefinitionFactory()
        ik_rig = AT.create_asset(asset_name, dest_rig_dir, unreal.IKRigDefinition, factory)

    if ik_rig is None:
        return None

    try:
        ctrl = unreal.IKRigController.get_controller(ik_rig)
        ctrl.set_skeletal_mesh(body_skel_mesh)

        # Verify which bones actually exist on the imported skeleton
        ref_bones = set()
        try:
            skel = body_skel_mesh.get_editor_property("skeleton")
            if skel is not None and hasattr(ctrl, "get_bone_names"):
                ref_bones = {str(b) for b in ctrl.get_bone_names()}
        except Exception:
            pass

        retarget_root = "hip" if (not ref_bones or "hip" in ref_bones) else next(iter(ref_bones), "root")
        try:
            ctrl.set_retarget_root(retarget_root)
        except Exception as exc:
            unreal.log_warning(f"[VaM2UE] set_retarget_root({retarget_root}) warning: {exc}")

        added = 0
        for cname, b_start, b_end in GENESIS2_RETARGET_CHAINS:
            if ref_bones and (b_start not in ref_bones or b_end not in ref_bones):
                continue
            if _add_chain_safe(ctrl, cname, b_start, b_end):
                added += 1

        unreal.log(f"[VaM2UE] Built IK Rig {asset_path} (root={retarget_root}, chains={added})")
    except Exception as exc:
        unreal.log_warning(f"[VaM2UE] IK Rig setup warning: {exc}")

    return ik_rig


def try_create_ue5_mannequin_retargeter(char_name, target_ik_rig, dest_rig_dir):
    """If UE5's IK_Mannequin exists in the project, create RTG_UE5Manny_To_VaM_<char_name>."""
    if target_ik_rig is None or not hasattr(unreal, "IKRetargeter"):
        return None

    candidate_paths = (
        "/Game/Characters/Mannequins/Rigs/IK_Mannequin",
        "/Game/Characters/Mannequin_UE4/Rigs/IK_UE4_Mannequin",
        "/Engine/Characters/Mannequins/Rigs/IK_Mannequin",
    )
    src_ik = None
    for p in candidate_paths:
        if EAL.does_asset_exist(p):
            src_ik = unreal.load_asset(p)
            if src_ik is not None:
                break

    if src_ik is None:
        return None

    rtg_name = f"RTG_UE5Manny_To_VaM_{char_name}"
    rtg_path = f"{dest_rig_dir}/{rtg_name}"
    if EAL.does_asset_exist(rtg_path):
        rtg = unreal.load_asset(rtg_path)
    else:
        factory = unreal.IKRetargetFactory()
        rtg = AT.create_asset(rtg_name, dest_rig_dir, unreal.IKRetargeter, factory)

    if rtg is None:
        return None

    try:
        ctrl = unreal.IKRetargeterController.get_controller(rtg)
        ctrl.set_ik_rig(unreal.RetargetSourceOrTarget.SOURCE, src_ik)
        ctrl.set_ik_rig(unreal.RetargetSourceOrTarget.TARGET, target_ik_rig)
        if hasattr(ctrl, "auto_map_chains"):
            ctrl.auto_map_chains(unreal.AutoMapChainType.FUZZY, True)
        unreal.log(f"[VaM2UE] Built IK Retargeter {rtg_path} (UE5 Mannequin -> {char_name})")
    except Exception as exc:
        unreal.log_warning(f"[VaM2UE] IK Retargeter setup warning: {exc}")
    return rtg


def inspect_arkit52_morph_targets(body_skel_mesh):
    """Inspect imported Morph Targets on body_skel_mesh and report ARKit 52 Live Link readiness."""
    if body_skel_mesh is None:
        return {"total_morphs": 0, "arkit_count": 0, "arkit_found": []}

    names = []
    try:
        morphs = body_skel_mesh.get_editor_property("morph_targets") or []
        names = [str(m.get_name()) for m in morphs if m is not None]
    except Exception:
        try:
            names = [str(n) for n in body_skel_mesh.get_all_morph_target_names()]
        except Exception:
            names = []

    arkit_by_low = {k.lower(): k for k in ARKIT_52_SET}
    found = []
    for n in names:
        key = arkit_by_low.get(n.lower())
        if key and key not in found:
            found.append(key)

    return {
        "total_morphs": len(names),
        "arkit_count": len(found),
        "arkit_found": sorted(found),
    }
