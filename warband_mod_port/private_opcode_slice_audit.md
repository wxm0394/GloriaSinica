# 《汉匈决战》私有 Opcode 全量上下文切片与数据流副作用审计报告

## 1. 审计总览与 HSNW vs DLC 统计矩阵
- **HSNW 命中总数**: `85`（预期 `85`，匹配=`True`）
- **DLC 命中总数**: `84`（预期 `84`，匹配=`True`）
- **标准战团 Opcode 字典加载数**: `1054`（已自动应用 `OPCODE_REMAP = {6:12, 7:11, 11:6, 12:7}` 还原真实控制流指令）
- **风险等级分布 (HSNW)**: `{'LOW': 3, 'CRITICAL': 20, 'MEDIUM': 46, 'HIGH': 16}`
- **风险等级分布 (DLC)**: `{'LOW': 3, 'CRITICAL': 20, 'MEDIUM': 45, 'HIGH': 16}`

| Opcode | HSNW | DLC | Argc 分布 | 参数类型签名 | 条件块命中 | 未初始化参数被读 | 隐式 reg0/s0/pos0 被读 | HSNW 风险分布 | DLC 风险分布 |
| :--- | :---: | :---: | :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| `617` | 49 | 48 | `{'2': 97}` | `arg0:['local', 'reg'], arg1:['immediate']` | 0 | 22 | 0 | `{'MEDIUM': 38, 'CRITICAL': 11}` | `{'MEDIUM': 37, 'CRITICAL': 11}` |
| `1032` | 0 | 0 | `{}` | `(0 args)` | 0 | 0 | 0 | `{}` | `{}` |
| `1102` | 3 | 3 | `{'1': 6}` | `arg0:['immediate']` | 0 | 0 | 0 | `{'LOW': 3}` | `{'LOW': 3}` |
| `1497` | 4 | 4 | `{'2': 8}` | `arg0:['global', 'local'], arg1:['immediate']` | 0 | 4 | 0 | `{'CRITICAL': 2, 'MEDIUM': 2}` | `{'CRITICAL': 2, 'MEDIUM': 2}` |
| `1498` | 4 | 4 | `{'2': 8}` | `arg0:['global', 'local'], arg1:['immediate']` | 0 | 4 | 0 | `{'CRITICAL': 2, 'MEDIUM': 2}` | `{'CRITICAL': 2, 'MEDIUM': 2}` |
| `1499` | 4 | 4 | `{'2': 8}` | `arg0:['global', 'local'], arg1:['immediate']` | 0 | 4 | 0 | `{'CRITICAL': 2, 'MEDIUM': 2}` | `{'CRITICAL': 2, 'MEDIUM': 2}` |
| `1500` | 6 | 6 | `{'2': 12}` | `arg0:['global', 'local', 'troop'], arg1:['local', 'immediate']` | 2 | 4 | 2 | `{'CRITICAL': 3, 'MEDIUM': 2, 'HIGH': 1}` | `{'CRITICAL': 3, 'MEDIUM': 2, 'HIGH': 1}` |
| `2502` | 15 | 15 | `{'1': 30}` | `arg0:['immediate']` | 0 | 0 | 8 | `{'HIGH': 15}` | `{'HIGH': 15}` |

## 2. 逐个私有 Opcode 深度剖析、上下文实锤与处置建议

### 2.617 `PRIVATE_OP_617` (HSNW=49, DLC=48)
- **Warband 编号邻域定位**: 紧邻 Warband 音频通道指令 `615 = store_last_sound_channel`、`616 = stop_sound_channel`（600-699 音频/音乐段末尾）
- **文件分布**: HSNW=`{'mission_templates.txt': 49}`, DLC=`{'mission_templates.txt': 48}`
- **HSNW vs DLC 容器差异**: 仅 HSNW=`['mission_templates.txt::mst_town_default']`, 仅 DLC=`[]`
- **参数签名**: argc=`{'2': 97}`, types=`[{'local': 75, 'reg': 22}, {'immediate': 97}]`
- **高频实参模式**: `(local::local0, immediate:1)`×75; `(reg:reg0, immediate:1)`×22
- **数据流/控制流统计**: 条件块内=`0`, 未初始化参数后续被读=`22`, 任意参数后续被读=`22`, 隐式 `reg0/s0/pos0` 后续被读=`0`
- **推断 C++ 引擎含义**: 大概率为专有音频通道/战场音效控制指令（如设置通道音量/循环/3D 衰减或停止指定声道），集中在 `mission_templates.txt` 战场触发器中。
- **自动化处置判定**: 【禁止裸删 / 需字节码 Shim 或 WSE2 映射】检出 22 处 CRITICAL（存在未初始化输出参数被消费或条件流依赖）。 若数据流审计显示 0 处未初始化寄存器被后续消费且不在条件块中，可在 `build_dual_mods.py` 中直接安全剥离（视觉/音频级无断流降级）；若存在条件或音频状态依赖，可在 WSE2 下评估映射至 WSE2 扩展音频指令或以 `stop_sound_channel` / 无副作用占位替换。

**典型切片 #1** (`HSNW` / `mission_templates.txt` / `mst_hunting` / `trigger[4](0.000000,0.000000,100000000.000000).conseq` / stmt `13/20` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['reg0'])`
- 后续参数读取: `+2:reg0->agent_set_slot; +3:reg0->agent_set_slot; +5:reg0->agent_set_slot`
```text
    [   3]   (get_player_agent_no, :local1)
    [   4]   (agent_get_position, pos47, :local1)
    [   5]   (store_random_in_range, :local2, 5000, 9000)
    [   6]   (position_move_y, pos47, :local2)
    [   7]   (set_spawn_position, pos47)
    [   8]   (spawn_horse, itm_yf_meihualu)
    [   9]   (agent_set_slot, reg0, 650, 0)
    [  10]   (agent_set_slot, reg0, 636, 0)
    [  11]   (store_agent_hit_points, :local3, reg0)
    [  12]   (agent_set_slot, reg0, 652, :local3)
>>> [  13]   (PRIVATE_OP_617, reg0, 1)
    [  14]   (set_show_messages, 0)
    [  15]   (agent_set_slot, reg0, 674, 0)
    [  16]   (agent_set_slot, reg0, 651, 0)
    [  17]   (set_show_messages, 1)
    [  18]   (agent_set_slot, reg0, 658, 0)
    [  19] (try_end)
```

