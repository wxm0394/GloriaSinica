---
name: warband-engine-decoupling-sop
description: 将基于 Mount & Blade: Warband 魔改引擎的独立游戏（如《戎马丹心：汉匈决战》）零污染解耦为标准 Warband 1.174 Mod（支持原生 Linux OpenGL 与 WSE2 双配置）的完整工程标准作业程序（SOP）。涵盖 PE32/ELF64 指令表逆向对比、字节码解混淆与私有 Opcode 切片/Shim/虚拟 Slot 补齐、零宿主污染双 Mod 硬链接资产隔离、CSV 转码与配置修补、场景防呆守卫、DX9 FXO 反编译转 Mod 级 Linux GLSL 着色器，以及黑盒自动化验收。
---

# Warband 魔改独立游戏引擎解耦 → 标准 Warband 1.174 Mod 工程操作手册（SOP）

本手册沉淀自《戎马丹心：汉匈决战》（HSNW v2.725 + DLC Online Mod v1048）从魔改 Windows 独立客户端零污染移植为标准 Mount & Blade: Warband 1.174 双 Mod（`GloriaSinica_HSNW` 与 `GloriaSinica_DLC`，同时兼容原生 Linux OpenGL `mb_warband_linux` 与 Windows/Wine `WSE2`）的完整工程实践。所有流程、坐标与数据均来自 `warband_mod_port/` 工具链实测。

---

## 1. 适用边界与铁律（Hard Constraints）

### 1.1 适用场景
- 目标作品基于 Warband 引擎魔改打包为独立 `.exe`（自定义 `CommonRes/`、`Textures/`、`Sounds/`、`music/`、私有 Opcode、控制流混淆、自定义 DX9 `.fxo` 着色器）。
- 移植目标是将其封装为**标准 Warband 1.174 独立 Mod 目录**（`<Warband>/Modules/<ModName>/`），不依赖魔改 `.exe`，可在原生 Linux OpenGL 与 WSE2 间无损切换。

### 1.2 四条不可逾越的工程铁律
1. **宿主零污染与路径围栏**：严禁修改宿主 Warband 根目录的任何文件（`CommonRes/`、`Data/`、`Textures/`、`GLShaders/`、二进制本体）。构建脚本必须通过 `assert_confined_to_mods()`（`warband_mod_port/build_dual_mods.py:2082-2093`）对每次 `mkdir` / `link` / `write` 执行 `Path.resolve()` 围栏断言，仅允许写入目标 Mod 目录树。
2. **显式股票 BRF 白名单（绝不信任宿主 `CommonRes/`）**：宿主 `CommonRes/` 可能已被历史 Mod 污染，禁止通过“与宿主文件比对是否存在”来筛选 BRF。必须维护显式未改原版白名单 `STOCK_COMMONRES_STEMS_LOWER`（`build_dual_mods.py:1297-1368`）与强制打包清单 `MODIFIED_15_BRFS`（`build_dual_mods.py:1372-1388`）。
3. **源目录严格只读 + 写时断硬链**：
   - 重资产（BRF、DDS、OGG/MP3、SCO、FXO）通过 `AssetLinker`（`build_dual_mods.py:2149-2190`）同盘 `os.link()` 零拷贝共享 inode；若跨文件系统触发 `errno.EXDEV`，自动回退为“首次 `shutil.copy2` 至主 Mod + `copied_cache[src]` 同盘硬链至副 Mod”。本项目实测：7,731 个源硬链，双 Mod 逻辑总大小 **3591.3 MB**，去重实际占盘 **1887.7 MB**，节省 **1703.6 MB**。
   - 所有可写文件（`module.ini`、`music.txt`、`sounds.txt`、10 个字节码 `.txt`、全部 `languages/*/*.csv`、补丁后的 BRF）必须保证 `st_nlink == 1`（先 `unlink` 再写入，或 `mkstemp + os.replace` 原子替换），绝不原地覆写共享 inode。
4. **核心着色器保护**：绝不修改 `core_shaders.brf` 与 `core_materials.brf`（`PROTECTED_BRFS`）；`module.ini` 必须始终保留 `load_resource = core_shaders`（严禁改成 `load_mod_resource`）。

---

## 2. Phase 1：引擎二进制差异逆向（PE32 vs Linux ELF64）

在动任何字节码前，必须先通过静态反汇编确定魔改引擎与标准 Warband 1.174 的精确指令差集，杜绝“盲猜删指令”。

### 2.1 Opcode 分发跳转表定位与全量差集比对
Warband 脚本虚拟机（RGL VM）的核心分发函数在 `op >= 30` 处使用连续跳转表：
- **魔改 PE32 引擎（`HanXiongnuWars.exe`）**：跳转表基址 `0x535d88`，索引公式 `*(uint32_t*)(0x535d88 + (op - 30) * 4)`，覆盖范围 `30..2767`。
- **标准 Linux ELF64 引擎（`mb_warband_linux`）**：`Operation::run` 入口 `0x101f380`，跳转表基址 `0x1429aa0`，索引公式 `*(uint64_t*)(0x1429aa0 + (op - 30) * 8)`（或相对跳转偏移），覆盖 `30..2767`。

**通用比对脚本思路**：
1. 分别解析 PE32 与 ELF64 跳转表中指向 `default`（未实现/报错分支）的槽位。
2. 计算集合差 `PE_IMPLEMENTED - ELF_IMPLEMENTED`，得到魔改引擎独占私有 Opcode 清单。
3. 同时检查 `0..29` 控制流区段的 `case` 分支映射，识别控制流混淆置换（本项目实测 `6 <-> 12`、`7 <-> 11`）。

