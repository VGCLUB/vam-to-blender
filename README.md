# VaM2Blender v2.0 — Virt-A-Mate ↔ Blender 5.1 全双向人物互通插件

一套双端配套插件（**VaM C# 双向桥接插件** + **Blender 5.1 双向导入/导回插件**），支持 **VaM → Blender 1:1 完整导入** 与 **Blender 精修 → VaM 一键无损导回**：

### VaM → Blender 5.1（完整导入）
- **身体网格 + 完整骨架与蒙皮权重**：保留四边面拓扑（Quad）、UV、多材质槽、完整 `DAZBone` 骨骼层级与权重，以及 v2.0 专用 `body_roundtrip.bin` UV→Base 顶点映射表。
- **所有穿戴衣物**：自动导出全部已启用衣物（`DAZSkinWrap` / `DAZMesh` / 刚体配饰），自动传递骨骼权重，并可选将 VaM 实时布料模拟褶皱保存为 `VaM_LiveSim` 形态键。
- **头发（网格头发 + VaM 动态模拟头发 Sim Hair）**：同时支持普通网格头发和 `GPUTools.Hair` 动态物理发丝，默认导入为 **Blender 5.1 原生 Hair Curves**（支持数万根细腻发丝，EEVEE/Cycles 丝滑渲染），也支持 **3D 曲线** 或 **发片网格**。
- **全部贴图与 1:1 PBR 材质**：自动抓取皮肤、红唇、眼睛、睫毛、衣服、金属配饰、头发的所有贴图与 VaM 着色器参数，自动解包 DXT5nm 法线，并默认启用 `Khronos PBR Neutral` 色彩管理。

### Blender 5.1 → VaM（v2.0 新增：修改后无损导回）
- **人脸/身体雕刻与形态键 → VaM 原生 Morph（`.vmi` + `.vmb`）**：支持在 Blender 雕刻模式、编辑模式或使用 Shape Keys 精修五官与身材（一键切换 T-Pose 对称雕刻、自动排除骨架姿态、自动平均 UV 接缝零裂缝、可选拆分 `_Head` 与 `_Body` 双滑条），直接生成 VaM 原生自定义 Morph，支持热更新反复迭代。
- **纹理绘制（Texture Paint）/ 替换贴图 → VaM 原生 PNG**：毫秒级自动检测在 Blender 中绘制（即使未手动保存）、外部修改或替换的皮肤/妆容/眼球/睫毛/衣物贴图，自动写入 `Custom/Atom/Person/Textures/VaM2Blender/` 并应用到对应材质槽。
- **材质调色同步 & 衣物头发自动贴合**：同步材质颜色微调，在 VaM 中应用 Morph 后自动执行 `SyncClothingAdjustments` / `SyncHairAdjustments`，衣物与头发自动贴合新脸型与身材，骨骼动画与物理模拟 100% 正常运行。
- **100% 原生持久化**：在 VaM 中正常保存人物外观预设（Appearance Preset）或场景（Scene）后，即使后续不挂载本插件，所有雕刻形态与贴图修改依然完整保留！

详细安装与从零上手图文流程请参阅 [使用说明.md](使用说明.md)。
