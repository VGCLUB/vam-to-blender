"""Compile-checks vam_plugin/VaM2BlenderExporter.cs using Windows .NET 4.x csc.exe
against VaM / Unity API stubs and enforces VaM sandbox & cleanliness rules."""

import os
import re
import subprocess
import sys
import tempfile

CS_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "vam_plugin", "VaM2BlenderExporter.cs")
)
CSC_PATH = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"

VAM_STUBS = r"""
using System;
using System.Collections;
using System.Collections.Generic;

namespace UnityEngine {
    public class Object { public string name; public int GetInstanceID() { return 0; } public static void Destroy(Object o) {} public static void DestroyImmediate(Object o) {} }
    public class Component : Object { public GameObject gameObject; public Transform transform; public T GetComponent<T>() { return default(T); } public T[] GetComponentsInChildren<T>(bool b) { return new T[0]; } }
    public class Behaviour : Component { public bool enabled; }
    public class MonoBehaviour : Behaviour { public Coroutine StartCoroutine(IEnumerator e) { return null; } }
    public class Coroutine {}
    public class GameObject : Object { public bool activeInHierarchy; public Transform transform; public T GetComponent<T>() { return default(T); } public T[] GetComponentsInChildren<T>(bool b) { return new T[0]; } }
    public class Transform : Component { public Transform parent; public Matrix4x4 localToWorldMatrix; public Matrix4x4 worldToLocalMatrix; public Vector3 position; public Quaternion rotation; public Vector3 lossyScale; }
    public struct Vector2 { public float x, y; public Vector2(float x, float y) { this.x = x; this.y = y; } public static Vector2 zero = new Vector2(0,0); }
    public struct Vector3 {
        public float x, y, z;
        public Vector3(float x, float y, float z) { this.x = x; this.y = y; this.z = z; }
        public static Vector3 zero = new Vector3(0,0,0);
        public static Vector3 up = new Vector3(0,1,0);
        public static Vector3 down = new Vector3(0,-1,0);
        public static Vector3 right = new Vector3(1,0,0);
        public static Vector3 forward = new Vector3(0,0,1);
        public float sqrMagnitude { get { return x*x+y*y+z*z; } }
        public float magnitude { get { return (float)Math.Sqrt(sqrMagnitude); } }
        public Vector3 normalized { get { return this; } }
        public void Normalize() {}
        public static Vector3 operator +(Vector3 a, Vector3 b) { return new Vector3(a.x+b.x, a.y+b.y, a.z+b.z); }
        public static Vector3 operator -(Vector3 a, Vector3 b) { return new Vector3(a.x-b.x, a.y-b.y, a.z-b.z); }
        public static Vector3 operator -(Vector3 a) { return new Vector3(-a.x, -a.y, -a.z); }
        public static Vector3 operator *(Vector3 a, float s) { return new Vector3(a.x*s, a.y*s, a.z*s); }
        public static Vector3 operator /(Vector3 a, float s) { return new Vector3(a.x/s, a.y/s, a.z/s); }
        public static bool operator ==(Vector3 a, Vector3 b) { return a.x==b.x && a.y==b.y && a.z==b.z; }
        public static bool operator !=(Vector3 a, Vector3 b) { return !(a == b); }
        public override bool Equals(object o) { return false; }
        public override int GetHashCode() { return 0; }
        public static float Dot(Vector3 a, Vector3 b) { return a.x*b.x+a.y*b.y+a.z*b.z; }
        public static Vector3 Cross(Vector3 a, Vector3 b) { return zero; }
        public static float Distance(Vector3 a, Vector3 b) { return (a-b).magnitude; }
    }
    public struct Vector4 { public float x, y, z, w; public static implicit operator Vector3(Vector4 v) { return new Vector3(v.x, v.y, v.z); } }
    public struct Quaternion {
        public float x, y, z, w;
        public static Quaternion identity = new Quaternion();
        public static Quaternion AngleAxis(float a, Vector3 ax) { return identity; }
        public static Quaternion LookRotation(Vector3 f, Vector3 u) { return identity; }
        public static Vector3 operator *(Quaternion q, Vector3 v) { return v; }
    }
    public struct Matrix4x4 {
        public float m00,m01,m02,m03,m10,m11,m12,m13,m20,m21,m22,m23,m30,m31,m32,m33;
        public static Matrix4x4 identity = new Matrix4x4();
        public Matrix4x4 inverse { get { return this; } }
        public Vector4 GetColumn(int i) { return new Vector4(); }
        public Vector3 MultiplyPoint3x4(Vector3 p) { return p; }
        public Vector3 MultiplyVector(Vector3 v) { return v; }
        public static Matrix4x4 operator *(Matrix4x4 a, Matrix4x4 b) { return a; }
    }
    public struct Color {
        public float r, g, b, a;
        public Color(float r, float g, float b, float a) { this.r=r; this.g=g; this.b=b; this.a=a; }
        public Color(float r, float g, float b) : this(r,g,b,1f) {}
        public static Color white = new Color(1,1,1,1);
        public static implicit operator Color32(Color c) { return new Color32(); }
    }
    public struct Color32 { public byte r, g, b, a; public Color32(byte r, byte g, byte b, byte a) { this.r=r; this.g=g; this.b=b; this.a=a; } }
    public static class Mathf {
        public static float Abs(float f) { return Math.Abs(f); }
        public static float Clamp(float v, float a, float b) { return v < a ? a : (v > b ? b : v); }
        public static float Clamp01(float v) { return Clamp(v, 0f, 1f); }
        public static float Sqrt(float v) { return (float)Math.Sqrt(v); }
        public static int Max(int a, int b) { return Math.Max(a, b); }
        public static float Max(float a, float b) { return Math.Max(a, b); }
        public static int Min(int a, int b) { return Math.Min(a, b); }
        public static float Min(float a, float b) { return Math.Min(a, b); }
        public static int RoundToInt(float f) { return (int)Math.Round(f); }
    }
    public class Shader : Object {}
    public class Texture : Object { public int width; public int height; }
    public enum TextureFormat { RGBA32, ARGB32, RGB24, DXT5 }
    public enum RenderTextureFormat { Default, ARGB32 }
    public enum RenderTextureReadWrite { Linear, sRGB }
    public class RenderTexture : Texture {
        public static RenderTexture active;
        public static RenderTexture GetTemporary(int w, int h, int d, RenderTextureFormat f, RenderTextureReadWrite rw) { return new RenderTexture(); }
        public static void ReleaseTemporary(RenderTexture rt) {}
    }
    public class Texture2D : Texture {
        public TextureFormat format;
        public Texture2D(int w, int h, TextureFormat f, bool m) {}
        public Texture2D(int w, int h, TextureFormat f, bool m, bool lin) {}
        public void ReadPixels(Rect r, int x, int y) {}
        public void Apply() {}
        public Color32[] GetPixels32() { return new Color32[0]; }
        public void SetPixels32(Color32[] c) {}
        public byte[] EncodeToPNG() { return new byte[0]; }
    }
    public struct Rect { public Rect(float x, float y, float w, float h) {} }
    public static class Graphics { public static void Blit(Texture s, RenderTexture d) {} }
    public class Material : Object {
        public Shader shader; public int renderQueue;
        public bool HasProperty(string p) { return false; }
        public Color GetColor(string p) { return Color.white; }
        public float GetFloat(string p) { return 0f; }
        public Texture GetTexture(string p) { return null; }
        public Vector2 GetTextureScale(string p) { return Vector2.zero; }
        public Vector2 GetTextureOffset(string p) { return Vector2.zero; }
    }
    public class Mesh : Object {
        public Vector3[] vertices; public Vector3[] normals; public Vector2[] uv;
        public int subMeshCount, vertexCount;
        public int[] GetTriangles(int sm) { return new int[0]; }
    }
    public class MeshFilter : Component { public Mesh sharedMesh; public Mesh mesh; }
    public class Renderer : Component { public Material[] sharedMaterials; public Material[] materials; public bool enabled; }
    public class MeshRenderer : Renderer {}
    public class SkinnedMeshRenderer : Renderer { public Mesh sharedMesh; public void BakeMesh(Mesh m) {} }
    public class ComputeBuffer { public int count; public void GetData(Array a) {} }
    public class AnimationCurve { public int length; public float Evaluate(float t) { return 1f; } }
    namespace UI {
        public class ButtonEvent { public void AddListener(Action a) {} }
        public class Button { public ButtonEvent onClick = new ButtonEvent(); }
    }
}

namespace SimpleJSON {
    public class JSONNode : IEnumerable<KeyValuePair<string, JSONNode>> {
        public virtual JSONNode this[string k] { get { return new JSONNode(); } set {} }
        public virtual JSONNode this[int i] { get { return new JSONNode(); } set {} }
        public virtual string Value { get { return ""; } set {} }
        public virtual int Count { get { return 0; } }
        public virtual int AsInt { get { return 0; } set {} }
        public virtual float AsFloat { get { return 0f; } set {} }
        public virtual bool AsBool { get { return false; } set {} }
        public virtual JSONArray AsArray { get { return new JSONArray(); } }
        public virtual JSONClass AsObject { get { return new JSONClass(); } }
        public virtual void Add(JSONNode n) {}
        public virtual void Add(string s) {}
        public virtual string ToString(string indent) { return ""; }
        public static JSONNode Parse(string s) { return new JSONNode(); }
        public static implicit operator JSONNode(string s) { return new JSONNode(); }
        public IEnumerator<KeyValuePair<string, JSONNode>> GetEnumerator() { yield break; }
        IEnumerator IEnumerable.GetEnumerator() { yield break; }
    }
    public class JSONData : JSONNode {
        public JSONData(float v) {} public JSONData(int v) {} public JSONData(bool v) {} public JSONData(string v) {} public JSONData(uint v) {}
    }
    public class JSONClass : JSONNode {}
    public class JSONArray : JSONNode {}
    public static class JSON { public static JSONNode Parse(string s) { return new JSONNode(); } }
}

namespace MVR.FileManagementSecure {
    public static class FileManagerSecure {
        public static void CreateDirectory(string p) {}
        public static void WriteAllText(string p, string t) {}
        public static void WriteAllBytes(string p, byte[] b) {}
        public static string ReadAllText(string p) { return ""; }
        public static byte[] ReadAllBytes(string p) { return new byte[0]; }
        public static bool FileExists(string p, bool b = false) { return false; }
        public static bool DirectoryExists(string p, bool b = false) { return false; }
        public static string[] GetDirectories(string p, string s = "") { return new string[0]; }
        public static string[] GetDirectoriesAtPath(string p) { return new string[0]; }
        public static string GetFullPath(string p) { return p; }
    }
}

namespace GPUTools.Physics.Scripts.Types.Dynamic {
    public struct GPParticle { public UnityEngine.Vector3 Position; }
}
namespace GPUTools.Hair.Scripts.Runtime.Render { public class HairRender : UnityEngine.Component {} }
namespace GPUTools.Hair.Scripts {
    public class GPBuffer<T> { public int Count; public UnityEngine.ComputeBuffer ComputeBuffer; public T[] Data; }
    public class HairProvider { public List<UnityEngine.Vector3> GetVertices() { return null; } public UnityEngine.Matrix4x4 GetToWorldMatrix() { return UnityEngine.Matrix4x4.identity; } public int[] GetIndices() { return null; } }
    public class StandsSettings { public int Segments; public HairProvider Provider; public UnityEngine.Transform HeadCenterTransform; }
    public class RuntimeData { public GPBuffer<GPUTools.Physics.Scripts.Types.Dynamic.GPParticle> Particles; }
    public class RangeF { public float Min, Max; }
    public class LODSettings { public bool UseFixedSettings; public float FixedWidth; public int FixedDensity; public RangeF Width = new RangeF(); public RangeF Density = new RangeF(); }
    public class RootTipColorProvider { public UnityEngine.Color RootColor, TipColor; public float ColorRolloff; }
    public class HairRenderSettings {
        public RootTipColorProvider RootTipColorProvider;
        public UnityEngine.Color SpecularColor; public float Diffuse, PrimarySpecular, SecondarySpecular, FresnelPower, FresnelAttenuation, SpecularShift, Volume, WavinessScale, WavinessFrequency, MaxSpread, InterpolationRoot, InterpolationMid, InterpolationTip;
        public object ColorProviderType = "RootTip";
        public UnityEngine.AnimationCurve WidthCurve;
    }
    public class HairSettings : UnityEngine.Component {
        public StandsSettings StandsSettings; public RuntimeData RuntimeData; public LODSettings LODSettings; public HairRenderSettings RenderSettings;
    }
}
namespace GPUTools.Cloth.Scripts.Types {
    public struct ClothVertex { public UnityEngine.Vector3 Position; }
}
namespace GPUTools.Cloth.Scripts {
    public class ClothRuntimeData {
        public GPUTools.Hair.Scripts.GPBuffer<GPUTools.Physics.Scripts.Types.Dynamic.GPParticle> Particles;
        public GPUTools.Hair.Scripts.GPBuffer<GPUTools.Cloth.Scripts.Types.ClothVertex> ClothVertices;
    }
    public class ClothMeshProvider { public UnityEngine.Component PreCalcProvider; }
    public class ClothSettings : UnityEngine.Component { public ClothRuntimeData RuntimeData; public ClothRuntimeData Runtime; public ClothMeshProvider MeshProvider; }
}

public class JSONStorableString { public string val; public JSONStorableString(string n, string v) { val = v; } }
public class JSONStorableBool { public bool val; public JSONStorableBool(string n, bool v) { val = v; } }
public class JSONStorableFloat { public float val; public JSONStorableFloat(string n, float v, float a, float b, bool c, bool d) { val = v; } }
public class JSONStorableStringChooser { public string val; public List<string> choices; public JSONStorableStringChooser(string n, List<string> c, string v, string d) { choices = c; val = v; } }
public class JSONStorableAction { public JSONStorableAction(string n, Action a) {} }
public class JSONStorableUrl { public string val; }
public class JSONStorableColor { public void SetColor(UnityEngine.Color c) {} }
public class JSONStorable {
    public string storeId;
    public JSONStorableUrl GetUrlJSONParam(string n) { return null; }
    public JSONStorableColor GetColorJSONParam(string n) { return null; }
    public List<string> GetUrlParamNames() { return new List<string>(); }
    public List<string> GetColorParamNames() { return new List<string>(); }
}
public class UIDynamicTextField { public float height; }
public class UIDynamicButton { public float height; public UnityEngine.Color buttonColor, textColor; public UnityEngine.UI.Button button = new UnityEngine.UI.Button(); }
public class UIDynamicPopup { public float popupPanelHeight; }
public class Atom {
    public string uid, type;
    public JSONStorable GetStorableByID(string id) { return null; }
    public List<string> GetStorableIDs() { return new List<string>(); }
}
public static class SuperController {
    public static void LogError(string s) {}
    public static void LogMessage(string s) {}
}
public class MVRScript : UnityEngine.MonoBehaviour {
    public virtual void Init() {}
    public Atom GetContainingAtom() { return null; }
    public void RegisterString(JSONStorableString j) {}
    public void RegisterBool(JSONStorableBool j) {}
    public void RegisterFloat(JSONStorableFloat j) {}
    public void RegisterStringChooser(JSONStorableStringChooser j) {}
    public void RegisterAction(JSONStorableAction j) {}
    public UIDynamicTextField CreateTextField(JSONStorableString j, bool r) { return new UIDynamicTextField(); }
    public UIDynamicButton CreateButton(string l, bool r) { return new UIDynamicButton(); }
    public void CreateToggle(JSONStorableBool j, bool r) {}
    public void CreateSlider(JSONStorableFloat j, bool r) {}
    public UIDynamicPopup CreateScrollablePopup(JSONStorableStringChooser j, bool r) { return new UIDynamicPopup(); }
}
public class DAZBone : UnityEngine.Component { public string id; public DAZBone parentBone; public UnityEngine.Matrix4x4 morphedLocalToWorldMatrix; }
public class DAZBones : UnityEngine.Component { public DAZBone[] dazBones; }
public class MeshPoly { public int[] vertices; public int materialNum; }
public class DAZVertexMap { public int fromvert, tovert; }
public class DAZMesh : UnityEngine.Component {
    public int numUVVertices, numBaseVertices;
    public UnityEngine.Vector3[] morphedUVVertices, rawMorphedUVVertices, UVVertices, baseVertices, morphedUVNormals, UVNormals;
    public UnityEngine.Vector2[] UV, OrigUV;
    public UnityEngine.Material[] materials; public bool[] materialsEnabled; public string[] materialNames;
    public MeshPoly[] UVPolyList;
    public UnityEngine.Mesh uvMappedMesh;
    public Dictionary<int, int> uvVertToBaseVert;
    public DAZVertexMap[] baseVerticesToUVVertices;
    public DAZBone drawFromBone;
    public bool renderSuspend, drawUVMappedMesh, drawMorphedUVMappedMesh, drawVisibleMorphedUVMappedMesh;
    public void RecalculateMorphedMeshNormals(bool b) {}
    public void RecalculateMorphedMeshTangents(bool b) {}
}
public class DAZSkinV2 : UnityEngine.Component {
    public string skinId;
    public DAZMesh dazMesh;
    public UnityEngine.Material[] GPUmaterials; public bool[] materialsEnabled; public string[] materialNames;
    public UnityEngine.ComputeBuffer smoothedVertsBuffer, delayedVertsBuffer, rawVertsBuffer;
    public GPUTools.Hair.Scripts.GPBuffer<UnityEngine.Vector3> PreCalculatedVerticesBuffer;
    public UnityEngine.Vector3[] rawSkinnedVerts, postSkinVerts, drawVerts;
    public bool hasGeneralWeights, useGeneralWeights;
    public DAZSkinV2Node[] nodes;
    public int[] vertexToBoneMap;
    public DAZSkinV2VertexWeights[] vertexWeights;
    public DAZBone[] strongestDAZBone;
}
public class DAZSkinV2GeneralVertexWeights { public int vertex; public float weight; }
public class DAZSkinV2VertexWeights { public int vertex; public float weight, xweight, yweight, zweight, xleftbulge, xrightbulge; }
public class DAZSkinV2Node {
    public string id, name;
    public int[] fullyWeightedVertices;
    public DAZSkinV2GeneralVertexWeights[] generalWeights;
    public DAZSkinV2VertexWeights[] weights;
}
public class DAZSkinWrapStore {
    public struct SkinWrapVert {
        public int closestTriangle;
        public int surfaceVertex1, surfaceVertex2, surfaceVertex3;
        public int Vertex1, Vertex2, Vertex3;
        public float surfaceWeight1, surfaceWeight2, surfaceWeight3;
    }
    public SkinWrapVert[] wrapVertices;
}
public class DAZSkinWrap : UnityEngine.Component {
    public DAZMesh dazMesh;
    public DAZSkinWrapStore wrapStore;
    public UnityEngine.Material[] GPUmaterials; public bool[] materialsEnabled; public string[] materialNames;
    public UnityEngine.Vector3[] drawVerts, startVerts;
    public bool draw, renderSuspend;
    public UnityEngine.Mesh GetStartMesh() { return null; }
    public GPUTools.Hair.Scripts.GPBuffer<UnityEngine.Vector3> PreCalculatedVerticesBuffer;
    public GPUTools.Cloth.Scripts.ClothSettings simCloth;
}
public class ClothSimControl : UnityEngine.Component {
    public JSONStorableBool simEnabledJSON;
    public GPUTools.Cloth.Scripts.ClothSettings clothSettings;
}
public class DAZDynamicItem : UnityEngine.Component { public string displayName, uid, tags; public bool active; public DAZBone drawRigidOnBone; }
public class DAZClothingItem : DAZDynamicItem {}
public class DAZHairGroup : DAZDynamicItem {}
public class DAZCharacter { public string displayName; public DAZSkinV2 skin; public DAZBones rootBonesForSkinning; }
public class DAZMorphVertex { public int vertex; public UnityEngine.Vector3 delta; }
public class DAZMorphFormula {}
public class DAZMorph {
    public string uid, morphName, displayName, region, group, metaLoadPath, deltasLoadPath;
    public float min, max, morphValue, morphValueAdjustLimits;
    public bool isPoseControl, isRuntime, isTransient, visible, deltasLoaded;
    public int numDeltas;
    public DAZMorphVertex[] deltas;
    public DAZMorphFormula[] formulas;
    public void LoadDeltas() {}
    public void LoadMetaFromJSON(SimpleJSON.JSONNode n) {}
}
public class DAZMorphBank {
    public List<DAZMorph> morphs;
    public DAZMorph GetMorphByUid(string u) { return null; }
    public DAZMorph GetMorph(string n) { return null; }
    public void AddMorphUsingSubBanks(DAZMorph m) {}
    public void RebuildAllLookups() {}
    public void ApplyMorphsImmediate() {}
}
public class GenerateDAZMorphsControlUI { public void ResyncMorphs() {} public void ForceCategoryRefresh() {} }
public enum DAZCharacterGender { Female, Male }
public class DAZCharacterSelector : JSONStorable {
    public DAZCharacter selectedCharacter;
    public DAZCharacterGender gender;
    public DAZBones rootBones;
    public DAZBone hipBone, headBone, pelvisBone;
    public DAZClothingItem[] clothingItems;
    public DAZHairGroup[] hairItems;
    public DAZMorphBank morphBank1;
    public GenerateDAZMorphsControlUI morphsControlUI, morphsControlUIAlt;
    public void SyncClothingAdjustments() {}
    public void SyncHairAdjustments() {}
}
"""


