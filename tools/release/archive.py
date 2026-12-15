"""Create a deterministic Bazel module archive with executable prebuilt tools."""
import gzip
from pathlib import Path
import sys
import tarfile

from verify import verify

verify(Path('launcher/private/prebuilt/bin'))
paths = [Path(p) for p in ('MODULE.bazel', 'LICENSE', 'BUILD.bazel', 'README.md', '.bazelignore')]
for directory in ['launcher', 'e2e', 'patches']:
    paths.extend(p for p in Path(directory).rglob('*') if p.is_file() and p.name != "MODULE.bazel.lock" and not p.is_symlink()
                 and not any(x.startswith('bazel-') or x == '__pycache__' for x in p.parts))
with open(sys.argv[1], 'wb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0) as gz:
    with tarfile.open(fileobj=gz, mode='w') as archive:
        for p in sorted(paths):
            info = tarfile.TarInfo(str(p))
            info.size = p.stat().st_size
            info.mode = 0o755 if p.stat().st_mode & 0o111 else 0o644
            with p.open('rb') as src:
                archive.addfile(info, src)
