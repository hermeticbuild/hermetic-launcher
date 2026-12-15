"""Black-box tests of the actual release images, including cross-finalization."""
import hashlib
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
import unittest

WIN = sys.platform == "win32"
MAC = sys.platform == "darwin"
EXE = ".exe" if WIN else ""
CPU = {"amd64": "x86_64", "arm64": "aarch64", "armv7l": "armv7"}.get(
    platform.machine().lower(), platform.machine().lower())
TARGET = CPU + "-" + ("windows" if WIN else "macos" if MAC else "linux") + EXE
FILES = Path(__file__).resolve().parents[1] / "launcher/private/prebuilt/bin"
if os.getenv("TEST_SRCDIR"):
    from python.runfiles import runfiles
    FILES = Path(runfiles.Create().Rlocation(
        "_main/launcher/private/prebuilt/bin/SHA256SUMS.txt")).parent
FILES = Path(os.environ.get("HL_ARTIFACTS", FILES)).resolve()
FINALIZER = FILES / ("finalize-stub-" + TARGET)
PYTHON = str(Path(sys.executable).resolve())
REPORT = "import json,os,sys;print(json.dumps([sys.argv[1:],os.getcwd(),os.getenv('RUNFILES_DIR'),os.getenv('RUNFILES_MANIFEST_FILE'),os.getenv('JAVA_RUNFILES')]))"
CLEAN = {k: v for k, v in os.environ.items()
         if k not in ("RUNFILES_DIR", "JAVA_RUNFILES", "RUNFILES_MANIFEST_FILE")}


def invoke(*args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, timeout=30,
                          stdout=subprocess.PIPE, **kwargs).stdout


