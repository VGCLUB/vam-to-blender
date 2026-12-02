# VaM2Blender & UE v3.0 — Virt-A-Mate ↔ Blender 5.1 → Unreal Engine 5 全流程人物互通套件

一套三端配套免费开源插件（**VaM C# 插件** + **Blender 4.2–5.1 插件** + **UE 5.3–5.8 纯 Python 编辑器插件 `VaM2UE`**），在 v2.0「VaM ↔ Blender 双向修改导回」的基础上，v3.0 全面新增 **4 大核心能力**：

### v3.1 专项材质与贴图质感优化（LookDev 升级）
- **VaM 导出端修复双 Gamma 压暗**：`VaM2BlenderExporter.cs` 仅对法线贴图使用 Linear RenderTexture，`_GlossTex` / `_SpecTex` / `_AlphaTex` 不再被 Unity 二次 Gamma 压暗，彻底解决导入后皮肤死哑光、睫毛发虚变细的问题。
- **Blender 端 `vam_lookdev.py` 高还原着色引擎**：导入自动生效，侧栏贴图工作台另提供「**一键优化全部材质**」与「**+ 影棚打光**」按钮——自动修复历史导出包的压暗光泽/高光/睫毛贴图，提供水润微油清漆瓷肌、镜面唇釉湿润双唇、Fresnel 水润角膜高光 + 宝石感虹膜、丝绸边缘光泽、金属饰品高光及柔顺各向异性发丝，并配置 `Khronos PBR Neutral` + 3 点人像棚拍灯光。
- **UE5 端 9 套高清 LookDev 主材质与 DirectX 法线校准**：
  - 导入法线贴图自动开启 `flip_green_channel = True`（OpenGL `+Y` → DirectX `-Y`），服装刺绣、皮肤纹理与唇纹立体凹凸不再反向受光；
  - 皮肤与双唇升级为 MetaHuman 同款 `MSM_SUBSURFACE_PROFILE`（程序化生成 `SP_VaM_Skin` / `SP_VaM_Lips` 双叶高光次表面配置，通透瓷肌且绝无暗红背光带）；
  - 独立 `M_VaM_Lips` 湿润唇釉、`M_VaM_EyeCornea` Fresnel 水润角膜、`M_VaM_IrisPupil` 虹膜微自发光提亮、`M_VaM_Cloth*` 丝绸边缘光泽 + SpecTex 接入、`M_VaM_HairCard` 丝滑发片高光，并在 `Tools → VaM2UE` 新增「一键升级/重建高清主材质 (v3.1)」菜单。

### v3.0 全新特性
1. **VaM 形态键映射进 Blender（带分组滑条 + 智能防冲突回导）**：
   - VaM 端按预设（默认「当前激活 + 脸部/身形核心 + ARKit 52 表情」或自定义关键词）导出稀疏二进制形态键 `body_morphs.v2bmk`，自动过滤会移动骨骼的特殊 Morph，杜绝关节错位。
   - Blender 端精确反推零漂移 `Basis`（导入即 1:1 还原 VaM 当前容貌，滑条停在真实数值），侧栏提供「**VaM 形态键控制**」面板（支持按 `脸部 / 身形 / 表情 / ARKit 52 / 已修改` 筛选与中英文关键词搜索）。
   - 内置 **「衣服自动贴合当前身材 (Refit)」**（快速 NumPy 三角形重心传递），修改胸/腰/臀后衣服零穿模。
   - 导回 VaM 时自动分离「原生滑条数值更新 (`morphValueUpdates`)」与「手雕残差增量 (`.vmi/.vmb`)」，绝不叠加变形。
2. **Blender 便捷贴图工作台（一键换图 / 手绘 / 实时调色烘焙 / 外编联动）**：
   - 侧栏集中管理人脸、躯干、四肢、唇部、虹膜、睫毛、衣物贴图槽位。
   - 支持 **一键替换贴图**（换人脸贴图自动联动 Face / Lips / Ears / Nostrils / EyeSocket / Head 同组 UDIM）、**一键进入 Texture Paint 手绘**、**非破坏性色相/明暗/对比度/润妆实时微调 + 毫秒级 NumPy 烘焙**、**外部 Photoshop 打开与一键刷新**、**一键还原原图**。
3. **VaM → Unreal Engine 5 直导（免开 Blender！）**：
   - VaM 插件内新增 **`EXPORT PERSON DIRECTLY TO UE5`** 按钮，纯 C# 直接导出模块化 **GLB 2.0**（Body + 每件衣服 + 发片头发各自独立 `.glb` + PNG 贴图 + `ue_manifest.json`），自带地面 `root` 根骨、Genesis 2 骨架、烘焙好的定制脸型/身材基底以及 **Apple ARKit 52 面捕 Morph Targets**（含可开关的 8 通道眼球转动 `eyeLook*`）。
4. **Blender → Unreal Engine 5 直导（支持游戏发片 + 电影级 Groom）**：
   - 在 Blender 中调完形态键、雕刻与贴图后，点击 **`一键导出到 UE5`**，无损临时烘焙当前脸型/身材、自动贴合衣服、自动烘焙调色贴图，输出与 VaM 直导完全统一的模块化 UE5 资产包（默认 FBX，可选 GLB；头发支持 **游戏友好发片网格**、**Alembic Groom `.abc`** 或 **双模式同时导出**）。
5. **UE 5.3–5.8 纯 Python 编辑器插件 `VaM2UE`（免 C++ 编译，开箱即用）**：
   - 将 `ue_plugin/VaM2UE` 复制到任意 UE5 项目的 `Plugins/` 目录启用即可，点击 **`Tools → VaM2UE: Import VaM / Blender Character`** 选择 `ue_manifest.json`：
     - 自动导入 Body 建立统一 `Skeleton`，依次导入模块化衣服与头发 `SkeletalMesh`；
     - 自动程序化构建 7 套 **Master Materials**（皮肤 SSS / 通透眼角膜不发白 / 虹膜 / 遮罩睫毛 / 透明丝袜 / 发片）并创建绑定全部材质实例；
     - 自动生成 **`BP_<角色名>` 组合蓝图**（`LeaderPoseComponent` 同步，支持游戏内换装/隐藏）与可选 Groom 绑定；
     - 自动生成 **`IK_VaM_<角色名>`**（18 条 Genesis 2 标准重定向链）及 UE5 Mannequin 重定向器（若项目含小白人模板），并汇报 **ARKit 52 Live Link Face 面捕就绪度**。

---

### 目录结构
- `vam_plugin/VaM2BlenderExporter.cs` — VaM 插件（v3.0 单文件 C#）
- `blender_addon/vam_to_blender_importer/` — Blender 4.2–5.1 插件源码（打包为 `vam_to_blender_importer.zip`）
- `ue_plugin/VaM2UE/` — UE 5.3–5.8 纯 Python 编辑器插件目录（复制到 `<UE项目>/Plugins/VaM2UE/`）
- `docs/superpowers/specs/2026-12-01-vam2blender-ue-v3-design.md` — v3.0 架构设计文档

详细安装与上手指南请参阅 [使用说明.md](使用说明.md)。
