# GloriaSinica_HSNW Module System (`hsnw_module_system/`)

《戎马丹心：汉匈决战》（标准 Warband 1.174 移植版 `GloriaSinica_HSNW`）的完整 Python 3 Module System 1.171 源码工程。工程独立落盘于 `Gloria Sinica Han Xiongnu Wars/hsnw_module_system/`（与 `warband_mod_port/` 平级），与运行时 Mod 目录解耦，防止 `build_dual_mods.py --force` 误清源码。

---

## 1. 目录结构

- **`build.sh`**：统一构建与验收入口（默认执行全量 29 步编译；支持 `HSNW_EXPORT_DIR` 环境变量覆盖）。
- **`module_system/`**：
  - `header_*.py` & `process_*.py`：净化后的标准 Warband 1.171 Python 3 编译器工具链（源自 `SnS_remake/module_system/`，移除 SnS 专属钩子并修复 `save_tag_uses` 格式化缺陷）。
  - `module_info.py`：默认导出至 `../../Mount Blade Warband/game/Modules/GloriaSinica_HSNW/`，支持 `HSNW_EXPORT_DIR` 环境变量覆盖。
  - `process_all.py`：单进程 Python 3 编译器（O(1) `find_object` 哈希缓存、全量 `ID_*.py` 预生成、写前硬链安全断开保护、`--stage1-only` 与全量 29 步模式）。
  - `module_*.py`（27 份核心模块 + `module_variables.py` + `module_constants.py`）：100% 符号化反编译的完整源码。
  - `variables.txt` / `quick_strings.txt` / `dialog_states.txt`：顺序种子文件，确保重编译后全局变量与对话状态 0 索引漂移（兼容已有存档）。
  - `core/validation.py`：构建后校验门禁（30 项编译产物非空校验、`slot_hx_virtual_level == 790` 断言、全脚本控制流块平衡校验）。
- **`tools/`**：
  - `decompile_data_modules.py`：Stage 1 确定性反编译器（17 份纯数据表 + `variables.txt`）。
  - `decompile_bytecode_modules.py`：Stage 2 64 位符号化字节码反编译器（10 份字节码模块 + `map_icons` 触发器）。
  - `verify_roundtrip.py`：零信任 27/27 字段级 + 语句级语义回环校验器 + Warband 1.174 补丁不变量审计器。

---

## 2. 日常二次开发与构建命令

```bash
cd "Gloria Sinica Han Xiongnu Wars/hsnw_module_system"

# 1. 安全隔离测试（推荐：先编译至 /tmp，零触碰线上 Mod；也可用 bash build.sh 调用）
HSNW_EXPORT_DIR=/tmp/hsnw_ms_roundtrip/ ./build.sh

# 2. 零信任 27/27 深度回环校验（字段级 + 字节码语义级 + 补丁不变量）
python3 tools/verify_roundtrip.py \
  --orig "../../Mount Blade Warband/game/Modules/GloriaSinica_HSNW" \
  --compiled /tmp/hsnw_ms_roundtrip

# 3. 一键隔离编译 + 27/27 回环验收（也可用 bash build.sh --roundtrip）
./build.sh --roundtrip

# 4. 确认无误后，正式导出至线上 GloriaSinica_HSNW/（自动断硬链，零污染 DLC；也可用 bash build.sh）
./build.sh
```

---

## 3. 硬链防污染与工程红线

1. **硬链接安全断开（`process_all.py:_unlink_shared_hardlinks`）**：`GloriaSinica_HSNW/` 与 `GloriaSinica_DLC/` 共享重资产硬链。每次编译写入前，`process_all.py` 会检查全部 32 个目标 `.txt` 文件的 `st_nlink`，若 `> 1` 先执行 `unlink()` 再新建文件，保证绝不原地覆写共享 inode。
2. **严禁改动 `module_system/variables.txt` 既有行序**：前 7,668 个全局变量顺序（含前 100 个 `reserved_01..reserved_100`）与存档二进制布局强绑定；新增全局变量只能追加在末尾。
3. **不修改宿主 Warband 目录**：所有二次开发仅限 `hsnw_module_system/` 源码与目标 Mod 目录内。

---

## 4. 已知历史边界与移植补丁约定

| 项 | 说明 |
| :--- | :--- |
| **`slot_hx_virtual_level = 790`** | 定义于 `module_constants.py`，用于标准 Warband 1.174 下非英雄自建兵种（`trp_hx_custom_toop*`）虚拟等级存取（6 处 `OP_1500` shim 写入 + 157 处读取挂钩 + `custom_troop_order_button` 归档复制）。请勿将槽位 790 挪作他用。 |
| **旱地防溺水守卫** | `dive_soldier`（保留铁蒺藜 `op 1810`）、`dive_player`（保留火油/护甲尾块）与 `agent_underwater_check` 内置 6 组水景区间 `store_current_scene (2211)` 白名单守卫。 |
| **历史尾深度豁免** | 原版 `agent_underwater_check` 与 `init_town_walkers` 末尾自带 `depth == 1` 未闭合 `try_begin`，已在 `core/validation.py` 的 `UNCLOSED_TAIL_ALLOWLIST` 中显式豁免以保持原版行为一致。 |
| **`troops.txt` GB18030 转码** | 原版 `troops.txt` 中 `trp_npc7` 与 `trp_npc7_1..4` 含 5 处 GB18030 `0xa8 0xa2` 字节，已无损转码为 UTF-8 `Eáman?`。 |

