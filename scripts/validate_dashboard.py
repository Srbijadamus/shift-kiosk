"""Validate/extract the embedded dashboard without importing server.py or touching SQL."""
import argparse
import ast
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


class DashboardParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.script_parts = []
        self.in_script = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if "id" in attributes:
            self.ids.append(attributes["id"])
        if tag == "script":
            self.in_script = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False

    def handle_data(self, data):
        if self.in_script:
            self.script_parts.append(data)


def extract_dashboard(source):
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "DASHBOARD_HTML"
            for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("DASHBOARD_HTML not found")


def validate(output):
    source = (ROOT / "server" / "server.py").read_text(encoding="utf-8")
    html = extract_dashboard(source)
    parser = DashboardParser()
    parser.feed(html)
    duplicates = [key for key, count in Counter(parser.ids).items() if count > 1]
    assert not duplicates, f"Duplicate IDs: {duplicates}"
    for tab in ("live", "summary", "worked", "wic", "wicagents", "wicreport", "import", "audit"):
        assert f"tab-{tab}" in parser.ids
        assert f"tab-btn-{tab}" in parser.ids
    output.mkdir(parents=True, exist_ok=True)
    (output / "dashboard.html").write_text(html, encoding="utf-8")
    js = output / "dashboard.js"
    js.write_text("".join(parser.script_parts), encoding="utf-8")
    subprocess.run(["node", "--check", str(js)], check=True)
    print("Python AST, embedded JavaScript syntax, unique IDs and eight panels: OK")


if __name__ == "__main__":
    args_parser = argparse.ArgumentParser(description=__doc__)
    args_parser.add_argument("--output", type=Path, help="Keep HTML/JS for offline browser tests")
    args = args_parser.parse_args()
    if args.output:
        validate(args.output)
    else:
        with tempfile.TemporaryDirectory(prefix="shiftkiosk-ui-") as directory:
            validate(Path(directory))
