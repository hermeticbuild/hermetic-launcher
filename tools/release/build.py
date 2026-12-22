"""Build and inventory the freestanding release with a single LLVM distribution."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'launcher/private/runtime'
TARGETS = {
    'x86_64-linux': 'x86_64-linux-gnu',
    'aarch64-linux': 'aarch64-linux-gnu',
    's390x-linux': 's390x-linux-gnu',
    'armv7-linux': 'armv7-linux-gnueabihf',
    'x86_64-macos': 'x86_64-apple-macos11',
    'aarch64-macos': 'arm64-apple-macos11',
    'x86_64-windows': 'x86_64-pc-windows-msvc',
    'aarch64-windows': 'aarch64-pc-windows-msvc',
}
# The finalizers come last because they embed the digests of all templates.
VARIANTS = ['runfiles-stub', 'runfiles-stub-large', 'runfiles-stub-own', 'finalize-stub']


def targets(variant):
    """Return the targets that ship this variant.

    Only Windows needs a prebuilt launcher that finds its own runfiles. The
    others compile it from source."""
    return [t for t in TARGETS if variant != 'runfiles-stub-own' or t.endswith('windows')]


def filename(variant, target):
    return variant + '-' + target + ('.exe' if target.endswith('windows') else '')


def run(*args):
    subprocess.run(args, check=True)


def compile_image(target, source, dest, defines, tmp, stub=False):
    triple = TARGETS[target]
    obj = tmp / 'image.o'
    clang = os.environ.get('HL_CLANG', 'clang')
    lld = os.environ.get('HL_LLD', 'lld')
    run(clang, '--target=' + triple, '-std=c++14', '-Oz', '-ffreestanding',
        '-fno-stack-protector', '-fomit-frame-pointer', '-fno-exceptions', '-fno-rtti',
        '-ffunction-sections', '-fdata-sections', '-fno-unwind-tables',
        '-fno-asynchronous-unwind-tables', '-fno-ident', '-I', RUNTIME,
        *defines, '-c', source, '-o', obj)
    if 'windows' in target:
        # Import exactly the Win32 entry points declared by the runtime.
        machine = 'arm64' if target.startswith('aarch64') else 'i386:x86-64'
        libs = []
        imports = re.findall(r'^API [^(\n]+?\b(\w+)\(', (RUNTIME / 'win32.h').read_text(), re.M)
        for dll in ('kernel32', 'shell32'):
            exports = [x for x in imports if (x == 'CommandLineToArgvW') == (dll == 'shell32')]
            path = tmp / (dll + '.def')
            path.write_text('LIBRARY ' + dll + '.dll\nEXPORTS\n' + '\n'.join(exports) + '\n')
            lib = tmp / (dll + '.lib')
            run(os.environ.get('HL_DLLTOOL', 'llvm-dlltool'), '-m', machine, '-d', path, '-l', lib)
            libs.append(lib)
        run(lld, '-flavor', 'link', '/entry:start_windows', '/subsystem:console',
            '/opt:ref,icf', '/timestamp:0', '/nodefaultlib', '/out:' + str(dest), obj, *libs)
    elif 'macos' in target:
        run(lld, '-flavor', 'darwin', '-arch', triple.split('-')[0], '-platform_version',
            'macos', '11.0', '11.0', '-adhoc_codesign', '-no_uuid', '-dead_strip',
            '-fixup_chains', '-no_function_starts', '-x', '-o', dest, obj,
            ROOT / 'tools/release/libSystem.tbd')
    else:
        script = ['-T', RUNTIME / 'linux.ld'] if stub else []
        run(lld, '-flavor', 'gnu', '-static', '--gc-sections', '--icf=all', '-s',
            '--no-rosegment', *script, '-o', dest, obj)
        run(os.environ.get('HL_STRIP', 'llvm-strip'), '--strip-sections', dest)
    dest.chmod(0o755)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    dest = args.directory
    dest.mkdir(exist_ok=True, parents=True)
    checksums = []
    with tempfile.TemporaryDirectory() as d:
        for kind in VARIANTS:
            if kind == 'finalize-stub':
                digest = hashlib.sha256(''.join(checksums).encode()).hexdigest()[:16]
                header = Path(d) / 'templates.h'
                with header.open('w') as h:
                    print('#define HL_VERSION "hermetic-launcher-' + digest + '"', file=h)
                    print('static const byte templates[][32] = {', file=h)
                    for line in checksums:
                        print('{' + ','.join(map(str, bytes.fromhex(line[:64]))) + '},', file=h)
                    print('};', file=h)
            for target in targets(kind):
                f = dest / filename(kind, target)
                finalizer = kind == 'finalize-stub'
                source = ROOT / 'finalize-stub/main.cc' if finalizer else RUNTIME / 'stub.cc'
                own = kind.endswith('own')
                large = own or kind.endswith('large')
                defines = ['-I', d, f'-DHL_LARGE={large:d}', f'-DHL_OWN_RUNFILES={own:d}']
                compile_image(target, source, f, defines, Path(d), not finalizer)
                checksums.append(f'{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n')
    (dest / 'SHA256SUMS.txt').write_text(''.join(sorted(checksums)))


if __name__ == '__main__':
    main()
