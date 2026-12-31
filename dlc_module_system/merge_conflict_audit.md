# HSNW vs DLC 合并前冲突审计报告

## 1. Slot 槽位冲突审计

| Slot 域 | HSNW 区间 (ops/dyn) | DLC 区间 (ops/dyn) | 共有槽位 | HSNW 独有 | DLC 独有 | Slot 790 |
| :--- | :--- | :--- | :---: | :--- | :--- | :---: |
| `troop` | `[0, 790]` (6664/486) | `[0, 790]` (7128/1021) | 256 | 77: [136, 137, 138, 140, 153, 157, 158, 159]... | 1: [300] | H:True/D:True |
| `party` | `[0, 754]` (5491/344) | `[0, 754]` (5194/304) | 230 | 14: [500, 501, 502, 503, 504, 505, 506, 507]... | 0: [] | H:False/D:False |
| `faction` | `[4, 654]` (2641/46) | `[4, 300]` (2437/43) | 68 | 1: [654] | 0: [] | H:False/D:False |
| `scene` | `[0, 249]` (162/86) | `[0, 300]` (294/109) | 20 | 3: [247, 248, 249] | 4: [100, 234, 235, 300] | H:False/D:False |
| `party_template` | `[1, 5]` (36/0) | `[1, 5]` (36/0) | 4 | 0: [] | 0: [] | H:False/D:False |
| `agent` | `[0, 678]` (4384/7) | `[0, 678]` (2899/12) | 106 | 4: [156, 299, 300, 301] | 19: [158, 159, 160, 161, 162, 163, 164, 165]... | H:False/D:False |
| `quest` | `[1, 30]` (1054/0) | `[1, 30]` (1054/0) | 26 | 0: [] | 0: [] | H:False/D:False |
| `item` | `[0, 748]` (1667/178) | `[0, 748]` (1877/178) | 90 | 0: [] | 8: [21, 23, 24, 155, 156, 157, 158, 159] | H:False/D:False |
| `player` | `[0, 350]` (857/324) | `[0, 350]` (1759/457) | 83 | 2: [119, 191] | 41: [6, 30, 47, 48, 49, 50, 51, 52]... | H:False/D:False |
| `team` | `[0, 209]` (1106/603) | `[0, 209]` (1120/601) | 26 | 0: [] | 1: [3] | H:False/D:False |
| `scene_prop` | `[1, 546]` (517/152) | `[1, 800]` (689/172) | 28 | 0: [] | 3: [29, 699, 800] | H:False/D:False |

## 2. 资源与索引冲突审计

- **`Textures/banners_a.dds`**：HSNW `699192B` (`d82c4d74422001aa`) vs DLC `699192B` (`a7bb981da169e491`)
  - BRF 引用（共 5 个 BRF）：`1hx_map_flags.brf`(['banners_a8']), `3hx_native_scenes_1.brf`(['banners_a0']), `helpers.brf`(['banners_a', 'banners_ar']), `materials.brf`(['banners_a']), `textures.brf`(['banners_a.dds'])
- **`music.txt`**：HSNW 103 首 vs DLC 82 首，前缀一致 4 首；HSNW 独有 23 首，DLC 独有 1 首。
  - DLC 脚本中 `track_*` 符号引用：{'track_ambushed_caoyuan_01': 1, 'track_arena_caoyuan_01': 2, 'track_arena_han_01': 3, 'track_arena_xinanyi_01': 2, 'track_arena_xiyu_01': 2, 'track_calm_night_01': 1, 'track_coronation': 1, 'track_empty_village_01': 1, 'track_encounter_hostile_01': 2, 'track_fight_caoyuan_01': 6, 'track_fight_han_01': 1, 'track_fight_han_01_1': 1, 'track_hx_aux_1_day': 1, 'track_killed_by_caoyuan_01': 1, 'track_monstrous': 1, 'track_neutral_infiltration_01_1': 2, 'track_retreat_01': 1, 'track_retreat_01_1': 3, 'track_retreat_01_8': 1, 'track_tavern_caoyuan_01': 6, 'track_tavern_han_01': 4, 'track_tavern_track_01': 2, 'track_tavern_track_02': 2, 'track_tavern_track_03': 1, 'track_tavern_track_04': 1, 'track_tavern_track_05': 1, 'track_tavern_track_06': 1, 'track_town_caoyuan_01': 1, 'track_town_han_01': 1, 'track_wedding': 1, 'track_weiyang_palace': 1, 'track_weiyang_palace_1': 1}；音乐操作指令总数：101
- **`SceneObj/*.sco`**：HSNW 1264 个 vs DLC 46 个；同名 21 个（同哈希 10，**异哈希 11**）；HSNW 独有 1243 个，DLC 独有 25 个。
  - 同名异哈希 `.sco` 清单：`scn_changan_digong.sco` (139239B vs 138801B), `scn_hx_city_1_center.sco` (468059B vs 468143B), `scn_hx_town_90_center.sco` (194840B vs 192670B), `scn_mp_battle_scene_2.sco` (176883B vs 178782B), `scn_mp_battle_scene_3.sco` (722693B vs 725837B), `scn_mp_liling.sco` (602689B vs 602689B), `scn_mp_migong.sco` (165235B vs 170688B), `scn_mp_taolinsai.sco` (251728B vs 391289B), `scn_mp_xiyuduhufu.sco` (679665B vs 680635B), `scn_random_scene_steppe_2.sco` (100125B vs 100125B), `scn_random_scene_steppe_2_river.sco` (55965B vs 13765B)

## 3. 符号级 Diff 汇总

| 模块 | HSNW 数 | DLC 数 | 同名同内容 | 同名异内容 | HSNW 独有 | DLC 独有 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `scripts` | 1386 | 1411 | 1227 | **116** | 37 | 62 |
| `mission_templates` | 95 | 96 | 27 | **67** | 1 | 2 |
| `presentations` | 95 | 100 | 52 | **39** | 4 | 9 |
| `menus` | 471 | 460 | 423 | **34** | 13 | 1 |
| `troops` | 3000 | 3000 | 2614 | **362** | 24 | 24 |
| `items` | 1000 | 1000 | 522 | **454** | 24 | 24 |
| `scenes` | 1601 | 1611 | 1542 | **45** | 14 | 24 |
| `scene_props` | 2064 | 2076 | 2043 | **18** | 2 | 14 |
| `strings` | 5457 | 5626 | 5060 | **44** | 0 | 169 |
| `triggers` | 124 | 123 | 集合同 121 / 同下标同 121 | - | 3 | 2 |
| `simple_triggers` | 159 | 159 | 集合同 142 / 同下标同 142 | - | 17 | 17 |
| `variables` | 7668 | 7765 | 前缀一致 7633 / 交集 7661 | 尾部顺序分叉 | 7 | 104 |
| `quick_strings` | 2167 | 2376 | 2019 | **11** | 137 | 346 |
