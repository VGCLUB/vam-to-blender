using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using UnityEngine;
using UnityEngine.UI;
using SimpleJSON;
using MVR.FileManagementSecure;
using GPUTools.Hair.Scripts;
using GPUTools.Hair.Scripts.Runtime.Render;
using GPUTools.Physics.Scripts.Types.Dynamic;
using GPUTools.Cloth.Scripts;
using GPUTools.Cloth.Scripts.Types;

namespace VaM2Blender
{
    /// <summary>
    /// VaM2BlenderExporter v3.0 - Unified Bridge: Virt-A-Mate <-> Blender 5.1 -> Unreal Engine 5.
    ///
    /// Export to Blender (VaM -> Blender v3):
    ///   Exports Person skeleton (rest + current pose), quad body mesh + UV-to-Base round-trip map,
    ///   sparse pure-vertex Morphs + ARKit 52 facial targets (.v2bmk), bone weights, active clothing,
    ///   mesh & GPUTools Sim Hair, materials, and lossless PNG textures.
    ///
    /// Direct Export to Unreal Engine 5 (VaM -> UE5):
    ///   Writes modular glTF 2.0 Binary (.glb) assets (Body + per-item Clothing + Game-Ready Hair Cards)
    ///   sharing a floor-aligned root + Genesis 2 skeleton, Baked-Identity base mesh, ARKit 52 Morph Targets
    ///   (incl. optional eyeball pivot gaze morphs), PNG textures, and unified ue_manifest.json.
    ///
    /// Import Back (Blender -> VaM v3):
    ///   Applies native VaM morph slider updates (morphValueUpdates), residual sculpted face/body morphs
    ///   (.vmi/.vmb), Texture-Painted / adjusted PNG textures, and material colors with cloth/hair auto-refit.
    /// </summary>
    public class VaM2BlenderExporter : MVRScript
    {
        private const string EXPORT_ROOT = "Saves/PluginData/VaM2Blender";
        private const string RETURN_ROOT = "Saves/PluginData/VaM2Blender_Return";
        private const string UE_EXPORT_ROOT = "Saves/PluginData/VaM2UE";

        // Export UI Storables (VaM -> Blender v3)
        private JSONStorableString exportNameJSON;
        private JSONStorableBool exportBodyJSON;
        private JSONStorableBool exportMorphsJSON;
        private JSONStorableStringChooser morphPresetJSON;
        private JSONStorableString morphKeywordFilterJSON;
        private JSONStorableBool exportClothingJSON;
        private JSONStorableBool exportHairJSON;
        private JSONStorableBool exportTexturesJSON;
        private JSONStorableBool exportHiddenMaterialsJSON;
        private JSONStorableBool exportClothSimSnapshotJSON;
        private JSONStorableBool centerAtOriginJSON;
        private JSONStorableFloat maxTextureSizeJSON;
        private JSONStorableString statusTextJSON;

        // Direct UE5 Export UI Storables (VaM -> UE5)
        private JSONStorableBool ueIncludeArkit52JSON;
        private JSONStorableBool ueBakeEyeLookMorphsJSON;
        private JSONStorableBool ueIncludeBodyFaceMorphsJSON;

        // Round-Trip Import UI Storables (Blender -> VaM)
        private JSONStorableStringChooser returnPackageJSON;
        private JSONStorableBool importMorphsJSON;
        private JSONStorableBool importTexturesJSON;
        private JSONStorableBool importColorsJSON;
        private JSONStorableBool syncClothesHairJSON;

        private bool isExporting = false;
        private bool isImporting = false;

        // Runtime export state
        private Dictionary<int, string> exportedTextureIdByInstance;
        private JSONArray texturesJsonArray;
        private Dictionary<int, string> exportedMaterialIdByInstance;
        private JSONArray materialsJsonArray;
        private Dictionary<string, int> boneIdToIndex;
        private List<DAZBone> orderedBones;
        private Vector3 centerOffset;
        private int textureCounter;
        private int materialCounter;

        // Per-vertex bone weights table for body skin (used to transfer weights to DAZSkinWrap clothing)
        private ushort[] bodyVertBoneIdx;
        private float[] bodyVertBoneWgt;
        private int bodyVertCount;

        // Known VaM / Unity texture shader properties
        private static readonly string[] TEXTURE_PROPS = new string[]
        {
            "_MainTex",
            "_DecalTex",
            "_BumpMap",
            "_SpecTex",
            "_GlossTex",
            "_AlphaTex",
            "_DetailNormalMap",
            "_DetailAlbedoMap",
            "_MetallicGlossMap",
            "_EmissionMap",
            "_OcclusionMap",
            "_SubsurfaceTex",
            "_SubdermisTex",
            "_ThicknessMap"
        };

        private static readonly string[] COLOR_PROPS = new string[]
        {
            "_Color",
            "_SpecColor",
            "_SpecularColor",
            "_SubdermisColor",
            "_EmissionColor",
            "_TintColor"
        };

        private static readonly string[] FLOAT_PROPS = new string[]
        {
            "_Gloss",
            "_Shininess",
            "_GlossOffset",
            "_SpecInt",
            "_SpecOffset",
            "_SpecularIntensity",
            "_DiffOffset",
            "_Diffuse",
            "_MainTexPower",
            "_AlphaAdjust",
            "_Cutoff",
            "_DiffuseBumpiness",
            "_SpecularBumpiness",
            "_Metallic",
            "_Glossiness",
            "_BumpScale",
            "_DetailNormalMapScale",
            "_IBLFilter",
            "_Fresnel",
            "_FresnelPower",
            "_FresnelAtten"
        };

        public override void Init()
        {
            try
            {
                Atom atom = GetContainingAtom();
                if (atom == null || atom.type != "Person")
                {
                    SuperController.LogError("VaM2BlenderExporter: Please attach this plugin to a Person atom.");
                }

                string defaultName = (atom != null ? SanitizeFileName(atom.uid) : "Person");

                exportNameJSON = new JSONStorableString("ExportFolderName", defaultName);
                RegisterString(exportNameJSON);

                exportBodyJSON = new JSONStorableBool("ExportBodyAndSkeleton", true);
                RegisterBool(exportBodyJSON);

                exportMorphsJSON = new JSONStorableBool("ExportMorphsToBlender", true);
                RegisterBool(exportMorphsJSON);

                List<string> presetChoices = new List<string>
                {
                    "Active + Core Face/Body + ARKit 52",
                    "Active Only",
                    "Active + ARKit 52 Only",
                    "Core Face & Body Pack",
                    "All Pure-Vertex Visible (Max 600)"
                };
                morphPresetJSON = new JSONStorableStringChooser("MorphExportPreset", presetChoices, presetChoices[0], "Morph Export Preset");
                RegisterStringChooser(morphPresetJSON);

                morphKeywordFilterJSON = new JSONStorableString("MorphKeywordFilter", "");
                RegisterString(morphKeywordFilterJSON);

                exportClothingJSON = new JSONStorableBool("ExportClothing", true);
                RegisterBool(exportClothingJSON);

                exportHairJSON = new JSONStorableBool("ExportHair", true);
                RegisterBool(exportHairJSON);

                exportTexturesJSON = new JSONStorableBool("ExportTexturesPNG", true);
                RegisterBool(exportTexturesJSON);

                exportHiddenMaterialsJSON = new JSONStorableBool("IncludeHiddenMaterials", false);
                RegisterBool(exportHiddenMaterialsJSON);

                exportClothSimSnapshotJSON = new JSONStorableBool("CaptureLiveSimPose", true);
                RegisterBool(exportClothSimSnapshotJSON);

                centerAtOriginJSON = new JSONStorableBool("CenterCharacterAtOrigin", true);
                RegisterBool(centerAtOriginJSON);

                maxTextureSizeJSON = new JSONStorableFloat("MaxTextureSize", 4096f, 512f, 4096f, true, true);
                RegisterFloat(maxTextureSizeJSON);

                ueIncludeArkit52JSON = new JSONStorableBool("UE_IncludeARKit52", true);
                RegisterBool(ueIncludeArkit52JSON);

                ueBakeEyeLookMorphsJSON = new JSONStorableBool("UE_BakeEyeLookMorphs", true);
                RegisterBool(ueBakeEyeLookMorphsJSON);

                ueIncludeBodyFaceMorphsJSON = new JSONStorableBool("UE_IncludeExtraBodyFaceMorphs", false);
                RegisterBool(ueIncludeBodyFaceMorphsJSON);

                JSONStorableAction exportAction = new JSONStorableAction("ExportNow", OnExportButtonClicked);
                RegisterAction(exportAction);

                JSONStorableAction exportUEAction = new JSONStorableAction("ExportToUENow", OnExportUEButtonClicked);
                RegisterAction(exportUEAction);

                // Round-trip import controls (Blender -> VaM)
                returnPackageJSON = new JSONStorableStringChooser("ReturnPackage", new List<string>(), "", "Blender Return Package");
                RegisterStringChooser(returnPackageJSON);

                importMorphsJSON = new JSONStorableBool("ImportMorphs", true);
                RegisterBool(importMorphsJSON);

                importTexturesJSON = new JSONStorableBool("ImportTextures", true);
                RegisterBool(importTexturesJSON);

                importColorsJSON = new JSONStorableBool("ImportMaterialColors", true);
                RegisterBool(importColorsJSON);

                syncClothesHairJSON = new JSONStorableBool("SyncClothesAndHair", true);
                RegisterBool(syncClothesHairJSON);

                JSONStorableAction refreshReturnAction = new JSONStorableAction("RefreshReturnList", RefreshReturnPackageList);
                RegisterAction(refreshReturnAction);

                JSONStorableAction importBackAction = new JSONStorableAction("ImportFromBlender", OnImportButtonClicked);
                RegisterAction(importBackAction);

                statusTextJSON = new JSONStorableString(
                    "Status",
                    "VaM2Blender & UE v3.0 Ready.\n"
                    + "- Left column: Export -> Blender v3 (with Morphs) OR Direct -> UE5 (Modular GLB + ARKit 52)\n"
                    + "- Right column: Import Edited Morphs & Textures <- Blender v3"
                );

                // =============================================================
                // Left Column: Export to Blender v3 & Direct to UE5
                // =============================================================
                UIDynamicTextField nameField = CreateTextField(exportNameJSON, false);
                if (nameField != null)
                {
                    nameField.height = 60f;
                }

                UIDynamicButton resetNameBtn = CreateButton("Use Atom Name + Timestamp", false);
                if (resetNameBtn != null)
                {
                    resetNameBtn.button.onClick.AddListener(delegate
                    {
                        Atom a = GetContainingAtom();
                        string baseName = (a != null ? SanitizeFileName(a.uid) : "Person");
                        exportNameJSON.val = baseName + "_" + DateTime.Now.ToString("yyyyMMdd_HHmmss");
                    });
                }

                CreateToggle(exportBodyJSON, false);
                CreateToggle(exportMorphsJSON, false);
                UIDynamicPopup presetPopup = CreateScrollablePopup(morphPresetJSON, false);
                if (presetPopup != null)
                {
                    presetPopup.popupPanelHeight = 220f;
                }
                UIDynamicTextField kwField = CreateTextField(morphKeywordFilterJSON, false);
                if (kwField != null)
                {
                    kwField.height = 55f;
                }
                CreateToggle(exportClothingJSON, false);
                CreateToggle(exportHairJSON, false);
                CreateToggle(exportTexturesJSON, false);
                CreateToggle(exportClothSimSnapshotJSON, false);
                CreateToggle(centerAtOriginJSON, false);
                CreateToggle(exportHiddenMaterialsJSON, false);
                CreateSlider(maxTextureSizeJSON, false);

                UIDynamicButton exportBtn = CreateButton("EXPORT PERSON TO BLENDER (v3)", false);
                if (exportBtn != null)
                {
                    exportBtn.height = 64f;
                    exportBtn.buttonColor = new Color(0.22f, 0.72f, 0.36f);
                    exportBtn.textColor = Color.white;
                    exportBtn.button.onClick.AddListener(OnExportButtonClicked);
                }

                CreateToggle(ueIncludeArkit52JSON, false);
                CreateToggle(ueBakeEyeLookMorphsJSON, false);
                CreateToggle(ueIncludeBodyFaceMorphsJSON, false);

                UIDynamicButton exportUEBtn = CreateButton("EXPORT PERSON DIRECTLY TO UE5", false);
                if (exportUEBtn != null)
                {
                    exportUEBtn.height = 64f;
                    exportUEBtn.buttonColor = new Color(0.42f, 0.28f, 0.85f);
                    exportUEBtn.textColor = Color.white;
                    exportUEBtn.button.onClick.AddListener(OnExportUEButtonClicked);
                }

                // =============================================================
                // Right Column: Import Back from Blender (Blender -> VaM) & Log
                // =============================================================
                UIDynamicButton refreshBtn = CreateButton("Refresh Blender Return List", true);
                if (refreshBtn != null)
                {
                    refreshBtn.button.onClick.AddListener(RefreshReturnPackageList);
                }

                UIDynamicPopup retPopup = CreateScrollablePopup(returnPackageJSON, true);
                if (retPopup != null)
                {
                    retPopup.popupPanelHeight = 320f;
                }

                CreateToggle(importMorphsJSON, true);
                CreateToggle(importTexturesJSON, true);
                CreateToggle(importColorsJSON, true);
                CreateToggle(syncClothesHairJSON, true);

                UIDynamicButton importBtn = CreateButton("IMPORT EDITS FROM BLENDER", true);
                if (importBtn != null)
                {
                    importBtn.height = 66f;
                    importBtn.buttonColor = new Color(0.18f, 0.52f, 0.88f);
                    importBtn.textColor = Color.white;
                    importBtn.button.onClick.AddListener(OnImportButtonClicked);
                }

                UIDynamicTextField statusField = CreateTextField(statusTextJSON, true);
                if (statusField != null)
                {
                    statusField.height = 360f;
                }

                // Auto-scan existing Blender return packages on load
                RefreshReturnPackageList();
            }
            catch (Exception ex)
            {
                SuperController.LogError("VaM2BlenderExporter Init error: " + ex);
            }
        }

        private void OnExportButtonClicked()
        {
            if (isExporting || isImporting)
            {
                SetStatus("Another export/import operation is running, please wait...");
                return;
            }
            StartCoroutine(ExportPersonCoroutine());
        }

        private void OnExportUEButtonClicked()
        {
            if (isExporting || isImporting)
            {
                SetStatus("Another export/import operation is running, please wait...");
                return;
            }
            StartCoroutine(ExportPersonToUECoroutine());
        }

        private void OnImportButtonClicked()
        {
            if (isExporting || isImporting)
            {
                SetStatus("Another export/import operation is running, please wait...");
                return;
            }
            StartCoroutine(ImportFromBlenderCoroutine());
        }

        private void SetStatus(string msg)
        {
            if (statusTextJSON != null)
            {
                statusTextJSON.val = msg;
            }
            SuperController.LogMessage("[VaM2Blender] " + msg);
        }

        private IEnumerator ExportPersonCoroutine()
        {
            isExporting = true;
            StringBuilder log = new StringBuilder();

            Atom atom = GetContainingAtom();
            if (atom == null)
            {
                SetStatus("ERROR: Containing atom is null.");
                isExporting = false;
                yield break;
            }

            DAZCharacterSelector dcs = atom.GetStorableByID("geometry") as DAZCharacterSelector;
            if (dcs == null)
            {
                SetStatus("ERROR: Could not find DAZCharacterSelector (geometry) on atom " + atom.uid);
                isExporting = false;
                yield break;
            }

            DAZCharacter selectedChar = dcs.selectedCharacter;
            if (selectedChar == null || selectedChar.skin == null)
            {
                SetStatus("ERROR: Character or DAZSkinV2 is not loaded.");
                isExporting = false;
                yield break;
            }

            DAZSkinV2 skin = selectedChar.skin;
            DAZBones rootBones = dcs.rootBones != null ? dcs.rootBones : selectedChar.rootBonesForSkinning;

            string folderName = SanitizeFileName(exportNameJSON.val);
            if (string.IsNullOrEmpty(folderName))
            {
                folderName = SanitizeFileName(atom.uid) + "_" + DateTime.Now.ToString("yyyyMMdd_HHmmss");
            }

            string exportDir = EXPORT_ROOT + "/" + folderName;
            string texDir = exportDir + "/textures";
            string meshDir = exportDir + "/meshes";
            string hairDir = exportDir + "/hair";

            try
            {
                FileManagerSecure.CreateDirectory(EXPORT_ROOT);
                FileManagerSecure.CreateDirectory(exportDir);
                FileManagerSecure.CreateDirectory(texDir);
                FileManagerSecure.CreateDirectory(meshDir);
                FileManagerSecure.CreateDirectory(hairDir);
            }
            catch (Exception ex)
            {
                SetStatus("ERROR creating export directories: " + ex.Message);
                isExporting = false;
                yield break;
            }

            // Initialize export state
            exportedTextureIdByInstance = new Dictionary<int, string>();
            texturesJsonArray = new JSONArray();
            exportedMaterialIdByInstance = new Dictionary<int, string>();
            materialsJsonArray = new JSONArray();
            boneIdToIndex = new Dictionary<string, int>();
            orderedBones = new List<DAZBone>();
            textureCounter = 0;
            materialCounter = 0;
            bodyVertBoneIdx = null;
            bodyVertBoneWgt = null;
            bodyVertCount = 0;

            JSONClass manifest = new JSONClass();
            manifest["format"] = "VaM2Blender";
            manifest["version"].AsInt = 3;
            manifest["characterName"] = atom.uid;
            manifest["characterDisplayName"] = selectedChar.displayName ?? "";
            manifest["gender"] = dcs.gender.ToString();
            manifest["exportTimestamp"] = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss");
            manifest["coordinateSystem"] = "Unity_LH_YUp";

            // Determine centering offset (horizontal XZ of hip/root in posed space if enabled)
            centerOffset = Vector3.zero;
            if (centerAtOriginJSON.val && dcs.hipBone != null)
            {
                Matrix4x4 hipPose = GetBonePosedMatrix(dcs.hipBone);
                Vector3 hipPos = hipPose.GetColumn(3);
                centerOffset = new Vector3(hipPos.x, 0f, hipPos.z);
            }
            manifest["centerOffset"] = Vec3ToJson(centerOffset);

            SetStatus("1/5 Exporting skeleton & bone transforms...");
            yield return null;

            // 1. Export Skeleton
            JSONArray bonesArray = new JSONArray();
            try
            {
                CollectOrderedBones(rootBones);
                for (int i = 0; i < orderedBones.Count; i++)
                {
                    DAZBone b = orderedBones[i];
                    boneIdToIndex[b.id] = i;

                    Matrix4x4 restMat = b.morphedLocalToWorldMatrix;
                    Matrix4x4 poseMat = GetBonePosedMatrix(b);

                    // Apply centerOffset to poseMat only (rest pose is already centered near origin)
                    if (centerOffset != Vector3.zero)
                    {
                        poseMat.m03 -= centerOffset.x;
                        poseMat.m13 -= centerOffset.y;
                        poseMat.m23 -= centerOffset.z;
                    }

                    JSONClass bj = new JSONClass();
                    bj["id"] = b.id;
                    bj["name"] = b.name;
                    bj["parentId"] = (b.parentBone != null && boneIdToIndex.ContainsKey(b.parentBone.id)) ? b.parentBone.id : (b.parentBone != null ? b.parentBone.id : "");
                    bj["restMatrix"] = MatrixToJson(restMat);
                    bj["poseMatrix"] = MatrixToJson(poseMat);
                    bonesArray.Add(bj);
                }
                manifest["bones"] = bonesArray;
                log.AppendLine("Bones: " + orderedBones.Count);
            }
            catch (Exception ex)
            {
                SuperController.LogError("VaM2Blender skeleton export error: " + ex);
                log.AppendLine("Skeleton error: " + ex.Message);
            }

            JSONArray meshesArray = new JSONArray();
            JSONArray simHairsArray = new JSONArray();

            // 2. Export Body Mesh + Weights + Materials
            if (exportBodyJSON.val)
            {
                SetStatus("2/5 Exporting body mesh, weights & skin textures...");
                yield return null;

                try
                {
                    JSONClass bodyJson = ExportBodySkin(skin, meshDir, texDir, log);
                    if (bodyJson != null)
                    {
                        meshesArray.Add(bodyJson);
                    }
                }
                catch (Exception ex)
                {
                    SuperController.LogError("VaM2Blender body export error: " + ex);
                    log.AppendLine("Body error: " + ex.Message);
                }
            }
            yield return null;

            // 2b. Export Pure-Vertex Body Morphs + ARKit 52 (v3.0 V2BK)
            if (exportBodyJSON.val && exportMorphsJSON.val)
            {
                SetStatus("2b/5 Exporting VaM morphs & ARKit 52 targets (.v2bmk)...");
                yield return null;
                yield return StartCoroutine(ExportBodyMorphsV2BKCoroutine(dcs, skin, meshDir, manifest, log));
            }
            yield return null;

            // 3. Export Active Clothing
            if (exportClothingJSON.val && dcs.clothingItems != null)
            {
                int clothIdx = 0;
                List<DAZClothingItem> activeClothes = new List<DAZClothingItem>();
                for (int i = 0; i < dcs.clothingItems.Length; i++)
                {
                    DAZClothingItem ci = dcs.clothingItems[i];
                    if (ci != null && ci.active && ci.gameObject.activeInHierarchy)
                    {
                        activeClothes.Add(ci);
                    }
                }

                for (int i = 0; i < activeClothes.Count; i++)
                {
                    DAZClothingItem ci = activeClothes[i];
                    SetStatus("3/5 Exporting clothing (" + (i + 1) + "/" + activeClothes.Count + "): " + ci.displayName);
                    yield return null;

                    try
                    {
                        ExportDynamicItemMeshes(ci, "clothing", ref clothIdx, meshDir, texDir, meshesArray, log);
                    }
                    catch (Exception ex)
                    {
                        SuperController.LogError("VaM2Blender clothing error (" + ci.displayName + "): " + ex);
                        log.AppendLine("Clothing error (" + ci.displayName + "): " + ex.Message);
                    }
                }
            }

            // 4. Export Active Hair (Both Mesh Hair & GPUTools Sim Hair)
            if (exportHairJSON.val && dcs.hairItems != null)
            {
                int hairMeshIdx = 0;
                int simHairIdx = 0;
                List<DAZHairGroup> activeHairs = new List<DAZHairGroup>();
                for (int i = 0; i < dcs.hairItems.Length; i++)
                {
                    DAZHairGroup hi = dcs.hairItems[i];
                    if (hi != null && hi.active && hi.gameObject.activeInHierarchy)
                    {
                        activeHairs.Add(hi);
                    }
                }

                for (int i = 0; i < activeHairs.Count; i++)
                {
                    DAZHairGroup hi = activeHairs[i];
                    SetStatus("4/5 Exporting hair (" + (i + 1) + "/" + activeHairs.Count + "): " + hi.displayName);
                    yield return null;

                    try
                    {
                        // Mesh hair / scalp / hair accessories
                        ExportDynamicItemMeshes(hi, "hair_mesh", ref hairMeshIdx, meshDir, texDir, meshesArray, log);
                    }
                    catch (Exception ex)
                    {
                        SuperController.LogError("VaM2Blender hair mesh error (" + hi.displayName + "): " + ex);
                        log.AppendLine("Hair mesh error (" + hi.displayName + "): " + ex.Message);
                    }

                    // Dynamic GPUTools Sim Hair strands
                    HairSettings[] hairSettingsArr = hi.GetComponentsInChildren<HairSettings>(false);
                    for (int h = 0; h < hairSettingsArr.Length; h++)
                    {
                        HairSettings hs = hairSettingsArr[h];
                        if (hs == null || !hs.gameObject.activeInHierarchy) continue;

                        try
                        {
                            JSONClass shJson = ExportSimHair(hi, hs, dcs, ref simHairIdx, hairDir, log);
                            if (shJson != null)
                            {
                                simHairsArray.Add(shJson);
                            }
                        }
                        catch (Exception ex)
                        {
                            SuperController.LogError("VaM2Blender sim hair error (" + hi.displayName + "): " + ex);
                            log.AppendLine("Sim hair error (" + hi.displayName + "): " + ex.Message);
                        }
                        yield return null;
                    }
                }
            }

            // 5. Write Manifest
            SetStatus("5/5 Writing manifest.json...");
            yield return null;

            manifest["textures"] = texturesJsonArray;
            manifest["materials"] = materialsJsonArray;
            manifest["meshes"] = meshesArray;
            manifest["simHairs"] = simHairsArray;

            try
            {
                string manifestPath = exportDir + "/manifest.json";
                FileManagerSecure.WriteAllText(manifestPath, manifest.ToString(""));
                string fullPath = FileManagerSecure.GetFullPath(exportDir);

                string summary = "EXPORT COMPLETE!\n"
                    + "Output folder:\n" + fullPath + "\n\n"
                    + "Summary:\n"
                    + "- Bones: " + orderedBones.Count + "\n"
                    + "- Meshes: " + meshesArray.Count + "\n"
                    + "- Sim Hair Groups: " + simHairsArray.Count + "\n"
                    + "- Materials: " + materialsJsonArray.Count + "\n"
                    + "- Textures (PNG): " + texturesJsonArray.Count + "\n\n"
                    + log.ToString();

                SetStatus(summary);
            }
            catch (Exception ex)
            {
                SetStatus("ERROR writing manifest.json: " + ex.Message);
            }

            isExporting = false;
        }

        // =====================================================================
        // Skeleton Helpers
        // =====================================================================

        private void CollectOrderedBones(DAZBones rootBones)
        {
            if (rootBones == null || rootBones.dazBones == null) return;

            HashSet<DAZBone> visited = new HashSet<DAZBone>();
            List<DAZBone> all = new List<DAZBone>(rootBones.dazBones);

            // Topological sort: ensure parent always precedes child
            bool progress = true;
            while (progress)
            {
                progress = false;
                for (int i = 0; i < all.Count; i++)
                {
                    DAZBone b = all[i];
                    if (b == null || visited.Contains(b)) continue;
                    if (b.parentBone == null || visited.Contains(b.parentBone) || !all.Contains(b.parentBone))
                    {
                        visited.Add(b);
                        orderedBones.Add(b);
                        progress = true;
                    }
                }
            }
            // Any remaining bones (safety against cycles)
            for (int i = 0; i < all.Count; i++)
            {
                DAZBone b = all[i];
                if (b != null && !visited.Contains(b))
                {
                    visited.Add(b);
                    orderedBones.Add(b);
                }
            }
        }

        private Matrix4x4 GetBonePosedMatrix(DAZBone b)
        {
            if (b == null) return Matrix4x4.identity;
            // b.transform.localToWorldMatrix captures live world position, rotation AND character general scale
            return b.transform.localToWorldMatrix;
        }

        // =====================================================================
        // Body Skin Export (DAZSkinV2)
        // =====================================================================

