"""
`tibiai` — one entry point for every stage, tool and the web UI.

Each subcommand delegates to the `main()` of the module that implements it,
with the remaining argv passed straight through, so

    tibiai harvest videos/hunt.mp4 --start 60 --clean

behaves exactly like running that stage's module directly. Modules are imported
lazily: `tibiai --help` stays fast because it never loads OpenCV or pandas.

`tibiai run` chains the full pipeline over one video and stops at the first
stage that fails.
"""

from __future__ import annotations

import argparse
import importlib
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path

from tibiai import __version__
from tibiai.paths import calibration_path

# Subcommand → (module path, one-line help). Order defines --help order and the
# order `tibiai run` executes stages in.
_PIPELINE: dict[str, tuple[str, str]] = {
    "calibrate":   ("tibiai.pipeline.calibrate",           "locate the chat regions and game windows in a video"),
    "harvest":     ("tibiai.pipeline.frame_harvesting",    "scan the video and save one crop per changed frame"),
    "crops":       ("tibiai.pipeline.overlap_crops",       "detect line overlap and cut canonical per-event crops"),
    "ocr":         ("tibiai.pipeline.run_ocr",             "OCR the crops into structured log JSON"),
    "postprocess": ("tibiai.pipeline.postprocess",         "classify log lines and resolve entity names"),
    "damage":      ("tibiai.pipeline.damage_summary",      "build the per-hit damage table (damage.csv)"),
    "loot":        ("tibiai.pipeline.loot_summary",        "build the loot table (loot.csv)"),
}

_EXTRAS: dict[str, tuple[str, str]] = {
    "proficiency":  ("tibiai.pipeline.extract_proficiency", "read the Weapon Proficiency window from a video"),
    "equipment":    ("tibiai.pipeline.extract_equipment",   "read worn items and imbuements from mid-video"),
    "learn-glyphs": ("tibiai.tools.learn_word_glyphs",      "discover new word glyphs from video frames"),
    "ocr-sample":   ("tibiai.tools.ocr_sample",             "OCR a handful of frames as a quick sanity check"),
    "enrich-items": ("tibiai.tools.enrich_items",           "add objectclass + proficiency data to data/items.json"),
    "fetch-spells": ("tibiai.core.tibiawiki",               "refresh data/spells.json from TibiaWiki"),
}

_COMMANDS = {**_PIPELINE, **_EXTRAS}

# Stages `tibiai run` chains, with the flags that stop them prompting. The flags
# apply only without a terminal: a party hunt has to ask which character is yours.
_RUN_STAGES: list[tuple[str, list[str]]] = [
    ("harvest",     []),
    ("crops",       []),
    ("ocr",         []),
    ("postprocess", ["--non-interactive"]),
    ("damage",      ["--non-interactive"]),
    ("loot",        []),
]


def _delegate(command: str, argv: Sequence[str]) -> int:
    """Run `command`'s module main() with `argv` as its arguments."""
    module_path, _ = _COMMANDS[command]
    module = importlib.import_module(module_path)
    saved = sys.argv
    sys.argv = [f"tibiai {command}", *argv]
    try:
        return module.main() or 0
    except SystemExit as exc:  # argparse errors and explicit sys.exit()
        return exc.code if isinstance(exc.code, int) else 1
    finally:
        sys.argv = saved


def _cmd_run(argv: Sequence[str]) -> int:
    """Chain every stage over one video, calibrating it first if needed."""
    parser = argparse.ArgumentParser(
        prog="tibiai run",
        description="Run the full pipeline on one video, calibrating it first if needed.",
    )
    parser.add_argument("video", help="path to the gameplay video")
    parser.add_argument("--from", dest="start_at", choices=[s for s, _ in _RUN_STAGES],
                        default="harvest", help="stage to start from (default: harvest)")
    args = parser.parse_args(list(argv))

    names  = [s for s, _ in _RUN_STAGES]
    stages = _RUN_STAGES[names.index(args.start_at):]
    if args.start_at == "harvest" and not Path(args.video).is_file():
        print(f"Video not found: {args.video}", file=sys.stderr)
        return 1
    if args.start_at == "harvest" and not calibration_path(args.video).exists():
        stages = [("calibrate", ["--auto"]), *stages]
    can_prompt = sys.stdin.isatty()
    for stage, extra in stages:
        if can_prompt:
            extra = [flag for flag in extra if flag != "--non-interactive"]
        print(f"\n=== tibiai {stage} ===", flush=True)
        code = _delegate(stage, [args.video, *extra])
        sys.stdout.flush()  # keep the messages below after the stage's own output
        if code == 2 and "--non-interactive" in extra:
            print(f"\nStage '{stage}' has a question for you. Run this in a terminal to answer it:\n"
                  f"  tibiai run --from {stage} {shlex.quote(args.video)}", file=sys.stderr)
            return code
        if code != 0:
            print(f"\nStage '{stage}' failed (exit {code}); stopping.", file=sys.stderr)
            return code
    return 0


def _cmd_serve(argv: Sequence[str]) -> int:
    """Start the FastAPI backend that serves the web UI."""
    parser = argparse.ArgumentParser(prog="tibiai serve", description="Run the web UI backend.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="restart on code changes")
    args = parser.parse_args(list(argv))

    try:
        import uvicorn
    except ModuleNotFoundError:
        print("The web UI needs the 'webui' extra:  uv sync --extra webui", file=sys.stderr)
        return 1

    # Watch the package only. By default uvicorn polls everything under the current
    # directory, and output/ alone is hundreds of thousands of files.
    uvicorn.run("tibiai.webui.main:app", host=args.host, port=args.port, reload=args.reload,
                reload_dirs=[str(Path(__file__).parent)] if args.reload else None)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tibiai",
        description="Turn Tibia gameplay footage into a structured combat log.",
        epilog=(
            "Typical first run:\n"
            "  tibiai run videos/hunt.mp4\n\n"
            "Every subcommand takes --help of its own."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"tibi-ai {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    sub.add_parser("run", help="run the whole pipeline on one video", add_help=False)
    for name, (_, description) in _COMMANDS.items():
        sub.add_parser(name, help=description, add_help=False)
    sub.add_parser("serve", help="start the web UI backend", add_help=False)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    parser = _build_parser()

    if not args or args[0] in ("-h", "--help", "--version"):
        try:
            parser.parse_args(args or ["--help"])
        except SystemExit as exc:  # argparse prints, then exits
            return exc.code if isinstance(exc.code, int) else 0
        return 0

    command, rest = args[0], args[1:]
    if command == "run":
        return _cmd_run(rest)
    if command == "serve":
        return _cmd_serve(rest)
    if command in _COMMANDS:
        return _delegate(command, rest)

    parser.error(f"unknown command: {command}")
    return 2  # unreachable; argparse exits


if __name__ == "__main__":
    raise SystemExit(main())
