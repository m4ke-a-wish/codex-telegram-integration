import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
import telegram_goals as plugin


class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.temporary.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = {"token": "test-token", "chat_id": 123}

    def test_notifies_once_per_goal_transition(self):
        active = {"objective": "Fix the build", "createdAt": 10, "status": "active"}
        blocked = dict(active, status="blocked")
        complete = dict(active, status="complete")
        with mock.patch.object(plugin, "send_to_paired_chat") as send:
            self.assertFalse(plugin.reconcile(None, "thread-1", "project", self.config))
            self.assertTrue(plugin.reconcile(active, "thread-1", "project", self.config))
            self.assertFalse(plugin.reconcile(active, "thread-1", "project", self.config))
            self.assertTrue(plugin.reconcile(blocked, "thread-1", "project", self.config))
            self.assertTrue(plugin.reconcile(complete, "thread-1", "project", self.config))
            self.assertFalse(plugin.reconcile(complete, "thread-1", "project", self.config))
        self.assertEqual(send.call_count, 3)
        self.assertIn("blocked", send.call_args_list[1].args[1])
        self.assertIn("achieved", send.call_args_list[2].args[1])

    def test_does_not_commit_state_when_telegram_send_fails(self):
        active = {"objective": "Fix the build", "createdAt": 10, "status": "active"}
        plugin.reconcile(None, "thread-2", "project", self.config)
        with mock.patch.object(plugin, "send_to_paired_chat", side_effect=plugin.TelegramError("offline")):
            with self.assertRaises(plugin.TelegramError):
                plugin.reconcile(active, "thread-2", "project", self.config)
        state = plugin.read_json(plugin.state_dir() / "thread-2.json")
        self.assertIsNone(state["status"])


class PairingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.temporary.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pairs_only_matching_private_chat(self):
        updates = [
            {"update_id": 1, "message": {"chat": {"id": 999, "type": "private"},
                                          "from": {"id": 999}, "text": "/start wrong"}},
            {"update_id": 2, "message": {"chat": {"id": -10, "type": "group"},
                                          "from": {"id": 123}, "text": "/start code"}},
            {"update_id": 3, "message": {"chat": {"id": 123, "type": "private"},
                                          "from": {"id": 123}, "text": "/start code"}},
        ]

        def fake_api(token, method, payload):
            if method == "getMe":
                return {"is_bot": True, "username": "test_alert_bot"}
            if method == "getWebhookInfo":
                return {"url": ""}
            if method == "getUpdates":
                return updates
            if method == "sendMessage":
                self.assertEqual(payload["chat_id"], 123)
                return {"message_id": 1}
            self.fail(f"Unexpected method: {method}")

        with mock.patch.object(plugin.sys.stdin, "isatty", return_value=True), \
             mock.patch.object(plugin.getpass, "getpass", return_value="token"), \
             mock.patch.object(plugin.secrets, "token_urlsafe", return_value="code"), \
             mock.patch.object(plugin, "telegram_call", side_effect=fake_api):
            self.assertEqual(plugin.setup(), 0)
        config = plugin.load_config()
        self.assertEqual(config["chat_id"], 123)
        if os.name != "nt":
            self.assertEqual(plugin.config_path().stat().st_mode & 0o777, 0o600)


class HookTests(unittest.TestCase):
    def test_new_session_baselines_before_starting_watcher(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": directory}), \
                 mock.patch.object(plugin, "load_config", return_value={"token": "x", "chat_id": 1}), \
                 mock.patch.object(plugin, "read_hook_input", return_value={
                     "session_id": "thread-3", "source": "startup", "cwd": "/work/example"
                 }), \
                 mock.patch.object(plugin, "spawn_detached") as spawn:
                self.assertEqual(plugin.hook_start(), 0)
                state = plugin.read_json(plugin.state_dir() / "thread-3.json")
                self.assertIsNone(state["status"])
                self.assertEqual(spawn.call_args.args[0][-2:], ["thread-3", "example"])


@unittest.skipUnless(shutil.which("codex"), "Codex CLI is not installed")
class AppServerTests(unittest.TestCase):
    def test_separate_client_observes_goal_status_change(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"CODEX_HOME": directory}):
                writer = plugin.AppServer()
                reader = plugin.AppServer()
                try:
                    thread = writer.request("thread/start", {})["thread"]["id"]
                    writer.request("thread/goal/set", {
                        "threadId": thread, "objective": "integration test", "status": "active"
                    })
                    self.assertEqual(reader.get_goal(thread)["status"], "active")
                    writer.request("thread/goal/set", {"threadId": thread, "status": "complete"})
                    self.assertEqual(reader.get_goal(thread)["status"], "complete")
                finally:
                    reader.close()
                    writer.close()

    def test_hook_starts_and_stops_detached_watcher(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = {
                "CODEX_HOME": str(Path(directory) / "codex"),
                "XDG_CONFIG_HOME": str(Path(directory) / "config"),
                "XDG_STATE_HOME": str(Path(directory) / "state"),
            }
            Path(environment["CODEX_HOME"]).mkdir()
            with mock.patch.dict(os.environ, environment):
                plugin.write_json_private(plugin.config_path(), {"token": "fake", "chat_id": 123})
                server = plugin.AppServer()
                try:
                    thread = server.request("thread/start", {})["thread"]["id"]
                    event = {"session_id": thread, "source": "startup", "cwd": directory}
                    with mock.patch.object(plugin, "read_hook_input", return_value=event):
                        self.assertEqual(plugin.hook_start(), 0)
                        lock_path = plugin.state_dir() / f"{thread}.lock"
                        started = False
                        for _ in range(40):
                            lock = plugin.acquire_lock(lock_path)
                            if lock is None:
                                started = True
                                break
                            lock.close()
                            time.sleep(0.1)
                        self.assertTrue(started, "watcher did not start")
                        self.assertEqual(plugin.hook_stop(), 0)
                        stopped = False
                        for _ in range(40):
                            lock = plugin.acquire_lock(lock_path)
                            if lock is not None:
                                lock.close()
                                stopped = True
                                break
                            time.sleep(0.1)
                        self.assertTrue(stopped, "watcher did not stop")
                finally:
                    server.close()


if __name__ == "__main__":
    unittest.main()
