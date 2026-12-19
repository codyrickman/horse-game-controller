"""Firmware release selection, validation and deployment checks."""

import hashlib
import io
import json
from pathlib import Path
import queue
import stat
import sys
import unittest
from unittest.mock import Mock, patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "companion/src"))

from companion_app import firmware_update as update
from companion_app.app import App


def archive(entries=None):
    files = {
        "boot.py": b"boot",
        "main.py": b"main",
        "config.py": b"config",
        "controller/__init__.py": b"",
        "controller/comms.py": b"comms",
        "controller/version.py": b'VERSION = "1.2.3"\n',
    }
    if entries:
        files.update(entries)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as out:
        for name, value in files.items():
            out.writestr(name, value)
    return buffer.getvalue()


def release(data, version="1.2.3"):
    name = f"HorseControllerFirmware-{version}.zip"
    url = f"https://github.com/{update.REPOSITORY}/releases/download/firmware-v{version}/{name}"
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    return update.FirmwareRelease(version, url, digest, len(data))


def github_release(data, version="1.2.3"):
    item = release(data, version)
    return {
        "tag_name": "firmware-v" + version, "draft": False, "prerelease": False,
        "assets": [{
            "name": f"HorseControllerFirmware-{version}.zip",
            "browser_download_url": item.url, "digest": item.digest, "size": item.size,
        }],
    }


