#!/usr/bin/env python3
"""Unit tests for save_core.py using synthetic valid BND4 Elden Ring saves."""

from __future__ import annotations

import hashlib
import struct
import tempfile
import unittest
from pathlib import Path

import save_core as core


def build_synthetic_save(
    steam_id: int = 76561198000000123,
    slots_spec: dict[int, dict] | None = None,
) -> bytes:
    """Build a structurally valid PC BND4 ER0000.sl2 save for testing."""
    total_size = core.USER_DATA11_DATA_OFFSET + 0x1000
    buf = bytearray(total_size)
    buf[0:4] = b"BND4"

    # Embed SteamID in UserData10 + 4
    struct.pack_into("<Q", buf, core.USER_DATA10_DATA_OFFSET + 4, steam_id)

    slots_spec = slots_spec or {}
    for slot_idx, spec in slots_spec.items():
        version = spec.get("version", core.SUPPORTED_SAVE_VERSION)
        name = spec.get("name", f"Tarnished{slot_idx}")
        level = spec.get("level", 120)
        runes = spec.get("runes", 50000)
        runes_memory = spec.get("runes_memory", 250000)

        # ProfileSummary in UserData10
        name_offset = core.PROFILE_NAME_START + slot_idx * core.PROFILE_NAME_STRIDE
        encoded_name = name.encode("utf-16le")[:core.PROFILE_NAME_SIZE]
        buf[name_offset:name_offset + len(encoded_name)] = encoded_name
        struct.pack_into("<i", buf, name_offset + core.PROFILE_LEVEL_OFFSET, level)

        # Slot payload
        _, slot_start = core.slot_bounds(slot_idx)
        slot = bytearray(core.SLOT_SIZE)
        struct.pack_into("<I", slot, 0, version)

        if version == core.SUPPORTED_SAVE_VERSION:
            # Populate a few GaItems (1 weapon, 1 armor, rest empty)
            pos = core.GA_ITEM_LIST_START
            # Entry 0: weapon (handle 0x80000001, item_id 0x00010000) -> +8 + 13
            struct.pack_into("<II", slot, pos, 0x80000001, 0x00010000)
            pos += 8 + 13
            # Entry 1: armor (handle 0x90000002, item_id 0x10020000) -> +8 + 8
            struct.pack_into("<II", slot, pos, 0x90000002, 0x10020000)
            pos += 8 + 8
            # Remaining 5118 empty entries -> 8 bytes each
            ga_end = pos + (core.GA_ITEM_COUNT - 2) * 8

            # PlayerGameData immediately after GaItems
            struct.pack_into("<I", slot, ga_end + core.PLAYER_LEVEL_OFFSET, level)
            struct.pack_into("<I", slot, ga_end + core.PLAYER_RUNES_OFFSET, runes)
            struct.pack_into("<I", slot, ga_end + core.PLAYER_RUNES_MEMORY_OFFSET, runes_memory)
            slot[
                ga_end + core.PLAYER_NAME_OFFSET:
                ga_end + core.PLAYER_NAME_OFFSET + len(encoded_name)
            ] = encoded_name

            # Deterministic layout to TutorialHeader & EventFlags
            projectiles = ga_end + core.GA_ITEMS_TO_PROJECTILES
            struct.pack_into("<I", slot, projectiles, 2)  # 2 projectile records
            regions = projectiles + 4 + 2 * 8 + core.PROJECTILES_TO_REGIONS
            struct.pack_into("<I", slot, regions, 3)  # 3 region records
            acquired = regions + 4 + 3 * 4 + core.REGIONS_TO_ACQUIRED_ITEMS
            tutorial = acquired + core.ACQUIRED_ITEMS_SIZE
            slot[tutorial:tutorial + len(core.TUTORIAL_HEADER)] = core.TUTORIAL_HEADER
            event_flags = tutorial + core.TUTORIAL_DATA_SIZE + core.PRE_EVENT_FLAGS_SIZE

            # Embed SteamID inside slot too to test multi-offset resigning
            struct.pack_into("<Q", slot, event_flags + core.EVENT_FLAGS_SIZE + 0x20, steam_id)

            # Set requested initial flags
            origin = event_flags - core.FAMILY_WORLD_STATE_B
            families = {"origin": origin, "world_state": event_flags}
            for fid, val in spec.get("flags", {}).items():
                core.set_flag(slot, fid, families, val)

        buf[slot_start:slot_start + core.SLOT_SIZE] = slot

    core.recalculate_all_checksums(buf)
    return bytes(buf)


