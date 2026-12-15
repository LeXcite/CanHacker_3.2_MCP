"""Extract a raw DBC from a GitHub-saved HTML page.

The user's ``vw_mqb_2010.dbc`` in the read-only archive is actually a
GitHub blob-view HTML page: every DBC line sits in a
``<td class="blob-code ...">`` cell with HTML-escaped content. This
script unwraps it and writes the clean DBC to the working data folder
(``D:\\Code\\CanHackerData\\dbc\\``) and the test fixtures.

Run:  python spikes/extract_dbc_from_html.py [source.dbc ...]
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DBC = Path(r"D:\Code\CanHackerData\dbc")
FIXTURES = REPO_ROOT / "tests" / "fixtures"
TD_RE = re.compile(
    r'<td id="LC\d+" class="blob-code[^"]*">(.*?)</td>', re.S)


def extract(source: Path) -> str:
    text = source.read_bytes().decode("utf-8")
    matches = TD_RE.findall(text)
    if not matches:
        raise ValueError(f"{source.name}: no blob-code cells -- "
                         "not a GitHub blob page?")
    lines = []
    for match in matches:
        content = html.unescape(match)
        if content == "\n":  # empty DBC line rendered as a newline cell
            content = ""
        lines.append(content)
    return "\r\n".join(lines)


def main() -> int:
    sources = [Path(a) for a in sys.argv[1:]] or [
        Path(r"D:\Base\Legion\Tuning\Can\Can Streams\vw_mqb_2010.dbc"),
    ]
    for source in sources:
        dbc = extract(source)
        DATA_DBC.mkdir(parents=True, exist_ok=True)
        FIXTURES.mkdir(parents=True, exist_ok=True)
        target_data = DATA_DBC / source.name
        target_fixture = FIXTURES / source.name
        target_data.write_bytes(dbc.encode("utf-8"))
        target_fixture.write_bytes(dbc.encode("utf-8"))
        print(f"{source.name}: {len(dbc)} chars -> "
              f"{target_data} + {target_fixture}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())