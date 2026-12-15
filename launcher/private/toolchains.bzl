"""Register the target templates and execution-platform finalizers."""

load(":stub_finalizer_toolchain.bzl", "stub_finalizer_toolchain")
load(":stub_template_toolchain.bzl", "stub_template_toolchain")

PLATFORMS = [
    ("armv7_linux", "armv7", "linux"),
    ("aarch64_linux", "aarch64", "linux"),
    ("aarch64_macos", "aarch64", "osx"),
    ("aarch64_windows", "aarch64", "windows"),
    ("s390x_linux", "s390x", "linux"),
    ("x86_64_linux", "x86_64", "linux"),
    ("x86_64_macos", "x86_64", "osx"),
    ("x86_64_windows", "x86_64", "windows"),
]

def artifact(kind, platform):
    """Return the matching bundled artifact, including its real executable suffix."""
    suffix = ".exe" if platform.endswith("_windows") else ""
    return "//launcher/private/prebuilt:bin/{}-{}{}".format(kind, platform.replace("_linux", "-linux").replace("_macos", "-macos").replace("_windows", "-windows"), suffix)

def launcher_stub_toolchains(name, *, templates, large_templates, finalizers):
    """Register both template sizes together, including the armv7l host alias."""
    for (key, cpu, os) in PLATFORMS + [("armv7_linux", "aarch32", "linux")]:
        platform = "aarch32_linux" if cpu == "aarch32" else key
        constraints = [
            "@platforms//cpu:" + cpu,
            "@platforms//os:" + os,
        ]

        stub_template_toolchain(
            name = "template_%s_%s" % (platform, name),
            template_exe = templates[key],
            large_template_exe = large_templates[key],
        )
        native.toolchain(
            name = "template_%s_%s_toolchain" % (platform, name),
            target_compatible_with = constraints,
            toolchain = ":template_%s_%s" % (platform, name),
            toolchain_type = "//launcher:template_toolchain_type",
        )
        native.toolchain(
            name = "template_%s_%s_exec_toolchain" % (platform, name),
            exec_compatible_with = constraints,
            toolchain = ":template_%s_%s" % (platform, name),
            toolchain_type = "//launcher:template_exec_toolchain_type",
        )

        stub_finalizer_toolchain(
            name = "finalizer_%s_%s" % (platform, name),
            finalizer = finalizers[key],
        )
        native.toolchain(
            name = "finalizer_%s_%s_toolchain" % (platform, name),
            exec_compatible_with = constraints,
            toolchain = ":finalizer_%s_%s" % (platform, name),
            toolchain_type = "//launcher:finalizer_toolchain_type",
        )
