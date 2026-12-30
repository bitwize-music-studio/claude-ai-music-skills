"""Setup and ``make`` must build the venv with a Python the pins install on.

The scipy and numpy pins have wheels for Python 3.11 to 3.14. When Homebrew moved
``python3`` past that, a plain ``python3 -m venv`` gave a venv that pip could not
fill. Both places now take the first supported version they find. These tests run
the skill's own install block and the Makefile's own rule against stand-in Pythons.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RANGE = "(3, 11) <= sys.version_info[:2] <= (3, 14)"

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(sys.platform == "win32", reason="the block and make are for macOS, Linux and WSL"),
]


@pytest.fixture
def pythons(tmp_path):
    """Return a function that fills a PATH folder with stand-ins: name → version."""
    folder = tmp_path / "bin"
    folder.mkdir()

    def install(versions: dict[str, tuple[int, int]]) -> Path:
        for name, (major, minor) in versions.items():
            stand_in = folder / name
            # `-c` really runs, seeing the stand-in's version. `-m venv [--clear] DIR` makes
            # a venv whose python3 writes down how it was called.
            stand_in.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = -c ]; then\n'
                f'  exec "{sys.executable}" -c "import sys; sys.version_info = ({major}, {minor}, 0)\n$2"\n'
                "fi\n"
                'for dir in "$@"; do :; done\n'
                '/bin/mkdir -p "$dir/bin"\n'
                f'echo {name} > "$dir/made-by"\n'
                'printf \'#!/bin/sh\\necho "$@" >> "%s/calls"\\n\' "$dir" > "$dir/bin/python3"\n'
                '/bin/chmod +x "$dir/bin/python3"\n',
                encoding="utf-8",
            )
            stand_in.chmod(0o755)
        return folder

    return install


CASES = [
    pytest.param({"python3": (3, 12), "python3.14": (3, 14)}, "python3", id="python3-supported"),
    pytest.param({"python3": (3, 15), "python3.12": (3, 12), "python3.14": (3, 14)}, "python3.14", id="python3-too-new"),
    pytest.param({"python3": (3, 9), "python3.11": (3, 11)}, "python3.11", id="python3-too-old"),
    pytest.param({"python3.13": (3, 13)}, "python3.13", id="no-python3"),
    pytest.param({"python3": (3, 15)}, None, id="only-too-new"),
]


def _install_block() -> str:
    skill = (PROJECT_ROOT / "skills/setup/SKILL.md").read_text(encoding="utf-8")
    section = skill.split("**macOS, Linux, and WSL**", 1)[1]
    match = re.search(r"```bash\n(.*?)```", section, re.S)
    assert match
    return match.group(1)


def _run_block(shell: str, home: Path, path: Path) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(home), "PATH": str(path), "CLAUDE_PLUGIN_ROOT": "/plugin root"}
    return subprocess.run([shell, "-c", _install_block()], env=env, capture_output=True, encoding="utf-8", check=False)


@pytest.mark.parametrize("shell", ["/bin/sh", "/bin/bash", "/bin/zsh"])
@pytest.mark.parametrize(("installed", "expected"), CASES)
def test_setup_builds_the_venv_with_a_supported_python(tmp_path, pythons, shell, installed, expected):
    if not os.path.exists(shell):
        pytest.skip(f"no {shell} here")
    result = _run_block(shell, tmp_path, pythons(installed))
    venv = tmp_path / ".bitwize-music/venv"
    assert result.stderr == ""
    if expected is None:
        assert not venv.exists()
        assert "Python 3.11 to 3.14" in result.stdout
        return
    assert (venv / "made-by").read_text(encoding="utf-8").strip() == expected
    assert (venv / "calls").read_text(encoding="utf-8").splitlines() == [
        "-m pip install -r /plugin root/requirements.txt",
        "-m playwright install chromium",
    ]


def test_setup_keeps_an_existing_venv(tmp_path, pythons):
    path = pythons({"python3": (3, 14)})
    _run_block("/bin/sh", tmp_path, path)
    venv = tmp_path / ".bitwize-music/venv"
    (venv / "made-by").write_text("the user", encoding="utf-8")
    _run_block("/bin/sh", tmp_path, path)
    assert (venv / "made-by").read_text(encoding="utf-8") == "the user"
    assert len((venv / "calls").read_text(encoding="utf-8").splitlines()) == 4


@pytest.mark.parametrize(("installed", "expected"), CASES)
def test_make_builds_the_venv_with_a_supported_python(tmp_path, pythons, installed, expected):
    make = shutil.which("make")
    if make is None:
        pytest.skip("no make here")
    # Rewritten with LF: the nightly WSL2 suite runs on a CRLF checkout.
    makefile = tmp_path / "Makefile"
    makefile.write_text((PROJECT_ROOT / "Makefile").read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    for name in ("requirements.txt", "requirements-test.txt"):
        (tmp_path / name).touch()
    venv = tmp_path / ".venv"
    venv.mkdir()
    (venv / "still-here").touch()

    path = pythons(installed)
    (path / "touch").symlink_to(shutil.which("touch") or "/usr/bin/touch")
    # The rule runs .venv/bin/python; the stand-in venv only has python3.
    result = subprocess.run(
        [make, "venv", "PYTHON=.venv/bin/python3"],
        cwd=tmp_path, env={"PATH": str(path)}, capture_output=True, encoding="utf-8", check=False,
    )
    if expected is None:
        assert result.returncode != 0
        assert "No Python 3.11 to 3.14 found" in result.stdout
        assert not (venv / "made-by").exists() and (venv / "still-here").exists()
        return
    assert result.returncode == 0, result.stderr
    assert (venv / "made-by").read_text(encoding="utf-8").strip() == expected
    major, minor = installed[expected]
    assert (venv / f".built-with-python{major}.{minor}").exists()


@pytest.mark.parametrize("source", ["Makefile", "skills/setup/SKILL.md"])
def test_both_places_use_the_same_range(source):
    assert (PROJECT_ROOT / source).read_text(encoding="utf-8").count(RANGE) == 1
