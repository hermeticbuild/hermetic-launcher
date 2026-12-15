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

def _location(ctx, expression, targets):
    # Bazel shell-quotes each path. The launcher passes argv directly, so
    # undo ShellEscaper for a single expansion, never for user-supplied text.
    path = ctx.expand_location(expression, targets = targets)
    if path.startswith("'") and path.endswith("'"):
        return path[1:-1].replace("'\\''", "'")
    return path

def _expand_locations(ctx, value, targets):
    if "$(" not in value:
        return value
    chunks = value.split("$(")
    result = [chunks[0]]
    for chunk in chunks[1:]:
        body, close, tail = chunk.partition(")")
        expression = "$(" + body + close
        if body.startswith(("rlocationpath ", "location ", "execpath ", "rootpath ")):
            result.append(_location(ctx, expression, targets))
        else:
            # Keep Bazel's list representation for plural expressions.
            result.append(ctx.expand_location(expression, targets = targets))
        result.append(tail)
    return "".join(result)

def _pieces(ctx, value, targets, field):
    if type(value) == "struct":
        return [("r", to_rlocation_path(p)) if type(p) == "File" else ("a", p) for p in value.pieces]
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

def invocation(ctx, *, args, transformed_args, templated_args, embedded_env, transformed_env, templated_env, export_runfiles_env, direct, data, targets, expand):
    """Return the exact payload and the independently selectable runtime features."""
    if not args or not args[0]:
        fail("an executable is required")
    if export_runfiles_env not in ["auto", "always", "never"]:
        fail("expected auto, always or never for export_runfiles_env")
    templates = _indices(templated_args, len(args), "templated_args")
    if 0 in templates:
        fail("the executable cannot be templated")
    if transformed_args == [-1]:
        transformed_args = []
    transforms = _indices(transformed_args, len(args), "transformed_args")
    if direct and 0 in transforms:
        fail("a direct command cannot be transformed")
    search = direct and "/" not in args[0] and "\\" not in args[0] and ":" not in args[0]
    has_templates = bool(templates or templated_env)
    lookup = bool(transforms or transformed_env or has_templates)
    export = export_runfiles_env == "always" or (export_runfiles_env == "auto" and (not direct or lookup or data))
    large = bool(search or has_templates or embedded_env or len(args) > 10)
    flags = (1 if lookup else 0) + (2 if export else 0) + (4 if search else 0)
    chunks = [_FLAGS[flags]]
    for i, arg in enumerate(args):
        encoded = _encode(ctx, arg, "argument " + str(i), i in transforms, i in templates, targets, expand and i > 0)
        if len(encoded) > 258:
            large = True
        chunks.append(encoded)
    chunks.append(_NUL)
    for key in list(transformed_env) + list(templated_env):
        if key not in embedded_env:
            fail("unknown embedded environment variable " + key)
    for key in sorted(embedded_env):
        if not key or "=" in key:
            fail("invalid embedded environment key " + repr(key))
        chunks.append(_check(key, "environment key") + _NUL)
        chunks.append(_encode(ctx, embedded_env[key], key, key in transformed_env, key in templated_env, targets, expand and (key in transformed_env or key in templated_env)))
    chunks.append(_NUL)
    return struct(
        payload = "".join(chunks),
        argc = len(args),
        envc = len(embedded_env),
        # Flags byte, program tag, program string, NUL and next tag.
        arg1_offset = len(chunks[1]) + 2 if len(args) == 2 else None,
        large = large,
        features = {
            "RUNFILES": bool(lookup or export),
            "LOOKUP": lookup,
            "IDENTITY": 0 in transforms,
            "EXPORT": bool(export),
            "SEARCH": search,
            "TEMPLATES": has_templates,
            "ENV": bool(embedded_env),
        },
    )
