"""
VaM2Blender & UE v3.0 — Pure Python / NumPy Core Math & Binary Codecs
=====================================================================
Zero bpy dependency so all mathematical invariants can be unit-tested cleanly
and imported both inside Blender 4.2-5.1 and standalone test harnesses.
"""

import math
import os
import struct
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

# =============================================================================
# Canonical Apple ARKit 52 Facial Blendshape Names
# =============================================================================

ARKIT_52_NAMES: Tuple[str, ...] = (
    # Eyes (14)
    "eyeBlinkLeft", "eyeBlinkRight",
    "eyeLookDownLeft", "eyeLookDownRight",
    "eyeLookInLeft", "eyeLookInRight",
    "eyeLookOutLeft", "eyeLookOutRight",
    "eyeLookUpLeft", "eyeLookUpRight",
    "eyeSquintLeft", "eyeSquintRight",
    "eyeWideLeft", "eyeWideRight",
    # Jaw (4)
    "jawForward", "jawLeft", "jawRight", "jawOpen",
    # Mouth (23)
    "mouthClose",
    "mouthFunnel", "mouthPucker",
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
    # Brows (5)
    "browDownLeft", "browDownRight",
    "browInnerUp",
    "browOuterUpLeft", "browOuterUpRight",
    # Cheeks (3)
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight",
    # Nose (2)
    "noseSneerLeft", "noseSneerRight",
    # Tongue (1)
    "tongueOut",
)

