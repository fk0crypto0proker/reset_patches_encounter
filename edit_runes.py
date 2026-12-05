#!/usr/bin/env python3
"""Read or safely edit held runes in an Elden Ring 1.17.2 PC save."""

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
from datetime import datetime
from pathlib import Path


HEADER_SIZE = 0x300
SLOT_SIZE = 0x280000
SLOT_RECORD_SIZE = 0x10 + SLOT_SIZE
SLOT_COUNT = 10
SUPPORTED_SAVE_VERSION = 262
MAX_RUNES = 999_999_999

GA_ITEM_LIST_START = 0x20
GA_ITEM_COUNT = 5120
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


class RuneEditError(RuntimeError):
    pass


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
        raise RuneEditError(f"Slot 必须在 0-9 之间：{slot_index}")
    record_start = HEADER_SIZE + slot_index * SLOT_RECORD_SIZE
    return record_start, record_start + 0x10


def decode_name(raw: bytes) -> str:
    return raw.decode("utf-16le", errors="replace").split("\0", 1)[0]


def checksum_status(data: bytes) -> list[dict]:
    if data[:4] != b"BND4" or len(data) <= USER_DATA11_DATA_OFFSET:
        raise RuneEditError(
            "不是受支持的完整 PC BND4 存档。/ Not a supported complete PC BND4 save."
        )
    entries = []
    for slot_index in range(SLOT_COUNT):
        checksum_offset, data_offset = slot_bounds(slot_index)
        payload = data[data_offset:data_offset + SLOT_SIZE]
        entries.append({
            "name": f"Slot {slot_index}",
            "valid": len(payload) == SLOT_SIZE
            and hashlib.md5(payload).digest() == data[checksum_offset:data_offset],
        })
    user_data10 = data[
        USER_DATA10_DATA_OFFSET:USER_DATA10_DATA_OFFSET + USER_DATA10_SIZE
    ]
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
        raise RuneEditError(
            f"存档校验失败，已停止：{invalid} / Invalid save checksums; stopped."
        )


def find_player_data_start(slot: bytes | bytearray) -> int:
    """Walk the 5120-entry GaItem table; PlayerGameData follows it."""
    position = GA_ITEM_LIST_START
    for _ in range(GA_ITEM_COUNT):
        if position + GA_ITEM_BASE_SIZE > len(slot):
            raise RuneEditError("GaItem 表超出槽位边界。/ GaItem table exceeds slot bounds.")
        handle, _item_id = struct.unpack_from("<II", slot, position)
        item_type = handle & 0xF0000000
        size = GA_ITEM_BASE_SIZE
        if handle and item_type == ITEM_TYPE_WEAPON:
            size += 13
        elif handle and item_type == ITEM_TYPE_ARMOR:
            size += 8
        position += size
    if position + PLAYER_NAME_OFFSET + PLAYER_NAME_SIZE > len(slot):
        raise RuneEditError("无法定位玩家数据。/ Player data could not be located.")
    return position


def profile_summary(data: bytes, slot_index: int) -> tuple[str, int]:
    name_offset = PROFILE_NAME_START + slot_index * PROFILE_NAME_STRIDE
    name = decode_name(data[name_offset:name_offset + PROFILE_NAME_SIZE])
    level = struct.unpack_from("<i", data, name_offset + PROFILE_LEVEL_OFFSET)[0]
    return name, level


def slot_info(data: bytes, slot_index: int) -> dict:
    record_start, slot_start = slot_bounds(slot_index)
    slot = data[slot_start:slot_start + SLOT_SIZE]
    if len(slot) != SLOT_SIZE:
        raise RuneEditError("存档槽位不完整。/ The save slot is truncated.")
    version = u32(slot, 0)
    checksum_valid = hashlib.md5(slot).digest() == data[record_start:slot_start]
    summary_name, summary_level = profile_summary(data, slot_index)
    if version == 0:
        return {
            "slot": slot_index,
            "occupied": False,
            "name": summary_name,
            "level": summary_level,
            "version": 0,
            "runes": None,
            "runes_memory": None,
            "checksum_valid": checksum_valid,
            "runes_offset": None,
        }
    if not checksum_valid:
        raise RuneEditError(f"Slot {slot_index} MD5 无效，拒绝读取或修改。")
    if version != SUPPORTED_SAVE_VERSION:
        raise RuneEditError(
            f"Slot {slot_index} 存档版本为 {version}；当前仅支持版本 "
            f"{SUPPORTED_SAVE_VERSION}（App Ver. 1.17.2）。"
        )
    player_start = find_player_data_start(slot)
    name = decode_name(slot[
        player_start + PLAYER_NAME_OFFSET:
        player_start + PLAYER_NAME_OFFSET + PLAYER_NAME_SIZE
    ])
    level = u32(slot, player_start + PLAYER_LEVEL_OFFSET)
    runes_offset = player_start + PLAYER_RUNES_OFFSET
    runes = u32(slot, runes_offset)
    runes_memory = u32(slot, player_start + PLAYER_RUNES_MEMORY_OFFSET)
    if name != summary_name or level != summary_level:
        raise RuneEditError(
            f"Slot {slot_index} 玩家数据与 ProfileSummary 不一致，已停止。"
        )
    return {
        "slot": slot_index,
        "occupied": True,
        "name": name,
        "level": level,
        "version": version,
        "runes": runes,
        "runes_memory": runes_memory,
        "checksum_valid": True,
        "runes_offset": runes_offset,
    }


