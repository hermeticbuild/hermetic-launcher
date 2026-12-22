# Hermetic Launcher

Build a tiny native Bazel launcher that resolves runfiles, sets up the child’s
environment and forwards arguments. Linux launchers are fully static and use
neither glibc nor musl. The runtime and finalizer are C++14.

## Use in Bazel

Add the module (toolchains for the prebuilt templates and finalizers register
automatically):

```python
# MODULE.bazel
bazel_dep(name = "hermetic_launcher", version = "<latest>")  # see the Bazel Central Registry
```

Wrap an executable with `launcher_binary`:

```python
load("@hermetic_launcher//launcher:launcher_binary.bzl", "launcher_binary")

launcher_binary(
    name = "hash_file",
    entrypoint = "@openssl",
    embedded_args = [
        "dgst",
        "-sha256",
        "$(rlocationpath :input.txt)",  # auto-resolved through runfiles
    ],
    data = [":input.txt"],
)
```

At runtime this resolves `openssl` and `input.txt` through runfiles and runs
`openssl dgst -sha256 /abs/path/to/input.txt`. Extra arguments are appended:

```bash
bazel run //:hash_file -- --extra-flag
# openssl dgst -sha256 /abs/path/to/input.txt --extra-flag
```

`RUNFILES_DIR`, `RUNFILES_MANIFEST_FILE`, and `JAVA_RUNFILES` are exported to the child
process so it can use Bazel's runfiles libraries.

### Choose how each launcher is built

Set `build_mode` on `launcher_binary`, `launcher.compile_stub` or a builder’s
`.compile` call. There is no global flag.

| Mode | Behavior |
| --- | --- |
| `auto` (default) | Compile directly when Bazel resolves a compatible C++ toolchain. Otherwise silently use a prebuilt. |
| `source` | Require a compatible C++ toolchain for the launcher platform. |
| `prebuilt` | Patch a matching template with the execution platform’s finalizer. No compiler is needed. |

Once Bazel selects a compiler, errors from configuration, compilation or linking
stop the build. A broken toolchain repository can also fail before rule analysis.

`launcher_binary` and custom rules using `launcher.rule_requirements()` declare
an optional C++ toolchain. Bazel checks for it during analysis in all modes.
In `prebuilt` mode the launcher never invokes the compiler.

Bazel chooses the minimal template when the executable and embedded arguments
fit in **10 entries of at most 256 bytes each**, after location expansion.
`PATH` lookup, embedded environment variables, templates and larger arguments
automatically select the larger variant. Forwarded runtime arguments never
affect this decision. Prebuilt launchers with `runfiles_discovery = "own"`
always use a third template, which exists only for Windows. The templates grow
to fit the encoded data. The minimal template reserves no space for unused
arguments.
Source builds embed only the supplied bytes and compile only the required
features. They have no placeholders and no finalizer action. Both paths respect
the operating system, compiler and file format limits without further argument
caps.

### Linux hosts without GCC

