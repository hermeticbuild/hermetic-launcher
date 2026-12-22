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


def check_fallback():
    bazel("build", "//:echo_auto", "//:echo_prebuilt", "//:rich_auto", "//:env_auto", "//:legacy", "//:adopted",
          "//:external_entrypoint")
    assert "LauncherFinalize" in graph("echo_auto")
    assert "LauncherFinalize" in graph("adopted")
    assert "requires a compatible C++ toolchain" in bazel("build", "//:echo_source", success=False)
    assert exe("echo_auto").read_bytes() == exe("echo_prebuilt").read_bytes()
    check_env(exe("env_auto"))
    if os.name != "nt":
        assert launch(exe("echo_auto"), "ok") == "hello héllo ok"
        error = bazel("build", "//:own_auto", success=False)
        assert "lacks a template for runfiles_discovery" in error, error
        bazel("build", "--platforms=//:windows_x86_64", "//:own_auto", "//:own_prebuilt")
        image = (out / "own_auto.exe").read_bytes()
        assert image.startswith(b"MZ")
        assert image == (out / "own_prebuilt.exe").read_bytes()
    if sys.platform == "linux" and os.uname().machine == "x86_64":
        bazel("build", "--extra_toolchains=//:large_only_toolchain", "//:legacy_env")
        assert launch(exe("legacy_env"), env={"HL_LIB": "base"}) == "base:lib"
        bazel("build", "//:win_template_auto", "//:win_template_prebuilt")
        image = (out / "win_template_auto.exe").read_bytes()
        assert image.startswith(b"MZ") and b"Path\0<abin\0" in image
        assert image == (out / "win_template_prebuilt.exe").read_bytes()
        error = bazel("build", "//:win_template_prebuilt_both", success=False)
        assert "both prepend_env and append_env" in error, error
        bazel("build", "//:win_own_template_own")
        assert (out / "win_own_template_own.exe").read_bytes().startswith(b"MZ")
        error = bazel("build", "//:win_own_template_spec", success=False)
        assert 'needs runfiles_discovery = "own"' in error, error
        error = bazel("build", "//:win_large_template_own", success=False)
        assert "needs a bundled runfiles-stub-own template" in error, error


out = Path("bazel-bin")
if opt.no_compiler or opt.compiler == "zig_config":
    with tempfile.TemporaryDirectory() as empty_path:
        original_flags = flags
        if sys.platform == "linux":
            flags = flags + ["--repo_env=PATH=" + empty_path, "--repo_env=CC="]
            if opt.no_compiler:
                # The legacy rule skips C++ resolution even with broken local detection.
                bazel("build", "//:legacy", "--repo_env=BAZEL_DO_NOT_DETECT_CPP_TOOLCHAIN=0",
                      "--repo_env=CC=nonexistent-compiler")
        # Consumers disable rules_cc autodetection on compiler-free hosts.
        flags = flags + ["--repo_env=BAZEL_DO_NOT_DETECT_CPP_TOOLCHAIN=1", "--repo_env=BAZEL_NO_APPLE_CPP_TOOLCHAIN=1"]
        if opt.no_compiler:
            check_fallback()
        else:
            assert "CppCompile" in graph("echo_auto")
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
                                   "--output=jsonproto", "//:echo_prebuilt + //:echo_auto + //:adopted"))
        finalizers = [a for a in actions["actions"] if a["mnemonic"] == "LauncherFinalize"]
        assert len(finalizers) == 3, finalizers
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
                           'mnemonic("CppCompile", deps(//:instrumented_wrapper))')
        graph_data = json.loads(graph_json)
        labels = {t["id"]: t["label"] for t in graph_data["targets"]}
        compile_args = {labels[a["targetId"]]: a["arguments"] for a in graph_data["actions"]}
        assert "-fsanitize=address" in compile_args["//:instrumented_child"], compile_args
        assert not any(arg.startswith("-fsanitize=") for arg in compile_args["//:instrumented_wrapper"]), compile_args

        diagnostic = bazel("build", "//:auto_output.so", "--repo_env=BAZEL_LINKOPTS=extra.a",
                           success=False)
        assert "unexpected runtime input in freestanding launcher link: extra.a" in diagnostic, diagnostic

bazel("build", "//...")
for case, enabled in (("echo", 0), ("spaces", 0), ("env", 1), ("rich", 1)):
    source = (out / (case + "_source" + (".exe" if os.name == "nt" else "") + ".launcher.cc")).read_text()
    assert f"#define HL_ENV_EXTEND {enabled}" in source, case
    assert "#define HL_OWN_RUNFILES 0" in source, case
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
for name in ["rich_auto", "echo_source", "adopted"]:
    actions = graph(name)
    assert "CppCompile" in actions and "LauncherLink" in actions, actions
    assert "LauncherFinalize" not in actions
    if os.name != "nt" and os.uname().sysname == "Linux":
        assert not any(x in actions for x in ("-lstdc++ ", "-lc ", "-lpthread ", "-lm "))
    if opt.compiler:
        assert opt.compiler in actions, actions
# Only Windows has a template for runfiles_discovery = "own".
own_modes = ["source", "auto"] + (["prebuilt"] if os.name == "nt" else [])
prebuilts = ["echo_prebuilt", "legacy", "host", "fits", "long", "many", "many_paths"]
for name in prebuilts + (["own_prebuilt"] if os.name == "nt" else []):
    actions = graph(name)
    assert "LauncherFinalize" in actions and "CppCompile" not in actions, actions
    assert ("runfiles-stub-large-" in actions) == (name in ("long", "many", "many_paths"))
    assert ("runfiles-stub-own-" in actions) == (name == "own_prebuilt")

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
            for style in ("builder", "functional"):
                actual = json.loads(launch(out / f"mixed_{style}_{mode}.exe", env=inherited))
                pair = f"--pair={path},{path}"
                assert actual == [f"old{os.pathsep}{path}", f"{pair}{os.pathsep}old", [str(path), pair]], actual
        if os.name != "nt":
            assert launch(exe("echo_" + mode), "ok", env=clean) == "hello héllo ok"
    for mode in own_modes:
        # A copy inside a tree finds that tree, whatever the caller passes.
        own_tree = tree / ("own_" + mode + ".runfiles")
        own = own_tree / "_main/bin" / exe("own_" + mode).name
        own.parent.mkdir(parents=True)
        shutil.copy(exe("own_" + mode), own)
        for env in ({}, {"RUNFILES_DIR": str(tree)}, {"RUNFILES_MANIFEST_FILE": str(manifest)}):
            actual = json.loads(launch(own, env={**clean, **env}))
            assert actual == [str(own_tree / "_main/config.txt"), str(own_tree), None], actual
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