### 2.2 本项目 8 条 PE 独占私有 Opcode 逆向定性与处置矩阵

对每条 PE 独占指令必须完成两件事：① 在 PE32 中追到其写入的内存偏移与全部读 XREF；② 用 `audit_private_opcodes.py` 切片确认脚本上下文的数据流副作用。

| Opcode | 命中 (HSNW / DLC) | PE32 引擎底层语义与读 XREF 实锤 | 处置策略 | 关键红线说明 |
| :--- | :---: | :--- | :--- | :--- |
| `617` | 49 / 48 | 写 `agent+0x719` 标志位；全二进制仅 2 处读 XREF，用于屏蔽鹿/虎等自定义坐骑的马鸣音效（声效 ID `0x61` / `0x6c`） | `standard` 模式安全剔除 | 纯音效降级，不影响坐骑 AI 或战斗数值 |
| `1032` | 0 / 0 | 引擎保留私有槽位，Mod 字节码零调用 | 防御性保留在 `PRIVATE_OPCODES` | 无需处理 |
| `1102` | 3 / 3 | 切换红字脚本报错显示开关（`scripts.txt` 1 处，`menus.txt` 2 处） | `standard` 模式安全剔除 | 仅影响营地开关菜单项，无数据流依赖 |
| `1497` | 4 / 4 | 覆写 `Troop+0x2c4`（自由武器熟练度点数池） | `standard` 模式安全剔除 | **严禁注入负向 `troop_raise_*`**！原脚本在调用前已用 `1520/1521/1523` 完成属性/技能/熟练度清零 |
| `1498` | 4 / 4 | 覆写 `Troop+0x2bc`（自由属性点数池） | `standard` 模式安全剔除 | 同上，切勿重复扣减 |
| `1499` | 4 / 4 | 覆写 `Troop+0x2c0`（自由技能点数池） | `standard` 模式安全剔除 | 同上，切勿重复扣减 |
| `1500` | 6 / 6 | `troop_set_level`：直接写 `Troop+0x2c8` 等级字段（`conversation.txt` 2、`scripts.txt` 3、`presentations.txt` 1） | **强制双轨 Shim + 虚拟等级 Slot 790** | 禁止裸删！裸删会破坏 NPC 离队成长、自建兵种定级与封将继承 |
| `2502` | 15 / 15 | 写 `cur_game+0x198e0`；全二进制仅控制 F1-F3 黄旗落点 UI（`0x5affa5`）与战场队伍面板（`0x5d3e19`），**不控制 C++ 战场 AI** | `standard` 模式安全剔除 | 野战 AI 逻辑全部在模块脚本中，剔除仅影响辅助 UI 开关 |

---

## 3. Phase 2：资产兼容性预扫描与双 Mod 隔离构建管线

### 3.1 只读预扫描（`scan_compat.py`）
在构建前必须运行只读扫描器生成 `warband_mod_port/compat_scan_report.json`（由 `build_dual_mods.py:load_compat_metadata()` `L2111-2147` 自动消费）：
```bash
python3 warband_mod_port/scan_compat.py
```
5 步扫描内容：
1. **BRF Shader 段扫描**：全扫 235 个 `CommonRes/*.brf`（0 对齐错误），识别 `core_shaders.brf`（139 条）与自定义 `1hx_shader.brf`（4 条）。
2. **Material → Shader 引用分类**：解析 1,824 个材质，识别 4 个自定义 `1hx` 着色器与 6 个 OpenGL 敏感的 `*_Instanced` 着色器（分布在 7 个非 `core_*` BRF）。
3. **15 个魔改原版 BRF 结构解剖 + `mp_itmes.brf` 哈希比对**：确认需强制打入 Mod 的覆盖清单。
4. **`mb_2a.fxo` / `mb_2b.fxo` 差异与 technique 提取**：定位需要移植到 Linux GLSL 的自定义 technique。
5. **多语言 CSV 编码审计**：精确识别 `GB18030` / `Big5` / `CP1251` 遗留编码文件，输出 `transcode_needed_files` 提示表。

### 3.2 双 Mod 构建管线（`build_dual_mods.py`）
核心 CLI 参数（`build_dual_mods.py:2997-3060`）：
- `--dry-run`：零外部写入，输出 `warband_mod_port/build_plan_preview.json`。
- `--force`：清空并重建目标 Mod 目录。
- `--verify-only`：仅对已构建目录执行内置静态自检。
- `--shader-profile {wse2,linux_1hx,linux_full}`（默认 `wse2`）。
- `--opcode-mode {standard,deobf_only,raw}`（默认 `standard`）。
- `--default-font {cns,cnt,en,ru}`（默认 `cns`）。

### 3.3 资产筛选、去重与配置修补规范

