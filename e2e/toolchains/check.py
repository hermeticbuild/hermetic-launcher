"""Run from this independent module without the launcher's dev toolchain."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("--no-compiler", action="store_true")
parser.add_argument("--compiler", default="")
parser.add_argument("--module")
opt = parser.parse_args()
flags = ["--override_module=hermetic_launcher=" + opt.module] if opt.module else []


def bazel(command, *args, success=True):
    r = subprocess.run([os.environ.get("BAZEL", "bazel"), command, *flags, *args],
                       capture_output=True, text=True)
    if (r.returncode == 0) != success:
        raise RuntimeError(r.stdout + r.stderr)
    return r.stdout if success else r.stdout + r.stderr


def graph(target):
    return bazel("aquery", "//:" + target, "--output=text")


def exe(name):
    return (out / (name + (".exe" if os.name == "nt" else ""))).absolute()


def launch(path, *args, cwd=None, env=None):
    return subprocess.check_output([path, *args], text=True, cwd=cwd, env=env, timeout=20).strip()


def check_env(program):
    clean = {k: v for k, v in os.environ.items() if not k.startswith("HL_TEST_")}
    for old in (None, "", "with spaces=☃", "z" * 2000):
        env = clean.copy()
        if old is not None:
            env.update({"HL_TEST_" + k: old for k in
                        ("FRONT", "BACK", "EMPTY_FRONT", "EMPTY_BACK", "EMPTY_FILE_FRONT",
                         "EMPTY_FILE_BACK", "LONG", "REPLACE")})
        prefix = old + os.pathsep if old else ""
        suffix = os.pathsep + old if old else ""
        actual = json.loads(launch(program, env=env))
        assert actual == {
            "HL_TEST_FRONT": "x::x;$HOME=é" + suffix,
            "HL_TEST_BACK": prefix + "a;;a:%PATH%",
            "HL_TEST_EMPTY_FRONT": old or "",
            "HL_TEST_EMPTY_BACK": old or "",
            "HL_TEST_EMPTY_FILE_FRONT": old or "",
            "HL_TEST_EMPTY_FILE_BACK": old or "",
            "HL_TEST_LONG": prefix + "abc" * 1000,
            "HL_TEST_REPLACE": "<literal>",
        }, actual


def check_exec_fallback():
    # Automatic groups can select a different platform for the template
    # toolchain than for the action that actually runs the launcher.
    targets = ["//:exec_tool_auto", "//:exec_tool_prebuilt"]
    groups = "--incompatible_auto_exec_groups"
    arm = "--extra_execution_platforms=//:arm64_templates"
    actions = json.loads(bazel("aquery", groups, arm, "--output=jsonproto", " + ".join(targets)))["actions"]
    workers = {a["targetId"]: a["executionPlatform"] for a in actions if a["mnemonic"] == "UseLauncher"}
    stubs = {a["targetId"]: a["arguments"] for a in actions if a["mnemonic"] == "LauncherFinalize"}
    assert len(workers) == 2 and workers.keys() == stubs.keys(), actions
    for target, worker in workers.items():
        # Bazel 8 can select ARM64 for both groups. Bazel 9 uses the host
        # for the default group and ARM64 for the template toolchain.
        cpu = "aarch64" if worker.endswith("//:arm64_templates") else "x86_64"
        args = stubs[target]
        assert args[args.index("--template") + 1].endswith(f"/runfiles-stub-{cpu}-linux"), (worker, args)
    if all(worker.endswith("//host:host") for worker in workers.values()):
        bazel("build", groups, arm, *targets)

    # The host has a prebuilt, but the default execution platform does not.
    for target in targets:
        result = bazel("aquery", groups, "--extra_execution_platforms=//:linux_riscv64", target, success=False)
        assert "no compatible launcher template" in result, result


def check_fallback():
    bazel("build", "//:echo_auto", "//:echo_prebuilt", "//:rich_auto", "//:env_auto", "//:legacy", "//:adopted",
          "//:external_entrypoint", "//:plain_auto", "//:plain_prebuilt")
    assert (out / "plain_auto.exe").read_bytes() == (out / "plain_prebuilt.exe").read_bytes()
    assert "LauncherFinalize" in graph("echo_auto")
    assert "LauncherFinalize" in graph("adopted")
    assert "requires a compatible C++ toolchain" in bazel("build", "//:echo_source", success=False)
    assert exe("echo_auto").read_bytes() == exe("echo_prebuilt").read_bytes()
    check_env(exe("env_auto"))
    if os.name != "nt":
        assert launch(exe("echo_auto"), "ok") == "hello héllo ok"
    if sys.platform == "linux" and os.uname().machine == "x86_64":
        bazel("build", "--extra_toolchains=//:large_only_toolchain", "//:legacy_env")
        assert launch(exe("legacy_env"), env={"HL_LIB": "base"}) == "base:lib"
        bazel("build", "//:win_template_auto", "//:win_template_prebuilt")
        image = (out / "win_template_auto.exe").read_bytes()
        assert image.startswith(b"MZ") and b"Path\0<abin\0" in image
        assert image == (out / "win_template_prebuilt.exe").read_bytes()
        error = bazel("build", "//:win_template_prebuilt_both", success=False)
        assert "both prepend_env and append_env" in error, error
        check_exec_fallback()


out = Path("bazel-bin")
if opt.no_compiler or opt.compiler == "zig_config":
    with tempfile.TemporaryDirectory() as empty_path:
        original_flags = flags
        if sys.platform == "linux":
            flags = flags + ["--repo_env=PATH=" + empty_path, "--repo_env=CC="]
            if opt.no_compiler:
                # These declarations skip C++ resolution even with broken local detection.
                bazel("build", "//:echo_prebuilt", "//:legacy", "--repo_env=BAZEL_DO_NOT_DETECT_CPP_TOOLCHAIN=0",
                      "--repo_env=CC=nonexistent-compiler")
        # Consumers disable rules_cc autodetection on compiler-free hosts.
        flags = flags + ["--repo_env=BAZEL_DO_NOT_DETECT_CPP_TOOLCHAIN=1", "--repo_env=BAZEL_NO_APPLE_CPP_TOOLCHAIN=1"]
        if opt.no_compiler:
            check_fallback()
        else:
            assert "LauncherCompile" in graph("echo_auto")
        flags = original_flags
if opt.no_compiler:
    print("Compiler-free fallback and forced-mode diagnostic passed")
    raise SystemExit(0)

if sys.platform == "linux" and os.uname().machine == "x86_64":
    bazel("build", "//:win_template_source_both", "//:renamed_template")
    assert (out / "win_template_source_both.exe").read_bytes().startswith(b"\x7fELF")
    if opt.compiler in ("gcc", "clang"):
        # No execution platform matches the client. Public and custom
        # launchers must both use the worker's finalizer and ARM64 stub.
        actions = json.loads(bazel("aquery", "--host_platform=//:linux_arm64", "--platforms=//:linux_arm64",
                                   "--output=jsonproto", "//:echo_prebuilt + //:plain_prebuilt + //:echo_auto + //:adopted"))
        finalizers = [a for a in actions["actions"] if a["mnemonic"] == "LauncherFinalize"]
        assert len(finalizers) == 4, finalizers
        for action in finalizers:
            assert action["executionPlatform"].endswith("//:linux_arm64"), action
            args = action["arguments"]
            assert args[0].endswith("/finalize-stub-aarch64-linux"), args
            assert args[args.index("--template") + 1].endswith("/runfiles-stub-aarch64-linux"), args

        # The local runner sets RUNFILES_DIR even with an empty runfiles tree.
        bazel("test", "--enable_runfiles=no", "--strategy=TestRunner=local", "--test_output=errors",
              "//:manifest_auto", "//:manifest_source", "//:manifest_prebuilt")
        # The launcher has no sanitizer runtime or module map.
        features = ["asan", "tsan", "ubsan", "lsan"]
        if opt.compiler == "clang":
            features += ["layering_check", "use_module_maps"]
        for feature in features:
            bazel("build", "--features=" + feature, "//:echo_auto", "//:echo_source", "//:adopted")
            assert launch(exe("echo_auto"), "ok") == "hello héllo ok"

        # Application code must still receive the requested instrumentation.
        graph_json = bazel("aquery", "--features=asan", "--output=jsonproto",
                           'mnemonic(".*Compile", deps(//:instrumented_wrapper))')
        compile_args = {a["mnemonic"]: a["arguments"] for a in json.loads(graph_json)["actions"]}
        assert "-fsanitize=address" in compile_args["CppCompile"], compile_args
        assert not any(arg.startswith("-fsanitize=") for arg in compile_args["LauncherCompile"]), compile_args

        diagnostic = bazel("build", "//:auto_output.so", "--repo_env=BAZEL_LINKOPTS=extra.a",
                           success=False)
        assert "unexpected runtime input in freestanding launcher link: extra.a" in diagnostic, diagnostic
    arm_worker = "--extra_execution_platforms=//:linux_arm64"

    def check_worker(target, *options):
        actions = json.loads(bazel("aquery", target, "--output=jsonproto", arm_worker, *options))["actions"]
        platforms = {a["mnemonic"]: a["executionPlatform"] for a in actions}
        assert {"LauncherCompile", "LauncherLink"} <= platforms.keys(), platforms
        for action, platform in platforms.items():
            if action in ("LauncherCompile", "LauncherLink", "LauncherStrip"):
                assert platform.endswith("//host:host"), platforms

    # The parent can run on ARM64. The named group requires the host.
    check_worker("//:native_exec", "--platforms=//:linux_arm64")
    if opt.compiler == "zig_config":
        # An x86-64 compiler builds tools for an ARM64 execution group.
        targets = [f"//:arm_{group}_{mode}" for group in ("named", "default") for mode in ("auto", "source")]
        for target in targets:
            check_worker(target)
        bazel("build", arm_worker, *targets)
        for target in targets:
            header = (out / (target[3:] + ".exe")).read_bytes()[:20]
            assert header.startswith(b"\x7fELF") and header[18:20] == b"\xb7\x00", (target, header)

bazel("build", "//...")
for case, enabled in (("echo", 0), ("spaces", 0), ("env", 1), ("rich", 1)):
    source = (out / (case + "_source" + (".exe" if os.name == "nt" else "") + ".launcher.cc")).read_text()
    assert f"#define HL_ENV_EXTEND {enabled}" in source, case
    if case == "env":
        assert "#define HL_RUNFILES 0" in source
if sys.platform == "linux":
    for mode in ("source", "auto"):
        for suffix in ("a", "o", "so"):
            assert launch(exe(f"{mode}_output.{suffix}"), "ok") == "ok"
if sys.platform == "darwin":
    for mode in ("source", "prebuilt"):
        for case in ("echo", "rich"):
            subprocess.run(["codesign", "--verify", "--strict", exe(case + "_" + mode)], check=True)
for name in ["rich_auto", "echo_source", "adopted", "plain_auto"]:
    actions = graph(name)
    assert "LauncherCompile" in actions and "LauncherLink" in actions, actions
    assert "LauncherFinalize" not in actions
    if os.name != "nt" and os.uname().sysname == "Linux":
        assert not any(x in actions for x in ("-lstdc++ ", "-lc ", "-lpthread ", "-lm "))
    if opt.compiler:
        assert opt.compiler in actions, actions
for name in ["echo_prebuilt", "legacy", "host", "fits", "long", "many", "many_paths"]:
    actions = graph(name)
    assert "LauncherFinalize" in actions and "LauncherCompile" not in actions, actions
    assert ("runfiles-stub-large-" in actions) == (name in ("long", "many", "many_paths"))

clean = {k: v for k, v in os.environ.items() if k not in
         ("RUNFILES_DIR", "RUNFILES_MANIFEST_FILE", "JAVA_RUNFILES", "RUNFILES_MANIFEST_ONLY", "CONFIG", "TEXT")}
with tempfile.TemporaryDirectory(prefix="launcher test ") as work:
    tree = Path(work).resolve()
    manifest = tree / "MANIFEST"
    path = tree / "_main" / "config.txt"
    path.parent.mkdir()
    path.write_text("example")
    logical = "_main/owner's data.txt"
    spaced = tree / logical
    spaced.write_text("runfile with spaces")
    manifest.write_text("_main/config.txt " + str(path) + "\n"
                        " _main/owner's\\sdata.txt " + spaced.as_posix() + "\n", encoding="utf-8")
    # A directory may be revisited after an alias replaces its child.
    aliases = tree / "alias.MANIFEST"
    aliases.write_text("_main other\nother/config.txt ../_main/real-config.txt\n"
                       f"other/real-config.txt {path.as_posix()}\n", encoding="utf-8")
    for mode in ["source", "prebuilt", "auto"]:
        check_env(exe("env_" + mode))
        _, config, _, _, _ = json.loads(launch(exe("rich_" + mode), env={
            **clean, "RUNFILES_MANIFEST_FILE": str(aliases)}))
        assert config == str(path), config
        # Use Bazel's actual manifest too, including its path escaping.
        generated = Path(str(exe("spaces_" + mode)) + ".runfiles_manifest")
        args, whole, pair = json.loads(launch(exe("spaces_" + mode), env={
            **clean, "RUNFILES_MANIFEST_FILE": str(generated)}))
        assert Path(whole).samefile(Path(logical).name), whole
        assert args == [logical, f"'literal'={whole},{whole}", "'unchanged'"], args
        assert pair == "file=" + whole, pair
        for key, value in [("RUNFILES_DIR", tree), ("RUNFILES_MANIFEST_FILE", manifest)]:
            env = {**clean, key: str(value)}
            args, whole, pair = json.loads(launch(exe("spaces_" + mode), env=env))
            assert args == [logical, f"'literal'={spaced},{spaced}", "'unchanged'"], args
            assert (whole, pair) == (str(spaced), "file=" + str(spaced)), (whole, pair)
            files = json.loads(launch(exe("plural_" + mode), "end", env=env))
            assert files == [str(path), str(spaced), str(spaced), "_main/config.txt", logical,
                             "tail=" + str(spaced), "end"], files
            extra = ["", 'a"b', "x y\\", "☃"] * 64
            inherited = {**env, "CONFIG": "old", "TEXT": "old", "PAIR": "old", "FLAG": "old"}
            args, config, text, raw, directory = json.loads(launch(exe("rich_" + mode), *extra, env=inherited))
            assert args == [f"--files={path},{path}", "é" * 129] + ["entry"] * 32 + [str(path)] + extra
            assert (config, text, raw) == (f"{path}{os.pathsep}old", f"old{os.pathsep}a={path}!", "$SHELL")
            assert directory == (str(tree) if key == "RUNFILES_DIR" else None)
            for group in ("mixed", "exec"):
                for style in ("builder", "functional"):
                    actual = json.loads(launch(out / f"{group}_{style}_{mode}.exe", env=inherited))
                    pair = f"--pair={path},{path}"
                    assert actual == [f"old{os.pathsep}{path}", f"{pair}{os.pathsep}old", [str(path), pair]], actual
        if os.name != "nt":
            assert launch(exe("echo_" + mode), "ok", env=clean) == "hello héllo ok"
    for mode in ("source", "prebuilt"):
        assert launch(exe("data_" + mode), env={**clean, "RUNFILES_DIR": str(tree)}) == str(tree)
        # The command resolves its argument from the adjacent runfiles tree or manifest.
        result = launch(exe("no_export_" + mode), env=clean)
        assert result.endswith("config.txt None None"), result
        if shutil.which("node"):
            assert launch(exe("node_" + mode), env=clean) == "--no-deprecation true"
    if os.name == "nt":
        first, last = "literal_adopted", "literal_legacy"
        for directory, name in (("embedded", first), ("inherited", last)):
            assert launch(exe(name), env=clean) == name
            (tree / directory).mkdir()
            shutil.copyfile(exe(name), tree / directory / "test-executable.exe")
        for location in (tree / "first", tree / "embedded"):
            shadow = location / "test-executable"
            shadow.mkdir(parents=True)
            for mode in ("source", "prebuilt"):
                assert launch(exe("search_" + mode), cwd=tree, env=clean) == "literal_adopted"
            shadow.rmdir()
    else:
        # Some coreutils builds reject /bin/echo under a different name.
        relative = tree / "relative"
        relative.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        relative.chmod(0o755)
        probe = tree / "tést"
        probe.write_text("""#!/bin/sh
