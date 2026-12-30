import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "manage_hooks.py"
SPEC = importlib.util.spec_from_file_location("manage_hooks", MODULE_PATH)
manage_hooks = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(manage_hooks)


class ManageHooksTests(unittest.TestCase):
    def test_install_is_idempotent_and_preserves_existing_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hooks.json"
            original = {
                "description": "Other hooks",
                "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]},
            }
            path.write_text(json.dumps(original), encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": directory}):
                manage_hooks.manage("install")
                first = path.read_text(encoding="utf-8")
                manage_hooks.manage("install")
                self.assertEqual(path.read_text(encoding="utf-8"), first)
                installed = json.loads(first)
                self.assertEqual(installed["description"], "Other hooks")
                self.assertEqual(installed["hooks"]["Stop"][0], original["hooks"]["Stop"][0])
                for event in manage_hooks.EVENTS:
                    self.assertEqual(
                        sum(h.get("statusMessage") == manage_hooks.MARKER
                            for group in installed["hooks"][event] for h in group["hooks"]),
                        1,
                    )
                manage_hooks.manage("uninstall")
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["hooks"]["Stop"],
                                 original["hooks"]["Stop"])

    def test_invalid_existing_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hooks.json"
            path.write_text("{broken", encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": directory}):
                with self.assertRaises(json.JSONDecodeError):
                    manage_hooks.manage("install")
            self.assertEqual(path.read_text(encoding="utf-8"), "{broken")


if __name__ == "__main__":
    unittest.main()
