# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from app import i18n
from app.web.common import EPISODE_STATUS

ROOT = Path(__file__).resolve().parent.parent
CALL = re.compile(r"""(?<![A-Za-z0-9_])t\(\s*(['"])((?:(?!\1)[^\\]|\\.)*)\1""")
PLACEHOLDER = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def _used_messages() -> set[str]:
    used: set[str] = set()
    paths = list((ROOT / "app").glob("*.py")) + list((ROOT / "app" / "web").glob("*.py"))
    paths += list((ROOT / "app" / "templates").glob("*.html"))
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for match in CALL.finditer(text):
            quote = match.group(1)
            used.add(ast.literal_eval(quote + match.group(2) + quote))
    used.update(i18n.JS_MESSAGES)
    used.update(label for label, _ in EPISODE_STATUS.values())
    return used


def test_german_catalog():
    catalog = json.loads((ROOT / "app" / "locales" / "de.json").read_text(encoding="utf-8"))
    used = _used_messages()
    missing = sorted(used - set(catalog))
    assert missing == [], f"missing German translations: {missing}"
    for message in used:
        expected = set(PLACEHOLDER.findall(message))
        actual = set(PLACEHOLDER.findall(catalog[message]))
        assert expected == actual, f"placeholder mismatch for {message!r}"
    unused = sorted(set(catalog) - used)
    assert unused == [], f"unused German translations: {unused}"
