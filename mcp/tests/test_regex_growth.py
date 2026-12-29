"""No regular expression of the plugin takes far longer than its text is long (#569, #992).

The server also runs these modules, and the secret guard lets a command pass that it cannot
read in time. `tools/qa/regex_growth.py` reads every pattern and says how to fix a report.
"""

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[3]))

from tools.qa import regex_growth  # noqa: E402


def test_every_pattern_of_the_plugin_keeps_up_with_its_text():
    found = regex_growth.problems(sources=("plugins/durumari-mcp/src",))
    assert not found, "\n" + "\n".join(found)
