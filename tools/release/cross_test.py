"""Run the actual Linux release pack on an x86-64 runner with qemu-user."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from verify import verify

artifacts = Path("launcher/private/prebuilt/bin").resolve()
verify(artifacts)
native = artifacts / "finalize-stub-x86_64-linux"


def check_launchers(cpu, prefix):
    subprocess.run([os.environ.get("BAZEL", "bazel"), "build", "--config=release",
                    "--platforms=@llvm//platforms:linux_" + cpu, "//tests/runtime:all"], check=True)
    directory = Path("bazel-bin/tests/runtime").resolve()
    # Exercise each startup path with an empty and a long caller argument list.
    for kind, embedded in [("minimal", []), ("direct", ["literal"]), ("many", ["a"] * 20)]:
        for mode in ["source", "prebuilt"]:
            exe = directory / (kind + "_" + mode)
            for args in [[], ["", "two words", "é", "x"] * 1250]:
                actual = subprocess.check_output([*prefix, exe, *args], env={}, timeout=15)
                assert actual == (" ".join(embedded + args) + "\n").encode(), (cpu, kind, mode)
    with tempfile.TemporaryDirectory() as work:
        # Some coreutils builds reject /bin/echo under a different name.
        tool = Path(work) / "tool"
        tool.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        tool.chmod(0o755)
        for mode in ["source", "prebuilt"]:
            actual = subprocess.check_output([*prefix, directory / ("lookup_" + mode)],
                                             cwd=work, env={"RUNFILES_DIR": work}, timeout=15)
            assert actual == (work + "/_main/tests/runtime/config.txt\n").encode()


def check_emulator(cpu, prefix):
    target = cpu + "-linux"
    cross = artifacts / ("finalize-stub-" + target)
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        for kind in ["runfiles-stub-", "runfiles-stub-large-"]:
            for destination in [target, "x86_64-linux", "aarch64-macos", "x86_64-windows.exe"]:
                template = artifacts / (kind + destination)
                config = directory / "data"
                padding = 20000 if "large" in kind else 5
                config.write_bytes(b"\x03rrepo/echo\0rrepo/other\0a" + b"x" * padding + b"\0\0\0")
                args = ["--template", template, "--config", config]
                expected = subprocess.check_output([native, *args])
                image = subprocess.check_output([*prefix, cross, *args])
                assert image == expected, (cpu, destination)
                if destination == target:
                    output = directory / "launcher"
                    output.write_bytes(image)
                    output.chmod(0o755)
                    manifest = directory / "test.manifest"
                    manifest.write_text("repo/echo /bin/echo\nrepo/other /test document\n")
                    env = {"RUNFILES_MANIFEST_FILE": str(manifest)}
                    result = subprocess.check_output([*prefix, output, "end"], env=env)
                    assert result == b"/test document " + b"x" * padding + b" end\n"
    print(target, "passed")


check_launchers("x86_64", [])
for arch in ["armv7", "aarch64", "s390x"]:
    emulator = "qemu-" + ("arm" if arch == "armv7" else arch)
    tool = shutil.which(emulator) or shutil.which(emulator + "-static")
    if not tool:
        raise RuntimeError("missing " + emulator)
    check_launchers(arch, [tool])
    check_emulator(arch, [tool])