# Each rule maps an ARKit target -> list of candidate sources in priority order.
# Candidate format: (vaM_morph_name_lower_candidates, weight_scale, side_split)
# side_split: None (full), "L" (left smoothstep mask), "R" (right smoothstep mask)
GENESIS2_TO_ARKIT_RULES: Dict[str, List[Tuple[Tuple[str, ...], float, Optional[str]]]] = {
    "eyeBlinkLeft": [
        (("eyes closed left", "eye closed left", "eyeblinkleft", "blink left", "l eye closed"), 1.0, None),
        (("eyes closed", "eye closed", "blink"), 1.0, "L"),
    ],
    "eyeBlinkRight": [
        (("eyes closed right", "eye closed right", "eyeblinkright", "blink right", "r eye closed"), 1.0, None),
        (("eyes closed", "eye closed", "blink"), 1.0, "R"),
    ],
    "eyeSquintLeft": [
        (("eyes squint left", "eye squint left", "eyesquintleft", "squint left"), 1.0, None),
        (("eyes squint", "eye squint", "squint"), 1.0, "L"),
    ],
    "eyeSquintRight": [
        (("eyes squint right", "eye squint right", "eyesquintright", "squint right"), 1.0, None),
        (("eyes squint", "eye squint", "squint"), 1.0, "R"),
    ],
    "eyeWideLeft": [
        (("eyes wide left", "eye wide left", "eyewideleft"), 1.0, None),
        (("eyes wide", "eye wide", "eyes open wide", "eyelids upper up"), 1.0, "L"),
    ],
    "eyeWideRight": [
        (("eyes wide right", "eye wide right", "eyewideright"), 1.0, None),
        (("eyes wide", "eye wide", "eyes open wide", "eyelids upper up"), 1.0, "R"),
    ],
    "jawForward": [
        (("jaw forward", "jaw out", "jawforward"), 1.0, None),
    ],
    "jawLeft": [
        (("jaw left", "jaw side left", "jawleft"), 1.0, None),
        (("jaw side-side", "jaw side"), 1.0, None),
    ],
    "jawRight": [
        (("jaw right", "jaw side right", "jawright"), 1.0, None),
        (("jaw side-side", "jaw side"), -1.0, None),
    ],
    "jawOpen": [
        (("mouth open", "jaw open", "jawopen", "mouth open wide"), 1.0, None),
    ],
    "mouthClose": [
        (("mouth close", "mouth closed", "lips closed", "mouthclose"), 1.0, None),
    ],
    "mouthFunnel": [
        (("mouth funnel", "mouth o", "lips o", "viseme o", "mouthfunnel", "mouth narrow"), 1.0, None),
    ],
    "mouthPucker": [
        (("lips pucker", "mouth pucker", "kiss", "lips kiss", "mouthpucker", "viseme uw"), 1.0, None),
    ],
    "mouthLeft": [
        (("mouth left", "mouth side left", "mouthleft"), 1.0, None),
        (("mouth side-side", "mouth side"), 1.0, None),
    ],
    "mouthRight": [
        (("mouth right", "mouth side right", "mouthright"), 1.0, None),
        (("mouth side-side", "mouth side"), -1.0, None),
    ],
    "mouthSmileLeft": [
        (("mouth smile left", "smile left", "mouthsmileleft"), 1.0, None),
        (("mouth smile", "mouth smile open", "mouth smile simple", "smile"), 1.0, "L"),
    ],
    "mouthSmileRight": [
        (("mouth smile right", "smile right", "mouthsmileright"), 1.0, None),
        (("mouth smile", "mouth smile open", "mouth smile simple", "smile"), 1.0, "R"),
    ],
    "mouthFrownLeft": [
        (("mouth frown left", "frown left", "mouthfrownleft"), 1.0, None),
        (("mouth frown", "frown"), 1.0, "L"),
    ],
    "mouthFrownRight": [
        (("mouth frown right", "frown right", "mouthfrownright"), 1.0, None),
        (("mouth frown", "frown"), 1.0, "R"),
    ],
    "mouthDimpleLeft": [
        (("mouth dimple left", "mouthdimpleleft", "cheek dimple left"), 1.0, None),
        (("mouth dimple", "mouth corner back", "mouth narrow"), 0.65, "L"),
    ],
    "mouthDimpleRight": [
        (("mouth dimple right", "mouthdimpleright", "cheek dimple right"), 1.0, None),
        (("mouth dimple", "mouth corner back", "mouth narrow"), 0.65, "R"),
    ],
    "mouthStretchLeft": [
        (("mouth stretch left", "mouthstretchleft"), 1.0, None),
        (("mouth stretch", "mouth wide", "viseme ee", "mouth grin"), 0.85, "L"),
    ],
    "mouthStretchRight": [
        (("mouth stretch right", "mouthstretchright"), 1.0, None),
        (("mouth stretch", "mouth wide", "viseme ee", "mouth grin"), 0.85, "R"),
    ],
    "mouthRollLower": [
        (("mouth roll lower", "lip lower in", "mouthrolllower", "lips lower roll"), 1.0, None),
    ],
    "mouthRollUpper": [
        (("mouth roll upper", "lip upper in", "mouthrollupper", "lips upper roll"), 1.0, None),
    ],
    "mouthShrugLower": [
        (("mouth shrug lower", "lip lower up", "mouthshruglower", "chin up"), 1.0, None),
    ],
    "mouthShrugUpper": [
        (("mouth shrug upper", "lip upper up", "mouthshrugupper"), 1.0, None),
    ],
    "mouthPressLeft": [
        (("mouth press left", "mouthpressleft"), 1.0, None),
        (("mouth press", "lips press", "mouth purse"), 0.85, "L"),
    ],
    "mouthPressRight": [
        (("mouth press right", "mouthpressright"), 1.0, None),
        (("mouth press", "lips press", "mouth purse"), 0.85, "R"),
    ],
    "mouthLowerDownLeft": [
        (("lip lower down left", "mouth lower down left", "mouthlowerdownleft"), 1.0, None),
        (("lip lower down", "mouth lower down", "lips lower down"), 1.0, "L"),
    ],
    "mouthLowerDownRight": [
        (("lip lower down right", "mouth lower down right", "mouthlowerdownright"), 1.0, None),
        (("lip lower down", "mouth lower down", "lips lower down"), 1.0, "R"),
    ],
    "mouthUpperUpLeft": [
        (("lip upper up left", "mouth upper up left", "mouthupperupleft"), 1.0, None),
        (("lip upper up", "mouth upper up", "lips upper up", "mouth snarl"), 1.0, "L"),
    ],
    "mouthUpperUpRight": [
        (("lip upper up right", "mouth upper up right", "mouthupperupright"), 1.0, None),
        (("lip upper up", "mouth upper up", "lips upper up", "mouth snarl"), 1.0, "R"),
    ],
    "browDownLeft": [
        (("brow down left", "browdownleft", "brow inner down left"), 1.0, None),
        (("brow down", "brow furrow", "brows down"), 1.0, "L"),
    ],
    "browDownRight": [
        (("brow down right", "browdownright", "brow inner down right"), 1.0, None),
        (("brow down", "brow furrow", "brows down"), 1.0, "R"),
    ],
    "browInnerUp": [
        (("brow inner up", "browinnerup", "brows inner up", "brow up", "brows up"), 1.0, None),
    ],
    "browOuterUpLeft": [
        (("brow outer up left", "browouterupleft", "brow up left"), 1.0, None),
        (("brow outer up", "brow up", "brows up"), 1.0, "L"),
    ],
    "browOuterUpRight": [
        (("brow outer up right", "browouterupright", "brow up right"), 1.0, None),
        (("brow outer up", "brow up", "brows up"), 1.0, "R"),
    ],
    "cheekPuff": [
        (("cheeks balloon", "cheek puff", "cheekpuff", "cheeks puff", "cheeks inflate"), 1.0, None),
    ],
    "cheekSquintLeft": [
        (("cheek squint left", "cheeksquintleft", "cheek flex left"), 1.0, None),
        (("cheek squint", "cheeks flex", "cheek up"), 1.0, "L"),
    ],
    "cheekSquintRight": [
        (("cheek squint right", "cheeksquintright", "cheek flex right"), 1.0, None),
        (("cheek squint", "cheeks flex", "cheek up"), 1.0, "R"),
    ],
    "noseSneerLeft": [
        (("nose sneer left", "nosesneerleft", "nose wrinkle left"), 1.0, None),
        (("nose wrinkle", "nose sneer", "snarl"), 1.0, "L"),
    ],
    "noseSneerRight": [
        (("nose sneer right", "nosesneerright", "nose wrinkle right"), 1.0, None),
        (("nose wrinkle", "nose sneer", "snarl"), 1.0, "R"),
    ],
    "tongueOut": [
        (("tongue out", "tongueout", "tongue extend", "tongue in-out"), 1.0, None),
    ],
}

