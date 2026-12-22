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
# Built from source, so only Bazel provides it. Without Bazel, set the variable.
OWN_LAUNCHER = os.environ.get("HL_OWN_LAUNCHER")
if os.getenv("TEST_SRCDIR"):
    OWN_LAUNCHER = runfiles.Create().Rlocation(
        "_main/integration-tests/own_launcher" + EXE, source_repo="")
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


class LauncherTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="launcher test ")
        self.addCleanup(temp.cleanup)
        # Compare against the physical working directory reported by getcwd().
        self.root = Path(temp.name).resolve()
        self.output = self.root / ("test" + EXE)
        self.tree = Path(str(self.output) + ".runfiles")
        self.manifest = Path(str(self.tree) + "_manifest")

    def patch(self, *args, large=False, kind=None, transforms=(), export=False, dest=None):
        kind = kind or ("large-" if large else "")
        stub = FILES / ("runfiles-stub-" + kind + TARGET)
        flags = ["--transform=" + ",".join(map(str, transforms))] if transforms else []
        invoke(FINALIZER, "--template", stub, "-o", dest or self.output, *flags,
               "--export-runfiles-env", str(export).lower(), "--", *args)

    def child(self, *args, **env):
        return json.loads(invoke(self.output, *args, cwd=self.root, env={**CLEAN, **env}))

    def symlink_file(self, link, target):
        try:
            link.symlink_to(target)
        except OSError as error:
            if WIN and error.winerror == 1314:
                self.skipTest("Windows runner lacks the symlink privilege")
            raise


class ReleaseTests(LauncherTestCase):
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
            for kind in ("", "large-", "own-"):
                self.patch(program, "/d", "/c", "echo", "success&exit", "/b", "23", kind=kind)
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
        self.assertEqual(len(stubs), 18)
        for stub in stubs:
            lengths = [10, 4095, 4096, 4097, 16385, 80000] if "-large-" in stub.name or "-own-" in stub.name else [10, 256]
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


