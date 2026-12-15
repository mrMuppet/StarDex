"""UltraStar -> SingStar metadata and file lookup (tools/us_to_ps4.py): genre, performer type, audio file.

  python -m unittest discover tests        converts and sends nothing; the file test uses a temporary folder
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools")]
import us_to_ps4 as us  # noqa: E402

AUDIO = (".mp3", ".ogg", ".m4a", ".wav", ".flac")


class Genre(unittest.TestCase):
    def test_official_genres_stay(self):
        for genre in us.SINGSTAR_GENRES:
            self.assertEqual(us.singstar_genre(genre), genre)
        self.assertEqual(us.singstar_genre("rock"), "Rock")
        self.assertEqual(us.singstar_genre("Pop "), "Pop")

    def test_free_text_is_mapped(self):
        cases = {"Hip-Hop": "Rap", "Deutschrap": "Rap", "Gangsta-Rap": "Rap", "R&B": "RnB", "Soul": "RnB",
                 "Indie Rock": "IndieAlt", "Grunge": "IndieAlt", "Metal": "Rock", "Blues Rock": "Rock", "Electro-Pop": "Pop",
                 "Schlager": "Pop", "Musical": "Soundtrack", "Pop, Rock, Soft Rock, Ballad": "Pop",
                 "Pop Rock, Folk Rock": "Rock", "Urban": "RnB", "Misc": "Other", "": "Pop"}
        for text, genre in cases.items():
            self.assertEqual(us.singstar_genre(text), genre, text)


class AudioFile(unittest.TestCase):
    def folder(self, *names):
        d = Path(tempfile.mkdtemp())
        for n in names:
            (d / n).write_bytes(b"x")
        return d

    def test_typographic_name_is_found(self):
        # read_txt() turns the tag into ASCII; the file keeps its typographic characters
        d = self.folder("Song – Can’t Stop [Instrumental].mp3", "Song – Can’t Stop [Vocals].mp3", "Song – Can’t Stop.mp3")
        tag = "Song – Can’t Stop.mp3".translate(us.TYPOGRAPHY)
        self.assertEqual(us.find_file(d, tag, AUDIO).name, "Song – Can’t Stop.mp3")

    def test_fallback_skips_separated_tracks(self):
        d = self.folder("A [Instrumental].mp3", "A [Vocals].mp3", "A song.mp3")
        self.assertEqual(us.find_file(d, "missing.mp3", AUDIO).name, "A song.mp3")
        d = self.folder("a_instr.mp3", "b_song.mp3")
        self.assertEqual(us.find_file(d, None, AUDIO, avoid=("a_instr.mp3",)).name, "b_song.mp3")

    def test_exact_name_wins(self):
        d = self.folder("A [Instrumental].mp3", "A.mp3")
        self.assertEqual(us.find_file(d, "A [Instrumental].mp3", AUDIO).name, "A [Instrumental].mp3")


if __name__ == "__main__":
    unittest.main()