def occupied_slots(data: bytes) -> list[dict]:
    require_valid_checksums(data)
    return [
        info for info in (slot_info(data, index) for index in range(SLOT_COUNT))
        if info["occupied"]
    ]


def print_slots(data: bytes) -> list[dict]:
    slots = occupied_slots(data)
    print("角色槽位 / Character slots:")
    if not slots:
        print("  （没有角色 / No characters）")
    for info in slots:
        print(
            f"  Slot {info['slot']}: {info['name']} | 等级 / Level {info['level']} | "
            f"卢恩 / Runes {info['runes']:,} | version {info['version']} | MD5 OK"
        )
    return slots


def parse_rune_value(text: str) -> int:
    normalized = text.replace(",", "").replace("_", "").strip()
    try:
        value = int(normalized, 10)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("卢恩数量必须是十进制整数。") from exc
    if not 0 <= value <= MAX_RUNES:
        raise argparse.ArgumentTypeError(f"卢恩数量必须在 0-{MAX_RUNES:,} 之间。")
    return value


def build_candidate(source: bytes, slot_index: int, new_runes: int) -> tuple[bytes, dict]:
    if not 0 <= new_runes <= MAX_RUNES:
        raise RuneEditError(f"卢恩数量必须在 0-{MAX_RUNES:,} 之间。")
    require_valid_checksums(source)
    before = slot_info(source, slot_index)
    if not before["occupied"]:
        raise RuneEditError(f"Slot {slot_index} 为空。/ The selected slot is empty.")
    if before["runes"] == new_runes:
        return source, {
            "slot": slot_index,
            "character": before["name"],
            "level": before["level"],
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
    after = slot_info(result, slot_index)
    if after["runes"] != new_runes:
        raise RuneEditError("候选存档中的卢恩数量验证失败。")
    if after["runes_memory"] != before["runes_memory"]:
        raise RuneEditError("卢恩记忆发生意外变化，已停止。")

    allowed = set(range(record_start, slot_start))
    allowed.update(range(absolute_runes_offset, absolute_runes_offset + 4))
    unexpected = [
        offset for offset, (old, new) in enumerate(zip(source, result))
        if old != new and offset not in allowed
    ]
    if unexpected:
        raise RuneEditError(f"检测到目标字段以外的变化：{unexpected[:8]}")

    return result, {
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


def discover_saves(explicit_save: Path | None) -> list[Path]:
    if explicit_save is not None:
        path = explicit_save.expanduser().resolve()
        if not path.is_file() or path.name.lower() != "er0000.sl2":
            raise RuneEditError(f"无效的存档路径 / Invalid save path: {path}")
        return [path]
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise RuneEditError("APPDATA 不可用，无法查找存档。")
    root = Path(appdata) / "EldenRing"
    saves = sorted(
        (directory / "ER0000.sl2").resolve()
        for directory in root.iterdir()
        if directory.is_dir()
        and directory.name.isdigit()
        and (directory / "ER0000.sl2").is_file()
    )
    if not saves:
        raise RuneEditError("未找到 ER0000.sl2。/ No ER0000.sl2 save was found.")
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
        if not any(info["slot"] == requested for info in slots):
            raise RuneEditError(f"Slot {requested} 为空或不可用。")
        return requested
    if len(slots) == 1:
        selected = slots[0]["slot"]
        print(f"自动选择 Slot {selected}。/ Automatically selected Slot {selected}.")
        return selected
    if not slots:
        raise RuneEditError("存档中没有角色。")
    while True:
        answer = input("请输入 Slot 编号（0-9）/ Enter Slot number (0-9): ").strip()
        if answer.isdigit() and any(info["slot"] == int(answer) for info in slots):
            return int(answer)
        print("槽位无效或为空，请重试。/ Invalid or empty slot; try again.")


def is_game_running() -> bool:
    if os.name != "nt":
        raise RuneEditError("当前脚本仅支持 Windows。/ Windows only.")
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
        raise RuneEditError("无法检查 eldenring.exe 是否运行。")
    return any(
        any("eldenring.exe" in field.lower() for field in row)
        for row in csv.reader(result.stdout.splitlines())
    )


def require_game_closed() -> None:
    if is_game_running():
        raise RuneEditError(
            "检测到 eldenring.exe 正在运行。请完全退出游戏后重试。\n"
            "eldenring.exe is running. Fully close the game and try again."
        )


def write_new_file(path: Path, data: bytes) -> None:
    path = path.expanduser().resolve()
    if path.exists():
        raise RuneEditError(f"输出文件已存在，拒绝覆盖：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if temporary.read_bytes() != data:
            raise RuneEditError("临时文件写入后验证失败。")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def install_live_save(save: Path, candidate: bytes, report: dict) -> Path:
    save = save.resolve()
    if save.parent.parent.name.lower() != "eldenring" or not save.parent.name.isdigit():
        raise RuneEditError(
            "原地修改仅允许本机 EldenRing\\<SteamID> 存档；外部文件请使用 --output。"
        )
    backup_save = save.with_name("ER0000.sl2.bak")
    if not backup_save.is_file():
        raise RuneEditError(f"缺少 ER0000.sl2.bak：{backup_save}")

    original_main = save.read_bytes()
    original_bak = backup_save.read_bytes()
    original_main_hash = sha256_bytes(original_main)
    original_bak_hash = sha256_bytes(original_bak)
    root = save.parent.parent
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = root / "RuneEditorBackups" / f"{timestamp}-{uuid.uuid4().hex[:8]}"
    backup_dir.mkdir(parents=True, exist_ok=False)
    main_backup = backup_dir / "ER0000.sl2"
    bak_backup = backup_dir / "ER0000.sl2.bak"
    shutil.copy2(save, main_backup)
    shutil.copy2(backup_save, bak_backup)
    if sha256_file(main_backup) != original_main_hash or sha256_file(bak_backup) != original_bak_hash:
        raise RuneEditError("备份校验失败，未修改存档。")

    main_temp = save.with_name(f".{save.name}.{uuid.uuid4().hex}.tmp")
    bak_temp = backup_save.with_name(f".{backup_save.name}.{uuid.uuid4().hex}.tmp")
    try:
        for temporary in (main_temp, bak_temp):
            with temporary.open("xb") as file:
                file.write(candidate)
                file.flush()
                os.fsync(file.fileno())
            if temporary.read_bytes() != candidate:
                raise RuneEditError(f"候选文件验证失败：{temporary}")
        require_game_closed()
        if sha256_file(save) != original_main_hash or sha256_file(backup_save) != original_bak_hash:
            raise RuneEditError("备份后原存档发生变化，已停止安装。")
        try:
            os.replace(main_temp, save)
            os.replace(bak_temp, backup_save)
            if save.read_bytes() != candidate or backup_save.read_bytes() != candidate:
                raise RuneEditError("安装后字节验证失败。")
        except Exception as install_error:
            shutil.copy2(main_backup, save)
            shutil.copy2(bak_backup, backup_save)
            if sha256_file(save) != original_main_hash or sha256_file(backup_save) != original_bak_hash:
                raise RuneEditError(
                    f"安装失败且自动回滚未完成。备份目录：{backup_dir}"
                ) from install_error
            raise RuneEditError("安装失败，原存档已自动恢复。") from install_error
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
    (backup_dir / "rune_edit_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return backup_dir


def main() -> int:
    parser = argparse.ArgumentParser(
        description="查看或修改 Elden Ring 1.17.2 存档中的持有卢恩。"
    )
    parser.add_argument("--save", type=Path, help="可选的 ER0000.sl2；默认自动查找。")
    parser.add_argument("--list-slots", action="store_true", help="只读列出角色和卢恩。")
    parser.add_argument("--slot", type=int, choices=range(SLOT_COUNT), help="角色 Slot（0-9）。")
    parser.add_argument(
        "--set", dest="new_runes", type=parse_rune_value, metavar="RUNES",
        help=f"设置持有卢恩，范围 0-{MAX_RUNES:,}。",
    )
    parser.add_argument(
        "--output", type=Path,
        help="输出为独立文件且不覆盖来源；省略时修改本机主档和 .bak。",
    )
    args = parser.parse_args()

    try:
        if args.output is not None and args.new_runes is None:
            raise RuneEditError("--output 必须与 --set 一起使用。")
        save = choose_save(discover_saves(args.save))
        source = save.read_bytes()
        print(f"存档 / Save: {save}")

        if args.new_runes is None:
            slots = print_slots(source)
            if args.slot is not None:
                selected = next((info for info in slots if info["slot"] == args.slot), None)
                if selected is None:
                    raise RuneEditError(f"Slot {args.slot} 为空或不可用。")
            return 0

        slot_index = choose_slot(source, args.slot)
        require_game_closed()
        candidate, report = build_candidate(source, slot_index, args.new_runes)
        if not report["changed"]:
            print(f"卢恩已经是 {args.new_runes:,}，没有写入任何文件。")
            return 0

        if args.output is not None:
            output = args.output.expanduser().resolve()
            if output == save.resolve():
                raise RuneEditError("--output 不能覆盖来源文件。")
            report_path = output.with_suffix(output.suffix + ".runes.json")
            existing = [path for path in (output, report_path) if path.exists()]
            if existing:
                raise RuneEditError(f"输出文件已存在，拒绝覆盖：{existing}")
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
            print(f"修改完成：{report['old_runes']:,} -> {report['new_runes']:,}")
            print(f"备份目录 / Backup: {backup_dir}")
        return 0
    except (RuneEditError, OSError, ValueError, EOFError) as exc:
        print(f"\n错误 / ERROR:\n{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
