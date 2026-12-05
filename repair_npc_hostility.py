#!/usr/bin/env python3
"""Safely inspect or repair known NPC hostility flags in Elden Ring 1.17.2 saves."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


HEADER_SIZE = 0x300
SLOT_SIZE = 0x280000
SLOT_RECORD_SIZE = 0x10 + SLOT_SIZE
SLOT_COUNT = 10
SUPPORTED_SAVE_VERSION = 262

GA_ITEM_LIST_START = 0x20
GA_ITEM_COUNT = 5120
GA_ITEM_BASE_SIZE = 8
ITEM_TYPE_WEAPON = 0x80000000
ITEM_TYPE_ARMOR = 0x90000000

ORIGIN_PROBE_START = 50_000
ORIGIN_ZERO_RUN = 64
ORIGIN_MIN_LEAD_ZEROS = 256
ORIGIN_MIN_GAP = 63_000
ORIGIN_MAX_GAP = 66_500
WORLD_STATE_FAMILY = 117_192

USER_DATA10_CHECKSUM_OFFSET = 0x19003A0
USER_DATA10_DATA_OFFSET = 0x19003B0
USER_DATA10_SIZE = 0x60000
USER_DATA11_CHECKSUM_OFFSET = 0x19603B0
USER_DATA11_DATA_OFFSET = USER_DATA11_CHECKSUM_OFFSET + 0x10

PROFILE_NAME_START = 0x1901D0E
PROFILE_NAME_STRIDE = 588
PROFILE_NAME_SIZE = 32
PROFILE_LEVEL_OFFSET = 0x22

HOSTILITY_SOURCE = (
    "https://github.com/The-Grand-Archives/Elden-Ring-CT-TGA/"
    "tree/master/CheatTable/CheatEntries/Open%20-%20The%20Grand%20Archives%20-%20"
    "Elden%20Ring/Event%20Flags"
)
QUEST_SOURCE = (
    "https://github.com/Hapfel1/er-save-manager/blob/main/"
    "src/er_save_manager/data/quest_flags.json"
)


class HostilityRepairError(RuntimeError):
    pass


@dataclass(frozen=True)
class NpcFlags:
    key: str
    name: str
    friendly: int
    hostile: int
    dead: int
    aliases: tuple[str, ...] = ()


# Friendly/hostile/dead triples verified against TGA's Event Flags by ID table.
# Quest-stage flags are deliberately not included or modified.
NPCS = (
    NpcFlags("diallos", "Diallos / 狄亚洛斯", 3440, 3441, 3443, ("狄亚洛斯",)),
    NpcFlags("patches", "Patches / 帕奇", 3680, 3681, 3683, ("帕奇",)),
    NpcFlags("alexander", "Alexander / 亚历山大", 3660, 3661, 3663, ("亚历山大",)),
    NpcFlags("bernahl", "Bernahl / 贝纳尔", 3880, 3881, 3883, ("贝纳尔",)),
    NpcFlags("blaidd", "Blaidd / 布莱泽", 3600, 3601, 3603, ("布莱泽",)),
    NpcFlags("boc", "Boc / 柏克", 3940, 3941, 3943, ("柏克",)),
    NpcFlags("boggart", "Blackguard Boggart / 流氓", 4140, 4141, 4143, ("blackguard", "流氓",)),
    NpcFlags("d", "D, Hunter of the Dead / D", 4040, 4041, 4043, ("hunterofthedead",)),
    NpcFlags("edgar", "Edgar / 艾德格", 3400, 3401, 3403, ("艾德格",)),
    NpcFlags("gostoc", "Gatekeeper Gostoc / 葛托克", 3260, 3261, 3263, ("gatekeeper", "葛托克",)),
    NpcFlags("irinahyetta", "Irina / Hyetta / 伊蕾娜、海妲", 3380, 3381, 3383, ("irina", "hyetta", "伊蕾娜", "海妲")),
    NpcFlags("kenneth", "Kenneth Haight / 肯尼斯", 3580, 3581, 3583, ("kennethhaight", "肯尼斯")),
    NpcFlags("nepheli", "Nepheli Loux / 涅斐丽", 4220, 4221, 4223, ("nepheliloux", "涅斐丽")),
    NpcFlags("thops", "Thops / 托普斯", 3800, 3801, 3803, ("托普斯",)),
    NpcFlags("varre", "Varré / 白面具梵雷", 3180, 3181, 3183, ("varré", "梵雷", "白面具梵雷")),
    NpcFlags("yura", "Yura / 尤拉", 3620, 3621, 3623, ("尤拉",)),
    NpcFlags("kale", "Kalé / 艾雷教堂商人咖列", 4700, 4701, 4703, ("kalé", "咖列")),
    NpcFlags("merchant1", "Nomadic Merchant 1 (Limgrave)", 4720, 4721, 4723),
    NpcFlags("merchant2", "Nomadic Merchant 2 (Limgrave)", 4725, 4726, 4728),
    NpcFlags("merchant3", "Nomadic Merchant 3 (Limgrave)", 4730, 4731, 4733),
    NpcFlags("merchant4", "Nomadic Merchant 4 (Weeping Peninsula)", 4739, 4736, 4738),
    NpcFlags("isolatedmerchant1", "Isolated Merchant 1 (Weeping Peninsula)", 4745, 4746, 4748),
    NpcFlags("merchant5", "Nomadic Merchant 5 (Liurnia)", 4740, 4741, 4743),
    NpcFlags("isolatedmerchant2", "Isolated Merchant 2 (Liurnia)", 4750, 4751, 4753),
)


def normalize_name(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


NPC_LOOKUP = {
    normalize_name(alias): npc
    for npc in NPCS
    for alias in (npc.key, npc.name.split(" / ", 1)[0], *npc.aliases)
}


def resolve_npc(name: str) -> NpcFlags:
    npc = NPC_LOOKUP.get(normalize_name(name))
    if npc is None:
        raise HostilityRepairError(
            f"未知 NPC：{name}。使用 --list-npcs 查看内置名称，"
            "或使用 --friendly-flag/--hostile-flag/--dead-flag。"
        )
    return npc


def custom_npc(args: argparse.Namespace) -> NpcFlags | None:
    custom = (args.friendly_flag, args.hostile_flag, args.dead_flag)
    if not any(value is not None for value in custom):
        return None
    if not all(value is not None for value in custom):
        raise HostilityRepairError(
            "自定义模式必须同时提供 --friendly-flag、--hostile-flag 和 --dead-flag。"
        )
    if len(set(custom)) != 3 or any(not 0 <= value < 1_000_000 for value in custom):
        raise HostilityRepairError("三个自定义旗标必须互不相同且位于 0-999999。")
    label = args.npc or "custom"
    return NpcFlags(normalize_name(label) or "custom", label, *custom)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def u32(data: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def slot_bounds(slot_index: int) -> tuple[int, int]:
    if not 0 <= slot_index < SLOT_COUNT:
        raise HostilityRepairError(f"Slot 必须在 0-9 之间：{slot_index}")
    record_start = HEADER_SIZE + slot_index * SLOT_RECORD_SIZE
    return record_start, record_start + 0x10


def checksum_status(data: bytes) -> list[dict]:
    if data[:4] != b"BND4" or len(data) <= USER_DATA11_DATA_OFFSET:
        raise HostilityRepairError("不是受支持的完整 PC BND4 存档。")
    entries = []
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
        raise HostilityRepairError(f"存档校验失败，已停止：{invalid}")


def profile_summary(data: bytes, slot_index: int) -> tuple[str, int]:
    name_offset = PROFILE_NAME_START + slot_index * PROFILE_NAME_STRIDE
    name = data[name_offset:name_offset + PROFILE_NAME_SIZE].decode(
        "utf-16le", errors="replace"
    ).split("\0", 1)[0]
    level = struct.unpack_from("<i", data, name_offset + PROFILE_LEVEL_OFFSET)[0]
    return name, level


def slot_info(data: bytes, slot_index: int) -> dict:
    record_start, slot_start = slot_bounds(slot_index)
    slot = data[slot_start:slot_start + SLOT_SIZE]
    if len(slot) != SLOT_SIZE:
        raise HostilityRepairError("存档槽位不完整。")
    version = u32(slot, 0)
    md5_valid = hashlib.md5(slot).digest() == data[record_start:slot_start]
    name, level = profile_summary(data, slot_index)
    return {
        "slot": slot_index,
        "occupied": version != 0,
        "name": name,
        "level": level,
        "version": version,
        "md5_valid": md5_valid,
    }


def occupied_slots(data: bytes) -> list[dict]:
    require_valid_checksums(data)
    slots = [slot_info(data, index) for index in range(SLOT_COUNT)]
    return [entry for entry in slots if entry["occupied"]]


def print_slots(data: bytes) -> list[dict]:
    slots = occupied_slots(data)
    print("角色槽位 / Character slots:")
    for entry in slots:
        print(
            f"  Slot {entry['slot']}: {entry['name']} | 等级 / Level {entry['level']} | "
            f"version {entry['version']} | MD5 OK"
        )
    return slots


def find_ga_items_end(slot: bytes | bytearray) -> int:
    position = GA_ITEM_LIST_START
    for _ in range(GA_ITEM_COUNT):
        if position + GA_ITEM_BASE_SIZE > len(slot):
            raise HostilityRepairError("GaItem 表超出槽位边界。")
        handle, _item_id = struct.unpack_from("<II", slot, position)
        item_type = handle & 0xF0000000
        size = GA_ITEM_BASE_SIZE
        if handle and item_type == ITEM_TYPE_WEAPON:
            size += 13
        elif handle and item_type == ITEM_TYPE_ARMOR:
            size += 8
        position += size
    return position


def find_event_flag_origin(slot: bytes | bytearray) -> int:
    ga_end = find_ga_items_end(slot)
    probe = ga_end + ORIGIN_PROBE_START
    if probe + ORIGIN_MIN_LEAD_ZEROS > len(slot):
        raise HostilityRepairError("事件旗标探测位置超出槽位边界。")
    if any(slot[probe:probe + ORIGIN_MIN_LEAD_ZEROS]):
        raise HostilityRepairError("无法可靠定位事件旗标起点。")
    position = probe
    while position < len(slot) and slot[position] == 0:
        position += 1
    zero_run = 0
    while position < len(slot):
        if slot[position] == 0:
            zero_run += 1
            if zero_run >= ORIGIN_ZERO_RUN:
                origin = position + 1 - zero_run
                gap = origin - ga_end
                if ORIGIN_MIN_GAP <= gap <= ORIGIN_MAX_GAP:
                    return origin
                break
        else:
            zero_run = 0
        position += 1
    raise HostilityRepairError("无法可靠定位事件旗标起点。")


def prepare_slot(data: bytes, slot_index: int) -> tuple[int, int, bytearray, int]:
    entry = slot_info(data, slot_index)
    if not entry["occupied"]:
        raise HostilityRepairError(f"Slot {slot_index} 为空。")
    if not entry["md5_valid"]:
        raise HostilityRepairError(f"Slot {slot_index} MD5 无效。")
    if entry["version"] != SUPPORTED_SAVE_VERSION:
        raise HostilityRepairError(
            f"Slot {slot_index} 版本为 {entry['version']}；当前仅支持版本 "
            f"{SUPPORTED_SAVE_VERSION}（App Ver. 1.17.2）。"
        )
    record_start, slot_start = slot_bounds(slot_index)
    slot = bytearray(data[slot_start:slot_start + SLOT_SIZE])
    origin = find_event_flag_origin(slot)
    world_state = origin + WORLD_STATE_FAMILY
    if not 0 <= world_state < len(slot):
        raise HostilityRepairError("事件旗标 family 超出槽位边界。")
    return record_start, slot_start, slot, world_state


def flag_location(slot: bytes | bytearray, world_state: int, flag_id: int) -> tuple[int, int]:
    if not 0 <= flag_id < 1_000_000:
        raise HostilityRepairError(f"此脚本仅支持普通 NPC 旗标：{flag_id}")
    offset = world_state + flag_id // 8
    bit = 7 - flag_id % 8
    if not 0 <= offset < len(slot):
        raise HostilityRepairError(f"旗标位置超出槽位边界：{flag_id}")
    return offset, bit


def get_flag(slot: bytes | bytearray, world_state: int, flag_id: int) -> bool:
    offset, bit = flag_location(slot, world_state, flag_id)
    return bool(slot[offset] & (1 << bit))


def set_flag(slot: bytearray, world_state: int, flag_id: int, value: bool) -> int:
    offset, bit = flag_location(slot, world_state, flag_id)
    mask = 1 << bit
    slot[offset] = slot[offset] | mask if value else slot[offset] & ~mask
    return offset


def npc_status(data: bytes, slot_index: int, npc: NpcFlags) -> dict:
    _record_start, _slot_start, slot, world_state = prepare_slot(data, slot_index)
    friendly = get_flag(slot, world_state, npc.friendly)
    hostile = get_flag(slot, world_state, npc.hostile)
    dead = get_flag(slot, world_state, npc.dead)
    if dead:
        state = "dead"
    elif hostile and not friendly:
        state = "hostile"
    elif friendly and not hostile:
        state = "friendly"
    elif friendly and hostile:
        state = "inconsistent-friendly-and-hostile"
    else:
        state = "inactive-or-unknown"
    return {
        "npc": npc.name,
        "friendly_flag": npc.friendly,
        "hostile_flag": npc.hostile,
        "dead_flag": npc.dead,
        "friendly": friendly,
        "hostile": hostile,
        "dead": dead,
        "state": state,
    }


def print_status(status: dict) -> None:
    print(f"NPC: {status['npc']}")
    print(f"  状态 / State: {status['state']}")
    print(f"  {status['friendly_flag']} friendly: {str(status['friendly']).lower()}")
    print(f"  {status['hostile_flag']} hostile:  {str(status['hostile']).lower()}")
    print(f"  {status['dead_flag']} dead:     {str(status['dead']).lower()}")


def build_candidate(source: bytes, slot_index: int, npc: NpcFlags) -> tuple[bytes, dict]:
    require_valid_checksums(source)
    before = npc_status(source, slot_index, npc)
    if before["dead"]:
        raise HostilityRepairError(
            f"{npc.name} 的死亡旗标 {npc.dead} 已启用；敌对修复不会复活 NPC，已停止。"
        )
    if before["friendly"] and not before["hostile"]:
        return source, {
            "slot": slot_index,
            "npc": npc.name,
            "before": before,
            "after": before,
            "changed": False,
            "checksums_verified": True,
            "hostility_source": HOSTILITY_SOURCE,
            "quest_source": QUEST_SOURCE,
        }

    record_start, slot_start, slot, world_state = prepare_slot(source, slot_index)
    changed_offsets = {
        set_flag(slot, world_state, npc.friendly, True),
        set_flag(slot, world_state, npc.hostile, False),
    }
    candidate = bytearray(source)
    candidate[slot_start:slot_start + SLOT_SIZE] = slot
    candidate[record_start:slot_start] = hashlib.md5(slot).digest()
    result = bytes(candidate)

    require_valid_checksums(result)
    after = npc_status(result, slot_index, npc)
    if not after["friendly"] or after["hostile"] or after["dead"]:
        raise HostilityRepairError(f"候选存档的 NPC 状态验证失败：{after}")

    allowed = set(range(record_start, slot_start))
    absolute_data_offsets = {slot_start + offset for offset in changed_offsets}
    allowed.update(absolute_data_offsets)
    unexpected = [
        offset for offset, (old, new) in enumerate(zip(source, result))
        if old != new and offset not in allowed
    ]
    if unexpected:
        raise HostilityRepairError(f"检测到目标旗标以外的变化：{unexpected[:8]}")

    slot_entry = slot_info(source, slot_index)
    return result, {
        "slot": slot_index,
        "character": slot_entry["name"],
        "level": slot_entry["level"],
        "save_version": slot_entry["version"],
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


def discover_saves(explicit_save: Path | None) -> list[Path]:
    if explicit_save is not None:
        path = explicit_save.expanduser().resolve()
        if not path.is_file() or path.name.lower() != "er0000.sl2":
            raise HostilityRepairError(f"无效的存档路径：{path}")
        return [path]
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise HostilityRepairError("APPDATA 不可用，无法查找存档。")
    root = Path(appdata) / "EldenRing"
    if not root.is_dir():
        raise HostilityRepairError(f"未找到存档目录：{root}")
    saves = sorted(
        (directory / "ER0000.sl2").resolve()
        for directory in root.iterdir()
        if directory.is_dir()
        and directory.name.isdigit()
        and (directory / "ER0000.sl2").is_file()
    )
    if not saves:
        raise HostilityRepairError("未找到 ER0000.sl2。")
    return saves


def prompt_choice(prompt: str, count: int) -> int:
    while True:
        answer = input(prompt).strip()
        if answer.isdigit() and 1 <= int(answer) <= count:
            return int(answer) - 1
        print("输入无效，请重试。/ Invalid selection; try again.")


def choose_save(saves: list[Path]) -> Path:
    if len(saves) == 1:
        return saves[0]
    print("检测到多个 Steam 存档 / Multiple Steam saves found:")
    for index, save in enumerate(saves, 1):
        print(f"  {index}. {save}")
    return saves[prompt_choice("请选择编号 / Select a number: ", len(saves))]


def choose_slot(data: bytes, requested: int | None) -> int:
    slots = print_slots(data)
    if requested is not None:
        if not any(entry["slot"] == requested for entry in slots):
            raise HostilityRepairError(f"Slot {requested} 为空或不可用。")
        return requested
    if len(slots) == 1:
        selected = slots[0]["slot"]
        print(f"自动选择 Slot {selected}。/ Automatically selected Slot {selected}.")
        return selected
    if not slots:
        raise HostilityRepairError("存档中没有角色。")
    while True:
        answer = input("请输入 Slot 编号（0-9）/ Enter Slot number (0-9): ").strip()
        if answer.isdigit() and any(entry["slot"] == int(answer) for entry in slots):
            return int(answer)
        print("槽位无效或为空，请重试。/ Invalid or empty slot; try again.")


def is_game_running() -> bool:
    if os.name != "nt":
        raise HostilityRepairError("当前脚本仅支持 Windows。")
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq eldenring.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise HostilityRepairError("无法检查 eldenring.exe 是否运行。")
    return any(
        any("eldenring.exe" in field.lower() for field in row)
        for row in csv.reader(result.stdout.splitlines())
    )


def require_game_closed() -> None:
    if is_game_running():
        raise HostilityRepairError(
            "检测到 eldenring.exe 正在运行。请完全退出游戏后重试。\n"
            "eldenring.exe is running. Fully close the game and try again."
        )


def write_new_file(path: Path, data: bytes) -> None:
    path = path.expanduser().resolve()
    if path.exists():
        raise HostilityRepairError(f"输出文件已存在，拒绝覆盖：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if temporary.read_bytes() != data:
            raise HostilityRepairError("临时文件写入后验证失败。")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def install_live_save(save: Path, candidate: bytes, report: dict) -> Path:
    save = save.resolve()
    if save.parent.parent.name.lower() != "eldenring" or not save.parent.name.isdigit():
        raise HostilityRepairError(
            "原地修改仅允许 EldenRing\\<SteamID> 存档；外部文件请使用 --output。"
        )
    backup_save = save.with_name("ER0000.sl2.bak")
    if not backup_save.is_file():
        raise HostilityRepairError(f"缺少 ER0000.sl2.bak：{backup_save}")

    original_main = save.read_bytes()
    original_bak = backup_save.read_bytes()
    original_main_hash = sha256_bytes(original_main)
    original_bak_hash = sha256_bytes(original_bak)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = (
        save.parent.parent / "NpcHostilityRepairBackups" /
        f"{timestamp}-{uuid.uuid4().hex[:8]}"
    )
    backup_dir.mkdir(parents=True, exist_ok=False)
    main_backup = backup_dir / "ER0000.sl2"
    bak_backup = backup_dir / "ER0000.sl2.bak"
    shutil.copy2(save, main_backup)
    shutil.copy2(backup_save, bak_backup)
    if sha256_file(main_backup) != original_main_hash or sha256_file(bak_backup) != original_bak_hash:
        raise HostilityRepairError("备份校验失败，未修改存档。")

    main_temp = save.with_name(f".{save.name}.{uuid.uuid4().hex}.tmp")
    bak_temp = backup_save.with_name(f".{backup_save.name}.{uuid.uuid4().hex}.tmp")
    try:
        for temporary in (main_temp, bak_temp):
            with temporary.open("xb") as file:
                file.write(candidate)
                file.flush()
                os.fsync(file.fileno())
            if temporary.read_bytes() != candidate:
                raise HostilityRepairError(f"候选文件验证失败：{temporary}")
        require_game_closed()
        if sha256_file(save) != original_main_hash or sha256_file(backup_save) != original_bak_hash:
            raise HostilityRepairError("备份后原存档发生变化，已停止安装。")
        try:
            os.replace(main_temp, save)
            os.replace(bak_temp, backup_save)
            if save.read_bytes() != candidate or backup_save.read_bytes() != candidate:
                raise HostilityRepairError("安装后字节验证失败。")
        except Exception as install_error:
            shutil.copy2(main_backup, save)
            shutil.copy2(bak_backup, backup_save)
            if sha256_file(save) != original_main_hash or sha256_file(backup_save) != original_bak_hash:
                raise HostilityRepairError(
                    f"安装失败且自动回滚未完成。备份目录：{backup_dir}"
                ) from install_error
            raise HostilityRepairError("安装失败，原存档已自动恢复。") from install_error
    finally:
        main_temp.unlink(missing_ok=True)
        bak_temp.unlink(missing_ok=True)

    report.update({
        "source": str(save),
        "backup_directory": str(backup_dir),
        "source_sha256": original_main_hash,
        "source_bak_sha256": original_bak_hash,
        "installed_sha256": sha256_bytes(candidate),
    })
    (backup_dir / "npc_hostility_repair_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return backup_dir


def list_npcs() -> None:
    print("内置 NPC 旗标 / Built-in NPC flags:")
    for npc in NPCS:
        print(
            f"  {npc.key:<18} {npc.name:<40} "
            f"friendly={npc.friendly} hostile={npc.hostile} dead={npc.dead}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="查看或修复 Elden Ring 1.17.2 NPC 敌对状态。"
    )
    parser.add_argument("--save", type=Path, help="可选的 ER0000.sl2；默认自动查找。")
    parser.add_argument("--slot", type=int, choices=range(SLOT_COUNT), help="角色 Slot（0-9）。")
    parser.add_argument("--npc", help="内置 NPC 名称或自定义名称，例如 diallos。")
    parser.add_argument("--list-npcs", action="store_true", help="列出内置 NPC 和旗标。")
    parser.add_argument("--repair", action="store_true", help="将存活 NPC 从敌对恢复为友善。")
    parser.add_argument("--friendly-flag", type=int, help="高级：自定义友善旗标。")
    parser.add_argument("--hostile-flag", type=int, help="高级：自定义敌对旗标。")
    parser.add_argument("--dead-flag", type=int, help="高级：自定义死亡旗标。")
    parser.add_argument(
        "--output", type=Path,
        help="修复后输出为独立文件；省略时备份并替换本机主档和 .bak。",
    )
    args = parser.parse_args()

    try:
        if args.list_npcs:
            list_npcs()
            return 0
        npc = custom_npc(args)
        if npc is None:
            if not args.npc:
                raise HostilityRepairError("请使用 --npc 指定 NPC，或使用 --list-npcs。")
            npc = resolve_npc(args.npc)
        if args.output is not None and not args.repair:
            raise HostilityRepairError("--output 必须与 --repair 一起使用。")

        save = choose_save(discover_saves(args.save))
        if args.repair:
            require_game_closed()
        source = save.read_bytes()
        print(f"存档 / Save: {save}")
        slot_index = choose_slot(source, args.slot)
        before = npc_status(source, slot_index, npc)
        print_status(before)
        if not args.repair:
            return 0

        candidate, report = build_candidate(source, slot_index, npc)
        if not report["changed"]:
            print("NPC 已经处于友善状态，没有写入任何文件。")
            return 0

        if args.output is not None:
            output = args.output.expanduser().resolve()
            if output == save.resolve():
                raise HostilityRepairError("--output 不能覆盖来源文件。")
            report_path = output.with_suffix(output.suffix + ".npc-repair.json")
            existing = [path for path in (output, report_path) if path.exists()]
            if existing:
                raise HostilityRepairError(f"输出文件已存在，拒绝覆盖：{existing}")
            write_new_file(output, candidate)
            report.update({
                "source": str(save.resolve()),
                "output": str(output),
                "source_sha256": sha256_bytes(source),
                "output_sha256": sha256_bytes(candidate),
            })
            write_new_file(
                report_path,
                json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8"),
            )
            print(f"已生成独立文件 / Output: {output}")
            print(f"报告 / Report: {report_path}")
        else:
            backup_dir = install_live_save(save, candidate, report)
            print("NPC 敌对状态修复完成。/ NPC hostility repaired.")
            print(f"备份目录 / Backup: {backup_dir}")
        print_status(report["after"])
        return 0
    except (HostilityRepairError, OSError, ValueError, EOFError) as exc:
        print(f"\n错误 / ERROR:\n{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
