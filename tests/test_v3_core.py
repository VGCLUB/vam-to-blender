import os
import struct
import sys
import tempfile
import numpy as np
import pytest

ADDON_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "blender_addon", "vam_to_blender_importer")
)
if ADDON_DIR not in sys.path:
    sys.path.insert(0, ADDON_DIR)

import vam_core_math as vcm


def test_v2bk_roundtrip_codec():
    morphs = [
        [(0, 0.01, -0.02, 0.03), (5, -0.005, 0.0, 0.002)],
        [(2, 0.0, 0.05, -0.01)],
        [],
    ]
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "body_morphs.v2bmk")
        vcm.write_v2bk(p, num_base_verts=10, morph_deltas=morphs)
        res = vcm.read_v2bk(p)
        assert res["num_base_verts"] == 10
        assert res["morph_count"] == 3
        assert len(res["morphs"]) == 3
        assert res["morphs"][0].shape == (2, 4)
        np.testing.assert_allclose(res["morphs"][0][0], [0, 0.01, -0.02, 0.03], atol=1e-6)
        np.testing.assert_allclose(res["morphs"][1][0], [2, 0.0, 0.05, -0.01], atol=1e-6)
        assert res["morphs"][2].shape == (0, 4)


def test_zero_drift_basis_and_arkit_non_subtraction():
    # 4 UV vertices, 3 base vertices (uv 3 shares base 1)
    uv_to_base = np.array([0, 1, 2, 1], dtype=np.int32)
    p_morphed = np.array(
        [
            [0.0, 0.0, 1.0],
            [0.1, 0.0, 1.0],
            [-0.1, 0.0, 1.0],
            [0.1, 0.0, 1.0],
        ],
        dtype=np.float32,
    )
    # Morph 0 (active face morph, value=0.5): base 1 shifts by (0.02, 0.0, 0.0) in Blender space
    delta_face = np.zeros((4, 3), dtype=np.float32)
    delta_face[1] = [0.02, 0.0, 0.0]
    delta_face[3] = [0.02, 0.0, 0.0]
    # Morph 1 (ARKit additive expression, value=0.0): must NOT subtract from Basis even if nonzero passed
    delta_arkit = np.zeros((4, 3), dtype=np.float32)
    delta_arkit[0] = [0.0, 0.0, -0.05]

    morph_entries = [
        {"delta_uv": delta_face, "value": 0.5, "is_arkit": False},
        {"delta_uv": delta_arkit, "value": 0.0, "is_arkit": True},
    ]
    basis = vcm.compute_zero_drift_basis(p_morphed, morph_entries)
    # Re-evaluate Blender shape key formula: Basis + sum(val * delta)
    eval_co = basis + 0.5 * delta_face + 0.0 * delta_arkit
    np.testing.assert_allclose(eval_co, p_morphed, atol=1e-6)
    # Basis itself should have removed 0.5 * 0.02 = 0.01 on X for uv 1 and 3
    np.testing.assert_allclose(basis[1], [0.09, 0.0, 1.0], atol=1e-6)
    np.testing.assert_allclose(basis[3], [0.09, 0.0, 1.0], atol=1e-6)


def test_smart_roundtrip_residual_separates_sliders_from_sculpt():
    basis = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32)
    d0 = np.array([[0.1, 0.0, 0.0], [0.0, 0.0, 0.0]], dtype=np.float32)
    # User moves slider from 0.2 -> 0.8 (no sculpt yet)
    cur_eval_sliders_only = basis + 0.8 * d0
    res_zero = vcm.compute_residual_sculpt_deltas(
        cur_eval_sliders_only, basis, [(d0, 0.8)]
    )
    np.testing.assert_allclose(res_zero, np.zeros_like(basis), atol=1e-6)

    # Now user also sculpts vert 1 by (0.0, 0.03, 0.0)
    cur_eval_with_sculpt = cur_eval_sliders_only.copy()
    cur_eval_with_sculpt[1] += np.array([0.0, 0.03, 0.0], dtype=np.float32)
    res_sculpt = vcm.compute_residual_sculpt_deltas(
        cur_eval_with_sculpt, basis, [(d0, 0.8)]
    )
    np.testing.assert_allclose(res_sculpt[0], [0.0, 0.0, 0.0], atol=1e-6)
    np.testing.assert_allclose(res_sculpt[1], [0.0, 0.03, 0.0], atol=1e-6)