1. **BRF 筛选与 Linux 大小写修复（`select_mod_brfs`, `L2216-2242`）**：
   - `MODIFIED_15_BRFS`（15 个强制纳入）：`core_materials.brf`、`core_pictures.brf`、`core_textures.brf`、`core_ui_meshes.brf`、`materials.brf`、`textures.brf`、`meshes_face_gen.brf`、`ani_attacks.brf`、`ani_crouch_down.brf`、`arena.brf`、`ccoop_extra_ui_meshes.brf`、`dart.brf`、`gauntlets_new.brf`、`instruments.brf`、`map_icons_b.brf`。
   - `SKIP_BRFS_LOWER`（5 个未加载/冗余剔除）：`ani_stand_guardsman.brf`、`pilot_scenes3.brf`、`rock.brf`、`uni_lord_stand.brf`、`reference.brf`。
   - `BRF_RENAME_MAP_LOWER`（`L1430-1432`）：`pilot_Testtree.brf` → `pilot_testtree.brf`（解决 Linux 区分大小写导致的模型加载失败）。
   - `mp_itmes.brf`（776,822 字节）：强制从源 `CommonRes/` 纳入，不参与原版相同判断。
   - 最终产出：**198** 个 `load_mod_resource` + **33** 个 `load_resource`（跳过 37 个原版/冗余 BRF）。

2. **`module.ini` 修补（`patch_module_ini`, `L2270-2360`）**：
   - 以 `utf-8-sig` 读取并输出无 BOM UTF-8。
   - 注释掉非标指令 `NONSTANDARD_INI_DIRECTIVES = {"version_no", "version_no_string"}`（防止标准 Warband 1.174 解析报错）。
   - 强制设置：`compatible_with_warband = 1`、`scan_module_textures = 1`、`scan_module_sounds = 1`、`disable_moveable_flag_optimization = 1`、`reduce_texture_loader_memory_usage = 0`（防止 Linux 下动态卸载纹理引发黑贴图/崩溃）。
   - 去重 `DUPLICATE_INI_STEMS_LOWER`（`gao_armors_central_asia`、`gao_weapons_central_asia`、`1yf_shields`，每 Mod 去重 3 行）。
   - 保留 `load_resource = core_shaders`。

3. **音频与音乐修补（`patch_music_txt` `L2362-2408`、`patch_sounds_txt` `L2410-2435`）**：
   - 排除 `SKIP_SOUNDS_LOWER`（13 项，含 5 个 DLC 遗留无引用音频 `cart_moving.mp3`、`effect_12.mp3`、`effect_14.mp3`、`fangun_h.mp3`、`fangun_l.wav`）与 `SKIP_MUSIC_LOWER`（4 项 + 全部 `.wav` 后缀）。
   - `music.txt`：为模块内曲目（`retreat_01.mp3`、`win.ogg`）双标志列按位或 `MTF_MODULE_TRACK = 0x10000000`（268435456），修正 `wind_loop.mp3` → `wind_loop.ogg`；容忍 4 个源盘缺失占位曲目 `KNOWN_MISSING_MUSIC`（保留曲目索引不偏移，HSNW 103 首 / DLC 82 首）。
   - `sounds.txt`：替换 `win3.ogg` → `win3.mp3`；硬链别名 `milu_dead1.ogg` → `Sounds/milu_dead2.ogg`；DLC 独占 `quest_cancelled2.ogg` 与 `Textures/banners_a.dds` 独立覆盖；静检容忍 14 个原版遗留 `KNOWN_MISSING_SOUNDS`（`L1446-1461`）。

4. **CSV 编码治理与多语言字库隔离（`L2440-2536`, `L2749-2766`）**：
   - `decode_csv_bytes()` 结合 `compat_scan_report.json` 提示按语言优先级严格解码（`cnt`: `big5/cp950/gb18030`；`cns`: `gb18030/big5`；`ru`: `cp1251`），输出无 BOM UTF-8，**零 `U+FFFD` 容忍**（检出即抛 `ValueError`）。实测：HSNW 68 CSV（3 转码 / 40 去 BOM），DLC 68 CSV（6 转码 / 29 去 BOM）。
   - `hints.csv` 粘连行拆分：使用 `HINTS_GLUED_RE = re.compile(r"[ \t]*\t\d+\t\+\t(?=hint_\d+\|)")` 修复 `\t10\t+\thint_10|` 粘连行（HSNW 2 处修复）。
   - 多语言字库隔离：在 `<Mod>/Data/languages/{cns,cnt,ru}/font_data.xml` 与 `<Mod>/Textures/languages/{cns,cnt,ru}/font.dds` 全量硬链，并将默认语言（`cns`，`font_data.xml` 精确 513,713 字节）硬链至 `<Mod>/Data/font_data.xml` 与 `<Mod>/Textures/font.dds`，宿主 `Data/` 与 `Textures/` 零改动。

---

## 4. Phase 3：字节码解混淆、私有指令切片审计与功能补齐

### 4.1 10 个字节码文件的严格文法解析与无损回写
覆盖全部 10 个包含语句块的字节码文件（`BYTECODE_FILES`, `L86-97`）：`scripts.txt`、`mission_templates.txt`、`triggers.txt`、`simple_triggers.txt`、`menus.txt`、`conversation.txt`、`presentations.txt`、`item_kinds1.txt`、`scene_props.txt`、`tableau_materials.txt`。

- **核心设计**：严禁使用正则全文替换整数（极易误改旗帜位、坐标、物品 ID）。必须为每个文件编写确定性 Token 流文法解析器（`PARSERS`, `L366-757`），记录每个语句块的字节起止偏移，以原始 `bytes` 单次切片拼接回写（绝不经 `utf-8` 编解码污染非 ASCII 字节）。
- **`item_kinds1.txt` 踩坑要点**：`itm_no_item`（`INVALID_ITEM`）及带多个网格/阵营变体的物品行字段数不固定，`_parse_item_kinds()`（`L620-691`）采用**行感知 Token 流解析**，精确跳过物品定义行与阵营掩码行，再解析触发器语句块。

