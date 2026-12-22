"""Measure the real Bazel launcher outputs, after finalization or linking."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from build import TARGETS, VARIANTS, filename, targets
from verify import verify

CASES = ('minimal', 'direct', 'many', 'lookup', 'own', 'search', 'replace', 'extend', 'full')
BUDGETS = Path(__file__).with_name('budgets.json')
BUNDLE = Path('launcher/private/prebuilt/bin')
BAZEL = os.environ.get('BAZEL', 'bazel')


def check_linux(path):
    # All pinned LLVM outputs must be sectionless. ELF header offsets
    # differ between ELF32 and ELF64. Zero bytes work in both byte orders.
    with path.open('rb') as f:
        elf = f.read(64)
    offset, width, sizes = (40, 8, 58) if elf[4] == 2 else (32, 4, 46)
    if any(elf[offset:offset + width]) or any(elf[sizes:sizes + 6]):
        raise ValueError(f'{path} still has ELF section headers')
    headers = subprocess.check_output(['readelf', '-Wld', path], text=True)
    if any(token in headers for token in ('INTERP', 'NEEDED', 'DYNAMIC')):
        raise ValueError(f'{path} is not static')


def measure(target):
    arch, os_name = target.split('-')
    suffix = '.exe' if os_name == 'windows' else ''
    platform = f'--platforms=@llvm//platforms:{os_name}_{arch}'
    flags = [platform, '--config=release']
    subprocess.run([BAZEL, 'build', *flags, '//tests/runtime:all'], check=True)
    directory = Path('bazel-bin/tests/runtime')
    sizes = {}
    for kind in VARIANTS:
        if target not in targets(kind):
            continue
        file = BUNDLE / filename(kind, target)
        sizes[kind] = file.stat().st_size
        if os_name == 'linux':
            check_linux(file)
    for case in CASES:
        for mode in ('source', 'prebuilt'):
            if (case, mode) == ('own', 'prebuilt') and target not in targets('runfiles-stub-own'):
                continue
            name = f'{case}_{mode}'
            path = directory / (name + suffix)
            sizes[name] = path.stat().st_size
            if os_name == 'linux':
                check_linux(path)
    if os_name == 'linux':
        actions = subprocess.check_output([
            BAZEL, 'aquery', *flags, 'mnemonic("LauncherLink", //tests/runtime:all)',
            '--output=jsonproto'], text=True)
        links = json.loads(actions)['actions']
        if len(links) != len(CASES):
            raise ValueError(f'{target}: expected {len(CASES)} source links')
        for link in links:
            args = link['arguments']
            if not {'-nostdlib', '-static'}.issubset(args):
                raise ValueError(args)
            for arg in args:
                if arg.startswith('-l') or arg.endswith(('.so', '.a', 'crt1.o', 'crti.o', 'crtn.o')):
                    raise ValueError('unexpected library or startup object: ' + arg)
    return sizes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--update', action='store_true')
    parser.add_argument('--target', choices=TARGETS, action='append')
    args = parser.parse_args()
    verify(BUNDLE)
    limits = json.loads(BUDGETS.read_text()) if BUDGETS.is_file() else {}
    failed = False
    for target in args.target or TARGETS:
        sizes = measure(target)
        if args.update:
            limits[target] = sizes
        for name, size in sizes.items():
            budget = limits[target][name]
            print(f'{target:18} {name:24} {size:6} bytes  budget {budget:6}  change {size-budget:+6}', flush=True)
            failed |= size > budget
    if args.update:
        BUDGETS.write_text(json.dumps(limits, indent=2, sort_keys=True) + '\n')
    if failed:
        sys.exit('Launcher size exceeds the measured budget')


if __name__ == '__main__':
    main()
