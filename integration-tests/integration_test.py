"""Black-box tests of the actual release images, including cross-finalization."""
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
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
    # On Windows the Python bootstrap may extract this file outside the
    # runfiles root. The caller is always in the main repository.
    FILES = Path(runfiles.Create().Rlocation(
        "_main/launcher/private/prebuilt/bin/SHA256SUMS.txt", source_repo="")).parent
FILES = Path(os.environ.get("HL_ARTIFACTS", FILES)).resolve()
FINALIZER = FILES / ("finalize-stub-" + TARGET)
PYTHON = str(Path(sys.executable).resolve())
REPORT = "import json,os,sys;print(json.dumps([sys.argv[1:],os.getcwd(),os.getenv('RUNFILES_DIR'),os.getenv('RUNFILES_MANIFEST_FILE'),os.getenv('JAVA_RUNFILES')]))"
CLEAN = {k: v for k, v in os.environ.items()
         if k not in ("RUNFILES_DIR", "JAVA_RUNFILES", "RUNFILES_MANIFEST_FILE", "RUNFILES_MANIFEST_ONLY")}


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
        # Compare against the physical working directory reported by getcwd().
        self.root = Path(temp.name).resolve()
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

    def test_runfiles_sources_do_not_mix(self):
        self.tree.mkdir()
        (self.tree / "dir-only").touch()
        physical = self.root / "physical"
        self.manifest.write_text("manifest-only " + physical.as_posix() + "\n", encoding="utf-8")
        self.patch(PYTHON, "-c", REPORT, "dir-only", "manifest-only", transforms=[3, 4], export=True)
        directory = [[str(self.tree / name) for name in ("dir-only", "manifest-only")],
                     str(self.root), str(self.tree), None, str(self.tree)]
        manifest = [["dir-only", str(physical)], str(self.root), None, str(self.manifest), None]
        self.assertEqual(self.child(), manifest if WIN else directory)
        self.assertEqual(self.child(RUNFILES_DIR=str(self.tree)), directory)
        self.assertEqual(self.child(RUNFILES_MANIFEST_FILE=str(self.manifest)), manifest)
        both = {"RUNFILES_DIR": str(self.tree), "RUNFILES_MANIFEST_FILE": str(self.manifest)}
        self.assertEqual(self.child(**both, RUNFILES_MANIFEST_ONLY="1"), manifest)
        self.assertEqual(self.child(**both, RUNFILES_MANIFEST_ONLY="0"), manifest if WIN else directory)
        self.assertEqual(self.child(RUNFILES_MANIFEST_ONLY="1", RUNFILES_DIR=str(self.tree),
                                    RUNFILES_MANIFEST_FILE=str(self.root / "missing")), directory)
        self.assertEqual(self.child(RUNFILES_DIR=str(self.manifest), JAVA_RUNFILES="stale",
                                    RUNFILES_MANIFEST_FILE=str(self.manifest)), manifest)

    @unittest.skipIf(WIN, "Unix tree precedence")
    def test_sparse_and_materialized_trees(self):
        (self.tree / "_main").mkdir(parents=True)
        key = "_main/file"
        destination = self.root / "file"
        destination.touch()
        self.manifest.write_text(f"{key} {destination}\n")
        (self.tree / "MANIFEST").symlink_to(self.manifest)
        self.patch(PYTHON, "-c", REPORT, key, transforms=[3], export=True)
        directory = [[str(self.tree / key)], str(self.root), str(self.tree), None, str(self.tree)]
        self.assertEqual(self.child(), [[str(destination)], str(self.root), None, str(self.manifest), None])
        self.assertEqual(self.child(RUNFILES_DIR=str(self.tree)), directory)
        (self.tree / "_repo_mapping").touch()
        (self.tree / key).symlink_to(destination)
        self.assertEqual(self.child(), directory)

    def test_empty_manifest_and_trailing_separator(self):
        self.tree.mkdir()
        empty = self.root / "empty"
        empty.touch()
        for lookup in (False, True):
            self.patch(PYTHON, "-c", REPORT, "repo/file", export=True,
                       transforms=[3] if lookup else [])
            self.assertEqual(self.child(RUNFILES_MANIFEST_FILE=str(empty))[2:],
                             [str(self.tree), None, str(self.tree)])
        self.assertEqual(self.child(RUNFILES_DIR=str(self.tree) + os.sep)[0],
                         [str(self.tree / "repo/file")])

    def test_escaped_manifest_at_page_boundary(self):
        # Includes an escaped tree prefix, a near miss, a literal backslash,
        # an escaped newline and a final record without a newline or a NUL.
        root = self.root.as_posix()
        records = (f"\r\n repo/a\\sb {root}/dir with spaces\r\n"
                   f"repo/abc {root}/wrong\nrepo/ab {root}/right\n"
                   f"repo/literal {root}/raw\\name\n"
                   f" repo/x\\ny\\bz {root}/line\\nbreak\\btail").encode()
        self.manifest.write_bytes(b"x" * (65536 - len(records)) + records)
        keys = ["repo/a b/file", "repo/ab", "repo/literal", "repo/x\ny\\z"]
        for large in (False, True):
            self.patch(PYTHON, "-c", REPORT, *keys, transforms=range(3, 7), large=large)
            self.assertEqual(self.child()[0], [str(self.root / path) for path in
                             ["dir with spaces/file", "right", "raw\\name", "line\nbreak\\tail"]])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux address-space limit")
    def test_manifest_is_not_copied(self):
        import resource
        # An arena that copies a growing buffer cannot fit in this limit.
        with self.manifest.open("wb") as f:
            f.seek(24 * 1024 * 1024)
            f.write(b"\nrepo/file /resolved\n")
        self.patch("/bin/sh", "-c", 'echo "$1"', "sh", "repo/file", transforms=[4])

        def limit_memory():
            limit = 48 * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

        self.assertEqual(invoke(self.output, env=CLEAN, preexec_fn=limit_memory), b"/resolved\n")

    def test_manifest_chain_and_prefix(self):
        physical = self.root / "contains spaces"
        text = ("key ignored\n" * 100000 + "repo/venv/bin/shim python3\n"
                "repo/venv/bin/python3 ../../../other/bin/real\nother/bin/real " + PYTHON +
                "\nrepo/tree " + str(self.root) + "\nrepo/tree/deeper " + str(physical) + "\r\n")
        self.manifest.write_bytes(text.encode())
        self.patch("repo/venv/bin/shim", "-c", REPORT, "repo/tree/deeper/file", "unchanged",
                   transforms=[0, 3], export=True)
        values, _, directory, manifest, java = self.child()
        self.assertEqual(values, [str(physical / "file"), "unchanged"])
        self.assertEqual((directory, manifest, java), (None, str(self.manifest), None))
        self.tree.mkdir()
        self.assertEqual(self.child(RUNFILES_MANIFEST_FILE=str(self.manifest))[0], values)

    def test_directory_aliases(self):
        real = self.root / "physical tree"
        real.mkdir()
        (real / "item").touch()
        self.manifest.write_text(f"repo/real {real.as_posix()}\nrepo/alias real\n"
                                 "repo/sub/link ../alias\nrepo/self .\nrepo/bin x64\n"
                                 "repo/x64/cc ../bin/compiler\nrepo/x64/cxx ../bin/obj\n"
                                 f"repo/x64/compiler {real.as_posix()}\n"
                                 f"repo/x64/obj {real.as_posix()}\n", encoding="utf-8")
        keys = ["repo/alias", "repo/alias/item", "repo/sub/link/item", "repo/self/self/alias/item",
                "repo/bin/cc/item", "repo/bin/cxx/item"]
        for large in (False, True):
            self.patch(PYTHON, "-c", REPORT, *keys, transforms=range(3, 3 + len(keys)), large=large)
            self.assertEqual(self.child()[0], [str(real)] + [str(real / "item")] * (len(keys) - 1))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux address-space limit")
    def test_directory_alias_cycles(self):
        import resource

        def limit_memory():
            limit = 32 * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

        self.patch("/bin/sh", "-c", 'echo "$1"', "sh", "repo/alias/item", transforms=[4])
        for target in ("real", "alias", "other", "alias/more"):
            self.manifest.write_text(f"repo/alias {target}\nrepo/other alias\nrepo/real /resolved\n"
                                     + "padding /file\n" * 10000)
            result = subprocess.run([self.output], env=CLEAN, preexec_fn=limit_memory,
                                    capture_output=True, timeout=5)
            if target == "real":
                self.assertEqual((result.returncode, result.stdout), (0, b"/resolved/item\n"))
            else:
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"invalid runfiles symlink", result.stdout)

    def symlink_file(self, link, target):
        try:
            link.symlink_to(target)
        except OSError as error:
            if WIN and error.winerror == 1314:
                self.skipTest("Windows runner lacks the symlink privilege")
            raise

    def test_logical_identity(self):
        # Report argv[0] through a native interpreter, bypassing Python's sys.argv rewrite.
        code = "import sys;print(sys.orig_argv[0])"
        self.patch("repo/python", "-c", code, transforms=[0])
        self.manifest.write_text("repo/python real\nrepo/real " + PYTHON + "\n")
        logical = self.tree / "repo/python"
        # An adjacent manifest gives Unix its logical identity. Windows
        # requires the entry to exist even beside the executable.
        self.assertEqual(invoke(self.output, env=CLEAN).decode().strip(), PYTHON if WIN else str(logical))
        inferred = {**CLEAN, "RUNFILES_MANIFEST_FILE": str(self.manifest)}
        result = subprocess.run([self.output], env=inferred, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Cannot preserve the program's runfiles path in argv[0]", result.stdout)
        self.assertEqual(result.stderr, b"")
        self.tree.mkdir()
        self.assertEqual(invoke(self.output, env=inferred).decode().strip(), PYTHON)
        logical.parent.mkdir()
        self.symlink_file(logical, PYTHON)
        self.assertEqual(invoke(self.output, env=inferred).decode().strip(), str(logical))
        inside = self.tree / "MANIFEST"
        inside.write_bytes(self.manifest.read_bytes())
        inferred["RUNFILES_MANIFEST_FILE"] = str(inside)
        self.assertEqual(invoke(self.output, env=inferred).decode().strip(), str(logical))
        inferred["RUNFILES_MANIFEST_FILE"] = self.manifest.name
        self.assertEqual(invoke(self.output, env=inferred, cwd=self.root).decode().strip(), PYTHON)

    def test_long_program_path(self):
        folder = self.root / ("d" * 120) / ("e" * 120)
        folder.mkdir(parents=True)
        target = folder / ("child" + EXE)
        shutil.copy(FINALIZER, target)
        self.assertGreater(len(str(target)), 260)
        self.manifest.write_text("repo/child " + folder.as_posix() + "/./child" + EXE + "\n",
                                 encoding="utf-8")
        self.patch("repo/child", "--version", transforms=[0])
        version = invoke(self.output, env=CLEAN)
        self.assertIn(b"hermetic-launcher-", version)
        self.assertEqual(version, invoke(FINALIZER, "--version"))

    def test_unicode_and_inherited_environment(self):
        self.output = self.root / ("été 日本語 🌏" + EXE)
        tree = Path(str(self.output) + ".runfiles")
        tree.mkdir()
        key = "repo/Grüße 🌏"
        code = "import os,sys,json;print(json.dumps([sys.argv[1],os.environ['INHERITED'],os.environ['JAVA_RUNFILES']]))"
        self.patch(PYTHON, "-c", code, key, transforms=[3], export=True)
        value = "é" * 8192
        self.assertEqual(self.child(INHERITED=value, JAVA_RUNFILES="stale"),
                         [str(tree / key), value, str(tree)])

    def test_symlinked_program(self):
        logical = self.tree / ("python" + EXE)
        self.tree.mkdir()
        self.symlink_file(logical, PYTHON)
        # sys.executable may be derived from argv[0]. Ask the loader for the image.
        code = "import sys,json;image=sys.executable;"
        if WIN:
            code += ("import ctypes as c;buf=c.create_unicode_buffer(32768);"
                     "c.windll.kernel32.GetModuleFileNameW(0,buf,len(buf));image=buf.value;")
        code += "print(json.dumps([sys.orig_argv[0],image]))"
        self.patch(logical.name, "-c", code, transforms=[0])
        arg0, image = self.child()
        self.assertEqual(arg0, str(logical))
        if WIN:
            self.assertEqual(Path(image), Path(PYTHON))

    def test_symlink_and_relative_exec(self):
        self.patch(PYTHON, "-c", REPORT, "repo/file", transforms=[3])
        link = self.root / ("非ASCII launcher" + EXE)
        self.symlink_file(link, self.output)
        tree = Path(str(link) + ".runfiles")
        tree.mkdir()
        data = subprocess.check_output(["unrelated"], executable=str(link) if WIN else "./" + link.name,
                                       env=CLEAN, cwd=self.root)
        self.assertEqual(Path(json.loads(data)[0][0]), tree / "repo/file")

    def test_finalizer_input_aliases(self):
        template = self.root / "input"
        original = (FILES / ("runfiles-stub-" + TARGET)).read_bytes()
        template.write_bytes(original)
        config = self.root / "config"
        data = b"\0aexample\0\0\0"
        config.write_bytes(data)
        hardlink = self.root / "hardlink"
        os.link(template, hardlink)
        for dest in [template, hardlink, config, str(self.root) + os.sep + "." + os.sep + "input"]:
            result = subprocess.run([FINALIZER, "-t", template, "--config", config, "-o", dest],
                                    capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"overwrite", result.stderr)
            self.assertEqual(template.read_bytes(), original)
            self.assertEqual(config.read_bytes(), data)
        self.symlink_file(self.output, template)
        with self.assertRaises(subprocess.CalledProcessError):
            invoke(FINALIZER, "-t", template, "-o", self.output, "--", "example", stderr=subprocess.PIPE)
        self.assertEqual(template.read_bytes(), original)

    def test_finalizer_existing_output_and_cli(self):
        self.output.write_bytes(b"x" * 100000)
        self.tree.mkdir()
        template = FILES / ("runfiles-stub-" + TARGET)
        args = ["--template", template, "--transform", "3", "--transform=4",
                "--export-runfiles-env=false", "--", PYTHON, "-c", REPORT,
                "repo/a", "repo/b", "--transform", "--", "HERMETIC-LAUNCHER-CPP-02:M"]
        expected = invoke(FINALIZER, *args)
        invoke(FINALIZER, "--output", self.output, *args)
        self.assertEqual(self.output.read_bytes(), expected)
        if not WIN:
            self.assertEqual(self.output.stat().st_mode & 0o777, 0o755)
        self.assertEqual(self.child()[0], [str(self.tree / p) for p in ("repo/a", "repo/b")]
                         + ["--transform", "--", "HERMETIC-LAUNCHER-CPP-02:M"])

    def test_invalid_repatch(self):
        self.patch(PYTHON, "-c", "pass")
        prior = self.output.read_bytes()
        result = subprocess.run([FINALIZER, "-t", self.output, "-o", self.output, "--", "app"],
                                capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"mismatched", result.stderr)
        self.assertEqual(prior, self.output.read_bytes())

    def test_oversized_runtime_arguments(self):
        # Use a file so the test runner itself doesn't hit the command line limit.
        if WIN:
            size = 32767
        elif MAC:
            size = os.sysconf("SC_ARG_MAX") + 1
        else:
            size = os.sysconf("SC_PAGE_SIZE") * 32
        config = self.root / "config"
        config.write_bytes(b"\0a" + PYTHON.encode() + b"\0a-c\0apass\0a" + b"x" * size + b"\0\0\0")
        invoke(FINALIZER, "--template", FILES / ("runfiles-stub-large-" + TARGET),
               "--config", config, "-o", self.output)
        result = subprocess.run([self.output], capture_output=True, env=CLEAN)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"exceeds", result.stdout)

    @unittest.skipUnless(WIN, "Windows command-line lookup")
    def test_windows_literal_command(self):
        import ctypes

        # Bazel can omit both COMSPEC and the system directory from PATH.
        system = ctypes.create_unicode_buffer(32768)
        size = ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system))
        self.assertTrue(0 < size < len(system))
        for program in ("cmd", "cmd.exe", Path(system.value) / "cmd.exe"):
            for large in (False, True):
                self.patch(program, "/d", "/c", "echo", "success&exit", "/b", "23", large=large)
                child = subprocess.run([self.output], cwd=self.root, env=CLEAN, text=True,
                                       capture_output=True, timeout=10)
                self.assertEqual((child.stdout.strip(), child.returncode), ("success", 23))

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

    @unittest.skipUnless(WIN, "Windows console events")
    def test_child_finishes_after_console_events(self):
        child = self.root / "child.py"
        child.write_text("""
import ctypes, sys
@ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_ulong)
def handler(event):
    print("event", event, flush=True)
    return 1
ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, 1)
print("ready", flush=True)
sys.stdin.read()
print("finished", flush=True)
sys.exit(23)
""")
        # The events reach every process of a console, so use a separate one.
        console = """
import ctypes, os, signal, subprocess, sys
# Children inherit whether Ctrl-C is ignored. Bazel can start tests that way.
ctypes.windll.kernel32.SetConsoleCtrlHandler(None, 0)
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGBREAK, signal.SIG_IGN)
launcher = subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
print(launcher.stdout.readline(), end="")
for event in signal.CTRL_C_EVENT, signal.CTRL_BREAK_EVENT:
    os.kill(0, event)
    print(launcher.stdout.readline(), end="")
# The child waits for the end of its input. A launcher that doesn't ignore the
# events exits before that and takes the child with it.
try:
    launcher.wait(1)
except subprocess.TimeoutExpired:
    pass
print(launcher.communicate()[0], end="")
print(launcher.returncode)
"""
        for large in [False, True]:
            self.patch(PYTHON, child, large=large)
            result = subprocess.run([PYTHON, "-c", console, self.output], creationflags=subprocess.CREATE_NO_WINDOW,
                                    text=True, capture_output=True, timeout=30)
            self.assertEqual((result.stdout.splitlines(), result.stderr),
                             (["ready", "event 0", "event 1", "finished", "23"], ""))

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

    def test_extended_environment(self):
        self.tree.mkdir()
        config = self.root / "config"
        code = (b"import json,os;print(json.dumps([os.environ['JAVA_RUNFILES'],"
                b"os.environ['HL_LONG'],[os.environ['HL_%d'%i] for i in range(200)]]))")
        # Automatic export sets JAVA_RUNFILES to the tree. Explicit extensions
        # must still use the original value that the parent passed in.
        config.write_bytes(b"\x02a" + PYTHON.encode() + b"\0a-c\0a" + code +
                           b"\0\0JAVA_RUNFILES\0<aextra\0HL_LONG\0>a" + b"x" * 8192 + b"\0" +
                           b"".join(b"HL_%d\0<a%d\0" % (i, i) for i in range(200)) + b"\0")
        invoke(FINALIZER, "-t", FILES / ("runfiles-stub-large-" + TARGET),
               "--config", config, "-o", self.output)
        inherited = {"HL_%d" % i: "" for i in range(199)}
        values = self.child(JAVA_RUNFILES="original", HL_LONG="first", HL_199="last", **inherited)
        self.assertEqual(values, ["extra" + os.pathsep + "original", "first" + os.pathsep + "x" * 8192,
                                  [str(i) for i in range(199)] + ["199" + os.pathsep + "last"]])

    def test_empty_extended_runfile(self):
        self.tree.mkdir()
        self.manifest.write_text("file unused\n")
        config = self.root / "config"
        code = b"import json,os;print(json.dumps([os.environ['PATH'],os.environ['HL_VAR']]))"
        config.write_bytes(b"\x01a" + PYTHON.encode() + b"\0a-c\0a" + code +
                           b"\0\0PATH\0<r\0HL_VAR\0>r\0\0")
        invoke(FINALIZER, "-t", FILES / ("runfiles-stub-large-" + TARGET),
               "--config", config, "-o", self.output)
        for env in ({"RUNFILES_DIR": str(self.tree)}, {"RUNFILES_MANIFEST_FILE": str(self.manifest)}):
            self.assertEqual(self.child(PATH="bin", HL_VAR="lib", **env), ["bin", "lib"])

    def test_environment_operation_encoding(self):
        config = self.root / "config"
        self.output.write_bytes(b"untouched")
        base = b"\0aprogram\0\0"
        for payload, message in [
            (base + b"X\0<", b"truncated"),
            (base + b"X\0<>avalue\0\0", b"invalid value type"),
            (base + b"X\0>zvalue\0\0", b"invalid value type"),
            (base + b"X\0<rfile\0\0", b"inconsistent configuration"),
            (base + b"X\0>t<rfile\0\0\0", b"invalid template piece"),
            (base + b"X=Y\0<avalue\0\0", b"invalid environment key"),
            (b"\0aprogram\0>aarg\0\0\0", b"invalid value type"),
        ]:
            config.write_bytes(payload)
            result = subprocess.run([FINALIZER, "-t", FILES / ("runfiles-stub-large-" + TARGET),
                                     "--config", config, "-o", self.output], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertEqual(self.output.read_bytes(), b"untouched")

        config.write_bytes(base + b"X\0<avalue\0\0")
        result = subprocess.run([FINALIZER, "-t", FILES / ("runfiles-stub-" + TARGET),
                                 "--config", config, "-o", self.output], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"requires the larger stub", result.stderr)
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
                        invoke("codesign", "--verify", "--strict", self.output)


if __name__ == "__main__":
    unittest.main()
