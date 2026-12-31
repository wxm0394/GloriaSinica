# GloriaSinica Unified Module System (`unified_module_system/`)

《戎马丹心：汉匈决战》（HSNW v2.725）与《DLC Online Mod》（v1048）的统一融合工程，目标是在标准 Warband 1.174 环境下同时提供完整单人战役与最新联机模式（`GloriaSinica_Unified`）。整个流程对 `hsnw_module_system/`、`dlc_module_system/` 及原版资产目录严格只读。

---

## 1. 目录结构

- **`build.sh`**：统一 5 步构建与验收入口脚本（支持分步或全量执行）。
- **`module_system/`**：由 `tools/merge_hsnw_dlc.py` 确定性生成的统一 Python 3 Module System 1.171 源码与单进程编译器 `process_all.py`。
- **`_build_out/`**：编译产物输出目录（32 份 `.txt` 文件，已被 `.gitignore` 忽略）。
- **`GloriaSinica_Unified/`**：打包后的完整独立 Mod 目录（包含硬链重资产、合并后的 68 份 UTF-8 语言表、1,289 个分流 `.sco` 场景文件、Mod 本地 Linux GLSL 着色器与 `switch_shader_profile.py`）。
- **`tools/`**：
  - `merge_hsnw_dlc.py`：确定性符号级合并器（HSNW + DLC → `module_system/`，输出 `merge_report.json`）。
  - `verify_unified_build.py`：全量编译零错误检查 + 全局变量冻结校验 + Warband 1.174 移植不变量与水景防溺水守卫审计（输出 `verify_build_report.json`）。
  - `build_unified_mod.py`：资产硬链、`.sco` 分流、68 份 CSV 合并归一化、多语种字体隔离、`module.ini` 与 GLSL 着色器打包器（输出 `unified_mod_build_report.json`）。
  - `blackbox_validate_unified.py`：独立黑盒 33 项全量验收器（输出 `blackbox_unified_report.json`）。
  - `analyze_banners_a.py`：HSNW 与 DLC `Textures/banners_a.dds` DXT1 像素/色块及 BRF 引用对比分析工具（输出 `banners_a_analysis.json`）。

---

## 2. `build.sh` 用法

```bash
# 在工作区根目录或 unified_module_system/ 下均可执行
bash unified_module_system/build.sh            # 默认等同 --all，依次执行全部 5 步
bash unified_module_system/build.sh --all      # 完整流水线：merge -> compile -> verify -> pack -> blackbox
bash unified_module_system/build.sh --merge    # 仅执行 Step 1: tools/merge_hsnw_dlc.py
bash unified_module_system/build.sh --compile  # 仅执行 Step 2: module_system/process_all.py --export-dir _build_out
bash unified_module_system/build.sh --verify   # 仅执行 Step 3: tools/verify_unified_build.py
bash unified_module_system/build.sh --pack     # 仅执行 Step 4: tools/build_unified_mod.py
bash unified_module_system/build.sh --blackbox # 仅执行 Step 5: tools/blackbox_validate_unified.py
bash unified_module_system/build.sh --help     # 查看帮助信息
```

全流程通过时：
- Step 3 输出 `ALL PASS`（`0` 编译错误、全局变量前缀精确冻结、移植不变量与水景守卫全通过）；
- Step 5 输出 `33/33 PASS, 0 FAILED`。

---

## 3. 合并核心规则

### 3.1 冻结 HSNW 前 7,668 个全局变量
- `module_system/variables.txt` 严格冻结 `hsnw_module_system/module_system/variables.txt` 的前 **7,668** 个全局变量及其原始顺序（0 索引漂移，保障单人存档二进制布局兼容）。
- DLC 独有的 **104** 个全局变量统一追加在末尾，合并后共 **7,772** 个全局变量。

### 3.2 5 处融合脚本（`module_scripts.py`）
除纯单人脚本取 HSNW、纯联机共享脚本取 DLC v1048、DLC 独有脚本追加末尾外，以下 5 个单/联机共用脚本采用源码级定点融合：

