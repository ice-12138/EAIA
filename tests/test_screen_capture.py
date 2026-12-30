import subprocess
import unittest
from pathlib import Path

import screen_capture


def completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class ScreenCaptureTests(unittest.TestCase):
    def test_choose_target_requires_requested_target(self):
        original = screen_capture.list_targets
        screen_capture.list_targets = lambda _: ["phone-a", "phone-b"]
        try:
            self.assertEqual(screen_capture.choose_target("hdc", "phone-b"), "phone-b")
            with self.assertRaisesRegex(screen_capture.CaptureError, "not connected"):
                screen_capture.choose_target("hdc", "missing")
        finally:
            screen_capture.list_targets = original


    def test_capture_once_transfers_and_cleans_remote_file(self):
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            if command[4] == "snapshot_display":
                return completed("success")
            if command[3] == "file":
                Path(command[-1]).write_bytes(b"jpeg")
                return completed("FileTransfer finish")
            return completed("removed")

        original = screen_capture._run
        screen_capture._run = fake_run
        try:
            output_dir = Path(__import__("tempfile").mkdtemp())
            saved = screen_capture.capture_once("hdc", "phone", output_dir)
            self.assertEqual(saved.suffix, ".jpeg")
            self.assertEqual(saved.read_bytes(), b"jpeg")
            self.assertEqual(list(calls[0][0:4]), ["hdc", "-t", "phone", "shell"])
            self.assertEqual(list(calls[-1][3:5]), ["shell", "rm"])
        finally:
            screen_capture._run = original


    def test_capture_once_retries_transient_device_disconnect(self):
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            if command[4] == "snapshot_display":
                snapshots = sum(1 for item in calls if item[4] == "snapshot_display")
                if snapshots <= 2:
                    return completed(stderr="[Fail][E001005] Device not found or connected", returncode=1)
                return completed("success")
            if command[3] == "file":
                Path(command[-1]).write_bytes(b"jpeg")
                return completed("FileTransfer finish")
            return completed("removed")

        original = screen_capture._run
        screen_capture._run = fake_run
        try:
            output_dir = Path(__import__("tempfile").mkdtemp())
            saved = screen_capture.capture_once(
                "hdc", "phone", output_dir, attempts=4, retry_delay=0
            )
            self.assertEqual(saved.read_bytes(), b"jpeg")
            self.assertEqual(sum(1 for item in calls if item[4] == "snapshot_display"), 3)
        finally:
            screen_capture._run = original

    def test_reusable_capture_skips_per_frame_cleanup_and_cleans_once(self):
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            if command[4] == "snapshot_display":
                return completed("success")
            if command[3] == "file":
                Path(command[-1]).write_bytes(b"jpeg")
                return completed("FileTransfer finish")
            return completed("removed")

        original = screen_capture._run
        screen_capture._run = fake_run
        try:
            output_dir = Path(__import__("tempfile").mkdtemp())
            capture = screen_capture.ReusableCapture("hdc", "phone", output_dir)
            first = capture()
            second = capture()
            self.assertEqual(first.read_bytes(), b"jpeg")
            self.assertEqual(second.read_bytes(), b"jpeg")
            snapshot_commands = [c for c in calls if c[4] == "snapshot_display"]
            self.assertEqual(len(snapshot_commands), 2)
            self.assertEqual(snapshot_commands[0][-1], snapshot_commands[1][-1])
            self.assertFalse(any(c[3:5] == ("shell", "rm") for c in calls))

            capture.close()
            cleanup_commands = [c for c in calls if c[3:5] == ("shell", "rm")]
            self.assertEqual(len(cleanup_commands), 1)
            self.assertEqual(cleanup_commands[0][-1], capture.remote_path)
        finally:
            screen_capture._run = original

    def test_main_captures_once_with_default_count(self):
        original = (screen_capture.find_hdc, screen_capture.choose_target, screen_capture.capture_loop)
        screen_capture.find_hdc = lambda _: "hdc"
        screen_capture.choose_target = lambda *_: "phone"
        screen_capture.capture_loop = lambda *args: [Path("screen.jpeg")]
        try:
            self.assertEqual(screen_capture.main(["--output-dir", "captures-test"]), 0)
        finally:
            screen_capture.find_hdc, screen_capture.choose_target, screen_capture.capture_loop = original


if __name__ == "__main__":
    unittest.main()
