"""Compile a single specialized translation unit using the consumer's toolchain."""

load("@rules_cc//cc:action_names.bzl", "ACTION_NAMES")
load("@rules_cc//cc:find_cc_toolchain.bzl", "CC_TOOLCHAIN_TYPE", "find_cc_toolchain", "use_cc_toolchain")
load("@rules_cc//cc/common:cc_common.bzl", "cc_common")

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

def compiler_for(ctx):
    os = _platform(ctx, _OS)
    cpu = _platform(ctx, _CPU)
    cc = find_cc_toolchain(ctx, mandatory = False)

    # Linux must link without a libc. Our Win32 declarations require a
    # 64-bit ABI. Other targets can use the C++ toolchain's hosted runtime.
    if (os == "linux" and not cpu) or (os == "windows" and cpu not in ["x86_64", "aarch64"]):
        cc = None
    elif os == "osx" and cpu not in ["x86_64", "aarch64"]:
        os = None
    return struct(cc = cc, os = os)

def requirements(launcher_toolchains):
    attrs = _constraints()
    attrs["_hl_link_script"] = attr.label(default = Label("//launcher/private/runtime:source.ld"), allow_single_file = True)
    attrs["_hl_headers"] = attr.label(default = Label("//launcher/private/runtime:headers"))
    return struct(
        attrs = attrs,
        fragments = ["cpp"],
        # Existing rule declarations forward this field to rule().
        exec_groups = {},
        toolchains = use_cc_toolchain(mandatory = False) + [
            config_common.toolchain_type(t, mandatory = False)
            for t in launcher_toolchains
        ],
    )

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

def _link(ctx, cc, features, inputs, output, extra):
    action = ACTION_NAMES.cpp_link_executable
    variables = cc_common.create_link_variables(
        cc_toolchain = cc,
        feature_configuration = features,
        output_file = output.path,
        is_using_linker = True,
        is_linking_dynamic_library = False,
        user_link_flags = [],
    )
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
        toolchain = CC_TOOLCHAIN_TYPE,
        mnemonic = "LauncherLink",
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
    ctx.actions.write(src, _source(spec))
    headers = ctx.files._hl_headers
    include = headers[0].dirname
    msvc = compiler.os == "windows" and ("msvc" in cc.compiler or "clang-cl" in cc.compiler)
    link_inputs = []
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
    _, compiled = cc_common.compile(
        actions = ctx.actions,
        name = output.short_path.removeprefix("../"),
        cc_toolchain = cc,
        feature_configuration = features,
        srcs = [src],
        private_hdrs = headers,
        user_compile_flags = copts,
        disallow_pic_outputs = True,
    )
    obj = compiled.objects[0]
    link_inputs.append(obj)
    strip = _elf_strip_tool(features) if compiler.os == "linux" else None
    linked = ctx.actions.declare_file(output.basename + ".launcher.elf", sibling = output) if strip else output
    _link(ctx, cc, features, link_inputs, linked, [obj.path] + link)
    if strip:
        ctx.actions.run(
            executable = strip,
            arguments = ["--strip-sections", linked.path, "-o", output.path],
            inputs = depset([linked], transitive = [cc.all_files]),
            outputs = [output],
            toolchain = CC_TOOLCHAIN_TYPE,
            mnemonic = "LauncherStrip",
        )
