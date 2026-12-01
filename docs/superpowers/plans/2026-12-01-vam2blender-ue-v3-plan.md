# VaM2Blender & UE v3.0 Implementation Plan

> **For agentic workers:** Implementing natively task-by-task with strict TDD and real Blender 5.1 + UE 5.8 headless verification.

**Goal:** Upgrade VaM2Blender from v2.0 to v3.0 with 4 core capabilities: (1) VaM Morphs mapped cleanly to Blender Shape Keys with categorized UI & smart VaM round-trip, (2) Blender Quick Texture Studio, (3) Direct `VaM → UE5` modular GLB 2.0 + ARKit 52 export, and (4) Direct `Blender → UE5` modular FBX/GLB + Groom export, unified by a pure-Python UE 5.3–5.8 Editor Plugin (`VaM2UE`) that builds production materials, IK Rig/Retargeter, and modular `BP_<CharName>` Blueprints.

**Architecture:** Unified v3 asset contracts (`manifest.json` + `body_morphs.v2bmk` between VaM & Blender; `ue_manifest.json` + modular `meshes/*.glb|fbx` + optional `hair/*.abc` + `textures/*.png` between VaM/Blender & UE5). All Blender math (V2BK codec, zero-drift Basis reconstruction, NumPy clothing refit, NumPy texture color bake, ARKit 52 split & eyeball pivot rotation) is cleanly factored into pure-Python/NumPy testable helpers alongside thin `bpy` wrappers.

**Tech Stack:** C# (Unity Mono / .NET 4.x, `FileManagerSecure`), Python 3.11+ & NumPy (Blender 4.2–5.1 `bpy`), Unreal Engine 5.3–5.8 Editor Python (`unreal`, `PythonScriptPlugin`, `Interchange`, `MaterialEditingLibrary`, `IKRig`, `HairStrands`).

**Spec:** `docs/superpowers/specs/2026-12-01-vam2blender-ue-v3-design.md`