**典型切片 #2** (`HSNW` / `mission_templates.txt` / `mst_hunting_hunting_mode` / `trigger[4](0.000000,0.000000,100000000.000000).conseq` / stmt `13/20` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['reg0'])`
- 后续参数读取: `+2:reg0->agent_set_slot; +3:reg0->agent_set_slot; +5:reg0->agent_set_slot`
```text
    [   3]   (get_player_agent_no, :local1)
    [   4]   (agent_get_position, pos47, :local1)
    [   5]   (store_random_in_range, :local2, 5000, 9000)
    [   6]   (position_move_y, pos47, :local2)
    [   7]   (set_spawn_position, pos47)
    [   8]   (spawn_horse, itm_yf_meihualu)
    [   9]   (agent_set_slot, reg0, 650, 0)
    [  10]   (agent_set_slot, reg0, 636, 0)
    [  11]   (store_agent_hit_points, :local3, reg0)
    [  12]   (agent_set_slot, reg0, 652, :local3)
>>> [  13]   (PRIVATE_OP_617, reg0, 1)
    [  14]   (set_show_messages, 0)
    [  15]   (agent_set_slot, reg0, 674, 0)
    [  16]   (agent_set_slot, reg0, 651, 0)
    [  17]   (set_show_messages, 1)
    [  18]   (agent_set_slot, reg0, 658, 0)
    [  19] (try_end)
```

**典型切片 #3** (`HSNW` / `mission_templates.txt` / `mst_hx_aux_1_forest` / `trigger[32](0.000000,0.100000,100000000.000000).conseq` / stmt `18/23` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['reg0'])`
- 后续参数读取: `+1:reg0->agent_set_slot; +2:reg0->agent_set_slot`
```text
    [   8] (try_end)
    [   9] (neg|ge, :local0, 1)
    [  10] (store_random_in_range, :local3, 0, 10)
    [  11] (ge, :local3, 7)
    [  12] (store_random_in_range, :local4, 22, 24)
    [  13] (entry_point_get_position, pos47, :local4)
    [  14] (set_spawn_position, pos47)
    [  15] (spawn_horse, itm_tiger_1)
    [  16] (store_agent_hit_points, :local5, reg0)
    [  17] (agent_set_slot, reg0, 652, :local5)
>>> [  18] (PRIVATE_OP_617, reg0, 1)
    [  19] (agent_set_slot, reg0, 674, 0)
    [  20] (agent_set_slot, reg0, 658, 0)
    [  21] (assign, $tiger_wound, 0)
    [  22] (assign, $found_baby_tiger, 0)
```

### 2.1032 `PRIVATE_OP_1032` (HSNW=0, DLC=0)
- **Warband 编号邻域定位**: 紧邻 `1030 = rest_for_hours`、`1031 = rest_for_hours_interactive`（1000-1099 大地图休整/事件段）
- **文件分布**: HSNW=`{}`, DLC=`{}`
- **HSNW vs DLC 容器差异**: 仅 HSNW=`[]`, 仅 DLC=`[]`
- **参数签名**: argc=`{}`, types=`[]`
- **数据流/控制流统计**: 条件块内=`0`, 未初始化参数后续被读=`0`, 任意参数后续被读=`0`, 隐式 `reg0/s0/pos0` 后续被读=`0`
- **推断 C++ 引擎含义**: 未在 HSNW 或 DLC 任何字节码文件中命中（0 次），属于引擎保留但 Mod 未调用的私有指令。
- **自动化处置判定**: 【无需处置】0 命中。 无需处理，保留在 `PRIVATE_OPCODES` 防御性清单中即可。

### 2.1102 `PRIVATE_OP_1102` (HSNW=3, DLC=3)
- **Warband 编号邻域定位**: 位于 `1100 = spawn_around_party` 与 `1103 = set_spawn_radius` 之间（1100-1107 部队刷出与消息提示段）
- **文件分布**: HSNW=`{'scripts.txt': 1, 'menus.txt': 2}`, DLC=`{'scripts.txt': 1, 'menus.txt': 2}`
- **HSNW vs DLC 容器差异**: 仅 HSNW=`[]`, 仅 DLC=`[]`
- **参数签名**: argc=`{'1': 6}`, types=`[{'immediate': 6}]`
- **高频实参模式**: `(immediate:1)`×4; `(immediate:0)`×2
- **数据流/控制流统计**: 条件块内=`0`, 未初始化参数后续被读=`0`, 任意参数后续被读=`0`, 隐式 `reg0/s0/pos0` 后续被读=`0`
- **推断 C++ 引擎含义**: 大地图部队生成/位置锚定或窗口提示相关私有指令，命中于 `menus.txt` 与 `scripts.txt`。
- **自动化处置判定**: 【可安全剥离（有损降级）】无 CRITICAL/HIGH 阻断项，裸删不破坏控制流与显式寄存器数据流。 结合下方切片核查是否写入 `reg0` 或修改生成点参数：若后续指令读取 `reg0`（新刷出部队 ID）或参数寄存器，裸删会导致部队引用失效，需在 `build_dual_mods.py` 中注入标准 `spawn_around_party` / `(assign, <dst>, 0)` 微补丁（shim）；若纯属辅助提示/开关则可安全剥离。

**典型切片 #1** (`HSNW` / `menus.txt` / `menu_camp_bf_switches` / `option[28]:mno_enable_error_messages.conseq` / stmt `0/1` / **LOW**):
```text
>>> [   0] (PRIVATE_OP_1102, 1)
```

**典型切片 #2** (`HSNW` / `scripts.txt` / `script_game_start` / `body` / stmt `142/2575` / **LOW**):
```text
    [ 132] (troop_set_slot, trp_player, 673, 100)
    [ 133] (assign, $dive, 100)
    [ 134] (assign, $soldier_way_freely_action, 0)
    [ 135] (assign, $player_nail_kill_num, 0)
    [ 136] (assign, $player_oil_burnt_num, 0)
    [ 137] (assign, $soldier_way_rescue_difficulty, 1)
    [ 138] (assign, $monan_begin, 0)
    [ 139] (assign, $wuyan_start_game, 0)
    [ 140] (assign, $disable_npc_complaints, 1)
    [ 141] (assign, $bf_switch_plague_on, 0)
>>> [ 142] (PRIVATE_OP_1102, 1)
    [ 143] (assign, $weight_load_penalties, 1)
    [ 144] (options_set_combat_ai, 1)
    [ 145] (options_set_battle_size, 100)
    [ 146] (assign, $horse_num_in_battle, 30)
    [ 147] (assign, $wuyan_Political_suggestion_option, 1)
    [ 148] (item_set_slot, itm_weiqing_armor, 545, itm_tiger_mat)
    [ 149] (item_set_slot, itm_weiqing_armor, 548, itm_wuyan_jade)
    [ 150] (item_set_slot, itm_huoqubing_armor, 545, itm_tiger_mat)
    [ 151] (item_set_slot, itm_huoqubing_armor, 548, itm_wuyan_jade)
    [ 152] (item_set_slot, itm_jiaolin_scute, 545, itm_linen)
    [ 153] (item_set_slot, itm_longlin_scute, 545, itm_raw_silk)
    [ 154] (item_set_slot, itm_han_emperor_armor, 545, itm_tiger_mat)
    [ 155] (item_set_slot, itm_han_emperor_armor, 548, itm_gold)
    [ 156] (item_set_slot, itm_han_emperor_armor, 547, itm_wuyan_jade)
    [ 157] (item_set_slot, itm_xiongnu_high_noble_bronze_armor, 545, itm_fur_of_deer)
```

