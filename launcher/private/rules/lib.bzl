"""Public launcher helpers. Legacy declarations only need the prebuilt toolchains."""

load("//launcher/private:toolchains.bzl", "PLATFORMS", "artifact")
load(":invocation.bzl", "invocation", "template", "to_rlocation_path")
load(":source.bzl", "compile_source", "compiler_for", "requirements")

_FINALIZER_TOOLCHAIN_TYPE = Label("//launcher:finalizer_toolchain_type")
_TEMPLATE_TOOLCHAIN_TYPE = Label("//launcher:template_toolchain_type")

_TEMPLATE_OS = {
    artifact(kind, platform).split("/")[-1]: os
    for platform, _, os in PLATFORMS
    for kind in ["runfiles-stub", "runfiles-stub-large", "runfiles-stub-own"]
}

def _get_finalizer(ctx):
    toolchain = ctx.toolchains[_FINALIZER_TOOLCHAIN_TYPE]
    if not toolchain:
        fail("no launcher finalizer available for the execution platform")
    return toolchain.finalizer_info.finalizer

def _get_template(ctx, *, template_file = None, large = False, own = False):
    if template_file != None:
        # Only the bundled name tells which discovery a supplied file implements.
        is_own = template_file.basename.startswith("runfiles-stub-own-")
        if own and not is_own:
            fail('runfiles_discovery = "own" needs a bundled runfiles-stub-own template, not ' + template_file.basename)
        if is_own and not own:
            fail(template_file.basename + ' needs runfiles_discovery = "own"')
        return template_file
    toolchain = ctx.toolchains[_TEMPLATE_TOOLCHAIN_TYPE]
    if not toolchain:
        fail("no compatible launcher template for " + str(ctx.label))
    info = toolchain.templatetoolchaininfo
    if own:
        if not getattr(info, "own_template_exe", None):
            fail('the selected launcher toolchain lacks a template for runfiles_discovery = "own". ' +
                 "The bundled toolchains have one only for Windows. For other targets, build from source with a C++ toolchain")
        return info.own_template_exe
    if large:
        if not getattr(info, "large_template_exe", None):
            fail("the selected launcher toolchain lacks a large template")
        return info.large_template_exe
    return info.template_exe

def _args_from_entrypoint(executable_file):
    embedded_args = [to_rlocation_path(executable_file)]
    transformed_args = [0]
    return embedded_args, transformed_args

def _append_runfile(*, file, embedded_args, transformed_args):
    new_arg = to_rlocation_path(file)
    transformed_args.append(str(len(embedded_args)))
    embedded_args.append(new_arg)
    return embedded_args, transformed_args

def _append_embedded_arg(*, arg, embedded_args, transformed_args):
    embedded_args.append(arg)
    return embedded_args, transformed_args

def _append_raw_transformed_arg(*, arg, embedded_args, transformed_args):
    transformed_args.append(str(len(embedded_args)))
    embedded_args.append(arg)
    return embedded_args, transformed_args

def _rule_requirements():
    """Merge these fields into rule() to opt into optional compilation."""
    return requirements([_FINALIZER_TOOLCHAIN_TYPE, _TEMPLATE_TOOLCHAIN_TYPE])

def _select_compiler(ctx, mode):
    if mode == "prebuilt":
        return None
    if not hasattr(ctx.attr, "_hl_headers"):
        if mode == "source":
            fail("source mode requires launcher.rule_requirements() in the rule declaration")
        return None
    compiler = compiler_for(ctx)
    if compiler.cc != None:
        return compiler
    if mode == "source":
        fail("{} requires a compatible C++ toolchain for the target platform".format(ctx.label))
    return None

def _is_windows(ctx, compiler, template_file, large):
    if compiler != None:
        return compiler.os == "windows"

    # A supplied template can target another OS. For renamed files, keep
    # using the platform selected by the rule, even for names ending in .exe.
    if template_file != None and template_file.basename in _TEMPLATE_OS:
        return _TEMPLATE_OS[template_file.basename] == "windows"
    if hasattr(ctx.attr, "_hl_windows"):
        return ctx.target_platform_has_constraint(ctx.attr._hl_windows[platform_common.ConstraintValueInfo])

    # Legacy rules do not declare platform constraints. A toolchain that
    # supports embedded environment values may supply only the large stub.
    stub = _get_template(ctx, template_file = template_file, large = large)
    return stub.basename.lower().endswith(".exe")

