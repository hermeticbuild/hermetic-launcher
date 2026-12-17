"""Exercise legacy toolchain declarations and declarations-only adoption."""

load("@hermetic_launcher//launcher:lib.bzl", "launcher")

def _impl(ctx):
    args, transforms = launcher.args_from_entrypoint(ctx.file.tool)
    args.extend(["-c", "print('old call')"])
    output = ctx.actions.declare_file(ctx.label.name + ".exe")
    launcher.compile_stub(
        ctx = ctx,
        embedded_args = args,
        transformed_args = transforms,
        output_file = output,
        template_file = ctx.file.standalone,
    )
    return [DefaultInfo(files = depset([output]))]

_req = launcher.rule_requirements()
_attrs = {
    "tool": attr.label(allow_single_file = True),
    "standalone": attr.label(allow_single_file = True),
}
legacy = rule(
    implementation = _impl,
    attrs = _attrs,
    toolchains = [launcher.template_toolchain_type, launcher.finalizer_toolchain_type],
)

def _literal_impl(ctx):
    output = ctx.actions.declare_file(ctx.label.name + ".exe")
    launcher.compile_stub(
        ctx = ctx,
        embedded_args = ["cmd", "/d", "/c", "echo", "legacy"],
        transformed_args = [],
        export_runfiles_env = "never",
        output_file = output,
    )
    return [DefaultInfo(files = depset([output]))]

literal_legacy = rule(
    implementation = _literal_impl,
    toolchains = [launcher.template_toolchain_type, launcher.finalizer_toolchain_type],
)

literal_adopted = rule(
    implementation = _literal_impl,
    attrs = _req.attrs,
    toolchains = _req.toolchains,
    fragments = _req.fragments,
    exec_groups = _req.exec_groups,
)
finalizer_only = rule(
    implementation = _impl,
    attrs = _attrs,
    toolchains = [launcher.finalizer_toolchain_type],
)
adopted = rule(
    implementation = _impl,
    attrs = dict(_req.attrs, **_attrs),
    toolchains = _req.toolchains,
    fragments = _req.fragments,
    exec_groups = _req.exec_groups,
)

def _mixed(ctx):
    outputs = []
    config = ctx.file.config
    for mode in ["prebuilt", "source", "auto"]:
        for style in ["builder", "functional"]:
            out = ctx.actions.declare_file(ctx.label.name + "_" + style + "_" + mode + ".exe")
            args = ["-c", "import os,sys;print(os.environ['CONFIG']);print(sys.argv[1:])"]
            item = launcher.template("--pair=", config, ",", config)
            opts = dict(
                build_mode = mode,
                output_file = out,
                embedded_env = {"CONFIG": config},
                transformed_env = ["CONFIG"],
                templated_args = [4],
                cfg = ctx.attr.cfg,
                template_exec_group = "tools" if ctx.attr.cfg == "exec" else None,
            )
            if style == "builder":
                launcher.command("python").embedded_args(*args).runfiles(config).embedded_args(item).compile(ctx, **opts)
            else:
                launcher.compile_stub(
                    ctx = ctx,
                    command = "python",
                    embedded_args = args + [launcher.to_rlocation_path(config), item],
                    transformed_args = [3],
                    **opts
                )
            outputs.append(out)
    return [DefaultInfo(files = depset(outputs))]

_mixed_req = launcher.rule_requirements(exec_groups = {
    "tools": exec_group(toolchains = [launcher.template_exec_toolchain_type]),
})
mixed = rule(
    implementation = _mixed,
    attrs = dict(_mixed_req.attrs, config = attr.label(allow_single_file = True), cfg = attr.string()),
    toolchains = _mixed_req.toolchains,
    fragments = _mixed_req.fragments,
    exec_groups = _mixed_req.exec_groups,
)

def _group_impl(ctx):
    output = ctx.actions.declare_file(ctx.label.name + ".exe")
    launcher.command("/bin/echo").compile(
        ctx,
        output_file = output,
        cfg = "exec",
        template_exec_group = "tools" if "tools" in ctx.exec_groups else None,
        build_mode = ctx.attr.mode,
    )
    return [DefaultInfo(files = depset([output]))]

def _group_rule(group):
    req = launcher.rule_requirements(exec_groups = {"tools": group} if group else {})
    return rule(
        implementation = _group_impl,
        attrs = dict(req.attrs, mode = attr.string()),
        toolchains = req.toolchains,
        fragments = req.fragments,
        exec_groups = req.exec_groups,
    )

plain_group = _group_rule(exec_group())
host_group = _group_rule(exec_group(exec_compatible_with = ["@platforms//cpu:x86_64"]))
arm_group = _group_rule(exec_group(exec_compatible_with = ["@platforms//cpu:aarch64"]))
default_group = _group_rule(None)

def _exec_tool_impl(ctx):
    tool = ctx.actions.declare_file(ctx.label.name + ".launcher")
    output = ctx.actions.declare_file(ctx.label.name + ".txt")
    launcher.command("/usr/bin/touch").compile(ctx, output_file = tool, cfg = "exec", build_mode = ctx.attr.mode)
    ctx.actions.run(
        executable = tool,
        arguments = [output.path],
        outputs = [output],
        toolchain = None,
        mnemonic = "UseLauncher",
    )
    return [DefaultInfo(files = depset([output]))]

exec_tool = rule(
    implementation = _exec_tool_impl,
    attrs = dict(_req.attrs, mode = attr.string()),
    toolchains = _req.toolchains,
    fragments = _req.fragments,
    exec_groups = _req.exec_groups,
)

def _manifest_test_impl(ctx):
    child = ctx.actions.declare_file(ctx.label.name + ".sh")
    ctx.actions.write(
        child,
        """#!/bin/sh
test -f "$RUNFILES_MANIFEST_FILE" && test -z "$RUNFILES_DIR" && test -z "$JAVA_RUNFILES"
""",
        is_executable = True,
    )
    output = ctx.actions.declare_file(ctx.label.name)
    launcher.entrypoint(child).compile(ctx, output_file = output, build_mode = ctx.attr.mode)
    return [DefaultInfo(executable = output, runfiles = ctx.runfiles(files = [child]))]

manifest_test = rule(
    test = True,
    implementation = _manifest_test_impl,
    attrs = dict(_req.attrs, mode = attr.string()),
    toolchains = _req.toolchains,
    fragments = _req.fragments,
    exec_groups = _req.exec_groups,
)