**典型切片 #3** (`HSNW` / `menus.txt` / `menu_camp_bf_switches` / `option[29]:mno_disable_error_messages.conseq` / stmt `0/1` / **LOW**):
```text
>>> [   0] (PRIVATE_OP_1102, 0)
```

### 2.1497 `PRIVATE_OP_1497` (HSNW=4, DLC=4)
- **Warband 编号邻域定位**: 位于 `1493 = set_item_probability_in_merchandise` 与 `1501 = troop_set_name` 之间（1497-1500 连续 4 指令组）
- **文件分布**: HSNW=`{'scripts.txt': 3, 'conversation.txt': 1}`, DLC=`{'scripts.txt': 3, 'conversation.txt': 1}`
- **HSNW vs DLC 容器差异**: 仅 HSNW=`[]`, 仅 DLC=`[]`
- **参数签名**: argc=`{'2': 8}`, types=`[{'global': 6, 'local': 2}, {'immediate': 8}]`
- **高频实参模式**: `(global:$warlord_troop, immediate:0)`×2; `(local::local0, immediate:0)`×2; `(global:$current_custom_troop, immediate:0)`×2; `(global:$g_talk_troop, immediate:0)`×2
- **数据流/控制流统计**: 条件块内=`0`, 未初始化参数后续被读=`4`, 任意参数后续被读=`8`, 隐式 `reg0/s0/pos0` 后续被读=`0`
- **推断 C++ 引擎含义**: 与 `1498`/`1499`/`1500` 组成 4 指令私有引擎功能簇（常见于商店/物品/兵种/成就或自定义 UI 状态接口），横跨 `scripts.txt` 与 `conversation.txt`。
- **自动化处置判定**: 【禁止裸删 / 需字节码 Shim 或 WSE2 映射】检出 4 处 CRITICAL（存在未初始化输出参数被消费或条件流依赖）。 若该指令族存在写回寄存器/局部变量供后续条件分支消费（CRITICAL），严禁裸删，必须在 `build_dual_mods.py` 中替换为安全的默认值赋值 shim（如 `(assign, <dst>, 0)`）或映射至 WSE2 对应扩展；若无数据流消费且不在条件块中，可降级剥离。

**典型切片 #1** (`HSNW` / `conversation.txt` / `dialog[358]:dlga_member_separate_yes:close_window(spk=4095,213->6)` / `conseq(text=Well._I'll_be_off,_then._Look_me_up_if_you_need_me.)` / stmt `27/57` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['$g_talk_troop'])`
- 后续参数读取: `+1:$g_talk_troop->PRIVATE_OP_1498; +2:$g_talk_troop->PRIVATE_OP_1499; +3:$g_talk_troop->troop_set_slot; +6:$g_talk_troop->is_between`
```text
    [  17]     (store_skill_level, :local5, :local4, $g_talk_troop)
    [  18]     (store_sub, :local3, 0, :local5)
    [  19]     (troop_raise_skill, $g_talk_troop, :local4, :local3)
    [  20]   (try_end)
    [  21]   (try_for_range, :local6, 0, 7)
    [  22]     (store_proficiency_level, :local7, $g_talk_troop, :local6)
    [  23]     (store_sub, :local3, 30, :local7)
    [  24]     (troop_raise_proficiency_linear, $g_talk_troop, :local6, :local3)
    [  25]   (try_end)
    [  26]   (PRIVATE_OP_1500, $g_talk_troop, 1)
>>> [  27]   (PRIVATE_OP_1497, $g_talk_troop, 0)
    [  28]   (PRIVATE_OP_1498, $g_talk_troop, 0)
    [  29]   (PRIVATE_OP_1499, $g_talk_troop, 0)
    [  30]   (troop_set_slot, $g_talk_troop, 2, 0)
    [  31] (try_end)
    [  32] (try_begin)
    [  33]   (neg|is_between, $g_talk_troop, trp_warlord1, trp_warlord_end)
    [  34]   (troop_set_slot, $g_talk_troop, 82, 2)
    [  35] (try_end)
    [  36] (try_begin)
    [  37]   (eq, $g_talk_troop, trp_npc11)
    [  38]   (try_begin)
    [  39]     (check_quest_active, qst_bf_xbl_seeks_zq)
    [  40]     (call_script, bf_cancel_quest_if_active, qst_bf_xbl_seeks_zq)
    [  41]     (assign, $bf_xbl_status, 13)
    [  42]     (troop_set_slot, $g_talk_troop, 2, 15)
```