def test_arkit52_bilateral_split_and_eye_look_synthesis():
    assert len(vcm.ARKIT_52_NAMES) == 52
    # Vertices in Unity LH coords (+X = character Left in VaM/Unity? Check convention: in Unity face looking +Z, +X is character's LEFT? Wait:
    # Actually in Unity (+X right of viewer when facing -Z, wait: VaM Person faces +Z, so character's RIGHT is -X, character's LEFT is +X? Let's test consistency!)
    # Let's verify using actual VaM convention in VaM2BlenderExporter:
    # unity_pt_to_blender(x_u, y_u, z_u) = (-x_u, -z_u, y_u).
    # In Blender, character faces -Y (front), +X is character's LEFT (viewer's right)!
    # Since x_b = -x_u, character's LEFT (+X in Blender) is -X in Unity, and character's RIGHT (-X in Blender) is +X in Unity!
    verts_blender = np.array(
        [
            [0.05, -0.1, 1.6],   # character LEFT (+X in Blender)
            [-0.05, -0.1, 1.6],  # character RIGHT (-X in Blender)
            [0.0, -0.1, 1.6],    # midline
        ],
        dtype=np.float32,
    )
    smile_delta = np.array(
        [
            [0.01, 0.0, 0.01],
            [-0.01, 0.0, 0.01],
            [0.0, 0.0, 0.005],
        ],
        dtype=np.float32,
    )
    targets = vcm.build_arkit52_targets_from_morphs(
        verts_blender, {"Mouth Smile": smile_delta}, coord_space="blender"
    )
    assert "mouthSmileLeft" in targets and "mouthSmileRight" in targets
    # Left target affects +X vertex strongly, -X vertex ~0
    assert np.linalg.norm(targets["mouthSmileLeft"][0]) > 0.01
    assert np.linalg.norm(targets["mouthSmileLeft"][1]) < 1e-5
    # Right target affects -X vertex strongly, +X vertex ~0
    assert np.linalg.norm(targets["mouthSmileRight"][1]) > 0.01
    assert np.linalg.norm(targets["mouthSmileRight"][0]) < 1e-5
    # Sum reconstructs bilateral smile smoothly across midline
    np.testing.assert_allclose(
        targets["mouthSmileLeft"] + targets["mouthSmileRight"], smile_delta, atol=1e-6
    )

    # Test eye look synthesis around pivot (Blender space: character faces -Y, +Z up, +X left)
    l_pivot = np.array([0.03, -0.05, 1.62], dtype=np.float32)
    r_pivot = np.array([-0.03, -0.05, 1.62], dtype=np.float32)
    eye_verts = np.array(
        [
            [0.03, -0.062, 1.62],   # front of left cornea (-Y from pivot)
            [-0.03, -0.062, 1.62],  # front of right cornea (-Y from pivot)
        ],
        dtype=np.float32,
    )
    l_mask = np.array([1.0, 0.0], dtype=np.float32)
    r_mask = np.array([0.0, 1.0], dtype=np.float32)
    eye_targets = vcm.synthesize_eye_look_deltas(
        eye_verts, l_mask, r_mask, l_pivot, r_pivot, angle_deg=20.0, coord_space="blender"
    )
    assert len(eye_targets) == 8
    # eyeLookUpLeft should move front of left cornea UP (+Z in Blender)
    assert eye_targets["eyeLookUpLeft"][0, 2] > 0.002
    assert eye_targets["eyeLookDownLeft"][0, 2] < -0.002
    # eyeLookInLeft moves left eye INWARD toward nose (-X in Blender)
    assert eye_targets["eyeLookInLeft"][0, 0] < -0.002
    assert eye_targets["eyeLookOutLeft"][0, 0] > 0.002
    # eyeLookInRight moves right eye INWARD toward nose (+X in Blender)
    assert eye_targets["eyeLookInRight"][1, 0] > 0.002
    assert eye_targets["eyeLookOutRight"][1, 0] < -0.002


def test_clothing_refit_transfers_body_delta():
    # Body quad (2 triangles) on z=0 plane
    body_orig = np.array(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]],
        dtype=np.float32,
    )
    body_tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    # Body expands upward (+Z) by +0.1 at all verts
    body_edited = body_orig + np.array([0.0, 0.0, 0.1], dtype=np.float32)
    # Cloth floats 0.01 above body center
    cloth_orig = np.array([[0.5, 0.5, 0.01], [0.25, 0.75, 0.01]], dtype=np.float32)
    cloth_refit = vcm.refit_mesh_by_nearest_triangles(
        cloth_orig, body_orig, body_edited, body_tris
    )
    np.testing.assert_allclose(
        cloth_refit, cloth_orig + np.array([0.0, 0.0, 0.1], dtype=np.float32), atol=1e-5
    )


def test_numpy_texture_color_adjust():
    rgba = np.array([[[0.5, 0.4, 0.3, 1.0]]], dtype=np.float32)
    # Identity parameters -> identical output
    out_id = vcm.apply_color_adjust_rgba(
        rgba, hue=0.5, saturation=1.0, value=1.0, brightness=0.0, contrast=0.0, tint_rgba=(1, 1, 1, 1), tint_factor=0.0
    )
    np.testing.assert_allclose(out_id, rgba, atol=1e-5)
    # Tint towards red with factor 0.5
    out_red = vcm.apply_color_adjust_rgba(
        rgba, hue=0.5, saturation=1.0, value=1.0, brightness=0.0, contrast=0.0, tint_rgba=(1.0, 0.0, 0.0, 1.0), tint_factor=0.5
    )
    assert out_red[0, 0, 0] > rgba[0, 0, 0]
    assert out_red[0, 0, 1] < rgba[0, 0, 1]
    assert out_red[0, 0, 3] == pytest.approx(1.0)