# Chinese keyword aliases for Blender Morph search UX
CHINESE_MORPH_SEARCH_ALIASES: Dict[str, Tuple[str, ...]] = {
    "脸": ("face", "head", "cheek", "jaw", "chin"),
    "鼻": ("nose", "nostril", "nasal"),
    "眼": ("eye", "eyelid", "lash", "iris", "blink", "squint"),
    "眉": ("brow", "eyebrow"),
    "嘴": ("mouth", "lip", "smile", "frown", "jaw", "kiss", "pucker"),
    "唇": ("lip", "mouth"),
    "下巴": ("chin", "jaw"),
    "脸颊": ("cheek",),
    "耳": ("ear",),
    "舌": ("tongue",),
    "胸": ("breast", "chest", "nipple", "cleavage", "bust"),
    "腰": ("waist", "abdomen", "stomach", "belly", "navel"),
    "臀": ("glute", "hip", "butt", "pelvis"),
    "腿": ("thigh", "leg", "calf", "calves", "knee", "shin"),
    "肩": ("shoulder", "collar"),
    "臂": ("arm", "bicep", "forearm", "elbow"),
    "手": ("hand", "finger", "wrist"),
    "脚": ("foot", "feet", "toe", "ankle"),
    "脖": ("neck", "throat"),
    "笑": ("smile", "happy", "grin"),
    "闭眼": ("blink", "closed"),
    "张嘴": ("open", "jaw"),
}


# =============================================================================
# 1. Sparse Morph Binary Format: V2BK (meshes/body_morphs.v2bmk)
# =============================================================================

def write_v2bk(
    filepath: str,
    num_base_verts: int,
    morph_deltas: Sequence[Sequence[Tuple[int, float, float, float]]],
) -> None:
    """Write sparse base-vertex morph binary (V2BK v1, little-endian)."""
    os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
    chunks: List[bytes] = [
        b"V2BK",
        struct.pack("<3I", 1, int(num_base_verts), len(morph_deltas)),
    ]
    for deltas in morph_deltas:
        n = len(deltas)
        buf = bytearray(4 + n * 16)
        struct.pack_into("<I", buf, 0, n)
        off = 4
        for vi, dx, dy, dz in deltas:
            struct.pack_into("<ifff", buf, off, int(vi), float(dx), float(dy), float(dz))
            off += 16
        chunks.append(bytes(buf))
    with open(filepath, "wb") as f:
        for ch in chunks:
            f.write(ch)


def read_v2bk(filepath: str) -> Dict[str, object]:
    """Read V2BK sparse morph binary -> dict with per-morph Nx4 float64 arrays [vert_idx, dx, dy, dz]."""
    with open(filepath, "rb") as f:
        data = f.read()
    if len(data) < 16 or data[0:4] != b"V2BK":
        raise ValueError(f"Invalid V2BK morph file: {filepath}")
    version, num_base_verts, morph_count = struct.unpack_from("<3I", data, 4)
    if version != 1:
        raise ValueError(f"Unsupported V2BK version {version} in {filepath}")

    off = 16
    morphs: List[np.ndarray] = []
    rec_dtype = np.dtype([("vi", "<i4"), ("dx", "<f4"), ("dy", "<f4"), ("dz", "<f4")])
    for _ in range(morph_count):
        if off + 4 > len(data):
            raise ValueError(f"Truncated V2BK morph header in {filepath}")
        n = struct.unpack_from("<I", data, off)[0]
        off += 4
        byte_len = n * 16
        if off + byte_len > len(data):
            raise ValueError(f"Truncated V2BK morph payload in {filepath}")
        if n == 0:
            morphs.append(np.zeros((0, 4), dtype=np.float64))
        else:
            recs = np.frombuffer(data[off:off + byte_len], dtype=rec_dtype)
            arr = np.empty((n, 4), dtype=np.float64)
            arr[:, 0] = recs["vi"]
            arr[:, 1] = recs["dx"]
            arr[:, 2] = recs["dy"]
            arr[:, 3] = recs["dz"]
            morphs.append(arr)
        off += byte_len

    return {
        "version": int(version),
        "num_base_verts": int(num_base_verts),
        "morph_count": int(morph_count),
        "morphs": morphs,
    }