### 4.2 控制流解混淆与私有指令安全剔除
- **控制流置换还原**：`OPCODE_REMAP = {6: 12, 7: 11, 11: 6, 12: 7}`（`try_for_range` ↔ `try_for_agents`，`try_for_range_backwards` ↔ `try_for_parties`），变换时保留高 4 位修饰符 `MOD_MASK = ~0x0fffffff`。
- **回环参数防呆校验（`verify_bytecode_file`, `L842-892`）**：转换后立即重解析并断言：
  - `op == 6`（`try_for_range`）：`argc >= 3`
  - `op == 7`（`try_for_range_backwards`）：`argc >= 3`
  - `op == 11`（`try_for_parties`）：`argc == 1`
  - `op == 12`（`try_for_agents`）：`argc in (1, 3)`
- **私有指令剔除前置安全守卫（`L291-303`）**：仅当 `mod_bits == 0` 且前一条保留指令不含 `THIS_OR_NEXT_FLAG (0x40000000)` 时才允许剥离，否则立即抛 `RuntimeError` 中断构建。
- **审计先行**：使用 `warband_mod_port/audit_private_opcodes.py` 对源目录进行全量前后文切片、未初始化寄存器读取与条件块分析（输出 `private_opcode_slice_audit.md`），HSNW 共 85 命中（6 Shim + 79 剔除）、DLC 共 84 命中（6 Shim + 78 剔除）。

### 4.3 `PRIVATE_OP_1500` 双轨补偿方案（英雄 + 非英雄自建兵种）

标准 Warband 1.174 无 `troop_set_level (1500)` 指令，且原生 `add_xp_to_troop (1062)` 仅对**英雄**（`tf_hero`）生效，对非英雄兵种无效。本项目采用**双轨字节码 Shim + 虚拟等级 Slot** 彻底补齐：

1. **英雄轨（`_build_op1500_levelup_shim`, `L164-207`）**：
   - 先用 `troop_is_hero (1507)` 与 `gt(target_lv, cur_lv)` 守卫。
   - 使用 250 步 `try_for_range(0, 250)` 循环，每步按 `xp_step = max(250, cur_lv * cur_lv * 25)` 调用 `add_xp_to_troop (1062)`，直至 `store_character_level (2171)` 达到目标等级。
   - **静音态继承红线**：追踪当前语句块最近的 `set_show_messages (1107)` 状态（`already_muted`）。若外层已静音（如 `conversation.txt` 的 `dialog[878]` 将 `trp_npc11` 升至 38 级），Shim 内部**绝不**发射 `1107 1` 提前取消静音。

2. **非英雄自建兵种轨（`SLOT_HX_VIRTUAL_LEVEL = 790`）**：
   - **槽位防冲突**：先全量扫描模块中所有 `troop_get_slot`/`troop_set_slot` 字面槽位号（全库最大为 `753`），选用零冲突槽位 `SLOT_HX_VIRTUAL_LEVEL = 790`（`L82`）。
   - **动态兵种范围提取**：`extract_custom_troop_range()`（`L140-161`）从 `troops.txt` 解析 `trp_hx_custom_toop1..trp_hx_custom_toop_traning_end` 连续区间（HSNW `[2776, 2802)`，DLC `[2783, 2809)`）。
   - **写入端（6 处/Mod）**：在 `OP_1500` Shim 头部注入：
     ```text
     (try_begin),
       (is_between, <troop_arg>, trp_hx_custom_toop1, trp_hx_custom_toop_traning_end+1),
       (troop_set_slot, <troop_arg>, 790, <target_lv_arg>),
     (try_end),
     ```
   - **读取端自动挂钩（`_build_virtual_level_read_hook`, `L210-225`, `L307-338`）**：在全模块所有非玩家 `store_character_level (2171)` 后自动注入虚拟等级覆写（HSNW **157 处** / DLC **159 处**，覆盖 `game_get_troop_wage`、`game_get_upgrade_xp`、`game_get_upgrade_cost`、`add_warlord`、`custom_troop_order_button` 等核心经济与封将脚本）；当目标寄存器与兵种寄存器别名冲突（`dst_arg == trp_arg`）时，自动分配临时局部变量备份 `trp_arg`。
   - **备份归档继承（`apply_custom_troop_slot_copy_to_scripts_bytes`, `L1184-1275`）**：在 `custom_troop_order_button` 将自建兵模板 `slot 534` 复制到训练归档兵种 `trp_hx_custom_toop_traning*` 时，同步复制 `slot 790`（每 Mod 1 处）。

---

## 5. Phase 4：运行时逻辑 Bug 诊断与字节码热修范式（以旱地溺水为例）

### 5.1 根因定位模式
移植到标准引擎后，部分旱地城镇（如万延、长安城中心）出现角色莫名溺水掉血。反汇编 `scripts.txt` 发现：`dive_soldier`、`dive_player` 与 `agent_underwater_check` 仅判断 `position_get_z <= -1.95m`（地形低洼即触发），未校验当前场景是否存在水体。

