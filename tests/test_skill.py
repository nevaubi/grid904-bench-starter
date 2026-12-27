from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from install_skill import install, SOURCE, TARGETS


class Installer(TestCase):
    def test_workspace_locations_and_preservation(self):
        with TemporaryDirectory() as work:
            for target, rel in TARGETS.items():
                path = install(target, work)
                self.assertEqual(path, Path(work).resolve() / rel / "grid904-practice/SKILL.md")
                self.assertEqual(path.read_bytes(), SOURCE.read_bytes())
                with self.assertRaises(FileExistsError):
                    install(target, work)

    def test_scoped_public_practice(self):
        content = SOURCE.read_text()
        self.assertIn("status is practice", content)
        self.assertIn("api/preview/", content)
        self.assertNotIn("/submit", content)
        self.assertNotIn("GRID904_KEY", content)
