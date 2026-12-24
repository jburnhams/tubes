import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).parents[2]


def strata_python(text: str) -> str:
    found = re.search(r'"(strata-python\[db\][^"]*)"', text)
    assert found
    return found[1]


def test_the_regroup_script_asks_for_the_strata_python_the_app_needs():
    """The script has its own libraries (`uv run`) but imports the app's code, so an older strata-python fails only when the weekly job runs."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]["dependencies"]
    script = (ROOT / "scripts" / "regroup.py").read_text(encoding="utf8")
    assert strata_python(script) in project
