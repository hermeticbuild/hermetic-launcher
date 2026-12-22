"""Normalize the public rule, builder and helper APIs to one byte stream."""

_NUL = json.decode('"\\u0000"')
_FLAGS = [json.decode('"\\u000' + str(i) + '"') for i in range(8)]

def to_rlocation_path(f):
    if f.short_path.startswith("../"):
        return f.short_path[3:]
    return "_main/" + f.short_path

def template(*pieces):
    """Compose one typed template in a custom rule. Files are runfiles and strings are literal."""
    return struct(pieces = pieces)

def _check(s, field):
    if type(s) != "string" or _NUL in s:
        fail("{} must be a string without NUL bytes".format(field))
    return s

def _indices(indices, count, field):
    result = {}
    for i in indices:
        i = int(i)
        if i < 0 or i >= count:
            fail("{} index {} is outside the embedded arguments".format(field, i))
        result[i] = True
    return result

def _file_list(arg):
    plural = ("$(rlocationpaths ", "$(locations ", "$(execpaths ", "$(rootpaths ")
    return arg.startswith(plural) and arg.find(")") == len(arg) - 1

def _locations(ctx, expression, targets):
    # Bazel quotes each file separately. Tokenize only Bazel's expansion,
    # never the caller's surrounding text or any resulting filename.
    return ctx.tokenize(ctx.expand_location(expression, targets = targets))

def _location(ctx, expression, targets):
    paths = _locations(ctx, expression, targets)
    if len(paths) != 1:
        fail(expression + " must expand to one file here. Use a separate argument for a file list.")
    return paths[0]

def _expand_locations(ctx, value, targets):
    if "$(" not in value:
        return value
    chunks = value.split("$(")
    result = [chunks[0]]
    for chunk in chunks[1:]:
        body, close, tail = chunk.partition(")")
        expression = "$(" + body + close
        if body.startswith(("rlocationpath ", "rlocationpaths ", "location ", "execpath ", "rootpath ")):
            result.append(_location(ctx, expression, targets))
        else:
            # Keep ordinary Bazel expansion for other embedded expressions.
            result.append(ctx.expand_location(expression, targets = targets))
        result.append(tail)
    return "".join(result)

def _pieces(ctx, value, targets, field):
    if type(value) == "struct":
        return [("r", to_rlocation_path(p)) if type(p) == "File" else ("a", p) for p in value.pieces]
    if "$(rlocationpaths " in value:
        fail(field + " requires singular $(rlocationpath ...) placeholders in templates")
    parts = []
    chunks = value.split("$(rlocationpath ")
    if chunks[0]:
        parts.append(("a", chunks[0]))
    for chunk in chunks[1:]:
        label, sep, tail = chunk.partition(")")
        if not sep or not label:
            fail("invalid runfiles placeholder in " + field)
        path = _location(ctx, "$(rlocationpath " + label + ")", targets)
        parts.append(("r", path))
        if tail:
            parts.append(("a", tail))
    return parts

def _encode(ctx, value, field, transformed, templated, targets, expand):
    if templated:
        if transformed:
            fail(field + " cannot be both transformed and templated")
        pieces = _pieces(ctx, value, targets, field)
        if not any([tag == "r" for tag, _ in pieces]):
            fail(field + " requires a $(rlocationpath ...) reference or File")
        return "t" + "".join([tag + _check(piece, field) + _NUL for tag, piece in pieces]) + _NUL
    if type(value) == "File" and transformed:
        value = to_rlocation_path(value)
    elif expand:
        value = _expand_locations(ctx, value, targets)
    return ("r" if transformed else "a") + _check(value, field) + _NUL

def _env_operations(embedded_env, prepend_env, append_env, windows):
    if not prepend_env and not append_env:
        return {}

    # Match the ASCII case folding in the Windows runtime. Keep the original
    # spelling in the payload and in diagnostics.
    names = {key.upper() if windows else key: True for key in embedded_env}
    operations = {}
    for field, keys, tag in [("prepend_env", prepend_env, "<"), ("append_env", append_env, ">")]:
        for key in keys:
            name = key.upper() if windows else key
            if name not in names:
                fail(field + " contains unknown embedded environment variable " + repr(key))
            if name in operations and operations[name] != tag:
                fail(repr(key) + " cannot be in both prepend_env and append_env")
            operations[name] = tag
    return operations

