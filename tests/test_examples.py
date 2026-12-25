"""The examples, and the output shown in the README, are real."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def run(name):
    done = subprocess.run(
        [sys.executable, ROOT / "examples" / name], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def test_shop_search_matches_the_readme():
    output = run("shop_search.py")
    assert output.count("shop_search.py:") == 3
    assert output in (ROOT / "README.md").read_text(encoding="utf-8")


def test_in_a_test():
    assert "n = 104" in run("in_a_test.py")