def base_deltas_to_uv_deltas_blender(
    sparse_base_deltas: np.ndarray,
    uv_to_base: np.ndarray,
    num_base_verts: int,
) -> np.ndarray:
    """Expand sparse Unity base-vertex deltas (Nx4: [vi, dx_u, dy_u, dz_u]) into
    UV-vertex deltas (num_uv x 3 float32) in Blender RH space (-dx_u, -dz_u, +dy_u)."""
    num_uv = len(uv_to_base)
    out = np.zeros((num_uv, 3), dtype=np.float32)
    if sparse_base_deltas is None or len(sparse_base_deltas) == 0:
        return out

    base_table = np.zeros((max(int(num_base_verts), int(uv_to_base.max()) + 1), 3), dtype=np.float32)
    vi = sparse_base_deltas[:, 0].astype(np.int32)
    valid = (vi >= 0) & (vi < base_table.shape[0])
    vi = vi[valid]
    if len(vi) == 0:
        return out

    # Unity (dx, dy, dz) -> Blender (-dx, -dz, +dy)
    base_table[vi, 0] = -sparse_base_deltas[valid, 1].astype(np.float32)
    base_table[vi, 1] = -sparse_base_deltas[valid, 3].astype(np.float32)
    base_table[vi, 2] = sparse_base_deltas[valid, 2].astype(np.float32)

    valid_uv = (uv_to_base >= 0) & (uv_to_base < base_table.shape[0])
    out[valid_uv] = base_table[uv_to_base[valid_uv]]
    return out


# =============================================================================
# 2. Zero-Drift Basis Reconstruction & Smart Round-Trip Residual Math
# =============================================================================

def compute_zero_drift_basis(
    p_morphed: np.ndarray,
    morph_entries: Sequence[Dict[str, object]],
) -> np.ndarray:
    """Reconstruct Shape Key Basis so that Basis + sum(v0 * delta) == p_morphed identically.

    Entries marked is_arkit=True are additive layers (v0=0) and NEVER subtract from Basis.
    """
    basis = np.asarray(p_morphed, dtype=np.float32).copy()
    for entry in morph_entries:
        if entry.get("is_arkit", False):
            continue
        v0 = float(entry.get("value", 0.0))
        if abs(v0) < 1e-6:
            continue
        delta_uv = np.asarray(entry["delta_uv"], dtype=np.float32)
        basis -= v0 * delta_uv
    return basis


def compute_residual_sculpt_deltas(
    cur_eval_coords: np.ndarray,
    basis_coords: np.ndarray,
    mapped_morph_deltas_and_values: Sequence[Tuple[np.ndarray, float]],
) -> np.ndarray:
    """Compute residual freehand sculpt / custom Shape Key displacement after accounting
    for all mapped VaM morph sliders (so sliders don't duplicate into custom .vmb morphs)."""
    expected = np.asarray(basis_coords, dtype=np.float32).copy()
    for delta_uv, cur_val in mapped_morph_deltas_and_values:
        val = float(cur_val)
        if abs(val) < 1e-6:
            continue
        expected += val * np.asarray(delta_uv, dtype=np.float32)
    return np.asarray(cur_eval_coords, dtype=np.float32) - expected


# =============================================================================
# 3. ARKit 52 Blendshape Mapping, Smoothstep L/R Split & Eye-Look Synthesis
# =============================================================================

def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def compute_lr_split_masks(
    verts: np.ndarray,
    coord_space: str = "blender",
    half_band: float = 0.012,
) -> Tuple[np.ndarray, np.ndarray]:
    """Return (left_mask, right_mask) in [0..1] summing cleanly to 1.0 across X=0 midline.

    In Blender RH space (character facing -Y, +Z up): +X is character's LEFT, -X is RIGHT.
    In Unity LH space (character facing +Z, +Y up): -X is character's LEFT, +X is RIGHT.
    In glTF RH space (character facing +Z, +Y up): +X is character's LEFT, -X is RIGHT.
    """
    x = np.asarray(verts[:, 0], dtype=np.float32)
    if coord_space.lower() == "unity":
        left_x = -x
    else:
        left_x = x
    left_mask = _smoothstep(-half_band, half_band, left_x).astype(np.float32)
    right_mask = (1.0 - left_mask).astype(np.float32)
    return left_mask, right_mask