class FirmwareUpdateTests(unittest.TestCase):
    def test_release_payload_from_repository_matches_archive_validator(self):
        source = ROOT / "firmware"
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as out:
            for path in [source / "boot.py", source / "main.py", source / "config.py",
                         *sorted((source / "controller").glob("*.py"))]:
                data = (b'VERSION = "1.2.3"\n' if path.name == "version.py"
                        else path.read_bytes())
                out.writestr(path.relative_to(source).as_posix(), data)
        data = buffer.getvalue()
        with patch.object(update, "_read_url", return_value=data):
            files = update.download_archive(release(data))
        self.assertEqual(files["controller/version.py"], b'VERSION = "1.2.3"\n')
        self.assertEqual(set(files), {
            "boot.py", "main.py", "config.py",
            *("controller/" + path.name for path in (source / "controller").glob("*.py")),
        })

    def test_selects_highest_firmware_not_latest_companion_or_prerelease(self):
        data = archive()
        newer = github_release(data, "1.10.0")
        prerelease = github_release(data, "9.0.0")
        prerelease["prerelease"] = True
        response = [github_release(data, "1.2.3"), {"tag_name": "companion-v99.0.0"},
                    prerelease, newer]
        with patch.object(update, "_read_url", return_value=json.dumps(response).encode()):
            self.assertEqual(update.latest_release().version, "1.10.0")

    def test_rejects_bad_release_metadata_and_missing_releases(self):
        data = archive()
        bad = github_release(data)
        bad["assets"][0]["browser_download_url"] = "https://example.com/firmware.zip"
        for response in ([], [bad]):
            with self.subTest(response=response), patch.object(
                update, "_read_url", return_value=json.dumps(response).encode()
            ), self.assertRaises(ValueError):
                update.latest_release()
        for value in ("1.02.3", "1.2", "v1.2.3", "1.2.3-alpha", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                update.parse_version(value)

    def test_validates_digest_version_and_archive_paths(self):
        data = archive()
        with patch.object(update, "_read_url", return_value=data):
            files = update.download_archive(release(data))
        self.assertIn("controller/comms.py", files)
        for data in (
            archive({"../calibration.json": b"overwrite"}),
            archive({"calibration.json": b"overwrite"}),
            archive({"controller/version.py": b'VERSION = "2.0.0"\n'}),
        ):
            with self.subTest(data=data), patch.object(update, "_read_url", return_value=data):
                with self.assertRaises(ValueError):
                    update.download_archive(release(data))
        data = archive()
        with patch.object(update, "_read_url", return_value=data + b"x"):
            with self.assertRaisesRegex(ValueError, "digest"):
                update.download_archive(release(data))

    def test_rejects_symlink_and_duplicate_entries(self):
        for extra in ("symlink", "duplicate"):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as out:
                for name, content in (
                    ("boot.py", b"b"), ("main.py", b"m"), ("config.py", b"c"),
                    ("controller/__init__.py", b""), ("controller/comms.py", b"c"),
                    ("controller/version.py", b'VERSION = "1.2.3"\n'),
                ):
                    out.writestr(name, content)
                if extra == "symlink":
                    info = zipfile.ZipInfo("controller/evil.py")
                    info.create_system = 3
                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    out.writestr(info, "../calibration.json")
                else:
                    import warnings
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", UserWarning)
                        out.writestr("boot.py", b"other")
            data = buffer.getvalue()
            with self.subTest(extra=extra), patch.object(update, "_read_url", return_value=data):
                with self.assertRaises(ValueError):
                    update.download_archive(release(data))

    def test_flash_verifies_each_file_writes_version_last_and_preserves_calibration(self):
        data = archive()
        with patch.object(update, "_read_url", return_value=data):
            files = update.download_archive(release(data))
        transport = Mock()
        transport.fs_exists.return_value = True
        transport.fs_isdir.return_value = True
        transport.fs_readfile.side_effect = lambda name: files[name]
        with patch.object(update, "SerialTransport", return_value=transport):
            update.flash("COM3", files)
        transport.enter_raw_repl.assert_called_once_with(soft_reset=False)
        written = [call.args[0] for call in transport.fs_writefile.call_args_list]
        self.assertEqual(written[-1], "controller/version.py")
        self.assertNotIn("calibration.json", written)
        transport.exec_raw_no_follow.assert_called_once()
        transport.close.assert_called_once()

    def test_flash_failure_closes_port_without_reset(self):
        transport = Mock()
        transport.fs_exists.return_value = True
        transport.fs_isdir.return_value = True
        transport.fs_writefile.side_effect = OSError("disk full")
        with patch.object(update, "SerialTransport", return_value=transport):
            with self.assertRaisesRegex(OSError, "disk full"):
                update.flash("COM3", {"main.py": b"main", "controller/version.py": b"v"})
        transport.exec_raw_no_follow.assert_not_called()
        transport.close.assert_called_once()


class FirmwareUpdateUITests(unittest.TestCase):
    def setUp(self):
        self.app = App.__new__(App)
        self.app.root = Mock()
        self.app._update_phase = "version"
        self.app._update_request_id = 1
        self.app._update_timeout = "timer"
        self.app._start_update_worker = Mock()
        self.app._update_error = Mock()

    def test_version_response_and_legacy_unknown_are_explicit(self):
        self.assertTrue(self.app._handle_version_reply({"ok": False, "error": "unknown cmd"}))
        self.assertIsNone(self.app._installed_version)
        self.app._update_phase = "version"
        self.assertTrue(self.app._handle_version_reply(
            {"cmd": "get_version", "id": 1, "ok": True, "version": "1.2.3"}
        ))
        self.assertEqual(self.app._installed_version, "1.2.3")
        self.app._update_phase = "version"
        self.app._handle_version_reply({"cmd": "get_version", "id": 1, "ok": True})
        self.app._update_error.assert_called_once()

    def test_declining_legacy_update_never_downloads_or_flashes(self):
        self.app._installed_version = None
        self.app._update_dialog = Mock()
        self.app._update_queue = queue.Queue()
        self.app._update_queue.put(("checking", release(archive()), None))
        self.app._finish_update = Mock()
        with patch("companion_app.app.messagebox.askyesno", return_value=False) as confirm:
            self.app._update_worker_result()
        self.assertIn("unknown", confirm.call_args.args[1])
        self.app._finish_update.assert_called_once()
        self.app._start_update_worker.assert_not_called()

    def test_new_release_requires_confirmation_before_download(self):
        self.app._installed_version = "1.0.0"
        self.app._update_dialog = Mock()
        self.app._update_queue = queue.Queue()
        candidate = release(archive())
        self.app._update_queue.put(("checking", candidate, None))
        with patch("companion_app.app.messagebox.askyesno", return_value=True) as confirm:
            self.app._update_worker_result()
        self.assertIn("config.py", confirm.call_args.args[1])
        self.app._start_update_worker.assert_called_once_with(
            "downloading", "Downloading and validating firmware...",
            update.download_archive, candidate,
        )

    def test_download_must_finish_and_connection_remain_before_flashing(self):
        self.app._update_queue = queue.Queue()
        self.app._update_queue.put(("downloading", {"main.py": b"main"}, None))
        self.app.link = Mock()
        self.app.link.connected = False
        self.app._connected_port = None
        self.app._update_port = "COM3"
        self.app._update_worker_result()
        self.app._update_error.assert_called_once()
        self.app._start_update_worker.assert_not_called()
        self.app._update_error.reset_mock()
        self.app.link.connected = True
        self.app._connected_port = "COM3"
        self.app._disconnect = Mock()
        self.app._update_queue.put(("downloading", {"main.py": b"main"}, None))
        self.app._update_worker_result()
        self.app._disconnect.assert_called_once()
        self.app._start_update_worker.assert_called_once_with(
            "flashing", "Writing firmware; do not disconnect the controller...",
            update.flash, "COM3", {"main.py": b"main"},
        )


if __name__ == "__main__":
    unittest.main()
