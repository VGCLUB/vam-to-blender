"""
VaM2UE v3.0 — Editor UI File Picker & One-Click Dialog
======================================================
Uses native Win32 GetOpenFileNameW (zero external Python dependency!) so clicking
Tools -> VaM2UE -> Import VaM / Blender Character opens a clean file dialog for
ue_manifest.json and displays a summary dialog upon completion.
"""

import ctypes
from ctypes import wintypes
import os
import sys
import unreal

import vam2ue_importer
import vam2ue_materials


def _pick_manifest_win32():
    if sys.platform != "win32":
        return ""
    OFN_FILEMUSTEXIST = 0x00001000
    OFN_PATHMUSTEXIST = 0x00000800
    OFN_NOCHANGEDIR = 0x00000008

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", wintypes.LPVOID),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", wintypes.LPVOID),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    buf = ctypes.create_unicode_buffer(4096)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.lpstrFilter = "VaM2UE Manifest (ue_manifest.json)\0ue_manifest.json;*.json\0All Files (*.*)\0*.*\0\0"
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = 4096
    ofn.lpstrTitle = "Select VaM2UE Character Manifest (ue_manifest.json)"
    ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR

    if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
        return buf.value
    return ""


def open_import_dialog():
    manifest_path = _pick_manifest_win32()
    if not manifest_path or not os.path.isfile(manifest_path):
        return None
    try:
        res = vam2ue_importer.import_character(manifest_path)
        msg = (
            f"VaM2UE v3.0 Import Complete!\n\n"
            f"Character: {res['character']} (Source: {res['source']})\n"
            f"Content Folder: {res['content_dir']}\n"
            f"Modular Parts (SkeletalMeshes): {res['modular_parts_count']}\n"
            f"Materials / Textures: {res['materials_count']} / {res['textures_count']}\n"
            f"ARKit 52 Live Link Ready: {res['arkit52_ready']}/52 (Total Morphs: {res['morph_targets_total']})\n"
            f"Blueprint: {res['blueprint']}\n"
            f"IK Rig: {res['ik_rig']}\n"
        )
        if res.get("retargeter"):
            msg += f"UE5 Mannequin Retargeter: {res['retargeter']}\n"
        if res.get("groom_count", 0) > 0:
            msg += f"Groom Hair Assets: {res['groom_count']}\n"
        unreal.EditorDialog.show_message("VaM2UE v3.0", msg, unreal.AppMsgType.OK)
        return res
    except Exception as exc:
        unreal.log_error(f"[VaM2UE] Import failed: {exc}")
        unreal.EditorDialog.show_message("VaM2UE v3.0 Error", str(exc), unreal.AppMsgType.OK)
        return None


def rebuild_lookdev_masters():
    """One-click rebuild/upgrade all VaM2UE Master Materials to v3.1 VaM-Fidelity LookDev."""
    try:
        masters = vam2ue_materials.ensure_master_materials(force_rebuild=True)
        unreal.EditorDialog.show_message(
            "VaM2UE v3.1 LookDev",
            f"Successfully rebuilt {len(set(masters.values()))} HD Master Materials + SP_VaM_Skin SubsurfaceProfile!\n"
            f"All VaM characters using /Game/VaM2UE/MasterMaterials/ will now render with v3.1 LookDev shaders.",
            unreal.AppMsgType.OK,
        )
        return masters
    except Exception as exc:
        unreal.log_error(f"[VaM2UE] Master Material rebuild failed: {exc}")
        unreal.EditorDialog.show_message("VaM2UE v3.1 Error", str(exc), unreal.AppMsgType.OK)
        return None