### 5.2 动态白名单守卫构造（`L925-1181`）
1. **动态解析水景区间**：`extract_water_scene_ranges(scenes_txt_path, threshold=-50.0)`（`L925-956`）解析 `scenes.txt` 第 10 列 `water_level`，筛选 `water_level > -50.0` 的场景索引（断言任何 `*_center` 城镇中心均不得命中），并合并为紧凑的 `[lo, hi)` 半开区间：
   - **HSNW**：50 个水景 → 6 个区间 `[[0,1], [3,41], [1504,1508], [1571,1576], [1583,1584], [1600,1601]]`（+7 语句/脚本）。
   - **DLC**：58 个水景 → 8 个区间 `[[0,1], [3,41], [1504,1508], [1571,1576], [1584,1586], [1600,1603], [1604,1608], [1610,1611]]`（+9 语句/脚本）。
2. **生成短路条件链**：`build_water_guard_stmts()`（`L970-996`）分配空闲局部变量（`max_local + 1`），生成 `store_current_scene (2211)` + `this_or_next (0x40000000)` 串联的 `eq (31)`（单场景）与 `is_between (33)`（多场景区间）。

### 5.3 三条血泪防呆红线（`_inject_script_water_guard`, `L1037-1102`）
- **保留 `dive_soldier` 铁蒺藜陷阱块（`op 1810`）**：绝不能把守卫直接插在脚本第 0 行，否则会连带屏蔽旱地铁蒺藜伤害！必须定位含 `scene_prop_get_num_instances (1810)` 的 `try_begin` 块和 `position_get_z (728)`，仅将守卫包裹在铁蒺藜块之前的溺水判定区段内。
- **保留 `dive_player` 尾部火油/护甲块（`op 2703` / `1810`）**：仅将守卫插入首行 `try_begin` 内部（`stmt[1]`），使其在 `try_end` 处优雅退出溺水判定，绝不阻断后续火油燃烧与护甲逻辑。
- **兼容 `agent_underwater_check` 原版尾部未闭合深度**：原版 `agent_underwater_check` 末尾自带 `depth == 1` 未闭合 `try_begin`。注入点选在首部 `store_script_param* (21/22/23)` 之后，校验器 `_validate_block_nesting()` 需对该脚本启用 `allow_unclosed_tail=True`（严禁出现负深度或新增失衡）。

---

## 6. Phase 5：Windows DX9 自定义 Shader → 原生 Linux OpenGL GLSL 完整移植

### 6.1 原生 Linux 引擎着色器加载机制逆向
反汇编 `mb_warband_linux` 的 `rglOpenGL_effect::load_techniques_xml`（地址 **`0xe52a70`**）：
- 当 `type == 3` 时，引擎会在加载完宿主 `GLShaders/` 后，**增量加载** `<Mod>/GLShaders/techniques.xml`，并从 `<Mod>/GLShadersOptimized/` 编译对应的 `vs_<technique>.glsl` 与 `fs_<technique>.glsl`。
- 原生 OpenGL 渲染器已内置绑定 `uniform float time_var;`，可直接驱动时间相关的顶点波浪与 UV 滚动，无需改动宿主任何着色器文件。

### 6.2 D3DX9 `.fxo` 反编译与 4 套自定义着色器精确 GLSL 还原
Windows 独立客户端的 `mb_2a.fxo` 为 D3DX9 二进制效应文件（魔数 `0xFEFF0901`，参数偏移基准 `base = 8 + off0`），内含 SM2.0 顶点/像素着色器字节码及 `PRES`（`CTAB`/`CLIT`/`FXLC`）预着色器常量表达式。反编译提取出 4 套核心数学模型（其中风力系数 `feng = 0.5`，所有 `pow()` 底数必须加 `max(..., vec3(0.0))` 防止 OpenGL 驱动对负值产生 `NaN` 黑块，`build_dual_mods.py:1483-1722`）：

```glsl
// 1. waterfall_shader (UV 垂直滚动)
vec3 vPos = inPosition;
Tex0 = vec2(inTexCoord.x, (inTexCoord.y - (0.15 * time_var)));

// 2. half_banner_shader (半旗波浪，feng = 0.5)
vec3 vPos = inPosition;
float wave_hx = abs((sin((vPos.x + (1.014 * time_var))) + cos(((vPos.z * 0.2) + (1.413 * time_var)))));
vPos.y = (vPos.y + ((0.5 * wave_hx) * vPos.z));
vPos.z = (vPos.z + (((0.06666667 * vPos.z) * vPos.z) * (wave_hx * wave_hx)));

// 3. banner_shader (大旗波浪，feng = 0.5)
vec3 vPos = inPosition;
float xy_hx = (vPos.x + vPos.y);
float wave_hx = (cos((xy_hx + (2.413 * time_var))) + sin((xy_hx + (2.014 * time_var))));
float new_x_hx = (vPos.x - ((0.1 * vPos.x) * (wave_hx * wave_hx)));
float new_y_hx = (vPos.y - (new_x_hx * ((0.5 * wave_hx) + 0.4)));
float new_z_hx = (vPos.z + ((0.5 * vPos.x) * wave_hx));
vPos = vec3(new_x_hx, new_y_hx, new_z_hx);

// 4. banner_shader_narrow (窄旗摆动，feng = 0.5)
vec3 vPos = inPosition;
float xy_hx = (vPos.x + vPos.y);
float wave_hx = (cos((xy_hx + (2.413 * time_var))) + sin((xy_hx + (2.014 * time_var))));
float sway_hx = ((0.33333334 * sin(time_var)) + 0.4);
float tmp_x_hx = (vPos.x - ((0.1 * vPos.x) * (wave_hx * wave_hx)));
float new_x_hx = (tmp_x_hx - ((0.5 * tmp_x_hx) * sway_hx));
float new_y_hx = (vPos.y + (tmp_x_hx * sway_hx));
float new_z_hx = (vPos.z + ((0.5 * vPos.x) * wave_hx));
vPos = vec3(new_x_hx, new_y_hx, new_z_hx);
```

