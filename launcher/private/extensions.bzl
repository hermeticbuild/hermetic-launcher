"""Module extension for downloading non-module dependencies."""

load("@bazel_tools//tools/build_defs/repo:http.bzl", "http_file")

_download_attrs = {
    "finalize-stub-aarch64-linux": {
        "name": "finalize_stub_aarch64_linux",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/finalize-stub-aarch64-linux",
        "sha256": "35937ea6d61f1ec358f114de76267869796bb66ce42aa729dd754723e7fe3b46",
    },
    "finalize-stub-aarch64-macos": {
        "name": "finalize_stub_aarch64_macos",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/finalize-stub-aarch64-macos",
        "sha256": "78c31c4225fc0dd3947223473e1e7841b032bd4f2ac4b984c3c912a0a2a6e283",
    },
    "finalize-stub-aarch64-windows.exe": {
        "name": "finalize_stub_aarch64_windows",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/finalize-stub-aarch64-windows.exe",
        "sha256": "bf75f1e81e35ab438fd6fc00ceed069054cf9f0f2c1cfdccf4ec91f35cf2223b",
    },
    "finalize-stub-s390x-linux": {
        "name": "finalize_stub_s390x_linux",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/finalize-stub-s390x-linux",
        "sha256": "8f5720f02365b69c02680c0e1d956de3cb9a191efffcc34622f6dd3bb591853a",
    },
    "finalize-stub-x86_64-linux": {
        "name": "finalize_stub_x86_64_linux",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/finalize-stub-x86_64-linux",
        "sha256": "56f18d0c4b2576417302fadb0dd69d32fd38190d913a899d3c0009eb94e525f0",
    },
    "finalize-stub-x86_64-macos": {
        "name": "finalize_stub_x86_64_macos",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/finalize-stub-x86_64-macos",
        "sha256": "87ab9e7aa99c3fbffdf3b8cee4d4ed5bfbd3cc4c96f0532210dccabc8e6ffd75",
    },
    "finalize-stub-x86_64-windows.exe": {
        "name": "finalize_stub_x86_64_windows",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/finalize-stub-x86_64-windows.exe",
        "sha256": "d1f5d0dc13a97250b18cf4caf2491c1086e9e2239b8a04382558d58614d07dde",
    },
    "runfiles-stub-aarch64-linux": {
        "name": "runfiles_stub_aarch64_linux",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/runfiles-stub-aarch64-linux",
        "sha256": "03fd9c03f975337fcce572af01ba02454bffb76e10a2c01e56be519614b74b2f",
    },
    "runfiles-stub-aarch64-macos": {
        "name": "runfiles_stub_aarch64_macos",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/runfiles-stub-aarch64-macos",
        "sha256": "0edccbc0994db80d4c662feb1bf7d819e4e5f5220a233b7e418535f06bac0724",
    },
    "runfiles-stub-aarch64-windows.exe": {
        "name": "runfiles_stub_aarch64_windows",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/runfiles-stub-aarch64-windows.exe",
        "sha256": "6c960b0b755398ede77ebf20b55d3ded77cfc5fbeec4c1b25718f8e82db37228",
    },
    "runfiles-stub-s390x-linux": {
        "name": "runfiles_stub_s390x_linux",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/runfiles-stub-s390x-linux",
        "sha256": "e90827aefea32038bde94d2150d6f6c2c1859928f3b1d895625823f9677867dc",
    },
    "runfiles-stub-x86_64-linux": {
        "name": "runfiles_stub_x86_64_linux",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/runfiles-stub-x86_64-linux",
        "sha256": "db614cccea3f3de2533d1d11b8d38d36af6f99792e6b218f2b156fe19a6ac357",
    },
    "runfiles-stub-x86_64-macos": {
        "name": "runfiles_stub_x86_64_macos",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/runfiles-stub-x86_64-macos",
        "sha256": "d31e6d20719f110aee0cd96c8e81758402152a0e7b8aaec2e1b6f04c94e1c41b",
    },
    "runfiles-stub-x86_64-windows.exe": {
        "name": "runfiles_stub_x86_64_windows",
        "url": "https://github.com/hermeticbuild/hermetic-launcher/releases/download/binaries-20261215/runfiles-stub-x86_64-windows.exe",
        "sha256": "e945ab44fa23a9cea22ad253e3cb6d2abe461c87e67365d62ae36dafe289aa3f",
    },
}

def _non_module_dependencies_impl(ctx):
    for filename, attrs in _download_attrs.items():
        http_file(
            name = attrs["name"],
            url = attrs["url"],
            sha256 = attrs["sha256"],
            downloaded_file_path = filename,
            executable = True,
        )
    return ctx.extension_metadata(
        root_module_direct_deps = "all",
        root_module_direct_dev_deps = [],
        reproducible = True,
    )


non_module_dependencies = module_extension(
    implementation = _non_module_dependencies_impl,
)
