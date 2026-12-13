"""Regression cases for the template checker; no files in package/ are changed."""
import unittest
from unittest.mock import patch
import tomllib

import avalanche_mod as mod


class ManifestTests(unittest.TestCase):
    def errors(self, extra):
        text = ('[resource]\nname = "airwave"\nversion = "1.2.0"\napi = 2\n'
                'authors = ["MnkyArts"]\ntype = "map"\n' + extra)
        report = mod.Report()
        # Check the full manifest path, including the unknown-key guard.
        # Don't emit expected failures as GitHub Actions error annotations.
        with patch.object(mod, "load_toml", return_value=(tomllib.loads(text), text)), patch.object(report, "_say"):
            mod.check_manifest(report, [])
        return report.errors

    def test_succession(self):
        for field in ("", "replaces = []", 'replaces = ["airwave-lights"]',
                      'replaces = ["a","b","c","d","e","f","g","h"]'):
            with self.subTest(field=field):
                self.assertEqual(self.errors(field), 0)

    def test_invalid_replacements(self):
        for value in ('"old"', '[1]', '[["old"]]', '[""]', '["."]', '[".."]', '["ssx"]', '["ava"]',
                      '["airwave"]', '["old","old"]', '["bad/path"]', '["Old"]', '["' + 'a'*65 + '"]',
                      '["a","b","c","d","e","f","g","h","i"]'):
            with self.subTest(value=value):
                self.assertGreater(self.errors("replaces = " + value), 0)

    def test_unknown_keys_stay_errors(self):
        self.assertEqual(self.errors('replace = ["airwave-lights"]'), 1)


if __name__ == "__main__":
    unittest.main()