**典型切片 #2** (`HSNW` / `scripts.txt` / `script_add_warlord` / `body` / stmt `75/94` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['$warlord_troop'])`
- 后续参数读取: `+1:$warlord_troop->PRIVATE_OP_1498; +2:$warlord_troop->PRIVATE_OP_1499; +9:$warlord_troop->troop_clear_inventory; +11:$warlord_troop->troop_set_inventory_slot`
```text
    [  65]   (store_proficiency_level, :local15, $hx_custom_troop_for_change_warlord, :local14)
    [  66]   (store_proficiency_level, :local16, $warlord_troop, :local14)
    [  67]   (store_random_in_range, :local7, 20, 80)
    [  68]   (val_add, :local15, :local7)
    [  69]   (val_min, :local15, 1000)
    [  70]   (store_sub, :local17, :local15, :local16)
    [  71]   (troop_raise_proficiency_linear, $warlord_troop, :local14, :local17)
    [  72] (try_end)
    [  73] (store_character_level, :local18, $hx_custom_troop_for_change_warlord)
    [  74] (PRIVATE_OP_1500, $warlord_troop, :local18)
>>> [  75] (PRIVATE_OP_1497, $warlord_troop, 0)
    [  76] (PRIVATE_OP_1498, $warlord_troop, 0)
    [  77] (PRIVATE_OP_1499, $warlord_troop, 0)
    [  78] (try_begin)
    [  79]   (troop_get_slot, :local19, $hx_custom_troop_for_change_warlord, 534)
    [  80]   (ge, :local19, 1)
    [  81]   (val_sub, :local19, 1)
    [  82]   (troop_set_slot, $hx_custom_troop_for_change_warlord, 534, :local19)
    [  83] (try_end)
    [  84] (troop_clear_inventory, $warlord_troop)
    [  85] (try_for_range, :local20, 0, 9)
    [  86]   (troop_set_inventory_slot, $warlord_troop, :local20, -1)
    [  87]   (troop_get_inventory_slot, :local21, $hx_custom_troop_for_change_warlord, :local20)
    [  88]   (ge, :local21, 0)
    [  89]   (troop_add_items, $warlord_troop, :local21, 1)
    [  90]   (troop_equip_items, $warlord_troop)
```

**典型切片 #3** (`HSNW` / `scripts.txt` / `script_custom_troop_order_button` / `body` / stmt `66/187` / **MEDIUM**):
- 风险证据: `arg_read_after(['$current_custom_troop'])`
- 后续参数读取: `+1:$current_custom_troop->PRIVATE_OP_1498; +2:$current_custom_troop->PRIVATE_OP_1499; +3:$current_custom_troop->troop_set_slot; +4:$current_custom_troop->troop_set_slot`
```text
    [  56]   (try_for_range, :local10, 0, 37)
    [  57]     (store_skill_level, :local11, :local10, $current_custom_troop)
    [  58]     (store_sub, :local9, 0, :local11)
    [  59]     (troop_raise_skill, $current_custom_troop, :local10, :local9)
    [  60]   (try_end)
    [  61]   (try_for_range, :local12, 0, 7)
    [  62]     (store_proficiency_level, :local13, $current_custom_troop, :local12)
    [  63]     (store_sub, :local9, 30, :local13)
    [  64]     (troop_raise_proficiency_linear, $current_custom_troop, :local12, :local9)
    [  65]   (try_end)
>>> [  66]   (PRIVATE_OP_1497, $current_custom_troop, 0)
    [  67]   (PRIVATE_OP_1498, $current_custom_troop, 0)
    [  68]   (PRIVATE_OP_1499, $current_custom_troop, 0)
    [  69]   (troop_set_slot, $current_custom_troop, 685, 0)
    [  70]   (troop_set_slot, $current_custom_troop, 545, 1)
    [  71]   (store_troop_faction, :local14, $current_custom_troop)
    [  72]   (faction_set_name, :local14, qstr_rename)
    [  73]   (troop_set_name, $current_custom_troop, qstr_rename)
    [  74]   (store_sub, :local1, $current_custom_troop, trp_hx_custom_toop1)
    [  75]   (val_add, :local1, trp_hx_custom_toop_traning1)
    [  76]   (try_for_parties, :local15)
    [  77]     (party_slot_eq, :local15, 682, 21)
    [  78]     (party_get_num_companion_stacks, :local16, :local15)
    [  79]     (assign, :local17, 0)
    [  80]     (try_for_range_backwards, :local18, 0, :local16)
    [  81]       (party_stack_get_troop_id, :local19, :local15, :local18)
```

### 2.1498 `PRIVATE_OP_1498` (HSNW=4, DLC=4)
- **Warband 编号邻域定位**: 位于 `1497..1500` 连续私有指令组第 2 位（`1493` 商品概率与 `1501` 兵种操作之间）
- **文件分布**: HSNW=`{'scripts.txt': 3, 'conversation.txt': 1}`, DLC=`{'scripts.txt': 3, 'conversation.txt': 1}`
- **HSNW vs DLC 容器差异**: 仅 HSNW=`[]`, 仅 DLC=`[]`
- **参数签名**: argc=`{'2': 8}`, types=`[{'global': 6, 'local': 2}, {'immediate': 8}]`
- **高频实参模式**: `(global:$warlord_troop, immediate:0)`×2; `(local::local0, immediate:0)`×2; `(global:$current_custom_troop, immediate:0)`×2; `(global:$g_talk_troop, immediate:0)`×2
- **数据流/控制流统计**: 条件块内=`0`, 未初始化参数后续被读=`4`, 任意参数后续被读=`8`, 隐式 `reg0/s0/pos0` 后续被读=`0`
- **推断 C++ 引擎含义**: 与 `1497`/`1499`/`1500` 协同工作的专有引擎子系统指令（见下方真实上下文切片与前后相邻指令）。
- **自动化处置判定**: 【禁止裸删 / 需字节码 Shim 或 WSE2 映射】检出 4 处 CRITICAL（存在未初始化输出参数被消费或条件流依赖）。 与 `1497`/`1499`/`1500` 作为整体统一处置：优先根据数据流审计结果决定采用寄存器安全置零 shim、WSE2 映射或安全剥离。

**典型切片 #1** (`HSNW` / `conversation.txt` / `dialog[358]:dlga_member_separate_yes:close_window(spk=4095,213->6)` / `conseq(text=Well._I'll_be_off,_then._Look_me_up_if_you_need_me.)` / stmt `28/57` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['$g_talk_troop'])`
- 后续参数读取: `+1:$g_talk_troop->PRIVATE_OP_1499; +2:$g_talk_troop->troop_set_slot; +5:$g_talk_troop->is_between; +6:$g_talk_troop->troop_set_slot`
```text
    [  18]     (store_sub, :local3, 0, :local5)
    [  19]     (troop_raise_skill, $g_talk_troop, :local4, :local3)
    [  20]   (try_end)
    [  21]   (try_for_range, :local6, 0, 7)
    [  22]     (store_proficiency_level, :local7, $g_talk_troop, :local6)
    [  23]     (store_sub, :local3, 30, :local7)
    [  24]     (troop_raise_proficiency_linear, $g_talk_troop, :local6, :local3)
    [  25]   (try_end)
    [  26]   (PRIVATE_OP_1500, $g_talk_troop, 1)
    [  27]   (PRIVATE_OP_1497, $g_talk_troop, 0)
>>> [  28]   (PRIVATE_OP_1498, $g_talk_troop, 0)
    [  29]   (PRIVATE_OP_1499, $g_talk_troop, 0)
    [  30]   (troop_set_slot, $g_talk_troop, 2, 0)
    [  31] (try_end)
    [  32] (try_begin)
    [  33]   (neg|is_between, $g_talk_troop, trp_warlord1, trp_warlord_end)
    [  34]   (troop_set_slot, $g_talk_troop, 82, 2)
    [  35] (try_end)
    [  36] (try_begin)
    [  37]   (eq, $g_talk_troop, trp_npc11)
    [  38]   (try_begin)
    [  39]     (check_quest_active, qst_bf_xbl_seeks_zq)
    [  40]     (call_script, bf_cancel_quest_if_active, qst_bf_xbl_seeks_zq)
    [  41]     (assign, $bf_xbl_status, 13)
    [  42]     (troop_set_slot, $g_talk_troop, 2, 15)
    [  43]   (try_end)
```