- **16 变体 / 32 文件矩阵（`write_linux_glshaders`, `L1725-1780`）**：4 个基础 technique × 4 变体后缀（`""`、`_SHDW`、`_ALPHATEST`、`_ALPHATESTSHDW`）= 16 个 `<technique>` 声明 + 32 个 `.glsl`（`vs_*.glsl` / `fs_*.glsl`）。
- **无头 EGL 1.5 真机 OpenGL 编译链接冒烟脚本**（无需启动图形界面即可验证驱动级语法/链接错误）：
```python
import ctypes
from pathlib import Path

egl = ctypes.CDLL("libEGL.so.1")
gl = ctypes.CDLL("libGL.so.1")

EGL_DEFAULT_DISPLAY = ctypes.c_void_p(0)
EGL_NO_SURFACE = ctypes.c_void_p(0)
EGL_NO_CONTEXT = ctypes.c_void_p(0)
EGL_OPENGL_API = 0x30A2
EGL_SURFACE_TYPE, EGL_PBUFFER_BIT = 0x3033, 0x0001
EGL_RENDERABLE_TYPE, EGL_OPENGL_BIT = 0x3040, 0x0008
EGL_NONE = 0x3038
GL_VERTEX_SHADER, GL_FRAGMENT_SHADER = 0x8B31, 0x8B30
GL_COMPILE_STATUS, GL_LINK_STATUS = 0x8B81, 0x8B82

egl.eglGetDisplay.restype = ctypes.c_void_p
egl.eglCreateContext.restype = ctypes.c_void_p
dpy = egl.eglGetDisplay(EGL_DEFAULT_DISPLAY)
assert egl.eglInitialize(dpy, None, None) and egl.eglBindAPI(EGL_OPENGL_API)
attribs = (ctypes.c_int * 5)(EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_BIT, EGL_NONE)
cfg, n_cfg = ctypes.c_void_p(), ctypes.c_int()
assert egl.eglChooseConfig(dpy, attribs, ctypes.byref(cfg), 1, ctypes.byref(n_cfg)) and n_cfg.value >= 1
ctx = egl.eglCreateContext(dpy, cfg, EGL_NO_CONTEXT, (ctypes.c_int * 1)(EGL_NONE))
assert ctx and egl.eglMakeCurrent(dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, ctx)

opt_dir = Path("GLShadersOptimized")
for vs_path in sorted(opt_dir.glob("vs_*.glsl")):
    fs_path = opt_dir / vs_path.name.replace("vs_", "fs_", 1)
    prog = gl.glCreateProgram()
    for stype, p in ((GL_VERTEX_SHADER, vs_path), (GL_FRAGMENT_SHADER, fs_path)):
        sh = gl.glCreateShader(stype)
        src = ctypes.c_char_p(p.read_bytes())
        gl.glShaderSource(sh, 1, ctypes.byref(src), None)
        gl.glCompileShader(sh)
        ok = ctypes.c_int()
        gl.glGetShaderiv(sh, GL_COMPILE_STATUS, ctypes.byref(ok))
        assert ok.value == 1, f"Compile failed: {p.name}"
        gl.glAttachShader(prog, sh)
    gl.glLinkProgram(prog)
    ok = ctypes.c_int()
    gl.glGetProgramiv(prog, GL_LINK_STATUS, ctypes.byref(ok))
    assert ok.value == 1, f"Link failed: {vs_path.name}"
print("EGL 1.5 GLSL smoke test passed.")
```

### 6.3 BRF 补丁血泪教训与三配置切换器（`switch_shader_profile.py`）
- **致命坑**：绝对不要对 `1hx_shader.brf` 执行盲字符串替换！`1hx_shader.brf` 中每个 shader 记录同时包含 `name` 字段（供材质 BRF 引用）和 `technique` 字段（供着色器管线查找）。盲替换会把 `name` 一起改掉，导致运行时报 12 条 `Error: Shader could not be found`。
- **结构化补丁**：`patch_shader_brf_techniques_only()`（`L1783-1835`）严格按 BRF 二进制结构解析 `shader` 块，**只修改 `technique` 字段**并保持 `name` 不变，最后校验末尾 7 字节 `\x03\x00\x00\x00end` 哨兵对齐。
- **三种 Profile（嵌入式 `switch_shader_profile.py`, `L1847-2080`）**：
  - `wse2`：从 `_wse2_orig_brf/` 用 `os.replace` 原子还原原始共享 inode 的 BRF，并清理空备份目录。
  - `linux_full`（**Linux 推荐**）：保持 `1hx_shader.brf` 原样不动（由 Mod 级 16 technique / 32 GLSL 驱动真机飘动旗帜与瀑布），仅对 7 个非 `core_*` 材质 BRF（`1yf_indo.brf`、`1yf_materials.brf`、`gao_materials.brf`、`materials.brf`、`mp_itmes.brf`、`peter_weapons_han.brf`、`pilot_scn_DG_04_Room.brf`）中的 6 种 `*_Instanced` 着色器共 **141 处**做长度前缀安全降级。
  - `linux_1hx`（静态兜底）：调用 `patch_shader_brf_techniques_only()` 将 `1hx_shader.brf` 的 4 个 technique 映射为 `diffuse` / `watermap_high`，不改动 `*_Instanced`。
