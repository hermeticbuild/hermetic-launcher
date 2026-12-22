"""A launcher for OwnRunfilesTests, which lays out its runfiles by hand."""

load("//launcher:lib.bzl", "launcher")

def _own_launcher_impl(ctx):
    windows = ctx.target_platform_has_constraint(ctx.attr._hl_windows[platform_common.ConstraintValueInfo])
    suffix = ".exe" if windows else ""
    output = ctx.actions.declare_file(ctx.label.name + suffix)

    # Keep these arguments and options like OwnRunfilesTemplateTests.own().
    launcher.compile_stub(
        ctx = ctx,
        embedded_args = ["repo/inner" + suffix, "repo/data"],
        transformed_args = [0, 1],
        export_runfiles_env = "always",
        runfiles_discovery = "own",
        build_mode = "source",
        output_file = output,
    )
    return [DefaultInfo(files = depset([output]))]

_req = launcher.rule_requirements()

own_launcher = rule(
    implementation = _own_launcher_impl,
    attrs = _req.attrs,
    toolchains = _req.toolchains,
    fragments = _req.fragments,
)
