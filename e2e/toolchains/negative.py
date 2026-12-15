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
        'local_path_override(module_name="hermetic_launcher",path="launcher")\n')
    # Bazel must not traverse the nested dependency from this test package.
    (root / '.bazelignore').write_text('launcher\n')
    cases = {
        'overlap': ('embedded_args=["s"],transformed_args=[1],templated_args=[1]', 'both transformed and templated'),
        'key': ('transformed_env=["BAD"]', 'unknown embedded environment'),
        'index': ('templated_args=[4]', 'outside the embedded arguments'),
        'missing': ('embedded_args=["invalid"],templated_args=[1]', 'requires a $(rlocationpath'),
        'auto': ('', 'intentional compiler failure'),
    }
    (root / 'BUILD.bazel').write_text(
        'load("@hermetic_launcher//launcher:launcher_binary.bzl","launcher_binary")\n' +
        '\n'.join(f'launcher_binary(name="{key}", command="/bin/true", {args})'
                  for key, (args, _) in cases.items()))
    (module / 'launcher/private/runtime/launcher.h').write_text('#error intentional compiler failure\n')
    for key, (_, message) in cases.items():
        result = subprocess.run(['bazel', 'build', '//:' + key], cwd=root, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if not result.returncode or message not in result.stdout:
            raise AssertionError(result.stdout)
    print("All invalid invocations and the broken compiler action failed as expected")
