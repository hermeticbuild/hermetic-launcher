"""Defines providers for a stub template for a specific target platform."""

DOC = """\
Information about a template binary toolchain that can be finalized.
"""

FIELDS = dict(
    large_template_exe = "The expandable template executable (File).",
    own_template_exe = "The expandable template executable that finds its own runfiles (File).",
    template_exe = "The template executable (File).",
)

TemplateToolchainInfo = provider(
    doc = DOC,
    fields = FIELDS,
)
