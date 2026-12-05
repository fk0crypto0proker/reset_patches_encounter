#!/usr/bin/env python3
"""Unified core save-inspection, repair, resign, backup, and rollback engine for Elden Ring PC saves."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import struct
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# Constants (verified for Elden Ring PC Steam App Ver. 1.17.2 / Save Ver. 262)
# ---------------------------------------------------------------------------

HEADER_SIZE = 0x300
SLOT_SIZE = 0x280000
SLOT_RECORD_SIZE = 0x10 + SLOT_SIZE
SLOT_COUNT = 10

SUPPORTED_SAVE_VERSION = 262
SUPPORTED_APP_VERSION = "1.17.2"
MAX_RUNES = 999_999_999

GA_ITEM_LIST_START = 0x20
GA_ITEM_COUNT = 5120  # 0x1400
GA_ITEM_BASE_SIZE = 8
ITEM_TYPE_WEAPON = 0x80000000
ITEM_TYPE_ARMOR = 0x90000000

PLAYER_LEVEL_OFFSET = 0x60
PLAYER_RUNES_OFFSET = 0x64
PLAYER_RUNES_MEMORY_OFFSET = 0x68
PLAYER_NAME_OFFSET = 0x94
PLAYER_NAME_SIZE = 32

USER_DATA10_CHECKSUM_OFFSET = 0x19003A0
USER_DATA10_DATA_OFFSET = 0x19003B0
USER_DATA10_SIZE = 0x60000
USER_DATA11_CHECKSUM_OFFSET = 0x19603B0
USER_DATA11_DATA_OFFSET = USER_DATA11_CHECKSUM_OFFSET + 0x10

PROFILE_NAME_START = 0x1901D0E
PROFILE_NAME_STRIDE = 588
PROFILE_NAME_SIZE = 32
PROFILE_LEVEL_OFFSET = 0x22

STEAMID64_MIN = 0x0110000100000000
STEAMID64_MAX = STEAMID64_MIN + (1 << 32)

# Deterministic slot layout after GaItems (Save Version 262)
GA_ITEMS_TO_PROJECTILES = 0x94CC
PROJECTILES_TO_REGIONS = 0x62E7
REGIONS_TO_ACQUIRED_ITEMS = 0x10B1
ACQUIRED_ITEMS_SIZE = 8 + 7000 * 16
TUTORIAL_HEADER = struct.pack("<II", 0x100AE, 0x400)
TUTORIAL_DATA_SIZE = 0x408
PRE_EVENT_FLAGS_SIZE = 0x1D
EVENT_FLAGS_SIZE = 0x1BF99F

FAMILY_WORLD_STATE_B = 117_192
FAMILY_LEGACY_DUNGEON = 1_500_567
FAMILY_LEGACY_DUNGEON_PICKUP = 1_500_442
LEGACY_SLOT_STRIDE = 1125
LEGACY_ALLOC_SLOTS = {3100: 110}

PATCHES_SIMPLE_FLAGS = {
    1232: False, 3680: False, 3681: False, 3682: True, 3683: False,
    3684: False, 3685: True, 3686: False, 3687: False, 3688: False,
    3689: False, 3690: False, 3691: False, 3692: False, 3693: False,
    3694: False, 3695: False, 9232: False,
}
PATCHES_MAP_FLAGS = {
    31000800: False, 31000801: False, 31000811: False, 31000850: False,
    31007010: False, 31008521: False, 31008820: False, 31009210: False,
}
PATCHES_VERIFY_FLAGS = {
    3682: True, 3683: False, 3685: True, 3691: False,
    31000800: False, 31000801: False, 31000850: False,
}
PATCHES_POST_SURRENDER_FLAGS = {
    3680: True,
    3682: False,
    3683: False,
    31000800: True,
    31000801: False,
    31000850: False,
}

HOSTILITY_SOURCE = (
    "https://github.com/The-Grand-Archives/Elden-Ring-CT-TGA/"
    "tree/master/CheatTable/CheatEntries/Open%20-%20The%20Grand%20Archives%20-%20"
    "Elden%20Ring/Event%20Flags"
)
QUEST_SOURCE = (
    "https://github.com/Hapfel1/er-save-manager/blob/main/"
    "src/er_save_manager/data/quest_flags.json"
)

BACKUP_CATEGORIES = {
    "PatchesEncounterResetBackups": ("帕奇初遇重置", "repair_report.json"),
    "NpcHostilityRepairBackups": ("NPC 敌对修复", "npc_hostility_repair_report.json"),
    "RuneEditorBackups": ("卢恩修改", "rune_edit_report.json"),
    "ManualSaveBackups": ("手动备份", "manual_backup_report.json"),
}


class SaveToolError(RuntimeError):
    """Domain error raised when validation, parsing, or installation fails safely."""


@dataclass(frozen=True)
class NpcFlags:
    key: str
    name: str
    friendly: int
    hostile: int
    dead: int
    aliases: tuple[str, ...] = ()


NPCS: tuple[NpcFlags, ...] = (
    NpcFlags("patches", "Patches / 帕奇", 3680, 3681, 3683, ("帕奇",)),
    NpcFlags("diallos", "Diallos / 狄亚洛斯", 3440, 3441, 3443, ("狄亚洛斯",)),
    NpcFlags("alexander", "Alexander / 亚历山大", 3660, 3661, 3663, ("亚历山大",)),
    NpcFlags("bernahl", "Bernahl / 贝纳尔", 3880, 3881, 3883, ("贝纳尔",)),
    NpcFlags("blaidd", "Blaidd / 布莱泽", 3600, 3601, 3603, ("布莱泽",)),
    NpcFlags("boc", "Boc / 柏克", 3940, 3941, 3943, ("柏克",)),
    NpcFlags("boggart", "Blackguard Boggart / 流氓", 4140, 4141, 4143, ("blackguard", "流氓")),
    NpcFlags("d", "D, Hunter of the Dead / D", 4040, 4041, 4043, ("hunterofthedead",)),
    NpcFlags("edgar", "Edgar / 艾德格", 3400, 3401, 3403, ("艾德格",)),
    NpcFlags("gostoc", "Gatekeeper Gostoc / 葛托克", 3260, 3261, 3263, ("gatekeeper", "葛托克")),
    NpcFlags("irinahyetta", "Irina / Hyetta / 伊蕾娜、海妲", 3380, 3381, 3383, ("irina", "hyetta", "伊蕾娜", "海妲")),
    NpcFlags("kenneth", "Kenneth Haight / 肯尼斯", 3580, 3581, 3583, ("kennethhaight", "肯尼斯")),
    NpcFlags("nepheli", "Nepheli Loux / 涅斐丽", 4220, 4221, 4223, ("nepheliloux", "涅斐丽")),
    NpcFlags("thops", "Thops / 托普斯", 3800, 3801, 3803, ("托普斯",)),
    NpcFlags("varre", "Varré / 白面具梵雷", 3180, 3181, 3183, ("varré", "梵雷", "白面具梵雷")),
    NpcFlags("yura", "Yura / 尤拉", 3620, 3621, 3623, ("尤拉",)),
    NpcFlags("kale", "Kalé / 艾雷教堂商人咖列", 4700, 4701, 4703, ("kalé", "咖列")),
    NpcFlags("merchant1", "Nomadic Merchant 1 (Limgrave) / 宁姆格福流浪商人1", 4720, 4721, 4723),
    NpcFlags("merchant2", "Nomadic Merchant 2 (Limgrave) / 宁姆格福流浪商人2", 4725, 4726, 4728),
    NpcFlags("merchant3", "Nomadic Merchant 3 (Limgrave) / 宁姆格福流浪商人3", 4730, 4731, 4733),
    NpcFlags("merchant4", "Nomadic Merchant 4 (Weeping Peninsula) / 啜泣半岛流浪商人", 4739, 4736, 4738),
    NpcFlags("isolatedmerchant1", "Isolated Merchant 1 (Weeping Peninsula) / 啜泣半岛隐居商人", 4745, 4746, 4748),
    NpcFlags("merchant5", "Nomadic Merchant 5 (Liurnia) / 利耶尼亚流浪商人", 4740, 4741, 4743),
    NpcFlags("isolatedmerchant2", "Isolated Merchant 2 (Liurnia) / 利耶尼亚隐居商人", 4750, 4751, 4753),
)


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def current_hash(path: Path) -> str:
    try:
        return sha256_file(path) if path.is_file() else "MISSING"
    except OSError as exc:
        return f"UNREADABLE ({exc})"


def u32(data: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def decode_name(raw: bytes) -> str:
    return raw.decode("utf-16le", errors="replace").split("\0", 1)[0]


def slot_bounds(slot_index: int) -> tuple[int, int]:
    if not 0 <= slot_index < SLOT_COUNT:
        raise SaveToolError(f"Slot 必须在 0-9 之间：{slot_index}")
    record_start = HEADER_SIZE + slot_index * SLOT_RECORD_SIZE
    return record_start, record_start + 0x10


def validate_steam_id(steam_id: int) -> int:
    if not STEAMID64_MIN <= steam_id < STEAMID64_MAX:
        raise SaveToolError(f"无效的个人 SteamID64：{steam_id}")
    return steam_id


def parse_rune_value(text: str) -> int:
    normalized = text.replace(",", "").replace("_", "").strip()
    if not normalized:
        raise SaveToolError("请输入卢恩数量。")
    try:
        value = int(normalized, 10)
    except ValueError as exc:
        raise SaveToolError("卢恩数量必须是十进制整数。") from exc
    if not 0 <= value <= MAX_RUNES:
        raise SaveToolError(f"卢恩数量必须在 0 - {MAX_RUNES:,} 之间。")
    return value


# ---------------------------------------------------------------------------
# Process & filesystem discovery
# ---------------------------------------------------------------------------

def is_game_running() -> bool:
    if os.name != "nt":
        return False
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq eldenring.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise SaveToolError(f"无法检查游戏进程状态：{exc}") from exc
    if result.returncode != 0:
        raise SaveToolError(f"无法检查 eldenring.exe 是否运行：{result.stderr.strip()}")
    return any(
        any("eldenring.exe" in field.lower() for field in row)
        for row in csv.reader(result.stdout.splitlines())
    )


def require_game_closed() -> None:
    if is_game_running():
        raise SaveToolError("检测到 eldenring.exe 正在运行！请先完全退出游戏后再执行修改或恢复。")


def elden_ring_root() -> Path | None:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    root = Path(appdata) / "EldenRing"
    return root if root.is_dir() else None


def discover_local_saves() -> list[Path]:
    root = elden_ring_root()
    if root is None:
        return []
    saves: list[Path] = []
    for directory in root.iterdir():
        if directory.is_dir() and directory.name.isdigit():
            save = directory / "ER0000.sl2"
            if save.is_file():
                saves.append(save.resolve())
    return sorted(saves, key=lambda path: path.parent.name)


def discover_local_steam_ids() -> list[int]:
    root = elden_ring_root()
    if root is None:
        return []
    steam_ids: list[int] = []
    for directory in root.iterdir():
        if directory.is_dir() and directory.name.isdigit():
            steam_id = int(directory.name)
            if STEAMID64_MIN <= steam_id < STEAMID64_MAX:
                steam_ids.append(steam_id)
    return sorted(set(steam_ids))


def is_live_steam_save(save: Path) -> bool:
    save = save.resolve()
    return (
        save.is_file()
        and save.name.lower() == "er0000.sl2"
        and save.parent.name.isdigit()
        and save.parent.parent.name.lower() == "eldenring"
    )


# ---------------------------------------------------------------------------
# BND4 checksums & SteamID
# ---------------------------------------------------------------------------

def checksum_status(data: bytes) -> list[dict[str, Any]]:
    if data[:4] != b"BND4" or len(data) <= USER_DATA11_DATA_OFFSET:
        raise SaveToolError("不是受支持的完整 PC BND4 存档文件（ER0000.sl2）。")
    entries: list[dict[str, Any]] = []
    for slot_index in range(SLOT_COUNT):
        checksum_offset, data_offset = slot_bounds(slot_index)
        payload = data[data_offset:data_offset + SLOT_SIZE]
        entries.append({
            "name": f"Slot {slot_index}",
            "valid": len(payload) == SLOT_SIZE
            and hashlib.md5(payload).digest() == data[checksum_offset:data_offset],
        })
    user_data10 = data[USER_DATA10_DATA_OFFSET:USER_DATA10_DATA_OFFSET + USER_DATA10_SIZE]
    entries.append({
        "name": "UserData10",
        "valid": len(user_data10) == USER_DATA10_SIZE
        and hashlib.md5(user_data10).digest()
        == data[USER_DATA10_CHECKSUM_OFFSET:USER_DATA10_DATA_OFFSET],
    })
    user_data11 = data[USER_DATA11_DATA_OFFSET:]
    entries.append({
        "name": "UserData11",
        "valid": bool(user_data11)
        and hashlib.md5(user_data11).digest()
        == data[USER_DATA11_CHECKSUM_OFFSET:USER_DATA11_DATA_OFFSET],
    })
    return entries


def require_valid_checksums(data: bytes) -> None:
    invalid = [entry["name"] for entry in checksum_status(data) if not entry["valid"]]
    if invalid:
        raise SaveToolError(f"存档 MD5 校验失败，已拒绝操作：{', '.join(invalid)}")


def recalculate_all_checksums(data: bytearray) -> None:
    for index in range(SLOT_COUNT):
        checksum_offset, data_offset = slot_bounds(index)
        data[checksum_offset:data_offset] = hashlib.md5(
            data[data_offset:data_offset + SLOT_SIZE]
        ).digest()
    data[USER_DATA10_CHECKSUM_OFFSET:USER_DATA10_DATA_OFFSET] = hashlib.md5(
        data[USER_DATA10_DATA_OFFSET:USER_DATA10_DATA_OFFSET + USER_DATA10_SIZE]
    ).digest()
    data[USER_DATA11_CHECKSUM_OFFSET:USER_DATA11_DATA_OFFSET] = hashlib.md5(
        data[USER_DATA11_DATA_OFFSET:]
    ).digest()


def embedded_steam_id(data: bytes) -> int:
    if len(data) < USER_DATA10_DATA_OFFSET + 12:
        raise SaveToolError("存档过短，无法读取内置 SteamID64。")
    return struct.unpack_from("<Q", data, USER_DATA10_DATA_OFFSET + 4)[0]


def find_all(data: bytes | bytearray, needle: bytes) -> list[int]:
    offsets: list[int] = []
    start = 0
    while True:
        offset = data.find(needle, start)
        if offset < 0:
            return offsets
        offsets.append(offset)
        start = offset + len(needle)


# ---------------------------------------------------------------------------
# Slot structure parsing (unified deterministic layout parser)
# ---------------------------------------------------------------------------

def profile_summary(data: bytes, slot_index: int) -> tuple[str, int]:
    name_offset = PROFILE_NAME_START + slot_index * PROFILE_NAME_STRIDE
    name = decode_name(data[name_offset:name_offset + PROFILE_NAME_SIZE])
    level = struct.unpack_from("<i", data, name_offset + PROFILE_LEVEL_OFFSET)[0]
    return name, level


def find_ga_items_end(slot: bytes | bytearray) -> int | None:
    """Walk the 5120-entry GaItem table; PlayerGameData starts immediately after."""
    if len(slot) < GA_ITEM_LIST_START + GA_ITEM_BASE_SIZE:
        return None
    pos = 8 + (0x8 if u32(slot, 0) == 81 else 0x18)
    for _ in range(GA_ITEM_COUNT):
        if pos + GA_ITEM_BASE_SIZE > len(slot):
            return None
        handle, item_id = struct.unpack_from("<II", slot, pos)
        pos += GA_ITEM_BASE_SIZE
        if handle == 0 or item_id in (0, 0xFFFFFFFF):
            continue
        handle_type = handle & 0xF0000000
        if handle_type == ITEM_TYPE_WEAPON:
            pos += 13
        elif handle_type == ITEM_TYPE_ARMOR:
            pos += 8
        if pos > len(slot):
            return None
    return pos


def find_event_flags_start(slot: bytes | bytearray, ga_end: int) -> int | None:
    """Deterministically locate EventFlags using the TutorialData header anchor."""
    projectiles = ga_end + GA_ITEMS_TO_PROJECTILES
    if projectiles + 4 > len(slot):
        return None
    regions = projectiles + 4 + u32(slot, projectiles) * 8 + PROJECTILES_TO_REGIONS
    if regions + 4 > len(slot):
        return None
    acquired_items = regions + 4 + u32(slot, regions) * 4 + REGIONS_TO_ACQUIRED_ITEMS
    tutorial = acquired_items + ACQUIRED_ITEMS_SIZE
    event_flags = tutorial + TUTORIAL_DATA_SIZE + PRE_EVENT_FLAGS_SIZE
    if event_flags + EVENT_FLAGS_SIZE > len(slot):
        return None
    if slot[tutorial:tutorial + len(TUTORIAL_HEADER)] != TUTORIAL_HEADER:
        return None
    return event_flags


def map_flag_location(flag_id: int, origin: int) -> tuple[int, int]:
    prefix = flag_id // 10_000
    if prefix not in LEGACY_ALLOC_SLOTS:
        raise SaveToolError(f"不支持的地图旗标：{flag_id}")
    local_id = flag_id % 10_000
    family = FAMILY_LEGACY_DUNGEON if local_id < 7000 else FAMILY_LEGACY_DUNGEON_PICKUP
    offset = origin + family + LEGACY_ALLOC_SLOTS[prefix] * LEGACY_SLOT_STRIDE + local_id // 8
    return offset, 7 - local_id % 8


def prepare_slot_families(data: bytes, slot_index: int) -> tuple[int, int, bytearray, dict[str, int]]:
    """Validate slot and deterministically resolve its EventFlags block."""
    record_start, slot_start = slot_bounds(slot_index)
    slot = bytearray(data[slot_start:slot_start + SLOT_SIZE])
    if len(slot) != SLOT_SIZE:
        raise SaveToolError(f"Slot {slot_index} 数据不完整。")
    version = u32(slot, 0)
    if version == 0:
        raise SaveToolError(f"Slot {slot_index} 为空槽位。")
    if version != SUPPORTED_SAVE_VERSION:
        raise SaveToolError(
            f"Slot {slot_index} 存档版本为 {version}；当前仅支持版本 {SUPPORTED_SAVE_VERSION}（App Ver. {SUPPORTED_APP_VERSION}）。"
        )
    if hashlib.md5(slot).digest() != data[record_start:slot_start]:
        raise SaveToolError(f"Slot {slot_index} 原存档 MD5 无效，已拒绝修改。")

    ga_end = find_ga_items_end(slot)
    if ga_end is None:
        raise SaveToolError(f"Slot {slot_index} 无法定位 GaItems 边界。")
    event_flags = find_event_flags_start(slot, ga_end)
    if event_flags is None:
        raise SaveToolError(f"Slot {slot_index} 存档结构校验失败，无法定位事件旗标起点。")

    origin = event_flags - FAMILY_WORLD_STATE_B
    dungeon_base = origin + FAMILY_LEGACY_DUNGEON
    dungeon_pickup_base = origin + FAMILY_LEGACY_DUNGEON_PICKUP
    for base in (event_flags, dungeon_base, dungeon_pickup_base):
        if not 0 <= base < len(slot):
            raise SaveToolError("事件旗标 family 超出槽位边界。")

    families = {
        "origin": origin,
        "world_state": event_flags,
        "dungeon": dungeon_base,
        "dungeon_pickup": dungeon_pickup_base,
        "ga_end": ga_end,
    }
    return record_start, slot_start, slot, families


def flag_location(slot: bytes | bytearray, flag_id: int, families: dict[str, int]) -> tuple[int, int]:
    if flag_id < 1_000_000:
        offset = families["world_state"] + flag_id // 8
        bit = 7 - flag_id % 8
    else:
        offset, bit = map_flag_location(flag_id, families["origin"])
    event_flags = families["world_state"]
    if not event_flags <= offset < event_flags + EVENT_FLAGS_SIZE or not 0 <= offset < len(slot):
        raise SaveToolError(f"旗标偏移超出事件旗标范围：{flag_id}")
    return offset, bit


def get_flag(slot: bytes | bytearray, flag_id: int, families: dict[str, int]) -> bool:
    offset, bit = flag_location(slot, flag_id, families)
    return bool(slot[offset] & (1 << bit))


def set_flag(slot: bytearray, flag_id: int, families: dict[str, int], value: bool) -> tuple[int, int, int, int]:
    offset, bit = flag_location(slot, flag_id, families)
    before = slot[offset]
    mask = 1 << bit
    slot[offset] = before | mask if value else before & ~mask
    return offset, bit, before, slot[offset]


# ---------------------------------------------------------------------------
# High-level save inspection (never crashes on mixed/old slot versions)
# ---------------------------------------------------------------------------

def inspect_slot(data: bytes, slot_index: int) -> dict[str, Any]:
    record_start, slot_start = slot_bounds(slot_index)
    slot = data[slot_start:slot_start + SLOT_SIZE]
    if len(slot) != SLOT_SIZE:
        raise SaveToolError("存档槽位不完整。")

    version = u32(slot, 0)
    md5_valid = hashlib.md5(slot).digest() == data[record_start:slot_start]
    summary_name, summary_level = profile_summary(data, slot_index)

    if version == 0:
        return {
            "slot": slot_index,
            "occupied": False,
            "name": "",
            "level": 0,
            "version": 0,
            "md5_valid": md5_valid,
            "runes": None,
            "runes_memory": None,
            "runes_offset": None,
            "supported": False,
            "status_text": "空槽位",
            "unsupported_reason": "空槽位",
        }

    info: dict[str, Any] = {
        "slot": slot_index,
        "occupied": True,
        "name": summary_name or "(未命名)",
        "level": summary_level,
        "version": version,
        "md5_valid": md5_valid,
        "runes": None,
        "runes_memory": None,
        "runes_offset": None,
        "supported": False,
        "status_text": "",
        "unsupported_reason": "",
    }

    if not md5_valid:
        info["status_text"] = "MD5 异常"
        info["unsupported_reason"] = "槽位 MD5 校验失败"
        return info

    if version != SUPPORTED_SAVE_VERSION:
        info["status_text"] = f"旧版本 ({version})"
        info["unsupported_reason"] = (
            f"存档版本 {version}（仅支持 {SUPPORTED_SAVE_VERSION} / App Ver. {SUPPORTED_APP_VERSION}，但可用于重签名）"
        )
        return info

    ga_end = find_ga_items_end(slot)
    if ga_end is None or ga_end + PLAYER_NAME_OFFSET + PLAYER_NAME_SIZE > len(slot):
        info["status_text"] = "结构异常"
        info["unsupported_reason"] = "无法定位玩家数据结构"
        return info

    player_name = decode_name(
        slot[ga_end + PLAYER_NAME_OFFSET:ga_end + PLAYER_NAME_OFFSET + PLAYER_NAME_SIZE]
    )
    player_level = u32(slot, ga_end + PLAYER_LEVEL_OFFSET)
    runes_offset = ga_end + PLAYER_RUNES_OFFSET
    runes = u32(slot, runes_offset)
    runes_memory = u32(slot, ga_end + PLAYER_RUNES_MEMORY_OFFSET)

    if player_name != summary_name or player_level != summary_level:
        info["status_text"] = "数据不一致"
        info["unsupported_reason"] = "玩家数据与 ProfileSummary 不一致"
        return info

    event_flags = find_event_flags_start(slot, ga_end)
    if event_flags is None:
        info["status_text"] = "旗标定位失败"
        info["unsupported_reason"] = "无法通过锚点定位事件旗标"
        return info

    info.update({
        "name": player_name or "(未命名)",
        "level": player_level,
        "runes": runes,
        "runes_memory": runes_memory,
        "runes_offset": runes_offset,
        "supported": True,
        "status_text": "正常 (可修改)",
        "unsupported_reason": "",
    })
    return info


def inspect_save(save_path: Path) -> dict[str, Any]:
    path = save_path.expanduser().resolve()
    if not path.is_file():
        raise SaveToolError(f"找不到存档文件：{path}")
    data = path.read_bytes()
    checks = checksum_status(data)
    all_valid = all(entry["valid"] for entry in checks)
    invalid_names = [entry["name"] for entry in checks if not entry["valid"]]
    try:
        steam_id = embedded_steam_id(data)
    except SaveToolError:
        steam_id = None

    slots = [inspect_slot(data, idx) for idx in range(SLOT_COUNT)]
    occupied = [s for s in slots if s["occupied"]]
    stat = path.stat()
    bak_path = path.with_name(path.name + ".bak")

    return {
        "path": path,
        "size_bytes": stat.st_size,
        "modified_str": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "is_live": is_live_steam_save(path),
        "has_bak": bak_path.is_file(),
        "steam_id": steam_id,
        "checksums_ok": all_valid,
        "invalid_checksums": invalid_names,
        "slots": slots,
        "occupied_count": len(occupied),
        "raw_data": data,
    }


# ---------------------------------------------------------------------------
# Feature 1: Patches Murkwater Cave encounter reset & verification
# ---------------------------------------------------------------------------

def inspect_patches_status(data: bytes, slot_index: int) -> dict[str, Any]:
    _, _, slot, families = prepare_slot_families(data, slot_index)
    friendly = get_flag(slot, 3680, families)
    hostile = get_flag(slot, 3681, families)
    initial_wait = get_flag(slot, 3682, families)
    dead = get_flag(slot, 3683, families)
    boss_defeated = get_flag(slot, 31000800, families)

    post_surrender = {
        fid: get_flag(slot, fid, families) for fid in PATCHES_POST_SURRENDER_FLAGS
    }
    is_post_surrender = all(
        post_surrender[fid] == expected for fid, expected in PATCHES_POST_SURRENDER_FLAGS.items()
    )
    is_ready_for_encounter = all(
        get_flag(slot, fid, families) == expected for fid, expected in PATCHES_VERIFY_FLAGS.items()
    )

    if dead:
        summary = "已死亡（可重置蒙流洞窟初遇）"
    elif is_post_surrender:
        summary = "已投降存活（状态已写入磁盘）"
    elif is_ready_for_encounter:
        summary = "已就绪（前往蒙流洞窟开宝箱即可触发初遇）"
    elif hostile:
        summary = "敌对中（存活）"
    elif friendly:
        summary = "友善存活"
    else:
        summary = "未触发或其它阶段"

    return {
        "summary": summary,
        "friendly": friendly,
        "hostile": hostile,
        "initial_wait": initial_wait,
        "dead": dead,
        "boss_defeated": boss_defeated,
        "is_ready_for_encounter": is_ready_for_encounter,
        "is_post_surrender": is_post_surrender,
        "post_surrender_flags": post_surrender,
    }


def build_patches_reset_candidate(source: bytes, slot_index: int) -> tuple[bytes, dict[str, Any]]:
    require_valid_checksums(source)
    data = bytearray(source)
    record_start, slot_start, slot, families = prepare_slot_families(source, slot_index)

    changes: list[dict[str, Any]] = []
    for flag_id, value in PATCHES_SIMPLE_FLAGS.items():
        offset, bit, before, after = set_flag(slot, flag_id, families, value)
        if before != after:
            changes.append({"id": flag_id, "value": value, "slot_offset": offset, "bit": bit})
    for flag_id, value in PATCHES_MAP_FLAGS.items():
        offset, bit, before, after = set_flag(slot, flag_id, families, value)
        if before != after:
            changes.append({"id": flag_id, "value": value, "slot_offset": offset, "bit": bit})

    data[record_start:slot_start] = hashlib.md5(slot).digest()
    data[slot_start:slot_start + SLOT_SIZE] = slot
    candidate = bytes(data)

    require_valid_checksums(candidate)
    _, _, verify_slot, verify_families = prepare_slot_families(candidate, slot_index)
    if verify_families != families:
        raise SaveToolError("候选存档的事件旗标起点发生意外变化。")

    incorrect = {
        fid: get_flag(verify_slot, fid, verify_families)
        for fid, expected in PATCHES_VERIFY_FLAGS.items()
        if get_flag(verify_slot, fid, verify_families) != expected
    }
    if incorrect:
        raise SaveToolError(f"候选存档旗标自检失败：{incorrect}")

    allowed = set(range(record_start, slot_start))
    allowed.update(slot_start + change["slot_offset"] for change in changes)
    unexpected = [
        idx for idx, (old, new) in enumerate(zip(source, candidate))
        if old != new and idx not in allowed
    ]
    if unexpected:
        raise SaveToolError(f"检测到目标旗标之外的意外字节变化：{unexpected[:8]}")

    info = inspect_slot(source, slot_index)
    report = {
        "operation": "patches_reset",
        "slot": slot_index,
        "character": info["name"],
        "level": info["level"],
        "save_version": info["version"],
        "supported_app_version": SUPPORTED_APP_VERSION,
        "flag_families": verify_families,
        "md5_verified": True,
        "changed": bool(changes),
        "effective_changes": changes,
        "verified_flags": {str(fid): expected for fid, expected in PATCHES_VERIFY_FLAGS.items()},
    }
    return candidate, report


# ---------------------------------------------------------------------------
# Feature 2: NPC hostility inspection & repair (unified deterministic parser)
# ---------------------------------------------------------------------------

def inspect_npc_status(data: bytes, slot_index: int, npc: NpcFlags) -> dict[str, Any]:
    _, _, slot, families = prepare_slot_families(data, slot_index)
    friendly = get_flag(slot, npc.friendly, families)
    hostile = get_flag(slot, npc.hostile, families)
    dead = get_flag(slot, npc.dead, families)

    if dead:
        state = "dead"
        state_cn = "已死亡（不可通过敌对修复复活）"
    elif hostile and not friendly:
        state = "hostile"
        state_cn = "敌对中（可修复为友善）"
    elif friendly and not hostile:
        state = "friendly"
        state_cn = "友善（正常）"
    elif friendly and hostile:
        state = "inconsistent-friendly-and-hostile"
        state_cn = "友善/敌对冲突（可修复）"
    else:
        state = "inactive-or-unknown"
        state_cn = "未激活/尚未遇见"

    return {
        "key": npc.key,
        "npc": npc.name,
        "friendly_flag": npc.friendly,
        "hostile_flag": npc.hostile,
        "dead_flag": npc.dead,
        "friendly": friendly,
        "hostile": hostile,
        "dead": dead,
        "state": state,
        "state_cn": state_cn,
    }


def inspect_all_npcs(data: bytes, slot_index: int) -> list[dict[str, Any]]:
    _, _, slot, families = prepare_slot_families(data, slot_index)
    results: list[dict[str, Any]] = []
    for npc in NPCS:
        friendly = get_flag(slot, npc.friendly, families)
        hostile = get_flag(slot, npc.hostile, families)
        dead = get_flag(slot, npc.dead, families)
        if dead:
            state, state_cn = "dead", "已死亡"
        elif hostile and not friendly:
            state, state_cn = "hostile", "敌对中（可修复）"
        elif friendly and not hostile:
            state, state_cn = "friendly", "友善"
        elif friendly and hostile:
            state, state_cn = "inconsistent-friendly-and-hostile", "状态冲突（可修复）"
        else:
            state, state_cn = "inactive-or-unknown", "未激活"
        results.append({
            "npc_obj": npc,
            "key": npc.key,
            "npc": npc.name,
            "friendly_flag": npc.friendly,
            "hostile_flag": npc.hostile,
            "dead_flag": npc.dead,
            "friendly": friendly,
            "hostile": hostile,
            "dead": dead,
            "state": state,
            "state_cn": state_cn,
        })
    return results


def build_npc_hostility_candidate(
    source: bytes, slot_index: int, npc: NpcFlags
) -> tuple[bytes, dict[str, Any]]:
    require_valid_checksums(source)
    before = inspect_npc_status(source, slot_index, npc)
    if before["dead"]:
        raise SaveToolError(
            f"{npc.name} 的死亡旗标（{npc.dead}）已启用；敌对修复不会复活死亡 NPC，已停止。"
        )
    if before["friendly"] and not before["hostile"]:
        info = inspect_slot(source, slot_index)
        return source, {
            "operation": "npc_hostility_repair",
            "slot": slot_index,
            "character": info["name"],
            "level": info["level"],
            "save_version": info["version"],
            "npc": npc.name,
            "before": before,
            "after": before,
            "changed": False,
            "checksums_verified": True,
        }

    record_start, slot_start, slot, families = prepare_slot_families(source, slot_index)
    off1, _, _, _ = set_flag(slot, npc.friendly, families, True)
    off2, _, _, _ = set_flag(slot, npc.hostile, families, False)
    changed_offsets = {off1, off2}

    candidate = bytearray(source)
    candidate[slot_start:slot_start + SLOT_SIZE] = slot
    candidate[record_start:slot_start] = hashlib.md5(slot).digest()
    result = bytes(candidate)

    require_valid_checksums(result)
    after = inspect_npc_status(result, slot_index, npc)
    if not after["friendly"] or after["hostile"] or after["dead"]:
        raise SaveToolError(f"候选存档的 NPC 状态自检失败：{after}")

    allowed = set(range(record_start, slot_start))
    absolute_data_offsets = {slot_start + off for off in changed_offsets}
    allowed.update(absolute_data_offsets)
    unexpected = [
        idx for idx, (old, new) in enumerate(zip(source, result))
        if old != new and idx not in allowed
    ]
    if unexpected:
        raise SaveToolError(f"检测到目标旗标之外的意外变化：{unexpected[:8]}")

    info = inspect_slot(source, slot_index)
    return result, {
        "operation": "npc_hostility_repair",
        "slot": slot_index,
        "character": info["name"],
        "level": info["level"],
        "save_version": info["version"],
        "npc": npc.name,
        "before": before,
        "after": after,
        "changed": True,
        "changed_slot_offsets": sorted(changed_offsets),
        "changed_absolute_offsets": sorted(absolute_data_offsets),
        "checksums_verified": True,
        "hostility_source": HOSTILITY_SOURCE,
        "quest_source": QUEST_SOURCE,
    }


# ---------------------------------------------------------------------------
# Feature 3: Held runes editor
# ---------------------------------------------------------------------------

def build_rune_edit_candidate(
    source: bytes, slot_index: int, new_runes: int
) -> tuple[bytes, dict[str, Any]]:
    if not 0 <= new_runes <= MAX_RUNES:
        raise SaveToolError(f"卢恩数量必须在 0 - {MAX_RUNES:,} 之间。")
    require_valid_checksums(source)
    before = inspect_slot(source, slot_index)
    if not before["occupied"]:
        raise SaveToolError(f"Slot {slot_index} 为空。")
    if not before["supported"] or before["runes_offset"] is None:
        raise SaveToolError(f"Slot {slot_index} 不支持修改：{before['unsupported_reason']}")

    if before["runes"] == new_runes:
        return source, {
            "operation": "rune_edit",
            "slot": slot_index,
            "character": before["name"],
            "level": before["level"],
            "save_version": before["version"],
            "old_runes": before["runes"],
            "new_runes": new_runes,
            "runes_memory": before["runes_memory"],
            "changed": False,
            "checksums_verified": True,
        }

    record_start, slot_start = slot_bounds(slot_index)
    absolute_runes_offset = slot_start + before["runes_offset"]
    candidate = bytearray(source)
    struct.pack_into("<I", candidate, absolute_runes_offset, new_runes)
    slot = candidate[slot_start:slot_start + SLOT_SIZE]
    candidate[record_start:slot_start] = hashlib.md5(slot).digest()
    result = bytes(candidate)

    require_valid_checksums(result)
    after = inspect_slot(result, slot_index)
    if after["runes"] != new_runes:
        raise SaveToolError("候选存档中的卢恩数量验证失败。")
    if after["runes_memory"] != before["runes_memory"]:
        raise SaveToolError("卢恩记忆发生意外变化，已停止。")

    allowed = set(range(record_start, slot_start))
    allowed.update(range(absolute_runes_offset, absolute_runes_offset + 4))
    unexpected = [
        idx for idx, (old, new) in enumerate(zip(source, result))
        if old != new and idx not in allowed
    ]
    if unexpected:
        raise SaveToolError(f"检测到目标字段之外的意外变化：{unexpected[:8]}")

    return result, {
        "operation": "rune_edit",
        "slot": slot_index,
        "character": before["name"],
        "level": before["level"],
        "save_version": before["version"],
        "old_runes": before["runes"],
        "new_runes": new_runes,
        "runes_memory": before["runes_memory"],
        "changed": True,
        "slot_runes_offset": before["runes_offset"],
        "absolute_runes_offset": absolute_runes_offset,
        "checksums_verified": True,
    }


# ---------------------------------------------------------------------------
# Feature 4: Save re-signing (works across all BND4 slot versions)
# ---------------------------------------------------------------------------

def build_resigned_candidate(source: bytes, new_steam_id: int) -> tuple[bytes, dict[str, Any]]:
    validate_steam_id(new_steam_id)
    require_valid_checksums(source)
    old_steam_id = embedded_steam_id(source)
    validate_steam_id(old_steam_id)
    old_bytes = struct.pack("<Q", old_steam_id)
    new_bytes = struct.pack("<Q", new_steam_id)
    old_offsets = find_all(source, old_bytes)
    if not old_offsets:
        raise SaveToolError("未在存档中找到原 SteamID64。")

    data = bytearray(source)
    for offset in old_offsets:
        data[offset:offset + 8] = new_bytes
    recalculate_all_checksums(data)
    candidate = bytes(data)

    require_valid_checksums(candidate)
    if old_steam_id != new_steam_id and find_all(candidate, old_bytes):
        raise SaveToolError("重签名后仍残留旧 SteamID。")
    new_offsets = find_all(candidate, new_bytes)
    if old_steam_id != new_steam_id and new_offsets != old_offsets:
        raise SaveToolError("重签名后的 SteamID 偏移位置异常。")

    return candidate, {
        "operation": "resign",
        "old_steamid64": old_steam_id,
        "new_steamid64": new_steam_id,
        "steamid_offsets": old_offsets,
        "checksums_verified": True,
    }


def write_new_file(path: Path, data: bytes) -> None:
    path = path.expanduser().resolve()
    if path.exists():
        raise SaveToolError(f"输出文件已存在，为防误覆盖已停止：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if sha256_file(temporary) != sha256_bytes(data):
            raise SaveToolError("写入文件后的哈希验证失败。")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def resign_to_file(source_path: Path, output_path: Path, new_steam_id: int) -> dict[str, Any]:
    source_path = source_path.expanduser().resolve()
    output_path = output_path.expanduser().resolve()
    if not source_path.is_file():
        raise SaveToolError(f"找不到来源存档：{source_path}")
    if output_path == source_path:
        raise SaveToolError("重签名输出路径不能覆盖来源文件。")
    candidate, report = build_resigned_candidate(source_path.read_bytes(), new_steam_id)
    write_new_file(output_path, candidate)
    report.update({
        "source": str(source_path),
        "output": str(output_path),
        "source_sha256": sha256_file(source_path),
        "output_sha256": sha256_file(output_path),
    })
    report_path = output_path.with_suffix(output_path.suffix + ".resign.json")
    if not report_path.exists():
        write_new_file(
            report_path,
            json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8"),
        )
    return report


# ---------------------------------------------------------------------------
# Feature 5: Atomic backup, safe live installation, and one-click rollback
# ---------------------------------------------------------------------------

def _write_verified(path: Path, data: bytes) -> None:
    with path.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    if sha256_file(path) != sha256_bytes(data):
        raise SaveToolError(f"临时文件写入校验失败：{path}")


def _create_backup_pair(main_save: Path, backup_save: Path, backup_dir: Path) -> tuple[str, str]:
    partial_dir = backup_dir.with_name(f".{backup_dir.name}.partial")
    partial_dir.mkdir(parents=True, exist_ok=False)
    main_hash = sha256_file(main_save)
    bak_hash = sha256_file(backup_save)
    try:
        main_copy = partial_dir / "ER0000.sl2"
        bak_copy = partial_dir / "ER0000.sl2.bak"
        shutil.copy2(main_save, main_copy)
        shutil.copy2(backup_save, bak_copy)
        if (
            sha256_file(main_save) != main_hash
            or sha256_file(backup_save) != bak_hash
            or sha256_file(main_copy) != main_hash
            or sha256_file(bak_copy) != bak_hash
        ):
            raise SaveToolError("备份文件 SHA-256 校验失败，未修改原存档。")
        partial_dir.rename(backup_dir)
    except Exception:
        shutil.rmtree(partial_dir, ignore_errors=True)
        raise
    return main_hash, bak_hash


def restore_backup_pair(
    main_save: Path,
    backup_save: Path,
    backup_dir: Path,
    expected_main_hash: str | None = None,
    expected_bak_hash: str | None = None,
) -> tuple[str, str]:
    require_game_closed()
    main_source = backup_dir / "ER0000.sl2"
    bak_source = backup_dir / "ER0000.sl2.bak"
    if not main_source.is_file() or not bak_source.is_file():
        raise SaveToolError("备份目录中缺少 ER0000.sl2 或 ER0000.sl2.bak，拒绝恢复。")

    actual_main_hash = sha256_file(main_source)
    actual_bak_hash = sha256_file(bak_source)
    if expected_main_hash and actual_main_hash != expected_main_hash:
        raise SaveToolError("备份中的 ER0000.sl2 哈希与记录不符，文件可能已损坏，拒绝恢复。")
    if expected_bak_hash and actual_bak_hash != expected_bak_hash:
        raise SaveToolError("备份中的 ER0000.sl2.bak 哈希与记录不符，文件可能已损坏，拒绝恢复。")

    # Validate backup save integrity before overwriting
    require_valid_checksums(main_source.read_bytes())

    token = uuid.uuid4().hex
    main_temp = main_save.with_name(f".{main_save.name}.{token}.restore")
    bak_temp = backup_save.with_name(f".{backup_save.name}.{token}.restore")
    try:
        shutil.copy2(main_source, main_temp)
        shutil.copy2(bak_source, bak_temp)
        if sha256_file(main_temp) != actual_main_hash or sha256_file(bak_temp) != actual_bak_hash:
            raise SaveToolError("恢复临时文件哈希校验失败。")
        require_game_closed()
        os.replace(bak_temp, backup_save)
        os.replace(main_temp, main_save)
        if sha256_file(main_save) != actual_main_hash or sha256_file(backup_save) != actual_bak_hash:
            raise SaveToolError("恢复完成后的存档哈希验证失败。")
    finally:
        main_temp.unlink(missing_ok=True)
        bak_temp.unlink(missing_ok=True)
    return actual_main_hash, actual_bak_hash


def create_manual_backup(save: Path) -> Path:
    require_game_closed()
    save = save.resolve()
    if not is_live_steam_save(save):
        raise SaveToolError("手动备份仅支持本机 EldenRing\\<SteamID>\\ER0000.sl2 存档。")
    backup_save = save.with_name("ER0000.sl2.bak")
    if not backup_save.is_file():
        raise SaveToolError(f"缺少伴生文件 ER0000.sl2.bak：{backup_save}")

    root = save.parent.parent
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = root / "ManualSaveBackups" / f"{timestamp}-{uuid.uuid4().hex[:8]}"
    main_hash, bak_hash = _create_backup_pair(save, backup_save, backup_dir)
    report = {
        "operation": "manual_backup",
        "source": str(save),
        "backup_directory": str(backup_dir),
        "source_sha256": main_hash,
        "source_bak_sha256": bak_hash,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    (backup_dir / "manual_backup_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return backup_dir


def install_live_save(
    save: Path,
    candidate: bytes,
    report: dict[str, Any],
    backup_category: str,
    report_filename: str,
    candidate_filename: str | None = None,
) -> Path:
    require_game_closed()
    save = save.resolve()
    if not is_live_steam_save(save):
        raise SaveToolError(
            "原地覆盖仅允许本机 EldenRing\\<SteamID>\\ER0000.sl2 存档；外部存档请使用“另存为文件”。"
        )
    backup_save = save.with_name("ER0000.sl2.bak")
    if not backup_save.is_file():
        raise SaveToolError(f"缺少 ER0000.sl2.bak，为保安全已停止：{backup_save}")

    root = save.parent.parent
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = root / backup_category / f"{timestamp}-{uuid.uuid4().hex[:8]}"
    original_main_hash, original_bak_hash = _create_backup_pair(save, backup_save, backup_dir)

    if candidate_filename:
        _write_verified(backup_dir / candidate_filename, candidate)

    expected_hash = sha256_bytes(candidate)
    token = uuid.uuid4().hex
    main_temp = save.with_name(f".{save.name}.{token}.tmp")
    bak_temp = backup_save.with_name(f".{backup_save.name}.{token}.tmp")
    try:
        _write_verified(main_temp, candidate)
        _write_verified(bak_temp, candidate)
        require_game_closed()
        if sha256_file(save) != original_main_hash or sha256_file(backup_save) != original_bak_hash:
            raise SaveToolError("备份后原存档发生变化，已停止安装。")
        os.replace(bak_temp, backup_save)
        require_game_closed()
        if sha256_file(save) != original_main_hash:
            raise SaveToolError("安装过程中主存档发生变化，已停止。")
        os.replace(main_temp, save)
        if sha256_file(save) != expected_hash or sha256_file(backup_save) != expected_hash:
            raise SaveToolError("安装后哈希验证失败。")
    except Exception as install_error:
        if is_game_running():
            raise SaveToolError(
                f"安装期间检测到游戏启动，已停止自动回滚。请关闭游戏后从备份恢复：{backup_dir}\n{install_error}"
            ) from install_error
        try:
            restore_backup_pair(save, backup_save, backup_dir, original_main_hash, original_bak_hash)
        except Exception as rollback_error:
            raise SaveToolError(
                f"严重错误：安装失败且自动回滚未完成，请勿启动游戏！\n"
                f"备份目录：{backup_dir}\n"
                f"Main: {current_hash(save)}\nBAK: {current_hash(backup_save)}\n"
                f"安装错误：{install_error}\n回滚错误：{rollback_error}"
            ) from rollback_error
        raise SaveToolError(
            f"安装失败，但两份原存档已安全自动恢复。\n原因：{install_error}"
        ) from install_error
    finally:
        main_temp.unlink(missing_ok=True)
        bak_temp.unlink(missing_ok=True)

    full_report = dict(report)
    full_report.update({
        "source": str(save),
        "backup_directory": str(backup_dir),
        "source_sha256": original_main_hash,
        "source_bak_sha256": original_bak_hash,
        "installed_sha256": expected_hash,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    (backup_dir / report_filename).write_text(
        json.dumps(full_report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return backup_dir


def list_backups(save_path: Path | None = None) -> list[dict[str, Any]]:
    """Discover all backups across all tool categories under EldenRing root."""
    if save_path is not None and is_live_steam_save(save_path):
        root = save_path.resolve().parent.parent
    else:
        root = elden_ring_root()
    if root is None or not root.is_dir():
        return []

    records: list[dict[str, Any]] = []
    for folder_name, (label, report_filename) in BACKUP_CATEGORIES.items():
        cat_dir = root / folder_name
        if not cat_dir.is_dir():
            continue
        for entry in cat_dir.iterdir():
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            main_bak = entry / "ER0000.sl2"
            bak_bak = entry / "ER0000.sl2.bak"
            if not main_bak.is_file() or not bak_bak.is_file():
                continue

            report_data: dict[str, Any] = {}
            report_path = entry / report_filename
            if report_path.is_file():
                try:
                    report_data = json.loads(report_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    report_data = {}

            mtime = entry.stat().st_mtime
            created_at = report_data.get("created_at") or datetime.fromtimestamp(mtime).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            character = report_data.get("character", "-")
            slot = report_data.get("slot")
            detail_parts = []
            if slot is not None:
                detail_parts.append(f"Slot {slot}")
            if character and character != "-":
                detail_parts.append(str(character))
            if report_data.get("npc"):
                detail_parts.append(str(report_data["npc"]))
            if "old_runes" in report_data and "new_runes" in report_data:
                detail_parts.append(
                    f"{report_data['old_runes']:,} -> {report_data['new_runes']:,}"
                )

            records.append({
                "backup_dir": entry,
                "category": folder_name,
                "category_label": label,
                "created_at": created_at,
                "sort_key": mtime,
                "source": report_data.get("source", ""),
                "source_sha256": report_data.get("source_sha256"),
                "source_bak_sha256": report_data.get("source_bak_sha256"),
                "detail": " | ".join(detail_parts) if detail_parts else entry.name,
                "report": report_data,
            })

    records.sort(key=lambda item: item["sort_key"], reverse=True)
    return records
