from pathlib import Path

import yaml


def test_use_case_template_labels_the_standard_markdown_issue():
    root = Path(__file__).resolve().parents[1]
    path = root / ".github" / "ISSUE_TEMPLATE" / "user-case.md"
    _, front_matter, body = path.read_text(encoding="utf-8").split("---", 2)
    template = yaml.safe_load(front_matter)
    assert template["labels"] == "user-case"
    assert not template.get("title")
    assert not body.strip()