| 脚本名 | 融合策略 |
| :--- | :--- |
| **`game_get_item_extra_text`** | 以 DLC v1048 为基底（保留联机耐久/等级/践踏/交易/酒类提示及单人锻造/玉石逻辑），恢复 HSNW 单人专属 `itm_mask_of_xia` 与 `itm_bf_mount_east..itm_bf_mount_center` 提示块。 |
| **`replace_scene_items_with_spawn_items_before_ms`** | 循环上界由 `1000` 更新为合并后物品总数 `1024`，覆盖追加的 24 件 DLC 联机物品。 |
| **`replace_scene_items_with_spawn_items_after_ms`** | 循环上界由 `1000` 更新为合并后物品总数 `1024`。 |
| **`totle_weight_remew_for_sprint`** | 双分支融合：`game_in_multiplayer_mode` 走 DLC 的 `trp_player` slot 674 与模式 6 扣减逻辑；单人分支走 HSNW 的 `agent_slot 132`。 |
| **`agent_underwater_check`** | 以 DLC 为基底（保留 `spr_mp_terrain_swamp` 沼泽伤害与马匹伤害），并与 `dive_soldier`、`dive_player` 一同按合并后场景表重算全部 **8 组水景区间（58 个水景场景）** 的旱地防溺水守卫。 |

### 3.3 1,289 个 `.sco` 场景文件分流
`build_unified_mod.py` 对 `SceneObj/*.sco` 执行确定性分流合并（总计 **1,289** 个 `.sco`）：
- **1,243 个 HSNW 独有场景**：取自 HSNW；
- **25 个 DLC 独有场景**：取自 DLC；
- **10 个双方完全一致的共享场景**：取自 HSNW；
- **5 个有差异的单人/随机共享场景**（`scn_changan_digong.sco`、`scn_hx_city_1_center.sco`、`scn_hx_town_90_center.sco`、`scn_random_scene_steppe_2.sco`、`scn_random_scene_steppe_2_river.sco`）：取自 HSNW；
- **6 个有差异的联机共享场景**（`scn_mp_battle_scene_2.sco`、`scn_mp_battle_scene_3.sco`、`scn_mp_liling.sco`、`scn_mp_migong.sco`、`scn_mp_taolinsai.sco`、`scn_mp_xiyuduhufu.sco`）：取自 DLC。

### 3.4 `banners_a.dds` 说明
- 打包默认选用 **HSNW** 的 `Textures/banners_a.dds`（`1024x1024 DXT1`，`699,192` 字节，SHA256 前缀 `d82c4d74422001aa`），以确保单人战役阵营与领主旗帜视觉一致。
- DLC 对应的 `Modules/DLC Online Mod/Textures/banners_a.dds`（SHA256 前缀 `a7bb981da169e491`）仅在部分格子存在配色差异；如需复核两版逐格 RGB 差异与 BRF 引用情况，可运行 `python3 -B unified_module_system/tools/analyze_banners_a.py` 查看 `banners_a_analysis.json`。

---

## 4. 部署到 Warband `Modules/` 与切换 `linux_full` 着色器

### 4.1 部署到 Warband `Modules/`
方式 A：直接使用打包脚本输出至 Warband `Modules/` 目录（重资产采用硬链，文本与配置写隔离，不污染源目录）：

```bash
python3 -B unified_module_system/tools/build_unified_mod.py \
  --dst "../Mount Blade Warband/game/Modules/GloriaSinica_Unified" \
  --force
```

方式 B：如已完成 `build.sh` 打包，可将 `GloriaSinica_Unified/` 完整复制至 Warband `Modules/`（建议对文本/配置保持独立拷贝，避免与源目录共享可写文件硬链）：

```bash
rm -rf "../Mount Blade Warband/game/Modules/GloriaSinica_Unified"
cp -a unified_module_system/GloriaSinica_Unified \
  "../Mount Blade Warband/game/Modules/GloriaSinica_Unified"
```

### 4.2 切换 Linux 原生 `linux_full` 着色器配置
打包产物默认采用 `wse2` 着色器配置。在 Linux 原生 Warband 1.174 客户端运行前，进入已部署的 Mod 目录切换为 `linux_full`（首次切换会自动将原始 BRF 备份至 `_wse2_orig_brf/`，且绝不修改源 `CommonRes/`）：

```bash
cd "../Mount Blade Warband/game/Modules/GloriaSinica_Unified"
python3 switch_shader_profile.py linux_full
```

如需切回默认 WSE2 配置：

```bash
cd "../Mount Blade Warband/game/Modules/GloriaSinica_Unified"
python3 switch_shader_profile.py wse2
```
