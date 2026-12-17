"""Compile a single specialized translation unit using the consumer's toolchain."""

load("@rules_cc//cc:action_names.bzl", "ACTION_NAMES")
load("@rules_cc//cc:find_cc_toolchain.bzl", "CC_TOOLCHAIN_TYPE", "find_cc_toolchain", "use_cc_toolchain")
load("@rules_cc//cc/common:cc_common.bzl", "cc_common")

_COMPILER = provider(fields = ["cc", "os", "template"])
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

def _compiler(ctx, template = None):
    os = _platform(ctx, _OS)
    cpu = _platform(ctx, _CPU)
    cc = find_cc_toolchain(ctx, mandatory = False)

    # Linux must link without a libc. Our Win32 declarations require a
    # 64-bit ABI. Other targets can use the C++ toolchain's hosted runtime.
    if (os == "linux" and not cpu) or (os == "windows" and cpu not in ["x86_64", "aarch64"]):
        cc = None
    elif os == "osx" and cpu not in ["x86_64", "aarch64"]:
        os = None
    return _COMPILER(cc = cc, os = os, template = template)

def _exec_compiler_impl(ctx):
    # This dependency targets the group's execution platform. Resolve its
    # optional template here too, so even a plain exec_group() can fall back.
    return [_compiler(ctx, ctx.toolchains[_TEMPLATE])]

exec_compiler = rule(
    implementation = _exec_compiler_impl,
    attrs = _constraints(),
    fragments = ["cpp"],
    toolchains = use_cc_toolchain(mandatory = False) + [
        config_common.toolchain_type(_TEMPLATE, mandatory = False),
    ],
)

def requirements(launcher_toolchains, exec_groups):
    attrs = _constraints()
    attrs["_hl_link_script"] = attr.label(default = Label("//launcher/private/runtime:source.ld"), allow_single_file = True)
    attrs["_hl_headers"] = attr.label(default = Label("//launcher/private/runtime:headers"))
    for group in [None] + list(exec_groups):
        attrs["_hl_exec_cc" + ("_" + group if group else "")] = attr.label(
            default = Label("//launcher/private/rules:exec_compiler"),
            cfg = config.exec(exec_group = group) if group else "exec",
        )
    return struct(
        attrs = attrs,
        fragments = ["cpp"],
        exec_groups = exec_groups,
        toolchains = use_cc_toolchain(mandatory = False) + [
            config_common.toolchain_type(t, mandatory = False)
            for t in launcher_toolchains
        ],
    )

def compiler_for(ctx, cfg, group):
    if cfg == "target":
        return _compiler(ctx)
    dep = getattr(ctx.attr, "_hl_exec_cc" + ("_" + group if group else ""), None)
    if dep == None:
        fail("declare the launcher's execution group through launcher.rule_requirements(exec_groups = ...)")
    return dep[_COMPILER]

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

def compile_source(ctx, compiler, spec, output, cfg, group):
    """Generate and link the requested output directly, without a template."""

    # The parent's C++ toolchain schedules target builds only. An exec
    # launcher uses the compiler from the group's exec transition.
    execution = dict(toolchain = CC_TOOLCHAIN_TYPE) if cfg == "target" else dict(toolchain = None, exec_group = group)
    cc = compiler.cc
    features = cc_common.configure_features(
        ctx = ctx,
        cc_toolchain = cc,
        requested_features = ctx.features,
        unsupported_features = ctx.disabled_features + ["coverage", "fdo_instrument", "thin_lto"],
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
