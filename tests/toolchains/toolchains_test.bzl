"""Analysis tests that the prebuilt stub toolchains resolve for each registered platform."""

load("@bazel_skylib//lib:unittest.bzl", "asserts", "unittest")
load("@rules_testing//lib:analysis_test.bzl", "analysis_test")
load("//launcher/private:toolchains.bzl", "PLATFORMS")

_ResolvedStubsInfo = provider(
    doc = "The template and finalizer files toolchain resolution picked.",
    fields = ["template", "finalizer"],
)

def _resolved_stubs_impl(ctx):
    return [_ResolvedStubsInfo(
        template = ctx.toolchains["//launcher:template_toolchain_type"].templatetoolchaininfo.template_exe,
        finalizer = ctx.toolchains["//launcher:finalizer_toolchain_type"].finalizer_info.finalizer,
    )]

resolved_stubs = rule(
    implementation = _resolved_stubs_impl,
    toolchains = [
        "//launcher:template_toolchain_type",
        "//launcher:finalizer_toolchain_type",
    ],
)

def _repo_name(file):
    # A canonical repo name such as `+non_module_dependencies+runfiles_stub_aarch64_windows`.
    return file.owner.repo_name.split("+")[-1]

def _prebuilt_stubs_test(name, *, platform, suffix):
    def _impl(env, target):
        resolved = target[_ResolvedStubsInfo]
        env.expect.that_str(_repo_name(resolved.template)).equals("runfiles_stub_" + suffix)
        env.expect.that_str(_repo_name(resolved.finalizer)).equals("finalize_stub_" + suffix)

    analysis_test(
        name = name,
        target = ":resolved_stubs",
        impl = _impl,
        config_settings = {
            "//command_line_option:extra_execution_platforms": [platform],
            "//command_line_option:platforms": [platform],
        },
    )

def prebuilt_toolchains_test_suite(name, platforms):
    """Declares one test per platform that the prebuilt stubs for it resolve.

    Args:
        name: The test_suite name.
        platforms: dict of platform name in `PLATFORMS` to a platform label.
    """
    tests = []
    for suffix, platform in platforms.items():
        test_name = "{}_{}".format(name, suffix)
        _prebuilt_stubs_test(test_name, platform = native.package_relative_label(platform), suffix = suffix)
        tests.append(test_name)
    native.test_suite(name = name, tests = tests)

# Aliases in @platforms. A toolchain() that names one is analyzed once per
# configuration instead of once.
_CPU_ALIASES = ["arm", "arm64"]
_OS_ALIASES = ["macos"]

def _platforms_name_real_constraints_impl(ctx):
    env = unittest.begin(ctx)
    for (name, cpu, os) in PLATFORMS:
        asserts.false(env, cpu in _CPU_ALIASES, "%s: cpu %r is an alias" % (name, cpu))
        asserts.false(env, os in _OS_ALIASES, "%s: os %r is an alias" % (name, os))
    return unittest.end(env)

platforms_name_real_constraints_test = unittest.make(_platforms_name_real_constraints_impl)