        private JSONClass ExportBodySkin(DAZSkinV2 skin, string meshDir, string texDir, StringBuilder log)
        {
            DAZMesh dazMesh = skin.dazMesh;
            if (dazMesh == null) return null;

            int numUVVerts = dazMesh.numUVVertices;
            if (numUVVerts <= 0) return null;

            // Rest pose vertices (morphed T/A-pose): MUST use morphedUVVertices (visibleMorphedUVVertices is stale under GPU skinning!)
            Vector3[] restVerts = dazMesh.morphedUVVertices;
            if (restVerts == null || restVerts.Length != numUVVerts)
                restVerts = dazMesh.rawMorphedUVVertices;
            if (restVerts == null || restVerts.Length != numUVVerts)
                restVerts = dazMesh.UVVertices;

            // Live posed vertices (from GPU buffer if GPU skinning, else CPU arrays)
            Vector3[] posedVerts = null;
            if (exportClothSimSnapshotJSON.val)
            {
                posedVerts = TryReadSkinLiveVerts(skin, numUVVerts);
                if (posedVerts != null && centerOffset != Vector3.zero)
                {
                    for (int i = 0; i < posedVerts.Length; i++)
                    {
                        posedVerts[i] -= centerOffset;
                    }
                }
            }

            Vector3[] normals = dazMesh.morphedUVNormals;
            if (normals == null || normals.Length != numUVVerts)
                normals = dazMesh.UVNormals;

            Vector2[] uvs = dazMesh.UV;
            if (uvs == null || uvs.Length != numUVVerts)
                uvs = dazMesh.OrigUV;

            // Materials
            Material[] mats = (skin.GPUmaterials != null && skin.GPUmaterials.Length > 0) ? skin.GPUmaterials : dazMesh.materials;
            bool[] matsEnabled = (skin.materialsEnabled != null && skin.materialsEnabled.Length > 0) ? skin.materialsEnabled : dazMesh.materialsEnabled;
            string[] matNames = (skin.materialNames != null && skin.materialNames.Length > 0) ? skin.materialNames : dazMesh.materialNames;

            List<string> matIds = new List<string>();
            List<bool> matVisList = new List<bool>();
            int matCount = mats != null ? mats.Length : 0;
            for (int m = 0; m < matCount; m++)
            {
                bool enabled = (matsEnabled == null || m >= matsEnabled.Length) ? true : matsEnabled[m];
                bool isHiddenShader = IsHiddenMaterial(mats[m]);
                bool visible = enabled && !isHiddenShader;
                matVisList.Add(visible);

                string mName = (matNames != null && m < matNames.Length && !string.IsNullOrEmpty(matNames[m]))
                    ? matNames[m]
                    : (mats[m] != null ? mats[m].name : ("BodyMat_" + m));

                if (visible || exportHiddenMaterialsJSON.val)
                {
                    matIds.Add(ExportMaterial(mats[m], mName, !visible, texDir));
                }
                else
                {
                    matIds.Add("");
                }
            }

            // Build bone weights (top 4 influences per vertex)
            ushort[] wBoneIdx;
            float[] wBoneWgt;
            BuildBodySkinWeights(skin, dazMesh, out wBoneIdx, out wBoneWgt);

            // Cache for clothing weight transfer
            bodyVertBoneIdx = wBoneIdx;
            bodyVertBoneWgt = wBoneWgt;
            bodyVertCount = numUVVerts;

            // Collect faces (preserving quads!)
            List<byte> faceVertCounts;
            List<short> faceMatIndices;
            List<uint> faceIndices;
            CollectDAZMeshFaces(dazMesh, matVisList, out faceVertCounts, out faceMatIndices, out faceIndices);

            // Write binary .v2bm
            string relFile = "meshes/body.v2bm";
            byte[] bin = BuildMeshBinary(
                restVerts,
                posedVerts,
                normals,
                uvs,
                faceVertCounts,
                faceMatIndices,
                faceIndices,
                wBoneIdx,
                wBoneWgt
            );
            FileManagerSecure.WriteAllBytes(meshDir + "/body.v2bm", bin);

            // v2.0 Round-Trip: Write exact UV-vertex -> Base-vertex index map (V2BR) so Blender can emit native .vmi/.vmb morphs
            string rtRelFile = "meshes/body_roundtrip.bin";
            int numBaseVerts = dazMesh.numBaseVertices;
            try
            {
                byte[] rtBin = BuildRoundTripBinary(dazMesh);
                if (rtBin != null)
                {
                    FileManagerSecure.WriteAllBytes(meshDir + "/body_roundtrip.bin", rtBin);
                }
                else
                {
                    rtRelFile = "";
                }
            }
            catch (Exception rtEx)
            {
                rtRelFile = "";
                SuperController.LogMessage("[VaM2Blender] Round-trip map skipped: " + rtEx.Message);
            }

            JSONClass mj = new JSONClass();
            mj["id"] = "body";
            mj["name"] = "Body";
            mj["category"] = "body";
            mj["itemUid"] = skin.skinId ?? "body";
            mj["file"] = relFile;
            if (!string.IsNullOrEmpty(rtRelFile))
            {
                mj["roundtripFile"] = rtRelFile;
            }
            mj["numBaseVertices"].AsInt = numBaseVerts;
            mj["vertexCount"].AsInt = numUVVerts;
            mj["faceCount"].AsInt = faceVertCounts.Count;
            mj["hasRestPose"].AsBool = (restVerts != null);
            mj["hasPosedVerts"].AsBool = (posedVerts != null);
            mj["hasClothSim"].AsBool = false;
            mj["hasWeights"].AsBool = (wBoneIdx != null);
            mj["rigidBoneId"] = "";

            JSONArray matIdArr = new JSONArray();
            JSONArray matEnArr = new JSONArray();
            for (int m = 0; m < matIds.Count; m++)
            {
                matIdArr.Add(matIds[m]);
                matEnArr.Add(new JSONData(matVisList[m]));
            }
            mj["materialIds"] = matIdArr;
            mj["materialsEnabled"] = matEnArr;

            log.AppendLine("Body: " + numUVVerts + " verts, " + faceVertCounts.Count + " faces");
            return mj;
        }

        private Vector3[] TryReadSkinLiveVerts(DAZSkinV2 skin, int expectedCount)
        {
            try
            {
                // Prefer smoothed GPU buffer if populated
                ComputeBuffer cb = null;
                if (skin.smoothedVertsBuffer != null && skin.smoothedVertsBuffer.count >= expectedCount)
                    cb = skin.smoothedVertsBuffer;
                else if (skin.PreCalculatedVerticesBuffer != null && skin.PreCalculatedVerticesBuffer.ComputeBuffer != null && skin.PreCalculatedVerticesBuffer.Count >= expectedCount)
                    cb = skin.PreCalculatedVerticesBuffer.ComputeBuffer;
                else if (skin.delayedVertsBuffer != null && skin.delayedVertsBuffer.count >= expectedCount)
                    cb = skin.delayedVertsBuffer;
                else if (skin.rawVertsBuffer != null && skin.rawVertsBuffer.count >= expectedCount)
                    cb = skin.rawVertsBuffer;

                if (cb != null)
                {
                    Vector3[] raw = new Vector3[cb.count];
                    cb.GetData(raw);
                    if (HasNonZeroData(raw, expectedCount))
                    {
                        if (raw.Length == expectedCount) return raw;
                        Vector3[] trimmed = new Vector3[expectedCount];
                        Array.Copy(raw, trimmed, expectedCount);
                        return trimmed;
                    }
                }

                if (skin.drawVerts != null && skin.drawVerts.Length >= expectedCount && HasNonZeroData(skin.drawVerts, expectedCount))
                {
                    Vector3[] copy = new Vector3[expectedCount];
                    Array.Copy(skin.drawVerts, copy, expectedCount);
                    return copy;
                }

                if (skin.rawSkinnedVerts != null && skin.rawSkinnedVerts.Length >= expectedCount && HasNonZeroData(skin.rawSkinnedVerts, expectedCount))
                {
                    Vector3[] copy = new Vector3[expectedCount];
                    Array.Copy(skin.rawSkinnedVerts, copy, expectedCount);
                    return copy;
                }
            }
            catch (Exception ex)
            {
                SuperController.LogMessage("[VaM2Blender] Note: Could not read GPU skin verts (" + ex.Message + "), using rest pose.");
            }
            return null;
        }

        private void BuildBodySkinWeights(DAZSkinV2 skin, DAZMesh dazMesh, out ushort[] outBoneIdx, out float[] outBoneWgt)
        {
            int numUVVerts = dazMesh.numUVVertices;
            int numBaseVerts = dazMesh.numBaseVertices;
            outBoneIdx = new ushort[numUVVerts * 4];
            outBoneWgt = new float[numUVVerts * 4];
            for (int i = 0; i < outBoneIdx.Length; i++) outBoneIdx[i] = 0xFFFF;

            if (skin.nodes == null || orderedBones.Count == 0) return;

            // Build bone children map for DAZ Triax Hierarchical -> Linear Blend Skinning conversion
            int numBones = orderedBones.Count;
            List<int>[] childrenOf = new List<int>[numBones];
            for (int b = 0; b < numBones; b++) childrenOf[b] = new List<int>();
            for (int b = 0; b < numBones; b++)
            {
                DAZBone parent = orderedBones[b].parentBone;
                int pIdx;
                if (parent != null && boneIdToIndex.TryGetValue(parent.id, out pIdx))
                {
                    childrenOf[pIdx].Add(b);
                }
            }

            // Accumulate per-vertex raw weights: Dictionary<boneIndex, weight>
            Dictionary<int, float>[] rawWeights = new Dictionary<int, float>[numUVVerts];
            bool useGeneral = skin.hasGeneralWeights && skin.useGeneralWeights;

            for (int n = 0; n < skin.nodes.Length; n++)
            {
                DAZSkinV2Node node = skin.nodes[n];
                if (node == null) continue;

                int boneIdx;
                if (!boneIdToIndex.TryGetValue(node.id, out boneIdx))
                {
                    if (string.IsNullOrEmpty(node.name) || !boneIdToIndex.TryGetValue(node.name, out boneIdx))
                        continue;
                }

                // Fully weighted vertices
                if (node.fullyWeightedVertices != null)
                {
                    for (int k = 0; k < node.fullyWeightedVertices.Length; k++)
                    {
                        int v = node.fullyWeightedVertices[k];
                        if (v < 0 || v >= numUVVerts) continue;
                        SetMaxVertexWeight(rawWeights, v, boneIdx, 1.0f);
                    }
                }

                // General weights (Genesis 3/8 LBS weights)
                if (useGeneral && node.generalWeights != null && node.generalWeights.Length > 0)
                {
                    for (int k = 0; k < node.generalWeights.Length; k++)
                    {
                        DAZSkinV2GeneralVertexWeights gw = node.generalWeights[k];
                        if (gw == null || gw.vertex < 0 || gw.vertex >= numUVVerts || gw.weight <= 0.0001f) continue;
                        SetMaxVertexWeight(rawWeights, gw.vertex, boneIdx, Mathf.Clamp01(gw.weight));
                    }
                }
                else if (node.weights != null && node.weights.Length > 0)
                {
                    // DAZ Triax hierarchical weights (Genesis 2):
                    // Median of (xweight, yweight, zweight) ignores the single twist axis and extracts exact bend weight!
                    for (int k = 0; k < node.weights.Length; k++)
                    {
                        DAZSkinV2VertexWeights tw = node.weights[k];
                        if (tw == null || tw.vertex < 0 || tw.vertex >= numUVVerts) continue;
                        float w = Median3(tw.xweight, tw.yweight, tw.zweight);
                        if (w <= 0.0001f) continue;
                        SetMaxVertexWeight(rawWeights, tw.vertex, boneIdx, Mathf.Clamp01(w));
                    }
                }
                else if (node.generalWeights != null && node.generalWeights.Length > 0)
                {
                    for (int k = 0; k < node.generalWeights.Length; k++)
                    {
                        DAZSkinV2GeneralVertexWeights gw = node.generalWeights[k];
                        if (gw == null || gw.vertex < 0 || gw.vertex >= numUVVerts || gw.weight <= 0.0001f) continue;
                        SetMaxVertexWeight(rawWeights, gw.vertex, boneIdx, Mathf.Clamp01(gw.weight));
                    }
                }
            }

            // Convert DAZ Triax hierarchical weights -> standard Linear Blend Skinning (LBS) weights:
            // LBS[b, v] = max(0, H[b, v] - sum_{c in children(b)} H[c, v])
            Dictionary<int, float>[] vertWeights;
            if (!useGeneral)
            {
                vertWeights = new Dictionary<int, float>[numUVVerts];
                for (int v = 0; v < numUVVerts; v++)
                {
                    Dictionary<int, float> hDict = rawWeights[v];
                    if (hDict == null || hDict.Count == 0) continue;

                    Dictionary<int, float> lbsDict = new Dictionary<int, float>(4);
                    foreach (KeyValuePair<int, float> kv in hDict)
                    {
                        int b = kv.Key;
                        float hVal = kv.Value;
                        float childSum = 0f;
                        List<int> kids = childrenOf[b];
                        for (int c = 0; c < kids.Count; c++)
                        {
                            float cw;
                            if (hDict.TryGetValue(kids[c], out cw))
                            {
                                childSum += cw;
                            }
                        }
                        float lbs = hVal - childSum;
                        if (lbs > 0.0005f)
                        {
                            lbsDict[b] = lbs;
                        }
                    }
                    if (lbsDict.Count > 0)
                    {
                        vertWeights[v] = lbsDict;
                    }
                }
            }
            else
            {
                vertWeights = rawWeights;
            }

            // Copy base vertex weights to UV seam duplicate vertices
            DAZVertexMap[] baseToUV = dazMesh.baseVerticesToUVVertices;
            if (baseToUV != null)
            {
                for (int i = 0; i < baseToUV.Length; i++)
                {
                    DAZVertexMap map = baseToUV[i];
                    if (map == null) continue;
                    int fromV = map.fromvert;
                    int toV = map.tovert;
                    if (fromV >= 0 && fromV < numUVVerts && toV >= 0 && toV < numUVVerts)
                    {
                        if (vertWeights[toV] == null && vertWeights[fromV] != null)
                        {
                            vertWeights[toV] = vertWeights[fromV];
                        }
                    }
                }
            }

            // Also check uvVertToBaseVert map if any UV vert still missing
            Dictionary<int, int> uvToBase = dazMesh.uvVertToBaseVert;
            if (uvToBase != null)
            {
                for (int v = numBaseVerts; v < numUVVerts; v++)
                {
                    if (vertWeights[v] == null)
                    {
                        int baseV;
                        if (uvToBase.TryGetValue(v, out baseV) && baseV >= 0 && baseV < numUVVerts && vertWeights[baseV] != null)
                        {
                            vertWeights[v] = vertWeights[baseV];
                        }
                    }
                }
            }

            // Fallback: skin.strongestDAZBone for any unweighted vertex
            DAZBone[] strongest = skin.strongestDAZBone;
            for (int v = 0; v < numUVVerts; v++)
            {
                if (vertWeights[v] == null || vertWeights[v].Count == 0)
                {
                    if (strongest != null && v < strongest.Length && strongest[v] != null)
                    {
                        int bi;
                        if (boneIdToIndex.TryGetValue(strongest[v].id, out bi))
                        {
                            AddVertexWeight(vertWeights, v, bi, 1.0f);
                        }
                    }
                }
            }

            // Pack top 4 influences normalized per vertex
            PackTop4Weights(vertWeights, numUVVerts, outBoneIdx, outBoneWgt);
        }

        private void SetMaxVertexWeight(Dictionary<int, float>[] table, int v, int boneIdx, float weight)
        {
            Dictionary<int, float> dict = table[v];
            if (dict == null)
            {
                dict = new Dictionary<int, float>(4);
                table[v] = dict;
            }
            float cur;
            if (!dict.TryGetValue(boneIdx, out cur) || weight > cur)
                dict[boneIdx] = weight;
        }

        private static float Median3(float a, float b, float c)
        {
            float mn = Mathf.Min(a, Mathf.Min(b, c));
            float mx = Mathf.Max(a, Mathf.Max(b, c));
            return (a + b + c) - mn - mx;
        }

        private void AddVertexWeight(Dictionary<int, float>[] table, int v, int boneIdx, float weight)
        {
            Dictionary<int, float> dict = table[v];
            if (dict == null)
            {
                dict = new Dictionary<int, float>(4);
                table[v] = dict;
            }
            float cur;
            if (dict.TryGetValue(boneIdx, out cur))
                dict[boneIdx] = cur + weight;
            else
                dict[boneIdx] = weight;
        }

        private void PackTop4Weights(Dictionary<int, float>[] table, int vertCount, ushort[] outBoneIdx, float[] outBoneWgt)
        {
            for (int v = 0; v < vertCount; v++)
            {
                Dictionary<int, float> dict = table[v];
                if (dict == null || dict.Count == 0) continue;

                int[] topIdx = new int[4] { -1, -1, -1, -1 };
                float[] topWgt = new float[4] { 0f, 0f, 0f, 0f };

                foreach (KeyValuePair<int, float> kv in dict)
                {
                    float w = kv.Value;
                    if (w <= 0.0001f) continue;

                    // Insert into sorted top-4
                    for (int slot = 0; slot < 4; slot++)
                    {
                        if (w > topWgt[slot])
                        {
                            for (int shift = 3; shift > slot; shift--)
                            {
                                topIdx[shift] = topIdx[shift - 1];
                                topWgt[shift] = topWgt[shift - 1];
                            }
                            topIdx[slot] = kv.Key;
                            topWgt[slot] = w;
                            break;
                        }
                    }
                }

                float sum = topWgt[0] + topWgt[1] + topWgt[2] + topWgt[3];
                if (sum > 0.00001f)
                {
                    float inv = 1.0f / sum;
                    int bOffset = v * 4;
                    for (int slot = 0; slot < 4; slot++)
                    {
                        if (topIdx[slot] >= 0)
                        {
                            outBoneIdx[bOffset + slot] = (ushort)topIdx[slot];
                            outBoneWgt[bOffset + slot] = topWgt[slot] * inv;
                        }
                    }
                }
            }
        }

        // =====================================================================
        // Clothing & Mesh Hair Export (DAZDynamicItem)
        // =====================================================================

        private void ExportDynamicItemMeshes(
            DAZDynamicItem item,
            string category,
            ref int partIndex,
            string meshDir,
            string texDir,
            JSONArray meshesArray,
            StringBuilder log)
        {
            HashSet<DAZMesh> handledDazMeshes = new HashSet<DAZMesh>();
            HashSet<GameObject> handledGOs = new HashSet<GameObject>();

            // Map ClothSimControls inside this item for live cloth simulation capture
            ClothSimControl[] clothSims = item.GetComponentsInChildren<ClothSimControl>(false);

            // 1) DAZSkinWrap components (standard VaM clothing & wrapped hair meshes)
            DAZSkinWrap[] wraps = item.GetComponentsInChildren<DAZSkinWrap>(false);
            for (int i = 0; i < wraps.Length; i++)
            {
                DAZSkinWrap wrap = wraps[i];
                if (wrap == null || !wrap.gameObject.activeInHierarchy || !wrap.draw || wrap.renderSuspend) continue;
                if (wrap.dazMesh == null) continue;

                handledDazMeshes.Add(wrap.dazMesh);
                handledGOs.Add(wrap.gameObject);
                handledGOs.Add(wrap.dazMesh.gameObject);

                ClothSimControl matchingSim = FindMatchingClothSim(clothSims, wrap);

                partIndex++;
                string partId = category + "_" + partIndex + "_" + SanitizeFileName(item.displayName);
                if (wraps.Length > 1) partId += "_" + i;

                JSONClass mj = ExportSkinWrapMesh(item, wrap, matchingSim, category, partId, meshDir, texDir, log);
                if (mj != null) meshesArray.Add(mj);
            }

            // 2) Standalone DAZMesh components (rigid shoes, glasses, accessories, scalp meshes)
            DAZMesh[] dazMeshes = item.GetComponentsInChildren<DAZMesh>(false);
            for (int i = 0; i < dazMeshes.Length; i++)
            {
                DAZMesh dm = dazMeshes[i];
                if (dm == null || handledDazMeshes.Contains(dm) || !dm.gameObject.activeInHierarchy || dm.renderSuspend) continue;
                // Check if actually drawn
                MeshRenderer mr = dm.GetComponent<MeshRenderer>();
                bool isDrawn = dm.drawUVMappedMesh || dm.drawMorphedUVMappedMesh || dm.drawVisibleMorphedUVMappedMesh || (mr != null && mr.enabled);
                if (!isDrawn) continue;

                handledDazMeshes.Add(dm);
                handledGOs.Add(dm.gameObject);

                partIndex++;
                string partId = category + "_" + partIndex + "_" + SanitizeFileName(item.displayName) + "_dm" + i;
                JSONClass mj = ExportStandaloneDAZMesh(item, dm, category, partId, meshDir, texDir, log);
                if (mj != null) meshesArray.Add(mj);
            }

            // 3) Plain Unity MeshFilter + MeshRenderer (custom prop accessories / rigid hairpieces)
            MeshRenderer[] renderers = item.GetComponentsInChildren<MeshRenderer>(false);
            for (int i = 0; i < renderers.Length; i++)
            {
                MeshRenderer mr = renderers[i];
                if (mr == null || !mr.enabled || !mr.gameObject.activeInHierarchy) continue;
                if (handledGOs.Contains(mr.gameObject)) continue;
                // Skip GPUTools HairRender (handled by SimHair exporter)
                if (mr.GetComponent<GPUTools.Hair.Scripts.Runtime.Render.HairRender>() != null) continue;
                if (mr.GetComponent<DAZSkinWrap>() != null || mr.GetComponent<DAZMesh>() != null) continue;

                MeshFilter mf = mr.GetComponent<MeshFilter>();
                if (mf == null || mf.sharedMesh == null || mf.sharedMesh.vertexCount == 0) continue;

                handledGOs.Add(mr.gameObject);
                partIndex++;
                string partId = category + "_" + partIndex + "_" + SanitizeFileName(item.displayName) + "_mr" + i;
                JSONClass mj = ExportUnityMeshRenderer(item, mf, mr, category, partId, meshDir, texDir, log);
                if (mj != null) meshesArray.Add(mj);
            }
        }

        private ClothSimControl FindMatchingClothSim(ClothSimControl[] clothSims, DAZSkinWrap wrap)
        {
            if (clothSims == null || wrap == null) return null;
            for (int i = 0; i < clothSims.Length; i++)
            {
                ClothSimControl cs = clothSims[i];
                if (cs == null || !cs.gameObject.activeInHierarchy) continue;
                if (cs.clothSettings != null && cs.clothSettings.MeshProvider != null && cs.clothSettings.MeshProvider.PreCalcProvider == wrap)
                    return cs;
                if (cs.gameObject == wrap.gameObject)
                    return cs;
            }
            return null;
        }

        private JSONClass ExportSkinWrapMesh(
            DAZDynamicItem item,
            DAZSkinWrap wrap,
            ClothSimControl clothSim,
            string category,
            string partId,
            string meshDir,
            string texDir,
            StringBuilder log)
        {
            DAZMesh dazMesh = wrap.dazMesh;
            int numUVVerts = dazMesh.numUVVertices;
            if (numUVVerts <= 0) return null;

            // Rest pose vertices
            Vector3[] restVerts = null;
            Mesh startMesh = wrap.GetStartMesh();
            if (startMesh != null && startMesh.vertexCount == numUVVerts)
            {
                restVerts = startMesh.vertices;
            }
            if (restVerts == null || restVerts.Length != numUVVerts)
                restVerts = dazMesh.morphedUVVertices;
            if (restVerts == null || restVerts.Length != numUVVerts)
                restVerts = dazMesh.rawMorphedUVVertices;
            if (restVerts == null || restVerts.Length != numUVVerts)
                restVerts = dazMesh.UVVertices;

            // Live posed / cloth-simulated vertices
            bool isClothSimActive = (clothSim != null && clothSim.simEnabledJSON != null && clothSim.simEnabledJSON.val);
            Vector3[] posedVerts = null;
            if (exportClothSimSnapshotJSON.val)
            {
                posedVerts = TryReadSkinWrapLiveVerts(wrap, clothSim, numUVVerts, restVerts);
                if (posedVerts != null && centerOffset != Vector3.zero)
                {
                    for (int i = 0; i < posedVerts.Length; i++)
                    {
                        posedVerts[i] -= centerOffset;
                    }
                }
            }

            Vector3[] normals = dazMesh.morphedUVNormals;
            if (normals == null || normals.Length != numUVVerts) normals = dazMesh.UVNormals;
            Vector2[] uvs = dazMesh.UV;
            if (uvs == null || uvs.Length != numUVVerts) uvs = dazMesh.OrigUV;

            // Materials
            Material[] mats = (wrap.GPUmaterials != null && wrap.GPUmaterials.Length > 0) ? wrap.GPUmaterials : dazMesh.materials;
            bool[] matsEnabled = (wrap.materialsEnabled != null && wrap.materialsEnabled.Length > 0) ? wrap.materialsEnabled : dazMesh.materialsEnabled;
            string[] matNames = (wrap.materialNames != null && wrap.materialNames.Length > 0) ? wrap.materialNames : dazMesh.materialNames;

            List<string> matIds = new List<string>();
            List<bool> matVisList = new List<bool>();
            int matCount = mats != null ? mats.Length : 0;
            for (int m = 0; m < matCount; m++)
            {
                bool enabled = (matsEnabled == null || m >= matsEnabled.Length) ? true : matsEnabled[m];
                bool visible = enabled && !IsHiddenMaterial(mats[m]);
                matVisList.Add(visible);

                string mName = (matNames != null && m < matNames.Length && !string.IsNullOrEmpty(matNames[m]))
                    ? (item.displayName + "_" + matNames[m])
                    : (item.displayName + "_Mat_" + m);

                if (visible || exportHiddenMaterialsJSON.val)
                    matIds.Add(ExportMaterial(mats[m], mName, !visible, texDir));
                else
                    matIds.Add("");
            }

            // Collect faces
            List<byte> faceVertCounts;
            List<short> faceMatIndices;
            List<uint> faceIndices;
            CollectDAZMeshFaces(dazMesh, matVisList, out faceVertCounts, out faceMatIndices, out faceIndices);
            if (faceVertCounts.Count == 0) return null;

            // Transfer bone weights from DAZSkinWrapStore (wrapVertices -> body skin bone weights)
            ushort[] wBoneIdx = null;
            float[] wBoneWgt = null;
            string rigidBoneId = "";
            if (wrap.wrapStore != null && wrap.wrapStore.wrapVertices != null && bodyVertBoneIdx != null && bodyVertCount > 0)
            {
                TransferSkinWrapWeights(wrap.wrapStore.wrapVertices, dazMesh, out wBoneIdx, out wBoneWgt);
            }
            else if (item.drawRigidOnBone != null)
            {
                rigidBoneId = item.drawRigidOnBone.id;
            }

            string fileName = partId + ".v2bm";
            byte[] bin = BuildMeshBinary(restVerts, posedVerts, normals, uvs, faceVertCounts, faceMatIndices, faceIndices, wBoneIdx, wBoneWgt);
            FileManagerSecure.WriteAllBytes(meshDir + "/" + fileName, bin);

            JSONClass mj = new JSONClass();
            mj["id"] = partId;
            mj["name"] = item.displayName;
            mj["category"] = category;
            mj["itemUid"] = item.uid ?? "";
            mj["file"] = "meshes/" + fileName;
            mj["vertexCount"].AsInt = numUVVerts;
            mj["faceCount"].AsInt = faceVertCounts.Count;
            mj["hasRestPose"].AsBool = (restVerts != null);
            mj["hasPosedVerts"].AsBool = (posedVerts != null);
            mj["hasClothSim"].AsBool = isClothSimActive;
            mj["hasWeights"].AsBool = (wBoneIdx != null);
            mj["rigidBoneId"] = rigidBoneId;

            JSONArray matIdArr = new JSONArray();
            JSONArray matEnArr = new JSONArray();
            for (int m = 0; m < matIds.Count; m++)
            {
                matIdArr.Add(matIds[m]);
                matEnArr.Add(new JSONData(matVisList[m]));
            }
            mj["materialIds"] = matIdArr;
            mj["materialsEnabled"] = matEnArr;

            log.AppendLine("  " + category + " [" + item.displayName + "]: " + numUVVerts + " verts, " + faceVertCounts.Count + " faces" + (clothSim != null && clothSim.simEnabledJSON != null && clothSim.simEnabledJSON.val ? " (ClothSim)" : ""));
            return mj;
        }