**典型切片 #2** (`HSNW` / `scripts.txt` / `script_add_warlord` / `body` / stmt `76/94` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['$warlord_troop'])`
- 后续参数读取: `+1:$warlord_troop->PRIVATE_OP_1499; +8:$warlord_troop->troop_clear_inventory; +10:$warlord_troop->troop_set_inventory_slot; +13:$warlord_troop->troop_add_items`
```text
    [  66]   (store_proficiency_level, :local16, $warlord_troop, :local14)
    [  67]   (store_random_in_range, :local7, 20, 80)
    [  68]   (val_add, :local15, :local7)
    [  69]   (val_min, :local15, 1000)
    [  70]   (store_sub, :local17, :local15, :local16)
    [  71]   (troop_raise_proficiency_linear, $warlord_troop, :local14, :local17)
    [  72] (try_end)
    [  73] (store_character_level, :local18, $hx_custom_troop_for_change_warlord)
    [  74] (PRIVATE_OP_1500, $warlord_troop, :local18)
    [  75] (PRIVATE_OP_1497, $warlord_troop, 0)
>>> [  76] (PRIVATE_OP_1498, $warlord_troop, 0)
    [  77] (PRIVATE_OP_1499, $warlord_troop, 0)
    [  78] (try_begin)
    [  79]   (troop_get_slot, :local19, $hx_custom_troop_for_change_warlord, 534)
    [  80]   (ge, :local19, 1)
    [  81]   (val_sub, :local19, 1)
    [  82]   (troop_set_slot, $hx_custom_troop_for_change_warlord, 534, :local19)
    [  83] (try_end)
    [  84] (troop_clear_inventory, $warlord_troop)
    [  85] (try_for_range, :local20, 0, 9)
    [  86]   (troop_set_inventory_slot, $warlord_troop, :local20, -1)
    [  87]   (troop_get_inventory_slot, :local21, $hx_custom_troop_for_change_warlord, :local20)
    [  88]   (ge, :local21, 0)
    [  89]   (troop_add_items, $warlord_troop, :local21, 1)
    [  90]   (troop_equip_items, $warlord_troop)
    [  91] (try_end)
```

**典型切片 #3** (`HSNW` / `scripts.txt` / `script_custom_troop_order_button` / `body` / stmt `67/187` / **MEDIUM**):
- 风险证据: `arg_read_after(['$current_custom_troop'])`
- 后续参数读取: `+1:$current_custom_troop->PRIVATE_OP_1499; +2:$current_custom_troop->troop_set_slot; +3:$current_custom_troop->troop_set_slot; +4:$current_custom_troop->store_troop_faction`
```text
    [  57]     (store_skill_level, :local11, :local10, $current_custom_troop)
    [  58]     (store_sub, :local9, 0, :local11)
    [  59]     (troop_raise_skill, $current_custom_troop, :local10, :local9)
    [  60]   (try_end)
    [  61]   (try_for_range, :local12, 0, 7)
    [  62]     (store_proficiency_level, :local13, $current_custom_troop, :local12)
    [  63]     (store_sub, :local9, 30, :local13)
    [  64]     (troop_raise_proficiency_linear, $current_custom_troop, :local12, :local9)
    [  65]   (try_end)
    [  66]   (PRIVATE_OP_1497, $current_custom_troop, 0)
>>> [  67]   (PRIVATE_OP_1498, $current_custom_troop, 0)
    [  68]   (PRIVATE_OP_1499, $current_custom_troop, 0)
    [  69]   (troop_set_slot, $current_custom_troop, 685, 0)
    [  70]   (troop_set_slot, $current_custom_troop, 545, 1)
    [  71]   (store_troop_faction, :local14, $current_custom_troop)
    [  72]   (faction_set_name, :local14, qstr_rename)
    [  73]   (troop_set_name, $current_custom_troop, qstr_rename)
    [  74]   (store_sub, :local1, $current_custom_troop, trp_hx_custom_toop1)
    [  75]   (val_add, :local1, trp_hx_custom_toop_traning1)
    [  76]   (try_for_parties, :local15)
    [  77]     (party_slot_eq, :local15, 682, 21)
    [  78]     (party_get_num_companion_stacks, :local16, :local15)
    [  79]     (assign, :local17, 0)
    [  80]     (try_for_range_backwards, :local18, 0, :local16)
    [  81]       (party_stack_get_troop_id, :local19, :local15, :local18)
    [  82]       (this_or_next|eq, :local19, $current_custom_troop)
```

### 2.1499 `PRIVATE_OP_1499` (HSNW=4, DLC=4)
- **Warband 编号邻域定位**: 位于 `1497..1500` 连续私有指令组第 3 位（`1493` 商品概率与 `1501` 兵种操作之间）
- **文件分布**: HSNW=`{'scripts.txt': 3, 'conversation.txt': 1}`, DLC=`{'scripts.txt': 3, 'conversation.txt': 1}`
- **HSNW vs DLC 容器差异**: 仅 HSNW=`[]`, 仅 DLC=`[]`
- **参数签名**: argc=`{'2': 8}`, types=`[{'global': 6, 'local': 2}, {'immediate': 8}]`
- **高频实参模式**: `(global:$warlord_troop, immediate:0)`×2; `(local::local0, immediate:0)`×2; `(global:$current_custom_troop, immediate:0)`×2; `(global:$g_talk_troop, immediate:0)`×2
- **数据流/控制流统计**: 条件块内=`0`, 未初始化参数后续被读=`4`, 任意参数后续被读=`8`, 隐式 `reg0/s0/pos0` 后续被读=`0`
- **推断 C++ 引擎含义**: 与 `1497`/`1498`/`1500` 协同工作的专有引擎子系统指令（见下方真实上下文切片与前后相邻指令）。
- **自动化处置判定**: 【禁止裸删 / 需字节码 Shim 或 WSE2 映射】检出 4 处 CRITICAL（存在未初始化输出参数被消费或条件流依赖）。 与 `1497`/`1498`/`1500` 作为整体统一处置：若写入目标寄存器被后续消费，注入 `(assign, <dst>, <safe_default>)` 微补丁；否则可剥离。

