"""
VaM2UE v3.0 — Unreal Engine Startup Hook
Automatically executed by UE's PythonScriptPlugin on Editor startup.
Registers Tools -> VaM2UE -> Import VaM / Blender Character menu entry.
"""

import unreal


def _register_vam2ue_menus():
    try:
        menus = unreal.ToolMenus.get()
        if menus is None:
            return
        tools_menu = menus.find_menu("LevelEditor.MainMenu.Tools")
        if tools_menu is None:
            return

        section_name = "VaM2UE"
        tools_menu.add_section(section_name, "VaM2UE v3.0")

        entry = unreal.ToolMenuEntry(
            name="VaM2UE_ImportCharacter",
            type=unreal.MultiBlockType.MENU_ENTRY,
        )
        entry.set_label("VaM2UE: Import VaM / Blender Character (ue_manifest.json)")
        entry.set_tool_tip(
            "One-click import of modular VaM or Blender v3.0 character: SkeletalMeshes, "
            "ARKit 52 Morph Targets, PBR Materials, IK Rig, optional Groom, and BP_<Character>."
        )
        entry.set_string_command(
            unreal.ToolMenuStringCommandType.PYTHON,
            "",
            "import vam2ue_ui; vam2ue_ui.open_import_dialog()",
        )
        tools_menu.add_menu_entry(section_name, entry)

        entry_lookdev = unreal.ToolMenuEntry(
            name="VaM2UE_RebuildLookDevMasters",
            type=unreal.MultiBlockType.MENU_ENTRY,
        )
        entry_lookdev.set_label("VaM2UE: Upgrade / Rebuild HD LookDev Master Materials (v3.1)")
        entry_lookdev.set_tool_tip(
            "Rebuild all VaM2UE Master Materials with v3.1 MetaHuman SubsurfaceProfile skin, "
            "ClearCoat glossy lips, Fresnel watery cornea, luminous iris, silk sheen, and hair highlights."
        )
        entry_lookdev.set_string_command(
            unreal.ToolMenuStringCommandType.PYTHON,
            "",
            "import vam2ue_ui; vam2ue_ui.rebuild_lookdev_masters()",
        )
        tools_menu.add_menu_entry(section_name, entry_lookdev)
        menus.refresh_all_widgets()
        unreal.log("[VaM2UE] Registered Tools -> VaM2UE v3.1 menu entries.")
    except Exception as exc:
        unreal.log_warning(f"[VaM2UE] Menu registration skipped (headless/non-UI mode): {exc}")


_register_vam2ue_menus()
