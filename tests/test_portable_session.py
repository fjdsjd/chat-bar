"""Exercise discovery and staging with temporary fixtures. No Steam, profiles or game."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import winreg
from unittest.mock import patch

from app import session


class DiscoveryTests(unittest.TestCase):
    def test_registry_views_and_install_location(self):
        with patch.object(winreg, "OpenKey") as opened, patch.object(winreg, "QueryValueEx") as read:
            read.side_effect = [FileNotFoundError(), (r"D:\Steam", winreg.REG_SZ),
                                (r"C:\Steam", winreg.REG_SZ), FileNotFoundError(),
                                FileNotFoundError(), (r"G:\MyGame", winreg.REG_SZ)]
            found = list(session._registry_paths())
        self.assertEqual(found, [Path(x) for x in (r"D:\Steam", r"C:\Steam", r"G:\MyGame")])
        self.assertIn("Steam App 4150720", opened.call_args.args[1])

    def test_drive_scan_skips_network_and_optical_drives(self):
        with patch.object(session.ctypes.windll.kernel32, "GetLogicalDrives", return_value=0b111100), \
             patch.object(session.ctypes.windll.kernel32, "GetDriveTypeW", side_effect=[3, 4, 5, 2]):
            self.assertEqual(list(session._drives()), [Path("C:/"), Path("F:/")])


class PortableSessionTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = self.base / "Chat Bar"
        runtime = root / ".runtime"
        game = runtime / "game"
        binary = game / session.NAME / "Binaries/Win64"
        self.run = runtime / "sessions/test"
        self.run.mkdir(parents=True)
        self.enterContext(patch.multiple(
            session, ROOT=root, R=runtime, LOADER=runtime / "loader", GAME=game, BIN=binary,
            EXE=binary / session.EXE.name, SHA=hashlib.sha256(b"game").hexdigest(),
        ))
        self.enterContext(patch.dict(os.environ, {"CHAT_BAR_GAME": "", "ProgramFiles": "",
                                                 "ProgramFiles(x86)": "", "ProgramW6432": ""}))
        self.registry = self.enterContext(patch.object(session, "_registry_paths", return_value=[]))
        self.drives = self.enterContext(patch.object(session, "_drives", return_value=[]))
        self.choose = self.enterContext(patch.object(session, "_choose_game", side_effect=AssertionError))
        self.enterContext(patch.object(session.subprocess, "Popen", side_effect=AssertionError))

    @staticmethod
    def put(path, data=b"test"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def install(self, folder, payload=b"game"):
        self.put(folder / session.EXE.relative_to(session.GAME), payload)
        return folder

    def bundle(self):
        for name in session.LOADER_FILES:
            self.put(session.LOADER / name, name.encode())
        for name in ("interface", "table_hand", "hud", "native_volume", "main"):
            self.put(session.ROOT / "app" / (name + ".lua"))
        for name in ("story", "story_index", "story_text", "native", "native_limit", "fixture"):
            self.put(session.ROOT / "story" / (name + ".lua"))

    def test_explicit_game_executable_or_library_bypasses_discovery(self):
        library = self.base / "游戏 库"
        game = self.install(library / "steamapps/common" / session.NAME)
        exe = game / session.EXE.relative_to(session.GAME)
        for arg in (game, game / session.NAME, exe, exe.parent, game.parent, library / "steamapps", library):
            with self.subTest(arg=arg.name):
                os.environ["CHAT_BAR_GAME"] = f'"{arg}"'
                self.assertEqual(session.find_game(), game)
        os.environ["CHAT_BAR_GAME"] = str(self.base / "missing")
        with self.assertRaisesRegex(RuntimeError, "CHAT_BAR_GAME"):
            session.find_game()
        self.registry.assert_not_called()
        self.drives.assert_not_called()

    def test_modern_and_legacy_custom_steam_libraries_and_manifest(self):
        steam = self.base / "steam"
        self.registry.return_value = [steam]
        remote = self.base / "other drive/自定义库"
        game = self.install(remote / "steamapps/common/Alternate Name")
        self.put(remote / "steamapps/appmanifest_4150720.acf",
                 b'"AppState"\n{\n"installdir" "Alternate Name"\n}')
        quoted = json.dumps(str(remote), ensure_ascii=False)
        for folder, key in (("steamapps", "path"), ("config", "1"), ("config", "BaseInstallFolder_1")):
            with self.subTest(key=key):
                vdf = f'"libraryfolders"\n{{\n"0"\n{{\n"{key}"\t{quoted}\n}}\n}}'
                path = self.put(steam / folder / "libraryfolders.vdf", vdf.encode("utf-8-sig"))
                self.assertEqual(session.find_game(), game)
                path.unlink()

    def test_multiple_drives_skip_wrong_build_and_missing_manifests(self):
        drives = [self.base / "disk-a", self.base / "disk-b"]
        self.drives.return_value = drives
        self.install(drives[0] / "Steam/steamapps/common" / session.NAME, b"older")
        game = self.install(drives[1] / "SteamLibrary/steamapps/common" / session.NAME)
        self.assertEqual(session.find_game(interactive=False), game)

    def test_program_files_and_manual_directory_picker(self):
        os.environ["ProgramFiles(x86)"] = str(self.base / "programs")
        game = self.install(self.base / "programs/Steam/steamapps/common" / session.NAME)
        self.assertEqual(session.find_game(), game)
        os.environ["ProgramFiles(x86)"] = ""
        with self.assertRaisesRegex(RuntimeError, "找不到"):
            session.find_game(interactive=False)
        self.choose.assert_not_called()
        self.choose.side_effect = None
        self.choose.return_value = game
        self.assertEqual(session.find_game(), game)
        self.choose.assert_called_once_with()

    def test_invalid_build_conflicting_mod_and_recursion_are_rejected(self):
        self.bundle()
        original = self.install(self.base / "vendor", b"wrong build")
        self.registry.return_value = [original]
        with self.assertRaisesRegex(RuntimeError, "游戏版本"):
            session.prepare(self.run)
        self.install(original)
        for filename in ("dwmapi.dll", "ue4ss", "steam_appid.txt"):
            marker = self.put(original / session.BIN.relative_to(session.GAME) / filename)
            with self.assertRaisesRegex(RuntimeError, "其它模组"):
                session.prepare(self.run)
            marker.unlink()
        self.registry.return_value = [self.install(self.base)]
        with self.assertRaisesRegex(RuntimeError, "独立目录"):
            session.prepare(self.run)
        self.assertFalse(session.GAME.exists())

    def test_preparation_installs_only_in_copy_and_revalidates_it(self):
        original = self.install(self.base / "vendor")
        self.registry.return_value = [original]
        self.put(original / session.NAME / "Saved/test.fixture")
        before = session.inventory(original)
        with self.assertRaisesRegex(RuntimeError, "loader"):
            session.prepare(self.run)
        self.bundle()
        session.prepare(self.run)
        self.assertEqual(session.inventory(original), before)
        self.assertFalse((session.GAME / session.NAME / "Saved").exists())
        for name in session.LOADER_FILES:
            self.assertEqual((session.BIN / name).read_bytes(), name.encode())
        scripts = session.BIN / "ue4ss/Mods/ChatBar/Scripts"
        self.assertEqual({p.stem for p in scripts.glob("*.lua")}, {
            "main", "config", "interface", "hud", "table_hand", "native_volume", "story",
            "story_index", "story_text", "native", "native_limit",
        })
        self.assertIn("dev=false", (scripts / "config.lua").read_text(encoding="utf8"))
        self.assertEqual((session.BIN / "steam_appid.txt").read_text().strip(), "4150720")
        self.registry.side_effect = AssertionError
        session.prepare(self.run)
        session.EXE.write_bytes(b"changed")
        with self.assertRaisesRegex(RuntimeError, "副本版本"):
            session.prepare(self.run)

    def test_failed_copy_never_becomes_the_private_install(self):
        self.bundle()
        original = self.install(self.base / "vendor")
        self.registry.return_value = [original]

        def swapped(source, staged, **kwargs):
            self.install(staged, b"changed during copy")

        with patch.object(session.shutil, "copytree", side_effect=swapped):
            with self.assertRaisesRegex(RuntimeError, "复制期间"):
                session.prepare(self.run)
        self.assertFalse(session.GAME.exists())
        self.assertFalse(list(session.R.glob("copy-*")))

    def test_unicode_session_path_can_fall_back_to_relative_ascii(self):
        root = self.base / "模组"
        run = root / "sessions/test"
        with patch.object(session, "BIN", root / "game/fake/Binaries/Win64"), \
             patch.object(session.ctypes.windll.kernel32, "GetShortPathNameW", return_value=0):
            path = session._session_path(run)
            self.assertTrue(path.isascii())
            self.assertEqual((session.BIN / path).resolve(), run)


if __name__ == "__main__":
    unittest.main()
