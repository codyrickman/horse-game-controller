"""Find, validate and deploy published MicroPython firmware."""

from dataclasses import dataclass
import hashlib
import io
import json
import re
import stat
from urllib.request import Request, urlopen
import zipfile

from mpremote.transport_serial import SerialTransport


REPOSITORY = "codyrickman/horse-game-controller"
API = f"https://api.github.com/repos/{REPOSITORY}/releases"
MAX_DOWNLOAD = 8 * 1024 * 1024
MAX_UNPACKED = 4 * 1024 * 1024
VERSION_PATTERN = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
MODULE_PATTERN = re.compile(r"controller/(?:__init__|[a-z][a-z0-9_]*)\.py\Z")
REQUIRED = {
    "boot.py", "main.py", "config.py", "controller/__init__.py",
    "controller/comms.py", "controller/version.py",
}


def parse_version(value: str) -> tuple[int, int, int]:
    if not isinstance(value, str) or not VERSION_PATTERN.fullmatch(value):
        raise ValueError(f"Invalid firmware version: {value!r}")
    parts = value.split(".")
    if any(len(part) > 9 for part in parts):
        raise ValueError("Firmware version component is too large.")
    return tuple(int(part) for part in parts)


@dataclass(frozen=True)
class FirmwareRelease:
    version: str
    url: str
    digest: str
    size: int


def _read_url(url: str, limit: int, accept: str) -> bytes:
    request = Request(url, headers={
        "Accept": accept,
        "User-Agent": "HorseControllerCompanion",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    with urlopen(request, timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("GitHub response exceeds the size limit.")
    return data


def latest_release() -> FirmwareRelease:
    """Find the highest numbered stable firmware release, not the latest app release."""
    candidates = []
    for page in range(1, 11):
        data = _read_url(f"{API}?per_page=100&page={page}", MAX_DOWNLOAD, "application/vnd.github+json")
        releases = json.loads(data)
        if not isinstance(releases, list):
            raise ValueError("Unexpected GitHub releases response.")
        for release in releases:
            if not isinstance(release, dict):
                raise ValueError("Invalid GitHub release entry.")
            tag = release.get("tag_name")
            if release.get("draft") or release.get("prerelease") or not isinstance(tag, str):
                continue
            if not tag.startswith("firmware-v"):
                continue
            version = tag.removeprefix("firmware-v")
            parsed = parse_version(version)
            candidates.append((parsed, version, release))
        if len(releases) < 100:
            break
    else:
        raise ValueError("Too many releases to safely determine the latest firmware.")
    if not candidates:
        raise ValueError("No published firmware releases found.")
    _, version, release = max(candidates, key=lambda candidate: candidate[0])
    name = f"HorseControllerFirmware-{version}.zip"
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Firmware release has no valid assets.")
    matches = [asset for asset in assets if isinstance(asset, dict) and asset.get("name") == name]
    if len(matches) != 1:
        raise ValueError(f"Firmware release must contain exactly one {name} asset.")
    asset = matches[0]
    url = f"https://github.com/{REPOSITORY}/releases/download/firmware-v{version}/{name}"
    digest = asset.get("digest")
    size = asset.get("size")
    if asset.get("browser_download_url") != url:
        raise ValueError("Unexpected firmware asset URL.")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Firmware asset does not have a valid GitHub SHA-256 digest.")
    if type(size) is not int or not 0 < size <= MAX_DOWNLOAD:
        raise ValueError("Invalid firmware asset size.")
    return FirmwareRelease(version, url, digest, size)


def download_archive(release: FirmwareRelease) -> dict[str, bytes]:
    data = _read_url(release.url, MAX_DOWNLOAD, "application/octet-stream")
    if len(data) != release.size or "sha256:" + hashlib.sha256(data).hexdigest() != release.digest:
        raise ValueError("Firmware download size or digest does not match GitHub.")
    files = {}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if len(archive.infolist()) > 128:
            raise ValueError("Firmware archive contains too many files.")
        total = 0
        for entry in archive.infolist():
            path = entry.filename
            if path not in {"boot.py", "main.py", "config.py"} and not MODULE_PATTERN.fullmatch(path):
                raise ValueError(f"Unexpected firmware archive entry: {path!r}")
            mode = entry.external_attr >> 16
            if entry.is_dir() or stat.S_ISLNK(mode) or path in files:
                raise ValueError(f"Unsafe or duplicate firmware archive entry: {path!r}")
            total += entry.file_size
            if total > MAX_UNPACKED:
                raise ValueError("Firmware archive exceeds the unpacked size limit.")
            files[path] = archive.read(entry)
    if not REQUIRED.issubset(files):
        raise ValueError("Firmware archive is missing required files.")
    expected = f'VERSION = "{release.version}"\n'.encode()
    if files["controller/version.py"] != expected:
        raise ValueError("Firmware archive version does not match its release.")
    return files


def flash(port: str, files: dict[str, bytes]) -> None:
    """Copy only validated firmware files, leaving calibration untouched."""
    transport = SerialTransport(port, baudrate=115200, timeout=10)
    try:
        transport.enter_raw_repl(soft_reset=False)
        if not transport.fs_exists("controller"):
            transport.fs_mkdir("controller")
        elif not transport.fs_isdir("controller"):
            raise ValueError("Controller firmware directory is not a directory.")
        paths = sorted(path for path in files if path != "controller/version.py")
        paths.append("controller/version.py")
        for path in paths:
            transport.fs_writefile(path, files[path])
            if transport.fs_readfile(path) != files[path]:
                raise OSError(f"Firmware verification failed for {path}.")
        transport.exec_raw_no_follow("import time, machine; time.sleep_ms(100); machine.reset()")
    finally:
        transport.close()
