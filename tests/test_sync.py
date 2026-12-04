import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync-php-windows.py"
spec = importlib.util.spec_from_file_location("sync_php_windows", SCRIPT)
mod = importlib.util.module_from_spec(spec)
import sys
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

HASH1 = "a" * 64
HASH2 = "b" * 64

def html_entry(version, variant, compiler, digest):
    nts = "nts-" if variant == "nts" else ""
    name = f"php-{version}-{nts}Win32-{compiler}-x64.zip"
    return (f'<section><a href="https://downloads.php.net/~windows/releases/{name}">Zip</a>'
            f'<span class="sha256">{digest}</span></section>')


class DiscoveryTests(unittest.TestCase):
    def test_supported_versions(self):
        data = {"8": {"supported_versions": ["8.5", "8.4", "8.5", "8.6"]}}
        self.assertEqual(mod.supported_series(data), ["8.4", "8.5", "8.6"])

    def test_reject_missing_versions(self):
        with self.assertRaises(ValueError):
            mod.supported_series({"8": {"supported_versions": []}})

    def test_parse_and_select_two_series(self):
        html = ("<html>" +
                html_entry("8.4.27", "nts", "vs17", HASH1) +
                html_entry("8.4.27", "ts", "vs17", HASH2) +
                html_entry("8.5.12", "nts", "vs18", HASH1) +
                html_entry("8.5.12", "ts", "vs18", HASH2) + "</html>")
        parser = mod.DownloadsParser()
        parser.feed(html)
        builds, missing = mod.select_builds(parser.entries, ["8.4", "8.5"])
        self.assertEqual(len(builds), 4)
        self.assertEqual(missing, [])
        self.assertEqual({b.branch for b in builds},
                         {"php-8.4.x-nts-x64", "php-8.4.x-ts-x64",
                          "php-8.5.x-nts-x64", "php-8.5.x-ts-x64"})

    def test_latest_patch(self):
        parser = mod.DownloadsParser()
        parser.feed(html_entry("8.5.9", "nts", "vs17", HASH1) +
                    html_entry("8.5.12", "nts", "vs17", HASH1) +
                    html_entry("8.5.12", "ts", "vs17", HASH2))
        builds, missing = mod.select_builds(parser.entries, ["8.5"])
        self.assertEqual(missing, [])
        self.assertTrue(all(b.version == "8.5.12" for b in builds))

    def test_missing_pair_not_published(self):
        parser = mod.DownloadsParser()
        parser.feed(html_entry("8.6.0", "nts", "vs18", HASH1))
        builds, missing = mod.select_builds(parser.entries, ["8.6"])
        self.assertEqual(builds, [])
        self.assertEqual(len(missing), 1)

    def test_mismatched_versions_fail(self):
        parser = mod.DownloadsParser()
        parser.feed(html_entry("8.5.12", "nts", "vs17", HASH1) +
                    html_entry("8.5.11", "ts", "vs17", HASH2))
        with self.assertRaises(ValueError):
            mod.select_builds(parser.entries, ["8.5"])

    def test_invalid_checksum_not_selected(self):
        parser = mod.DownloadsParser()
        parser.feed(html_entry("8.5.12", "nts", "vs17", "bad") +
                    html_entry("8.5.12", "ts", "vs17", HASH2))
        builds, missing = mod.select_builds(parser.entries, ["8.5"])
        self.assertEqual(builds, [])
        self.assertEqual(len(missing), 1)

    def test_duplicate_compiler_builds_rejected(self):
        parser = mod.DownloadsParser()
        parser.feed(html_entry("8.5.12", "nts", "vs17", HASH1) +
                    html_entry("8.5.12", "nts", "vs18", HASH2) +
                    html_entry("8.5.12", "ts", "vs17", HASH2))
        with self.assertRaises(ValueError):
            mod.select_builds(parser.entries, ["8.5"])


if __name__ == "__main__":
    unittest.main()
