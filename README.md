# Gloria Sinica: Han–Xiongnu Wars — Standard Warband 1.174 Unified SP+MP Port & Reproducible Optimization Toolchain

An engineering monorepo for decoupling *Gloria Sinica: Han–Xiongnu Wars* (**HSNW v2.725** single-player + **DLC Online Mod v1048** multiplayer) from its modified standalone Windows engine and rebuilding it as a clean, reproducible **Mount & Blade: Warband 1.174** unified mod (`GloriaSinica_Unified`) compatible with both **Windows/Wine WSE2** and **native Linux OpenGL (`mb_warband_linux`)**.

> **Scope & Status:** This repository is maintained as a cloud engineering and reproducible build workspace. It contains source code, decompilation/merge pipelines, verification suites, and packaging scripts only — no commercial game binaries or proprietary heavy assets are committed.

---

## Key Engineering Capabilities

- **Engine Decoupling & Private Opcode Remediation:**
  - Static PE32 (`HanXiongnuWars.exe`) vs. ELF64 (`mb_warband_linux`) dispatch-table diffing with safe removal of non-standard private opcodes (`617`, `1032`, `1102`, `1497`, `1498`, `1499`, `2502`).
  - Dual-track shim for `troop_set_level` (private opcode `1500`): bounded `add_xp_to_troop` leveling loop for heroes (preserving outer `set_show_messages` mute state) plus a zero-conflict **`slot 790` (`SLOT_HX_VIRTUAL_LEVEL`)** virtual level system for non-hero custom troops across write sites, `store_character_level` read hooks, and training archive copies.
- **Control-Flow Deobfuscation:**
  - Deterministic token-stream bytecode restoration for swapped control-flow opcodes (`6 <-> 12` `try_for_range`/`try_for_agents`, `7 <-> 11` `try_for_range_backwards`/`try_for_parties`) with strict operand-arity round-trip verification.
- **Dry-Land Anti-Drowning Guard (58 Water Scenes):**
  - Dynamic water-scene extraction from `scenes.txt` (`water_level > -50.0`) producing compact scene-index intervals (**58 water scenes / 8 intervals** in the unified build) injected into `dive_soldier`, `dive_player`, and `agent_underwater_check` while preserving caltrop, fire-oil, and armor logic.
- **Deterministic SP + MP Symbol-Level Merge & Savegame Freeze:**
  - Merges HSNW v2.725 and DLC Online Mod v1048 at the Python 3 Module System level with **zero index drift on the first 7,668 global variables** (`variables.txt` frozen to HSNW order for single-player savegame compatibility; 104 DLC-only globals appended at the tail for 7,772 total).
  - Targeted source-level fusion of 5 shared SP/MP scripts (`game_get_item_extra_text`, `replace_scene_items_with_spawn_items_before_ms`, `replace_scene_items_with_spawn_items_after_ms`, `totle_weight_remew_for_sprint`, `agent_underwater_check`) and deterministic routing of 1,289 `SceneObj/*.sco` files.
- **Native Linux OpenGL GLSL Shader Port:**
  - D3DX9 `.fxo` decompilation of the 4 custom shaders (`waterfall_shader`, `half_banner_shader`, `banner_shader`, `banner_shader_narrow`) into 16 mod-local techniques / 32 `.glsl` files using `uniform float time_var` with `NaN`-safe `pow()` guards.
  - Self-contained atomic `switch_shader_profile.py` supporting `wse2`, `linux_full`, and `linux_1hx` profiles without touching host `CommonRes/` or `GLShaders/`.
- **Localization & Font Isolation:**
  - Automatic decoding and UTF-8 (no-BOM) normalization across all **68 language CSVs** (`cns`, `cnt`, `en`, `ru`) with zero `U+FFFD` tolerance, `hints.csv` glued-line repair, and mod-local font isolation (`Data/font_data.xml`, `Textures/font.dds`).
- **Automated Verification Gates:**
  - **27/27 round-trip verification** for both `hsnw_module_system` and `dlc_module_system` decompiled Module Systems.
  - **33/33 independent blackbox validation** (`unified_module_system/tools/blackbox_validate_unified.py`) verifying hardlink write isolation, BRF/audio/music/scene closures, UTF-8 CSV integrity, GLSL round-trip switching, bytecode invariants, `slot 790`, and water-scene guards.

---

## Repository Structure

