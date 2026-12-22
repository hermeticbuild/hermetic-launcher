"""Public executable rule using the same invocation model as launcher.compile_stub."""

load(":lib.bzl", "launcher")

def _launcher_binary_impl(ctx):
    entry = ctx.executable.entrypoint
    command = ctx.attr.command
    if bool(entry) == bool(command):
        fail("specify exactly one of entrypoint or command")
    windows = ctx.target_platform_has_constraint(ctx.attr._hl_windows[platform_common.ConstraintValueInfo])
    exe = ctx.actions.declare_file(ctx.label.name + (".exe" if windows else ""))
    targets = ([ctx.attr.entrypoint] if entry else []) + ctx.attr.data
    args = list(ctx.attr.embedded_args)
    transforms = ctx.attr.transformed_args
    if not transforms:
        transforms = [0] if entry else []
        for i, arg in enumerate(args):
            if i + 1 not in ctx.attr.templated_args and ("$(rlocationpath " in arg or "$(rlocationpaths " in arg):
                transforms.append(i + 1)

    launcher.compile_stub(
        ctx = ctx,
        output_file = exe,
        command = command or None,
        embedded_args = ([launcher.to_rlocation_path(entry)] if entry else []) + args,
        transformed_args = transforms,
        templated_args = ctx.attr.templated_args,
        embedded_env = ctx.attr.embedded_env,
        transformed_env = ctx.attr.transformed_env,
        templated_env = ctx.attr.templated_env,
        prepend_env = ctx.attr.prepend_env,
        append_env = ctx.attr.append_env,
        export_runfiles_env = ctx.attr.export_runfiles_env,
        runfiles_discovery = ctx.attr.runfiles_discovery,
        build_mode = ctx.attr.build_mode,
        data = ctx.attr.data,
        _targets = targets,
        _expand = True,
    )
    runfiles = ctx.runfiles(files = ([entry] if entry else []) + ctx.files.data)
    return [DefaultInfo(
        files = depset([exe]),
        executable = exe,
        runfiles = runfiles.merge_all([t[DefaultInfo].default_runfiles for t in targets if t[DefaultInfo].default_runfiles]),
    )]

_req = launcher.rule_requirements()

launcher_binary = rule(
    doc = """Build a native launcher that forwards runtime arguments. Specify exactly one of entrypoint or command.

    Prepend or append resolved values to the inherited environment before
    executable lookup. Join nonempty values with ':' on Unix or ';' on Windows.

    ```starlark
    launcher_binary(
        name = "example",
        command = "node",
        embedded_env = {"PATH": "bin", "NODE_PATH": "extra"},
        prepend_env = ["PATH"],
        append_env = ["NODE_PATH"],
    )
    ```
    """,
    implementation = _launcher_binary_impl,
    attrs = dict(_req.attrs, **{
        "entrypoint": attr.label(doc = "Executable target to locate through runfiles.", executable = True, cfg = "target"),
        "command": attr.string(doc = "Absolute path, working-directory-relative path or bare executable name on the effective PATH."),
        "build_mode": attr.string(doc = "Prefer source when a compiler resolves, require source, or use a prebuilt.", default = "auto", values = ["auto", "source", "prebuilt"]),
        "embedded_args": attr.string_list(doc = "Arguments inserted before forwarded arguments. Supports Bazel location expansion."),
        "transformed_args": attr.int_list(doc = "Whole runfile indices including executable 0. Empty infers from locations. [-1] disables whole-argument lookup and preserves explicit templates."),
        "templated_args": attr.int_list(doc = "Indices containing explicit $(rlocationpath ...) substitutions, starting with argument 1."),
        "embedded_env": attr.string_dict(doc = "Values to set before executable lookup. By default each value replaces the inherited value."),
        "transformed_env": attr.string_list(doc = "Keys whose values resolve as whole runfiles."),
        "templated_env": attr.string_list(doc = "Keys whose values contain $(rlocationpath ...) placeholders."),
        "prepend_env": attr.string_list(doc = "Keys in embedded_env to put before the inherited value after resolving runfiles. Join nonempty values with the platform PATH separator."),
        "append_env": attr.string_list(doc = "Keys in embedded_env to put after the inherited value. Uses the same separator as prepend_env. A key may occur in only one list."),
        "export_runfiles_env": attr.string(doc = "Auto exports for labels, data and runfiles lookups.", default = "auto", values = ["auto", "always", "never"]),
        "runfiles_discovery": attr.string(doc = "spec checks the inherited RUNFILES_* variables first. own finds the runfiles from the launcher's own path and uses inherited runfiles only if their manifest lists the launcher. Only Windows has a prebuilt launcher for own.", default = "spec", values = ["spec", "own"]),
        "data": attr.label_list(doc = "Runtime dependencies and their runfiles.", allow_files = True),
    }),
    executable = True,
    toolchains = _req.toolchains,
    fragments = _req.fragments,
)