- **原子硬链备份恢复**：备份用 `os.link(src, bak)` 保留源 inode；写入用 `mkstemp + os.replace` 自动断硬链为 `nlink == 1`（绝不污染源盘或另一 Mod）；切回 `wse2` 后 `os.replace(bak, dst)` 100% 恢复原始 `inode` 与 `nlink`。

---

## 7. Phase 6：独立黑盒自动化验收（99 Checks）

### 7.1 为何绝不能只信任 Builder 自检
Builder 的 `self_check` 与构建代码共享同一套假设与内存状态；若路径硬链写错、备份残留、或切换器破坏了源盘/对端 Mod，自检往往会漏报。必须使用完全独立的黑盒脚本 `warband_mod_port/blackbox_validate.py` 从文件系统重算 SHA256、inode、`st_nlink`、语句块嵌套深度与源盘 `mtime`。

### 7.2 命令行用法
```bash
python3 warband_mod_port/blackbox_validate.py \
  --source-dir "/path/to/Gloria Sinica Han Xiongnu Wars" \
  --warband-dir "<WARBAND_DIR>"
```

### 7.3 Check 2 ~ Check 11 全部 99 项黑盒校验清单

| Check 组 | 项数 | 核心验收维度（`blackbox_validate.py`） |
| :--- | :---: | :--- |
| **Check 2**（`L64-133`） | 2 | `2a` 独立配置/CSV 全部 `nlink==1`；`2b` 4 类重资产双 Mod 同 inode 且 `nlink>=2`（附 2c 原始 vs 去重占盘统计） |
| **Check 3**（`L135-184`） | 20 | 双 Mod 各 10 项：`module.ini` 无 BOM、`compatible_with_warband=1`、`module_name`、`load_resource = core_shaders`、无重复加载行、198 个 `load_mod_resource` 精确大小写存在、`pilot_testtree.brf` 小写存在、`mp_itmes.brf == 776822B`、5 个冗余 BRF 不存在、无未注释 `version_no`/`version_no_string` |
| **Check 4**（`L186-206`） | 4 | DLC `banners_a.dds` 等于源 DLC 且异于 HSNW；DLC `quest_cancelled2.ogg` 存在；5 个遗留无引用 DLC 音频不存在 |
| **Check 5**（`L208-236`） | 16 | 双 Mod 各 8 项：`milu_dead2==milu_dead1`、`sounds.txt` 含 `win3.mp3` 且无 `win3.ogg`、`retreat_01.mp3`/`win.ogg` 含 `0x10000000`、`wind_loop.ogg` 替换、曲目总数（HSNW=103/DLC=82）、`Music/` 无 `.wav` |
| **Check 6**（`L238-258`） | 6 | 双 Mod 各 3 项：`Data/font_data.xml` 513713B 等于源 `cns`、`Textures/font.dds` 等于源 `cns`、`languages/{cns,cnt,ru}` 字体齐全 |
| **Check 7**（`L260-300`） | 8 | 双 Mod 各 4 项：全部 CSV `non-UTF8=0`、`BOM=0`、`U+FFFD=0`、`cns/cnt` `hints.csv` 干净拆分 `hint_10|`（无 `\t10\t+\t`） |
| **Check 8**（`L302-408`） | 17 | 双 Mod GLShaders（16 technique / 32 `.glsl` + `uniform float time_var;`）2 项 + HSNW `switch_shader_profile.py` 往返实测 15 项（`linux_full` 6 项含对端 DLC 未受污染、`linux_1hx` 2 项、`wse2` 还原 7 项含 inode/nlink 还原、清理 `_wse2_orig_brf/`、源 `CommonRes` SHA256 与 `mtime` 不变） |
| **Check 9**（`L410-554`） | 12 | 双 Mod 各 6 项：10 个字节码文件 `nlink==1`、0 私有指令残留、0 解混淆参数违规、重映射计数 >0、`OP_1500` Shim == 6（conv 2/scripts 3/prsnt 1）、`dialog[878]` 保留外层 `set_show_messages(0)` |
| **Check 10**（`L556-679`） | 8 | 双 Mod 各 4 项：旱地城镇中心（万延/长安）被排除、水景（`river1`/`digong`）被纳入、3 个脚本守卫与嵌套深度合法、保留 `dive_player` 火油/护甲（`2703`/`1810`）与 `dive_soldier` 铁蒺藜（`1810`）块 |
| **Check 11**（`L681-775`） | 6 | 双 Mod 各 3 项：`OP_1500` 虚拟等级写入点 == 6、`store_character_level` 读取钩子 >= 150 且覆盖 5 个核心脚本、`custom_troop_order_button` 同步复制 `slot 790` 至 `_traning` |
| **合计** | **99** | **全绿（0 FAIL）方可放行** |

---

## 8. 完整里程碑演进与复现命令速查（Runbook）

