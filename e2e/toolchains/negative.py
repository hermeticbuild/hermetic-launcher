"""Check analysis failures and ensure auto never retries an action failure."""
from pathlib import Path
import shutil
import subprocess
import tempfile

# Exercise a throwaway module so the real package and its lockfile remain intact.
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    module = root / 'launcher'
    source = Path(__file__).resolve().parents[2]
    shutil.copytree(source / 'launcher', module / 'launcher')
    shutil.copy2(source / 'MODULE.bazel', module)
    (module / 'BUILD.bazel').touch()
    (root / 'MODULE.bazel').write_text(
        'module(name="errors")\nbazel_dep(name="hermetic_launcher")\n'
        'bazel_dep(name="platforms",version="1.1.0")\n'
        'local_path_override(module_name="hermetic_launcher",path="launcher")\n')
    # Bazel must not traverse the nested dependency from this test package.
    (root / '.bazelignore').write_text('launcher\n')
    for filename in ('first.txt', 'second.txt'):
        (root / filename).touch()
    cases = {
        'overlap': ('embedded_args=["s"],transformed_args=[1],templated_args=[1]', 'both transformed and templated'),
        'key': ('transformed_env=["BAD"]', 'unknown embedded environment'),
        'unknown_prepend': ('prepend_env=["BAD"]', 'prepend_env contains unknown embedded environment variable "BAD"'),
        'unknown_append': ('append_env=["BAD"]', 'append_env contains unknown embedded environment variable "BAD"'),
        'both': ('embedded_env={"X":"x"},prepend_env=["X"],append_env=["X"]',
                 '"X" cannot be in both prepend_env and append_env'),
        'both_windows': ('build_mode="prebuilt",embedded_env={"Path":"x"},prepend_env=["PATH"],append_env=["path"]',
                         '"path" cannot be in both prepend_env and append_env'),
        'index': ('templated_args=[4]', 'outside the embedded arguments'),
        'missing': ('embedded_args=["invalid"],templated_args=[1]', 'requires a $(rlocationpath'),
        'plural_env': ('data=[":pair"],embedded_env={"KEY":"$(rlocationpaths :pair)"},'
                       'transformed_env=["KEY"]', 'must expand to one file'),
        'plural_prefix': ('data=[":pair"],embedded_args=["prefix=$(rlocationpaths :pair)"]',
                          'must expand to one file'),
        'plural_template': ('data=[":pair"],embedded_args=["$(rlocationpaths :pair)"],'
                            'templated_args=[1]', 'requires singular'),
        'own': ('runfiles_discovery="own"', 'requires a launcher that looks up or exports runfiles'),
        'auto': ('', 'intentional compiler failure'),
    }
    (root / 'BUILD.bazel').write_text(
        'load("@hermetic_launcher//launcher:launcher_binary.bzl","launcher_binary")\n'
        'platform(name="windows",constraint_values=["@platforms//os:windows","@platforms//cpu:x86_64"])\n'
        'filegroup(name="pair",srcs=["first.txt","second.txt"])\n' +
        '\n'.join(f'launcher_binary(name="{key}", command="/bin/true", {args})'
                  for key, (args, _) in cases.items()))
    (module / 'launcher/private/runtime/launcher.h').write_text('#error intentional compiler failure\n')
    for key, (_, message) in cases.items():
        flags = ['--platforms=//:windows'] if key == 'both_windows' else []
        result = subprocess.run(['bazel', 'build', *flags, '//:' + key], cwd=root, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if not result.returncode or message not in result.stdout:
            raise AssertionError(result.stdout)
    print("All invalid invocations and the broken compiler action failed as expected")
