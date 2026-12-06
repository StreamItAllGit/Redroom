"""Unit tests for container probing and tag extraction."""

import tempfile
import unittest
from pathlib import Path

from redroom.core.prober import Prober


class TestProber(unittest.TestCase):
    def setUp(self):
        self.prober = Prober()

    def test_extract_tags_from_name(self):
        # Movie edition tag
        fn = "Mortal Kombat (1995) - DVD (Original) {edition-DVD Widescreen}.mkv"
        ed, _disc, src = self.prober.extract_tags_from_name(fn)
        self.assertEqual(ed, "DVD Widescreen")
        self.assertEqual(src, "DVD")

        # Disc track identifier
        fn2 = "Doctor Who (2005) - DVD-B1.mkv"
        _ed2, disc2, src2 = self.prober.extract_tags_from_name(fn2)
        self.assertEqual(disc2, "DVD-B1")
        self.assertEqual(src2, "DVD")

        # Blu-ray detection
        fn3 = "Pacific Rim (2013) - BR (Original) {edition-BR}.mkv"
        ed3, _disc3, src3 = self.prober.extract_tags_from_name(fn3)
        self.assertEqual(ed3, "BR")
        self.assertEqual(src3, "BR")

    def test_file_lock_check_on_existing_file(self):
        # A file that exists and isn't locked should return False
        test_file = Path(__file__)
        self.assertFalse(self.prober.is_file_locked(test_file))

    def test_file_lock_check_on_nonexistent_file(self):
        # A file that doesn't exist should return True (locked/unavailable)
        with tempfile.TemporaryDirectory() as tmp:
            fake_file = Path(tmp) / "nonexistent_test_file_12345.mkv"
            self.assertTrue(self.prober.is_file_locked(fake_file))


if __name__ == "__main__":
    unittest.main()