On Linux hosts without a local compiler, disable the
[`rules_cc` default toolchain](https://github.com/bazelbuild/rules_cc#default-autoconfigured-toolchain)
for these rules, including in `prebuilt` mode. Legacy custom rules that
declare only the launcher toolchains need no such setting.

```bash
bazel build --repo_env=BAZEL_DO_NOT_DETECT_CPP_TOOLCHAIN=1 //:my_launcher
```

For repeated use, add a named configuration to `.bazelrc` and pass
`--config=no_local_cc` to `bazel build`.

```bazelrc
build:no_local_cc --repo_env=BAZEL_DO_NOT_DETECT_CPP_TOOLCHAIN=1
```

Without this setting, `rules_cc` can register a toolchain and then fail to
configure it with `Cannot find gcc or CC` before the launcher rule runs.
The setting disables detection for the entire invocation. Explicitly
registered C++ toolchains remain available. If none is compatible, `auto`
uses a prebuilt and `source` fails. The order of dependencies in
`MODULE.bazel` does not need to change.

### Direct commands, templates and environment values

Use exactly one of `entrypoint` (an executable label) and `command` (a string).
An absolute path or a path such as `./bin/node` runs directly. Relative paths
start in the caller’s working directory. A bare name searches the effective
`PATH` after environment updates. On POSIX, only a slash distinguishes a
path from a bare name. Direct commands depend on the runtime
machine providing the requested executable. On Windows, legacy raw executable
names in `compile_stub` and positional finalizer calls keep the Windows command
search, including the implicit `.exe` suffix.

```python
launcher_binary(
    name = "run_node",
    command = "node",
    build_mode = "auto",
    embedded_args = [
        "$(rlocationpath :app.js)",
        "--config=$(rlocationpath :a),$(rlocationpath :b)",
    ],
    transformed_args = [1],
    templated_args = [2],
    embedded_env = {
        "LOG_LEVEL": "debug",
        "CONFIG": "$(rlocationpath :a)",
        "NODE_OPTIONS": "--require=$(rlocationpath :bootstrap.js)",
    },
    transformed_env = ["CONFIG"],
    templated_env = ["NODE_OPTIONS"],
    data = [":app.js", ":a", ":b", ":bootstrap.js"],
)
```

| Mode | Arguments | Environment values |
| --- | --- | --- |
| Raw | Pass the value after ordinary Bazel location expansion. Skip runtime conversion. | Literal strings, including dollar signs. |
| Whole runfile | List indices in `transformed_args`. | List keys in `transformed_env`. |
| Template | List indices in `templated_args`. | List keys in `templated_env`. |

Argument 0 is the executable. The first entry of `embedded_args` is index 1.
An empty `transformed_args` keeps legacy inference for an executable label and
arguments containing `$(rlocationpath ...)` or `$(rlocationpaths ...)`.
An explicit list replaces inference. Preserve index 0 for label-based lookup.
`[-1]` disables whole-argument lookup. Explicit `templated_args` still work,
so one argument can keep a raw logical path while another resolves a template. Each
`$(rlocationpath ...)` in a template resolves separately and the result
stays one argument or value. No shell evaluates the pieces.

A standalone `$(rlocationpaths :files)` argument produces one argument per
file. Bazel preserves spaces and apostrophes in each path. Marking the
original index transforms every file in that list. Indices for the following
arguments still refer to their positions in `embedded_args`. Standalone
`$(locations ...)`, `$(execpaths ...)` and `$(rootpaths ...)` also expand into
separate arguments. For a single environment value or an argument containing
several paths, use a template with individual `$(rlocationpath ...)`
placeholders and your chosen separator.

`export_runfiles_env` defaults to `auto`. Existing label-based calls export
runfiles variables. Direct commands export them only when lookup or `data`
requires runfiles. `always` requests export. `never` leaves the inherited
variables alone while still resolving marked paths. Lookup uses the original
environment, then the launcher applies export policy and embedded overrides.
Embedded data is visible in the executable and build outputs. Keep secrets out.

`runfiles_discovery` defaults to `spec`. Use `own` for a launcher that other
programs may start from their own runfiles, such as the interpreter of a
virtual environment. The inherited variables then usually describe the caller,
so the launcher finds its runfiles from its own path. `own` requires runfiles
lookup or export. For Windows targets a third template provides it as a
prebuilt. Other targets need a C++ toolchain.
See [Runfiles discovery](#runfiles-discovery) for the order.

### Extend inherited environment variables

By default, each key in `embedded_env` replaces the inherited value.
Use `prepend_env` to put the embedded value first or `append_env` to put
it last. Both lists default to empty. Each listed key must occur in
`embedded_env` and may appear in only one list.

```python
launcher_binary(
    name = "example",
    command = "node",
    embedded_env = {
        "PATH": "$(rlocationpath :node_bin)",
        "PYTHONPATH": "extra",
        "DEBUG": "1",
    },
    transformed_env = ["PATH"],
    prepend_env = ["PATH"],
    append_env = ["PYTHONPATH"],
    data = [":node_bin"],
)
```

Here `:node_bin` supplies a directory containing `node`. The launcher
searches that directory before the inherited `PATH`. It adds `extra` after
the inherited `PYTHONPATH` and sets `DEBUG` to `1`.

The launcher resolves whole runfiles and templates before joining values.
Raw values stay literal. The separator is `:` on Unix and `;` on Windows,
even for a cross-compiled launcher. If either side is missing or empty,
the launcher uses the other side alone. If both are empty, it sets an
empty value. An empty whole-runfile extension stays empty even when a
runfiles directory exists. The launcher preserves existing separators, repeated components and
whitespace. It does no shell or variable expansion. Windows compares
variable names without regard to ASCII case. Unix names are case-sensitive.

The inherited half always comes from the original process environment,
including when an embedded key also names a runfiles export. Embedded
values take precedence over automatic exports. Bare commands use the
resulting `PATH`.

### Low-level rule API

For custom rules that need to build launchers programmatically, use `launcher.entrypoint`
to build up the launcher's arguments, then `.compile()` to emit the binary.

```python
load("@hermetic_launcher//launcher:lib.bzl", "launcher")

def _impl(ctx):
    exe = ctx.actions.declare_file(ctx.label.name)
    (launcher.entrypoint(ctx.executable.tool)
        .runfiles(ctx.file.config)
        .embedded_args("--verbose")
        .compile(ctx, output_file = exe,
                 embedded_env = {"PYTHONPATH": "extra"},
                 append_env = ["PYTHONPATH"]))
    ...
```

| Method | Purpose |
|--------|---------|
| `entrypoint(executable_file)` | Start a builder seeded with the entrypoint at index 0. |
| `.runfiles(*files)` | Append `File`s, each marked for runfiles resolution. |
| `.embedded_args(*args)` | Append literal string arguments. |
| `.raw_transformed_args(*args)` | Append string arguments marked for runfiles resolution (for paths not backed by a `File`). |
| `.compile(ctx, output_file, build_mode, template_file)` | Build the launcher for the target platform. |

The builder is a thin wrapper over a set of functional helpers, which remain available
for cases that need direct control over the `(embedded_args, transformed_args)` lists:

```python
def _impl(ctx):
    exe = ctx.actions.declare_file(ctx.label.name)
    embedded, transformed = launcher.args_from_entrypoint(ctx.executable.tool)
    embedded, transformed = launcher.append_runfile(
        file = ctx.file.config, embedded_args = embedded, transformed_args = transformed)
    embedded, transformed = launcher.append_embedded_arg(
        arg = "--verbose", embedded_args = embedded, transformed_args = transformed)
    launcher.compile_stub(
        ctx = ctx, embedded_args = embedded, transformed_args = transformed,
        embedded_env = {"PYTHONPATH": "extra"}, append_env = ["PYTHONPATH"],
        output_file = exe)
    ...
```

| Function | Purpose |
|----------|---------|
| `args_from_entrypoint(executable_file)` | Seed `(embedded_args, transformed_args)` with the entrypoint at index 0. |
| `append_runfile(file, …)` | Append a `File`, marked for runfiles resolution. |
| `append_embedded_arg(arg, …)` | Append a literal string argument. |
| `append_raw_transformed_arg(arg, …)` | Append a string argument marked for resolution. |
| `to_rlocation_path(file)` | Convert a `File` to its rlocation path string. |
| `compile_stub(ctx, embedded_args, transformed_args, output_file, build_mode, template_file)` | Build the launcher for the target platform. |

Both `.compile()` and `launcher.compile_stub()` accept `prepend_env` and
`append_env` as keyword arguments. They combine with `transformed_env`
and `templated_env` in the same way as on `launcher_binary`.

### Upgrade a custom rule

Existing declarations using `launcher.finalizer_toolchain_type` and
`launcher.template_toolchain_type`
keep using prebuilts. Existing consumer calls, mutable lists, output files
and explicitly supplied `template_file` values still work. A supplied file
must be from the same release and support the requested features. The
`runfiles-stub-own` templates work only with `runfiles_discovery = "own"`, which
accepts no other file. If you pass a `template_file` for a different OS, keep
its bundled filename so analysis can identify the platform. For renamed files,
rules using `launcher.rule_requirements()` use the selected launcher platform.
Legacy rules infer Windows from the `.exe` suffix.

To opt in, merge the requirements into the rule declaration. Existing calls
then default to `auto`. Choose `source` or `prebuilt` separately for any output.

```python
req = launcher.rule_requirements()
my_rule = rule(
    implementation = _impl,
    attrs = dict(req.attrs, tool = attr.label(executable = True, cfg = "target")),
    toolchains = req.toolchains,
    fragments = req.fragments,
)
```

Existing rules can keep passing `exec_groups = req.exec_groups`. The mapping
is empty. Both `.compile()` and `launcher.compile_stub()` build for the target
platform. You can omit `cfg` or pass `cfg = "target"` explicitly.

Bazel selects the execution
platform for the compiler, linker and optional strip tool through the C++
toolchain. Source builds ignore any supplied template.

Use `launcher.command("node")` in place of `launcher.entrypoint(file)` for
direct executables. In the functional API, pass `command = "node"` and omit
the executable from `embedded_args`. Indices still count the executable.

In the builder and `launcher.compile_stub`, **only string templates** marked
in `templated_args` or `templated_env` expand `$(rlocationpath ...)`. Pass
the referenced targets in `data`. In a whole transformed argument or
environment value, the same expression is treated as a literal runfile name.

- For a whole path, use `.runfiles(ctx.file.config)` or pass the `File`
  as an `embedded_env` value and mark its key in `transformed_env`.
  You can also put `launcher.to_rlocation_path(file)` in `embedded_args` or
  `embedded_env` and mark the index or key for whole-path resolution.
- For a path with a prefix, pass `launcher.template("--config=", ctx.file.config)`
  and mark its index in `templated_args`. This form resolves the `File`
  pieces and keeps the string pieces literal.

The custom rule still supplies the runfiles in its `DefaultInfo`.
See [working custom rules](e2e/toolchains/fixtures.bzl).

## Standalone use

Each release includes `runfiles-stub-<arch>-<os>`, the expandable
`runfiles-stub-large-<arch>-<os>` and `finalize-stub-<arch>-<os>`. For Windows
it also includes the expandable `runfiles-stub-own-<arch>-windows` for
`runfiles_discovery = "own"`.
Windows files have an `.exe` suffix. Use the finalizer for your build host
with a template for the destination. The finalizer verifies template hashes
before writing. Older templates and already finalized files are rejected.

```bash
# Bake `_main/echo` into a launcher and mark argument 0 for runfiles resolution.
finalize-stub --template runfiles-stub-x86_64-linux --transform 0 -o my_echo -- _main/echo

# A manifest maps runfiles paths to real paths (a runfiles directory works too).
echo '_main/echo /bin/echo' > manifest.txt

RUNFILES_MANIFEST_FILE=manifest.txt ./my_echo "hello" a b
# runs: /bin/echo hello a b
```

### `finalize-stub` options

```
finalize-stub --template <PATH> [OPTIONS] -- <arg0> [arg1 ...]

-t, --template <PATH>            Template binary to patch (required)
-o, --output <PATH>              Output path (default: stdout; chmod +x on Unix)
    --transform <N>              Mark embedded arg N for runfiles resolution.
                                 Repeatable or comma-separated. Default: none.
    --export-runfiles-env <B>    Export RUNFILES_DIR/RUNFILES_MANIFEST_FILE/JAVA_RUNFILES
                                 to the child (default: true)
-v, --verbose                    Verbose output
```

The minimal template holds 10 entries including the executable. Use the larger
template for longer invocations. The finalizer also accepts the internal
`--config FILE` stream emitted by Bazel for advanced configurations.

### Runfiles discovery

When resolution or export is needed, the launcher checks two sources in order.

1. `$RUNFILES_DIR` and `$RUNFILES_MANIFEST_FILE`
2. `<executable>.runfiles/` and `<executable>.runfiles_manifest`

Valid environment-provided sources take precedence over adjacent sources. When both
sources exist at the same precedence, the runfiles directory wins on platforms that
materialize the runfiles tree (Linux, macOS). When Bazel sets
`RUNFILES_MANIFEST_ONLY=1`, a usable `RUNFILES_MANIFEST_FILE` takes precedence
over `RUNFILES_DIR`. With `--enable_runfiles=no`, the adjacent manifest also
takes precedence over Bazel's empty tree. On Windows the tree is not materialized
by default and the directory is sparse, so the manifest wins there. Every argument
marked `--transform` resolves only through the selected source (manifest lookup or
directory join; tree-artifact prefixes supported), and only that source is exported to
the child. Absolute paths (leading `/`) pass through unchanged. The launcher appends runtime arguments and starts the target.

With `runfiles_discovery = "own"`, the launcher checks these sources in order.

1. The caller's runfiles, if their manifest lists the launcher's exact path and
   no `*.runfiles` directory contains the launcher. That manifest is
   `$RUNFILES_MANIFEST_FILE` or `$RUNFILES_DIR/MANIFEST`. It names the output
   path of a launcher in the caller's data, where `<executable>.runfiles` can be
   missing, or left over from an earlier build.
2. `<executable>.runfiles/` and `<executable>.runfiles_manifest`.
3. The innermost `*.runfiles` directory that contains the launcher.

In all three, a materialized tree wins over its manifest, also on Windows. If
there is none of them, the launcher fails. This keeps it from using the
runfiles of an unrelated caller by accident. It is not a security boundary,
because the launcher trusts any manifest that lists it.

`<executable>` is the path as started. Bazel links the files in a runfiles tree
to its outputs, so the launcher does not resolve a link to itself. Start it
through its path in the tree and not through a link elsewhere.

On Windows a launcher that no `*.runfiles` directory contains also resolves the
links in the path of its directory. If that leads into a `*.runfiles` directory,
step 3 uses that one. Otherwise the manifest in step 1 may list either path. So
a junction to a tree works, and so does `bazel-bin`.

The launcher uses the first source it finds, and does not try the next one if a
file is missing there. If the caller's manifest lists the launcher but not the
launcher's own runfiles, the launcher fails, even if `<executable>.runfiles` is
complete. So a rule that adds a launcher to its runfiles must also add the
launcher's runfiles.

Without a runfiles tree, only the caller's manifest tells where the runfiles of
a launcher in its data are. If the caller clears the environment, that launcher
fails. A launcher inside a directory that the manifest lists as a whole (a tree
artifact) needs a runfiles tree, because the manifest does not list the launcher
itself.

If the launcher selects a directory and exports the runfiles variables, it also
removes `RUNFILES_MANIFEST_ONLY` from the child's environment.

---

For compatibility, the launcher reports startup errors on stdout and exits
with a nonzero status. The finalizer reports errors on stderr so it can
write a binary to stdout.

## Platforms with source and prebuilt support

| OS | Architectures |
| --- | --- |
| Linux | x86_64, AArch64, s390x, ARMv7 hard-float |
| macOS | x86_64, arm64 |
| Windows | x86_64, arm64 |

For Linux ARMv7 use `@platforms//cpu:armv7`. Hosts detected as `armv7l`
may use `aarch32` and need the same hard-float ABI. AArch64 is separate.
The C++ compatibility baselines are GCC 8, Clang 7 and Visual Studio 2017
15.9. CI tests the current Bazel 8 and 9 releases and the Bazel 10 release
candidate with several C++ toolchains.

The generated launcher has no C++ module map, so its compile action skips
`layering_check` and `use_module_maps`. Freestanding launchers also skip
sanitizer features that need a runtime library. The wrapped program keeps
its own build features, including sanitizer instrumentation.

## Additional source targets

The public rule and custom rules that declare `launcher.rule_requirements()`
use the same platform selection. Use `auto` or `source` with a C++ toolchain
for the target. A failed compile or link is an error. The prebuilt set
covers only the platforms in the table.

* Linux and macOS use raw system calls. Linux also supports RISC-V 64
  (`@platforms//cpu:riscv64`) from source. Linux requires an implemented
  syscall ABI so the executable remains static and libc-free.
* Windows uses the native Win32 APIs on both supported 64-bit architectures.
* On other operating systems, the [POSIX backend](launcher/private/runtime/posix.h)
  uses the toolchain's normal startup files and libc. It needs a POSIX-like
  file API, `environ` and `execve`. It uses read-only file mappings when
  available and otherwise reads a manifest into one allocation. For adjacent
  runfiles it uses the supplied `argv[0]` and searches the inherited `PATH`
  for a bare name. Set `RUNFILES_DIR` or `RUNFILES_MANIFEST_FILE` if the host
  supplies a synthetic program name.

WASI Preview 1 has no process replacement API. A WASI host must provide the
`hermetic_launcher.execve` import and authorize each execution request.
On wasm32 the three `i32` parameters point to the executable path, argument
vector and environment vector in guest memory. Strings are NUL-terminated
and each vector ends with a null pointer. On failure return a positive WASI
errno as an `i32`. A successful handoff must end the launcher invocation.
The [test host](e2e/toolchains/wasi_test.cjs) shows how to read a request.
It captures the request without starting a child.

## Build, verify and update

Use Bazelisk with the repository’s pinned Bazel version. The root registers
`@llvm` only for development. Consumers provide their own optional C++
toolchain. The module includes the matching 26 binaries and their checksums,
so prebuilt mode needs no compiler or separate download.

```bash
bazel test //...
(cd e2e/toolchains && python3 check.py && python3 check.py --no-compiler)
bash tools/build-release-binaries.sh artifacts
python3 tools/release/verify.py artifacts
python3 tools/release/measure.py
```

The [runtime](launcher/private/runtime) shares one invocation encoding across
both build paths. The [finalizer](finalize-stub/main.cc) stores the argument
and environment counts in the template header. It grows the last read-only
ELF segment or PE section. On macOS it uses spare space at the end of
`__TEXT`, moves `__LINKEDIT` if necessary and regenerates the ad hoc
signature. On Windows the launcher starts the child
with a quoted prefix and preserves the original UTF-16 argument tail. On
Unix the child replaces the launcher process.

Linux source builds for direct paths with literal arguments and no
environment changes skip runfiles discovery and the general argument
decoder. With zero or one embedded argument they reuse the startup argument
vector. Longer prefixes allocate one array of pointers. All three cases
preserve the caller's environment and forward runtime arguments.

Only the expandable prebuilts and source builds that extend a variable
include the join logic. Only launchers with `runfiles_discovery = "own"`
include its search. The `replace` and `extend` size fixtures use the same command
and embedded values. Each extended value adds one byte to the payload.

When the selected C++ toolchain exposes `llvm-strip` as its strip tool,
Linux builds remove ELF section headers after linking. Program headers and
the non-executable stack declaration remain intact. Other toolchains use
linker stripping alone. No extra LLVM installation is required.

Run `bash tools/update-binaries.sh` after changing the runtime or finalizer.
The script rebuilds and validates a complete set before copying it into
`launcher/private/prebuilt/bin`. Use `--tag binaries-YYYYMMDD` to import a
matching published set. The release build uses the pinned LLVM binaries
on Linux. Run `python3 tools/release/archive.py /tmp/launcher.tar.gz` to
stage a module archive locally.

[Size budgets](tools/release/budgets.json) are measured in bytes on fixed
fixtures with the release toolchain. Run `python3 tools/release/measure.py
--update` only for a reviewed change to those baselines. The limits apply
to CI fixtures, never to a caller’s arguments or environment.

## License

MIT — see [LICENSE](LICENSE).
