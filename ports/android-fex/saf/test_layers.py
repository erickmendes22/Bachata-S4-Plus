"""Exercise the PS4-facing mount against BSF1 game and update trees."""
import ctypes
import errno
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading


MAGIC = 0x42534631
TOKEN = b"mount-fixture"
ARCHIVE = struct.pack(">4sI4sIIIII", b"PSAR", 0x10004, b"zlib", 62, 30, 1, 65536, 0) + bytes(30)


def metadata(path):
    stat = path.stat()
    return struct.pack(">BQQ", path.is_dir(), stat.st_size, stat.st_mtime_ns // 1_000_000)


class Broker:
    def __init__(self, directory):
        self.directory = directory
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.name = f"tlou-layout-{os.getpid()}-{self.socket.fileno()}"
        self.socket.bind("\0" + self.name)
        self.socket.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                client, _ = self.socket.accept()
            except OSError:
                return
            with client, client.makefile("rb") as stream:
                header = stream.read(12)
                magic, version, operation, token_length, path_length = struct.unpack(">IBBHI", header)
                assert (magic, version, stream.read(token_length)) == (MAGIC, 1, TOKEN)
                self.respond(client, operation, self.directory / os.fsdecode(stream.read(path_length)))

    @staticmethod
    def respond(client, operation, path):
        payload, status, fd = b"", 0, None
        if not path.exists():
            status = 1
        elif operation == 1:
            payload = metadata(path)
        elif operation == 2 and path.is_dir():
            children = list(path.iterdir())
            payload = struct.pack(">I", len(children))
            for child in children:
                name = os.fsencode(child.name)
                payload += struct.pack(">H", len(name)) + name + metadata(child)
        elif operation == 3 and path.is_file():
            fd = os.open(path, os.O_RDONLY)
        else:
            status = 1
        reply = struct.pack(">IBBI", MAGIC, 1, status, len(payload)) + payload
        if fd is None:
            client.sendall(reply)
        else:
            try:
                client.sendmsg([reply], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("i", fd))])
            finally:
                os.close(fd)