```text
.
├── unified_module_system/   # Primary SP+MP unified Module System, 5-step build.sh, packager & 33-check blackbox validator
│   ├── build.sh             # Unified entrypoint (--all | --merge | --compile | --verify | --pack | --blackbox)
│   ├── module_system/       # Deterministically merged Python 3 Module System 1.171 sources & single-process compiler
│   ├── semantics/           # Constant/slot semantic maps & placeholder silence track
│   └── tools/               # merge_hsnw_dlc.py, verify_unified_build.py, build_unified_mod.py, blackbox_validate_unified.py, export_github_staging.py
├── hsnw_module_system/      # Decompiled HSNW v2.725 Module System & 27/27 round-trip verifier
├── dlc_module_system/       # Decompiled DLC Online Mod v1048 Module System, merge-conflict auditor & round-trip verifier
└── warband_mod_port/        # Route-2 dual-mod builder, PE/ELF opcode audit tools, compat scanner, 99-check blackbox validator & engineering SOP (SKILL.md)
```

---

## Quick Reproducible Build

Place this repository alongside a legally owned *Gloria Sinica: Han–Xiongnu Wars* installation (containing `CommonRes/`, `Data/`, `Modules/`, `Sounds/`, `Textures/`, `music/`). The build pipeline is **strictly read-only** on all original game assets.

```bash
# Run the complete 5-step pipeline: merge -> compile -> verify -> pack -> blackbox
bash unified_module_system/build.sh --all

# Or execute individual stages:
bash unified_module_system/build.sh --merge     # [1/5] Merge HSNW + DLC sources -> module_system/
bash unified_module_system/build.sh --compile   # [2/5] Compile module_system -> _build_out/
bash unified_module_system/build.sh --verify    # [3/5] Verify build, 7,668 global freeze & invariants
bash unified_module_system/build.sh --pack      # [4/5] Package unified mod -> GloriaSinica_Unified/
bash unified_module_system/build.sh --blackbox  # [5/5] Run 33/33 independent blackbox checks
```

Expected pass criteria:
- Step 3 (`--verify`): `ALL PASS` (0 compile errors, exact 7,668 global prefix freeze, all port invariants & water guards verified).
- Step 5 (`--blackbox`): `33/33 PASS, 0 FAILED`.

---

## Deployment & Linux Shader Switching

### Deploying to Warband 1.174 `Modules/`

Package directly into your Mount & Blade: Warband `Modules/` directory (heavy assets are hardlinked on the same filesystem while writable configs/CSVs/scripts stay write-isolated with `nlink == 1`):

```bash
python3 -B unified_module_system/tools/build_unified_mod.py \
  --dst "<WARBAND_DIR>/Modules/GloriaSinica_Unified" \
  --force
```

*(Alternatively, copy a pre-built `GloriaSinica_Unified/` release archive or build output directly into `<WARBAND_DIR>/Modules/GloriaSinica_Unified/`.)*

### Prebuilt Releases

Pre-packaged playable builds (`wse2` default shader profile, 33/33 blackbox checks passing) are published on [GitHub Releases](https://github.com/wxm0394/GloriaSinica/releases):

| Release | Archive | Unpacked Size | Compressed Size | SHA-256 |
| :--- | :--- | :---: | :---: | :--- |
| [`v0.1.0`](https://github.com/wxm0394/GloriaSinica/releases/tag/v0.1.0) | `GloriaSinica_Unified-v0.1.0.7z` | 1,812 MiB (4,634 files) | 734 MiB | `ee50c84c7125717cbbb5cc466c91342837c85bb486fff4994ed3ca317a14b98c` |

Extract `GloriaSinica_Unified/` directly into `<WARBAND_DIR>/Modules/`. Linux native players should run `python3 switch_shader_profile.py linux_full` inside the extracted folder (see below).

### Switching to Native Linux OpenGL Shaders (`linux_full`)

Packaged builds default to the `wse2` shader profile. Before launching under native Linux `mb_warband_linux`, switch the deployed mod directory to `linux_full` (original BRFs are atomically backed up to `_wse2_orig_brf/` via hardlinks without modifying source `CommonRes/`):

```bash
cd "<WARBAND_DIR>/Modules/GloriaSinica_Unified"
python3 switch_shader_profile.py linux_full
```

To restore the default `wse2` profile at any time:

```bash
cd "<WARBAND_DIR>/Modules/GloriaSinica_Unified"
python3 switch_shader_profile.py wse2
```

---

## Third-Party Copyright & Content Disclaimer

- This repository distributes **only** original engineering scripts, decompilation/merge/verification tooling, GLSL shader translations, and Module System source transformations.
- **No commercial executables, DLLs, compiled `.fxo` binaries, or proprietary heavy assets** (`.brf`, `.dds`, `.sco`, `.ogg`, etc.) from *Gloria Sinica: Han–Xiongnu Wars* or *Mount & Blade: Warband* are included in this repository's git history.
- *Gloria Sinica: Han–Xiongnu Wars* and *Mount & Blade: Warband* are the intellectual property of their respective creators and publishers. You must own a legitimate copy of the original game files to package and run the unified mod.
