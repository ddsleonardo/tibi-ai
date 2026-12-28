"""The `tibiai` entry point: dispatch, delegation and exit codes."""

from __future__ import annotations

import importlib

import pytest

from tibiai import cli


def test_every_command_points_at_a_real_module():
    """A typo in the command table would only surface at run time otherwise."""
    for command, (module_path, description) in cli._COMMANDS.items():
        module = importlib.import_module(module_path)
        assert callable(module.main), f"{command} -> {module_path} has no main()"
        assert description, f"{command} has no help text"


def test_run_chains_the_stages_in_pipeline_order():
    ordered = [name for name in cli._PIPELINE if name != "calibrate"]
    assert [stage for stage, _ in cli._RUN_STAGES] == ordered


def test_run_stages_are_all_known_commands():
    for stage, _ in cli._RUN_STAGES:
        assert stage in cli._COMMANDS


def test_delegate_passes_argv_through_and_restores_it(monkeypatch):
    seen = {}

    def fake_main():
        import sys
        seen["argv"] = list(sys.argv)
        return 0

    monkeypatch.setitem(cli._COMMANDS, "fake", ("tibiai.paths", "fake command"))
    monkeypatch.setattr("tibiai.paths.main", fake_main, raising=False)

    import sys
    before = list(sys.argv)
    assert cli._delegate("fake", ["video.mp4", "--clean"]) == 0
    assert seen["argv"] == ["tibiai fake", "video.mp4", "--clean"]
    assert sys.argv == before


def test_delegate_reports_a_failing_stage_by_exit_code(monkeypatch):
    monkeypatch.setitem(cli._COMMANDS, "fake", ("tibiai.paths", "fake command"))
    monkeypatch.setattr("tibiai.paths.main", lambda: (_ for _ in ()).throw(SystemExit(3)),
                        raising=False)
    assert cli._delegate("fake", []) == 3


@pytest.fixture(autouse=True)
def _video_in_cwd(tmp_path, monkeypatch):
    """`tibiai run` refuses a video that does not exist."""
    (tmp_path / "video.mp4").touch()
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def calibrated(tmp_path, monkeypatch):
    """Make `tibiai run` see video.mp4 as already calibrated."""
    done = tmp_path / "calibration.json"
    done.touch()
    monkeypatch.setattr(cli, "calibration_path", lambda video: done)


def test_run_calibrates_an_uncalibrated_video_first(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(cli, "calibration_path", lambda video: tmp_path / "missing.json")
    monkeypatch.setattr(cli, "_delegate", lambda c, a: calls.append((c, a)) or 0)
    assert cli._cmd_run(["video.mp4"]) == 0
    assert calls[0] == ("calibrate", ["video.mp4", "--auto"])
    assert [c for c, _ in calls[1:]] == [s for s, _ in cli._RUN_STAGES]


def test_run_stops_at_the_first_failing_stage(calibrated, monkeypatch, capsys):
    calls = []

    def fake_delegate(command, argv):
        calls.append(command)
        return 1 if command == "crops" else 0

    monkeypatch.setattr(cli, "_delegate", fake_delegate)
    assert cli._cmd_run(["video.mp4"]) == 1
    assert calls == ["harvest", "crops"], "must not run stages after a failure"
    assert "crops" in capsys.readouterr().err


def test_run_can_resume_from_a_later_stage(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_delegate", lambda c, a: calls.append(c) or 0)
    assert cli._cmd_run(["video.mp4", "--from", "postprocess"]) == 0
    assert calls == ["postprocess", "damage", "loot"]


def test_run_reports_a_missing_video(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_delegate", lambda c, a: pytest.fail("no stage should run"))
    assert cli._cmd_run(["nope.mp4"]) == 1
    assert "Video not found: nope.mp4" in capsys.readouterr().err


@pytest.mark.parametrize("terminal", [True, False])
def test_run_prompts_only_in_a_terminal(monkeypatch, terminal):
    calls = {}
    monkeypatch.setattr("sys.stdin.isatty", lambda: terminal, raising=False)
    monkeypatch.setattr(cli, "_delegate", lambda c, a: calls.update({c: a}) or 0)
    assert cli._cmd_run(["video.mp4", "--from", "postprocess"]) == 0
    for stage in ("postprocess", "damage"):
        assert ("--non-interactive" in calls[stage]) is not terminal


def test_run_without_a_terminal_says_how_to_answer(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    monkeypatch.setattr(cli, "_delegate", lambda c, a: 2)
    assert cli._cmd_run(["video.mp4", "--from", "damage"]) == 2
    assert "tibiai run --from damage video.mp4" in capsys.readouterr().err


def test_help_and_version_exit_cleanly(capsys):
    assert cli.main(["--help"]) == 0
    assert "tibiai" in capsys.readouterr().out
    assert cli.main(["--version"]) == 0


def test_no_arguments_prints_help(capsys):
    assert cli.main([]) == 0
    assert "<command>" in capsys.readouterr().out


def test_unknown_command_fails_with_usage(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["nonsense"])
    assert exc.value.code == 2
    assert "unknown command" in capsys.readouterr().err