def build_arkit52_targets_from_morphs(
    verts: np.ndarray,
    morph_deltas_by_name: Dict[str, np.ndarray],
    coord_space: str = "blender",
    half_band: float = 0.012,
) -> Dict[str, np.ndarray]:
    """Build available ARKit 52 vertex-delta arrays from a dict of {morph_name: Nx3 delta}."""
    lookup: Dict[str, np.ndarray] = {}
    for k, arr in morph_deltas_by_name.items():
        lookup[k.strip().lower()] = np.asarray(arr, dtype=np.float32)

    left_mask, right_mask = compute_lr_split_masks(verts, coord_space=coord_space, half_band=half_band)
    out: Dict[str, np.ndarray] = {}

    for arkit_name, candidates in GENESIS2_TO_ARKIT_RULES.items():
        # Exact direct ARKit key already present takes top priority
        if arkit_name.lower() in lookup:
            out[arkit_name] = lookup[arkit_name.lower()].copy()
            continue

        for names_tuple, weight, side_split in candidates:
            matched_arr = None
            for cand in names_tuple:
                if cand in lookup:
                    matched_arr = lookup[cand]
                    break
            if matched_arr is None:
                continue

            delta = matched_arr * float(weight)
            if side_split == "L":
                delta = delta * left_mask[:, None]
            elif side_split == "R":
                delta = delta * right_mask[:, None]

            if np.max(np.abs(delta)) > 1e-6:
                out[arkit_name] = delta.astype(np.float32)
            break

    return out


def _rodrigues_rotate_offsets(offsets: np.ndarray, axis: np.ndarray, angle_rad: float) -> np.ndarray:
    """Rotate Nx3 offset vectors around unit axis by angle_rad (right-hand rule)."""
    k = np.asarray(axis, dtype=np.float64)
    k = k / max(1e-12, float(np.linalg.norm(k)))
    v = np.asarray(offsets, dtype=np.float64)
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    k_dot_v = np.sum(v * k[None, :], axis=1, keepdims=True)
    k_cross_v = np.cross(k[None, :], v)
    v_rot = v * c + k_cross_v * s + k[None, :] * k_dot_v * (1.0 - c)
    return (v_rot - v).astype(np.float32)


def synthesize_eye_look_deltas(
    verts: np.ndarray,
    left_eye_weights: np.ndarray,
    right_eye_weights: np.ndarray,
    left_eye_pivot: np.ndarray,
    right_eye_pivot: np.ndarray,
    angle_deg: float = 20.0,
    coord_space: str = "blender",
) -> Dict[str, np.ndarray]:
    """Synthesize the 8 ARKit eyeLook* Morph Targets by rotating lEye/rEye-weighted vertices
    around each eyeball bone center."""
    pts = np.asarray(verts, dtype=np.float32)
    lw = np.clip(np.asarray(left_eye_weights, dtype=np.float32), 0.0, 1.0)
    rw = np.clip(np.asarray(right_eye_weights, dtype=np.float32), 0.0, 1.0)
    l_piv = np.asarray(left_eye_pivot, dtype=np.float32)
    r_piv = np.asarray(right_eye_pivot, dtype=np.float32)
    rad = math.radians(float(angle_deg))

    # Define pitch (lookUp) and yaw (turn toward character's LEFT) axes per coordinate convention:
    # Blender RH: face forward = -Y, up = +Z, char LEFT = +X.
    #   Front point offset = (0, -r, 0).
    #   - Rotate around +X by -rad: (0, -r, 0) -> (0, -r cos, +r sin) => UP (+Z)!
    #   - Rotate around +Z by +rad: (0, -r, 0) -> (+r sin, -r cos, 0) => char LEFT (+X)!
    # glTF RH: face forward = +Z, up = +Y, char LEFT = +X.
    #   Front point offset = (0, 0, +r).
    #   - Rotate around +X by -rad: (0, 0, +r) -> (0, +r sin, +r cos) => UP (+Y)!
    #   - Rotate around +Y by +rad: (0, 0, +r) -> (+r sin, 0, +r cos) => char LEFT (+X)!
    # Unity LH: face forward = +Z, up = +Y, char LEFT = -X.
    #   Using RH Rodrigues on (0, 0, +r):
    #   - Rotate around +X by -rad: (0, 0, +r) -> (0, +r sin, +r cos) => UP (+Y)!
    #   - Rotate around +Y by -rad: (0, 0, +r) -> (-r sin, 0, +r cos) => char LEFT (-X)!
    cs = coord_space.lower()
    if cs == "blender":
        up_axis = np.array([-1.0, 0.0, 0.0], dtype=np.float64)
        char_left_axis = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    elif cs == "unity":
        up_axis = np.array([-1.0, 0.0, 0.0], dtype=np.float64)
        char_left_axis = np.array([0.0, -1.0, 0.0], dtype=np.float64)
    else:  # gltf
        up_axis = np.array([-1.0, 0.0, 0.0], dtype=np.float64)
        char_left_axis = np.array([0.0, 1.0, 0.0], dtype=np.float64)

    def make_delta(weights: np.ndarray, pivot: np.ndarray, axis: np.ndarray, ang: float) -> np.ndarray:
        out = np.zeros_like(pts, dtype=np.float32)
        idx = np.nonzero(weights > 1e-4)[0]
        if len(idx) == 0:
            return out
        offs = pts[idx] - pivot[None, :]
        rot_d = _rodrigues_rotate_offsets(offs, axis, ang)
        out[idx] = rot_d * weights[idx, None]
        return out

    # For character's LEFT eye: IN = toward nose (char RIGHT = -char_left_axis), OUT = +char_left_axis
    # For character's RIGHT eye: IN = toward nose (char LEFT = +char_left_axis), OUT = -char_left_axis
    return {
        "eyeLookUpLeft": make_delta(lw, l_piv, up_axis, rad),
        "eyeLookDownLeft": make_delta(lw, l_piv, up_axis, -rad),
        "eyeLookInLeft": make_delta(lw, l_piv, char_left_axis, -rad),
        "eyeLookOutLeft": make_delta(lw, l_piv, char_left_axis, rad),
        "eyeLookUpRight": make_delta(rw, r_piv, up_axis, rad),
        "eyeLookDownRight": make_delta(rw, r_piv, up_axis, -rad),
        "eyeLookInRight": make_delta(rw, r_piv, char_left_axis, rad),
        "eyeLookOutRight": make_delta(rw, r_piv, char_left_axis, -rad),
    }