def invocation(ctx, *, args, transformed_args, templated_args, embedded_env, transformed_env, templated_env, prepend_env, append_env, windows, export_runfiles_env, runfiles_discovery, direct, search, data, targets, expand):
    """Return the exact payload and the independently selectable runtime features."""
    if not args or not args[0]:
        fail("an executable is required")
    if export_runfiles_env not in ["auto", "always", "never"]:
        fail("expected auto, always or never for export_runfiles_env")
    if runfiles_discovery not in ["spec", "own"]:
        fail("expected spec or own for runfiles_discovery")
    templates = _indices(templated_args, len(args), "templated_args")
    if 0 in templates:
        fail("the executable cannot be templated")
    if transformed_args == [-1]:
        transformed_args = []
    transforms = _indices(transformed_args, len(args), "transformed_args")
    if direct and 0 in transforms:
        fail("a direct command cannot be transformed")
    has_templates = bool(templates or templated_env)
    lookup = bool(transforms or has_templates)
    chunks = [""]  # Set the flags after encoding the environment.
    for i, arg in enumerate(args):
        field = "argument " + str(i)

        # Indices refer to the original attributes even when one argument
        # produces several entries. Size the launcher from the final argv.
        if expand and i > 0 and i not in templates and _file_list(arg):
            for path in _locations(ctx, arg, targets):
                chunks.append(_encode(ctx, path, field, i in transforms, False, targets, False))
        else:
            chunks.append(_encode(ctx, arg, field, i in transforms, i in templates, targets, expand and i > 0))
    argc = len(chunks) - 1
    large = bool(search or has_templates or embedded_env or argc > 10 or any([len(arg) > 258 for arg in chunks[1:]]))
    chunks.append(_NUL)
    for key in list(transformed_env) + list(templated_env):
        if key not in embedded_env:
            fail("unknown embedded environment variable " + key)
    operations = _env_operations(embedded_env, prepend_env, append_env, windows)
    for key in sorted(embedded_env):
        if not key or "=" in key:
            fail("invalid embedded environment key " + repr(key))
        chunks.append(_check(key, "environment key") + _NUL)
        op = operations.get(key.upper() if windows else key, "")
        if op:
            chunks.append(op)

        # An empty extension has no path to look up. It must also work
        # without a runfiles tree when this is the only transformed key.
        transform = key in transformed_env and not (op and embedded_env[key] == "")
        lookup = lookup or transform
        chunks.append(_encode(ctx, embedded_env[key], key, transform, key in templated_env, targets, expand and (transform or key in templated_env)))
    chunks.append(_NUL)
    export = export_runfiles_env == "always" or (export_runfiles_env == "auto" and (not direct or lookup or data))
    own = runfiles_discovery == "own"
    if own and not (lookup or export):
        fail('runfiles_discovery = "own" requires a launcher that looks up or exports runfiles')
    flags = (1 if lookup else 0) + (2 if export else 0) + (4 if search else 0)
    chunks[0] = _FLAGS[flags]
    return struct(
        payload = "".join(chunks),
        argc = argc,
        envc = len(embedded_env),
        # Flags byte, program tag, program string, NUL and next tag.
        arg1_offset = len(chunks[1]) + 2 if argc == 2 else None,
        large = large,
        features = {
            "RUNFILES": bool(lookup or export),
            "LOOKUP": lookup,
            "IDENTITY": 0 in transforms,
            "EXPORT": bool(export),
            "OWN_RUNFILES": own,
            "SEARCH": search,
            "TEMPLATES": has_templates,
            "ENV": bool(embedded_env),
            "ENV_EXTEND": bool(operations),
        },
    )