class OwnRunfilesTests(LauncherTestCase):
    """runfiles_discovery = "own", compiled from source."""

    def own(self, launcher):
        """Put a launcher that uses its own runfiles at this path.

        It runs repo/inner on repo/data and exports the runfiles variables."""
        if not OWN_LAUNCHER:
            self.skipTest("HL_OWN_LAUNCHER is not set")
        launcher.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(OWN_LAUNCHER, launcher)
        launcher.chmod(0o755)
        return launcher

    def add_inner(self, tree):
        """Put the program that the launcher runs into a runfiles tree."""
        (tree / "repo").mkdir(parents=True, exist_ok=True)
        code = ("import json,os,sys;print(json.dumps([sys.argv[1]]+[os.getenv(k) for k in "
                "('RUNFILES_DIR','JAVA_RUNFILES','RUNFILES_MANIFEST_FILE','RUNFILES_MANIFEST_ONLY')]))")
        self.patch(PYTHON, "-c", code, dest=tree / "repo" / ("inner" + EXE))
        return tree

    def add_manifest(self, path, tree, *lines):
        path.write_bytes("".join(f"{line}\n" for line in (
            f"repo/inner{EXE} {(tree / 'repo').as_posix()}/inner{EXE}",
            f"repo/data {(tree / 'repo').as_posix()}/data", *lines)).encode())
        return path

    def foreign(self):
        """Return environments that describe the runfiles of another program."""
        other = self.add_inner(self.root / "other")
        self.add_manifest(other / "MANIFEST", other)
        manifest = {"RUNFILES_MANIFEST_FILE": str(self.add_manifest(self.root / "other_manifest", other))}
        directory = {"RUNFILES_DIR": str(other)}
        return [directory, manifest, {**directory, **manifest, "RUNFILES_MANIFEST_ONLY": "1"}]

    def check_tree(self, command, tree, envs, cwd=None):
        for env in envs:
            with self.subTest(command=str(command), cwd=cwd, env=env):
                result = subprocess.run([str(command)], cwd=cwd or self.root, env={**CLEAN, **env},
                                        capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(json.loads(result.stdout),
                                 [str(tree / "repo/data"), str(tree), str(tree), None, None])

    def check_no_runfiles(self, command, envs):
        for env in envs:
            with self.subTest(command=str(command), env=env):
                result = subprocess.run([str(command)], cwd=self.root, env={**CLEAN, **env},
                                        capture_output=True, timeout=30)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(b"Failed to initialize runfiles. This launcher ignores inherited runfiles", result.stdout)

    def test_own_enclosing_tree(self):
        envs = [{}, *self.foreign()]
        # Windows compares ASCII case-insensitively.
        tree = self.add_inner(self.root / ("app.RunFiles" if WIN else "app.runfiles"))
        package = tree / "_main/pkg"
        tool = self.own(package / "bin" / ("tool" + EXE))
        self.check_tree(tool, tree, envs)
        # The caller may spell the same path in many ways.
        self.check_tree(os.path.join(package, "bin", "..", "bin", tool.name), tree, envs)
        if not WIN:
            self.check_tree("./tool", tree, envs, cwd=tool.parent)
            self.check_tree("bin/../bin/tool", tree, envs, cwd=package)
            self.check_tree("pkg//bin/tool", tree, envs, cwd=package.parent)
            self.check_tree("../../../app.runfiles/_main/./pkg/bin/tool", tree, envs, cwd=package)
            self.check_tree("tool", tree, [{**env, "PATH": "."} for env in envs], cwd=tool.parent)
            # Leaving the tree again doesn't count.
            outside = self.own(self.root / "outside")
            self.check_no_runfiles(str(tree) + "/../outside", envs)
            self.check_no_runfiles(outside, envs)

        # The innermost tree wins, and a similar name is no runfiles tree.
        nested = self.add_inner(tree / "_main/inner.runfiles")
        self.check_tree(self.own(nested / "_main/x.runfiles_dir" / ("tool" + EXE)), nested, envs)

        # Inside a tree, not even a manifest that lists the launcher counts.
        listing = self.add_manifest(self.root / "listing", self.add_inner(self.root / "listed"),
                                    "_main/tool " + tool.as_posix())
        self.check_tree(tool, tree, [{"RUNFILES_MANIFEST_FILE": str(listing)}])

        # A tree beside the launcher wins over the one that contains it.
        self.own(tool)
        beside = self.add_inner(Path(str(tool) + ".runfiles"))
        self.check_tree(tool, beside, envs)

    def test_own_through_symlinks(self):
        envs = [{}, *self.foreign()]
        tree = self.add_inner(self.root / "app.runfiles")
        real = self.own(self.root / "bazel-out" / ("tool" + EXE))
        # Bazel fills the tree with links. Links in it may also name each other.
        link = tree / "_main/bin" / ("tool" + EXE)
        link.parent.mkdir(parents=True)
        self.symlink_file(link, real)
        self.check_tree(link, tree, envs)
        alias = link.with_name("tool3" + EXE)
        self.symlink_file(alias, link.name)
        self.check_tree(alias, tree, envs)
        # A path outside of the tree doesn't tell which tree is meant.
        outside = self.root / ("outside" + EXE)
        self.symlink_file(outside, link)
        self.check_no_runfiles(outside, [*envs, {"RUNFILES_DIR": str(tree)}])

    def junction(self, link, target):
        # Unlike a symlink, a junction needs no privilege.
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                       check=True, stdout=subprocess.DEVNULL)

    @unittest.skipUnless(WIN, "Windows resolves links in the launcher's directory")
    def test_own_through_directory_links(self):
        envs = [{}, *self.foreign()]
        # An IDE can use a link to the tree that has another name.
        tree = self.add_inner(self.root / "app.runfiles")
        self.own(tree / "_main/bin/tool.exe")
        link = self.root / ".app.venv"
        self.junction(link, tree)
        listing = self.add_manifest(self.root / "listing", self.add_inner(self.root / "listed"),
                                    "_main/tool " + (tree / "_main/bin/tool.exe").as_posix())
        self.check_tree(link / "_main/bin/tool.exe", tree,
                        [*envs, {"RUNFILES_DIR": str(link)}, {"RUNFILES_MANIFEST_FILE": str(listing)}])
        # A link in the tree to a directory elsewhere stays in the tree.
        output = self.root / "bazel-out/dir"
        self.own(output / "tool.exe")
        self.junction(tree / "_main/dir", output)
        self.check_tree(tree / "_main/dir/tool.exe", tree, envs)

        # A manifest names the outputs without the bazel-bin junction.
        files = self.add_inner(self.root / "files")
        manifest = self.add_manifest(self.root / "parent_manifest", files,
                                     "_main/tool " + (output / "tool.exe").as_posix())
        self.junction(self.root / "bazel-bin", output)
        self.output = self.root / "bazel-bin/tool.exe"
        expected = [str(files / "repo/data"), None, None, str(manifest), None]
        self.assertEqual(self.child(RUNFILES_MANIFEST_FILE=str(manifest)), expected)

        # As with the real path, the caller's manifest wins over runfiles that
        # an earlier build left beside the launcher.
        stale = self.add_inner(self.root / "stale")
        self.add_manifest(output / "tool.exe.runfiles_manifest", stale)
        for launcher in (output / "tool.exe", self.output):
            with self.subTest(launcher=str(launcher)):
                self.output = launcher
                self.assertEqual(self.child(RUNFILES_MANIFEST_FILE=str(manifest)), expected)
                for env in envs:
                    self.assertEqual(self.child(**env)[0], str(stale / "repo/data"))

    @unittest.skipUnless(WIN, "Elsewhere the program replaces the launcher")
    def test_own_unmaps_unused_manifests(self):
        # Windows can't truncate a mapped file. The launcher waits for the
        # program, but a build must be able to replace the caller's manifest.
        code = "import json,sys;open(sys.argv[2],'w').close();print(json.dumps('replaced'))"
        self.output = tool = self.own(self.root / "tool.exe")
        parent = self.root / "parent.runfiles"
        for tree in (Path(str(tool) + ".runfiles"), parent):
            (tree / "repo").mkdir(parents=True)
            self.patch(PYTHON, "-c", code, dest=tree / "repo/inner.exe")
        # The launcher uses the complete tree that this manifest describes.
        listing = self.add_manifest(parent / "MANIFEST", parent, "_main/tool " + tool.as_posix())
        (parent / "_repo_mapping").touch()
        directory, manifest, _ = self.foreign()
        for env, path in [(directory, self.root / "other/MANIFEST"),
                          (manifest, self.root / "other_manifest"),
                          ({"RUNFILES_DIR": str(parent)}, listing)]:
            with self.subTest(env=env):
                self.assertEqual(self.child(path, **env), "replaced")
                self.assertEqual(path.read_bytes(), b"")

    @unittest.skipUnless(WIN, "Only Windows has verbatim and UNC paths")
    def test_own_verbatim_and_unc_paths(self):
        tree = self.add_inner(self.root / "app.runfiles")
        tool = self.own(tree / "_main/tool.exe")
        self.check_tree("\\\\?\\" + str(tool), tree, [{}, *self.foreign()])
        share = "\\\\localhost\\" + str(self.root).replace(":", "$", 1)
        if not os.path.isdir(share):
            self.skipTest("cannot open " + share)
        verbatim = share.replace("\\\\", "\\\\?\\UNC\\", 1)
        for root in (share, verbatim):
            self.check_tree(root + "\\app.runfiles\\_main\\tool.exe",
                            Path(share, "app.runfiles"), [{}, *self.foreign()])
        files = self.add_inner(self.root / "files")
        self.own(files / "tool.exe")
        manifest = self.add_manifest(self.root / "parent_manifest", files,
                                     "_main/tool " + Path(share, "files/tool.exe").as_posix())
        for root in (share, verbatim):
            with self.subTest(root=root):
                self.output = root + "\\files\\tool.exe"
                self.assertEqual(self.child(RUNFILES_MANIFEST_FILE=str(manifest)),
                                 [str(files / "repo/data"), None, None, str(manifest), None])

    def test_own_inherited_directory(self):
        # A script can start the output of a tool in its data, while only the
        # script's test has a tree.
        tree = self.add_inner(self.root / "test.runfiles")
        tool = self.own(self.root / "bazel-out" / ("tool" + EXE))
        envs = [{"RUNFILES_DIR": str(tree)},
                {"RUNFILES_DIR": str(tree), "RUNFILES_MANIFEST_FILE": self.foreign()[1]["RUNFILES_MANIFEST_FILE"]}]
        # Without a manifest in it, the directory could belong to any program.
        self.check_no_runfiles(tool, envs)
        # An empty variable counts as unset, not as the working directory.
        self.add_manifest(self.root / "MANIFEST", tree, "_main/tool " + tool.as_posix())
        self.check_no_runfiles(tool, [{"RUNFILES_DIR": ""}])
        self.add_manifest(tree / "MANIFEST", tree, "_main/other /other")
        (tree / "_repo_mapping").touch()
        self.check_no_runfiles(tool, envs)
        self.add_manifest(tree / "MANIFEST", tree, "_main/tool " + tool.as_posix())
        self.check_tree(tool, tree, envs)
        # Runfiles beside the launcher can be older than the caller's.
        beside = self.add_inner(Path(str(tool) + ".runfiles"))
        self.check_tree(tool, tree, envs)
        self.check_tree(tool, beside, [{}, *self.foreign()])
        # Bazel can leave the tree empty except for the manifest.
        (tree / "_repo_mapping").unlink()
        self.output = tool
        for env in envs:
            with self.subTest(env=env):
                self.assertEqual(self.child(**env),
                                 [str(tree / "repo/data"), None, None, str(tree / "MANIFEST"), None])

    def test_own_needs_a_manifest_or_the_name_of_a_tree(self):
        # Every tree that Bazel makes ends in .runfiles.
        tree = self.add_inner(self.root / "tree")
        tool = self.own(tree / "_main" / ("tool" + EXE))
        self.check_no_runfiles(tool, [{}, {"RUNFILES_DIR": str(tree)}, *self.foreign()])

    def test_own_inherited_manifest(self):
        # Without a tree, a parent starts the file that its manifest names.
        files = self.add_inner(self.root / "bazel out")
        tool = self.own(files / ("tool" + EXE))
        path = tool.as_posix()
        # Bazel escapes spaces only in the logical name.
        escaped = tool if WIN else self.own(files / "back\\slash\nline")
        encoded = str(escaped).replace("\\", "\\b").replace("\n", "\\n")
        manifest = self.root / "parent_manifest"
        env = {"RUNFILES_MANIFEST_FILE": str(manifest), "RUNFILES_MANIFEST_ONLY": "1"}
        expected = [str(files / "repo/data"), None, None, str(manifest), "1"]
        for launcher, lines in [
            (tool, ["_main/tool " + path]),
            (tool, ["_main/empty ", "_main/tool " + path + "\r", "_main/z /z"]),
            (escaped, [" _main/a\\stool " + encoded]),
        ]:
            self.add_manifest(manifest, files, *lines)
            for more in ({}, {"RUNFILES_DIR": str(self.root / "missing")}):
                with self.subTest(lines=lines, more=more):
                    self.output = launcher
                    self.assertEqual(self.child(**env, **more), expected)
        # Another program's manifest may name similar files.
        for line in [path + " " + str(self.root / "file"), "_main/tool " + path + "2",
                     "_main/tool " + path[:-1], "_main/tool", "_main/tool " + files.as_posix()]:
            with self.subTest(line=line):
                self.add_manifest(manifest, files, line)
                self.check_no_runfiles(tool, [env])
        self.check_no_runfiles(tool, self.foreign())

        # Runfiles beside the launcher can be older than the parent.
        stale = self.add_inner(self.root / "stale")
        self.add_manifest(Path(path + ".runfiles_manifest"), stale)
        beside = self.add_inner(Path(path + ".runfiles"))
        self.add_manifest(manifest, files, "_main/tool " + path)
        self.output = tool
        self.assertEqual(self.child(**env), expected)
        self.check_tree(tool, beside, self.foreign())

        # Both names of a manifest lead to its tree. The tree wins if it is
        # complete, and otherwise holds nothing but the manifest.
        tree = self.add_inner(self.root / "parent.runfiles")
        for name in ("parent.runfiles/MANIFEST", "parent.runfiles_manifest"):
            with self.subTest(name=name):
                manifest = self.add_manifest(self.root / name, files, "_main/tool " + path)
                env = {"RUNFILES_MANIFEST_FILE": str(manifest)}
                self.assertEqual(self.child(**env),
                                 [str(files / "repo/data"), None, None, str(manifest), None])
                (tree / "_repo_mapping").touch()
                self.check_tree(tool, tree, [env])
                (tree / "_repo_mapping").unlink()

    def test_own_adjacent_sources(self):
        envs = [{}, *self.foreign()]
        files = self.add_inner(self.root / "files")
        self.own(self.output)
        self.add_manifest(self.manifest, files)
        for env in envs:
            with self.subTest(env=env):
                self.assertEqual(self.child(**env),
                                 [str(files / "repo/data"), None, None, str(self.manifest),
                                  env.get("RUNFILES_MANIFEST_ONLY")])
        # A materialized tree wins on every platform.
        self.add_inner(self.tree)
        (self.tree / "MANIFEST").touch()
        (self.tree / "_repo_mapping").touch()
        self.check_tree(self.output, self.tree, envs)


@unittest.skipUnless(WIN, "Only Windows has this template")
class OwnRunfilesTemplateTests(OwnRunfilesTests):
    """The same tests with the prebuilt template."""

    def own(self, launcher):
        launcher.parent.mkdir(parents=True, exist_ok=True)
        self.patch("repo/inner" + EXE, "repo/data", kind="own-", transforms=[0, 1], export=True, dest=launcher)
        return launcher


if __name__ == "__main__":
    unittest.main()