def main():
    with open(CS_PATH, "r", encoding="utf-8") as f:
        src = f.read()

    # 1. Sandbox & privacy checks
    forbidden = [
        (r"System\.Diagnostics\.Process", "Process.Start forbidden in VaM sandbox"),
        (r"System\.IO\.File\.Write", "Direct System.IO.File write forbidden in VaM sandbox"),
        (r"BUCUO|gemini项目", "Personal PC path leaked into VaM plugin"),
    ]
    for pat, msg in forbidden:
        if re.search(pat, src):
            print(f"FAIL: {msg}")
            sys.exit(1)

    if not os.path.isfile(CSC_PATH):
        print(f"WARN: csc.exe not found at {CSC_PATH}")
        sys.exit(1)

    with tempfile.TemporaryDirectory() as td:
        stub_cs = os.path.join(td, "VamStubs.cs")
        out_dll = os.path.join(td, "VaM2BlenderExporterTest.dll")
        with open(stub_cs, "w", encoding="utf-8") as f:
            f.write(VAM_STUBS)

        cmd = [
            CSC_PATH,
            "/nologo",
            "/target:library",
            f"/out:{out_dll}",
            "/warn:1",
            CS_PATH,
            stub_cs,
        ]
        res = subprocess.run(cmd, capture_output=True, encoding="mbcs", errors="replace")
        print(res.stdout)
        if res.stderr:
            print(res.stderr)
        if res.returncode != 0:
            print(f"FAIL: csc.exe exited with code {res.returncode}")
            sys.exit(res.returncode)
        print("PASS: VaM2BlenderExporter.cs compiled cleanly with 0 errors and passed sandbox checks!")


if __name__ == "__main__":
    main()
