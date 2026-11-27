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
    /// VaM2BlenderExporter v2.0 - Full Two-Way Bridge between Virt-A-Mate and Blender 5.1.
    ///
    /// Export (VaM -> Blender):
    ///   Exports Person skeleton (rest + current pose), quad body mesh + exact UV-to-Base round-trip map,
    ///   bone weights, active clothing (transferred weights & cloth-sim snapshot), mesh & GPUTools Sim Hair,
    ///   materials, and lossless PNG textures.
    ///
    /// Import Back (Blender -> VaM):
    ///   Imports sculpted face/body morphs (.vmi/.vmb), Texture-Painted / replaced skin, eye, and clothing
    ///   PNG textures, and modified material tint colors straight back into VaM with cloth/hair auto-refit
    ///   and 100% native Appearance/Scene save persistence.
    /// </summary>
    public class VaM2BlenderExporter : MVRScript
    {
        private const string EXPORT_ROOT = "Saves/PluginData/VaM2Blender";
        private const string RETURN_ROOT = "Saves/PluginData/VaM2Blender_Return";

        // Export UI Storables (VaM -> Blender)
        private JSONStorableString exportNameJSON;
        private JSONStorableBool exportBodyJSON;
        private JSONStorableBool exportClothingJSON;
        private JSONStorableBool exportHairJSON;
        private JSONStorableBool exportTexturesJSON;
        private JSONStorableBool exportHiddenMaterialsJSON;
        private JSONStorableBool exportClothSimSnapshotJSON;
        private JSONStorableBool centerAtOriginJSON;
        private JSONStorableFloat maxTextureSizeJSON;
        private JSONStorableString statusTextJSON;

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

                JSONStorableAction exportAction = new JSONStorableAction("ExportNow", OnExportButtonClicked);
                RegisterAction(exportAction);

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
                    "VaM2Blender v2.0 Ready (Two-Way Bridge).\n"
                    + "- Left column: Export Person -> Blender 5.1\n"
                    + "- Right column: Import Edited Morphs & Textures <- Blender 5.1"
                );

                // =============================================================
                // Left Column: Export to Blender (VaM -> Blender)
                // =============================================================
                UIDynamicTextField nameField = CreateTextField(exportNameJSON, false);
                if (nameField != null)
                {
                    nameField.height = 70f;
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
                CreateToggle(exportClothingJSON, false);
                CreateToggle(exportHairJSON, false);
                CreateToggle(exportTexturesJSON, false);
                CreateToggle(exportClothSimSnapshotJSON, false);
                CreateToggle(centerAtOriginJSON, false);
                CreateToggle(exportHiddenMaterialsJSON, false);
                CreateSlider(maxTextureSizeJSON, false);

                UIDynamicButton exportBtn = CreateButton("EXPORT PERSON TO BLENDER", false);
                if (exportBtn != null)
                {
                    exportBtn.height = 66f;
                    exportBtn.buttonColor = new Color(0.22f, 0.72f, 0.36f);
                    exportBtn.textColor = Color.white;
                    exportBtn.button.onClick.AddListener(OnExportButtonClicked);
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
            manifest["version"].AsInt = 2;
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
                    bool isLinear = isNormal || prop == "_GlossTex" || prop == "_SpecTex" || prop == "_AlphaTex" || prop == "_MetallicGlossMap" || prop == "_OcclusionMap";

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
            int appliedSkinTex = 0;
            int appliedMatTex = 0;
            int appliedColors = 0;

            // -----------------------------------------------------------------
            // 1. Import Sculpted Face / Body Morphs (.vmi + .vmb)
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

                    if (appliedMorphs > 0)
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
            if (syncClothesHairJSON.val && appliedMorphs > 0)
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
                + "- Sculpt Morphs: " + appliedMorphs + "\n"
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
