"""OM-14 follow-up (OM-25 CI): every third-party module the kit tests use is installed where CI runs them.

CI's kit job ran `python3 -m unittest` with no packages, so tests that import yaml (OM-18 chaos matrix) or load
scripts that import cryptography (SH-08 signature vectors) failed with ModuleNotFoundError on #100 and above, while
passing on a laptop that had them system-wide. The kit tests now run through `make kit-test` (uv, pinned)."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github/workflows/kit-checks.yml").read_text()
MAKE = (ROOT / "Makefile").read_text()
PACKAGES = {"yaml": "pyyaml", "cryptography": "cryptography", "jsonschema": "jsonschema"}  # module -> distribution


def imported() -> set[str]:
    out = set()
    for p in [*(ROOT / "tests/kit").glob("*.py"), *(ROOT / "tests/security").glob("*.py"), *(ROOT / "scripts").glob("*.py")]:
        for m in re.finditer(r"^\s*(?:import|from)\s+([a-z_]+)", p.read_text(), re.M):
            if m.group(1) in PACKAGES:
                out.add(m.group(1))
    return out


class KitModules(unittest.TestCase):
    def test_OM_14_ci_runs_the_kit_tests_through_make_kit_test(self):
        self.assertRegex(WORKFLOW, r"run: make kit-test\b")
        self.assertNotRegex(WORKFLOW, r"python3 -m unittest discover -s tests/kit")

    def test_OM_14_kit_test_installs_every_third_party_module_the_kit_imports(self):
        line = re.search(r"^KIT_PY \?= (.*)$", MAKE, re.M)
        assert line is not None, "Makefile defines KIT_PY"
        self.assertIn("$(KIT_PY) -m unittest", MAKE)
        for module in sorted(imported()):
            self.assertRegex(line.group(1), rf"--with {PACKAGES[module]}==\d", module)


if __name__ == "__main__":
    unittest.main()
