# VaM2Blender & UE v3.0 — Unified Architecture & Design Specification

**Date:** 2026-12-01  
**Project Root:** `d:\gemini项目\vam-to-blender`  
**Target Environments:** Virt-A-Mate (Unity Mono / .NET 4.x), Blender 4.2 – 5.1+, Unreal Engine 5.3 – 5.8 (Editor Python)  
**Selected Approach:** Approach A — Unified Asset Protocol v3 + Three Lightweight Native Plugins (VaM C#, Blender Python, UE Pure-Python Editor Plugin)  
**Selected UE5 Asset Architecture:** Modular Multi-Part `SkeletalMesh`es sharing a single `Skeleton` + Auto-Assembled `BP_<CharName>` Blueprint (`LeaderPoseComponent`)

---

## 1. Intent & Why

VaM2Blender v2.0 established a lossless two-way bridge between Virt-A-Mate (VaM) and Blender 5.1 (mesh, skeleton, weights, clothing, Sim Hair, PBR materials, plus sculpting & texture-paint round-trip back to VaM).

In v3.0, the toolkit evolves into a unified character customization and production pipeline covering **Blender character authoring** and **Unreal Engine 5 production (animation, games, and facial mocap / Live Link Face)** via 4 major capabilities:

1. **VaM Morphs → Blender Shape Keys**: Map VaM character morphs (face, body, and facial expressions) directly onto Blender Shape Keys with categorized/searchable sliders for easy facial and body tweaking, while preserving lossless round-trip back to VaM.
2. **Blender Quick Texture Studio**: Provide a dedicated sidebar panel in Blender to one-click replace, texture-paint, live-adjust color/makeup, or externally edit & reload face, body, lip, iris, eyelash, and clothing textures, flowing seamlessly back to VaM or forward to UE.
3. **Direct VaM → Unreal Engine 5 Export**: Export a VaM Person directly for Unreal Engine 5 **without opening Blender**, delivering modular Body/Clothing/Hair assets with UE-ready root skeleton, skinning weights, ARKit 52 facial mocap Morph Targets, PBR materials/textures, IK Rig, and assembled Blueprint.
4. **Direct Blender → Unreal Engine 5 Export**: Export a VaM character edited in Blender (including modified Shape Keys, freehand sculpts, refitted clothing, edited textures, skeleton, and game-ready or Alembic Groom hair) into Unreal Engine 5 through the exact same UE import & auto-assembly plugin.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
- **Exact VaM Morph Control in Blender**: Imported characters match VaM 100% on import (`< 1e-6 m`), while every exported pure-vertex morph slider starts at its exact VaM value (`min..max`) without double-applying offsets.
- **Smart Non-Conflicting Round-Trip to VaM**: Returning from Blender to VaM updates native VaM morph sliders directly via `morphValueUpdates` and exports only freehand sculpts / custom Shape Keys as clean residual `.vmi/.vmb` deltas.
- **One-Stop Texture Editing in Blender**: One sidebar panel surfaces all character texture slots (Face, Torso, Limbs, Genitals, Lips, Irises, Sclera, Eyelashes, Clothing) with one-click Replace (auto-syncing Face UDIM materials), Quick Texture Paint, Non-Destructive Color/Makeup Adjust + fast NumPy Bake, External Editor open/reload, and Restore Original.
- **Blender Body-to-Clothing Auto-Refit**: Adjusting Body Shape Keys or sculpting in Blender automatically refits clothing (both via one-click button and automatically before UE5 export) so body edits never clip through outfits in UE5.
- **Production-Ready Modular UE5 Characters (Animation, Games, Facial Mocap)**:
  - **Modular Multi-Part Assets + Blueprint**: Body, each Clothing item, and Hair Cards import as separate `SkeletalMesh` assets sharing one canonical Genesis 2 `Skeleton` (with floor-level `root` bone), plus an auto-generated **`BP_<CharName>`** Actor Blueprint wiring `LeaderPoseComponent` (and optional Groom attachment) so outfits and hairstyles can be toggled/swapped freely in UE5 games & animation.
  - **Baked-Identity UE Base**: UE base geometry (`Morph = 0.0`) always bakes the character's customized face/body identity and Blender sculpts while zeroing facial expressions so characters look right immediately in UE5 without runtime preset hacks.
  - **Facial Mocap (ARKit 52)**: Built-in Genesis 2 → **Apple ARKit 52 Blendshapes** synthesis on the Body `SkeletalMesh` (including smooth L/R spatial split for bilateral VaM morphs AND default eyeball-pivot rotation morphs for the 8 `eyeLook*` channels, toggleable off for AnimBP eye-bone drivers).
  - **Animation Rigging**: Auto-generated `IKRigDefinition` (`IK_VaM_<CharName>`) and `IKRetargeter` (`RTG_UE5Manny_To_VaM_<CharName>`) whenever UE5 Mannequin IK Rig is present in the project.
  - **Production UE5 Materials**: Programmatically constructed Master Materials (`M_VaM_Skin`, `M_VaM_EyeCornea`, `M_VaM_IrisPupil`, `M_VaM_Eyelash`, `M_VaM_ClothOpaque`, `M_VaM_ClothTranslucent`, `M_VaM_HairCard`) and per-slot `MaterialInstanceConstant`s — zero binary `.uasset` version lock across UE 5.3–5.8.
  - **Dual Hair Support**: Game-ready skinned Hair Ribbon Cards by default, plus optional Alembic Groom (`.abc`) from Blender Hair Curves with automatic `GroomAsset` + `GroomBindingAsset` creation in UE5.
- **Zero C++ Compilation**: `VaM2UE` is a pure Python Editor Plugin requiring only UE's built-in `PythonScriptPlugin` (plus `HairStrands` when importing Alembic Groom).
- **Backward Compatibility**: Existing v2.0 VaM bundles (`version: 2`) and v2.0 return packages continue working cleanly.

### Non-Goals
- Recreating VaM's full soft-body / jiggle physics graph inside UE5.
- Exporting VaM scenes, lighting, cameras, or animation timelines.
- Bidirectional `UE → VaM` export.
- Distributing third-party copyrighted morph packs or textures.

### Anti-Goals (Failure Conditions)
- Double-applied morphs on Blender import or character reverting to generic Genesis 2 base in UE5.
- Joint/skinning desync caused by converting bone-moving (`Height`/`Body Scale`) or compound ERC driver morphs into vertex-only Shape Keys.
- Opaque white eye corneas, plastic skin, or body-through-clothing clipping in UE5.
- Freezing VaM by dumping all 1,500+ morphs unconditionally or violating VaM's `FileManagerSecure` sandbox.
- Leaking personal local PC paths or usernames into shipped code, plugins, or manifests.

---

## 3. Approaches Considered

| Approach | Summary | Trade-offs | Verdict |
|---|---|---|---|
| **Approach A (Selected)** | **Unified Asset Protocol v3 + Three Lightweight Plugins** (VaM C# exports Blender v3 bundle + direct modular UE GLB 2.0 bundle; Blender v3 adds Morph UI + Texture Studio + Clothing Refit + Modular UE Exporter; UE pure-Python `VaM2UE` plugin auto-assembles Skeleton, Modular SkeletalMeshes, Materials, IK Rig, ARKit 52, Groom, and `BP_<CharName>`) | Three small plugins to maintain, but true Blender-free `VaM → UE`, identical UE quality from both VaM and Blender, zero C++ build across UE 5.3–5.8, and ready-to-use game/animation/mocap Blueprints. | **Picked by user** |
| **Approach B** | Blender-only raw FBX export (no UE plugin) | Cannot achieve direct `VaM → UE`; raw FBX breaks cornea/skin/silk materials and lacks UE5 IK Rig & modular Blueprint assembly. | Rejected |
| **Approach C** | Native C++ UE Plugin parsing VaM binary files | Binary-incompatible across every UE minor version (5.3–5.8); unusable without Visual Studio. | Rejected |

---

## 4. Key Architectural Decisions (User-Confirmed & Engineering Calls)

- **[User Confirmed] Modular UE5 Multi-Part Structure + Auto-Assembled `BP_<CharName>`**: Body (`SK_<Char>_Body`), each Clothing item (`SK_<Char>_Cloth_<Name>`), and Hair Cards (`SK_<Char>_Hair_<Name>`) are exported as separate modular mesh files sharing one Genesis 2 `Skeleton` (with floor-level `root` bone). `VaM2UE` imports the Body first to create the canonical `Skeleton`, imports each clothing/hair part targeting that exact `Skeleton`, and auto-generates `BP_<CharName>` wiring `SetLeaderPoseComponent` (and optional Groom component) so outfits/hair can be toggled or swapped in UE games and animations.
- **[Engineering Call] Baked-Identity UE Base Mesh**: When exporting to UE5 (from either VaM or Blender), active Face/Body identity morphs and Blender sculpts are baked into the UE base mesh (`Morph = 0.0`) while facial expressions / ARKit targets are zeroed out. Thus the character immediately looks like the customized VaM Person at `Morph = 0.0`, clothing aligns cleanly at `0.0`, ARKit 52 acts purely additively on a neutral face, and any optional extra Face/Body morph targets exported to UE are relative tweak deltas around that character.
- **[Engineering Call] Pure Vertex-Delta Morphs Only for Blender Shape Keys**: Morphs that move/scale bones (`isPoseControl == true` or `formulas` targeting `DAZBone` centers/scales, such as `Height`, `Body Scale`, `Head Size`, `Eyes Size`) and compound ERC driver morphs (`formulas` driving child morphs) are kept baked into `Basis` + rest skeleton and excluded from Blender's Basis subtraction & interactive Shape Key list. This prevents eyeball/joint pivot drift, skinning corruption, and ERC double-application during round-trip.
- **[Engineering Call] Blender-Side Automatic Clothing Refit**: Because editing Body Shape Keys or sculpting in Blender would otherwise cause clipping when exporting directly to UE5, Blender v3.0 includes a fast NumPy nearest-surface-triangle barycentric delta transfer (`refit_clothing_to_body`) exposed both as a one-click UI button and run automatically on temporary export copies before `Blender → UE` export (works reliably even on non-manifold VaM garments where Blender's `Surface Deform` modifier fails).
- **[Engineering Call] ARKit 52 `eyeLook*` Eyeball Morph Synthesis (Toggleable, Default ON)**: Because Genesis 2 eyeball gaze is bone-driven (`lEye`/`rEye`), both VaM and Blender UE exporters synthesize the 8 `eyeLookUp/Down/In/OutLeft/Right` Morph Targets by rotating `lEye`/`rEye`-weighted eyeball vertices around each eye bone pivot (default `bake_eye_look_morphs = True` so MorphTarget-only Live Link Face previews work immediately; users whose AnimBP drives `lEye`/`rEye` bones directly can toggle it OFF to prevent double rotation).

---

## 5. Detailed Design of Subsystems

### 5.1 Feature 1: VaM Morphs → Blender Shape Keys + UI Panel + Smart Round-Trip

#### A. VaM Export (`VaM2BlenderExporter.cs` → `manifest.json` v3 + `meshes/body_morphs.v2bmk`)
- **UI Controls (Left Column)**:
  - Toggle `ExportMorphsToBlender` (default `true`)
  - Preset chooser `MorphExportPreset`:
    1. `Active + Core Face/Body + ARKit 52` (**Default**, ~120–180 morphs)
    2. `Active Only`
    3. `Active + ARKit 52 Expressions Only`
    4. `Core Face & Body Pack`
    5. `All Pure-Vertex Visible Morphs` (safety-capped at 600)
  - String filter `MorphKeywordFilter`: optional comma-separated keywords to force-include custom morph packs.
- **Filtering Rule (Bone/ERC Safety)**:
  - Inspect `DAZMorph.isPoseControl` and `DAZMorph.formulas`: exclude bone-moving morphs and compound ERC drivers from interactive Shape Key export (leaving their contribution baked into `morphedUVVertices` and the rest skeleton).
  - Include pure vertex-delta morphs (`deltas.Length > 0`) matching the chosen preset + active pure-vertex morphs (`|morphValue| > 0.001`).
  - Synthesize canonical **ARKit 52** expression morphs (with `isArkit = true`, `value = 0.0`) on top of the neutral expression state.
- **Binary Format `meshes/body_morphs.v2bmk`** (little-endian, sparse):
  - Header: `4B "V2BK"`, `uint32 version = 1`, `uint32 num_base_verts`, `uint32 morph_count`.
  - Per morph: `uint32 delta_count` + `delta_count × (int32 base_vert_idx, float32 dx_u, float32 dy_u, float32 dz_u)` in Unity LH meters (`|delta| > 1e-6`).
  - Coroutine yields every 25 morphs so VaM stays responsive.

#### B. Blender Import & Zero-Drift Basis Reconstruction (`vam_morphs.py`)
- Convert each morph's sparse base-vertex deltas to UV-vertex deltas via `body_roundtrip.bin`'s `uv_to_base` map and Unity→Blender transform `(-dx, -dz, +dy)`.
- Reconstruct `Basis` strictly from **non-ARKit** imported VaM morphs:
  $$P_{\text{Basis}} = P_{\text{morphed}} - \sum_{m \in \text{imported, non-ARKit}} v_{0,m} \cdot \Delta_m$$
- Create `Basis` at $P_{\text{Basis}}$, then create each Shape Key `kb` at $P_{\text{Basis}} + \Delta_m$ with `slider_min = min`, `slider_max = max`, and `kb.value = v_{0,m}` (ARKit 52 keys start at `0.0` with exact Apple ARKit names like `eyeBlinkLeft`, `jawOpen`).
- Store catalog JSON on `body_obj["vam_morph_catalog_json"]` and also store a baseline reference snapshot for clothing refit (`body_rest_orig`).
- **Invariant**: Frame-0 evaluated rest mesh matches $P_{\text{morphed}}$ to $< 10^{-6}\text{ m}$.

#### C. Blender Morph UI Panel (`vam_morphs.py`)
- Sub-panel `VaM 形态键控制 (Morphs)` in `View3D > Sidebar > VaM Import`:
  - Category tabs: `全部` / `脸部` / `身形` / `表情` / `ARKit 52` / `已修改`
  - Instant search box (supporting English + common Chinese part aliases: 鼻/眼/嘴/唇/下巴/脸颊/胸/腰/臀/腿)
  - Interactive `UIList` with live sliders + per-row reset button
  - Quick buttons: `重置当前分类到 VaM 初始值`, `归零全部表情 / ARKit 52`, `衣服自动贴合当前身材 (Refit Clothing)`

#### D. Smart Non-Conflicting Round-Trip (`vam_roundtrip.py` + `VaM2BlenderExporter.cs`)
- On `Export to VaM`:
  1. Emit `return_manifest.json["morphValueUpdates"]` for every mapped VaM morph whose value changed (`|cur - init| > 0.002`).
  2. Compute residual delta excluding mapped VaM morph slider changes:
     $$\Delta_{\text{residual}} = P_{\text{eval\_current}} - \left(P_{\text{Basis}} + \sum_{m \in \text{mapped}} v_{\text{cur},m} \cdot \Delta_m\right)$$
  3. Emit `.vmi/.vmb` only if residual vertices exceed `morph_threshold_mm`.
- On VaM `IMPORT EDITS FROM BLENDER`:
  1. Apply `morphValueUpdates` directly to matching `DAZMorph` sliders in `morphBank1`.
  2. Apply any residual `.vmi/.vmb` custom morphs.
  3. Recalculate normals/tangents and call `SyncClothingAdjustments()` + `SyncHairAdjustments()`.

---

### 5.2 Feature 2: Blender Quick Texture Studio (`vam_textures.py`)

Sub-panel `便捷贴图工作台 (Textures)` in `View3D > Sidebar > VaM Import`:
- **Auto-Categorized Slot List** (`UIList` grouped by `皮肤 Skin`, `五官 Eyes/Lips/Lash`, `服装 Clothing`):
  - Face / Torso / Limbs / Genitals (`Diffuse`, `Decal`, `Normal`, `Specular`, `Gloss`)
  - Lips / Irises / Sclera / Eyelashes
  - Active Clothing materials (`Diffuse`, `Normal`, `Alpha`)
- **One-Click Actions**:
  1. **一键替换贴图 (Replace Image)**: Loads external PNG/JPG/TGA/WEBP/EXR with proper `sRGB`/`Non-Color` colorspace, rewires material node, and optionally auto-syncs shared Face UDIM materials (`Face`, `Lips`, `Nostrils`, `Ears`, `EyeSocket`, `Head`) when `sync_udim_materials=True`.
  2. **一键进入手绘 (Quick Texture Paint)**: Selects owning mesh, sets active paint canvas to the chosen image, switches viewport to `TEXTURE_PAINT` + Material Preview.
  3. **实时调色 / 润妆 (Non-Destructive Live Adjust)**: Injects/drives a tagged `VaM_TexAdjust` node chain (`Hue/Saturation/Value` + `Bright/Contrast` + optional `Tint Mix`) directly after the slot's `TEX_IMAGE` node; includes **「烘焙调色到贴图 (Fast NumPy Bake)」** (<0.5s) which flattens adjustments into a dirty image buffer ready for both VaM round-trip and UE export.
  4. **外部修图联动**: `外部软件打开` (launches configured image editor / OS default on the PNG) + `一键刷新修改贴图` (`img.reload()` + dirty-state sync).
  5. **还原原图**: Rebinds original bundle PNG from `vam_orig_file` and resets live adjust sliders.

---

### 5.3 Feature 3: Direct VaM → Unreal Engine 5 Export (Pure C# Modular GLB 2.0)

- **Destination**: `Saves/PluginData/VaM2UE/<CharacterName>/`
- **VaM UI Controls**:
  - `UE_IncludeARKit52` (default `true`)
  - `UE_BakeEyeLookMorphs` (default `true`)
  - `UE_IncludeRelativeBodyFaceMorphs` (default `false` — optional extra runtime sliders in UE beyond ARKit 52)
  - `UE_IncludeClothing` (default `true`), `UE_IncludeHairCards` (default `true`), `UE_ExportTextures` (default `true`)
  - Button: **`EXPORT PERSON DIRECTLY TO UE5`**
- **Modular Files Emitted**:
  ```text
  Saves/PluginData/VaM2UE/<CharacterName>/
    ue_manifest.json
    meshes/
      body.glb                 # Floor-aligned root bone + Genesis 2 skeleton + Baked-Identity Body + ARKit 52 Morph Targets
      cloth_00_<Name>.glb      # Same exact root+Genesis 2 skeleton + skinned clothing mesh (zero empty Morph Target bloat!)
      hair_00_<Name>.glb       # Same exact root+Genesis 2 skeleton + hair mesh or Sim Hair Ribbon Cards skinned to head
    textures/
      tex_000_Face_MainTex.png
      ...
  ```
- **Pure C# GLB 2.0 Writer**:
  - Zero external dependencies; writes valid glTF 2.0 binary (`0x46546C67` header + padded JSON chunk + padded BIN chunk) via `FileManagerSecure.WriteAllBytes`.
  - **Coordinate Transform**: Unity LH Y-up meters `(x, y, z)` → glTF RH Y-up meters `(-x, y, z)`, reversing triangle winding `(i0, i2, i1)` and mirroring normals `(-nx, ny, nz)` and morph deltas `(-dx, dy, dz)`.
  - **Skeleton**: Prepends floor-level `root` bone at `(0, 0, 0)` parented to `hip` (offsetting Y by `-minFootY` so the character stands cleanly on `Z = 0` in UE5), with exact `inverseBindMatrices` matching rest geometry.
  - **ARKit 52 Synthesis**:
    - Evaluates Genesis 2 → ARKit 52 synonym mapping table over `morphBank1`.
    - Applies smoothstep midline split $w_L(x) = \text{smoothstep}(-0.012, +0.012, x)$ for bilateral morphs lacking native L/R variants.
    - When `UE_BakeEyeLookMorphs == true`, synthesizes the 8 `eyeLook*` channels by rotating `lEye`/`rEye`-weighted vertices (`±20°` pitch/yaw around eye bone centers) into clean vertex deltas.
    - Ensures neutral facial expression is baked into base mesh vertices before exporting ARKit 52 additive targets.
  - **Sim Hair → Game-Ready Ribbon Cards**: Converts VaM `GPUTools.Hair` guide strands + interpolated clumped child strands into camera-friendly quad ribbon strips skinned 100% to `head` with root-to-tip `UV (u∈[0,1], v∈[0,1])`.

---

### 5.4 Feature 4: Direct Blender → Unreal Engine 5 Export (`vam_ue_export.py`)

- **UI Section in Sidebar**: `4. 导出到 Unreal Engine 5`
- **Options**:
  - `Export Directory` (defaults to `<VaM>/Saves/PluginData/VaM2UE/<CharName>_Blender` or user folder)
  - `Mesh Format`: `FBX (UE5 推荐)` or `GLB 2.0`
  - `Morph Targets`: `ARKit 52 面捕表情 (推荐)` / `ARKit 52 + 全部已改/常用 Shape Keys` / `全部 Shape Keys`
  - `Bake Eye Look Morphs (eyeLook*)`: default `True`
  - `Auto-Refit Clothing Before Export`: default `True`
  - `Hair Mode`: `Game-Ready Hair Cards (默认)` / `Cinematic Alembic Groom (.abc)` / `Both (发片 + Groom)`
  - `Auto-Bake Live Texture Adjustments`: default `True`
- **Non-Destructive Export Pipeline (Temporary Copies Only — Original Scene Untouched)**:
  1. Auto-bake any active Texture Studio adjustment nodes into temporary PNGs in `textures/`.
  2. Build temporary Armature in `REST` pose with floor-level `root` bone prepended above `hip` and character grounded at `Z = 0`.
  3. Build temporary Body mesh with **Baked-Identity Base**: evaluate active non-expression Shape Keys + sculpts into `Basis` (zeroing ARKit/expression keys first), keep ARKit 52 (plus optional relative tweak morphs) as clean `0.0`-default Morph Targets, and synthesize `eyeLook*` morphs if enabled and not already present.
  4. If `Auto-Refit Clothing` is enabled, transfer body rest-pose deltas (`body_rest_orig → baked_body_base`) onto temporary clothing copies via fast NumPy nearest-triangle barycentric interpolation so zero clipping occurs.
  5. Export modular files matching the exact same layout (`meshes/body.fbx`, `meshes/cloth_00_<Name>.fbx`, `meshes/hair_00_<Name>.fbx`, plus optional `hair/hair_00_<Name>_groom.abc` exported with UE5 Groom attributes `groom_width` / `groom_root_uv`).
  6. Write unified `ue_manifest.json`.

---

### 5.5 Feature 5: Unified UE 5.x Pure-Python Editor Plugin (`ue_plugin/VaM2UE/`)

Pure Python UE Editor plugin (compatible with UE 5.3 – 5.8, zero C++ compilation):

```text
ue_plugin/VaM2UE/
  VaM2UE.uplugin
  Content/Python/
    init_unreal.py            # Registers Tools -> VaM2UE menu entry on editor startup
    vam2ue_importer.py        # Core modular importer (Body -> shared Skeleton -> Clothing/Hair -> Groom -> Blueprint)
    vam2ue_materials.py       # Programmatic Master Materials + per-part MaterialInstanceConstant assignment
    vam2ue_rigging.py         # Auto IK_VaM_<Char> (Genesis 2 chains) + RTG_UE5Manny_To_VaM_<Char> + ARKit 52 check
    vam2ue_blueprint.py       # Auto-generates BP_<CharName> Actor Blueprint with LeaderPoseComponent & Groom slots
    vam2ue_ui.py              # Folder picker UI & headless CLI entry point (`import_character(manifest_path, dest_path)`)
```

#### Unified `ue_manifest.json` Schema (v3 Modular Contract)
```json
{
  "format": "VaM2UE",
  "version": 3,
  "source": "VaM | Blender",
  "characterName": "XiaoWu",
  "gender": "female",
  "coordinateConvention": "glTF_RH_YUp_Meters | FBX_UE5",
  "skeleton": {
    "rootBone": "root",
    "retargetRoot": "hip",
    "preset": "Genesis2"
  },
  "arkit52": {
    "mappedCount": 52,
    "hasEyeLookMorphs": true,
    "targets": ["eyeBlinkLeft", "eyeBlinkRight", "jawOpen"]
  },
  "parts": [
    {
      "id": "body",
      "name": "Body",
      "role": "body",
      "file": "meshes/body.glb",
      "isPrimarySkeleton": true,
      "materialSlots": ["Face", "Lips", "Torso", "Limbs", "Irises", "EyeMoisture", "Eyelashes"]
    },
    {
      "id": "cloth_00",
      "name": "Dress",
      "role": "clothing",
      "file": "meshes/cloth_00_Dress.glb",
      "isPrimarySkeleton": false,
      "materialSlots": ["Dress_Silk", "Dress_Gold"]
    },
    {
      "id": "hair_00",
      "name": "LongHair",
      "role": "hair_card",
      "file": "meshes/hair_00_LongHair.glb",
      "groomFile": "hair/hair_00_LongHair_groom.abc",
      "isPrimarySkeleton": false,
      "materialSlots": ["HairMat_LongHair"]
    }
  ],
  "textures": [
    { "id": "tex_000", "file": "textures/tex_000_Face_MainTex.png", "srgb": true, "isNormal": false }
  ],
  "materials": {
    "Face": {
      "archetype": "skin",
      "twoSided": false,
      "textures": { "diffuse": "tex_000", "decal": "", "normal": "tex_001", "specular": "tex_002", "gloss": "tex_003", "alpha": "" },
      "colors": { "tint": [1.0, 1.0, 1.0, 1.0], "rootColor": [0.1, 0.06, 0.04, 1.0], "tipColor": [0.22, 0.14, 0.09, 1.0] },
      "scalars": { "roughness": 0.45, "metallic": 0.0, "specular": 0.35, "normalStrength": 0.8, "opacity": 1.0, "alphaAdjust": 0.0 }
    }
  }
}
```

#### Step-by-Step UE Assembly Order (`vam2ue_importer.py`)
1. **Primary Body Import**: Import `parts[role="body"]` first (`import_morph_targets=True`, `import_animations=False`) to produce `SK_<Char>_Body` and canonical `SK_<Char>_Skeleton` (plus optional `PhysicsAsset`).
2. **Modular Clothing & Hair Card Import**: Import each remaining part passing `skeleton = canonical_skeleton` so every outfit/hair `SkeletalMesh` shares the exact same `Skeleton` asset!
3. **Materials & Textures (`vam2ue_materials.py`)**: Lazily build Master Materials (`M_VaM_Skin`, `M_VaM_EyeCornea`, `M_VaM_IrisPupil`, `M_VaM_Eyelash`, `M_VaM_ClothOpaque`, `M_VaM_ClothTranslucent`, `M_VaM_HairCard`) via `unreal.MaterialEditingLibrary`, import textures with exact compression (`TC_Default`/`TC_Normalmap`/`TC_Masks`), generate `MaterialInstanceConstant`s, and assign to every part's material slots by `slotName`.
4. **Optional Groom Hair**: For any part with a non-empty `groomFile` (when `HairStrands` plugin is active), import `GroomAsset` and create `GroomBindingAsset` targeting `SK_<Char>_Body`.
5. **Auto Blueprint Assembly (`vam2ue_blueprint.py`)**: Create `BP_<CharName>` (`Actor` or `SkeletalMeshActor` subclass) with `Body` as root `SkeletalMeshComponent`, each clothing & hair card as child `SkeletalMeshComponent` wired via Construction Script `SetLeaderPoseComponent(Body)` (or `MasterPoseComponent` fallback on older UE5 API), and optional `GroomComponent` attached to `Body` (`head` socket/binding) — immediately draggable into any UE5 level or Sequencer!
6. **Animation IK Rig & Retargeter (`vam2ue_rigging.py`)**: Create `IK_VaM_<CharName>` with Genesis 2 retarget chains (`Root`, `Spine`, `Head`, `LeftArm`, `RightArm`, `LeftLeg`, `RightLeg`, fingers) and, when UE5 Mannequin `IK_Mannequin` exists in the project, create `RTG_UE5Manny_To_VaM_<CharName>` automatically.
7. **ARKit 52 Report & Save**: Inspect `SK_<Char>_Body` Morph Targets, log ARKit 52 coverage (e.g. `52/52 ready for Live Link Face`), and save all created packages cleanly.

---

## 6. Verification & Testing Strategy (Left to Builder)

- **Unit Tests (`pytest`)**: `V2BK` binary codec, zero-drift Basis math, smart `morphValueUpdates` + residual `.vmb` split, ARKit 52 L/R spatial split & eye-pivot rotation math, NumPy clothing refit accuracy, Texture Studio NumPy color bake, pure-C#-equivalent GLB 2.0 structure validation, and `ue_manifest.json` schema validation.
- **Headless Blender 5.1 E2E Test** (`D:\blender-5.1.0-windows-x64\blender.exe --background --python ...`):
  - Import synthetic & real VaM v3 bundle → assert Shape Keys count, Basis zero-drift (`< 1e-5 m`), Texture Studio replace/color-bake, Clothing Auto-Refit, VaM round-trip (`morphValueUpdates` + residual `.vmb` + baked PNG), and Modular UE5 Export (`FBX` + `GLB` + `ue_manifest.json`).
- **Headless UE 5.8 E2E Test** (`E:\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe` against a clean temporary test `.uproject` with `PythonScriptPlugin` & `VaM2UE` enabled):
  - Run `vam2ue_importer.import_character()` on **both** a VaM-direct modular `.glb` package AND a Blender-exported modular `.fbx` package → assert `SK_<Char>_Body`, shared `Skeleton`, clothing/hair `SkeletalMesh`es, ARKit 52 Morph Targets, Master Materials, Material Instances, `IK_VaM_<Char>`, and `BP_<CharName>` Blueprint are created, compiled, and saved with zero errors.
- **C# Compilation Verification**: Verify `vam_plugin/VaM2BlenderExporter.cs` compiles cleanly against Unity/VaM type signatures (zero syntax/type errors, zero blocked non-sandbox APIs).
