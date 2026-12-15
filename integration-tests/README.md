# Compatibility with the Rust launchers

The [integration suite](integration_test.py) runs the shipped finalizers and
launchers. These are the regression cases from the Rust history through
`676b61e`. The commit IDs identify the original behavior and its rationale.

| Original change | Behavior to preserve | Tests in `ReleaseTests` |
| --- | --- | --- |
| `470ec8e`, `5e82db6`, `1371ec2`, `3672077` | Select one source for all runfiles and exported variables. Prefer the manifest on Windows and the tree on Unix. | `test_directory_discovery_and_precedence`, `test_runfiles_sources_do_not_mix`, `test_empty_manifest_and_trailing_separator` |
| `ef2dd3e`, `c03bf62`, `0c01001` | Map large manifests, use the longest tree prefix and follow relative links across repositories. | `test_manifest_chain_and_prefix`, `test_manifest_is_not_copied`, `test_escaped_manifest_at_page_boundary` |
| `2ea23ab`, `59d3def`, `f75a107`, `7257e6f` | Preserve logical program names, handle sparse and relative trees and diagnose a lost interpreter path. | `test_logical_identity` |
| `67bdbac`, `e97a2ca`, `0d25d09`, `a77e733` | Find adjacent runfiles through a launcher symlink and start the physical child image, including long Windows paths. | `test_symlink_and_relative_exec`, `test_symlinked_program`, `test_long_program_path` |
| `9c59c3b`, `afc47a9`, `71a9645` | Preserve Unicode paths, large environments and variable argument counts. | `test_unicode_and_inherited_environment`, `test_no_truncation` |
| `a834bf1`, `14d80e4`, `769c5c0`, `a04c415` | Forward quotes, backslashes, tabs and empty arguments. Preserve streams, exit status and Windows job lifetime. | `test_forwarding_and_chaining`, `test_exit_and_streams`, `test_child_dies_when_launcher_exits` |
| `6fb3c52`, `1897a8c`, `317d4a8` | Preserve Darwin syscall errors and run optimized builds on both Mac architectures. | `test_oversized_runtime_arguments`, `test_manifest_chain_and_prefix`, `test_all_images` |
| `cfc7fdb`, `65210b9`, `3d26401`, `ff241b1`, `1b7f861`, `3e08813` | Protect inputs, preserve permissions, treat argument bytes as data and regenerate Mach-O signatures. | `test_finalizer_input_aliases`, `test_finalizer_existing_output_and_cli`, `test_invalid_template`, `test_all_images` |

The [downstream tests](../e2e/toolchains) exercise the functional and builder
interfaces, toolchain labels and execution groups (`188e72d`, `cd734f6`,
`bfc70f1`). The [toolchain tests](../tests/toolchains) cover platform
registration (`218b163`, `b31a19f`, `d1d9b9d`). The release checks also
run the Linux programs under QEMU and check the two Mac architectures with
native code signing tools.

The binary format changed. Each finalizer accepts only the matching templates.
The large template and source builds also remove the original argument limits.