**典型切片 #1** (`HSNW` / `conversation.txt` / `dialog[358]:dlga_member_separate_yes:close_window(spk=4095,213->6)` / `conseq(text=Well._I'll_be_off,_then._Look_me_up_if_you_need_me.)` / stmt `29/57` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['$g_talk_troop'])`
- 后续参数读取: `+1:$g_talk_troop->troop_set_slot; +4:$g_talk_troop->is_between; +5:$g_talk_troop->troop_set_slot; +8:$g_talk_troop->eq`
```text
    [  19]     (troop_raise_skill, $g_talk_troop, :local4, :local3)
    [  20]   (try_end)
    [  21]   (try_for_range, :local6, 0, 7)
    [  22]     (store_proficiency_level, :local7, $g_talk_troop, :local6)
    [  23]     (store_sub, :local3, 30, :local7)
    [  24]     (troop_raise_proficiency_linear, $g_talk_troop, :local6, :local3)
    [  25]   (try_end)
    [  26]   (PRIVATE_OP_1500, $g_talk_troop, 1)
    [  27]   (PRIVATE_OP_1497, $g_talk_troop, 0)
    [  28]   (PRIVATE_OP_1498, $g_talk_troop, 0)
>>> [  29]   (PRIVATE_OP_1499, $g_talk_troop, 0)
    [  30]   (troop_set_slot, $g_talk_troop, 2, 0)
    [  31] (try_end)
    [  32] (try_begin)
    [  33]   (neg|is_between, $g_talk_troop, trp_warlord1, trp_warlord_end)
    [  34]   (troop_set_slot, $g_talk_troop, 82, 2)
    [  35] (try_end)
    [  36] (try_begin)
    [  37]   (eq, $g_talk_troop, trp_npc11)
    [  38]   (try_begin)
    [  39]     (check_quest_active, qst_bf_xbl_seeks_zq)
    [  40]     (call_script, bf_cancel_quest_if_active, qst_bf_xbl_seeks_zq)
    [  41]     (assign, $bf_xbl_status, 13)
    [  42]     (troop_set_slot, $g_talk_troop, 2, 15)
    [  43]   (try_end)
    [  44]   (try_begin)
```

**典型切片 #2** (`HSNW` / `scripts.txt` / `script_add_warlord` / `body` / stmt `77/94` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['$warlord_troop'])`
- 后续参数读取: `+7:$warlord_troop->troop_clear_inventory; +9:$warlord_troop->troop_set_inventory_slot; +12:$warlord_troop->troop_add_items; +13:$warlord_troop->troop_equip_items`
```text
    [  67]   (store_random_in_range, :local7, 20, 80)
    [  68]   (val_add, :local15, :local7)
    [  69]   (val_min, :local15, 1000)
    [  70]   (store_sub, :local17, :local15, :local16)
    [  71]   (troop_raise_proficiency_linear, $warlord_troop, :local14, :local17)
    [  72] (try_end)
    [  73] (store_character_level, :local18, $hx_custom_troop_for_change_warlord)
    [  74] (PRIVATE_OP_1500, $warlord_troop, :local18)
    [  75] (PRIVATE_OP_1497, $warlord_troop, 0)
    [  76] (PRIVATE_OP_1498, $warlord_troop, 0)
>>> [  77] (PRIVATE_OP_1499, $warlord_troop, 0)
    [  78] (try_begin)
    [  79]   (troop_get_slot, :local19, $hx_custom_troop_for_change_warlord, 534)
    [  80]   (ge, :local19, 1)
    [  81]   (val_sub, :local19, 1)
    [  82]   (troop_set_slot, $hx_custom_troop_for_change_warlord, 534, :local19)
    [  83] (try_end)
    [  84] (troop_clear_inventory, $warlord_troop)
    [  85] (try_for_range, :local20, 0, 9)
    [  86]   (troop_set_inventory_slot, $warlord_troop, :local20, -1)
    [  87]   (troop_get_inventory_slot, :local21, $hx_custom_troop_for_change_warlord, :local20)
    [  88]   (ge, :local21, 0)
    [  89]   (troop_add_items, $warlord_troop, :local21, 1)
    [  90]   (troop_equip_items, $warlord_troop)
    [  91] (try_end)
    [  92] (troop_set_slot, $warlord_troop, 2, 5)
```

**典型切片 #3** (`HSNW` / `scripts.txt` / `script_custom_troop_order_button` / `body` / stmt `68/187` / **MEDIUM**):
- 风险证据: `arg_read_after(['$current_custom_troop'])`
- 后续参数读取: `+1:$current_custom_troop->troop_set_slot; +2:$current_custom_troop->troop_set_slot; +3:$current_custom_troop->store_troop_faction; +5:$current_custom_troop->troop_set_name`
```text
    [  58]     (store_sub, :local9, 0, :local11)
    [  59]     (troop_raise_skill, $current_custom_troop, :local10, :local9)
    [  60]   (try_end)
    [  61]   (try_for_range, :local12, 0, 7)
    [  62]     (store_proficiency_level, :local13, $current_custom_troop, :local12)
    [  63]     (store_sub, :local9, 30, :local13)
    [  64]     (troop_raise_proficiency_linear, $current_custom_troop, :local12, :local9)
    [  65]   (try_end)
    [  66]   (PRIVATE_OP_1497, $current_custom_troop, 0)
    [  67]   (PRIVATE_OP_1498, $current_custom_troop, 0)
>>> [  68]   (PRIVATE_OP_1499, $current_custom_troop, 0)
    [  69]   (troop_set_slot, $current_custom_troop, 685, 0)
    [  70]   (troop_set_slot, $current_custom_troop, 545, 1)
    [  71]   (store_troop_faction, :local14, $current_custom_troop)
    [  72]   (faction_set_name, :local14, qstr_rename)
    [  73]   (troop_set_name, $current_custom_troop, qstr_rename)
    [  74]   (store_sub, :local1, $current_custom_troop, trp_hx_custom_toop1)
    [  75]   (val_add, :local1, trp_hx_custom_toop_traning1)
    [  76]   (try_for_parties, :local15)
    [  77]     (party_slot_eq, :local15, 682, 21)
    [  78]     (party_get_num_companion_stacks, :local16, :local15)
    [  79]     (assign, :local17, 0)
    [  80]     (try_for_range_backwards, :local18, 0, :local16)
    [  81]       (party_stack_get_troop_id, :local19, :local15, :local18)
    [  82]       (this_or_next|eq, :local19, $current_custom_troop)
    [  83]       (eq, :local19, :local1)
```