def write(root, relative, data):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test(library, temporary, primary, update):
    read = library.tlou_saf_open
    read.argtypes = [ctypes.c_char_p]
    list_entries = library.tlou_saf_list
    callback_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int)
    list_entries.argtypes = [ctypes.c_char_p, callback_type, ctypes.c_void_p]

    os.environ.update(BACHATA_PORT_SAF_ROOT="CUSA00552", TMPDIR=str(temporary),
                      BACHATA_PORT_SAF_TOKEN=TOKEN.decode(), BACHATA_PORT_SAF_SOCKET=update,
                      BACHATA_PORT_SAF_OTHER_SOCKET="", BACHATA_PORT_SAF_OTHER_TOKEN="")
    assert library.tlou_saf_configure_from_env() == 0
    assert library.tlou_saf_base_ready() == 0, "A readable patch.psarc alone is an incomplete installation"

    def assert_bytes(path, expected):
        fd = read(path)
        assert fd >= 0, path
        try:
            assert os.pread(fd, len(expected), 0) == expected, path
        finally:
            os.close(fd)

    os.environ.update(BACHATA_PORT_SAF_ROOT="CUSA00552", TMPDIR=str(temporary),
                      BACHATA_PORT_SAF_TOKEN=TOKEN.decode(), BACHATA_PORT_SAF_OTHER_TOKEN=TOKEN.decode(),
                      BACHATA_PORT_SAF_SOCKET=primary, BACHATA_PORT_SAF_OTHER_SOCKET=update,
                      BACHATA_PORT_SAF_OTHER_UPDATE="1")
    assert library.tlou_saf_configure_from_env() == 0
    assert library.tlou_saf_base_ready() == 1
    paths = {
        b"/app0/eboot.bin": b"update executable",
        b"/hostapp/sce_module/libc.prx": b"base libc",
        b"/app0/build/ps4/main/sp-common.psarc": ARCHIVE + b"base common",
        b"/app0/build/ps4/main/gallery1.psarc": ARCHIVE + b"base gallery",
        b"/app0/build/ps4/main/overlay.psarc": ARCHIVE + b"direct update",
        b"/app0/build/ps4/main/core.psarc": ARCHIVE + b"base flat core",
        b"/app0/build/ps4/main/level.bin": b"updated nested level",
        b"/app0/data/fonts/russian.fnt": b"base font",
        b"/app0/build/ps4/main/publish1/bin-2863488/shaders/bytecode/VS_ScreenSpace.vxo": b"base shader",
    }
    for path, expected in paths.items():
        assert_bytes(path, expected)

    actual = set()
    collect = callback_type(lambda user, name, is_directory: actual.add((name, is_directory)))
    assert list_entries(b"/app0/build/ps4/main", collect, None) == 0
    assert {(b"gallery1.psarc", 0), (b"SP-COMMON.PSARC", 0), (b"overlay.psarc", 0), (b"level.bin", 0),
            (b"publish1", 1), (b".", 1), (b"..", 1)} == actual
    assert read(b"/app0/build/../missing.psarc") == -errno.EACCES
    assert read(b"/app0/build/ps4/main/missing.psarc") == -errno.ENOENT

    # The update folder can be the entry the launcher registered.
    os.environ.update(BACHATA_PORT_SAF_SOCKET=update, BACHATA_PORT_SAF_OTHER_SOCKET=primary,
                      BACHATA_PORT_SAF_OTHER_UPDATE="0")
    assert library.tlou_saf_configure_from_env() == 0
    assert library.tlou_saf_base_ready() == 1
    for path, expected in paths.items():
        assert_bytes(path, expected)
    print("TLOU layered SAF startup files, archive lookup, shaders, case and directory precedence verified")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="tlou-layout-") as name:
        work = Path(name)
        primary, update = work / "base", work / "update"
        base = primary / "CUSA00552"
        write(base, "sce_sys/param.sfo", b"base SFO")
        write(base, "sce_module/libc.prx", b"base libc")
        write(base, "eboot.bin", b"base executable")
        write(base, "Image0/dvdroot_ps4/build/ps4/main/SP-COMMON.PSARC", ARCHIVE + b"base common")
        write(base, "Image0/dvdroot_ps4/build/ps4/main/gallery1.psarc", ARCHIVE + b"base gallery")
        write(base, "Image0/dvdroot_ps4/build/ps4/main/OVERLAY.psarc", ARCHIVE + b"base layout")
        write(base, "Image0/core.psarc", ARCHIVE + b"base flat core")
        write(base, "build/ps4/main/level.bin", b"base direct level")
        write(base, "Image0/dvdroot_ps4/data/fonts/russian.fnt", b"base font")
        write(base, "Image0/dvdroot_ps4/build/ps4/main/publish1/bin-2863488/shaders/bytecode/VS_ScreenSpace.vxo",
              b"base shader")
        write(update, "sce_sys/param.sfo", b"update SFO")
        write(update, "eboot.bin", b"update executable")
        write(update, "patch.psarc", ARCHIVE + b"update archive")
        write(update, "common.psarc", b"PSAR")
        write(update, "app0/build/ps4/main/overlay.psarc", ARCHIVE + b"direct update")
        write(update, "app0/dvdroot_ps4/build/ps4/main/level.bin", b"updated nested level")
        if os.environ.get("TLOU_TEST_FAKE_TRANSPORT") == "1":
            os.environ.update(TLOU_TEST_BASE=str(primary), TLOU_TEST_UPDATE=str(update))
            primary_id, update_id = "base", "update"
        else:
            servers = [Broker(primary), Broker(update)]
            primary_id, update_id = [server.name for server in servers]
        test(ctypes.CDLL(str(Path(sys.argv[1]).resolve())), work, primary_id, update_id)
