"""Run a complete KT3 cycle with a single OpenAI credential."""
import argparse
import getpass
import os
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--profile", choices=("control", "retry", "calibrated"), default="control")
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    root = args.directory.resolve()
    if not os.environ.get("OPENAI_API_KEY"):
        if not sys.stdin.isatty():
            parser.error("Задайте OPENAI_API_KEY")
        os.environ["OPENAI_API_KEY"] = getpass.getpass("OpenAI key: ").strip()
    for stage in ("baseline", "diagnostics", "rubric"):
        folder = root / stage
        cmd = [sys.executable, "-m", "harness", "run", "--provider", "openai", "--model", "luna",
               "--judge", "baseline" if stage == "baseline" else "rubric", "--out", str(folder)]
        if stage != "baseline":
            cmd.extend(["--profile", args.profile])
            if args.rules:
                cmd.extend(["--rules", str(args.rules.resolve())])
        if args.resume:
            cmd.append("--resume-if-exists")
        if stage == "diagnostics":
            cmd.append("--diagnostics")
        if stage == "rubric":
            cmd.extend(["--baseline-run", str(root / "baseline"), "--diagnostics-run", str(root / "diagnostics")])
        rc = subprocess.call(cmd, cwd=Path(__file__).resolve().parent)
        if rc:
            return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