### 2.1500 `PRIVATE_OP_1500` (HSNW=6, DLC=6)
- **Warband 编号邻域定位**: 位于 `1497..1500` 连续私有指令组末位（紧邻 `1501 = troop_set_name`）
- **文件分布**: HSNW=`{'scripts.txt': 3, 'presentations.txt': 1, 'conversation.txt': 2}`, DLC=`{'scripts.txt': 3, 'presentations.txt': 1, 'conversation.txt': 2}`
- **HSNW vs DLC 容器差异**: 仅 HSNW=`[]`, 仅 DLC=`[]`
- **参数签名**: argc=`{'2': 12}`, types=`[{'global': 8, 'local': 2, 'troop': 2}, {'local': 4, 'immediate': 8}]`
- **高频实参模式**: `(local::local0, immediate:5)`×2; `(global:$current_custom_troop, immediate:1)`×2; `(global:$hx_xunlian_custom_troop_now, local::local18)`×2; `(global:$g_talk_troop, immediate:1)`×2; `(troop:trp_npc11, immediate:38)`×2
- **数据流/控制流统计**: 条件块内=`2`, 未初始化参数后续被读=`4`, 任意参数后续被读=`10`, 隐式 `reg0/s0/pos0` 后续被读=`2`
- **推断 C++ 引擎含义**: 1497-1500 私有指令组中分布最广（覆盖 `scripts.txt`、`conversation.txt`、`presentations.txt`），疑似查询/触发专有引擎状态或界面/兵种扩展属性。
- **自动化处置判定**: 【禁止裸删 / 需字节码 Shim 或 WSE2 映射】检出 6 处 CRITICAL（存在未初始化输出参数被消费或条件流依赖）。 重点核查 `presentations.txt` 与 `conversation.txt` 切片：若参与条件判断或写回 `reg0`/参数，必须在 `build_dual_mods.py` 中注入标准 Warband 字节码 shim（显式赋安全默认值），不可直接删除。

**典型切片 #1** (`HSNW` / `conversation.txt` / `dialog[878]:dlga_bf_xbl_diag_1143_2ans:close_window(spk=69631,498->6)` / `cond(text=Great!_I_will_see_to_it_we_drink_to_you_couple's_health,_too!_Watch_your_husband)` / stmt `4/16` / **CRITICAL**):
- 风险证据: `inside_condition_block`
```text
    [   0] (store_current_day, $bf_xbl_left_party_day)
    [   1] (troop_set_slot, trp_npc11, 2, 15)
    [   2] (remove_member_from_party, trp_npc11, p_main_party)
    [   3] (set_show_messages, 0)
>>> [   4] (PRIVATE_OP_1500, trp_npc11, 38)
    [   5] (call_script, bf_set_troop_skill_capped, trp_npc11, 1, 2)
    [   6] (call_script, bf_set_troop_skill_capped, trp_npc11, 14, 9)
    [   7] (call_script, bf_set_troop_skill_capped, trp_npc11, 23, 6)
    [   8] (call_script, bf_set_troop_skill_capped, trp_npc11, 24, 6)
    [   9] (call_script, bf_set_troop_skill_capped, trp_npc11, 25, 5)
    [  10] (call_script, bf_set_troop_skill_capped, trp_npc11, 11, 5)
    [  11] (troop_raise_attribute, trp_npc11, 0, 4)
    [  12] (troop_raise_attribute, trp_npc11, 1, 4)
    [  13] (troop_raise_attribute, trp_npc11, 2, 2)
    [  14] (troop_raise_attribute, trp_npc11, 3, 4)
    [  15] (set_show_messages, 1)
```

**典型切片 #2** (`HSNW` / `scripts.txt` / `script_add_warlord` / `body` / stmt `74/94` / **CRITICAL**):
- 风险证据: `uninit_arg_read_after(['$warlord_troop'])`
- 后续参数读取: `+1:$warlord_troop->PRIVATE_OP_1497; +2:$warlord_troop->PRIVATE_OP_1498; +3:$warlord_troop->PRIVATE_OP_1499; +10:$warlord_troop->troop_clear_inventory`
```text
    [  64] (try_for_range, :local14, 0, 7)
    [  65]   (store_proficiency_level, :local15, $hx_custom_troop_for_change_warlord, :local14)
    [  66]   (store_proficiency_level, :local16, $warlord_troop, :local14)
    [  67]   (store_random_in_range, :local7, 20, 80)
    [  68]   (val_add, :local15, :local7)
    [  69]   (val_min, :local15, 1000)
    [  70]   (store_sub, :local17, :local15, :local16)
    [  71]   (troop_raise_proficiency_linear, $warlord_troop, :local14, :local17)
    [  72] (try_end)
    [  73] (store_character_level, :local18, $hx_custom_troop_for_change_warlord)
>>> [  74] (PRIVATE_OP_1500, $warlord_troop, :local18)
    [  75] (PRIVATE_OP_1497, $warlord_troop, 0)
    [  76] (PRIVATE_OP_1498, $warlord_troop, 0)
    [  77] (PRIVATE_OP_1499, $warlord_troop, 0)
    [  78] (try_begin)
    [  79]   (troop_get_slot, :local19, $hx_custom_troop_for_change_warlord, 534)
    [  80]   (ge, :local19, 1)
    [  81]   (val_sub, :local19, 1)
    [  82]   (troop_set_slot, $hx_custom_troop_for_change_warlord, 534, :local19)
    [  83] (try_end)
    [  84] (troop_clear_inventory, $warlord_troop)
    [  85] (try_for_range, :local20, 0, 9)
    [  86]   (troop_set_inventory_slot, $warlord_troop, :local20, -1)
    [  87]   (troop_get_inventory_slot, :local21, $hx_custom_troop_for_change_warlord, :local20)
    [  88]   (ge, :local21, 0)
    [  89]   (troop_add_items, $warlord_troop, :local21, 1)
```

