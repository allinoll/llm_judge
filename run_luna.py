"""Run a complete evaluation cycle with a single OpenAI credential."""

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
    parser.add_argument("--stream", action="store_true")
    parser.add_argument("--phoenix", action="store_true")
    parser.add_argument(
        "--kt4-series", action="store_true", help="три платных цикла control SSE и один v2/0.3 без SSE"
    )
    parser.add_argument(
        "--holdout-series", action="store_true", help="три платных цикла baseline/control SSE на holdout"
    )
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    root = args.directory.resolve()
    if args.holdout_series:
        if args.kt4_series or args.rules or args.profile != "control":
            parser.error("Нужен отдельный запуск holdout с control и правилами 0.3")
        from judging import holdout

        try:
            holdout.frozen_source(holdout.FOLDER)
        except (OSError, ValueError) as error:
            parser.error(str(error))
    if args.kt4_series and (args.rules or args.profile != "control" or args.stream):
        parser.error("--kt4-series самостоятельно выбирает режим, промпт и правила")
    if not os.environ.get("OPENAI_API_KEY"):
        if not sys.stdin.isatty():
            parser.error("Задайте OPENAI_API_KEY")
        os.environ["OPENAI_API_KEY"] = getpass.getpass("OpenAI key: ").strip()
    if not args.kt4_series and not args.holdout_series:
        return cycle(args, root, args.profile, args.stream)
    from judging.experiments import ablation, repeats

    folders = [root / f"control-{i}" for i in range(1, 4)]
    bridge = root / "bridge"
    quality_code = 0
    for folder in folders if args.holdout_series else [*folders, bridge]:
        profile = "calibrated" if folder == bridge else "control"
        result = cycle(args, folder, profile, folder != bridge)
        if result not in (0, 1, 4) or not (folder / "rubric/outcome.json").is_file():
            return result
        quality_code = max(quality_code, result)
    repeats(folders)
    if not args.holdout_series:
        ablation(bridge)
    return quality_code


def cycle(args, root, profile, stream):
    for stage in ("baseline", "diagnostics", "rubric"):
        if args.holdout_series and stage == "diagnostics":
            continue
        folder = root / stage
        cmd = [
            sys.executable,
            "-m",
            "harness",
            "run",
            "--provider",
            "openai",
            "--model",
            "luna",
            "--judge",
            "baseline" if stage == "baseline" else "rubric",
            "--out",
            str(folder),
        ]
        if args.holdout_series:
            cmd.append("--holdout")
        if stream:
            cmd.append("--stream")
        if args.phoenix:
            cmd.append("--phoenix")
        if stage != "baseline":
            cmd.extend(["--profile", profile])
            if args.rules:
                cmd.extend(["--rules", str(args.rules.resolve())])
        if args.resume:
            cmd.append("--resume-if-exists")
        if stage == "diagnostics":
            cmd.append("--diagnostics")
        if stage == "rubric":
            cmd.extend(["--baseline-run", str(root / "baseline")])
            if not args.holdout_series:
                cmd.extend(["--diagnostics-run", str(root / "diagnostics")])
        rc = subprocess.call(cmd, cwd=Path(__file__).resolve().parent)
        if rc:
            return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