        private Vector3[] TryReadSkinWrapLiveVerts(DAZSkinWrap wrap, ClothSimControl clothSim, int expectedCount, Vector3[] restVerts)
        {
            // Priority 1: Live GPU Cloth Simulation vertices
            try
            {
                if (clothSim != null && clothSim.simEnabledJSON != null && clothSim.simEnabledJSON.val &&
                    clothSim.clothSettings != null && clothSim.clothSettings.Runtime != null &&
                    clothSim.clothSettings.Runtime.ClothVertices != null)
                {
                    ComputeBuffer cb = clothSim.clothSettings.Runtime.ClothVertices.ComputeBuffer;
                    int cnt = clothSim.clothSettings.Runtime.ClothVertices.Count;
                    if (cb != null && cnt >= expectedCount)
                    {
                        ClothVertex[] cv = new ClothVertex[cnt];
                        cb.GetData(cv);
                        Vector3[] pos = new Vector3[expectedCount];
                        for (int i = 0; i < expectedCount; i++)
                        {
                            pos[i] = cv[i].Position;
                        }
                        if (HasNonZeroData(pos, expectedCount)) return pos;
                    }
                }
            }
            catch (Exception ex)
            {
                SuperController.LogMessage("[VaM2Blender] ClothSim read fallback: " + ex.Message);
            }

            // Priority 2: DAZSkinWrap GPU PreCalculatedVerticesBuffer (only if already live & non-stale)
            try
            {
                if (wrap.PreCalculatedVerticesBuffer != null && wrap.PreCalculatedVerticesBuffer.ComputeBuffer != null && wrap.PreCalculatedVerticesBuffer.Count >= expectedCount)
                {
                    Vector3[] raw = new Vector3[wrap.PreCalculatedVerticesBuffer.Count];
                    wrap.PreCalculatedVerticesBuffer.ComputeBuffer.GetData(raw);
                    if (HasNonZeroData(raw, expectedCount) && !IsIdenticalToRest(raw, restVerts, expectedCount))
                    {
                        if (raw.Length == expectedCount) return raw;
                        Vector3[] trimmed = new Vector3[expectedCount];
                        Array.Copy(raw, trimmed, expectedCount);
                        return trimmed;
                    }
                }
            }
            catch (Exception ex)
            {
                SuperController.LogMessage("[VaM2Blender] SkinWrap GPU read fallback: " + ex.Message);
            }

            return null;
        }

        private static bool IsIdenticalToRest(Vector3[] a, Vector3[] rest, int count)
        {
            if (a == null || rest == null || rest.Length < count) return false;
            int step = Mathf.Max(1, count / 64);
            float maxDiffSq = 0f;
            for (int i = 0; i < count; i += step)
            {
                float d = (a[i] - rest[i]).sqrMagnitude;
                if (d > maxDiffSq) maxDiffSq = d;
            }
            return maxDiffSq < 1e-6f;
        }

        private void TransferSkinWrapWeights(DAZSkinWrapStore.SkinWrapVert[] wrapVerts, DAZMesh dazMesh, out ushort[] outBoneIdx, out float[] outBoneWgt)
        {
            int numUVVerts = dazMesh.numUVVertices;
            int numBaseVerts = dazMesh.numBaseVertices;
            outBoneIdx = new ushort[numUVVerts * 4];
            outBoneWgt = new float[numUVVerts * 4];
            for (int i = 0; i < outBoneIdx.Length; i++) outBoneIdx[i] = 0xFFFF;

            Dictionary<int, float>[] vertWeights = new Dictionary<int, float>[numUVVerts];
            int limit = Mathf.Min(wrapVerts.Length, numUVVerts);

            for (int v = 0; v < limit; v++)
            {
                DAZSkinWrapStore.SkinWrapVert swv = wrapVerts[v];
                int[] srcVerts = new int[] { swv.Vertex1, swv.Vertex2, swv.Vertex3 };
                for (int s = 0; s < 3; s++)
                {
                    int sv = srcVerts[s];
                    if (sv < 0 || sv >= bodyVertCount) continue;
                    int bOffset = sv * 4;
                    for (int slot = 0; slot < 4; slot++)
                    {
                        ushort bi = bodyVertBoneIdx[bOffset + slot];
                        float bw = bodyVertBoneWgt[bOffset + slot];
                        if (bi != 0xFFFF && bw > 0.0001f)
                        {
                            AddVertexWeight(vertWeights, v, (int)bi, bw / 3.0f);
                        }
                    }
                }
            }

            // Propagate from base verts to UV seam duplicates if wrapVerts only covered base verts
            if (wrapVerts.Length < numUVVerts)
            {
                DAZVertexMap[] baseToUV = dazMesh.baseVerticesToUVVertices;
                if (baseToUV != null)
                {
                    for (int i = 0; i < baseToUV.Length; i++)
                    {
                        DAZVertexMap map = baseToUV[i];
                        if (map == null) continue;
                        if (map.fromvert >= 0 && map.fromvert < numUVVerts && map.tovert >= 0 && map.tovert < numUVVerts)
                        {
                            if (vertWeights[map.tovert] == null && vertWeights[map.fromvert] != null)
                                vertWeights[map.tovert] = vertWeights[map.fromvert];
                        }
                    }
                }
                Dictionary<int, int> uvToBase = dazMesh.uvVertToBaseVert;
                if (uvToBase != null)
                {
                    for (int v = numBaseVerts; v < numUVVerts; v++)
                    {
                        int bv;
                        if (vertWeights[v] == null && uvToBase.TryGetValue(v, out bv) && bv >= 0 && bv < numUVVerts && vertWeights[bv] != null)
                            vertWeights[v] = vertWeights[bv];
                    }
                }
            }

            PackTop4Weights(vertWeights, numUVVerts, outBoneIdx, outBoneWgt);
        }

        private JSONClass ExportStandaloneDAZMesh(
            DAZDynamicItem item,
            DAZMesh dm,
            string category,
            string partId,
            string meshDir,
            string texDir,
            StringBuilder log)
        {
            int numUVVerts = dm.numUVVertices;
            if (numUVVerts <= 0) return null;

            Vector3[] srcVerts = dm.morphedUVVertices;
            if (srcVerts == null || srcVerts.Length != numUVVerts) srcVerts = dm.rawMorphedUVVertices;
            if (srcVerts == null || srcVerts.Length != numUVVerts) srcVerts = dm.UVVertices;
            if (srcVerts == null) return null;

            DAZBone attachBone = dm.drawFromBone != null ? dm.drawFromBone : item.drawRigidOnBone;
            if (attachBone == null) attachBone = FindParentBone(dm.transform);

            Vector3[] restVerts = new Vector3[numUVVerts];
            Vector3[] posedVerts = new Vector3[numUVVerts];

            if (attachBone != null)
            {
                Matrix4x4 restMat = attachBone.morphedLocalToWorldMatrix;
                Matrix4x4 poseMat = GetBonePosedMatrix(attachBone);
                for (int i = 0; i < numUVVerts; i++)
                {
                    restVerts[i] = restMat.MultiplyPoint3x4(srcVerts[i]);
                    posedVerts[i] = poseMat.MultiplyPoint3x4(srcVerts[i]) - centerOffset;
                }
            }
            else
            {
                Matrix4x4 l2w = dm.transform.localToWorldMatrix;
                for (int i = 0; i < numUVVerts; i++)
                {
                    restVerts[i] = srcVerts[i];
                    posedVerts[i] = l2w.MultiplyPoint3x4(srcVerts[i]) - centerOffset;
                }
            }

            Vector3[] normals = dm.morphedUVNormals != null && dm.morphedUVNormals.Length == numUVVerts ? dm.morphedUVNormals : dm.UVNormals;
            Vector2[] uvs = dm.UV != null && dm.UV.Length == numUVVerts ? dm.UV : dm.OrigUV;

            Material[] mats = dm.materials;
            bool[] matsEnabled = dm.materialsEnabled;
            string[] matNames = dm.materialNames;

            List<string> matIds = new List<string>();
            List<bool> matVisList = new List<bool>();
            int matCount = mats != null ? mats.Length : 0;
            for (int m = 0; m < matCount; m++)
            {
                bool enabled = (matsEnabled == null || m >= matsEnabled.Length) ? true : matsEnabled[m];
                bool visible = enabled && !IsHiddenMaterial(mats[m]);
                matVisList.Add(visible);
                string mName = (matNames != null && m < matNames.Length && !string.IsNullOrEmpty(matNames[m]))
                    ? (item.displayName + "_" + matNames[m])
                    : (item.displayName + "_Mat_" + m);
                matIds.Add((visible || exportHiddenMaterialsJSON.val) ? ExportMaterial(mats[m], mName, !visible, texDir) : "");
            }

            List<byte> faceVertCounts;
            List<short> faceMatIndices;
            List<uint> faceIndices;
            CollectDAZMeshFaces(dm, matVisList, out faceVertCounts, out faceMatIndices, out faceIndices);
            if (faceVertCounts.Count == 0) return null;

            string fileName = partId + ".v2bm";
            byte[] bin = BuildMeshBinary(restVerts, posedVerts, normals, uvs, faceVertCounts, faceMatIndices, faceIndices, null, null);
            FileManagerSecure.WriteAllBytes(meshDir + "/" + fileName, bin);

            JSONClass mj = new JSONClass();
            mj["id"] = partId;
            mj["name"] = item.displayName;
            mj["category"] = category;
            mj["itemUid"] = item.uid ?? "";
            mj["file"] = "meshes/" + fileName;
            mj["vertexCount"].AsInt = numUVVerts;
            mj["faceCount"].AsInt = faceVertCounts.Count;
            mj["hasRestPose"].AsBool = true;
            mj["hasPosedVerts"].AsBool = true;
            mj["hasWeights"].AsBool = false;
            mj["rigidBoneId"] = attachBone != null ? attachBone.id : "";

            JSONArray matIdArr = new JSONArray();
            JSONArray matEnArr = new JSONArray();
            for (int m = 0; m < matIds.Count; m++)
            {
                matIdArr.Add(matIds[m]);
                matEnArr.Add(new JSONData(matVisList[m]));
            }
            mj["materialIds"] = matIdArr;
            mj["materialsEnabled"] = matEnArr;

            log.AppendLine("  " + category + " (DAZMesh) [" + item.displayName + "]: " + numUVVerts + " verts");
            return mj;
        }

        private JSONClass ExportUnityMeshRenderer(
            DAZDynamicItem item,
            MeshFilter mf,
            MeshRenderer mr,
            string category,
            string partId,
            string meshDir,
            string texDir,
            StringBuilder log)
        {
            Mesh mesh = mf.sharedMesh;
            if (mesh == null) return null;

            Vector3[] srcVerts = mesh.vertices;
            int vCount = srcVerts.Length;
            if (vCount == 0) return null;

            DAZBone attachBone = FindParentBone(mr.transform);
            if (attachBone == null) attachBone = item.drawRigidOnBone;

            Matrix4x4 l2w = mr.transform.localToWorldMatrix;
            Vector3[] posedVerts = new Vector3[vCount];
            Vector3[] restVerts = new Vector3[vCount];

            Matrix4x4 poseToRest = Matrix4x4.identity;
            if (attachBone != null)
            {
                poseToRest = attachBone.morphedLocalToWorldMatrix * GetBonePosedMatrix(attachBone).inverse;
            }

            for (int i = 0; i < vCount; i++)
            {
                Vector3 wp = l2w.MultiplyPoint3x4(srcVerts[i]);
                posedVerts[i] = wp - centerOffset;
                restVerts[i] = (attachBone != null) ? poseToRest.MultiplyPoint3x4(wp) : wp;
            }

            Vector3[] normals = mesh.normals;
            if (normals != null && normals.Length != vCount) normals = null;
            Vector2[] uvs = mesh.uv;
            if (uvs != null && uvs.Length != vCount) uvs = null;

            Material[] mats = mr.sharedMaterials;
            List<string> matIds = new List<string>();
            List<bool> matVisList = new List<bool>();
            int subMeshCount = mesh.subMeshCount;
            int matCount = mats != null ? mats.Length : 0;
            for (int m = 0; m < Mathf.Max(matCount, subMeshCount); m++)
            {
                Material mat = (mats != null && m < mats.Length) ? mats[m] : null;
                bool visible = !IsHiddenMaterial(mat);
                matVisList.Add(visible);
                string mName = (mat != null && !string.IsNullOrEmpty(mat.name)) ? mat.name : (item.displayName + "_Sub_" + m);
                matIds.Add((visible || exportHiddenMaterialsJSON.val) ? ExportMaterial(mat, mName, !visible, texDir) : "");
            }

            List<byte> faceVertCounts = new List<byte>();
            List<short> faceMatIndices = new List<short>();
            List<uint> faceIndices = new List<uint>();

            for (int sm = 0; sm < subMeshCount; sm++)
            {
                if (sm < matVisList.Count && !matVisList[sm] && !exportHiddenMaterialsJSON.val) continue;
                int[] tris = mesh.GetTriangles(sm);
                for (int t = 0; t + 2 < tris.Length; t += 3)
                {
                    faceVertCounts.Add(3);
                    faceMatIndices.Add((short)sm);
                    faceIndices.Add((uint)tris[t]);
                    faceIndices.Add((uint)tris[t + 1]);
                    faceIndices.Add((uint)tris[t + 2]);
                }
            }
            if (faceVertCounts.Count == 0) return null;

            string fileName = partId + ".v2bm";
            byte[] bin = BuildMeshBinary(restVerts, posedVerts, normals, uvs, faceVertCounts, faceMatIndices, faceIndices, null, null);
            FileManagerSecure.WriteAllBytes(meshDir + "/" + fileName, bin);

            JSONClass mj = new JSONClass();
            mj["id"] = partId;
            mj["name"] = item.displayName + "_" + mr.gameObject.name;
            mj["category"] = category;
            mj["itemUid"] = item.uid ?? "";
            mj["file"] = "meshes/" + fileName;
            mj["vertexCount"].AsInt = vCount;
            mj["faceCount"].AsInt = faceVertCounts.Count;
            mj["hasRestPose"].AsBool = true;
            mj["hasPosedVerts"].AsBool = true;
            mj["hasWeights"].AsBool = false;
            mj["rigidBoneId"] = attachBone != null ? attachBone.id : "";

            JSONArray matIdArr = new JSONArray();
            JSONArray matEnArr = new JSONArray();
            for (int m = 0; m < matIds.Count; m++)
            {
                matIdArr.Add(matIds[m]);
                matEnArr.Add(new JSONData(matVisList[m]));
            }
            mj["materialIds"] = matIdArr;
            mj["materialsEnabled"] = matEnArr;

            log.AppendLine("  " + category + " (MeshRenderer) [" + mr.gameObject.name + "]: " + vCount + " verts");
            return mj;
        }

        private DAZBone FindParentBone(Transform t)
        {
            Transform cur = t;
            while (cur != null)
            {
                DAZBone b = cur.GetComponent<DAZBone>();
                if (b != null) return b;
                cur = cur.parent;
            }
            return null;
        }

        private void CollectDAZMeshFaces(
            DAZMesh dazMesh,
            List<bool> matVisList,
            out List<byte> faceVertCounts,
            out List<short> faceMatIndices,
            out List<uint> faceIndices)
        {
            faceVertCounts = new List<byte>();
            faceMatIndices = new List<short>();
            faceIndices = new List<uint>();

            MeshPoly[] polys = dazMesh.UVPolyList;
            int numUVVerts = dazMesh.numUVVertices;

            if (polys != null && polys.Length > 0)
            {
                for (int p = 0; p < polys.Length; p++)
                {
                    MeshPoly poly = polys[p];
                    if (poly == null || poly.vertices == null || poly.vertices.Length < 3) continue;
                    int matNum = poly.materialNum;
                    if (!exportHiddenMaterialsJSON.val && matNum >= 0 && matNum < matVisList.Count && !matVisList[matNum])
                        continue;

                    bool valid = true;
                    for (int k = 0; k < poly.vertices.Length; k++)
                    {
                        if (poly.vertices[k] < 0 || poly.vertices[k] >= numUVVerts)
                        {
                            valid = false;
                            break;
                        }
                    }
                    if (!valid) continue;

                    faceVertCounts.Add((byte)poly.vertices.Length);
                    faceMatIndices.Add((short)matNum);
                    for (int k = 0; k < poly.vertices.Length; k++)
                    {
                        faceIndices.Add((uint)poly.vertices[k]);
                    }
                }
            }
            else if (dazMesh.uvMappedMesh != null)
            {
                Mesh m = dazMesh.uvMappedMesh;
                for (int sm = 0; sm < m.subMeshCount; sm++)
                {
                    if (!exportHiddenMaterialsJSON.val && sm < matVisList.Count && !matVisList[sm]) continue;
                    int[] tris = m.GetTriangles(sm);
                    for (int t = 0; t + 2 < tris.Length; t += 3)
                    {
                        faceVertCounts.Add(3);
                        faceMatIndices.Add((short)sm);
                        faceIndices.Add((uint)tris[t]);
                        faceIndices.Add((uint)tris[t + 1]);
                        faceIndices.Add((uint)tris[t + 2]);
                    }
                }
            }
        }

        // =====================================================================
        // VaM Dynamic Sim Hair Export (GPUTools.Hair)
        // =====================================================================

        private JSONClass ExportSimHair(
            DAZHairGroup hairItem,
            HairSettings hs,
            DAZCharacterSelector dcs,
            ref int simHairIdx,
            string hairDir,
            StringBuilder log)
        {
            if (hs.StandsSettings == null) return null;
            int segments = hs.StandsSettings.Segments;
            if (segments < 2) return null;

            Vector3[] rawPosedPoints = null;
            int strandCount = 0;

            // Priority 1: Live GPU simulated particles (GPParticle.Position in Unity World Space)
            if (hs.RuntimeData != null && hs.RuntimeData.Particles != null && hs.RuntimeData.Particles.Count >= segments)
            {
                try
                {
                    GPParticle[] parts = null;
                    if (hs.RuntimeData.Particles.ComputeBuffer != null)
                    {
                        parts = new GPParticle[hs.RuntimeData.Particles.Count];
                        hs.RuntimeData.Particles.ComputeBuffer.GetData(parts);
                    }
                    else if (hs.RuntimeData.Particles.Data != null)
                    {
                        parts = hs.RuntimeData.Particles.Data;
                    }

                    if (parts != null && parts.Length >= segments)
                    {
                        strandCount = parts.Length / segments;
                        rawPosedPoints = new Vector3[strandCount * segments];
                        for (int i = 0; i < rawPosedPoints.Length; i++)
                        {
                            rawPosedPoints[i] = parts[i].Position;
                        }
                    }
                }
                catch (Exception ex)
                {
                    SuperController.LogMessage("[VaM2Blender] SimHair GPU read fallback: " + ex.Message);
                }
            }

            // Priority 2: Geometry Provider vertices (fallback when physics hasn't initialized GPU buffers)
            if (rawPosedPoints == null && hs.StandsSettings.Provider != null)
            {
                try
                {
                    List<Vector3> pVerts = hs.StandsSettings.Provider.GetVertices();
                    if (pVerts != null && pVerts.Count >= segments)
                    {
                        Matrix4x4 toWorld = hs.StandsSettings.Provider.GetToWorldMatrix();
                        strandCount = pVerts.Count / segments;
                        rawPosedPoints = new Vector3[strandCount * segments];
                        for (int i = 0; i < rawPosedPoints.Length; i++)
                        {
                            rawPosedPoints[i] = toWorld.MultiplyPoint3x4(pVerts[i]);
                        }
                    }
                }
                catch (Exception ex)
                {
                    SuperController.LogMessage("[VaM2Blender] SimHair Provider read fallback: " + ex.Message);
                }
            }

            if (rawPosedPoints == null || strandCount == 0) return null;

            // Filter out degenerate/cut strands (zero length or NaN) while tracking index remap for scalp triangles
            List<Vector3> validPosed = new List<Vector3>(rawPosedPoints.Length);
            int[] oldToNewStrand = new int[strandCount];
            int validStrandCount = 0;
            for (int s = 0; s < strandCount; s++)
            {
                oldToNewStrand[s] = -1;
                int baseIdx = s * segments;
                bool ok = true;
                float totalLen = 0f;
                for (int k = 0; k < segments; k++)
                {
                    Vector3 pt = rawPosedPoints[baseIdx + k];
                    if (float.IsNaN(pt.x) || float.IsNaN(pt.y) || float.IsNaN(pt.z))
                    {
                        ok = false;
                        break;
                    }
                    if (k > 0)
                    {
                        totalLen += Vector3.Distance(pt, rawPosedPoints[baseIdx + k - 1]);
                    }
                }
                if (ok && totalLen > 0.0005f)
                {
                    oldToNewStrand[s] = validStrandCount;
                    validStrandCount++;
                    for (int k = 0; k < segments; k++)
                    {
                        validPosed.Add(rawPosedPoints[baseIdx + k]);
                    }
                }
            }

            if (validStrandCount == 0) return null;

            // Collect scalp triangle indices linking guide strands (used by VaM GPU hair barycentric interpolation!)
            List<uint> triIndices = new List<uint>();
            try
            {
                if (hs.StandsSettings.Provider != null)
                {
                    int[] rawIndices = hs.StandsSettings.Provider.GetIndices();
                    if (rawIndices != null && rawIndices.Length >= 3)
                    {
                        for (int t = 0; t + 2 < rawIndices.Length; t += 3)
                        {
                            int a = rawIndices[t];
                            int b = rawIndices[t + 1];
                            int c = rawIndices[t + 2];
                            if (a >= 0 && a < strandCount && b >= 0 && b < strandCount && c >= 0 && c < strandCount)
                            {
                                int na = oldToNewStrand[a];
                                int nb = oldToNewStrand[b];
                                int nc = oldToNewStrand[c];
                                if (na >= 0 && nb >= 0 && nc >= 0 && na != nb && nb != nc && nc != na)
                                {
                                    triIndices.Add((uint)na);
                                    triIndices.Add((uint)nb);
                                    triIndices.Add((uint)nc);
                                }
                            }
                        }
                    }
                }
            }
            catch { }

            // Determine attachment bone (usually head, or pelvis for pubic hair)
            DAZBone attachBone = null;
            if (hs.StandsSettings.HeadCenterTransform != null)
            {
                attachBone = FindParentBone(hs.StandsSettings.HeadCenterTransform);
            }
            if (attachBone == null)
            {
                attachBone = FindParentBone(hs.transform);
            }
            if (attachBone == null)
            {
                string tagsLower = (hairItem.tags != null) ? hairItem.tags.ToLowerInvariant() : "";
                string nameLower = (hairItem.displayName != null) ? hairItem.displayName.ToLowerInvariant() : "";
                if (tagsLower.Contains("genital") || tagsLower.Contains("pubic") || nameLower.Contains("pubic") || nameLower.Contains("pube"))
                    attachBone = dcs.pelvisBone != null ? dcs.pelvisBone : dcs.hipBone;
                else
                    attachBone = dcs.headBone;
            }

            // Compute both rest-pose points (inverse transformed via attachBone) and posed points
            Vector3[] posedPoints = new Vector3[validPosed.Count];
            Vector3[] restPoints = new Vector3[validPosed.Count];
            Matrix4x4 poseToRest = Matrix4x4.identity;
            if (attachBone != null)
            {
                poseToRest = attachBone.morphedLocalToWorldMatrix * GetBonePosedMatrix(attachBone).inverse;
            }

            for (int i = 0; i < validPosed.Count; i++)
            {
                Vector3 wp = validPosed[i];
                posedPoints[i] = wp - centerOffset;
                restPoints[i] = (attachBone != null) ? poseToRest.MultiplyPoint3x4(wp) : wp;
            }

            // Extract hair appearance properties
            Color rootColor = new Color(0.12f, 0.08f, 0.06f, 1f);
            Color tipColor = new Color(0.22f, 0.15f, 0.10f, 1f);
            Color specColor = new Color(0.8f, 0.75f, 0.7f, 1f);
            float colorRolloff = 1.0f;
            float diffuse = 0.5f;
            float primarySpec = 64.0f;
            float secondarySpec = 64.0f;
            float fresnelPower = 4.0f;
            float fresnelAtten = 1.0f;
            float specShift = 0.0f;
            float hairVolume = 0.0f;
            string colorProviderType = "RootTip";
            float strandWidth = 0.0018f;
            float wavinessScale = 0f;
            float wavinessFreq = 0f;
            float maxSpread = 0.005f;
            JSONArray widthProfileJson = new JSONArray();

            int fixedDensity = 16;
            float interpRoot = 1.0f;
            float interpMid = 1.0f;
            float interpTip = 1.0f;

            if (hs.LODSettings != null)
            {
                strandWidth = hs.LODSettings.UseFixedSettings ? hs.LODSettings.FixedWidth : hs.LODSettings.Width.Min;
                if (strandWidth <= 0.00005f) strandWidth = 0.0018f;
                fixedDensity = hs.LODSettings.UseFixedSettings ? hs.LODSettings.FixedDensity : Mathf.RoundToInt(hs.LODSettings.Density.Max);
                if (fixedDensity < 1) fixedDensity = 16;
            }

            if (hs.RenderSettings != null)
            {
                if (hs.RenderSettings.RootTipColorProvider != null)
                {
                    rootColor = hs.RenderSettings.RootTipColorProvider.RootColor;
                    tipColor = hs.RenderSettings.RootTipColorProvider.TipColor;
                    colorRolloff = hs.RenderSettings.RootTipColorProvider.ColorRolloff;
                }
                specColor = hs.RenderSettings.SpecularColor;
                diffuse = hs.RenderSettings.Diffuse;
                primarySpec = hs.RenderSettings.PrimarySpecular;
                secondarySpec = hs.RenderSettings.SecondarySpecular;
                fresnelPower = hs.RenderSettings.FresnelPower;
                fresnelAtten = hs.RenderSettings.FresnelAttenuation;
                specShift = hs.RenderSettings.SpecularShift;
                hairVolume = hs.RenderSettings.Volume;
                colorProviderType = hs.RenderSettings.ColorProviderType.ToString();
                wavinessScale = hs.RenderSettings.WavinessScale;
                wavinessFreq = hs.RenderSettings.WavinessFrequency;
                maxSpread = hs.RenderSettings.MaxSpread;
                interpRoot = hs.RenderSettings.InterpolationRoot;
                interpMid = hs.RenderSettings.InterpolationMid;
                interpTip = hs.RenderSettings.InterpolationTip;

                if (hs.RenderSettings.WidthCurve != null && hs.RenderSettings.WidthCurve.length > 0)
                {
                    for (int k = 0; k < segments; k++)
                    {
                        float t = (segments > 1) ? ((float)k / (float)(segments - 1)) : 0f;
                        widthProfileJson.Add(new JSONData(Mathf.Clamp01(hs.RenderSettings.WidthCurve.Evaluate(t))));
                    }
                }
            }

            if (widthProfileJson.Count == 0)
            {
                for (int k = 0; k < segments; k++)
                {
                    float t = (segments > 1) ? ((float)k / (float)(segments - 1)) : 0f;
                    widthProfileJson.Add(new JSONData(1.0f - 0.85f * t));
                }
            }

            simHairIdx++;
            string shId = "simhair_" + simHairIdx + "_" + SanitizeFileName(hairItem.displayName);
            string fileName = shId + ".v2bh";
            byte[] bin = BuildHairBinary(validStrandCount, segments, restPoints, posedPoints, triIndices);
            FileManagerSecure.WriteAllBytes(hairDir + "/" + fileName, bin);

            JSONClass shJson = new JSONClass();
            shJson["id"] = shId;
            shJson["name"] = hairItem.displayName + (hs.gameObject.name != hairItem.gameObject.name ? ("_" + hs.gameObject.name) : "");
            shJson["itemUid"] = hairItem.uid ?? "";
            shJson["attachBoneId"] = attachBone != null ? attachBone.id : "head";
            shJson["file"] = "hair/" + fileName;
            shJson["strandCount"].AsInt = validStrandCount;
            shJson["triangleCount"].AsInt = triIndices.Count / 3;
            shJson["segmentsPerStrand"].AsInt = segments;
            shJson["density"].AsInt = fixedDensity;
            shJson["strandWidth"].AsFloat = strandWidth;
            shJson["rootColor"] = ColorToJson(rootColor);
            shJson["tipColor"] = ColorToJson(tipColor);
            shJson["specularColor"] = ColorToJson(specColor);
            shJson["colorRolloff"].AsFloat = colorRolloff;
            shJson["diffuse"].AsFloat = diffuse;
            shJson["primarySpecular"].AsFloat = primarySpec;
            shJson["secondarySpecular"].AsFloat = secondarySpec;
            shJson["fresnelPower"].AsFloat = fresnelPower;
            shJson["fresnelAttenuation"].AsFloat = fresnelAtten;
            shJson["specularShift"].AsFloat = specShift;
            shJson["volume"].AsFloat = hairVolume;
            shJson["colorProviderType"] = colorProviderType;
            shJson["wavinessScale"].AsFloat = wavinessScale;
            shJson["wavinessFrequency"].AsFloat = wavinessFreq;
            shJson["maxSpread"].AsFloat = maxSpread;
            shJson["interpRoot"].AsFloat = interpRoot;
            shJson["interpMid"].AsFloat = interpMid;
            shJson["interpTip"].AsFloat = interpTip;
            shJson["widthProfile"] = widthProfileJson;

            log.AppendLine("  SimHair [" + hairItem.displayName + "]: " + validStrandCount + " guides (" + (triIndices.Count / 3) + " tris, density=" + fixedDensity + ") x " + segments + " pts");
            return shJson;
        }

