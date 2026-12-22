"""Check that a directory is a complete, matching release before staging it."""
import hashlib
from pathlib import Path
import sys

from build import VARIANTS, filename, targets


def verify(directory):
    files = {filename(kind, t) for kind in VARIANTS for t in targets(kind)}
    if {p.name for p in directory.iterdir()} != files | {'SHA256SUMS.txt'}:
        raise ValueError('expected 18 templates, eight finalizers and a checksum manifest')
    expected = {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in files}
    lines = (directory / 'SHA256SUMS.txt').read_text().splitlines()
    if len(lines) != len(files) or {n: h for h, n in (s.split() for s in lines)} != expected:
        raise ValueError('missing, duplicate or mismatched checksum')
    for name in files:
        if name.startswith('finalize-'):
            image = (directory / name).read_bytes()
            for stub, digest in expected.items():
                if stub.startswith('runfiles-') and bytes.fromhex(digest) not in image:
                    raise ValueError(f'{name} does not match {stub}')


if __name__ == '__main__':
    verify(Path(sys.argv[1]))
