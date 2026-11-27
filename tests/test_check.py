import re
from pathlib import Path

import yaml

from call_companion.check import main, problems
from call_companion.spec import FlowSpec

GUIDE = (Path(__file__).parent.parent / "docs" / "flows.md").read_text()


def write_flow(tmp_path, data, folder="delivery"):
    path = tmp_path / folder
    path.mkdir()
    (path / "flow.yaml").write_text(yaml.safe_dump(data))
    return path


def readme_flow():
    blocks = re.findall(r"```yaml\n(.*?)```", GUIDE, re.S)
    return yaml.safe_load(blocks[0] + blocks[1])


def test_example_flows_and_readme_example_are_clean(tmp_path, capsys):
    assert main([]) == 0
    path = write_flow(tmp_path, readme_flow())
    assert main([str(path), "--context", "window"]) == 0
    out = capsys.readouterr().out
    assert "✓ delivery" in out and "8 AM to 12 PM" in out
    assert problems(FlowSpec.load(path), path) == ([], [])


def test_dead_ends_and_unreachable_pages_are_reported(tmp_path, capsys):
    data = readme_flow()
    data["pages"][1]["actions"][0].pop("next")  # notes no longer leads anywhere
    path = write_flow(tmp_path, data, folder="other")
    errors, warnings = problems(FlowSpec.load(path), path)
    assert any("dead end" in e for e in errors)
    assert any("no terminal page is reachable" in e for e in errors)
    assert any("can't be reached" in w for w in warnings)
    assert any("doesn't match flow id" in w for w in warnings)
    assert main([str(path)]) == 1


def test_load_errors_fail(tmp_path, capsys):
    data = readme_flow()
    data["start"] = "nowhere"
    assert main([str(write_flow(tmp_path, data))]) == 1
    assert "nowhere" in capsys.readouterr().out