### 8.1 关键工程里程碑
1. `f569aca`：建立只读扫描器 `scan_compat.py` 与 Route 2 双 Mod 硬链隔离构建骨架。
2. `3a692e0`：攻克 PE32 vs ELF64 指令表差集，落地 10 文件字节码解混淆（`6↔12, 7↔11`）与私有指令安全剥离。
3. `1e70bd7`：引入 `audit_private_opcodes.py` 全量上下文切片审计，补齐 `OP_1500` 英雄升级 Shim 与 `SLOT_HX_VIRTUAL_LEVEL = 790` 非英雄自建兵虚拟等级闭环。
4. `dc5988f`：定位并热修旱地溺水逻辑（`extract_water_scene_ranges` 动态白名单守卫），修复 `hints.csv` 粘连行与 `module.ini` 非标指令。
5. `2395bba`：反编译 D3DX9 `.fxo` 落地 Mod 级原生 Linux OpenGL 16 变体 / 32 `.glsl` 着色器与 `switch_shader_profile.py` 三配置原子切换，黑盒验收收敛至 99/99 PASS。

### 8.2 标准复现命令流
```bash
# Step 1: 只读兼容性预扫描（生成 compat_scan_report.json）
python3 warband_mod_port/scan_compat.py

# Step 2: 私有 Opcode 数据流切片审计（可选，首次移植新游戏必跑）
python3 warband_mod_port/audit_private_opcodes.py

# Step 3: 构建预演（零外部写入，输出 build_plan_preview.json）
python3 warband_mod_port/build_dual_mods.py --dry-run

# Step 4: 正式构建双 Mod（默认 wse2 配置，同盘零拷贝硬链）
python3 warband_mod_port/build_dual_mods.py \
  --warband-dir "<WARBAND_DIR>" \
  --force

# Step 5: 独立 99 项黑盒验收（必须 99/99 PASS）
python3 warband_mod_port/blackbox_validate.py \
  --warband-dir "<WARBAND_DIR>"

# Step 6: 切换为原生 Linux OpenGL 完整特效配置（保留自定义 GLSL + 降级 _Instanced）
python3 "<WARBAND_DIR>/Modules/GloriaSinica_HSNW/switch_shader_profile.py" linux_full
python3 "<WARBAND_DIR>/Modules/GloriaSinica_DLC/switch_shader_profile.py" linux_full

# （如需切回 Windows/Wine WSE2 原版共享 inode 状态）
python3 "<WARBAND_DIR>/Modules/GloriaSinica_HSNW/switch_shader_profile.py" wse2
```

---

## 9. 高危避坑清单（Anti-Patterns & Red Lines）

| 序号 | 致命反模式 | 后果 | 正确做法 |
| :---: | :--- | :--- | :--- |
| 1 | 对 BRF 做盲文本/正则替换或跳过长度前缀更新 | BRF 二进制偏移错位崩溃；改坏 `1hx_shader.brf` 的 `name` 字段报 12 条 `Shader could not be found` | 使用结构化解析 `patch_shader_brf_techniques_only()` 或 4 字节小端长度前缀替换，并强校验末尾 `\x03\x00\x00\x00end` 哨兵 |
| 2 | 原地覆写硬链接文件（如 `open(p, "wb")`）或用 `shutil.copy2` 备份硬链 | 原地写会同时污染源游戏目录与另一 Mod；`copy2` 备份无法在还原时恢复共享 inode | 备份用 `os.link(src, bak)`，写入用 `mkstemp + os.replace`（或先 `unlink` 再写），还原用 `os.replace(bak, dst)` |
| 3 | 为私有指令 `1497/1498/1499` 注入负向 `troop_raise_*` | 二次扣减导致角色属性/技能变成负数 | 逆向已实锤脚本在调用前已用 `1520/1521/1523` 清零，直接剔除 `1497-1499` 即可 |
| 4 | 用 `utf-8` 文本模式读写字节码 `.txt` 或在 `this_or_next` 后盲删私有指令 | 非法字节损坏或把下一条条件语句误吞进 `OR` 短路链 | 字节码全程 `bytes` 流单次偏移回写；剔除前强制断言 `mod_bits == 0` 且前一条无 `0x40000000` |
| 5 | `hints.csv` 仅做编码转 UTF-8 不查粘连行 | 载入提示界面出现 `\t10\t+\t` 乱码且丢失 `hint_10` | 配合 `HINTS_GLUED_RE` 拆行并纳入黑盒校验 |
| 6 | Linux 下忽略 BRF 大小写与 `reduce_texture_loader_memory_usage` | `pilot_Testtree.brf` 加载失败、大场景动态卸载纹理引发黑贴图/闪退 | 规范化小写文件名并强制 `reduce_texture_loader_memory_usage = 0`、`disable_moveable_flag_optimization = 1` |
| 7 | 将 `Data/` 覆盖文件直接写入宿主目录或未抽检覆盖差异 | 污染原版 Native 及其他 Mod，或遗漏 `flora_kinds.txt`/`ground_specs.txt`/`skyboxes.txt`/`skeleton_bodies.xml` 导致进战场崩溃 | 全部覆盖文件仅硬链至 `<Mod>/Data/`，并在实机冒烟中逐项抽检地图、植被、天空盒与骨骼碰撞体 |
| 8 | 忽略 GLSL `pow(x, y)` 负底数保护 | 部分 Mesa/NVIDIA OpenGL 驱动下旗帜与瀑布出现 `NaN` 黑色噪点 | 对所有 `pow()` 底数包一层 `max(..., vec3(0.0, 0.0, 0.0))` 并做无头 EGL 编译链接测试 |
