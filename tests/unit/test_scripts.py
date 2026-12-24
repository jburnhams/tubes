import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).parents[2]


def strata_python(text: str) -> str:
    found = re.search(r'"(strata-python\[db\][^"]*)"', text)
    assert found
    return found[1]


def test_the_regroup_script_allows_the_strata_python_the_app_is_on():
    """The script has its own libraries (`uv run`, which takes the newest its range allows) but imports the app's code, so a range capped below
    the app's fails only when the weekly job runs. A raised lower bound alone (Dependabot) changes nothing."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]["dependencies"]
    script = (ROOT / "scripts" / "regroup.py").read_text(encoding="utf8")
    cap = strata_python(script).rsplit(",", 1)[1]
    assert cap.startswith("<") and any(d.startswith("strata-python[db]") and d.endswith("," + cap) for d in project)
