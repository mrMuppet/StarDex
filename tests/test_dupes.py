"""Duplicate detection: other recordings (unplugged, live, remix …) are no duplicates of the plain song."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "manager"))
import library  # noqa: E402


class VersionTag(unittest.TestCase):
    def test_other_recordings(self):
        for title, tag in (("Come As You Are (MTV Unplugged)", "unplugged"), ("Hier Kommt Alex (Unplugged)", "unplugged"),
                           ("Zum ersten Mal (Reprise)", "reprise"), ("Love & Hate (Live Session)", "live"),
                           ("Song - Live", "live"), ("Song (Akustik)", "acoustic"),
                           ("Prayer In C (Robin Schulz Remix)", "robinschulzremix")):
            self.assertEqual(library.version_tag(title), tag, title)

    def test_plain_titles(self):
        for title in ("Live Is Life", "Who Wants To Live Forever", "Zusammen (Album Version)", "Song (Radio Mix)",
                      "Salutation - The Vuvuzela Song", "Everybody (Backstreet's Back)"):
            self.assertEqual(library.version_tag(title), "", title)


if __name__ == "__main__":
    unittest.main()
