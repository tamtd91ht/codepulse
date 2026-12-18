"""Print each failed test of a JUnit XML report as a GitHub Actions error annotation.

CI job logs need admin rights to download; annotations are public, so a failure can be read
from the check run's annotations (`::error` lines, at most 50 are kept by GitHub)."""

import sys
import xml.etree.ElementTree as ET


def main(path: str) -> None:
    root = ET.parse(path).getroot()  # noqa: S314 - our own pytest report
    shown = 0
    for case in root.iter("testcase"):
        for kind in ("failure", "error"):
            node = case.find(kind)
            if node is None or shown >= 50:
                continue
            shown += 1
            name = f"{case.get('classname')}::{case.get('name')}"
            text = (node.get("message") or "") + "\n" + (node.text or "")[-1500:]
            body = text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
            print(f"::error title={kind} {name}::{body}")


if __name__ == "__main__":
    main(sys.argv[1])