def check_signature(test, image):
    """Validate every regenerated CodeDirectory slot with independent SHA-256."""
    u32 = lambda off: struct.unpack_from("<I", image, off)[0]
    pos = 32
    text_size = None
    for _ in range(u32(16)):
        if u32(pos) == 0x19 and image[pos + 8:pos + 15] == b"__TEXT\0":
            text_size = struct.unpack_from("<Q", image, pos + 48)[0]
        if u32(pos) == 0x19 and image[pos + 8:pos + 19] == b"__LINKEDIT\0":
            test.assertEqual(struct.unpack_from("<Q", image, pos + 40)[0], text_size)
        if u32(pos) == 0x1D:
            start = u32(pos + 8)
            test.assertEqual(start + u32(pos + 12), len(image))
            cd = start + struct.unpack_from(">I", image, start + 16)[0]
            test.assertIsNotNone(text_size)
            test.assertEqual(struct.unpack_from(">QQ", image, cd + 64), (0, text_size))
            offset, _, _, pages, limit = struct.unpack_from(">IIIII", image, cd + 16)
            test.assertEqual(limit, start)
            test.assertEqual(pages, (limit + 4095) // 4096)
            for i in range(pages):
                at = cd + offset + 32 * i
                test.assertEqual(image[at:at + 32], hashlib.sha256(
                    image[i * 4096:min(limit, (i + 1) * 4096)]).digest())
            return
        pos += u32(pos + 4)
    test.fail("LC_CODE_SIGNATURE missing")


def check_layout(test, image, config):
    """The configuration occupies exactly its encoded length plus its header."""
    pos = image.index(config) - 32
    size = 32 + len(config)
    if image.startswith(b"\x7fELF"):
        test.assertEqual(len(image), pos + size)
        order = ">" if image[5] == 2 else "<"
        word = "Q" if image[4] == 2 else "I"
    elif image.startswith(b"MZ"):
        order, word = "<", "Q"
        pe = struct.unpack_from("<I", image, 60)[0]
        sections = struct.unpack_from("<H", image, pe + 6)[0]
        optional = struct.unpack_from("<H", image, pe + 20)[0]
        last = pe + 24 + optional + (sections - 1) * 40
        test.assertEqual(struct.unpack_from("<I", image, last + 8)[0], size)
        test.assertEqual(struct.unpack_from("<I", image, last + 20)[0], pos)
    else:
        order, word = "<", "Q"
        section = image.index(b"__config\0")
        test.assertEqual(struct.unpack_from("<QI", image, section + 40), (size, pos))
    test.assertEqual(struct.unpack_from(order + word, image, pos)[0], 2)
    test.assertEqual(struct.unpack_from(order + word, image, pos + 8)[0], 0)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="launcher test ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / ("test" + EXE)
        self.tree = Path(str(self.output) + ".runfiles")
        self.manifest = Path(str(self.tree) + "_manifest")

    def patch(self, *args, large=False, transforms=(), export=False, dest=None):
        stub = FILES / ("runfiles-stub-" + ("large-" if large else "") + TARGET)
        flags = ["--transform=" + ",".join(map(str, transforms))] if transforms else []
        invoke(FINALIZER, "--template", stub, "-o", dest or self.output, *flags,
               "--export-runfiles-env", str(export).lower(), "--", *args)

    def child(self, *args, **env):
        return json.loads(invoke(self.output, *args, cwd=self.root, env={**CLEAN, **env}))

    def test_forwarding_and_chaining(self):
        tricky = ["", "word", "two words", "one\ttwo", '"a"', "é☃", "end \\",
                  'backslash\\"quote', "C:\\tmp\\a b\\"]
        for large in [False, True]:
            inner = self.root / ("inner" + EXE)
            self.patch(PYTHON, "-c", REPORT, "inner", large=large, dest=inner)
            self.patch(str(inner), *tricky[:7], large=large)
            for n in [127, 128, 129, 256]:
                args = [tricky[i % len(tricky)] for i in range(n)]
                values, cwd, *_ = self.child(*args)
                self.assertEqual(values, ["inner"] + tricky[:7] + args)
                self.assertEqual(Path(cwd), self.root)

    def test_no_truncation(self):
        self.patch(PYTHON, "-c", REPORT, *["é" * 128] * 7)
        self.assertEqual(self.child()[0], ["é" * 128] * 7)
        for args in [["é" * 128 + "!"], ["x"] * 8]:
            with self.assertRaises(subprocess.CalledProcessError):
                self.patch(PYTHON, "-c", REPORT, *args)
        values = ["x"] * 35 + ["repo/path", "z" * 5000]
        self.tree.mkdir()
        self.patch(PYTHON, "-c", REPORT, *values, transforms=[38], large=True)
        values[35] = str(self.tree / "repo/path")
        self.assertEqual(self.child()[0], values)

    def test_directory_discovery_and_precedence(self):
        self.tree.mkdir()
        self.patch(PYTHON, "-c", REPORT, "repo/document", transforms=[3], export=True)
        path = self.tree / "repo/document"
        self.assertEqual(self.child(), [[str(path)], str(self.root), str(self.tree), None, str(self.tree)])
        external = self.root / "alternate"
        external.mkdir()
        self.manifest.write_text("repo/document " + str(path) + "\n")
        values, _, directory, manifest, java = self.child(
            RUNFILES_DIR=str(external), RUNFILES_MANIFEST_FILE=str(self.manifest))
        if WIN:
            self.assertEqual((values, directory, manifest, java), ([str(path),], None, str(self.manifest), None))
        else:
            self.assertEqual((values, directory, manifest, java),
                             ([str(external / "repo/document")], str(external), None, str(external)))

    def test_manifest_chain_and_prefix(self):
        physical = self.root / "contains spaces"
        text = ("key ignored\n" * 100000 + "repo/bin/shim ../real\nrepo/real " + PYTHON +
                "\nrepo/tree " + str(self.root) + "\nrepo/tree/deeper " + str(physical) + "\r\n")
        self.manifest.write_bytes(text.encode())
        self.patch("repo/bin/shim", "-c", REPORT, "repo/tree/deeper/file", "unchanged",
                   transforms=[0, 3], export=True)
        values, _, directory, manifest, java = self.child()
        self.assertEqual(values, [str(physical / "file"), "unchanged"])
        self.assertEqual((directory, manifest, java), (None, str(self.manifest), None))
        self.tree.mkdir()
        self.assertEqual(self.child(RUNFILES_MANIFEST_FILE=str(self.manifest))[0], values)

    @unittest.skipIf(WIN, "POSIX symlinks")
    def test_logical_identity(self):
        # Report argv[0] through a native interpreter, bypassing Python's sys.argv rewrite.
        code = "import sys;print(sys.orig_argv[0])"
        self.patch("repo/python", "-c", code, transforms=[0])
        self.manifest.write_text("repo/python real\nrepo/real " + PYTHON + "\n")
        logical = self.tree / "repo/python"
        self.assertEqual(invoke(self.output, env=CLEAN).decode().strip(), str(logical))
        inferred = {**CLEAN, "RUNFILES_MANIFEST_FILE": str(self.manifest)}
        result = subprocess.run([self.output], env=inferred, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"argv[0]", result.stderr)
        self.tree.mkdir()
        self.assertEqual(invoke(self.output, env=inferred).decode().strip(), PYTHON)
        logical.parent.mkdir()
        logical.symlink_to(PYTHON)
        self.assertEqual(invoke(self.output, env=inferred).decode().strip(), str(logical))
        inferred["RUNFILES_MANIFEST_FILE"] = self.manifest.name
        self.assertEqual(invoke(self.output, env=inferred, cwd=self.root).decode().strip(), PYTHON)

    @unittest.skipIf(WIN, "POSIX launch path")
    def test_symlink_and_relative_exec(self):
        self.patch(PYTHON, "-c", REPORT, "repo/file", transforms=[3])
        link = self.root / "非ASCII launcher"
        link.symlink_to(self.output)
        tree = Path(str(link) + ".runfiles")
        tree.mkdir()
        data = subprocess.check_output(["unrelated"], executable="./" + link.name,
                                       env=CLEAN, cwd=self.root)
        self.assertEqual(Path(json.loads(data)[0][0]), tree / "repo/file")

    def test_invalid_repatch(self):
        self.patch(PYTHON, "-c", "pass")
        prior = self.output.read_bytes()
        result = subprocess.run([FINALIZER, "-t", self.output, "-o", self.output, "--", "app"],
                                capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"mismatched", result.stderr)
        self.assertEqual(prior, self.output.read_bytes())

    def test_oversized_runtime_arguments(self):
        if not (WIN or sys.platform.startswith("linux")):
            self.skipTest("OS-specific spawn limits")
        # Use a file so the test runner itself doesn't hit the command line limit.
        size = 32767 if WIN else os.sysconf("SC_PAGE_SIZE") * 32
        config = self.root / "config"
        config.write_bytes(b"\0a" + PYTHON.encode() + b"\0a-c\0apass\0a" + b"x" * size + b"\0\0\0")
        invoke(FINALIZER, "--template", FILES / ("runfiles-stub-large-" + TARGET),
               "--config", config, "-o", self.output)
        result = subprocess.run([self.output], capture_output=True, env=CLEAN)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"exceeds", result.stderr)

    @unittest.skipUnless(WIN, "Windows job objects")
    def test_child_dies_when_launcher_exits(self):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.patch(PYTHON, "-c", "import os,time;print(os.getpid(),flush=True);time.sleep(30)")
        with subprocess.Popen([self.output], stdout=subprocess.PIPE) as launcher:
            pid = int(launcher.stdout.readline())
            handle = kernel.OpenProcess(0x100000, False, pid)
            self.assertTrue(handle)
            try:
                launcher.kill()
                launcher.wait(timeout=5)
                self.assertEqual(kernel.WaitForSingleObject(handle, 5000), 0)
            finally:
                kernel.CloseHandle(handle)

    def test_exit_and_streams(self):
        self.patch(PYTHON, "-c", "import sys;print(input());print('bad',file=sys.stderr);sys.exit(23)")
        child = subprocess.run([self.output], text=True, input="hello\n", capture_output=True)
        self.assertEqual((child.stdout, child.stderr, child.returncode), ("hello\n", "bad\n", 23))

    def test_invalid_template(self):
        raw = (FILES / ("runfiles-stub-" + TARGET)).read_bytes()
        source = self.root / "invalid"
        self.output.write_bytes(b"untouched")
        for corrupt in [raw[:-1], raw[:48], raw + b"x", b"legacy template", raw.replace(b"CPP-02", b"CPP-00")]:
            source.write_bytes(corrupt)
            result = subprocess.run([FINALIZER, "-t", source, "-o", self.output, "--", "example"],
                                    capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.output.read_bytes(), b"untouched")

    def test_all_images(self):
        stubs = list(FILES.glob("runfiles-stub-*"))
        self.assertEqual(len(stubs), 16)
        for stub in stubs:
            lengths = [10, 4095, 4096, 4097, 16385, 80000] if "-large-" in stub.name else [10, 256]
            for size in lengths:
                config = self.root / "config"
                config.write_bytes(b"\0aexample\0a" + b"x" * size + b"\0\0\0")
                image = invoke(FINALIZER, "-t", stub, "--config", config)
                check_layout(self, image, config.read_bytes())
                self.assertIn(b"x" * size + b"\0", image)
                self.assertEqual(image, invoke(FINALIZER, "-t", stub, "--config", config))
                if stub.name.endswith("macos"):
                    check_signature(self, image)
                    if MAC:
                        self.output.write_bytes(image)
                        invoke("codesign", "--verify", self.output)


if __name__ == "__main__":
    unittest.main()
