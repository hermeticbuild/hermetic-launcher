"""Verify unmodified Bazel outputs and execute them on compatible macOS runners."""
import os
from pathlib import Path
import platform
import subprocess
import sys

toolchain = sys.argv[1]
mode = "prebuilt" if toolchain == "prebuilt" else "source"
arch = os.environ.get("TARGET_ARCH", platform.machine())
flags = ["-c", "opt", "--verbose_failures"]
if toolchain == "llvm":
    cpu = {"arm64": "aarch64", "x86_64": "x86_64"}[arch]
    flags.append("--platforms=@llvm//platforms:macos_" + cpu)
elif arch != platform.machine():
    flags.append("--platforms=//tests/codesign:apple_silicon")
cases = {
    "small": b"embedded forwarded\n",
    "large": b"embedded:" + b"x" * 32 + b":forwarded",
    "expanded": b"embedded:" + b"x" * 32768 + b":forwarded",
}
targets = ["//tests/codesign:" + case + "_" + mode for case in cases]
subprocess.run(["bazel", "build", *flags, *targets], check=True)

rows = [
    f"### {arch} / {toolchain}",
    "| Case | Bytes | Architecture | Signature | Strict verification | Execution and output |",
    "| --- | ---: | --- | --- | --- | --- |",
]
failed = False
for case, expected in cases.items():
    exe = Path("bazel-bin/tests/codesign", case + "_" + mode).resolve(strict=True)
    print(f"::group::{exe.name}", flush=True)
    actual_arch = subprocess.check_output(["/usr/bin/lipo", "-archs", exe], text=True).strip()
    info = subprocess.run(["/usr/bin/codesign", "--display", "--verbose=4", exe],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(info.stdout, flush=True)
    signature = next((line.split("=", 1)[1] for line in info.stdout.splitlines()
                      if line.startswith("Signature=")), "unknown" if not info.returncode else "unsigned")
    verify = subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--verbose=4", exe])
    if arch != platform.machine():
        failed |= actual_arch != arch or verify.returncode != 0
        rows.append(f"| {case} | {exe.stat().st_size} | {actual_arch} | {signature} | "
                    f"{'PASS' if not verify.returncode else 'FAIL'} | cross-build |")
        print("::endgroup::")
        continue
    # An unsigned Intel executable can still run. Record both results independently.
    try:
        child = subprocess.run([exe, "forwarded"], stdout=subprocess.PIPE, timeout=15)
        ran = child.returncode == 0 and child.stdout == expected
        print(f"Exit {child.returncode}, output {len(child.stdout)} bytes, matches: {ran}")
    except (OSError, subprocess.TimeoutExpired) as error:
        print(error)
        ran = False
    valid = verify.returncode == 0
    failed |= actual_arch != arch or not valid or not ran
    rows.append(f"| {case} | {exe.stat().st_size} | {actual_arch} | {signature} | "
                f"{'PASS' if valid else 'FAIL'} | {'PASS' if ran else 'FAIL'} |")
    print("::endgroup::")

print("\n".join(rows))
with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
    print("\n".join(rows), file=summary)
sys.exit(int(failed))