class TestSaveCore(unittest.TestCase):
    def test_inspect_mixed_versions_does_not_crash(self) -> None:
        raw = build_synthetic_save(
            slots_spec={
                0: {"version": 262, "name": "Hero262", "level": 150, "runes": 12345},
                2: {"version": 250, "name": "OldHero250", "level": 80},
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            save_path = Path(tmp) / "ER0000.sl2"
            save_path.write_bytes(raw)
            info = core.inspect_save(save_path)
            self.assertTrue(info["checksums_ok"])
            self.assertEqual(info["occupied_count"], 2)
            self.assertTrue(info["slots"][0]["supported"])
            self.assertEqual(info["slots"][0]["runes"], 12345)
            self.assertFalse(info["slots"][2]["supported"])
            self.assertIn("250", info["slots"][2]["unsupported_reason"])

    def test_patches_reset_and_verify(self) -> None:
        # Simulate killed Patches (3683=True, boss 31000800=True)
        raw = build_synthetic_save(
            slots_spec={
                1: {
                    "version": 262,
                    "name": "PatchesTest",
                    "flags": {3683: True, 3681: True, 31000800: True},
                }
            }
        )
        before = core.inspect_patches_status(raw, 1)
        self.assertTrue(before["dead"])

        candidate, report = core.build_patches_reset_candidate(raw, 1)
        self.assertTrue(report["changed"])
        self.assertTrue(report["md5_verified"])

        after = core.inspect_patches_status(candidate, 1)
        self.assertFalse(after["dead"])
        self.assertTrue(after["is_ready_for_encounter"])

    def test_npc_hostility_repair_and_dead_guard(self) -> None:
        diallos = next(n for n in core.NPCS if n.key == "diallos")
        boc = next(n for n in core.NPCS if n.key == "boc")
        raw = build_synthetic_save(
            slots_spec={
                0: {
                    "version": 262,
                    "name": "NpcTester",
                    "flags": {
                        diallos.hostile: True,
                        diallos.friendly: False,
                        boc.dead: True,
                    },
                }
            }
        )
        # Hostile Diallos -> Friendly
        candidate, report = core.build_npc_hostility_candidate(raw, 0, diallos)
        self.assertTrue(report["changed"])
        self.assertEqual(report["after"]["state"], "friendly")

        # Dead Boc -> Must raise SaveToolError
        with self.assertRaises(core.SaveToolError):
            core.build_npc_hostility_candidate(raw, 0, boc)

    def test_rune_edit_preserves_memory(self) -> None:
        raw = build_synthetic_save(
            slots_spec={0: {"version": 262, "name": "Rich", "runes": 100, "runes_memory": 999999}}
        )
        candidate, report = core.build_rune_edit_candidate(raw, 0, 500_000)
        self.assertTrue(report["changed"])
        self.assertEqual(report["new_runes"], 500_000)
        slot_after = core.inspect_slot(candidate, 0)
        self.assertEqual(slot_after["runes"], 500_000)
        self.assertEqual(slot_after["runes_memory"], 999999)

    def test_resign_updates_all_occurrences_and_checksums(self) -> None:
        old_sid = 76561198000000123
        new_sid = 76561198000000999
        raw = build_synthetic_save(steam_id=old_sid, slots_spec={0: {"version": 262}})
        candidate, report = core.build_resigned_candidate(raw, new_sid)
        self.assertEqual(report["old_steamid64"], old_sid)
        self.assertEqual(report["new_steamid64"], new_sid)
        self.assertGreaterEqual(len(report["steamid_offsets"]), 2)
        self.assertEqual(core.embedded_steam_id(candidate), new_sid)
        core.require_valid_checksums(candidate)

    def test_live_install_backup_and_one_click_rollback(self) -> None:
        raw = build_synthetic_save(
            slots_spec={0: {"version": 262, "name": "BackupHero", "runes": 1000}}
        )
        with tempfile.TemporaryDirectory() as tmp:
            steam_dir = Path(tmp) / "EldenRing" / "76561198000000123"
            steam_dir.mkdir(parents=True)
            main_save = steam_dir / "ER0000.sl2"
            bak_save = steam_dir / "ER0000.sl2.bak"
            main_save.write_bytes(raw)
            bak_save.write_bytes(raw)

            orig_hash = core.sha256_bytes(raw)
            candidate, report = core.build_rune_edit_candidate(raw, 0, 88888)
            backup_dir = core.install_live_save(
                main_save,
                candidate,
                report,
                backup_category="RuneEditorBackups",
                report_filename="rune_edit_report.json",
            )
            self.assertTrue(backup_dir.is_dir())
            self.assertEqual(core.inspect_save(main_save)["slots"][0]["runes"], 88888)
            self.assertEqual(core.sha256_file(main_save), core.sha256_file(bak_save))

            backups = core.list_backups(main_save)
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0]["category"], "RuneEditorBackups")

            # One-click rollback
            core.restore_backup_pair(
                main_save,
                bak_save,
                backups[0]["backup_dir"],
                expected_main_hash=backups[0]["source_sha256"],
                expected_bak_hash=backups[0]["source_bak_sha256"],
            )
            self.assertEqual(core.sha256_file(main_save), orig_hash)
            self.assertEqual(core.sha256_file(bak_save), orig_hash)
            self.assertEqual(core.inspect_save(main_save)["slots"][0]["runes"], 1000)


if __name__ == "__main__":
    unittest.main()
