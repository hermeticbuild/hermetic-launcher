"""Run a launcher and its transitive runfiles as a test."""

def _impl(ctx):
    launcher = ctx.attr.launcher
    src = launcher[DefaultInfo].files_to_run.executable
    out = ctx.actions.declare_file(ctx.label.name + (".exe" if src.extension == "exe" else ""))
    ctx.actions.symlink(output = out, target_file = src, is_executable = True)
    runfiles = ctx.runfiles(files = [src]).merge(launcher[DefaultInfo].default_runfiles)
    return [DefaultInfo(executable = out, runfiles = runfiles)]

launcher_e2e_test = rule(
    implementation = _impl,
    attrs = {"launcher": attr.label(mandatory = True)},
    test = True,
)
