"""Compile a single specialized translation unit using the consumer's toolchain."""

load("@rules_cc//cc:action_names.bzl", "ACTION_NAMES")
load("@rules_cc//cc:find_cc_toolchain.bzl", "find_cc_toolchain", "use_cc_toolchain")
load("@rules_cc//cc/common:cc_common.bzl", "cc_common")

_COMPILER_LABEL = Label("//launcher/private/rules:compiler")
_COMPILER = provider(fields = ["cc", "os", "template", "platform", "worker"])
_WORKER = provider(fields = ["platform"])
_HOST_GROUP = "hl_compiler_host"
_HOST_WORKER_TYPE = Label("//launcher/private/rules:host_worker_type")
_TEMPLATE = Label("//launcher:template_toolchain_type")
_OS = ["linux", "osx", "windows"]
_CPU = ["x86_64", "aarch64", "armv7", "aarch32", "s390x", "riscv64"]

def _constraints():
    return {
        "_hl_" + value: attr.label(default = Label("@platforms//" + kind + ":" + value))
        for kind, values in [("os", _OS), ("cpu", _CPU)]
        for value in values
    }

def _platform(ctx, values):
    for value in values:
        if ctx.target_platform_has_constraint(getattr(ctx.attr, "_hl_" + value)[platform_common.ConstraintValueInfo]):
            return value
    return None

def _compiler(ctx):
    os = _platform(ctx, _OS)
    cpu = _platform(ctx, _CPU)
    cc = find_cc_toolchain(ctx, mandatory = False)

    # Linux must link without a libc. Our Win32 declarations require a
    # 64-bit ABI. Other targets can use the C++ toolchain's hosted runtime.
    if (os == "linux" and not cpu) or (os == "windows" and cpu not in ["x86_64", "aarch64"]):
        cc = None
    elif os == "osx" and cpu not in ["x86_64", "aarch64"]:
        os = None
    return cc, os

def _worker_impl(ctx):
    return [platform_common.ToolchainInfo(), _WORKER(platform = ctx.fragments.platform.platform)]

compiler_worker = rule(
    implementation = _worker_impl,
    fragments = ["platform"],
)

def _compiler_impl(ctx):
    # Resolve the template too so even a plain exec_group() can fall back.
    cc, os = _compiler(ctx)
    return [_COMPILER(
        cc = cc,
        os = os,
        template = ctx.toolchains[_TEMPLATE],
        platform = ctx.fragments.platform.platform,
        worker = ctx.attr._worker[_WORKER].platform,
    )]

launcher_compiler = rule(
    implementation = _compiler_impl,
    attrs = dict(
        _constraints(),
        # Resolve the worker and the C++ toolchain in the same group.
        _use_auto_exec_groups = attr.bool(default = False),
        _worker = attr.label(default = Label("//launcher/private/rules:compiler_worker"), cfg = "exec"),
    ),
    fragments = ["cpp", "platform"],
    toolchains = use_cc_toolchain(mandatory = False) + [
        config_common.toolchain_type(_TEMPLATE, mandatory = False),
    ],
)

def _compiler_attr(group):
    return "_hl_exec_cc" + ("_" + group if group else "")

def _public_compiler(build_mode):
    # Computed defaults also work for select() on build_mode. A forced
    # prebuilt has no dependency on the C++ toolchain at all.
    return None if build_mode == "prebuilt" else _COMPILER_LABEL

def requirements(launcher_toolchains, exec_groups, public = False):
    attrs = _constraints()
    attrs["_hl_link_script"] = attr.label(default = Label("//launcher/private/runtime:source.ld"), allow_single_file = True)
    attrs["_hl_headers"] = attr.label(default = Label("//launcher/private/runtime:headers"))
    attrs["_hl_groups"] = attr.string_list(default = list(exec_groups))
    attrs["_hl_target_cc"] = attr.label(default = _public_compiler if public else _COMPILER_LABEL)
    if public:
        attrs["_hl_default_worker"] = attr.label(default = Label("//launcher/private/rules:compiler_worker"), cfg = "exec")
    else:
        # A single custom rule can request multiple modes and platforms.
        for group in [None] + list(exec_groups):
            attrs[_compiler_attr(group)] = attr.label(
                default = _COMPILER_LABEL,
                cfg = config.exec(exec_group = group) if group else "exec",
            )

    # A cross-compiler can run on the host even if the parent requires
    # another architecture. Prefer a host match, but allow remote-only
    # builds. compiler_for checks the actual worker before using the group.
    if _HOST_GROUP in exec_groups:
        fail("Reserved launcher execution group: " + _HOST_GROUP)
    attrs["_hl_host"] = attr.label(
        default = Label("//launcher/private/rules:compiler_worker"),
        cfg = config.exec(exec_group = _HOST_GROUP),
    )
    host_group = exec_group(toolchains = [
        config_common.toolchain_type(_HOST_WORKER_TYPE, mandatory = False),
    ])
    return struct(
        attrs = attrs,
        fragments = ["cpp"],
        exec_groups = dict(exec_groups, **{_HOST_GROUP: host_group}),
        toolchains = [
            config_common.toolchain_type(t, mandatory = False)
            for t in launcher_toolchains
        ],
    )