# =============================================================================
# 4. Fast NumPy Body-to-Clothing Surface Refit (Works on Non-Manifold Garments)
# =============================================================================

def _compute_vertex_normals(verts: np.ndarray, tris: np.ndarray) -> np.ndarray:
    """Compute smooth area-weighted unit vertex normals for an Nx3 mesh + Mx3 triangles."""
    normals = np.zeros_like(verts, dtype=np.float32)
    if len(tris) == 0 or len(verts) == 0:
        return normals
    v0 = verts[tris[:, 0]]
    v1 = verts[tris[:, 1]]
    v2 = verts[tris[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    np.add.at(normals, tris[:, 0], fn)
    np.add.at(normals, tris[:, 1], fn)
    np.add.at(normals, tris[:, 2], fn)
    lens = np.linalg.norm(normals, axis=1, keepdims=True)
    return normals / np.maximum(lens, 1e-8)


def refit_mesh_by_nearest_triangles(
    cloth_orig: np.ndarray,
    body_orig: np.ndarray,
    body_edited: np.ndarray,
    body_tris: np.ndarray,
    k_nearest_verts: int = 8,
    max_influence_dist: float = 0.25,
    min_clearance: float = 0.0025,
) -> np.ndarray:
    """Transfer rest-pose body deltas (body_edited - body_orig) onto clothing vertices
    using smooth K-nearest-vertex Inverse-Distance-Weighted (IDW) interpolation plus
    surface-normal anti-clip clearance guard.

    Why K-nearest IDW + normal guard (instead of single nearest triangle)?
    - Single nearest triangle causes discontinuous stair-step creases on curved garments.
    - Smooth IDW (k=8, sigma=1.5cm) produces C-infinity smooth garment deformation, while
      the outward normal clearance check guarantees expanded breasts/waist/hips never poke
      through tight-fitting clothing.
    """
    cloth = np.asarray(cloth_orig, dtype=np.float32)
    b0 = np.asarray(body_orig, dtype=np.float32)
    b1 = np.asarray(body_edited, dtype=np.float32)
    b_delta = b1 - b0
    tris = np.asarray(body_tris, dtype=np.int32)

    if len(cloth) == 0 or len(b0) == 0 or float(np.max(np.abs(b_delta))) < 1e-6:
        return cloth.copy()

    k_use = max(1, min(int(k_nearest_verts), len(b0)))
    cell_size = 0.04  # 4cm spatial voxel
    b_min = b0.min(axis=0) - cell_size

    # Precompute smooth outward vertex normals on original & edited body for anti-clip check
    n0 = _compute_vertex_normals(b0, tris) if len(tris) > 0 else np.zeros_like(b0)
    n1 = _compute_vertex_normals(b1, tris) if len(tris) > 0 else np.zeros_like(b1)

    b_keys = np.floor((b0 - b_min) / cell_size).astype(np.int32)
    grid: Dict[Tuple[int, int, int], List[int]] = {}
    for bi in range(len(b0)):
        key = (int(b_keys[bi, 0]), int(b_keys[bi, 1]), int(b_keys[bi, 2]))
        lst = grid.get(key)
        if lst is None:
            grid[key] = [bi]
        else:
            lst.append(bi)

    c_keys = np.floor((cloth - b_min) / cell_size).astype(np.int32)
    out = cloth.copy()
    cell_cand_cache: Dict[Tuple[int, int, int], np.ndarray] = {}

    def get_candidates(cx: int, cy: int, cz: int) -> np.ndarray:
        ck = (cx, cy, cz)
        cached = cell_cand_cache.get(ck)
        if cached is not None:
            return cached
        cands: List[int] = []
        for radius in (1, 2, 4):
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    for dz in range(-radius, radius + 1):
                        lst = grid.get((cx + dx, cy + dy, cz + dz))
                        if lst:
                            cands.extend(lst)
            if len(cands) >= k_use:
                break
        if len(cands) < k_use:
            arr = np.arange(len(b0), dtype=np.int32)
        else:
            arr = np.asarray(cands, dtype=np.int32)
        cell_cand_cache[ck] = arr
        return arr

    cloth_by_cell: Dict[Tuple[int, int, int], List[int]] = {}
    for ci in range(len(cloth)):
        ck = (int(c_keys[ci, 0]), int(c_keys[ci, 1]), int(c_keys[ci, 2]))
        lst = cloth_by_cell.get(ck)
        if lst is None:
            cloth_by_cell[ck] = [ci]
        else:
            lst.append(ci)

    sigma2 = float(0.015 * 0.015)  # 1.5cm smooth Gaussian/IDW kernel bandwidth

    for ck, c_indices in cloth_by_cell.items():
        cand_verts = get_candidates(*ck)
        c_pts = cloth[c_indices]  # (M, 3)
        b_pts = b0[cand_verts]    # (K, 3)

        diff = c_pts[:, None, :] - b_pts[None, :, :]  # (M, K, 3)
        dist2 = np.sum(diff * diff, axis=2)           # (M, K)

        kk = min(k_use, dist2.shape[1])
        if dist2.shape[1] > kk:
            part_idx = np.argpartition(dist2, kk - 1, axis=1)[:, :kk]
            top_d2 = np.take_along_axis(dist2, part_idx, axis=1)
        else:
            part_idx = np.broadcast_to(np.arange(kk, dtype=np.int32)[None, :], (len(c_pts), kk))
            top_d2 = dist2

        # Smooth IDW weights: 1 / (d^2 + sigma^2)^2
        inv_w = 1.0 / ((top_d2 + sigma2) ** 2)
        w_sum = np.maximum(np.sum(inv_w, axis=1, keepdims=True), 1e-12)
        weights = inv_w / w_sum  # (M, kk)

        top_body_idx = cand_verts[part_idx]  # (M, kk)
        interp_delta = np.sum(b_delta[top_body_idx] * weights[:, :, None], axis=1)  # (M, 3)

        # Nearest distance for smooth influence falloff: use min(nearest_vert_d, point_to_plane_d)
        # so large coarse body quads (e.g. 1m test quad) still register exact 1cm surface proximity!
        nearest_col = np.argmin(top_d2, axis=1)
        nearest_vert_d = np.sqrt(np.maximum(top_d2[np.arange(len(c_pts)), nearest_col], 0.0))
        nearest_bi = top_body_idx[np.arange(len(c_pts)), nearest_col]

        if len(tris) > 0:
            # Plane projection distance along local body vertex normal (capped to bounding proximity)
            plane_d = np.abs(np.sum((c_pts - b0[nearest_bi]) * n0[nearest_bi], axis=1))
            in_bbox = (
                (c_pts[:, 0] >= b0[:, 0].min() - max_influence_dist)
                & (c_pts[:, 0] <= b0[:, 0].max() + max_influence_dist)
                & (c_pts[:, 1] >= b0[:, 1].min() - max_influence_dist)
                & (c_pts[:, 1] <= b0[:, 1].max() + max_influence_dist)
                & (c_pts[:, 2] >= b0[:, 2].min() - max_influence_dist)
                & (c_pts[:, 2] <= b0[:, 2].max() + max_influence_dist)
            )
            surf_d = np.where(in_bbox, np.minimum(nearest_vert_d, plane_d), nearest_vert_d)
        else:
            surf_d = nearest_vert_d

        falloff = np.clip(
            1.0 - np.maximum(surf_d - max_influence_dist * 0.5, 0.0) / (max_influence_dist * 0.5 + 1e-6),
            0.0,
            1.0,
        )
        p_new = c_pts + interp_delta * falloff[:, None]

        # Surface-normal anti-clip guard for tight clothing (only within 4cm of body skin)
        if len(tris) > 0 and min_clearance > 0.0:
            near_mask = (surf_d < 0.04) & (np.linalg.norm(b_delta[nearest_bi], axis=1) > 1e-4)
            if np.any(near_mask):
                nb = nearest_bi[near_mask]
                orig_clear = np.sum((c_pts[near_mask] - b0[nb]) * n0[nb], axis=1)
                cur_clear = np.sum((p_new[near_mask] - b1[nb]) * n1[nb], axis=1)
                target_clear = np.maximum(orig_clear, float(min_clearance))
                # Only push out vertices that originally sat outside skin and now fell below target clearance
                need_push = (orig_clear > -0.002) & (cur_clear < target_clear)
                if np.any(need_push):
                    push_amt = np.clip(target_clear[need_push] - cur_clear[need_push], 0.0, 0.03)
                    idx_near = np.nonzero(near_mask)[0][need_push]
                    p_new[idx_near] += n1[nb[need_push]] * push_amt[:, None]

        out[c_indices] = p_new

    return out


# =============================================================================
# 5. Fast NumPy Texture Color / Makeup Adjustment Bake
# =============================================================================

def apply_color_adjust_rgba(
    rgba: np.ndarray,
    hue: float = 0.5,
    saturation: float = 1.0,
    value: float = 1.0,
    brightness: float = 0.0,
    contrast: float = 0.0,
    tint_rgba: Tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    tint_factor: float = 0.0,
) -> np.ndarray:
    """Apply Blender-compatible HSV + Brightness/Contrast + Tint Mix to an RGBA float32 array in [0..1]."""
    arr = np.asarray(rgba, dtype=np.float32)
    orig_shape = arr.shape
    flat = arr.reshape(-1, 4).copy()
    rgb = np.clip(flat[:, :3], 0.0, 1.0)
    alpha = flat[:, 3:4]

    # 1. Hue / Saturation / Value (Blender Hue node: hue=0.5 is 0 shift)
    if abs(hue - 0.5) > 1e-5 or abs(saturation - 1.0) > 1e-5 or abs(value - 1.0) > 1e-5:
        r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
        cmax = np.maximum(np.maximum(r, g), b)
        cmin = np.minimum(np.minimum(r, g), b)
        delta = cmax - cmin

        h = np.zeros_like(cmax)
        nz = delta > 1e-6
        m_r = nz & (cmax == r)
        m_g = nz & (cmax == g) & (~m_r)
        m_b = nz & (~m_r) & (~m_g)
        h[m_r] = (((g[m_r] - b[m_r]) / delta[m_r]) % 6.0) / 6.0
        h[m_g] = (((b[m_g] - r[m_g]) / delta[m_g]) + 2.0) / 6.0
        h[m_b] = (((r[m_b] - g[m_b]) / delta[m_b]) + 4.0) / 6.0

        s = np.where(cmax > 1e-6, delta / np.maximum(cmax, 1e-6), 0.0)
        v = cmax

        h = (h + (float(hue) - 0.5)) % 1.0
        s = np.clip(s * float(saturation), 0.0, 1.0)
        v = np.clip(v * float(value), 0.0, 2.0)

        h6 = h * 6.0
        sector = np.floor(h6).astype(np.int32) % 6
        f = h6 - np.floor(h6)
        p = v * (1.0 - s)
        q = v * (1.0 - s * f)
        t = v * (1.0 - s * (1.0 - f))

        out_r = np.select([sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5], [v, q, p, p, t, v])
        out_g = np.select([sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5], [t, v, v, q, p, p])
        out_b = np.select([sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5], [p, p, t, v, v, q])
        rgb = np.stack([out_r, out_g, out_b], axis=1).astype(np.float32)

    # 2. Brightness / Contrast (Blender BrightContrast formula)
    if abs(brightness) > 1e-5 or abs(contrast) > 1e-5:
        br = float(brightness)
        co = float(contrast)
        a = 1.0 + co
        b_off = br - co * 0.5
        rgb = rgb * a + b_off

    # 3. Tint / Makeup Mix (Blend toward tint_rgba)
    tf = max(0.0, min(1.0, float(tint_factor)))
    if tf > 1e-5:
        tint = np.array([tint_rgba[0], tint_rgba[1], tint_rgba[2]], dtype=np.float32)[None, :]
        rgb = rgb * (1.0 - tf) + tint * tf

    rgb = np.clip(rgb, 0.0, 1.0)
    out = np.concatenate([rgb, alpha], axis=1)
    return out.reshape(orig_shape).astype(np.float32)


def expand_search_terms(query: str) -> List[str]:
    """Expand Chinese/English search query into lowercase tokens for morph search."""
    q = (query or "").strip().lower()
    if not q:
        return []
    tokens = [q]
    for cn, eng_tuple in CHINESE_MORPH_SEARCH_ALIASES.items():
        if cn in q:
            tokens.extend(eng_tuple)
    return tokens