printf '<%s>' "$INHERITED" "$@"
""")
        probe.chmod(0o755)
        for name, embedded in [("zero", []), ("one", [""]), ("many", ["one", "", "three words"])]:
            for tail in ([], ["", "end"]):
                actual = launch(exe("direct_" + name), *tail, cwd=tree, env={"INHERITED": "yes"})
                assert actual == "".join("<" + s + ">" for s in ["yes", *embedded, *tail]), actual
        first, last = "right", "wrong"
        for d, message in [("embedded", first), ("inherited", last)]:
            folder = tree / d
            folder.mkdir()
            tool = folder / "test-executable"
            tool.write_text("#!/bin/sh\necho " + message + "\n")
            tool.chmod(0o755)
        for name, filename in (("colon", "api:tool"), ("backslash", "api\\tool")):
            shutil.copy(tree / "embedded/test-executable", tree / "embedded" / filename)
            shutil.copy(tree / "inherited/test-executable", tree / filename)
            for mode in ("source", "prebuilt", "auto"):
                assert launch(exe(name + "_" + mode), cwd=tree, env=clean) == "right"
        if sys.platform == "linux" and os.uname().machine == "x86_64":
            assert launch(exe("renamed_template.exe"), cwd=tree, env=clean) == "right"
        for mode in ("source", "prebuilt"):
            assert launch(exe("cwd_" + mode), cwd=tree, env=clean) == "relative"
            assert launch(exe("search_" + mode), cwd=tree, env={**clean, "PATH": str(tree / "inherited")}) == "right"
    inherited = {**clean, "PATH": str(tree / "inherited")}
    for mode in ("source", "prebuilt", "auto"):
        assert launch(exe("prepend_" + mode), cwd=tree, env=inherited) == first
        assert launch(exe("append_" + mode), cwd=tree, env=inherited) == last
        for path in (None, ""):
            env = {k: v for k, v in clean.items() if k != "PATH"}
            if path is not None:
                env["PATH"] = path
            assert launch(exe("append_" + mode), cwd=tree, env=env) == first
    if opt.compiler in ("gcc", "clang"):
        # Exercise the hosted backend with real execve on a native runner.
        # Both Bazel Linux variants above must remain freestanding.
        portable = tree / "hosted"
        subprocess.run([opt.compiler, "-std=c++14", "-Os", "-DHL_POSIX=1",
                        "-I../../launcher/private/runtime", out / "env_source.launcher.cc",
                        "-o", portable], check=True)
        check_env(portable)
        subprocess.run([opt.compiler, "-std=c++14", "-Os", "-DHL_POSIX=1",
                        "-I../../launcher/private/runtime", out / "spaces_source.launcher.cc",
                        "-o", portable], check=True)
        link = tree / "alias"
        link.symlink_to(portable)
        Path(str(link) + ".runfiles_manifest").write_bytes(manifest.read_bytes())
        for program in (link, link.name):
            args, whole, pair = json.loads(launch(program, "tail", env={
                **clean, "PATH": str(tree) + os.pathsep + clean["PATH"]}))
            assert args[-1] == "tail" and whole == str(spaced) and pair == "file=" + whole
if os.name != "nt":
    # Bazel creates an adjacent but unpopulated tree in this configuration.
    modes = ("source", "prebuilt", "auto")
    bazel("build", "--enable_runfiles=no", *["//:rich_" + mode for mode in modes])
    for mode in modes:
        _, config, _, _, directory = json.loads(launch(exe("rich_" + mode), env=clean))
        assert directory is None and Path(config).samefile("config.txt"), (directory, config)
print("All launcher modes, legacy rule declarations and helper interfaces passed")