def _compile_stub(
        *,
        ctx,
        embedded_args,
        transformed_args,
        output_file,
        cfg = "target",
        template_file = None,
        build_mode = "auto",
        command = None,
        templated_args = [],
        embedded_env = {},
        transformed_env = [],
        templated_env = [],
        prepend_env = [],
        append_env = [],
        export_runfiles_env = "auto",
        runfiles_discovery = "spec",
        data = [],
        _targets = [],
        _expand = False):
    """Create a launcher for the builder or functional API.

    Pass embedded_env keys in prepend_env or append_env to join their resolved
    values to the inherited values. Join nonempty values with ':' on Unix or
    ';' on Windows. Unlisted keys replace inherited values. The builder accepts
    the same options in its compile method.

    ```starlark
    launcher.compile_stub(
        ctx = ctx, command = "node", output_file = exe,
        embedded_args = [], transformed_args = [],
        embedded_env = {"PATH": "bin", "NODE_PATH": "extra"},
        prepend_env = ["PATH"], append_env = ["NODE_PATH"],
    )
    ```

    runfiles_discovery selects how the launcher finds its runfiles. "spec"
    checks the inherited RUNFILES_* variables first. "own" finds the runfiles
    from the launcher's own path, for a launcher that any program may start. It
    requires runfiles lookup or export, and a source build or the toolchain's
    own_template_exe, which the bundled toolchains have only for Windows. See
    "Runfiles discovery" in the README.
    """
    if cfg != "target":
        fail('launchers only support cfg = "target"')
    if build_mode not in ["auto", "prebuilt", "source"]:
        fail("build_mode must be auto, prebuilt or source")

    # Backslashes and colons are ordinary filename bytes on POSIX.
    compiler = _select_compiler(ctx, build_mode)
    search = command != None and "/" not in command
    windows_path = search and ("\\" in command or ":" in command)
    windows = False
    if windows_path or prepend_env or append_env:
        windows = _is_windows(ctx, compiler, template_file, large = bool(embedded_env))
    spec = invocation(
        ctx,
        args = ([command] if command != None else []) + list(embedded_args),
        transformed_args = transformed_args,
        templated_args = templated_args,
        embedded_env = embedded_env,
        transformed_env = transformed_env,
        templated_env = templated_env,
        prepend_env = prepend_env,
        append_env = append_env,
        windows = windows,
        export_runfiles_env = export_runfiles_env,
        runfiles_discovery = runfiles_discovery,
        direct = command != None,
        search = search and not (windows and windows_path),
        data = data,
        targets = _targets or data,
        expand = _expand,
    )
    if compiler != None:
        compile_source(ctx, compiler, spec, output_file)
        return output_file

    stub = _get_template(
        ctx,
        template_file = template_file,
        large = spec.large,
        own = runfiles_discovery == "own",
    )
    config = ctx.actions.declare_file(output_file.basename + ".launcher.config", sibling = output_file)
    ctx.actions.write(config, spec.payload)
    args = ctx.actions.args()
    args.add("--template", stub)
    args.add("-o", output_file)
    args.add("--config", config)
    ctx.actions.run(
        outputs = [output_file],
        executable = _get_finalizer(ctx),
        arguments = [args],
        inputs = [stub, config],
        toolchain = _FINALIZER_TOOLCHAIN_TYPE,
        mnemonic = "LauncherFinalize",
    )
    return output_file

def _runfiles(*, self, files):
    for file in files:
        _append_runfile(
            file = file,
            embedded_args = self._embedded_args(),
            transformed_args = self._transformed_args(),
        )
    return self

def _embedded_args(*, self, args):
    for arg in args:
        _append_embedded_arg(
            arg = arg,
            embedded_args = self._embedded_args(),
            transformed_args = self._transformed_args(),
        )
    return self

def _raw_transformed_args(*, self, args):
    for arg in args:
        _append_raw_transformed_arg(
            arg = arg,
            embedded_args = self._embedded_args(),
            transformed_args = self._transformed_args(),
        )
    return self

# buildifier: disable=uninitialized
def _builder(executable_file = None, command = None):
    mutable_embedded_args = [to_rlocation_path(executable_file)] if executable_file else [command]
    mutable_transformed_args = [0] if executable_file else []
    self = struct(
        _embedded_args = lambda: mutable_embedded_args,
        _transformed_args = lambda: mutable_transformed_args,
        embedded_args = lambda *args: _embedded_args(
            self = self,
            args = args,
        ),
        raw_transformed_args = lambda *args: _raw_transformed_args(
            self = self,
            args = args,
        ),
        runfiles = lambda *files: _runfiles(
            self = self,
            files = files,
        ),
        compile = lambda ctx, **kwargs: _compile_stub(
            command = command,
            ctx = ctx,
            embedded_args = mutable_embedded_args[1:] if command != None else mutable_embedded_args,
            transformed_args = mutable_transformed_args,
            **kwargs
        ),
    )
    return self

def _entrypoint(executable_file, *, transformed_args = None):
    return _builder(executable_file = executable_file)

def _command(command):
    return _builder(command = command)

launcher = struct(
    command = _command,
    template = template,
    rule_requirements = _rule_requirements,
    to_rlocation_path = to_rlocation_path,
    entrypoint = _entrypoint,
    args_from_entrypoint = _args_from_entrypoint,
    append_runfile = _append_runfile,
    append_embedded_arg = _append_embedded_arg,
    append_raw_transformed_arg = _append_raw_transformed_arg,
    compile_stub = _compile_stub,
    finalizer_toolchain_type = _FINALIZER_TOOLCHAIN_TYPE,
    template_toolchain_type = _TEMPLATE_TOOLCHAIN_TYPE,
)
