"""Run the actual Linux release pack on an x86-64 runner with qemu-user."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from measure import check_linux
from verify import verify

artifacts = Path("launcher/private/prebuilt/bin").resolve()
verify(artifacts)
native = artifacts / "finalize-stub-x86_64-linux"


def check_launchers(cpu, prefix):
    modes = ["source"] if cpu == "riscv64" else ["source", "prebuilt"]
    targets = ["//tests/runtime:" + case + "_" + mode
               for mode in modes for case in ("minimal", "direct", "many", "lookup", "replace", "extend")]
    # Only Windows has a template for this one.
    targets.append("//tests/runtime:own_source")
    subprocess.run([os.environ.get("BAZEL", "bazel"), "build", "--config=release",
                    "--platforms=@llvm//platforms:linux_" + cpu, *targets], check=True)
    directory = Path("bazel-bin/tests/runtime").resolve()
    # Exercise each startup path with an empty and a long caller argument list.
    for kind, embedded in [("minimal", []), ("direct", ["literal"]), ("many", ["a"] * 20)]:
        for mode in modes:
            exe = directory / (kind + "_" + mode)
            check_linux(exe)
            for args in [[], ["", "two words", "é", "x"] * 1250]:
                actual = subprocess.check_output([*prefix, exe, *args], env={}, timeout=15)
                assert actual == (" ".join(embedded + args) + "\n").encode(), (cpu, kind, mode)
    with tempfile.TemporaryDirectory() as work:
        # Some coreutils builds reject /bin/echo under a different name.
        tool = Path(work) / "tool"
        tool.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        tool.chmod(0o755)
        for mode in modes:
            exe = directory / ("lookup_" + mode)
            check_linux(exe)
            manifest = Path(work) / "manifest"
            manifest.write_text("_main/tests/runtime/config.txt /resolved\n")
            for env, expected in [({"RUNFILES_DIR": work}, work + "/_main/tests/runtime/config.txt"),
                                  ({"RUNFILES_MANIFEST_FILE": str(manifest)}, "/resolved")]:
                actual = subprocess.check_output([*prefix, exe], cwd=work, env=env, timeout=15)
                assert actual == (expected + "\n").encode(), (cpu, mode, actual)
        # In a runfiles tree, the launcher finds the tree from its own path.
        # qemu-user passes that path to the guest as it was started.
        tree = Path(work) / "own.runfiles"
        own = tree / "_main/own"
        own.parent.mkdir(parents=True)
        shutil.copy(directory / "own_source", own)
        check_linux(own)
        for env in [{}, {"RUNFILES_DIR": work}, {"RUNFILES_MANIFEST_FILE": str(manifest)}]:
            actual = subprocess.check_output([*prefix, own], cwd=work, env=env, timeout=15)
            assert actual == f"{tree}/_main/tests/runtime/config.txt\n".encode(), (cpu, actual)
        tool.write_text('#!/bin/sh\nprintf "%s\\n" "$PATH" "$HL_LIB"\n')
        for mode in modes:
            for case, expected in [("replace", b"bin\nlib\n"), ("extend", b"bin:/bin\n/usr/lib:lib\n")]:
                exe = directory / (case + "_" + mode)
                check_linux(exe)
                actual = subprocess.check_output([*prefix, exe], cwd=work, timeout=15,
                                                 env={"PATH": "/bin", "HL_LIB": "/usr/lib"})
                assert actual == expected, (cpu, mode, case, actual)
    print(cpu, "launcher tests passed")


def check_emulator(cpu, prefix):
    target = cpu + "-linux"
    cross = artifacts / ("finalize-stub-" + target)
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        for kind in ["runfiles-stub-", "runfiles-stub-large-", "runfiles-stub-own-"]:
            destinations = [target, "x86_64-linux", "aarch64-macos", "x86_64-windows.exe"]
            if kind == "runfiles-stub-own-":
                destinations = ["x86_64-windows.exe"]
            for destination in destinations:
                template = artifacts / (kind + destination)
                config = directory / "data"
                padding = 5 if kind == "runfiles-stub-" else 20000
                config.write_bytes(b"\x03rrepo/echo\0rrepo/other\0a" + b"x" * padding + b"\0\0\0")
                args = ["--template", template, "--config", config]
                expected = subprocess.check_output([native, *args])
                image = subprocess.check_output([*prefix, cross, *args])
                assert image == expected, (cpu, destination)
                if destination == target:
                    output = directory / "launcher"
                    output.write_bytes(b"x" * (len(image) + 1))
                    output.chmod(0o600)
                    subprocess.run([*prefix, cross, "-o", output, *args], check=True)
                    assert output.read_bytes() == image and os.access(output, os.X_OK)
                    # Leave the release template untouched even if the guard fails.
                    alias = directory / "alias"
                    alias.write_bytes(template.read_bytes())
                    rejected = subprocess.run([*prefix, cross, "-t", alias, "-o", alias,
                                               "--", "example"], capture_output=True)
                    assert rejected.returncode and b"overwrite" in rejected.stderr
                    assert alias.read_bytes() == template.read_bytes()
                    manifest = directory / "test.manifest"
                    manifest.write_text("repo/echo /bin/echo\nrepo/other /test document\n")
                    env = {"RUNFILES_MANIFEST_FILE": str(manifest)}
                    result = subprocess.check_output([*prefix, output, "end"], env=env)
                    assert result == b"/test document " + b"x" * padding + b" end\n"
    print(target, "passed")


check_launchers("x86_64", [])
for arch in ["armv7", "aarch64", "s390x", "riscv64"]:
    emulator = "qemu-" + ("arm" if arch == "armv7" else arch)
    tool = shutil.which(emulator) or shutil.which(emulator + "-static")
    if not tool:
        raise RuntimeError("missing " + emulator)
    check_launchers(arch, [tool])
    if arch != "riscv64":
        check_emulator(arch, [tool])