        // =====================================================================
        // Materials & Textures Export (with GPU Readback & DXT5nm Unpacking)
        // =====================================================================

        private bool IsHiddenMaterial(Material mat)
        {
            if (mat == null) return true;
            if (mat.shader == null) return false;
            string sName = mat.shader.name;
            if (!string.IsNullOrEmpty(sName))
            {
                if (sName.IndexOf("Discard", StringComparison.OrdinalIgnoreCase) >= 0
                    || sName.IndexOf("Hide", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    return true;
                }
                // Detect VaM completely hidden transparent sub-materials (_AlphaAdjust <= -0.99 makes clamp(a + (-1), 0, 1) == 0 everywhere)
                if ((sName.IndexOf("Transparent", StringComparison.OrdinalIgnoreCase) >= 0
                    || sName.IndexOf("Alpha", StringComparison.OrdinalIgnoreCase) >= 0
                    || sName.IndexOf("Hair", StringComparison.OrdinalIgnoreCase) >= 0)
                    && mat.HasProperty("_AlphaAdjust"))
                {
                    float aa = mat.GetFloat("_AlphaAdjust");
                    if (aa <= -0.99f)
                    {
                        return true;
                    }
                }
            }
            return false;
        }

        private string ExportMaterial(Material mat, string displayName, bool hidden, string texDir)
        {
            if (mat == null) return "";

            int instId = mat.GetInstanceID();
            string existingId;
            if (exportedMaterialIdByInstance.TryGetValue(instId, out existingId))
            {
                return existingId;
            }

            materialCounter++;
            string matId = "mat_" + materialCounter;
            exportedMaterialIdByInstance[instId] = matId;

            JSONClass mj = new JSONClass();
            mj["id"] = matId;
            mj["name"] = string.IsNullOrEmpty(displayName) ? mat.name : displayName;
            mj["shader"] = (mat.shader != null) ? mat.shader.name : "";
            mj["hidden"].AsBool = hidden;
            mj["renderQueue"].AsInt = mat.renderQueue;

            // Colors
            JSONClass colorsJson = new JSONClass();
            for (int i = 0; i < COLOR_PROPS.Length; i++)
            {
                string p = COLOR_PROPS[i];
                if (mat.HasProperty(p))
                {
                    colorsJson[p] = ColorToJson(mat.GetColor(p));
                }
            }
            mj["colors"] = colorsJson;

            // Floats
            JSONClass floatsJson = new JSONClass();
            for (int i = 0; i < FLOAT_PROPS.Length; i++)
            {
                string p = FLOAT_PROPS[i];
                if (mat.HasProperty(p))
                {
                    floatsJson[p].AsFloat = mat.GetFloat(p);
                }
            }
            mj["floats"] = floatsJson;

            // Textures
            JSONClass texMapJson = new JSONClass();
            if (exportTexturesJSON.val)
            {
                for (int i = 0; i < TEXTURE_PROPS.Length; i++)
                {
                    string prop = TEXTURE_PROPS[i];
                    if (!mat.HasProperty(prop)) continue;
                    Texture tex = mat.GetTexture(prop);
                    if (tex == null) continue;

                    bool isNormal = (prop == "_BumpMap" || prop == "_DetailNormalMap");
                    // Only Normal maps are linear in Unity; Gloss/Spec/Alpha in VaM are loaded as sRGB Texture2Ds.
                    // Blitting sRGB maps into a Linear RenderTexture applies an unwanted pow(x, 2.2) crush!
                    bool isLinear = isNormal;

                    string texId = ExportTexture(tex, displayName + "_" + prop.TrimStart('_'), isNormal, isLinear, texDir);
                    if (!string.IsNullOrEmpty(texId))
                    {
                        JSONClass tEntry = new JSONClass();
                        tEntry["id"] = texId;
                        Vector2 scale = mat.GetTextureScale(prop);
                        Vector2 offset = mat.GetTextureOffset(prop);
                        tEntry["scale"] = Vec2ToJson(scale);
                        tEntry["offset"] = Vec2ToJson(offset);
                        texMapJson[prop] = tEntry;
                    }
                }
            }
            mj["textures"] = texMapJson;

            materialsJsonArray.Add(mj);
            return matId;
        }

        private string ExportTexture(Texture tex, string label, bool isNormal, bool isLinear, string texDir)
        {
            if (tex == null || tex.width <= 0 || tex.height <= 0) return "";

            int instId = tex.GetInstanceID();
            string existingId;
            if (exportedTextureIdByInstance.TryGetValue(instId, out existingId))
            {
                return existingId;
            }

            textureCounter++;
            string texId = "tex_" + textureCounter;
            string safeLabel = SanitizeFileName(string.IsNullOrEmpty(tex.name) ? label : tex.name);
            if (safeLabel.Length > 40) safeLabel = safeLabel.Substring(0, 40);
            string fileName = texId + "_" + safeLabel + ".png";
            string relPath = "textures/" + fileName;

            int maxDim = Mathf.RoundToInt(maxTextureSizeJSON.val);
            if (maxDim < 256) maxDim = 256;
            int outW = tex.width;
            int outH = tex.height;
            if (outW > maxDim || outH > maxDim)
            {
                float ratio = Mathf.Min((float)maxDim / (float)outW, (float)maxDim / (float)outH);
                outW = Mathf.Max(1, Mathf.RoundToInt(outW * ratio));
                outH = Mathf.Max(1, Mathf.RoundToInt(outH * ratio));
            }

            bool unpackedDxt5nm = false;
            RenderTexture prevActive = RenderTexture.active;
            RenderTexture rt = null;
            Texture2D readable = null;

            try
            {
                RenderTextureReadWrite rw = isLinear ? RenderTextureReadWrite.Linear : RenderTextureReadWrite.sRGB;
                rt = RenderTexture.GetTemporary(outW, outH, 0, RenderTextureFormat.ARGB32, rw);
                Graphics.Blit(tex, rt);
                RenderTexture.active = rt;

                readable = new Texture2D(outW, outH, TextureFormat.RGBA32, false, isLinear);
                readable.ReadPixels(new Rect(0, 0, outW, outH), 0, 0);
                readable.Apply();

                // Auto-detect and unpack Unity DXT5nm normal maps (R=255, G=Y, B=255, A=X)
                if (isNormal)
                {
                    Color32[] pixels = readable.GetPixels32();
                    if (IsDXT5nmNormalMap(pixels))
                    {
                        UnpackDXT5nmInPlace(pixels);
                        readable.SetPixels32(pixels);
                        readable.Apply();
                        unpackedDxt5nm = true;
                    }
                }

                byte[] pngBytes = readable.EncodeToPNG();
                if (pngBytes == null || pngBytes.Length == 0)
                {
                    return "";
                }
                FileManagerSecure.WriteAllBytes(texDir + "/" + fileName, pngBytes);

                exportedTextureIdByInstance[instId] = texId;
                JSONClass tj = new JSONClass();
                tj["id"] = texId;
                tj["file"] = relPath;
                tj["width"].AsInt = outW;
                tj["height"].AsInt = outH;
                tj["isNormal"].AsBool = isNormal;
                tj["isLinear"].AsBool = isLinear;
                tj["dxt5nmUnpacked"].AsBool = unpackedDxt5nm;
                texturesJsonArray.Add(tj);

                return texId;
            }
            catch (Exception ex)
            {
                SuperController.LogMessage("[VaM2Blender] Texture export skipped (" + safeLabel + "): " + ex.Message);
                return "";
            }
            finally
            {
                RenderTexture.active = prevActive;
                if (rt != null) RenderTexture.ReleaseTemporary(rt);
                if (readable != null) UnityEngine.Object.Destroy(readable);
            }
        }

        private bool IsDXT5nmNormalMap(Color32[] pixels)
        {
            if (pixels == null || pixels.Length < 16) return false;
            int step = Mathf.Max(1, pixels.Length / 512);
            long sumR = 0;
            long sumB = 0;
            int minA = 255;
            int maxA = 0;
            int count = 0;

            for (int i = 0; i < pixels.Length; i += step)
            {
                Color32 p = pixels[i];
                sumR += p.r;
                sumB += p.b;
                if (p.a < minA) minA = p.a;
                if (p.a > maxA) maxA = p.a;
                count++;
            }

            if (count == 0) return false;
            float avgR = (float)sumR / (float)count;
            float avgB = (float)sumB / (float)count;

            // DXT5nm sets R=255 and B=255 (or B=0 in some decoders) while storing X in Alpha
            return (avgR > 250f && (avgB > 250f || avgB < 5f) && (maxA - minA) > 8);
        }

        private void UnpackDXT5nmInPlace(Color32[] pixels)
        {
            for (int i = 0; i < pixels.Length; i++)
            {
                Color32 p = pixels[i];
                float nx = (p.a / 255.0f) * 2.0f - 1.0f;
                float ny = (p.g / 255.0f) * 2.0f - 1.0f;
                float nzSq = 1.0f - nx * nx - ny * ny;
                float nz = nzSq > 0.0f ? Mathf.Sqrt(nzSq) : 0.0f;
                pixels[i] = new Color32(
                    (byte)Mathf.Clamp(Mathf.RoundToInt((nx * 0.5f + 0.5f) * 255.0f), 0, 255),
                    (byte)Mathf.Clamp(Mathf.RoundToInt((ny * 0.5f + 0.5f) * 255.0f), 0, 255),
                    (byte)Mathf.Clamp(Mathf.RoundToInt((nz * 0.5f + 0.5f) * 255.0f), 0, 255),
                    255
                );
            }
        }

        // =====================================================================
        // Binary Serializers (Zero System.IO Dependency)
        // =====================================================================

        private byte[] BuildMeshBinary(
            Vector3[] restVerts,
            Vector3[] posedVerts,
            Vector3[] normals,
            Vector2[] uvs,
            List<byte> faceVertCounts,
            List<short> faceMatIndices,
            List<uint> faceIndices,
            ushort[] wBoneIdx,
            float[] wBoneWgt)
        {
            int vCount = (restVerts != null) ? restVerts.Length : (posedVerts != null ? posedVerts.Length : 0);
            int fCount = faceVertCounts.Count;
            int idxCount = faceIndices.Count;

            bool hasRest = (restVerts != null && restVerts.Length == vCount);
            bool hasPosed = (posedVerts != null && posedVerts.Length == vCount);
            bool hasNorm = (normals != null && normals.Length == vCount);
            bool hasUV = (uvs != null && uvs.Length == vCount);
            bool hasWgt = (wBoneIdx != null && wBoneWgt != null && wBoneIdx.Length == vCount * 4);

            uint flags = 0;
            if (hasRest) flags |= 1u;
            if (hasPosed) flags |= 2u;
            if (hasNorm) flags |= 4u;
            if (hasUV) flags |= 8u;
            if (hasWgt) flags |= 16u;

            int totalSize = 24
                + (hasRest ? vCount * 12 : 0)
                + (hasPosed ? vCount * 12 : 0)
                + (hasNorm ? vCount * 12 : 0)
                + (hasUV ? vCount * 8 : 0)
                + fCount
                + fCount * 2
                + idxCount * 4
                + (hasWgt ? (vCount * 4 * 2 + vCount * 4 * 4) : 0);

            byte[] buf = new byte[totalSize];
            int pos = 0;

            // Header: "V2BM", version=1, flags, vCount, fCount, idxCount
            buf[pos++] = (byte)'V';
            buf[pos++] = (byte)'2';
            buf[pos++] = (byte)'B';
            buf[pos++] = (byte)'M';
            WriteUInt32(buf, ref pos, 1u);
            WriteUInt32(buf, ref pos, flags);
            WriteUInt32(buf, ref pos, (uint)vCount);
            WriteUInt32(buf, ref pos, (uint)fCount);
            WriteUInt32(buf, ref pos, (uint)idxCount);

            if (hasRest) WriteVector3Array(buf, ref pos, restVerts);
            if (hasPosed) WriteVector3Array(buf, ref pos, posedVerts);
            if (hasNorm) WriteVector3Array(buf, ref pos, normals);
            if (hasUV) WriteVector2Array(buf, ref pos, uvs);

            for (int i = 0; i < fCount; i++) buf[pos++] = faceVertCounts[i];
            for (int i = 0; i < fCount; i++) WriteInt16(buf, ref pos, faceMatIndices[i]);
            for (int i = 0; i < idxCount; i++) WriteUInt32(buf, ref pos, faceIndices[i]);

            if (hasWgt)
            {
                for (int i = 0; i < wBoneIdx.Length; i++) WriteUInt16(buf, ref pos, wBoneIdx[i]);
                for (int i = 0; i < wBoneWgt.Length; i++) WriteFloat(buf, ref pos, wBoneWgt[i]);
            }

            return buf;
        }

        private byte[] BuildHairBinary(int strandCount, int segments, Vector3[] restPoints, Vector3[] posedPoints, List<uint> triIndices)
        {
            int totalPts = strandCount * segments;
            bool hasRest = (restPoints != null && restPoints.Length == totalPts);
            bool hasPosed = (posedPoints != null && posedPoints.Length == totalPts);
            bool hasTris = (triIndices != null && triIndices.Count >= 3);

            uint flags = 0;
            if (hasRest) flags |= 1u;
            if (hasPosed) flags |= 2u;
            if (hasTris) flags |= 4u;

            int totalSize = 20
                + (hasRest ? totalPts * 12 : 0)
                + (hasPosed ? totalPts * 12 : 0)
                + (hasTris ? (4 + triIndices.Count * 4) : 0);

            byte[] buf = new byte[totalSize];
            int pos = 0;

            buf[pos++] = (byte)'V';
            buf[pos++] = (byte)'2';
            buf[pos++] = (byte)'B';
            buf[pos++] = (byte)'H';
            WriteUInt32(buf, ref pos, 1u);
            WriteUInt32(buf, ref pos, (uint)strandCount);
            WriteUInt32(buf, ref pos, (uint)segments);
            WriteUInt32(buf, ref pos, flags);

            if (hasRest) WriteVector3Array(buf, ref pos, restPoints);
            if (hasPosed) WriteVector3Array(buf, ref pos, posedPoints);
            if (hasTris)
            {
                WriteUInt32(buf, ref pos, (uint)triIndices.Count);
                for (int i = 0; i < triIndices.Count; i++)
                {
                    WriteUInt32(buf, ref pos, triIndices[i]);
                }
            }

            return buf;
        }

        private byte[] BuildRoundTripBinary(DAZMesh dazMesh)
        {
            if (dazMesh == null) return null;
            int numBaseVerts = dazMesh.numBaseVertices;
            int numUVVerts = dazMesh.numUVVertices;
            if (numBaseVerts <= 0 || numUVVerts <= 0) return null;

            int[] uvToBase = new int[numUVVerts];
            for (int i = 0; i < numUVVerts; i++)
            {
                uvToBase[i] = (i < numBaseVerts) ? i : -1;
            }

            Dictionary<int, int> uvMap = dazMesh.uvVertToBaseVert;
            if (uvMap != null)
            {
                foreach (KeyValuePair<int, int> kv in uvMap)
                {
                    if (kv.Key >= 0 && kv.Key < numUVVerts && kv.Value >= 0 && kv.Value < numBaseVerts)
                    {
                        uvToBase[kv.Key] = kv.Value;
                    }
                }
            }

            DAZVertexMap[] baseToUV = dazMesh.baseVerticesToUVVertices;
            if (baseToUV != null)
            {
                for (int i = 0; i < baseToUV.Length; i++)
                {
                    DAZVertexMap vm = baseToUV[i];
                    if (vm != null && vm.tovert >= 0 && vm.tovert < numUVVerts && vm.fromvert >= 0 && vm.fromvert < numBaseVerts)
                    {
                        if (uvToBase[vm.tovert] < 0)
                        {
                            uvToBase[vm.tovert] = vm.fromvert;
                        }
                    }
                }
            }

            int totalSize = 16 + numUVVerts * 4;
            byte[] buf = new byte[totalSize];
            int pos = 0;

            // Header: "V2BR", version=1, numBaseVerts, numUVVerts
            buf[pos++] = (byte)'V';
            buf[pos++] = (byte)'2';
            buf[pos++] = (byte)'B';
            buf[pos++] = (byte)'R';
            WriteUInt32(buf, ref pos, 1u);
            WriteUInt32(buf, ref pos, (uint)numBaseVerts);
            WriteUInt32(buf, ref pos, (uint)numUVVerts);

            for (int i = 0; i < numUVVerts; i++)
            {
                WriteInt32(buf, ref pos, uvToBase[i]);
            }

            return buf;
        }

        private static void WriteInt32(byte[] buf, ref int pos, int val)
        {
            WriteUInt32(buf, ref pos, (uint)val);
        }

        private static void WriteUInt32(byte[] buf, ref int pos, uint val)
        {
            buf[pos++] = (byte)(val & 0xFF);
            buf[pos++] = (byte)((val >> 8) & 0xFF);
            buf[pos++] = (byte)((val >> 16) & 0xFF);
            buf[pos++] = (byte)((val >> 24) & 0xFF);
        }

        private static void WriteUInt16(byte[] buf, ref int pos, ushort val)
        {
            buf[pos++] = (byte)(val & 0xFF);
            buf[pos++] = (byte)((val >> 8) & 0xFF);
            // little-endian
        }

        private static void WriteInt16(byte[] buf, ref int pos, short val)
        {
            WriteUInt16(buf, ref pos, (ushort)val);
        }

        private static void WriteFloat(byte[] buf, ref int pos, float val)
        {
            byte[] b = BitConverter.GetBytes(val);
            buf[pos++] = b[0];
            buf[pos++] = b[1];
            buf[pos++] = b[2];
            buf[pos++] = b[3];
        }

        private static void WriteVector3Array(byte[] buf, ref int pos, Vector3[] arr)
        {
            for (int i = 0; i < arr.Length; i++)
            {
                Vector3 v = arr[i];
                WriteFloat(buf, ref pos, v.x);
                WriteFloat(buf, ref pos, v.y);
                WriteFloat(buf, ref pos, v.z);
            }
        }

        private static void WriteVector2Array(byte[] buf, ref int pos, Vector2[] arr)
        {
            for (int i = 0; i < arr.Length; i++)
            {
                Vector2 v = arr[i];
                WriteFloat(buf, ref pos, v.x);
                WriteFloat(buf, ref pos, v.y);
            }
        }

        // =====================================================================
        // Round-Trip Import (Blender -> Virt-A-Mate)
        // =====================================================================

        private void RefreshReturnPackageList()
        {
            try
            {
                List<string> choices = new List<string>();
                string latestId = "";

                if (FileManagerSecure.DirectoryExists(RETURN_ROOT, false))
                {
                    string latestFile = RETURN_ROOT + "/latest.txt";
                    if (FileManagerSecure.FileExists(latestFile, false))
                    {
                        latestId = (FileManagerSecure.ReadAllText(latestFile) ?? "").Trim();
                    }

                    string[] dirs = FileManagerSecure.GetDirectories(RETURN_ROOT, "*");
                    if (dirs != null)
                    {
                        for (int i = 0; i < dirs.Length; i++)
                        {
                            string d = dirs[i];
                            if (string.IsNullOrEmpty(d)) continue;
                            string norm = d.Replace('\\', '/').TrimEnd('/');
                            int slash = norm.LastIndexOf('/');
                            string folderName = (slash >= 0) ? norm.Substring(slash + 1) : norm;
                            if (string.IsNullOrEmpty(folderName)) continue;

                            string mPath = RETURN_ROOT + "/" + folderName + "/return_manifest.json";
                            if (FileManagerSecure.FileExists(mPath, false))
                            {
                                choices.Add(folderName);
                            }
                        }
                    }
                }

                choices.Sort(StringComparer.OrdinalIgnoreCase);
                choices.Reverse();

                returnPackageJSON.choices = choices;
                if (!string.IsNullOrEmpty(latestId) && choices.Contains(latestId))
                {
                    returnPackageJSON.val = latestId;
                }
                else if (choices.Count > 0)
                {
                    if (string.IsNullOrEmpty(returnPackageJSON.val) || !choices.Contains(returnPackageJSON.val))
                    {
                        returnPackageJSON.val = choices[0];
                    }
                }
                else
                {
                    returnPackageJSON.val = "";
                }

                if (choices.Count > 0)
                {
                    SetStatus("Found " + choices.Count + " Blender return package(s). Selected: " + returnPackageJSON.val);
                }
                else
                {
                    SetStatus("No Blender return packages found yet under " + RETURN_ROOT + ".\nUse Blender -> VaM2Blender -> Export Edits Back to VaM first.");
                }
            }
            catch (Exception ex)
            {
                SetStatus("Refresh return list warning: " + ex.Message);
            }
        }

        private IEnumerator ImportFromBlenderCoroutine()
        {
            isImporting = true;
            StringBuilder log = new StringBuilder();

            Atom atom = GetContainingAtom();
            if (atom == null)
            {
                SetStatus("ERROR: Containing atom is null.");
                isImporting = false;
                yield break;
            }

            DAZCharacterSelector dcs = atom.GetStorableByID("geometry") as DAZCharacterSelector;
            if (dcs == null || dcs.selectedCharacter == null || dcs.selectedCharacter.skin == null)
            {
                SetStatus("ERROR: Character or DAZSkinV2 is not loaded on atom " + atom.uid);
                isImporting = false;
                yield break;
            }

            string pkgName = (returnPackageJSON != null ? returnPackageJSON.val : "").Trim();
            if (string.IsNullOrEmpty(pkgName))
            {
                RefreshReturnPackageList();
                pkgName = (returnPackageJSON != null ? returnPackageJSON.val : "").Trim();
            }

            if (string.IsNullOrEmpty(pkgName))
            {
                SetStatus("ERROR: No Blender return package selected.\nExport from Blender first, then click Refresh Blender Return List.");
                isImporting = false;
                yield break;
            }

            string manifestPath = RETURN_ROOT + "/" + pkgName + "/return_manifest.json";
            if (!FileManagerSecure.FileExists(manifestPath, false))
            {
                SetStatus("ERROR: return_manifest.json not found at:\n" + manifestPath);
                isImporting = false;
                yield break;
            }

            JSONNode rootNode = null;
            try
            {
                string jsonText = FileManagerSecure.ReadAllText(manifestPath);
                rootNode = JSON.Parse(jsonText);
            }
            catch (Exception ex)
            {
                SetStatus("ERROR reading return_manifest.json: " + ex.Message);
                isImporting = false;
                yield break;
            }

            if (rootNode == null)
            {
                SetStatus("ERROR: Failed to parse return_manifest.json.");
                isImporting = false;
                yield break;
            }

            DAZSkinV2 skin = dcs.selectedCharacter.skin;
            DAZMesh dazMesh = skin.dazMesh;
            DAZMorphBank morphBank = dcs.morphBank1;

            int appliedMorphs = 0;
            int updatedNativeMorphs = 0;
            int appliedSkinTex = 0;
            int appliedMatTex = 0;
            int appliedColors = 0;

            // -----------------------------------------------------------------
            // 1a. Apply Direct VaM Morph Slider Updates from Blender v3.0
            // -----------------------------------------------------------------
            if (importMorphsJSON.val && morphBank != null && rootNode["morphValueUpdates"] != null)
            {
                JSONArray updArr = rootNode["morphValueUpdates"].AsArray;
                if (updArr != null && updArr.Count > 0)
                {
                    SetStatus("1/4 Updating " + updArr.Count + " native VaM morph slider(s) from Blender...");
                    yield return null;

                    for (int i = 0; i < updArr.Count; i++)
                    {
                        JSONNode un = updArr[i];
                        if (un == null) continue;
                        string mUid = un["uid"] != null ? un["uid"].Value : "";
                        string mId = un["id"] != null ? un["id"].Value : "";
                        float mVal = un["value"] != null ? un["value"].AsFloat : 0f;

                        DAZMorph dm = null;
                        if (!string.IsNullOrEmpty(mUid)) dm = morphBank.GetMorphByUid(mUid);
                        if (dm == null && !string.IsNullOrEmpty(mId)) dm = morphBank.GetMorph(mId);
                        if (dm != null)
                        {
                            dm.morphValueAdjustLimits = mVal;
                            updatedNativeMorphs++;
                            log.AppendLine("  Slider [" + dm.displayName + "] -> " + mVal.ToString("F3"));
                        }
                    }
                }
            }

            // -----------------------------------------------------------------
            // 1b. Import Residual Sculpted Face / Body Morphs (.vmi + .vmb)
            // -----------------------------------------------------------------
            if (importMorphsJSON.val && morphBank != null && rootNode["morphs"] != null)
            {
                JSONArray morphArr = rootNode["morphs"].AsArray;
                if (morphArr != null && morphArr.Count > 0)
                {
                    SetStatus("1/4 Applying " + morphArr.Count + " sculpted morph(s) from Blender...");
                    yield return null;

                    for (int i = 0; i < morphArr.Count; i++)
                    {
                        JSONNode mn = morphArr[i];
                        if (mn == null) continue;
                        try
                        {
                            if (ImportSingleMorph(morphBank, dazMesh, mn, log))
                            {
                                appliedMorphs++;
                            }
                        }
                        catch (Exception ex)
                        {
                            SuperController.LogError("[VaM2Blender] Morph import error: " + ex);
                            log.AppendLine("Morph error: " + ex.Message);
                        }
                    }
                }
            }

            if (appliedMorphs > 0 || updatedNativeMorphs > 0)
            {
                try
                {
                    morphBank.RebuildAllLookups();
                    morphBank.ApplyMorphsImmediate();

                    if (dazMesh != null)
                    {
                        dazMesh.RecalculateMorphedMeshNormals(true);
                        dazMesh.RecalculateMorphedMeshTangents(true);
                    }

                    if (dcs.morphsControlUI != null)
                    {
                        dcs.morphsControlUI.ResyncMorphs();
                        dcs.morphsControlUI.ForceCategoryRefresh();
                    }
                    if (dcs.morphsControlUIAlt != null)
                    {
                        dcs.morphsControlUIAlt.ResyncMorphs();
                        dcs.morphsControlUIAlt.ForceCategoryRefresh();
                    }
                }
                catch (Exception ex)
                {
                    log.AppendLine("Morph UI sync warning: " + ex.Message);
                }
            }
            yield return null;

            // -----------------------------------------------------------------
            // 2. Import Skin Textures (Face / Torso / Limbs / Genitals)
            // -----------------------------------------------------------------
            if (importTexturesJSON.val && rootNode["skinTextures"] != null)
            {
                JSONClass skinTexObj = rootNode["skinTextures"].AsObject;
                JSONStorable texCtrl = atom.GetStorableByID("textures");
                if (skinTexObj != null && skinTexObj.Count > 0 && texCtrl != null)
                {
                    SetStatus("2/4 Applying edited skin textures...");
                    yield return null;

                    foreach (KeyValuePair<string, JSONNode> kv in skinTexObj)
                    {
                        string urlParamName = kv.Key;
                        string relTexPath = NormalizeRelPath(kv.Value != null ? kv.Value.Value : "");
                        if (string.IsNullOrEmpty(urlParamName) || string.IsNullOrEmpty(relTexPath)) continue;

                        if (!FileManagerSecure.FileExists(relTexPath, false))
                        {
                            log.AppendLine("  Missing texture file: " + relTexPath);
                            continue;
                        }

                        try
                        {
                            JSONStorableUrl urlParam = texCtrl.GetUrlJSONParam(urlParamName);
                            if (urlParam != null)
                            {
                                urlParam.val = relTexPath;
                                appliedSkinTex++;
                                log.AppendLine("  SkinTex [" + urlParamName + "] -> " + relTexPath);
                            }
                            else
                            {
                                log.AppendLine("  SkinTex param not found: " + urlParamName);
                            }
                        }
                        catch (Exception ex)
                        {
                            log.AppendLine("  SkinTex error (" + urlParamName + "): " + ex.Message);
                        }
                    }
                }
            }
            yield return null;

            // -----------------------------------------------------------------
            // 3. Import Non-Skin Material Textures & Color Tweaks
            // -----------------------------------------------------------------
            if (importTexturesJSON.val && rootNode["materialTextures"] != null)
            {
                JSONArray mtArr = rootNode["materialTextures"].AsArray;
                if (mtArr != null && mtArr.Count > 0)
                {
                    SetStatus("3/4 Applying " + mtArr.Count + " material texture override(s)...");
                    yield return null;

                    for (int i = 0; i < mtArr.Count; i++)
                    {
                        JSONNode entry = mtArr[i];
                        if (entry == null) continue;
                        string cat = entry["category"] != null ? entry["category"].Value : "";
                        string matName = entry["materialName"] != null ? entry["materialName"].Value : "";
                        string itemUid = entry["itemUid"] != null ? entry["itemUid"].Value : "";
                        string role = entry["role"] != null ? entry["role"].Value : "diffuse";
                        string texUrl = NormalizeRelPath(entry["textureUrl"] != null ? entry["textureUrl"].Value : "");

                        if (string.IsNullOrEmpty(texUrl) || !FileManagerSecure.FileExists(texUrl, false))
                        {
                            log.AppendLine("  Missing mat texture: " + texUrl);
                            continue;
                        }

                        if (ApplyMaterialTexture(atom, cat, matName, itemUid, role, texUrl, log))
                        {
                            appliedMatTex++;
                        }
                    }
                }
            }

            if (importColorsJSON.val && rootNode["materialColors"] != null)
            {
                JSONArray mcArr = rootNode["materialColors"].AsArray;
                if (mcArr != null && mcArr.Count > 0)
                {
                    for (int i = 0; i < mcArr.Count; i++)
                    {
                        JSONNode entry = mcArr[i];
                        if (entry == null) continue;
                        string cat = entry["category"] != null ? entry["category"].Value : "";
                        string matName = entry["materialName"] != null ? entry["materialName"].Value : "";
                        string itemUid = entry["itemUid"] != null ? entry["itemUid"].Value : "";
                        JSONArray colArr = entry["color"] != null ? entry["color"].AsArray : null;
                        if (colArr == null || colArr.Count < 3) continue;

                        Color c = new Color(
                            Mathf.Clamp01(colArr[0].AsFloat),
                            Mathf.Clamp01(colArr[1].AsFloat),
                            Mathf.Clamp01(colArr[2].AsFloat),
                            colArr.Count >= 4 ? Mathf.Clamp01(colArr[3].AsFloat) : 1f
                        );

                        if (ApplyMaterialColor(atom, cat, matName, itemUid, c, log))
                        {
                            appliedColors++;
                        }
                    }
                }
            }
            yield return null;

            // -----------------------------------------------------------------
            // 4. Auto-Refit Clothing & Hair to Updated Sculpted Body/Face
            // -----------------------------------------------------------------
            if (syncClothesHairJSON.val && (appliedMorphs > 0 || updatedNativeMorphs > 0))
            {
                SetStatus("4/4 Refitting clothing & hair to sculpted mesh...");
                yield return null;

                try
                {
                    dcs.SyncClothingAdjustments();
                    dcs.SyncHairAdjustments();
                }
                catch (Exception ex)
                {
                    log.AppendLine("Cloth/Hair refit warning: " + ex.Message);
                }
            }

            string summary = "IMPORT FROM BLENDER COMPLETE!\n"
                + "Package: " + pkgName + "\n\n"
                + "Applied:\n"
                + "- Native VaM Sliders Updated: " + updatedNativeMorphs + "\n"
                + "- Residual Sculpt Morphs: " + appliedMorphs + "\n"
                + "- Skin Textures: " + appliedSkinTex + "\n"
                + "- Material Textures: " + appliedMatTex + "\n"
                + "- Material Colors: " + appliedColors + "\n\n"
                + "Note: Save your Person Appearance or Scene normally in VaM to keep all edits permanently (even without this plugin).\n\n"
                + log.ToString();

            SetStatus(summary);
            isImporting = false;
        }

        private bool ImportSingleMorph(DAZMorphBank morphBank, DAZMesh dazMesh, JSONNode mn, StringBuilder log)
        {
            string morphId = mn["id"] != null ? mn["id"].Value : "";
            string displayName = mn["displayName"] != null ? mn["displayName"].Value : morphId;
            string region = mn["region"] != null ? mn["region"].Value : "Head";
            string uid = NormalizeRelPath(mn["uid"] != null ? mn["uid"].Value : "");
            string vmiPath = NormalizeRelPath(mn["vmiPath"] != null ? mn["vmiPath"].Value : "");
            string vmbPath = NormalizeRelPath(mn["vmbPath"] != null ? mn["vmbPath"].Value : "");
            string space = mn["space"] != null ? mn["space"].Value : "base";
            float targetVal = mn["value"] != null ? mn["value"].AsFloat : 1.0f;

            if (string.IsNullOrEmpty(vmbPath) || !FileManagerSecure.FileExists(vmbPath, false))
            {
                log.AppendLine("  Morph skipped (missing .vmb): " + vmbPath);
                return false;
            }

            byte[] vmbBytes = FileManagerSecure.ReadAllBytes(vmbPath);
            DAZMorphVertex[] loadedDeltas = ReadVmbDeltasFromBytes(vmbBytes, space, dazMesh);
            if (loadedDeltas == null || loadedDeltas.Length == 0)
            {
                log.AppendLine("  Morph skipped (0 valid deltas): " + morphId);
                return false;
            }

            JSONNode vmiJson = null;
            if (!string.IsNullOrEmpty(vmiPath) && FileManagerSecure.FileExists(vmiPath, false))
            {
                try
                {
                    vmiJson = JSON.Parse(FileManagerSecure.ReadAllText(vmiPath));
                }
                catch { }
            }

            // Check if this morph already exists (iterative re-import from Blender)
            DAZMorph existing = null;
            if (!string.IsNullOrEmpty(uid))
            {
                existing = morphBank.GetMorphByUid(uid);
            }
            if (existing == null && !string.IsNullOrEmpty(morphId))
            {
                existing = morphBank.GetMorph(morphId);
            }

            if (existing != null)
            {
                // Zero out old deltas cleanly before swapping delta array so zero ghost drift occurs!
                existing.morphValue = 0f;
                morphBank.ApplyMorphsImmediate();

                if (vmiJson != null)
                {
                    existing.LoadMetaFromJSON(vmiJson);
                }
                existing.uid = string.IsNullOrEmpty(uid) ? existing.uid : uid;
                existing.metaLoadPath = vmiPath;
                existing.deltasLoadPath = vmbPath;
                existing.morphName = string.IsNullOrEmpty(morphId) ? existing.morphName : morphId;
                existing.displayName = string.IsNullOrEmpty(displayName) ? existing.displayName : displayName;
                existing.region = string.IsNullOrEmpty(region) ? existing.region : region;
                existing.group = "Custom/VaM2Blender";
                existing.isRuntime = true;
                existing.isTransient = (space == "uv");
                existing.visible = true;
                existing.deltas = loadedDeltas;
                existing.numDeltas = loadedDeltas.Length;
                existing.deltasLoaded = true;
                existing.morphValueAdjustLimits = targetVal;

                log.AppendLine("  Updated morph [" + existing.displayName + "]: " + loadedDeltas.Length + " deltas, val=" + targetVal.ToString("F2"));
                return true;
            }
            else
            {
                DAZMorph dm = new DAZMorph();
                if (vmiJson != null)
                {
                    dm.LoadMetaFromJSON(vmiJson);
                }
                dm.morphName = string.IsNullOrEmpty(morphId) ? "VaM2BlenderMorph" : morphId;
                dm.displayName = string.IsNullOrEmpty(displayName) ? dm.morphName : displayName;
                dm.region = string.IsNullOrEmpty(region) ? "Head" : region;
                dm.group = "Custom/VaM2Blender";
                dm.min = -1.0f;
                dm.max = 2.0f;
                dm.uid = string.IsNullOrEmpty(uid) ? vmiPath : uid;
                dm.metaLoadPath = vmiPath;
                dm.deltasLoadPath = vmbPath;
                dm.isRuntime = true;
                dm.isTransient = (space == "uv");
                dm.visible = true;
                dm.deltas = loadedDeltas;
                dm.numDeltas = loadedDeltas.Length;
                dm.deltasLoaded = true;

                morphBank.AddMorphUsingSubBanks(dm);
                morphBank.RebuildAllLookups();
                dm.morphValueAdjustLimits = targetVal;

                log.AppendLine("  Added morph [" + dm.displayName + "] (" + dm.region + "): " + loadedDeltas.Length + " deltas, val=" + targetVal.ToString("F2"));
                return true;
            }
        }

        private DAZMorphVertex[] ReadVmbDeltasFromBytes(byte[] bytes, string space, DAZMesh dazMesh)
        {
            if (bytes == null || bytes.Length < 4) return null;
            int count = BitConverter.ToInt32(bytes, 0);
            if (count <= 0) return null;

            int maxPossible = (bytes.Length - 4) / 16;
            if (count > maxPossible) count = maxPossible;

            int numBaseVerts = (dazMesh != null) ? dazMesh.numBaseVertices : int.MaxValue;
            bool needUvRemap = string.Equals(space, "uv", StringComparison.OrdinalIgnoreCase);

            if (!needUvRemap)
            {
                List<DAZMorphVertex> list = new List<DAZMorphVertex>(count);
                int off = 4;
                for (int i = 0; i < count; i++)
                {
                    int vIdx = BitConverter.ToInt32(bytes, off);
                    float dx = BitConverter.ToSingle(bytes, off + 4);
                    float dy = BitConverter.ToSingle(bytes, off + 8);
                    float dz = BitConverter.ToSingle(bytes, off + 12);
                    off += 16;

                    if (vIdx < 0 || vIdx >= numBaseVerts) continue;
                    if (float.IsNaN(dx) || float.IsNaN(dy) || float.IsNaN(dz)) continue;

                    DAZMorphVertex mv = new DAZMorphVertex();
                    mv.vertex = vIdx;
                    mv.delta = new Vector3(dx, dy, dz);
                    list.Add(mv);
                }
                return list.ToArray();
            }
            else
            {
                // Legacy v1.0 fallback: map UV vertex indices -> Genesis 2 Base vertex indices and average seam duplicates
                Dictionary<int, int> uvToBase = (dazMesh != null) ? dazMesh.uvVertToBaseVert : null;
                Dictionary<int, Vector3> sumMap = new Dictionary<int, Vector3>();
                Dictionary<int, int> cntMap = new Dictionary<int, int>();

                int off = 4;
                for (int i = 0; i < count; i++)
                {
                    int uvIdx = BitConverter.ToInt32(bytes, off);
                    float dx = BitConverter.ToSingle(bytes, off + 4);
                    float dy = BitConverter.ToSingle(bytes, off + 8);
                    float dz = BitConverter.ToSingle(bytes, off + 12);
                    off += 16;

                    if (float.IsNaN(dx) || float.IsNaN(dy) || float.IsNaN(dz)) continue;

                    int baseIdx = uvIdx;
                    if (uvToBase != null && uvToBase.ContainsKey(uvIdx))
                    {
                        baseIdx = uvToBase[uvIdx];
                    }
                    if (baseIdx < 0 || baseIdx >= numBaseVerts) continue;

                    Vector3 d = new Vector3(dx, dy, dz);
                    Vector3 cur;
                    if (sumMap.TryGetValue(baseIdx, out cur))
                    {
                        sumMap[baseIdx] = cur + d;
                        cntMap[baseIdx] = cntMap[baseIdx] + 1;
                    }
                    else
                    {
                        sumMap[baseIdx] = d;
                        cntMap[baseIdx] = 1;
                    }
                }

                List<DAZMorphVertex> list = new List<DAZMorphVertex>(sumMap.Count);
                foreach (KeyValuePair<int, Vector3> kv in sumMap)
                {
                    DAZMorphVertex mv = new DAZMorphVertex();
                    mv.vertex = kv.Key;
                    mv.delta = kv.Value / (float)cntMap[kv.Key];
                    list.Add(mv);
                }
                return list.ToArray();
            }
        }

        private List<JSONStorable> FindMatchingMaterialStorables(Atom atom, string category, string matName, string itemUid)
        {
            List<JSONStorable> matched = new List<JSONStorable>();
            if (atom == null) return matched;

            List<string> ids = atom.GetStorableIDs();
            if (ids == null) return matched;

            string lowMat = (matName ?? "").Trim().ToLowerInvariant();
            string lowUid = (itemUid ?? "").Trim().ToLowerInvariant();
            // For clothing material names exported as "<ItemDisplayName>_<SubMatName>", also extract the tail sub-material token
            string subMatTail = lowMat;
            int us = lowMat.LastIndexOf('_');
            if (us >= 0 && us + 1 < lowMat.Length)
            {
                subMatTail = lowMat.Substring(us + 1);
            }

            for (int i = 0; i < ids.Count; i++)
            {
                string sid = ids[i];
                if (string.IsNullOrEmpty(sid)) continue;
                string lowSid = sid.ToLowerInvariant();

                if (lowSid == "geometry" || lowSid == "textures" || lowSid == "control" || lowSid.Contains("vam2blender"))
                    continue;

                JSONStorable st = atom.GetStorableByID(sid);
                if (st == null) continue;

                // Only consider storables that actually have URL or Color parameters
                List<string> uNames = st.GetUrlParamNames();
                List<string> cNames = st.GetColorParamNames();
                if ((uNames == null || uNames.Count == 0) && (cNames == null || cNames.Count == 0))
                    continue;

                bool hit = false;
                if (string.Equals(category, "body", StringComparison.OrdinalIgnoreCase))
                {
                    if (!string.IsNullOrEmpty(lowMat) &&
                        (lowSid == lowMat || lowSid == lowMat + "material" || lowSid.EndsWith(lowMat)))
                    {
                        hit = true;
                    }
                }
                else
                {
                    if (!string.IsNullOrEmpty(lowUid) && lowSid.Contains(lowUid))
                    {
                        if (string.IsNullOrEmpty(subMatTail) || lowSid.Contains(subMatTail) || lowSid.Contains("material"))
                        {
                            hit = true;
                        }
                    }
                    else if (!string.IsNullOrEmpty(lowMat) && lowSid.Contains(lowMat))
                    {
                        hit = true;
                    }
                }

                if (hit)
                {
                    matched.Add(st);
                }
            }

            return matched;
        }

        private bool ApplyMaterialTexture(Atom atom, string category, string matName, string itemUid, string role, string texUrl, StringBuilder log)
        {
            List<JSONStorable> storables = FindMatchingMaterialStorables(atom, category, matName, itemUid);
            if (storables.Count == 0)
            {
                log.AppendLine("  MatTex skipped (no matching storable for " + matName + ")");
                return false;
            }

            string lowRole = (role ?? "diffuse").ToLowerInvariant();
            bool anyApplied = false;

            for (int s = 0; s < storables.Count; s++)
            {
                JSONStorable st = storables[s];
                List<string> urlParams = st.GetUrlParamNames();
                if (urlParams == null || urlParams.Count == 0) continue;

                string targetParam = FindUrlParamForRole(urlParams, lowRole);
                if (!string.IsNullOrEmpty(targetParam))
                {
                    JSONStorableUrl u = st.GetUrlJSONParam(targetParam);
                    if (u != null)
                    {
                        u.val = texUrl;
                        anyApplied = true;
                        log.AppendLine("  MatTex [" + st.storeId + "." + targetParam + "] -> " + texUrl);
                    }
                }
            }
            return anyApplied;
        }

        private static string FindUrlParamForRole(List<string> urlParams, string role)
        {
            string[] keywords;
            string fallbackCustom;
            if (role == "normal")
            {
                keywords = new string[] { "normal", "bump" };
                fallbackCustom = "customTexture5Url";
            }
            else if (role == "specular")
            {
                keywords = new string[] { "spec" };
                fallbackCustom = "customTexture2Url";
            }
            else if (role == "gloss")
            {
                keywords = new string[] { "gloss", "rough" };
                fallbackCustom = "customTexture3Url";
            }
            else if (role == "alpha")
            {
                keywords = new string[] { "alpha", "opacity" };
                fallbackCustom = "customTexture4Url";
            }
            else if (role == "decal")
            {
                keywords = new string[] { "decal" };
                fallbackCustom = "customTexture6Url";
            }
            else
            {
                keywords = new string[] { "diffuse", "albedo", "main", "color" };
                fallbackCustom = "customTexture1Url";
            }

            for (int k = 0; k < keywords.Length; k++)
            {
                for (int i = 0; i < urlParams.Count; i++)
                {
                    if (urlParams[i].IndexOf(keywords[k], StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        return urlParams[i];
                    }
                }
            }

            for (int i = 0; i < urlParams.Count; i++)
            {
                if (string.Equals(urlParams[i], fallbackCustom, StringComparison.OrdinalIgnoreCase))
                {
                    return urlParams[i];
                }
            }

            return (role == "diffuse" && urlParams.Count > 0) ? urlParams[0] : "";
        }

        private bool ApplyMaterialColor(Atom atom, string category, string matName, string itemUid, Color color, StringBuilder log)
        {
            List<JSONStorable> storables = FindMatchingMaterialStorables(atom, category, matName, itemUid);
            if (storables.Count == 0) return false;

            bool anyApplied = false;
            for (int s = 0; s < storables.Count; s++)
            {
                JSONStorable st = storables[s];
                List<string> cParams = st.GetColorParamNames();
                if (cParams == null || cParams.Count == 0) continue;

                string targetParam = "";
                for (int i = 0; i < cParams.Count; i++)
                {
                    string cp = cParams[i];
                    if (string.Equals(cp, "diffuseColor", StringComparison.OrdinalIgnoreCase)
                        || string.Equals(cp, "color1", StringComparison.OrdinalIgnoreCase)
                        || string.Equals(cp, "color", StringComparison.OrdinalIgnoreCase))
                    {
                        targetParam = cp;
                        break;
                    }
                }
                if (string.IsNullOrEmpty(targetParam)) targetParam = cParams[0];

                JSONStorableColor jsc = st.GetColorJSONParam(targetParam);
                if (jsc != null)
                {
                    jsc.SetColor(color);
                    anyApplied = true;
                    log.AppendLine("  MatColor [" + st.storeId + "." + targetParam + "] updated");
                }
            }
            return anyApplied;
        }

        private static string NormalizeRelPath(string p)
        {
            if (string.IsNullOrEmpty(p)) return "";
            return p.Replace('\\', '/').Trim();
        }

        // =====================================================================
        // v3.0: Pure-Vertex Morph Export (V2BK) + ARKit 52 Synthesis
        // =====================================================================

        private struct ArkitRule
        {
            public string ArkitName;
            public string[] Candidates;
            public float Weight;
            public int SideSplit; // 0 = full, 1 = Left (-X in Unity), -1 = Right (+X in Unity)

            public ArkitRule(string arkitName, string[] candidates, float weight, int sideSplit)
            {
                ArkitName = arkitName;
                Candidates = candidates;
                Weight = weight;
                SideSplit = sideSplit;
            }
        }

        private static readonly ArkitRule[] ARKIT_RULES = new ArkitRule[]
        {
            new ArkitRule("eyeBlinkLeft", new string[] { "eyes closed left", "eye closed left", "eyeblinkleft", "blink left" }, 1f, 0),
            new ArkitRule("eyeBlinkLeft", new string[] { "eyes closed", "eye closed", "blink" }, 1f, 1),
            new ArkitRule("eyeBlinkRight", new string[] { "eyes closed right", "eye closed right", "eyeblinkright", "blink right" }, 1f, 0),
            new ArkitRule("eyeBlinkRight", new string[] { "eyes closed", "eye closed", "blink" }, 1f, -1),
            new ArkitRule("eyeSquintLeft", new string[] { "eyes squint left", "eye squint left", "eyesquintleft" }, 1f, 0),
            new ArkitRule("eyeSquintLeft", new string[] { "eyes squint", "eye squint", "squint" }, 1f, 1),
            new ArkitRule("eyeSquintRight", new string[] { "eyes squint right", "eye squint right", "eyesquintright" }, 1f, 0),
            new ArkitRule("eyeSquintRight", new string[] { "eyes squint", "eye squint", "squint" }, 1f, -1),
            new ArkitRule("eyeWideLeft", new string[] { "eyes wide left", "eye wide left", "eyewideleft" }, 1f, 0),
            new ArkitRule("eyeWideLeft", new string[] { "eyes wide", "eye wide", "eyes open wide", "eyelids upper up" }, 1f, 1),
            new ArkitRule("eyeWideRight", new string[] { "eyes wide right", "eye wide right", "eyewideright" }, 1f, 0),
            new ArkitRule("eyeWideRight", new string[] { "eyes wide", "eye wide", "eyes open wide", "eyelids upper up" }, 1f, -1),
            new ArkitRule("jawForward", new string[] { "jaw forward", "jaw out", "jawforward" }, 1f, 0),
            new ArkitRule("jawLeft", new string[] { "jaw left", "jaw side left", "jawleft" }, 1f, 0),
            new ArkitRule("jawLeft", new string[] { "jaw side-side", "jaw side" }, 1f, 0),
            new ArkitRule("jawRight", new string[] { "jaw right", "jaw side right", "jawright" }, 1f, 0),
            new ArkitRule("jawRight", new string[] { "jaw side-side", "jaw side" }, -1f, 0),
            new ArkitRule("jawOpen", new string[] { "mouth open", "jaw open", "jawopen", "mouth open wide" }, 1f, 0),
            new ArkitRule("mouthClose", new string[] { "mouth close", "mouth closed", "lips closed", "mouthclose" }, 1f, 0),
            new ArkitRule("mouthFunnel", new string[] { "mouth funnel", "mouth o", "lips o", "viseme o", "mouthfunnel", "mouth narrow" }, 1f, 0),
            new ArkitRule("mouthPucker", new string[] { "lips pucker", "mouth pucker", "kiss", "lips kiss", "mouthpucker", "viseme uw" }, 1f, 0),
            new ArkitRule("mouthLeft", new string[] { "mouth left", "mouth side left", "mouthleft" }, 1f, 0),
            new ArkitRule("mouthLeft", new string[] { "mouth side-side", "mouth side" }, 1f, 0),
            new ArkitRule("mouthRight", new string[] { "mouth right", "mouth side right", "mouthright" }, 1f, 0),
            new ArkitRule("mouthRight", new string[] { "mouth side-side", "mouth side" }, -1f, 0),
            new ArkitRule("mouthSmileLeft", new string[] { "mouth smile left", "smile left", "mouthsmileleft" }, 1f, 0),
            new ArkitRule("mouthSmileLeft", new string[] { "mouth smile", "mouth smile open", "mouth smile simple", "smile" }, 1f, 1),
            new ArkitRule("mouthSmileRight", new string[] { "mouth smile right", "smile right", "mouthsmileright" }, 1f, 0),
            new ArkitRule("mouthSmileRight", new string[] { "mouth smile", "mouth smile open", "mouth smile simple", "smile" }, 1f, -1),
            new ArkitRule("mouthFrownLeft", new string[] { "mouth frown left", "frown left", "mouthfrownleft" }, 1f, 0),
            new ArkitRule("mouthFrownLeft", new string[] { "mouth frown", "frown" }, 1f, 1),
            new ArkitRule("mouthFrownRight", new string[] { "mouth frown right", "frown right", "mouthfrownright" }, 1f, 0),
            new ArkitRule("mouthFrownRight", new string[] { "mouth frown", "frown" }, 1f, -1),
            new ArkitRule("mouthDimpleLeft", new string[] { "mouth dimple left", "mouthdimpleleft", "cheek dimple left" }, 1f, 0),
            new ArkitRule("mouthDimpleLeft", new string[] { "mouth dimple", "mouth corner back", "mouth narrow" }, 0.65f, 1),
            new ArkitRule("mouthDimpleRight", new string[] { "mouth dimple right", "mouthdimpleright", "cheek dimple right" }, 1f, 0),
            new ArkitRule("mouthDimpleRight", new string[] { "mouth dimple", "mouth corner back", "mouth narrow" }, 0.65f, -1),
            new ArkitRule("mouthStretchLeft", new string[] { "mouth stretch left", "mouthstretchleft" }, 1f, 0),
            new ArkitRule("mouthStretchLeft", new string[] { "mouth stretch", "mouth wide", "viseme ee", "mouth grin" }, 0.85f, 1),
            new ArkitRule("mouthStretchRight", new string[] { "mouth stretch right", "mouthstretchright" }, 1f, 0),
            new ArkitRule("mouthStretchRight", new string[] { "mouth stretch", "mouth wide", "viseme ee", "mouth grin" }, 0.85f, -1),
            new ArkitRule("mouthRollLower", new string[] { "mouth roll lower", "lip lower in", "mouthrolllower", "lips lower roll" }, 1f, 0),
            new ArkitRule("mouthRollUpper", new string[] { "mouth roll upper", "lip upper in", "mouthrollupper", "lips upper roll" }, 1f, 0),
            new ArkitRule("mouthShrugLower", new string[] { "mouth shrug lower", "lip lower up", "mouthshruglower", "chin up" }, 1f, 0),
            new ArkitRule("mouthShrugUpper", new string[] { "mouth shrug upper", "lip upper up", "mouthshrugupper" }, 1f, 0),
            new ArkitRule("mouthPressLeft", new string[] { "mouth press left", "mouthpressleft" }, 1f, 0),
            new ArkitRule("mouthPressLeft", new string[] { "mouth press", "lips press", "mouth purse" }, 0.85f, 1),
            new ArkitRule("mouthPressRight", new string[] { "mouth press right", "mouthpressright" }, 1f, 0),
            new ArkitRule("mouthPressRight", new string[] { "mouth press", "lips press", "mouth purse" }, 0.85f, -1),
            new ArkitRule("mouthLowerDownLeft", new string[] { "lip lower down left", "mouth lower down left", "mouthlowerdownleft" }, 1f, 0),
            new ArkitRule("mouthLowerDownLeft", new string[] { "lip lower down", "mouth lower down", "lips lower down" }, 1f, 1),
            new ArkitRule("mouthLowerDownRight", new string[] { "lip lower down right", "mouth lower down right", "mouthlowerdownright" }, 1f, 0),
            new ArkitRule("mouthLowerDownRight", new string[] { "lip lower down", "mouth lower down", "lips lower down" }, 1f, -1),
            new ArkitRule("mouthUpperUpLeft", new string[] { "lip upper up left", "mouth upper up left", "mouthupperupleft" }, 1f, 0),
            new ArkitRule("mouthUpperUpLeft", new string[] { "lip upper up", "mouth upper up", "lips upper up", "mouth snarl" }, 1f, 1),
            new ArkitRule("mouthUpperUpRight", new string[] { "lip upper up right", "mouth upper up right", "mouthupperupright" }, 1f, 0),
            new ArkitRule("mouthUpperUpRight", new string[] { "lip upper up", "mouth upper up", "lips upper up", "mouth snarl" }, 1f, -1),
            new ArkitRule("browDownLeft", new string[] { "brow down left", "browdownleft", "brow inner down left" }, 1f, 0),
            new ArkitRule("browDownLeft", new string[] { "brow down", "brow furrow", "brows down" }, 1f, 1),
            new ArkitRule("browDownRight", new string[] { "brow down right", "browdownright", "brow inner down right" }, 1f, 0),
            new ArkitRule("browDownRight", new string[] { "brow down", "brow furrow", "brows down" }, 1f, -1),
            new ArkitRule("browInnerUp", new string[] { "brow inner up", "browinnerup", "brows inner up", "brow up", "brows up" }, 1f, 0),
            new ArkitRule("browOuterUpLeft", new string[] { "brow outer up left", "browouterupleft", "brow up left" }, 1f, 0),
            new ArkitRule("browOuterUpLeft", new string[] { "brow outer up", "brow up", "brows up" }, 1f, 1),
            new ArkitRule("browOuterUpRight", new string[] { "brow outer up right", "browouterupright", "brow up right" }, 1f, 0),
            new ArkitRule("browOuterUpRight", new string[] { "brow outer up", "brow up", "brows up" }, 1f, -1),
            new ArkitRule("cheekPuff", new string[] { "cheeks balloon", "cheek puff", "cheekpuff", "cheeks puff", "cheeks inflate" }, 1f, 0),
            new ArkitRule("cheekSquintLeft", new string[] { "cheek squint left", "cheeksquintleft", "cheek flex left" }, 1f, 0),
            new ArkitRule("cheekSquintLeft", new string[] { "cheek squint", "cheeks flex", "cheek up" }, 1f, 1),
            new ArkitRule("cheekSquintRight", new string[] { "cheek squint right", "cheeksquintright", "cheek flex right" }, 1f, 0),
            new ArkitRule("cheekSquintRight", new string[] { "cheek squint", "cheeks flex", "cheek up" }, 1f, -1),
            new ArkitRule("noseSneerLeft", new string[] { "nose sneer left", "nosesneerleft", "nose wrinkle left" }, 1f, 0),
            new ArkitRule("noseSneerLeft", new string[] { "nose wrinkle", "nose sneer", "snarl" }, 1f, 1),
            new ArkitRule("noseSneerRight", new string[] { "nose sneer right", "nosesneerright", "nose wrinkle right" }, 1f, 0),
            new ArkitRule("noseSneerRight", new string[] { "nose wrinkle", "nose sneer", "snarl" }, 1f, -1),
            new ArkitRule("tongueOut", new string[] { "tongue out", "tongueout", "tongue extend", "tongue in-out" }, 1f, 0)
        };

        private static readonly string[] CORE_FACE_KEYWORDS = new string[]
        {
            "nose", "nostril", "eye size", "eye width", "eye height", "eye depth", "eye angle", "eyelid",
            "brow", "cheek", "jaw", "chin", "lip", "mouth width", "mouth size", "mouth height", "face",
            "ear ", "ears", "head width", "head length", "forehead", "temple"
        };

        private static readonly string[] CORE_BODY_KEYWORDS = new string[]
        {
            "breast", "cleavage", "nipple", "waist", "hip", "glute", "thigh", "calf", "calves",
            "shoulder", "arm", "torso", "stomach", "abdomen", "navel", "neck", "rib", "pear", "hourglass",
            "emaciated", "fitness", "heavy", "thin", "voluptuous", "toned", "muscular"
        };

        private static readonly string[] BONE_OR_ERC_EXCLUDED_NAMES = new string[]
        {
            "height", "body scale", "head size", "head propagate", "eyes size", "eye scale",
            "hand size", "foot size", "feet size", "arm length", "leg length", "neck length", "torso length"
        };

        private static bool IsPureVertexMorph(DAZMorph dm)
        {
            if (dm == null) return false;
            if (dm.isPoseControl) return false;
            if (dm.formulas != null && dm.formulas.Length > 0)
            {
                // Exclude bone-moving or compound ERC driver morphs so skeleton pivots and Basis never desync
                return false;
            }
            string lowName = ((dm.displayName ?? dm.morphName) ?? "").Trim().ToLowerInvariant();
            for (int i = 0; i < BONE_OR_ERC_EXCLUDED_NAMES.Length; i++)
            {
                if (lowName == BONE_OR_ERC_EXCLUDED_NAMES[i] || lowName.Contains("propagate scale"))
                    return false;
            }
            return true;
        }

        private static string ClassifyMorphCategory(DAZMorph dm)
        {
            string reg = (dm.region ?? "").ToLowerInvariant();
            string grp = (dm.group ?? "").ToLowerInvariant();
            string nm = ((dm.displayName ?? dm.morphName) ?? "").ToLowerInvariant();
            if (reg.Contains("expression") || grp.Contains("expression") || grp.Contains("pose") || nm.Contains("smile") || nm.Contains("frown") || nm.Contains("blink") || nm.Contains("viseme"))
                return "expression";
            if (reg.Contains("head") || reg.Contains("face") || grp.Contains("head") || grp.Contains("face") || grp.Contains("eye") || grp.Contains("nose") || grp.Contains("mouth") || grp.Contains("lip"))
                return "face";
            return "body";
        }

        private static bool MatchesAnyKeyword(string textLower, string[] keywords)
        {
            if (string.IsNullOrEmpty(textLower) || keywords == null) return false;
            for (int i = 0; i < keywords.Length; i++)
            {
                if (!string.IsNullOrEmpty(keywords[i]) && textLower.Contains(keywords[i]))
                    return true;
            }
            return false;
        }

        private static float Smoothstep(float edge0, float edge1, float x)
        {
            float t = Mathf.Clamp01((x - edge0) / (edge1 - edge0));
            return t * t * (3f - 2f * t);
        }

        private class ExportedMorphRecord
        {
            public string Id;
            public string Uid;
            public string DisplayName;
            public string Region;
            public string Group;
            public string Category;
            public float Min;
            public float Max;
            public float Value;
            public bool IsArkit;
            public List<DAZMorphVertex> Deltas;
        }

        private Dictionary<string, DAZMorph> BuildMorphNameLookup(DAZMorphBank morphBank)
        {
            Dictionary<string, DAZMorph> map = new Dictionary<string, DAZMorph>(StringComparer.OrdinalIgnoreCase);
            if (morphBank == null || morphBank.morphs == null) return map;
            for (int i = 0; i < morphBank.morphs.Count; i++)
            {
                DAZMorph dm = morphBank.morphs[i];
                if (dm == null) continue;
                if (!string.IsNullOrEmpty(dm.displayName) && !map.ContainsKey(dm.displayName.Trim()))
                    map[dm.displayName.Trim()] = dm;
                if (!string.IsNullOrEmpty(dm.morphName) && !map.ContainsKey(dm.morphName.Trim()))
                    map[dm.morphName.Trim()] = dm;
            }
            return map;
        }

        private List<ExportedMorphRecord> SynthesizeArkit52BaseRecords(
            DAZCharacterSelector dcs,
            DAZSkinV2 skin,
            DAZMorphBank morphBank,
            bool includeEyeLookMorphs)
        {
            List<ExportedMorphRecord> results = new List<ExportedMorphRecord>();
            if (skin == null || skin.dazMesh == null) return results;

            DAZMesh dazMesh = skin.dazMesh;
            int numBase = dazMesh.numBaseVertices;
            Vector3[] baseVerts = new Vector3[numBase];
            if (dazMesh.baseVertices != null && dazMesh.baseVertices.Length >= numBase)
            {
                Array.Copy(dazMesh.baseVertices, baseVerts, numBase);
            }
            // Prefer morphed UV coordinates mapped back to base vertices so eye pivots match customized face shape
            Vector3[] morphedUV = dazMesh.morphedUVVertices ?? dazMesh.UVVertices;
            Dictionary<int, int> uvMapForBase = dazMesh.uvVertToBaseVert;
            if (morphedUV != null && uvMapForBase != null)
            {
                foreach (KeyValuePair<int, int> kv in uvMapForBase)
                {
                    if (kv.Key >= 0 && kv.Key < morphedUV.Length && kv.Value >= 0 && kv.Value < numBase)
                    {
                        baseVerts[kv.Value] = morphedUV[kv.Key];
                    }
                }
            }

            Dictionary<string, DAZMorph> lookup = BuildMorphNameLookup(morphBank);
            HashSet<string> emitted = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            for (int r = 0; r < ARKIT_RULES.Length; r++)
            {
                ArkitRule rule = ARKIT_RULES[r];
                if (emitted.Contains(rule.ArkitName)) continue;

                DAZMorph src = null;
                for (int c = 0; c < rule.Candidates.Length; c++)
                {
                    if (lookup.TryGetValue(rule.Candidates[c], out src) && src != null)
                        break;
                }
                if (src == null) continue;

                if (!src.deltasLoaded)
                {
                    try { src.LoadDeltas(); } catch { }
                }
                if (src.deltas == null || src.deltas.Length == 0) continue;

                List<DAZMorphVertex> outDeltas = new List<DAZMorphVertex>(src.deltas.Length);
                for (int i = 0; i < src.deltas.Length; i++)
                {
                    DAZMorphVertex dv = src.deltas[i];
                    if (dv.vertex < 0 || dv.vertex >= numBase) continue;
                    float w = rule.Weight;
                    if (rule.SideSplit != 0)
                    {
                        // Unity LH: character's LEFT is -X, RIGHT is +X
                        float leftX = -baseVerts[dv.vertex].x;
                        float lMask = Smoothstep(-0.012f, 0.012f, leftX);
                        w *= (rule.SideSplit > 0 ? lMask : (1f - lMask));
                    }
                    Vector3 d = dv.delta * w;
                    if (d.sqrMagnitude > 1e-12f)
                    {
                        DAZMorphVertex mv = new DAZMorphVertex();
                        mv.vertex = dv.vertex;
                        mv.delta = d;
                        outDeltas.Add(mv);
                    }
                }

                if (outDeltas.Count > 0)
                {
                    emitted.Add(rule.ArkitName);
                    ExportedMorphRecord rec = new ExportedMorphRecord();
                    rec.Id = rule.ArkitName;
                    rec.Uid = "ARKit52/" + rule.ArkitName;
                    rec.DisplayName = rule.ArkitName;
                    rec.Region = "Head";
                    rec.Group = "ARKit52";
                    rec.Category = "arkit";
                    rec.Min = 0f;
                    rec.Max = 1f;
                    rec.Value = 0f;
                    rec.IsArkit = true;
                    rec.Deltas = outDeltas;
                    results.Add(rec);
                }
            }

            // Synthesize 8 ARKit eyeLook* Morph Targets by rotating lEye/rEye-weighted base vertices
            if (includeEyeLookMorphs && orderedBones != null && bodyVertBoneIdx != null && bodyVertBoneWgt != null)
            {
                int lEyeBoneIdx = -1, rEyeBoneIdx = -1;
                Vector3 lPivot = Vector3.zero, rPivot = Vector3.zero;
                for (int i = 0; i < orderedBones.Count; i++)
                {
                    DAZBone b = orderedBones[i];
                    if (b == null) continue;
                    if (string.Equals(b.id, "lEye", StringComparison.OrdinalIgnoreCase))
                    {
                        lEyeBoneIdx = i;
                        lPivot = b.morphedLocalToWorldMatrix.GetColumn(3);
                    }
                    else if (string.Equals(b.id, "rEye", StringComparison.OrdinalIgnoreCase))
                    {
                        rEyeBoneIdx = i;
                        rPivot = b.morphedLocalToWorldMatrix.GetColumn(3);
                    }
                }

                if (lEyeBoneIdx >= 0 || rEyeBoneIdx >= 0)
                {
                    float[] lBaseW = new float[numBase];
                    float[] rBaseW = new float[numBase];
                    Dictionary<int, int> uvToBase = dazMesh.uvVertToBaseVert;
                    for (int uv = 0; uv < bodyVertCount; uv++)
                    {
                        int bi = uv;
                        if (uvToBase != null && uvToBase.ContainsKey(uv)) bi = uvToBase[uv];
                        if (bi < 0 || bi >= numBase) continue;
                        int base4 = uv * 4;
                        for (int k = 0; k < 4; k++)
                        {
                            int bIdx = bodyVertBoneIdx[base4 + k];
                            float bw = bodyVertBoneWgt[base4 + k];
                            if (bw <= 1e-4f) continue;
                            if (bIdx == lEyeBoneIdx && bw > lBaseW[bi]) lBaseW[bi] = bw;
                            if (bIdx == rEyeBoneIdx && bw > rBaseW[bi]) rBaseW[bi] = bw;
                        }
                    }

                    // Unity LH: face forward +Z, up +Y, character LEFT is -X
                    // Using Quaternion.AngleAxis (Unity LH rotation rule: +angle around +X pitches DOWN, -angle pitches UP;
                    // +angle around +Y turns toward +X = character RIGHT, -angle around +Y turns toward -X = character LEFT)
                    float deg = 20f;
                    AddEyeLookTarget(results, emitted, "eyeLookUpLeft", baseVerts, lBaseW, lPivot, Quaternion.AngleAxis(-deg, Vector3.right));
                    AddEyeLookTarget(results, emitted, "eyeLookDownLeft", baseVerts, lBaseW, lPivot, Quaternion.AngleAxis(deg, Vector3.right));
                    AddEyeLookTarget(results, emitted, "eyeLookInLeft", baseVerts, lBaseW, lPivot, Quaternion.AngleAxis(deg, Vector3.up));
                    AddEyeLookTarget(results, emitted, "eyeLookOutLeft", baseVerts, lBaseW, lPivot, Quaternion.AngleAxis(-deg, Vector3.up));

                    AddEyeLookTarget(results, emitted, "eyeLookUpRight", baseVerts, rBaseW, rPivot, Quaternion.AngleAxis(-deg, Vector3.right));
                    AddEyeLookTarget(results, emitted, "eyeLookDownRight", baseVerts, rBaseW, rPivot, Quaternion.AngleAxis(deg, Vector3.right));
                    AddEyeLookTarget(results, emitted, "eyeLookInRight", baseVerts, rBaseW, rPivot, Quaternion.AngleAxis(-deg, Vector3.up));
                    AddEyeLookTarget(results, emitted, "eyeLookOutRight", baseVerts, rBaseW, rPivot, Quaternion.AngleAxis(deg, Vector3.up));
                }
            }

            return results;
        }

        private static void AddEyeLookTarget(
            List<ExportedMorphRecord> results,
            HashSet<string> emitted,
            string targetName,
            Vector3[] baseVerts,
            float[] weights,
            Vector3 pivot,
            Quaternion rot)
        {
            if (emitted.Contains(targetName)) return;
            List<DAZMorphVertex> deltas = new List<DAZMorphVertex>();
            for (int i = 0; i < baseVerts.Length; i++)
            {
                float w = weights[i];
                if (w <= 1e-4f) continue;
                Vector3 off = baseVerts[i] - pivot;
                Vector3 rotOff = rot * off;
                Vector3 d = (rotOff - off) * w;
                if (d.sqrMagnitude > 1e-12f)
                {
                    DAZMorphVertex mv = new DAZMorphVertex();
                    mv.vertex = i;
                    mv.delta = d;
                    deltas.Add(mv);
                }
            }
            if (deltas.Count > 0)
            {
                emitted.Add(targetName);
                ExportedMorphRecord rec = new ExportedMorphRecord();
                rec.Id = targetName;
                rec.Uid = "ARKit52/" + targetName;
                rec.DisplayName = targetName;
                rec.Region = "Head";
                rec.Group = "ARKit52";
                rec.Category = "arkit";
                rec.Min = 0f;
                rec.Max = 1f;
                rec.Value = 0f;
                rec.IsArkit = true;
                rec.Deltas = deltas;
                results.Add(rec);
            }
        }

        private IEnumerator ExportBodyMorphsV2BKCoroutine(
            DAZCharacterSelector dcs,
            DAZSkinV2 skin,
            string meshDir,
            JSONClass manifest,
            StringBuilder log)
        {
            if (dcs == null || skin == null || skin.dazMesh == null || dcs.morphBank1 == null)
                yield break;

            DAZMorphBank morphBank = dcs.morphBank1;
            DAZMesh dazMesh = skin.dazMesh;
            int numBase = dazMesh.numBaseVertices;

            string preset = (morphPresetJSON != null ? morphPresetJSON.val : "Active + Core Face/Body + ARKit 52") ?? "";
            bool includeCore = preset.Contains("Core");
            bool includeArkit = preset.Contains("ARKit");
            bool includeAll = preset.Contains("All Pure-Vertex");
            int maxMorphCap = includeAll ? 600 : 240;

            string[] userKeywords = null;
            if (morphKeywordFilterJSON != null && !string.IsNullOrEmpty(morphKeywordFilterJSON.val))
            {
                string[] rawKw = morphKeywordFilterJSON.val.Split(new char[] { ',', ';', ' ' }, StringSplitOptions.RemoveEmptyEntries);
                userKeywords = new string[rawKw.Length];
                for (int i = 0; i < rawKw.Length; i++) userKeywords[i] = rawKw[i].Trim().ToLowerInvariant();
            }

            List<ExportedMorphRecord> records = new List<ExportedMorphRecord>();
            HashSet<string> addedUids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            List<DAZMorph> allMorphs = morphBank.morphs;
            if (allMorphs != null)
            {
                for (int i = 0; i < allMorphs.Count; i++)
                {
                    if (records.Count >= maxMorphCap) break;
                    DAZMorph dm = allMorphs[i];
                    if (dm == null || !IsPureVertexMorph(dm)) continue;

                    string uidKey = !string.IsNullOrEmpty(dm.uid) ? dm.uid : dm.morphName;
                    if (string.IsNullOrEmpty(uidKey) || addedUids.Contains(uidKey)) continue;

                    bool isActive = Mathf.Abs(dm.morphValue) > 0.001f;
                    string lowText = (((dm.displayName ?? "") + " " + (dm.morphName ?? "") + " " + (dm.group ?? "")).ToLowerInvariant());
                    bool matchesUserKw = (userKeywords != null && MatchesAnyKeyword(lowText, userKeywords));
                    bool matchesCore = includeCore && dm.visible && (MatchesAnyKeyword(lowText, CORE_FACE_KEYWORDS) || MatchesAnyKeyword(lowText, CORE_BODY_KEYWORDS));
                    bool matchesAll = includeAll && dm.visible;

                    if (!isActive && !matchesUserKw && !matchesCore && !matchesAll) continue;

                    if (!dm.deltasLoaded)
                    {
                        try { dm.LoadDeltas(); } catch { }
                    }
                    if (dm.deltas == null || dm.deltas.Length == 0) continue;

                    List<DAZMorphVertex> cleanDeltas = new List<DAZMorphVertex>(dm.deltas.Length);
                    for (int k = 0; k < dm.deltas.Length; k++)
                    {
                        DAZMorphVertex dv = dm.deltas[k];
                        if (dv.vertex >= 0 && dv.vertex < numBase && dv.delta.sqrMagnitude > 1e-12f)
                        {
                            cleanDeltas.Add(dv);
                        }
                    }
                    if (cleanDeltas.Count == 0) continue;

                    addedUids.Add(uidKey);
                    ExportedMorphRecord rec = new ExportedMorphRecord();
                    rec.Id = !string.IsNullOrEmpty(dm.morphName) ? dm.morphName : uidKey;
                    rec.Uid = uidKey;
                    rec.DisplayName = !string.IsNullOrEmpty(dm.displayName) ? dm.displayName : rec.Id;
                    rec.Region = dm.region ?? "Head";
                    rec.Group = dm.group ?? "";
                    rec.Category = ClassifyMorphCategory(dm);
                    rec.Min = dm.min;
                    rec.Max = dm.max;
                    rec.Value = dm.morphValue;
                    rec.IsArkit = false;
                    rec.Deltas = cleanDeltas;
                    records.Add(rec);

                    if ((records.Count % 25) == 0)
                    {
                        yield return null;
                    }
                }
            }

            if (includeArkit)
            {
                List<ExportedMorphRecord> arkitRecs = SynthesizeArkit52BaseRecords(dcs, skin, morphBank, true);
                for (int i = 0; i < arkitRecs.Count; i++)
                {
                    records.Add(arkitRecs[i]);
                }
            }

            if (records.Count == 0) yield break;

            // Serialize sparse V2BK binary
            int totalBytes = 16;
            for (int i = 0; i < records.Count; i++)
            {
                totalBytes += 4 + records[i].Deltas.Count * 16;
            }
            byte[] bin = new byte[totalBytes];
            int pos = 0;
            bin[pos++] = (byte)'V';
            bin[pos++] = (byte)'2';
            bin[pos++] = (byte)'B';
            bin[pos++] = (byte)'K';
            WriteUInt32(bin, ref pos, 1u);
            WriteUInt32(bin, ref pos, (uint)numBase);
            WriteUInt32(bin, ref pos, (uint)records.Count);

            JSONArray morphsJson = new JSONArray();
            for (int i = 0; i < records.Count; i++)
            {
                ExportedMorphRecord r = records[i];
                WriteUInt32(bin, ref pos, (uint)r.Deltas.Count);
                for (int k = 0; k < r.Deltas.Count; k++)
                {
                    DAZMorphVertex dv = r.Deltas[k];
                    WriteInt32(bin, ref pos, dv.vertex);
                    WriteFloat(bin, ref pos, dv.delta.x);
                    WriteFloat(bin, ref pos, dv.delta.y);
                    WriteFloat(bin, ref pos, dv.delta.z);
                }

                JSONClass mj = new JSONClass();
                mj["index"].AsInt = i;
                mj["id"] = r.Id;
                mj["uid"] = r.Uid;
                mj["displayName"] = r.DisplayName;
                mj["region"] = r.Region;
                mj["group"] = r.Group;
                mj["category"] = r.Category;
                mj["min"].AsFloat = r.Min;
                mj["max"].AsFloat = r.Max;
                mj["value"].AsFloat = r.Value;
                mj["isArkit"].AsBool = r.IsArkit;
                mj["deltaCount"].AsInt = r.Deltas.Count;
                morphsJson.Add(mj);
            }

            string relPath = "meshes/body_morphs.v2bmk";
            FileManagerSecure.WriteAllBytes(meshDir + "/body_morphs.v2bmk", bin);
            manifest["morphsFile"] = relPath;
            manifest["morphs"] = morphsJson;
            log.AppendLine("Morphs (V2BK): " + records.Count + " shape keys (" + (totalBytes / 1024) + " KB)");
        }

        // =====================================================================
        // v3.0: Direct Modular UE5 Export (Pure C# glTF 2.0 Binary .glb)
        // =====================================================================

        private struct UEMatInfo
        {
            public string SlotName;
            public string Archetype;
            public bool TwoSided;
            public string DiffuseTexId;
            public string DecalTexId;
            public string NormalTexId;
            public string SpecTexId;
            public string GlossTexId;
            public string AlphaTexId;
            public Color Tint;
            public Color RootColor;
            public Color TipColor;
            public float Roughness;
            public float Metallic;
            public float Specular;
            public float NormalStrength;
            public float Opacity;
            public float AlphaAdjust;
        }

        private IEnumerator ExportPersonToUECoroutine()
        {
            isExporting = true;
            StringBuilder log = new StringBuilder();

            Atom atom = GetContainingAtom();
            if (atom == null)
            {
                SetStatus("ERROR: Containing atom is null.");
                isExporting = false;
                yield break;
            }

            DAZCharacterSelector dcs = atom.GetStorableByID("geometry") as DAZCharacterSelector;
            if (dcs == null || dcs.selectedCharacter == null || dcs.selectedCharacter.skin == null)
            {
                SetStatus("ERROR: Character or DAZSkinV2 is not loaded.");
                isExporting = false;
                yield break;
            }

            DAZCharacter selectedChar = dcs.selectedCharacter;
            DAZSkinV2 skin = selectedChar.skin;
            DAZBones rootBones = dcs.rootBones != null ? dcs.rootBones : selectedChar.rootBonesForSkinning;

            string folderName = SanitizeFileName(exportNameJSON.val);
            if (string.IsNullOrEmpty(folderName))
            {
                folderName = SanitizeFileName(atom.uid) + "_UE5";
            }

            string exportDir = UE_EXPORT_ROOT + "/" + folderName;
            string meshDir = exportDir + "/meshes";
            string texDir = exportDir + "/textures";

            try
            {
                FileManagerSecure.CreateDirectory(UE_EXPORT_ROOT);
                FileManagerSecure.CreateDirectory(exportDir);
                FileManagerSecure.CreateDirectory(meshDir);
                FileManagerSecure.CreateDirectory(texDir);
            }
            catch (Exception ex)
            {
                SetStatus("ERROR creating UE export directories: " + ex.Message);
                isExporting = false;
                yield break;
            }

            // Reset shared export caches
            exportedTextureIdByInstance = new Dictionary<int, string>();
            texturesJsonArray = new JSONArray();
            exportedMaterialIdByInstance = new Dictionary<int, string>();
            materialsJsonArray = new JSONArray();
            boneIdToIndex = new Dictionary<string, int>();
            orderedBones = new List<DAZBone>();
            textureCounter = 0;
            materialCounter = 0;
            bodyVertBoneIdx = null;
            bodyVertBoneWgt = null;
            bodyVertCount = 0;

            SetStatus("UE5 1/5 Collecting Genesis 2 skeleton + floor root bone...");
            yield return null;

            CollectOrderedBones(rootBones);
            for (int i = 0; i < orderedBones.Count; i++)
            {
                boneIdToIndex[orderedBones[i].id] = i;
            }

            // Compute floor Y from body rest vertices so UE5 root bone sits cleanly at (0,0,0) under feet
            DAZMesh bodyDazMesh = skin.dazMesh;
            Vector3[] bodyRestVerts = bodyDazMesh.morphedUVVertices;
            if (bodyRestVerts == null || bodyRestVerts.Length != bodyDazMesh.numUVVertices)
                bodyRestVerts = bodyDazMesh.UVVertices;

            float floorY = 0f;
            if (bodyRestVerts != null && bodyRestVerts.Length > 0)
            {
                floorY = float.MaxValue;
                for (int i = 0; i < bodyRestVerts.Length; i++)
                {
                    if (bodyRestVerts[i].y < floorY) floorY = bodyRestVerts[i].y;
                }
                if (floorY > 10f || floorY < -10f) floorY = 0f;
            }

            // Build UE unified skeleton arrays (index 0 = synthetic "root", index i+1 = orderedBones[i])
            int jointCount = orderedBones.Count + 1;
            string[] jointNames = new string[jointCount];
            int[] jointParents = new int[jointCount];
            Matrix4x4[] jointWorldGltf = new Matrix4x4[jointCount];

            jointNames[0] = "root";
            jointParents[0] = -1;
            jointWorldGltf[0] = Matrix4x4.identity;

            for (int i = 0; i < orderedBones.Count; i++)
            {
                DAZBone b = orderedBones[i];
                int jIdx = i + 1;
                jointNames[jIdx] = b.id;
                int pIdx = 0; // default parent = root
                if (b.parentBone != null && boneIdToIndex.ContainsKey(b.parentBone.id))
                {
                    pIdx = boneIdToIndex[b.parentBone.id] + 1;
                }
                jointParents[jIdx] = pIdx;
                jointWorldGltf[jIdx] = UnityMatToGltfMat(b.morphedLocalToWorldMatrix, floorY);
            }

            JSONArray partsJson = new JSONArray();
            Dictionary<string, UEMatInfo> ueMaterials = new Dictionary<string, UEMatInfo>();
            JSONArray arkitNamesJson = new JSONArray();

            // -----------------------------------------------------------------
            // 2. Export Primary Body GLB (with ARKit 52 Morph Targets)
            // -----------------------------------------------------------------
            SetStatus("UE5 2/5 Building modular Body .glb + ARKit 52 Morph Targets...");
            yield return null;

            try
            {
                ushort[] wBoneIdx;
                float[] wBoneWgt;
                BuildBodySkinWeights(skin, bodyDazMesh, out wBoneIdx, out wBoneWgt);
                bodyVertBoneIdx = wBoneIdx;
                bodyVertBoneWgt = wBoneWgt;
                bodyVertCount = bodyDazMesh.numUVVertices;

                // Shift bone indices by +1 to account for synthetic "root" at index 0
                ushort[] ueBodyJoints = ShiftJointIndices(wBoneIdx, bodyVertCount, 1);

                Material[] mats = (skin.GPUmaterials != null && skin.GPUmaterials.Length > 0) ? skin.GPUmaterials : bodyDazMesh.materials;
                bool[] matsEnabled = (skin.materialsEnabled != null && skin.materialsEnabled.Length > 0) ? skin.materialsEnabled : bodyDazMesh.materialsEnabled;
                string[] matNames = (skin.materialNames != null && skin.materialNames.Length > 0) ? skin.materialNames : bodyDazMesh.materialNames;

                List<string> slotNames;
                List<bool> matVisList;
                CollectUEMaterials(mats, matsEnabled, matNames, "body", "", texDir, ueMaterials, out slotNames, out matVisList);

                List<byte> fCounts;
                List<short> fMats;
                List<uint> fIdx;
                CollectDAZMeshFaces(bodyDazMesh, matVisList, out fCounts, out fMats, out fIdx);

                Vector3[] normals = bodyDazMesh.morphedUVNormals ?? bodyDazMesh.UVNormals;
                Vector2[] uvs = bodyDazMesh.UV ?? bodyDazMesh.OrigUV;

                // Build Morph Targets for UE Body (ARKit 52 + optional relative body/face morphs)
                List<string> targetNames = new List<string>();
                List<Vector3[]> targetUvDeltas = new List<Vector3[]>();

                if (ueIncludeArkit52JSON.val && dcs.morphBank1 != null)
                {
                    List<ExportedMorphRecord> arkitRecs = SynthesizeArkit52BaseRecords(dcs, skin, dcs.morphBank1, ueBakeEyeLookMorphsJSON.val);
                    for (int a = 0; a < arkitRecs.Count; a++)
                    {
                        Vector3[] uvD = ExpandBaseDeltasToUV(arkitRecs[a].Deltas, bodyDazMesh);
                        targetNames.Add(arkitRecs[a].Id);
                        targetUvDeltas.Add(uvD);
                        arkitNamesJson.Add(arkitRecs[a].Id);
                    }
                }

                if (ueIncludeBodyFaceMorphsJSON.val && dcs.morphBank1 != null && dcs.morphBank1.morphs != null)
                {
                    int extraAdded = 0;
                    for (int m = 0; m < dcs.morphBank1.morphs.Count && extraAdded < 60; m++)
                    {
                        DAZMorph dm = dcs.morphBank1.morphs[m];
                        if (dm == null || !dm.visible || !IsPureVertexMorph(dm)) continue;
                        string low = ((dm.displayName ?? dm.morphName) ?? "").ToLowerInvariant();
                        if (!MatchesAnyKeyword(low, CORE_FACE_KEYWORDS) && !MatchesAnyKeyword(low, CORE_BODY_KEYWORDS)) continue;
                        if (!dm.deltasLoaded) { try { dm.LoadDeltas(); } catch { } }
                        if (dm.deltas == null || dm.deltas.Length == 0) continue;
                        List<DAZMorphVertex> dl = new List<DAZMorphVertex>(dm.deltas);
                        targetNames.Add(dm.displayName ?? dm.morphName);
                        targetUvDeltas.Add(ExpandBaseDeltasToUV(dl, bodyDazMesh));
                        extraAdded++;
                    }
                }

                byte[] bodyGlb = BuildModularSkinnedGlb(
                    "Body",
                    jointNames, jointParents, jointWorldGltf,
                    bodyRestVerts, normals, uvs, floorY,
                    ueBodyJoints, wBoneWgt,
                    fCounts, fMats, fIdx, slotNames,
                    targetNames, targetUvDeltas
                );
                FileManagerSecure.WriteAllBytes(meshDir + "/body.glb", bodyGlb);

                JSONClass bp = new JSONClass();
                bp["id"] = "body";
                bp["name"] = "Body";
                bp["role"] = "body";
                bp["file"] = "meshes/body.glb";
                bp["isPrimarySkeleton"].AsBool = true;
                JSONArray bSlots = new JSONArray();
                for (int s = 0; s < slotNames.Count; s++)
                {
                    if (!string.IsNullOrEmpty(slotNames[s])) bSlots.Add(slotNames[s]);
                }
                bp["materialSlots"] = bSlots;
                partsJson.Add(bp);
                log.AppendLine("UE Body GLB: " + bodyRestVerts.Length + " verts, " + targetNames.Count + " morph targets (" + (bodyGlb.Length / 1024) + " KB)");
            }
            catch (Exception ex)
            {
                SuperController.LogError("[VaM2UE] Body GLB error: " + ex);
                log.AppendLine("Body GLB error: " + ex.Message);
            }
            yield return null;

            // -----------------------------------------------------------------
            // 3. Export Modular Clothing GLBs (sharing exact same skeleton)
            // -----------------------------------------------------------------
            if (exportClothingJSON.val && dcs.clothingItems != null)
            {
                int cIdx = 0;
                for (int i = 0; i < dcs.clothingItems.Length; i++)
                {
                    DAZClothingItem ci = dcs.clothingItems[i];
                    if (ci == null || !ci.active || !ci.gameObject.activeInHierarchy) continue;

                    SetStatus("UE5 3/5 Exporting modular clothing: " + ci.displayName);
                    yield return null;

                    try
                    {
                        ExportUEModularDynamicItem(ci, "clothing", ref cIdx, jointNames, jointParents, jointWorldGltf, floorY, meshDir, texDir, partsJson, ueMaterials, log);
                    }
                    catch (Exception ex)
                    {
                        log.AppendLine("UE Clothing error (" + ci.displayName + "): " + ex.Message);
                    }
                }
            }

            // -----------------------------------------------------------------
            // 4. Export Modular Hair GLBs (Mesh Hair + Sim Hair -> Game-Ready Ribbon Cards)
            // -----------------------------------------------------------------
            if (exportHairJSON.val && dcs.hairItems != null)
            {
                int hIdx = 0;
                for (int i = 0; i < dcs.hairItems.Length; i++)
                {
                    DAZHairGroup hi = dcs.hairItems[i];
                    if (hi == null || !hi.active || !hi.gameObject.activeInHierarchy) continue;

                    SetStatus("UE5 4/5 Exporting modular hair: " + hi.displayName);
                    yield return null;

                    try
                    {
                        ExportUEModularDynamicItem(hi, "hair_card", ref hIdx, jointNames, jointParents, jointWorldGltf, floorY, meshDir, texDir, partsJson, ueMaterials, log);
                    }
                    catch (Exception ex)
                    {
                        log.AppendLine("UE Hair mesh error (" + hi.displayName + "): " + ex.Message);
                    }

                    HairSettings[] hsArr = hi.GetComponentsInChildren<HairSettings>(false);
                    for (int h = 0; h < hsArr.Length; h++)
                    {
                        HairSettings hs = hsArr[h];
                        if (hs == null || !hs.gameObject.activeInHierarchy) continue;
                        try
                        {
                            ExportUESimHairRibbonGlb(hi, hs, dcs, ref hIdx, jointNames, jointParents, jointWorldGltf, floorY, meshDir, partsJson, ueMaterials, log);
                        }
                        catch (Exception ex)
                        {
                            log.AppendLine("UE SimHair card error (" + hi.displayName + "): " + ex.Message);
                        }
                        yield return null;
                    }
                }
            }

            // -----------------------------------------------------------------
            // 5. Write Unified ue_manifest.json
            // -----------------------------------------------------------------
            SetStatus("UE5 5/5 Writing ue_manifest.json...");
            yield return null;

            JSONClass ueManifest = new JSONClass();
            ueManifest["format"] = "VaM2UE";
            ueManifest["version"].AsInt = 3;
            ueManifest["source"] = "VaM";
            ueManifest["characterName"] = SanitizeFileName(atom.uid);
            ueManifest["gender"] = dcs.gender.ToString().ToLowerInvariant();
            ueManifest["coordinateConvention"] = "glTF_RH_YUp_Meters";

            JSONClass skelJson = new JSONClass();
            skelJson["rootBone"] = "root";
            skelJson["retargetRoot"] = "hip";
            skelJson["preset"] = "Genesis2";
            ueManifest["skeleton"] = skelJson;

            JSONClass arkitJson = new JSONClass();
            arkitJson["mappedCount"].AsInt = arkitNamesJson.Count;
            arkitJson["hasEyeLookMorphs"].AsBool = ueBakeEyeLookMorphsJSON.val;
            arkitJson["targets"] = arkitNamesJson;
            ueManifest["arkit52"] = arkitJson;

            ueManifest["parts"] = partsJson;

            // Textures list
            JSONArray ueTexArr = new JSONArray();
            for (int t = 0; t < texturesJsonArray.Count; t++)
            {
                JSONNode tn = texturesJsonArray[t];
                JSONClass ut = new JSONClass();
                ut["id"] = tn["id"];
                ut["file"] = tn["file"];
                bool isNorm = tn["isNormal"].AsBool;
                bool isLin = tn["isLinear"].AsBool;
                ut["isNormal"].AsBool = isNorm;
                ut["srgb"].AsBool = !(isNorm || isLin);
                ueTexArr.Add(ut);
            }
            ueManifest["textures"] = ueTexArr;

            // Materials dictionary keyed by slotName
            JSONClass ueMatsObj = new JSONClass();
            foreach (KeyValuePair<string, UEMatInfo> kv in ueMaterials)
            {
                UEMatInfo mi = kv.Value;
                JSONClass mo = new JSONClass();
                mo["archetype"] = mi.Archetype;
                mo["twoSided"].AsBool = mi.TwoSided;

                JSONClass mt = new JSONClass();
                mt["diffuse"] = mi.DiffuseTexId ?? "";
                mt["decal"] = mi.DecalTexId ?? "";
                mt["normal"] = mi.NormalTexId ?? "";
                mt["specular"] = mi.SpecTexId ?? "";
                mt["gloss"] = mi.GlossTexId ?? "";
                mt["alpha"] = mi.AlphaTexId ?? "";
                mo["textures"] = mt;

                JSONClass mc = new JSONClass();
                mc["tint"] = ColorToJson(mi.Tint);
                mc["rootColor"] = ColorToJson(mi.RootColor);
                mc["tipColor"] = ColorToJson(mi.TipColor);
                mo["colors"] = mc;

                JSONClass ms = new JSONClass();
                ms["roughness"].AsFloat = mi.Roughness;
                ms["metallic"].AsFloat = mi.Metallic;
                ms["specular"].AsFloat = mi.Specular;
                ms["normalStrength"].AsFloat = mi.NormalStrength;
                ms["opacity"].AsFloat = mi.Opacity;
                ms["alphaAdjust"].AsFloat = mi.AlphaAdjust;
                mo["scalars"] = ms;

                ueMatsObj[kv.Key] = mo;
            }
            ueManifest["materials"] = ueMatsObj;

            try
            {
                FileManagerSecure.WriteAllText(exportDir + "/ue_manifest.json", ueManifest.ToString(""));
                string fullPath = FileManagerSecure.GetFullPath(exportDir);
                SetStatus(
                    "DIRECT UE5 EXPORT COMPLETE!\n"
                    + "Output folder:\n" + fullPath + "\n\n"
                    + "- Modular Parts (.glb): " + partsJson.Count + "\n"
                    + "- ARKit 52 Morph Targets: " + arkitNamesJson.Count + "\n"
                    + "- Materials: " + ueMaterials.Count + "\n"
                    + "- Textures (PNG): " + ueTexArr.Count + "\n\n"
                    + "Next: In Unreal Engine 5 -> Tools -> VaM2UE -> Import Character and pick ue_manifest.json!\n\n"
                    + log.ToString()
                );
            }
            catch (Exception ex)
            {
                SetStatus("ERROR writing ue_manifest.json: " + ex.Message);
            }

            isExporting = false;
        }

        private static ushort[] ShiftJointIndices(ushort[] src, int vertCount, int offset)
        {
            ushort[] dst = new ushort[vertCount * 4];
            if (src == null) return dst;
            int len = Mathf.Min(src.Length, dst.Length);
            for (int i = 0; i < len; i++)
            {
                dst[i] = (ushort)(src[i] + offset);
            }
            return dst;
        }

        private static Vector3[] ExpandBaseDeltasToUV(List<DAZMorphVertex> baseDeltas, DAZMesh dazMesh)
        {
            int numUV = dazMesh.numUVVertices;
            int numBase = dazMesh.numBaseVertices;
            Vector3[] baseTable = new Vector3[numBase];
            for (int i = 0; i < baseDeltas.Count; i++)
            {
                int vi = baseDeltas[i].vertex;
                if (vi >= 0 && vi < numBase) baseTable[vi] = baseDeltas[i].delta;
            }
            Vector3[] uvOut = new Vector3[numUV];
            Dictionary<int, int> uvMap = dazMesh.uvVertToBaseVert;
            for (int u = 0; u < numUV; u++)
            {
                int bi = u;
                if (uvMap != null && uvMap.ContainsKey(u)) bi = uvMap[u];
                if (bi >= 0 && bi < numBase) uvOut[u] = baseTable[bi];
            }
            return uvOut;
        }

        private void CollectUEMaterials(
            Material[] mats,
            bool[] matsEnabled,
            string[] matNames,
            string category,
            string prefix,
            string texDir,
            Dictionary<string, UEMatInfo> ueMaterials,
            out List<string> slotNames,
            out List<bool> matVisList)
        {
            slotNames = new List<string>();
            matVisList = new List<bool>();
            int count = (mats != null) ? mats.Length : 0;

            for (int m = 0; m < count; m++)
            {
                Material mat = mats[m];
                bool enabled = (matsEnabled == null || m >= matsEnabled.Length) ? true : matsEnabled[m];
                bool visible = enabled && !IsHiddenMaterial(mat);
                matVisList.Add(visible);

                string rawName = (matNames != null && m < matNames.Length && !string.IsNullOrEmpty(matNames[m]))
                    ? matNames[m]
                    : (mat != null ? mat.name : ("Mat_" + m));
                string slotName = string.IsNullOrEmpty(prefix) ? rawName : (prefix + "_" + rawName);
                slotName = SanitizeFileName(slotName);

                if (!visible && !exportHiddenMaterialsJSON.val)
                {
                    slotNames.Add("");
                    continue;
                }

                slotNames.Add(slotName);
                if (ueMaterials.ContainsKey(slotName) || mat == null) continue;

                string lowName = rawName.ToLowerInvariant();
                string lowShader = (mat.shader != null ? mat.shader.name : "").ToLowerInvariant();

                UEMatInfo info = new UEMatInfo();
                info.SlotName = slotName;
                info.Tint = mat.HasProperty("_Color") ? mat.GetColor("_Color") : Color.white;
                info.RootColor = new Color(0.1f, 0.06f, 0.04f, 1f);
                info.TipColor = new Color(0.22f, 0.14f, 0.09f, 1f);
                info.AlphaAdjust = mat.HasProperty("_AlphaAdjust") ? mat.GetFloat("_AlphaAdjust") : 0f;
                info.Opacity = Mathf.Clamp01(info.Tint.a + info.AlphaAdjust);
                info.NormalStrength = mat.HasProperty("_DiffuseBumpiness") ? mat.GetFloat("_DiffuseBumpiness") : (mat.HasProperty("_BumpScale") ? mat.GetFloat("_BumpScale") : 0.8f);
                info.Metallic = mat.HasProperty("_Metallic") ? mat.GetFloat("_Metallic") : 0f;
                float specInt = mat.HasProperty("_SpecInt") ? mat.GetFloat("_SpecInt") : (mat.HasProperty("_SpecularIntensity") ? mat.GetFloat("_SpecularIntensity") : 0.5f);
                info.Specular = Mathf.Clamp(specInt * 0.24f, 0.05f, 0.8f);
                float gloss = mat.HasProperty("_Shininess") ? mat.GetFloat("_Shininess") : (mat.HasProperty("_Gloss") ? mat.GetFloat("_Gloss") : 4f);
                info.Roughness = Mathf.Clamp(1f - (gloss - 1.5f) / 7.5f, 0.15f, 0.88f);

                if (exportTexturesJSON.val)
                {
                    if (mat.HasProperty("_MainTex") && mat.GetTexture("_MainTex") != null)
                        info.DiffuseTexId = ExportTexture(mat.GetTexture("_MainTex"), slotName + "_MainTex", false, false, texDir);
                    if (mat.HasProperty("_DecalTex") && mat.GetTexture("_DecalTex") != null)
                        info.DecalTexId = ExportTexture(mat.GetTexture("_DecalTex"), slotName + "_DecalTex", false, false, texDir);
                    if (mat.HasProperty("_BumpMap") && mat.GetTexture("_BumpMap") != null)
                        info.NormalTexId = ExportTexture(mat.GetTexture("_BumpMap"), slotName + "_BumpMap", true, true, texDir);
                    if (mat.HasProperty("_SpecTex") && mat.GetTexture("_SpecTex") != null)
                        info.SpecTexId = ExportTexture(mat.GetTexture("_SpecTex"), slotName + "_SpecTex", false, true, texDir);
                    if (mat.HasProperty("_GlossTex") && mat.GetTexture("_GlossTex") != null)
                        info.GlossTexId = ExportTexture(mat.GetTexture("_GlossTex"), slotName + "_GlossTex", false, true, texDir);
                    if (mat.HasProperty("_AlphaTex") && mat.GetTexture("_AlphaTex") != null)
                        info.AlphaTexId = ExportTexture(mat.GetTexture("_AlphaTex"), slotName + "_AlphaTex", false, true, texDir);
                }

                // Classify archetype cleanly for VaM2UE Master Materials
                if (lowName.Contains("eyemoisture") || lowName.Contains("cornea") || lowName.Contains("eyereflection") || lowName.Contains("tear"))
                {
                    info.Archetype = "eye_cornea";
                    info.Opacity = 0.04f;
                    info.Roughness = 0.02f;
                }
                else if (lowName.Contains("eyelash") || lowName.Contains("lash"))
                {
                    info.Archetype = "eyelash";
                    info.TwoSided = true;
                }
                else if (lowName.Contains("pupil"))
                {
                    info.Archetype = "pupil";
                    info.Roughness = 0.92f;
                    info.Specular = 0.0f;
                }
                else if (lowName.Contains("iris"))
                {
                    info.Archetype = "iris";
                    info.Roughness = 0.65f;
                    info.Specular = 0.10f;
                }
                else if (category == "body" && lowName.Contains("lip"))
                {
                    info.Archetype = "lips";
                    info.Roughness = 0.34f;
                }
                else if (category == "body" && lowShader.Contains("subsurface") && !lowName.Contains("teeth") && !lowName.Contains("sclera") && !lowName.Contains("nail") && !lowName.Contains("tongue") && !lowName.Contains("mouth"))
                {
                    info.Archetype = "skin";
                }
                else if (category == "hair_card" || lowName.Contains("scalp") || lowShader.Contains("hair"))
                {
                    info.Archetype = "hair_card";
                    info.TwoSided = true;
                }
                else if (info.Opacity < 0.95f || !string.IsNullOrEmpty(info.AlphaTexId) || lowShader.Contains("alpha") || lowShader.Contains("transparent"))
                {
                    info.Archetype = "cloth_translucent";
                    info.TwoSided = true;
                }
                else
                {
                    info.Archetype = "cloth_opaque";
                    info.TwoSided = true;
                }

                ueMaterials[slotName] = info;
            }
        }

        private void ExportUEModularDynamicItem(
            DAZDynamicItem item,
            string role,
            ref int counter,
            string[] jointNames,
            int[] jointParents,
            Matrix4x4[] jointWorldGltf,
            float floorY,
            string meshDir,
            string texDir,
            JSONArray partsJson,
            Dictionary<string, UEMatInfo> ueMaterials,
            StringBuilder log)
        {
            DAZSkinWrap[] wraps = item.GetComponentsInChildren<DAZSkinWrap>(false);
            string safeDisp = SanitizeFileName(item.displayName);

            for (int i = 0; i < wraps.Length; i++)
            {
                DAZSkinWrap sw = wraps[i];
                if (sw == null || sw.dazMesh == null || !sw.gameObject.activeInHierarchy) continue;
                DAZMesh dm = sw.dazMesh;
                int vCount = dm.numUVVertices;
                if (vCount <= 0) continue;

                Vector3[] restVerts = dm.morphedUVVertices ?? dm.UVVertices;
                Vector3[] normals = dm.morphedUVNormals ?? dm.UVNormals;
                Vector2[] uvs = dm.UV ?? dm.OrigUV;

                ushort[] wIdx = null;
                float[] wWgt = null;
                if (sw.wrapStore != null && sw.wrapStore.wrapVertices != null && bodyVertBoneIdx != null)
                {
                    TransferSkinWrapWeights(sw.wrapStore.wrapVertices, dm, out wIdx, out wWgt);
                }
                ushort[] ueJoints = ShiftJointIndices(wIdx, vCount, 1);

                Material[] mats = (sw.GPUmaterials != null && sw.GPUmaterials.Length > 0) ? sw.GPUmaterials : dm.materials;
                bool[] matsEn = (sw.materialsEnabled != null && sw.materialsEnabled.Length > 0) ? sw.materialsEnabled : dm.materialsEnabled;
                string[] matNames = (sw.materialNames != null && sw.materialNames.Length > 0) ? sw.materialNames : dm.materialNames;

                List<string> slotNames;
                List<bool> matVis;
                CollectUEMaterials(mats, matsEn, matNames, role, safeDisp, texDir, ueMaterials, out slotNames, out matVis);

                List<byte> fCounts;
                List<short> fMats;
                List<uint> fIdx;
                CollectDAZMeshFaces(dm, matVis, out fCounts, out fMats, out fIdx);
                if (fCounts.Count == 0) continue;

                counter++;
                string partId = (role == "hair_card" ? "hair_" : "cloth_") + counter.ToString("00") + "_" + safeDisp;
                string relFile = "meshes/" + partId + ".glb";

                byte[] glb = BuildModularSkinnedGlb(
                    partId,
                    jointNames, jointParents, jointWorldGltf,
                    restVerts, normals, uvs, floorY,
                    ueJoints, wWgt,
                    fCounts, fMats, fIdx, slotNames,
                    null, null
                );
                FileManagerSecure.WriteAllBytes(meshDir + "/" + partId + ".glb", glb);

                JSONClass pj = new JSONClass();
                pj["id"] = partId;
                pj["name"] = item.displayName;
                pj["role"] = role;
                pj["file"] = relFile;
                pj["isPrimarySkeleton"].AsBool = false;
                JSONArray pSlots = new JSONArray();
                for (int s = 0; s < slotNames.Count; s++)
                {
                    if (!string.IsNullOrEmpty(slotNames[s])) pSlots.Add(slotNames[s]);
                }
                pj["materialSlots"] = pSlots;
                partsJson.Add(pj);
                log.AppendLine("  UE " + role + " [" + partId + "]: " + vCount + " verts");
            }
        }

        private void ExportUESimHairRibbonGlb(
            DAZHairGroup hairItem,
            HairSettings hs,
            DAZCharacterSelector dcs,
            ref int hIdx,
            string[] jointNames,
            int[] jointParents,
            Matrix4x4[] jointWorldGltf,
            float floorY,
            string meshDir,
            JSONArray partsJson,
            Dictionary<string, UEMatInfo> ueMaterials,
            StringBuilder log)
        {
            if (hs.StandsSettings == null || hs.StandsSettings.Segments < 2) return;
            int segments = hs.StandsSettings.Segments;
            Vector3[] rawPts = null;
            int strandCount = 0;

            if (hs.RuntimeData != null && hs.RuntimeData.Particles != null && hs.RuntimeData.Particles.Count >= segments)
            {
                try
                {
                    GPParticle[] parts = null;
                    if (hs.RuntimeData.Particles.ComputeBuffer != null)
                    {
                        parts = new GPParticle[hs.RuntimeData.Particles.Count];
                        hs.RuntimeData.Particles.ComputeBuffer.GetData(parts);
                    }
                    else if (hs.RuntimeData.Particles.Data != null)
                    {
                        parts = hs.RuntimeData.Particles.Data;
                    }
                    if (parts != null && parts.Length >= segments)
                    {
                        strandCount = parts.Length / segments;
                        rawPts = new Vector3[strandCount * segments];
                        for (int i = 0; i < rawPts.Length; i++) rawPts[i] = parts[i].Position;
                    }
                }
                catch { }
            }
            if (rawPts == null || strandCount == 0) return;

            DAZBone attachBone = dcs.headBone;
            int headJointIdx = 1; // fallback
            if (attachBone != null && boneIdToIndex.ContainsKey(attachBone.id))
                headJointIdx = boneIdToIndex[attachBone.id] + 1;
            Matrix4x4 poseToRest = (attachBone != null)
                ? (attachBone.morphedLocalToWorldMatrix * GetBonePosedMatrix(attachBone).inverse)
                : Matrix4x4.identity;

            float baseWidth = 0.0045f;
            Color rootColor = new Color(0.12f, 0.08f, 0.06f, 1f);
            Color tipColor = new Color(0.22f, 0.15f, 0.10f, 1f);
            if (hs.RenderSettings != null && hs.RenderSettings.RootTipColorProvider != null)
            {
                rootColor = hs.RenderSettings.RootTipColorProvider.RootColor;
                tipColor = hs.RenderSettings.RootTipColorProvider.TipColor;
            }
            if (hs.LODSettings != null && hs.LODSettings.FixedWidth > 0.0001f)
            {
                baseWidth = Mathf.Clamp(hs.LODSettings.FixedWidth * 2.4f, 0.0025f, 0.012f);
            }

            // Build lightweight Game-Ready Ribbon Strips in rest space
            List<Vector3> verts = new List<Vector3>(strandCount * segments * 2);
            List<Vector3> norms = new List<Vector3>(strandCount * segments * 2);
            List<Vector2> uvs = new List<Vector2>(strandCount * segments * 2);
            List<byte> fCounts = new List<byte>();
            List<short> fMats = new List<short>();
            List<uint> fIdx = new List<uint>();

            for (int s = 0; s < strandCount; s++)
            {
                int bIdx = s * segments;
                float len = 0f;
                Vector3[] sPts = new Vector3[segments];
                for (int k = 0; k < segments; k++)
                {
                    sPts[k] = poseToRest.MultiplyPoint3x4(rawPts[bIdx + k]);
                    if (k > 0) len += Vector3.Distance(sPts[k], sPts[k - 1]);
                }
                if (len < 0.001f) continue;

                int vStart = verts.Count;
                Vector3 prevSide = Vector3.right;
                for (int k = 0; k < segments; k++)
                {
                    Vector3 tang = (k == 0) ? (sPts[1] - sPts[0]) : (k == segments - 1 ? (sPts[k] - sPts[k - 1]) : (sPts[k + 1] - sPts[k - 1]));
                    if (tang.sqrMagnitude < 1e-10f) tang = Vector3.down; else tang.Normalize();
                    Vector3 refAx = (Mathf.Abs(tang.z) < 0.9f) ? Vector3.forward : Vector3.right;
                    Vector3 side = Vector3.Cross(tang, refAx);
                    if (side.sqrMagnitude < 1e-10f) side = prevSide;
                    else
                    {
                        side.Normalize();
                        if (Vector3.Dot(side, prevSide) < 0f) side = -side;
                    }
                    prevSide = side;
                    Vector3 nrm = Vector3.Cross(side, tang).normalized;

                    float t = (float)k / (float)(segments - 1);
                    float hw = baseWidth * (1f - 0.78f * t);
                    verts.Add(sPts[k] - side * hw);
                    verts.Add(sPts[k] + side * hw);
                    norms.Add(nrm);
                    norms.Add(nrm);
                    uvs.Add(new Vector2(0f, t));
                    uvs.Add(new Vector2(1f, t));
                }

                for (int k = 0; k < segments - 1; k++)
                {
                    uint a = (uint)(vStart + k * 2);
                    fCounts.Add(4);
                    fMats.Add(0);
                    fIdx.Add(a);
                    fIdx.Add(a + 1);
                    fIdx.Add(a + 3);
                    fIdx.Add(a + 2);
                }
            }

            if (fCounts.Count == 0) return;

            int vTotal = verts.Count;
            ushort[] wIdx = new ushort[vTotal * 4];
            float[] wWgt = new float[vTotal * 4];
            for (int i = 0; i < vTotal; i++)
            {
                wIdx[i * 4] = (ushort)headJointIdx;
                wWgt[i * 4] = 1f;
            }

            hIdx++;
            string safeName = SanitizeFileName(hairItem.displayName);
            string partId = "hair_" + hIdx.ToString("00") + "_" + safeName;
            string slotName = "HairMat_" + safeName;

            if (!ueMaterials.ContainsKey(slotName))
            {
                UEMatInfo hm = new UEMatInfo();
                hm.SlotName = slotName;
                hm.Archetype = "hair_card";
                hm.TwoSided = true;
                hm.Tint = rootColor;
                hm.RootColor = rootColor;
                hm.TipColor = tipColor;
                hm.Roughness = 0.38f;
                hm.Specular = 0.25f;
                hm.Opacity = 1f;
                ueMaterials[slotName] = hm;
            }

            List<string> slotNames = new List<string> { slotName };
            byte[] glb = BuildModularSkinnedGlb(
                partId,
                jointNames, jointParents, jointWorldGltf,
                verts.ToArray(), norms.ToArray(), uvs.ToArray(), floorY,
                wIdx, wWgt,
                fCounts, fMats, fIdx, slotNames,
                null, null
            );
            FileManagerSecure.WriteAllBytes(meshDir + "/" + partId + ".glb", glb);

            JSONClass pj = new JSONClass();
            pj["id"] = partId;
            pj["name"] = hairItem.displayName;
            pj["role"] = "hair_card";
            pj["file"] = "meshes/" + partId + ".glb";
            pj["isPrimarySkeleton"].AsBool = false;
            JSONArray pSlots = new JSONArray();
            pSlots.Add(slotName);
            pj["materialSlots"] = pSlots;
            partsJson.Add(pj);
            log.AppendLine("  UE SimHair Cards [" + partId + "]: " + strandCount + " ribbons (" + vTotal + " verts)");
        }

        private static Matrix4x4 UnityMatToGltfMat(Matrix4x4 mU, float floorY)
        {
            // P_ug = diag(-1, 1, 1, 1); M_g = P_ug * M_u * P_ug with Y shifted by -floorY
            Matrix4x4 mG = mU;
            mG.m01 = -mU.m01; mG.m02 = -mU.m02; mG.m03 = -mU.m03;
            mG.m10 = -mU.m10; mG.m13 = mU.m13 - floorY;
            mG.m20 = -mU.m20;
            return mG;
        }

        private static Quaternion MatrixToQuaternion(Matrix4x4 m)
        {
            Vector3 fwd = new Vector3(m.m02, m.m12, m.m22);
            Vector3 up = new Vector3(m.m01, m.m11, m.m21);
            if (fwd.sqrMagnitude < 1e-8f || up.sqrMagnitude < 1e-8f) return Quaternion.identity;
            return Quaternion.LookRotation(fwd.normalized, up.normalized);
        }

        private static void AppendBytesAligned4(List<byte> bin, byte[] data, out int byteOffset)
        {
            while ((bin.Count & 3) != 0) bin.Add(0);
            byteOffset = bin.Count;
            bin.AddRange(data);
        }

        private static byte[] BuildModularSkinnedGlb(
            string meshName,
            string[] jointNames,
            int[] jointParents,
            Matrix4x4[] jointWorldGltf,
            Vector3[] unityVerts,
            Vector3[] unityNormals,
            Vector2[] uvs,
            float floorY,
            ushort[] jointIdx4,
            float[] jointWgt4,
            List<byte> faceCounts,
            List<short> faceMats,
            List<uint> faceIndices,
            List<string> slotNames,
            List<string> targetNames,
            List<Vector3[]> targetUnityDeltas)
        {
            int vCount = unityVerts.Length;
            int jointCount = jointNames.Length;
            List<byte> bin = new List<byte>(vCount * 64);

            // Helper to register bufferView + accessor
            JSONArray bufferViews = new JSONArray();
            JSONArray accessors = new JSONArray();

            Func<byte[], int, int, string, int, Vector3, Vector3, bool, int> addAccessor =
                delegate(byte[] raw, int compType, int count, string accType, int target, Vector3 minV, Vector3 maxV, bool hasMinMax)
                {
                    int bOff;
                    AppendBytesAligned4(bin, raw, out bOff);
                    int bvIdx = bufferViews.Count;
                    JSONClass bv = new JSONClass();
                    bv["buffer"].AsInt = 0;
                    bv["byteOffset"].AsInt = bOff;
                    bv["byteLength"].AsInt = raw.Length;
                    if (target != 0) bv["target"].AsInt = target;
                    bufferViews.Add(bv);

                    int accIdx = accessors.Count;
                    JSONClass acc = new JSONClass();
                    acc["bufferView"].AsInt = bvIdx;
                    acc["componentType"].AsInt = compType;
                    acc["count"].AsInt = count;
                    acc["type"] = accType;
                    if (hasMinMax)
                    {
                        acc["min"] = Vec3ToJson(minV);
                        acc["max"] = Vec3ToJson(maxV);
                    }
                    accessors.Add(acc);
                    return accIdx;
                };

            // 1. POSITION (glTF RH: (-x, y - floorY, z))
            byte[] posBuf = new byte[vCount * 12];
            int pPos = 0;
            Vector3 minP = new Vector3(float.MaxValue, float.MaxValue, float.MaxValue);
            Vector3 maxP = new Vector3(float.MinValue, float.MinValue, float.MinValue);
            for (int i = 0; i < vCount; i++)
            {
                float gx = -unityVerts[i].x;
                float gy = unityVerts[i].y - floorY;
                float gz = unityVerts[i].z;
                if (gx < minP.x) minP.x = gx; if (gx > maxP.x) maxP.x = gx;
                if (gy < minP.y) minP.y = gy; if (gy > maxP.y) maxP.y = gy;
                if (gz < minP.z) minP.z = gz; if (gz > maxP.z) maxP.z = gz;
                WriteFloat(posBuf, ref pPos, gx);
                WriteFloat(posBuf, ref pPos, gy);
                WriteFloat(posBuf, ref pPos, gz);
            }
            int accPos = addAccessor(posBuf, 5126, vCount, "VEC3", 34962, minP, maxP, true);

            // 2. NORMAL (glTF RH: (-nx, ny, nz))
            byte[] nrmBuf = new byte[vCount * 12];
            int pNrm = 0;
            for (int i = 0; i < vCount; i++)
            {
                Vector3 n = (unityNormals != null && i < unityNormals.Length) ? unityNormals[i] : Vector3.up;
                Vector3 gn = new Vector3(-n.x, n.y, n.z);
                if (gn.sqrMagnitude < 1e-8f) gn = Vector3.up; else gn.Normalize();
                WriteFloat(nrmBuf, ref pNrm, gn.x);
                WriteFloat(nrmBuf, ref pNrm, gn.y);
                WriteFloat(nrmBuf, ref pNrm, gn.z);
            }
            int accNrm = addAccessor(nrmBuf, 5126, vCount, "VEC3", 34962, Vector3.zero, Vector3.zero, false);

            // 3. TEXCOORD_0 (glTF V = 1 - Unity V)
            byte[] uvBuf = new byte[vCount * 8];
            int pUv = 0;
            for (int i = 0; i < vCount; i++)
            {
                Vector2 uv = (uvs != null && i < uvs.Length) ? uvs[i] : Vector2.zero;
                WriteFloat(uvBuf, ref pUv, uv.x);
                WriteFloat(uvBuf, ref pUv, 1f - uv.y);
            }
            int accUv = addAccessor(uvBuf, 5126, vCount, "VEC2", 34962, Vector3.zero, Vector3.zero, false);

            // 4. JOINTS_0 (VEC4 UNSIGNED_SHORT = 5123) & WEIGHTS_0 (VEC4 FLOAT = 5126)
            byte[] jBuf = new byte[vCount * 8];
            byte[] wBuf = new byte[vCount * 16];
            int pJ = 0, pW = 0;
            for (int i = 0; i < vCount; i++)
            {
                int b4 = i * 4;
                float w0 = (jointWgt4 != null && b4 + 3 < jointWgt4.Length) ? jointWgt4[b4] : 1f;
                float w1 = (jointWgt4 != null && b4 + 3 < jointWgt4.Length) ? jointWgt4[b4 + 1] : 0f;
                float w2 = (jointWgt4 != null && b4 + 3 < jointWgt4.Length) ? jointWgt4[b4 + 2] : 0f;
                float w3 = (jointWgt4 != null && b4 + 3 < jointWgt4.Length) ? jointWgt4[b4 + 3] : 0f;
                float sum = w0 + w1 + w2 + w3;
                if (sum > 1e-6f) { w0 /= sum; w1 /= sum; w2 /= sum; w3 /= sum; }
                else { w0 = 1f; w1 = w2 = w3 = 0f; }

                ushort j0 = (jointIdx4 != null && b4 + 3 < jointIdx4.Length && jointIdx4[b4] < jointCount) ? jointIdx4[b4] : (ushort)0;
                ushort j1 = (jointIdx4 != null && b4 + 3 < jointIdx4.Length && jointIdx4[b4 + 1] < jointCount) ? jointIdx4[b4 + 1] : (ushort)0;
                ushort j2 = (jointIdx4 != null && b4 + 3 < jointIdx4.Length && jointIdx4[b4 + 2] < jointCount) ? jointIdx4[b4 + 2] : (ushort)0;
                ushort j3 = (jointIdx4 != null && b4 + 3 < jointIdx4.Length && jointIdx4[b4 + 3] < jointCount) ? jointIdx4[b4 + 3] : (ushort)0;

                WriteUInt16(jBuf, ref pJ, j0); WriteUInt16(jBuf, ref pJ, j1); WriteUInt16(jBuf, ref pJ, j2); WriteUInt16(jBuf, ref pJ, j3);
                WriteFloat(wBuf, ref pW, w0); WriteFloat(wBuf, ref pW, w1); WriteFloat(wBuf, ref pW, w2); WriteFloat(wBuf, ref pW, w3);
            }
            int accJoints = addAccessor(jBuf, 5123, vCount, "VEC4", 34962, Vector3.zero, Vector3.zero, false);
            int accWeights = addAccessor(wBuf, 5126, vCount, "VEC4", 34962, Vector3.zero, Vector3.zero, false);

            // 5. Morph Targets (POSITION deltas in glTF RH: (-dx, dy, dz))
            JSONArray targetsJson = new JSONArray();
            JSONArray targetNamesJson = new JSONArray();
            if (targetNames != null && targetUnityDeltas != null)
            {
                for (int t = 0; t < targetNames.Count; t++)
                {
                    Vector3[] dArr = targetUnityDeltas[t];
                    if (dArr == null || dArr.Length != vCount) continue;
                    byte[] dBuf = new byte[vCount * 12];
                    int pD = 0;
                    Vector3 dMin = new Vector3(float.MaxValue, float.MaxValue, float.MaxValue);
                    Vector3 dMax = new Vector3(float.MinValue, float.MinValue, float.MinValue);
                    for (int i = 0; i < vCount; i++)
                    {
                        float dx = -dArr[i].x;
                        float dy = dArr[i].y;
                        float dz = dArr[i].z;
                        if (dx < dMin.x) dMin.x = dx; if (dx > dMax.x) dMax.x = dx;
                        if (dy < dMin.y) dMin.y = dy; if (dy > dMax.y) dMax.y = dy;
                        if (dz < dMin.z) dMin.z = dz; if (dz > dMax.z) dMax.z = dz;
                        WriteFloat(dBuf, ref pD, dx);
                        WriteFloat(dBuf, ref pD, dy);
                        WriteFloat(dBuf, ref pD, dz);
                    }
                    int accD = addAccessor(dBuf, 5126, vCount, "VEC3", 34962, dMin, dMax, true);
                    JSONClass tObj = new JSONClass();
                    tObj["POSITION"].AsInt = accD;
                    targetsJson.Add(tObj);
                    targetNamesJson.Add(targetNames[t]);
                }
            }

            // 6. Group triangulated faces by material slot (reversing winding for LH->RH!)
            Dictionary<int, List<uint>> trisByMat = new Dictionary<int, List<uint>>();
            int cursor = 0;
            for (int f = 0; f < faceCounts.Count; f++)
            {
                int fc = faceCounts[f];
                int matIdx = faceMats[f];
                if (matIdx < 0 || matIdx >= slotNames.Count || string.IsNullOrEmpty(slotNames[matIdx]))
                {
                    cursor += fc;
                    continue;
                }
                List<uint> triList;
                if (!trisByMat.TryGetValue(matIdx, out triList))
                {
                    triList = new List<uint>();
                    trisByMat[matIdx] = triList;
                }
                if (fc >= 3)
                {
                    uint i0 = faceIndices[cursor];
                    for (int k = 1; k + 1 < fc; k++)
                    {
                        // Unity LH CW reflected by det(P_ug) = -1 maps directly to glTF RH CCW outward normals!
                        triList.Add(i0);
                        triList.Add(faceIndices[cursor + k]);
                        triList.Add(faceIndices[cursor + k + 1]);
                    }
                }
                cursor += fc;
            }

            JSONArray gltfMaterials = new JSONArray();
            JSONArray primitives = new JSONArray();
            Dictionary<int, int> matSlotToGltfIdx = new Dictionary<int, int>();

            foreach (KeyValuePair<int, List<uint>> kv in trisByMat)
            {
                int mSlot = kv.Key;
                List<uint> tIdx = kv.Value;
                if (tIdx.Count == 0) continue;

                int gltfMatIdx = gltfMaterials.Count;
                matSlotToGltfIdx[mSlot] = gltfMatIdx;
                JSONClass gm = new JSONClass();
                gm["name"] = slotNames[mSlot];
                JSONClass pbr = new JSONClass();
                pbr["roughnessFactor"].AsFloat = 0.5f;
                pbr["metallicFactor"].AsFloat = 0.0f;
                gm["pbrMetallicRoughness"] = pbr;
                gltfMaterials.Add(gm);

                byte[] idxBuf = new byte[tIdx.Count * 4];
                int pI = 0;
                for (int k = 0; k < tIdx.Count; k++) WriteUInt32(idxBuf, ref pI, tIdx[k]);
                int accIdx = addAccessor(idxBuf, 5125, tIdx.Count, "SCALAR", 34963, Vector3.zero, Vector3.zero, false);

                JSONClass prim = new JSONClass();
                JSONClass attrs = new JSONClass();
                attrs["POSITION"].AsInt = accPos;
                attrs["NORMAL"].AsInt = accNrm;
                attrs["TEXCOORD_0"].AsInt = accUv;
                attrs["JOINTS_0"].AsInt = accJoints;
                attrs["WEIGHTS_0"].AsInt = accWeights;
                prim["attributes"] = attrs;
                prim["indices"].AsInt = accIdx;
                prim["material"].AsInt = gltfMatIdx;
                if (targetsJson.Count > 0) prim["targets"] = targetsJson;
                primitives.Add(prim);
            }

            // 7. InverseBindMatrices (MAT4 column-major)
            byte[] ibmBuf = new byte[jointCount * 64];
            int pIbm = 0;
            for (int j = 0; j < jointCount; j++)
            {
                Matrix4x4 inv = jointWorldGltf[j].inverse;
                // glTF MAT4 is column-major!
                WriteFloat(ibmBuf, ref pIbm, inv.m00); WriteFloat(ibmBuf, ref pIbm, inv.m10); WriteFloat(ibmBuf, ref pIbm, inv.m20); WriteFloat(ibmBuf, ref pIbm, inv.m30);
                WriteFloat(ibmBuf, ref pIbm, inv.m01); WriteFloat(ibmBuf, ref pIbm, inv.m11); WriteFloat(ibmBuf, ref pIbm, inv.m21); WriteFloat(ibmBuf, ref pIbm, inv.m31);
                WriteFloat(ibmBuf, ref pIbm, inv.m02); WriteFloat(ibmBuf, ref pIbm, inv.m12); WriteFloat(ibmBuf, ref pIbm, inv.m22); WriteFloat(ibmBuf, ref pIbm, inv.m32);
                WriteFloat(ibmBuf, ref pIbm, inv.m03); WriteFloat(ibmBuf, ref pIbm, inv.m13); WriteFloat(ibmBuf, ref pIbm, inv.m23); WriteFloat(ibmBuf, ref pIbm, inv.m33);
            }
            int accIbm = addAccessor(ibmBuf, 5126, jointCount, "MAT4", 0, Vector3.zero, Vector3.zero, false);

            // 8. Nodes: 0..jointCount-1 = skeleton joints, node[jointCount] = skinned mesh node
            JSONArray nodes = new JSONArray();
            List<int>[] childrenByJoint = new List<int>[jointCount];
            for (int j = 0; j < jointCount; j++) childrenByJoint[j] = new List<int>();
            for (int j = 1; j < jointCount; j++)
            {
                int p = (jointParents[j] >= 0 && jointParents[j] < jointCount) ? jointParents[j] : 0;
                childrenByJoint[p].Add(j);
            }

            for (int j = 0; j < jointCount; j++)
            {
                JSONClass jn = new JSONClass();
                jn["name"] = jointNames[j];
                Matrix4x4 localM = (j == 0) ? jointWorldGltf[0] : (jointWorldGltf[jointParents[j]].inverse * jointWorldGltf[j]);
                Vector3 t = new Vector3(localM.m03, localM.m13, localM.m23);
                Quaternion q = MatrixToQuaternion(localM);
                jn["translation"] = Vec3ToJson(t);
                JSONArray qArr = new JSONArray();
                qArr.Add(new JSONData(q.x)); qArr.Add(new JSONData(q.y)); qArr.Add(new JSONData(q.z)); qArr.Add(new JSONData(q.w));
                jn["rotation"] = qArr;
                if (childrenByJoint[j].Count > 0)
                {
                    JSONArray ch = new JSONArray();
                    for (int c = 0; c < childrenByJoint[j].Count; c++) ch.Add(new JSONData(childrenByJoint[j][c]));
                    jn["children"] = ch;
                }
                nodes.Add(jn);
            }

            int meshNodeIdx = nodes.Count;
            JSONClass meshNode = new JSONClass();
            meshNode["name"] = meshName;
            meshNode["mesh"].AsInt = 0;
            meshNode["skin"].AsInt = 0;
            nodes.Add(meshNode);

            // 9. Assemble glTF Root JSON
            while ((bin.Count & 3) != 0) bin.Add(0);
            JSONClass gltf = new JSONClass();
            JSONClass asset = new JSONClass();
            asset["version"] = "2.0";
            asset["generator"] = "VaM2Blender_UE_v3.0";
            gltf["asset"] = asset;
            gltf["scene"].AsInt = 0;

            JSONArray scenes = new JSONArray();
            JSONClass sc = new JSONClass();
            JSONArray scNodes = new JSONArray();
            scNodes.Add(new JSONData(0)); // root bone
            scNodes.Add(new JSONData(meshNodeIdx));
            sc["nodes"] = scNodes;
            scenes.Add(sc);
            gltf["scenes"] = scenes;
            gltf["nodes"] = nodes;

            JSONArray skins = new JSONArray();
            JSONClass sk = new JSONClass();
            sk["inverseBindMatrices"].AsInt = accIbm;
            sk["skeleton"].AsInt = 0;
            JSONArray skJoints = new JSONArray();
            for (int j = 0; j < jointCount; j++) skJoints.Add(new JSONData(j));
            sk["joints"] = skJoints;
            skins.Add(sk);
            gltf["skins"] = skins;

            JSONArray meshes = new JSONArray();
            JSONClass meshObj = new JSONClass();
            meshObj["name"] = meshName;
            meshObj["primitives"] = primitives;
            if (targetNamesJson.Count > 0)
            {
                JSONArray wArr = new JSONArray();
                for (int t = 0; t < targetNamesJson.Count; t++) wArr.Add(new JSONData(0f));
                meshObj["weights"] = wArr;
                JSONClass ex = new JSONClass();
                ex["targetNames"] = targetNamesJson;
                meshObj["extras"] = ex;
            }
            meshes.Add(meshObj);
            gltf["meshes"] = meshes;
            gltf["materials"] = gltfMaterials;
            gltf["accessors"] = accessors;
            gltf["bufferViews"] = bufferViews;

            JSONArray buffers = new JSONArray();
            JSONClass buf0 = new JSONClass();
            buf0["byteLength"].AsInt = bin.Count;
            buffers.Add(buf0);
            gltf["buffers"] = buffers;

            byte[] jsonBytesRaw = Encoding.UTF8.GetBytes(gltf.ToString(""));
            int jsonPad = (4 - (jsonBytesRaw.Length & 3)) & 3;
            int jsonChunkLen = jsonBytesRaw.Length + jsonPad;
            int binChunkLen = bin.Count;
            int totalLen = 12 + 8 + jsonChunkLen + 8 + binChunkLen;

            byte[] glb = new byte[totalLen];
            int outPos = 0;
            WriteUInt32(glb, ref outPos, 0x46546C67u); // "glTF"
            WriteUInt32(glb, ref outPos, 2u);
            WriteUInt32(glb, ref outPos, (uint)totalLen);

            WriteUInt32(glb, ref outPos, (uint)jsonChunkLen);
            WriteUInt32(glb, ref outPos, 0x4E4F534Au); // "JSON"
            Buffer.BlockCopy(jsonBytesRaw, 0, glb, outPos, jsonBytesRaw.Length);
            outPos += jsonBytesRaw.Length;
            for (int p = 0; p < jsonPad; p++) glb[outPos++] = 0x20; // space pad

            WriteUInt32(glb, ref outPos, (uint)binChunkLen);
            WriteUInt32(glb, ref outPos, 0x004E4942u); // "BIN\0"
            bin.CopyTo(glb, outPos);
            return glb;
        }

        // =====================================================================
        // Utility Helpers
        // =====================================================================

        private static bool HasNonZeroData(Vector3[] arr, int count)
        {
            int step = Mathf.Max(1, count / 64);
            for (int i = 0; i < count; i += step)
            {
                Vector3 v = arr[i];
                if (v.sqrMagnitude > 1e-8f && !float.IsNaN(v.x)) return true;
            }
            return false;
        }

        private static string SanitizeFileName(string name)
        {
            if (string.IsNullOrEmpty(name)) return "Unnamed";
            StringBuilder sb = new StringBuilder(name.Length);
            for (int i = 0; i < name.Length; i++)
            {
                char c = name[i];
                if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-')
                {
                    sb.Append(c);
                }
                else if (c == ' ' || c == '.' || c == ':')
                {
                    sb.Append('_');
                }
            }
            string result = sb.ToString().Trim('_');
            return string.IsNullOrEmpty(result) ? "Item" : result;
        }

        private static JSONArray Vec2ToJson(Vector2 v)
        {
            JSONArray a = new JSONArray();
            a.Add(new JSONData(v.x));
            a.Add(new JSONData(v.y));
            return a;
        }

        private static JSONArray Vec3ToJson(Vector3 v)
        {
            JSONArray a = new JSONArray();
            a.Add(new JSONData(v.x));
            a.Add(new JSONData(v.y));
            a.Add(new JSONData(v.z));
            return a;
        }

        private static JSONArray ColorToJson(Color c)
        {
            JSONArray a = new JSONArray();
            a.Add(new JSONData(c.r));
            a.Add(new JSONData(c.g));
            a.Add(new JSONData(c.b));
            a.Add(new JSONData(c.a));
            return a;
        }

        private static JSONArray MatrixToJson(Matrix4x4 m)
        {
            JSONArray a = new JSONArray();
            a.Add(new JSONData(m.m00)); a.Add(new JSONData(m.m01)); a.Add(new JSONData(m.m02)); a.Add(new JSONData(m.m03));
            a.Add(new JSONData(m.m10)); a.Add(new JSONData(m.m11)); a.Add(new JSONData(m.m12)); a.Add(new JSONData(m.m13));
            a.Add(new JSONData(m.m20)); a.Add(new JSONData(m.m21)); a.Add(new JSONData(m.m22)); a.Add(new JSONData(m.m23));
            a.Add(new JSONData(m.m30)); a.Add(new JSONData(m.m31)); a.Add(new JSONData(m.m32)); a.Add(new JSONData(m.m33));
            return a;
        }
    }
}
