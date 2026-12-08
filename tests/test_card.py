"""The dashboard card: what a tile shows, checked with node where it exists."""

from pathlib import Path
import shutil
import subprocess
import unittest

HERE = Path(__file__).parent


class CardDisplayTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_tile_shows_device_comfort_and_the_next_change(self):
        result = subprocess.run(
            ["node", str(HERE / "card_display.js")],
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
