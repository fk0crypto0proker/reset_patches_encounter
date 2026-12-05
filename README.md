# Elden Ring Save Helper

[中文](#中文) | [English](#english)

面向 Windows / Steam 的《艾尔登法环》存档急救与管理工具（桌面图形版，免装环境直接运行）。  
A standalone Windows desktop tool for repairing and managing Steam *Elden Ring* saves — no environment setup required.

---

## 中文

### 支持环境

- Windows / Steam
- 游戏版本：App Ver. 1.17.2（角色存档版本 `262`）
- 注：存档重签名功能支持任意版本的完整 PC BND4 存档。

### 主要功能

- **自动识别存档与角色**：自动定位 `%APPDATA%\EldenRing\<SteamID>\ER0000.sl2`，展示全部槽位（Slot 0-9）的角色名、等级、持有卢恩与版本状态，实时检测游戏是否关闭。
- **帕奇误杀重置**：一键重置蒙流洞窟初遇，并支持游戏后只读验证投降状态是否写回。
- **NPC 误伤敌对修复**：内置 24 个常见 NPC 状态查看与一键恢复友善（自动拦截已死亡 NPC，不改任务进度）。
- **卢恩修改**：只修改当前持有卢恩并重算 MD5，不改动累计卢恩与角色属性。
- **存档重签名**：将外部存档一键重签为本机 SteamID64（绝不覆盖源文件）。
- **自动双备份与一键回滚**：每次原地修改前自动备份 `ER0000.sl2` 与 `.bak`，可在界面内一键校验 SHA-256 并恢复。

### 使用步骤

1. **完全退出游戏**（建议暂时关闭 Steam 云同步，首次测试离线进游戏）。
2. 下载并双击打开 `EldenRingSaveHelper.exe`（无需安装 Python 或打开命令行）。
3. 确认顶部存档路径与右上角 **“游戏已关闭”** 提示，在列表中点选要操作的角色槽位。
4. 切换到对应功能标签页点击按钮执行操作；如需恢复，在 **“备份与一键回滚”** 中选中记录一键还原。

> **帕奇重置游戏内操作**：进游戏前往蒙流洞窟开宝箱 → 将帕奇打到约半血立即停手 → 等待投降台词并确认存活 → 退回标题画面并关闭游戏 → 回到工具点击 **“验证投降状态”**。

### 从源码运行 / 自行打包（可选）

```powershell
# 直接运行桌面 GUI
python .\elden_ring_save_gui.py

# 打包为免环境单文件 dist\EldenRingSaveHelper.exe
.\build_exe.ps1
```

### 声明

- **本项目仅用于技术学习与交流，严禁用于任何商业用途或违反游戏服务条款的行为。**
- 修改存档始终存在损坏或联机风控风险，请务必妥善保留自动备份，使用本工具产生的一切后果由使用者自行承担。
- 本项目与 FromSoftware、Bandai Namco Entertainment、Valve 无任何关联。

---

## English

### Supported Environment

- Windows / Steam
- Game version: App Ver. 1.17.2 (character save version `262`)
- Note: Save re-signing works with any complete PC BND4 save version.

### Features

- **Auto-detect Saves & Slots**: Automatically locates `%APPDATA%\EldenRing\<SteamID>\ER0000.sl2`, displays all character slots (Slot 0-9) with name, level, held runes, and compatibility status, and checks whether `eldenring.exe` is running.
- **Patches Encounter Reset**: One-click reset for Patches' Murkwater Cave encounter, plus read-only post-surrender verification.
- **NPC Hostility Repair**: Inspect and pacify 24 built-in living NPCs (blocks dead NPCs and preserves quest flags).
- **Held Runes Editor**: Edits only currently held runes and recalculates the slot MD5 without touching rune memory or stats.
- **Save Re-signing**: Re-signs external saves to your local SteamID64 without overwriting the source file.
- **Automatic Backup & One-Click Rollback**: Atomically backs up both `ER0000.sl2` and `.bak` before every live edit, with SHA-256 verified one-click restore in the GUI.

### Quick Steps

1. **Fully close the game** (temporarily disabling Steam Cloud and testing offline first is recommended).
2. Download and double-click `EldenRingSaveHelper.exe` (no Python installation or terminal required).
3. Verify the detected save path and make sure the status indicator shows the game is closed, then select a character slot.
4. Open the desired tab and click the action button. To undo any change, use the **Backup & Rollback** tab.

> **In-game step for Patches reset**: Load the character → open the chest in Murkwater Cave → stop attacking near half health → wait for Patches to surrender → quit to title and close the game → click **Verify Surrender State** in the tool.

### Run or Build from Source (Optional)

```powershell
# Launch the desktop GUI
python .\elden_ring_save_gui.py

# Build standalone dist\EldenRingSaveHelper.exe
.\build_exe.ps1
```

### Disclaimer

- **This project is provided strictly for educational and research purposes only.**
- Save editing carries inherent risks of save corruption, cloud conflicts, or online-service restrictions. Keep your backups and use at your own risk.
- This project is not affiliated with FromSoftware, Bandai Namco Entertainment, or Valve.