def compiler_for(ctx, cfg, group):
    dep = ctx.attr._hl_target_cc if cfg == "target" else getattr(ctx.attr, _compiler_attr(group), None)
    if dep == None:
        fail("declare the launcher's execution group through launcher.rule_requirements(exec_groups = ...)")

    # The requested group determines where the launcher will run. The
    # compiler's own resolution determines where to run compile/link/strip.
    # Compare platform labels, since CPU and OS alone can miss constraints.
    compiler = dep[_COMPILER]
    if hasattr(ctx.attr, "_hl_default_worker"):
        workers = {None: ctx.attr._hl_default_worker[_WORKER].platform}
    else:
        workers = {g: getattr(ctx.attr, _compiler_attr(g))[_COMPILER].platform for g in [None] + ctx.attr._hl_groups}
    workers[_HOST_GROUP] = ctx.attr._hl_host[_WORKER].platform

    # Prefer the requested group when two groups use the same platform.
    for candidate in [group] + list(workers):
        if workers.get(candidate) == compiler.worker:
            return struct(
                cc = compiler.cc,
                os = compiler.os,
                template = compiler.template,
                execution = dict(toolchain = None, exec_group = candidate),
            )
    return struct(cc = None, os = compiler.os, template = compiler.template, missing_worker = compiler.worker)

def _source(spec):
    # Starlark strings in Bazel are byte strings. The hash of a single byte
    # is its unsigned value. Decimal constants avoid C++ literal size limits.
    lines = ["#define HL_{} {}".format(k, int(v)) for k, v in spec.features.items()]
    lines.append("#define HL_ARGC " + str(spec.argc))
    lines.append("#define HL_ENVC " + str(spec.envc))
    if spec.arg1_offset != None:
        lines.append("#define HL_ARG1_OFFSET " + str(spec.arg1_offset))
    lines.append("static const unsigned char data[] = {")
    for i in range(0, len(spec.payload), 32):
        lines.append(",".join([str(hash(b)) for b in spec.payload[i:i + 32].elems()]) + ",")
    lines.extend([
        "};",
        "static const char* payload() { return reinterpret_cast<const char*>(data); }",
        '#include "launcher.h"',
        "",
    ])
    return "\n".join(lines)

def _action(ctx, cc, features, action, variables, inputs, output, extra, execution):
    args = cc_common.get_memory_inefficient_command_line(
        feature_configuration = features,
        action_name = action,
        variables = variables,
    )
    if "-nostdlib" in extra:
        # Some providers inject libc, pthread, or the C++ standard library
        # explicitly. -nostdlib suppresses only the driver's implicit inputs.
        args = [
            arg
            for arg in args
            if not arg.startswith(("-l", "-rtlib=", "--unwindlib=")) and
               arg not in ["-pie", "-no-pie", "-static-pie", "-shared"]
        ]
        for i, arg in enumerate(args):
            # An executable can itself be named tool.a, tool.o or tool.so.
            separate = i > 0 and args[i - 1] in ["-o", "--output"] and arg == output.path
            if separate or arg in ["-o" + output.path, "--output=" + output.path]:
                continue
            if arg.endswith((".a", ".so", ".o")) or "-Wl,-l" in arg:
                fail("unexpected runtime input in freestanding launcher link: " + arg)
    tool = cc_common.get_tool_for_action(feature_configuration = features, action_name = action)
    if "/entry:start_windows" in extra and "clang-cl" in tool:
        # clang-cl is a driver. link.exe and lld-link consume options directly.
        extra = [extra[0], "/link"] + extra[1:]
    ctx.actions.run(
        executable = tool,
        use_default_shell_env = True,
        env = cc_common.get_environment_variables(feature_configuration = features, action_name = action, variables = variables),
        inputs = depset(inputs, transitive = [cc.all_files]),
        arguments = args + extra,
        outputs = [output],
        mnemonic = "LauncherCompile" if action == ACTION_NAMES.cpp_compile else "LauncherLink",
        **execution
    )

