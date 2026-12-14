"""Exercise the update on disposable directories, without touching user settings."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import update


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.install = root / "existing installation"
        self.resources = root / "Resources"
        self.iterm = root / "Application Support" / "iTerm2"
        for folder in (self.install, self.resources, self.iterm):
            folder.mkdir(parents=True)
        for name in ("statusline.py", "usage.py"):
            (self.install / name).write_bytes(b"old")
        self.source = self.resources / "chatgptTemplate@2x.png"
        self.source.write_bytes(b"\x89PNG\r\n\x1a\n" + b"test")
        self.maps = self.iterm / "graphic_icons.json"
        self.colors = self.iterm / "graphic_colors.json"
        self.icons = self.iterm, self.resources

    def test_existing_install_preserves_rates_and_repeated_run_is_a_noop(self):
        rates = self.install / "rates.json"
        rates.write_bytes(b"{}")
        backup = update.update(self.install)
        self.assertEqual({p.name for p in backup.iterdir()}, {"statusline.py", "usage.py"})
        self.assertEqual((backup / "usage.py").read_bytes(), b"old")
        for name in update.MODULES:
            self.assertEqual((self.install / name).read_bytes(), Path(update.__file__).with_name(name).read_bytes())
        self.assertEqual(rates.read_bytes(), b"{}")
        self.assertFalse(self.maps.exists())
        self.assertIsNone(update.update(self.install))

    def test_optional_icon_keeps_other_bindings_and_user_colors(self):
        self.maps.write_bytes(b'{"other":["tool"]}')
        self.colors.write_bytes(b'{"codex":"#123456","tool":"#ABCDEF"}')
        backup = update.update(self.install, self.icons)
        self.assertEqual((backup / self.maps.name).read_bytes(), b'{"other":["tool"]}')
        self.assertEqual(json.loads(self.maps.read_bytes()), {"other": ["tool"], "chatgpt": ["codex"]})
        self.assertEqual(self.colors.read_bytes(), b'{"codex":"#123456","tool":"#ABCDEF"}')
        self.assertEqual((self.iterm / "graphic_chatgpt.png").read_bytes(), self.source.read_bytes())
        self.assertIsNone(update.update(self.install, self.icons))

    def test_icon_conflicts_stop_before_writing(self):
        for bad in (b'{', b'[]', b'{"old":["codex"]}', b'{"chatgpt":["other"]}', b'{"other":"bad"}'):
            with self.subTest(data=bad):
                self.maps.write_bytes(bad)
                with self.assertRaises(ValueError):
                    update.update(self.install, self.icons)
                self.assertEqual(self.maps.read_bytes(), bad)
                self.assertEqual((self.install / "statusline.py").read_bytes(), b"old")
                self.assertFalse(self.colors.exists())
                self.assertFalse((self.install / "pricing.py").exists())

    def test_missing_image_preserves_installation(self):
        self.source.unlink()
        with self.assertRaises(ValueError):
            update.update(self.install, self.icons)
        self.assertFalse(self.maps.exists())
        self.assertFalse((self.install / "pricing.py").exists())

    def test_write_failure_restores_old_files_and_removes_only_new_files(self):
        replace = update.os.replace

        def fail_on_last_file(source, destination):
            if destination == self.maps:
                raise PermissionError("test")
            return replace(source, destination)

        self.colors.write_bytes(b'{"other":"#AA0000"}')
        with patch("update.os.replace", side_effect=fail_on_last_file), self.assertRaises(PermissionError):
            update.update(self.install, self.icons)
        for name in ("statusline.py", "usage.py"):
            self.assertEqual((self.install / name).read_bytes(), b"old")
        self.assertFalse((self.install / "pricing.py").exists())
        self.assertFalse(self.maps.exists())
        self.assertFalse((self.iterm / "graphic_chatgpt.png").exists())
        self.assertEqual(self.colors.read_bytes(), b'{"other":"#AA0000"}')

    def test_installation_required_and_symlinks_are_not_replaced(self):
        with self.assertRaises(ValueError):
            update.update(self.resources)
        linked = self.install / "pricing.py"
        linked.symlink_to(self.source)
        with self.assertRaises(ValueError):
            update.update(self.install)
        self.assertTrue(linked.is_symlink())
        self.assertEqual((self.install / "usage.py").read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