## Global Constraints
- VaM C# plugin must stay 100% inside `MVR.FileManagementSecure.FileManagerSecure` (no `Process.Start`, no blocked `System.IO` writes).
- Blender add-on must work on Blender 4.2 – 5.1+ without external pip packages (stdlib + Blender's built-in `numpy`).
- UE plugin `VaM2UE` must be pure Python (`VaM2UE.uplugin` with zero C++ `Modules` block) compatible across UE 5.3 – 5.8, constructing Master Materials programmatically via `unreal.MaterialEditingLibrary`.
- Backward compatibility with v2.0 VaM bundles (`version: 2`) and v2.0 return manifests must be preserved.
- Zero personal local PC paths or usernames in shipped code, manifests, or docs.

## Review Focus
1. **Basis zero-drift with active non-zero VaM morphs + ARKit 52 additive keys**: Importing a v3 bundle with active morphs must yield `< 1e-5 m` max deviation from VaM's `morphedUVVertices` at frame 0, while ARKit keys start at `0.0` without subtracting from `Basis`.
2. **Smart VaM round-trip without double-applying morphs**: Modifying a mapped VaM morph slider AND freehand sculpting in Blender must emit `morphValueUpdates` for the slider and ONLY residual deltas in `.vmb` (zero delta if only sliders changed).
3. **Baked-Identity UE Base**: Exporting from Blender (with non-zero VaM identity sliders + non-zero ARKit preview slider) to UE must bake identity sliders into the UE base mesh (`Morph=0.0`), zero out expressions, and keep clothing auto-refitted with zero clipping.
4. **Pure-C# GLB 2.0 validity & modular UE manifest**: Modular `.glb` files emitted by VaM C# must pass strict glTF 2.0 binary alignment (4-byte padded JSON/BIN chunks), valid `JOINTS_0`/`WEIGHTS_0`, `inverseBindMatrices`, and `targets` + `extras.targetNames` for UE5 Interchange.
5. **Graceful UE 5.8 API handling**: `VaM2UE` must succeed cleanly even when a UE project has no Mannequin template or no `HairStrands` enabled, without crashing on optional IK Retargeter or Groom steps.

---

### Task 1: Pure-Python Core Math & Unit Test Suite (`vam_morphs.py` core + `vam_textures.py` core)
**Files:**
- Create: `blender_addon/vam_to_blender_importer/vam_core_math.py` (pure NumPy/stdlib logic importable outside Blender for fast pytest TDD)
- Create: `tests/test_v3_core.py`
**Interfaces:**
- Produces: `read_v2bk`, `write_v2bk`, `compute_zero_drift_basis`, `compute_residual_sculpt_deltas`, `build_arkit52_targets_from_morphs`, `synthesize_eye_look_deltas`, `refit_mesh_by_nearest_triangles`, `apply_color_adjust_rgba`, `ARKIT_52_NAMES`, `GENESIS2_TO_ARKIT_RULES`.
- [ ] Write failing unit tests covering all 5 Review Focus math invariants.
- [ ] Implement `vam_core_math.py` and pass `pytest tests/test_v3_core.py -v`.

### Task 2: Upgrade VaM C# Plugin (`vam_plugin/VaM2BlenderExporter.cs` v3.0)
**Files:**
- Modify: `vam_plugin/VaM2BlenderExporter.cs`
- Create: `tests/check_csharp_syntax.py`
**Interfaces:**
- Produces:
  - v3 Blender bundle (`manifest.json` v3 + `meshes/body_morphs.v2bmk` sparse pure-vertex morphs + ARKit 52 synthesis).
  - Enhanced round-trip importer reading `morphValueUpdates` before residual `.vmi/.vmb` sculpts.
  - Pure-C# Modular GLB 2.0 Exporter (`ExportPersonToUECoroutine`) writing `Saves/PluginData/VaM2UE/<Name>/ue_manifest.json` + modular `meshes/body.glb`, `meshes/cloth_*.glb`, `meshes/hair_*.glb` (with floor-level `root` bone, ARKit 52 + optional `eyeLook*` rotation morphs, Game-Ready Ribbon Hair Cards, and PNG textures).
- [ ] Implement v3 morph export + `morphValueUpdates` import + modular GLB 2.0 UE5 direct exporter in `VaM2BlenderExporter.cs`.
- [ ] Verify C# syntax, balanced braces/signatures, and zero sandbox violations via `tests/check_csharp_syntax.py` (plus real `csc.exe` stub compile check!).

### Task 3: Blender v3.0 Modules (`vam_morphs.py`, `vam_textures.py`, `vam_roundtrip.py`, `vam_ue_export.py`, `__init__.py`)
**Files:**
- Create: `blender_addon/vam_to_blender_importer/vam_morphs.py`
- Create: `blender_addon/vam_to_blender_importer/vam_textures.py`
- Create: `blender_addon/vam_to_blender_importer/vam_ue_export.py`
- Modify: `blender_addon/vam_to_blender_importer/vam_roundtrip.py`
- Modify: `blender_addon/vam_to_blender_importer/__init__.py`
**Interfaces:**
- Consumes: `vam_core_math.py`, `manifest.json` v2/v3, `body_morphs.v2bmk`.
- Produces:
  - Blender sidebar panels: Import, VaM Morphs Control (`UIList` + category/search + Clothing Refit), Quick Texture Studio (`UIList` + Replace w/ Face UDIM sync + Paint + Live Adjust + NumPy Bake + External Open/Reload + Restore), Export Back to VaM (smart `morphValueUpdates` + residual `.vmb`), Export Modular UE5 Package (FBX/GLB + optional Alembic Groom + `ue_manifest.json`).
- [ ] Implement all 4 modules and wire into `__init__.py` (`bl_info.version = (3, 0, 0)`).

### Task 4: Pure-Python UE 5.x Editor Plugin (`ue_plugin/VaM2UE/`)
**Files:**
- Create: `ue_plugin/VaM2UE/VaM2UE.uplugin`
- Create: `ue_plugin/VaM2UE/Content/Python/init_unreal.py`
- Create: `ue_plugin/VaM2UE/Content/Python/vam2ue_materials.py`
- Create: `ue_plugin/VaM2UE/Content/Python/vam2ue_rigging.py`
- Create: `ue_plugin/VaM2UE/Content/Python/vam2ue_blueprint.py`
- Create: `ue_plugin/VaM2UE/Content/Python/vam2ue_importer.py`
- Create: `ue_plugin/VaM2UE/Content/Python/vam2ue_ui.py`
**Interfaces:**
- Consumes: `ue_manifest.json` v3 from either VaM direct GLB export or Blender FBX/GLB/Groom export.
- Produces: `/Game/VaMCharacters/<Char>/` with `SK_<Char>_Body`, shared `SK_<Char>_Skeleton`, modular clothing/hair `SkeletalMesh`es, Master Materials + `MaterialInstanceConstant`s, optional `GroomAsset`/`GroomBindingAsset`, `IK_VaM_<Char>` (+ `RTG_UE5Manny_To_VaM_<Char>`), and `BP_<CharName>` Blueprint with `LeaderPoseComponent`.
- [ ] Implement all UE Python plugin files with UE 5.3–5.8 API safety guards.

### Task 5: Real Headless Blender 5.1 & UE 5.8 End-to-End Verification + Release Packaging
**Files:**
- Create: `tests/test_blender_e2e.py`
- Create: `tests/test_ue5_e2e.py`
- Modify: `README.md`, `使用说明.md`
- Output: `VaM2Blender_UE_Release_v3.0.zip`
- [ ] Run `pytest tests/test_v3_core.py -v` and confirm 100% PASS.
- [ ] Run `tests/check_csharp_syntax.py` (including real `csc.exe` compile against Unity/VaM stub interfaces) and confirm 0 errors.
- [ ] Run real headless **Blender 5.1** E2E (`D:\blender-5.1.0-windows-x64\blender.exe --background --python tests/test_blender_e2e.py`): imports v3 bundle (with morphs, clothing, hair curves), verifies Basis zero-drift, edits morphs + sculpts + Texture Studio color bake + Clothing Auto-Refit, exports VaM round-trip (`morphValueUpdates` + residual `.vmb` + PNG), exports Modular UE5 packages (both `.fbx` AND `.glb` + `.abc` Groom).
- [ ] Run real headless **UE 5.8** E2E (`E:\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe` with temporary `.uproject`): executes `VaM2UE` on BOTH a VaM-format modular `.glb` UE package AND the Blender-exported `.fbx` UE package, verifying every UE asset (`SkeletalMesh`, shared `Skeleton`, `MorphTarget`s / ARKit 52, Master Materials, `MaterialInstanceConstant`s, `IKRigDefinition`, `BP_<CharName>`) builds and saves cleanly with exit code 0!
- [ ] Update `README.md` & `使用说明.md`, package clean `VaM2Blender_UE_Release_v3.0.zip`, and commit cleanly.