def _elf_strip_tool(features):
    # GNU, Apple and LLVM strip have incompatible options. Only select a
    # declared LLVM tool. Never search the host PATH or retry a failed action.
    if cc_common.action_is_enabled(feature_configuration = features, action_name = ACTION_NAMES.strip):
        tool = cc_common.get_tool_for_action(feature_configuration = features, action_name = ACTION_NAMES.strip)
        if tool.replace("\\", "/").split("/")[-1] in ["llvm-strip", "llvm-strip.exe"]:
            return tool
    return None

def compile_source(ctx, compiler, spec, output):
    """Generate and link the requested output directly, without a template."""

    execution = compiler.execution
    cc = compiler.cc

    # The generated translation unit has no module map. Freestanding
    # launchers also omit the runtimes that sanitizer features require.
    unsupported = ctx.disabled_features + [
        "coverage",
        "fdo_instrument",
        "thin_lto",
        "layering_check",
        "use_module_maps",
    ]
    if compiler.os:
        unsupported += ["asan", "hwasan", "lsan", "msan", "tsan", "ubsan"]
    features = cc_common.configure_features(
        ctx = ctx,
        cc_toolchain = cc,
        requested_features = ctx.features,
        unsupported_features = unsupported,
    )
    src = ctx.actions.declare_file(output.basename + ".launcher.cc", sibling = output)
    obj = ctx.actions.declare_file(output.basename + ".launcher.o", sibling = output)
    ctx.actions.write(src, _source(spec))
    headers = ctx.files._hl_headers
    include = headers[0].dirname
    msvc = compiler.os == "windows" and ("msvc" in cc.compiler or "clang-cl" in cc.compiler)
    link_inputs = [obj]
    if msvc:
        copts = ["/I" + include, "/O1", "/GS-", "/GR-", "/Zl", "/Gy", "/std:c++14"]
        link = ["/entry:start_windows", "/subsystem:console", "/nodefaultlib", "/OPT:REF,ICF", "kernel32.lib"]
    else:
        copts = ["-I" + include, "-std=c++14", "-Oz" if "clang" in cc.compiler else "-Os", "-Wno-unused-function", "-Wno-unused-variable", "-fno-exceptions", "-fno-rtti"]
        if compiler.os:
            copts += ["-ffreestanding", "-fno-stack-protector", "-fomit-frame-pointer", "-fno-asynchronous-unwind-tables", "-ffunction-sections", "-fdata-sections"]
        else:
            copts += ["-DHL_POSIX=1"]
        if compiler.os == "linux":
            script = ctx.file._hl_link_script
            link_inputs.append(script)
            link = ["-nostdlib", "-static", "-Wl,--gc-sections,-s,--build-id=none,-T," + script.path]
        elif compiler.os == "windows":
            link = ["-nostdlib", "-Wl,--gc-sections,-s,-e,start_windows", "-lkernel32"]
        elif compiler.os == "osx":
            # Intel linkers can omit the signature unless explicitly requested.
            link = ["-Wl,-dead_strip,-x,-adhoc_codesign"]
        else:
            # The toolchain supplies the startup objects, libc and link flags.
            link = []
    compile_vars = cc_common.create_compile_variables(
        cc_toolchain = cc,
        feature_configuration = features,
        source_file = src.path,
        output_file = obj.path,
        user_compile_flags = copts,
    )
    _action(ctx, cc, features, ACTION_NAMES.cpp_compile, compile_vars, headers + [src], obj, [], execution)
    strip = _elf_strip_tool(features) if compiler.os == "linux" else None
    linked = ctx.actions.declare_file(output.basename + ".launcher.elf", sibling = output) if strip else output
    link_vars = cc_common.create_link_variables(
        cc_toolchain = cc,
        feature_configuration = features,
        output_file = linked.path,
        is_using_linker = True,
        is_linking_dynamic_library = False,
        user_link_flags = [],
    )
    _action(ctx, cc, features, ACTION_NAMES.cpp_link_executable, link_vars, link_inputs, linked, [obj.path] + link, execution)
    if strip:
        ctx.actions.run(
            executable = strip,
            arguments = ["--strip-sections", linked.path, "-o", output.path],
            inputs = depset([linked], transitive = [cc.all_files]),
            outputs = [output],
            mnemonic = "LauncherStrip",
            **execution
        )