**典型切片 #3** (`HSNW` / `presentations.txt` / `prsnt_hx_add_custom_troop_member` / `trigger[1](event=-62.000000)` / stmt `146/442` / **HIGH**):
- 风险证据: `arg_read_after(['$hx_xunlian_custom_troop_now']), uninit_implicit_read_after(['reg0'])`
- 后续参数读取: `+1:$hx_xunlian_custom_troop_now->troop_set_slot; +4:$hx_xunlian_custom_troop_now->store_attribute_level; +17:$hx_xunlian_custom_troop_now->troop_raise_attribute; +21:$hx_xunlian_custom_troop_now->store_skill_level`
- 后续隐式读取: `+89:reg0->assign`
```text
    [ 136]       (try_for_range, :local20, trp_hx_custom_toop7, trp_hx_custom_toop_end)
    [ 137]         (eq, :local22, 0)
    [ 138]         (troop_get_slot, :local23, :local20, 532)
    [ 139]         (eq, :local23, 10)
    [ 140]         (troop_set_slot, :local20, 532, 11)
    [ 141]         (assign, $hx_xunlian_custom_troop_now, :local20)
    [ 142]         (val_add, :local22, 1)
    [ 143]       (try_end)
    [ 144]     (try_end)
    [ 145]     (store_character_level, :local18, :local12)
>>> [ 146]     (PRIVATE_OP_1500, $hx_xunlian_custom_troop_now, :local18)
    [ 147]     (troop_set_slot, $hx_xunlian_custom_troop_now, 538, 1)
    [ 148]     (try_for_range, :local24, 0, 4)
    [ 149]       (store_attribute_level, :local25, :local12, :local24)
    [ 150]       (store_attribute_level, :local26, $hx_xunlian_custom_troop_now, :local24)
    [ 151]       (val_max, :local25, 0)
    [ 152]       (try_begin)
    [ 153]         (gt, :local25, 0)
    [ 154]         (store_random_in_range, :local27, -1, 2)
    [ 155]         (val_add, :local25, :local27)
    [ 156]         (val_max, :local25, 4)
    [ 157]       (try_end)
    [ 158]       (store_sub, :local28, :local25, :local26)
    [ 159]       (try_begin)
    [ 160]         (eq, :local24, 2)
    [ 161]         (val_max, :local28, 1)
```

### 2.2502 `PRIVATE_OP_2502` (HSNW=15, DLC=15)
- **Warband 编号邻域定位**: 超出标准 Warband 1.174 指令上限（~2400），属于《汉匈决战》C++ 引擎在 `2500+` 段新增的专有指令
- **文件分布**: HSNW=`{'scripts.txt': 1, 'mission_templates.txt': 9, 'menus.txt': 2, 'simple_triggers.txt': 2, 'presentations.txt': 1}`, DLC=`{'scripts.txt': 1, 'mission_templates.txt': 9, 'menus.txt': 2, 'simple_triggers.txt': 2, 'presentations.txt': 1}`
- **HSNW vs DLC 容器差异**: 仅 HSNW=`[]`, 仅 DLC=`[]`
- **参数签名**: argc=`{'1': 30}`, types=`[{'immediate': 30}]`
- **高频实参模式**: `(immediate:0)`×16; `(immediate:1)`×14
- **数据流/控制流统计**: 条件块内=`0`, 未初始化参数后续被读=`0`, 任意参数后续被读=`0`, 隐式 `reg0/s0/pos0` 后续被读=`8`
- **推断 C++ 引擎含义**: 跨 5 个文件（`mission_templates.txt`、`menus.txt`、`simple_triggers.txt`、`presentations.txt`、`scripts.txt`）高频出现，且已实锤位于野战 AI `bf_fieldai_assign_team_control` 末尾（紧随 `team_set_slot(..., 101, 1)` 之后，单参数 `immediate`），疑似引擎级阵型/AI 接管开关、Steam 成就或底层状态同步通知。
- **自动化处置判定**: 【谨慎降级 / 建议按场景评估 Shim】检出 30 处 HIGH（涉及条件块、隐式 reg0/s0/pos0 读取或关键 AI 状态）。 若全部命中均为单 immediate 入参且不写回寄存器/不在条件块中，在标准战团引擎下无对应 C++ 回调时可剥离（但对应专有引擎特性将降级失效）；若某处处于关键控制流或需在 WSE2 恢复特性，应在 `build_dual_mods.py` 中按容器白名单区分：非关键点安全剥离，关键战场/AI 点补充日志或标准 `team_give_order` 降级 shim。

**典型切片 #1** (`HSNW` / `menus.txt` / `menu_fieldAI_switches` / `option[0]:mno_bf_fieldAI_options1.conseq` / stmt `1/2` / **HIGH**):
```text
    [   0] (assign, $bf_fieldAI_enabled, 0)
>>> [   1] (PRIVATE_OP_2502, 1)
```

**典型切片 #2** (`HSNW` / `mission_templates.txt` / `mst_lead_charge` / `trigger[15](-30.000000,0.000000,0.000000).conseq` / stmt `6/8` / **HIGH**):
```text
    [   0] (try_begin)
    [   1]   (ge, $bf_fieldai_selection_backup, 0)
    [   2]   (neg|eq, $bf_fieldai_selection_backup, $bf_fieldai_selection)
    [   3]   (assign, $bf_fieldai_selection, $bf_fieldai_selection_backup)
    [   4] (try_end)
    [   5] (assign, $bf_fieldai_selection_backup, -1)
>>> [   6] (PRIVATE_OP_2502, 1)
    [   7] (assign, $hx_fog_distance, -1)
```

**典型切片 #3** (`HSNW` / `presentations.txt` / `prsnt_bf_scene_view` / `trigger[0](event=-60.000000)` / stmt `0/37` / **HIGH**):
```text
>>> [   0] (PRIVATE_OP_2502, 0)
    [   1] (presentation_set_duration, 999999)
    [   2] (call_script, bf_init_scene_view)
    [   3] (call_script, bf_find_global_high_ground_reg1_pos52)
    [   4] (store_mul, $bf_scene_view_max_height, reg1, 10)
    [   5] (val_add, $bf_scene_view_max_height, 15000)
    [   6] (val_max, $bf_scene_view_max_height, 50000)
    [   7] (assign, $bf_scene_view_last_timer, 0)
    [   8] (try_begin)
    [   9]   (neg|gt, $bf_scene_view_init_count, 1)
    [  10]   (mission_cam_set_mode, 1, 2000)
    [  11]   (get_player_agent_no, :local0)
    [  12]   (agent_get_position, pos1, :local0)
    [  13]   (position_move_z, pos1, 200)
    [  14]   (mission_cam_set_position, pos1)
    [  15]   (position_move_z, pos1, 900)
```
