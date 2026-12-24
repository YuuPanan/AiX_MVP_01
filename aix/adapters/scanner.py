import re
import shutil
import socket
import subprocess
from os import environ, name as os_name
from pathlib import Path

from ..errors import BusinessError


def scan_file(data: bytes) -> None:
    port_setting = environ.get("AIX_CLAMD_PORT")
    if port_setting is not None:
        try:
            port = int(port_setting)
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            raise BusinessError(503, "Attachment scanner is unavailable") from None
        scan_with_clamd(data, port)
        return

    configured = environ.get("AIX_CLAMSCAN")
    executable = shutil.which(configured) if configured else None
    if not executable or (os_name == "nt" and Path(executable).suffix.lower() != ".exe"):
        raise BusinessError(503, "Attachment scanner is unavailable")
    try:
        result = subprocess.run(
            [executable, "--no-summary", "--alert-encrypted=yes", "-"],
            input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise BusinessError(503, "Attachment scan did not complete") from None
    if result.returncode == 1:
        raise BusinessError(422, "Attachment failed the security scan")
    if result.returncode != 0:
        raise BusinessError(503, "Attachment scan did not complete")


def scan_with_clamd(data: bytes, port: int) -> None:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=30) as connection:
            connection.sendall(b"zINSTREAM\x00" + len(data).to_bytes(4, "big"))
            connection.sendall(data)
            connection.sendall(b"\x00" * 4)
            with connection.makefile("rb") as records:
                reply = records.read(1024)
    except OSError:
        raise BusinessError(503, "Attachment scan did not complete") from None
    if re.fullmatch(rb"stream: [^\x00\r\n]+ FOUND\x00", reply):
        raise BusinessError(422, "Attachment failed the security scan")
    if reply != b"stream: OK\x00":
        raise BusinessError(503, "Attachment scan did not complete")
