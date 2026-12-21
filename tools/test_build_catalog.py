# SPDX-FileCopyrightText: 2026 RepoShelf contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of build_catalog.py. Run from the repository root: python -m unittest discover -s tools"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build_catalog as bc  # noqa: E402

CATEGORIES = {"games", "system", "productivity", "other"}
ROCKET = "\U0001F680"  # one code point, two UTF-16 code units
# One code point of every forbidden category: Cc, Cf (bidi override, zero-width space, isolate, soft hyphen, BOM),
# Cs, Co, Cn, Zl, Zp - plus C1 control and DEL.
UNSAFE = ("\u202e", "\u200b", "\u2066", "\u00ad", "\ufeff", "\u0085", "\u007f", "\u0000", "\ud800", "\ue000",
          "\U000e0001", "\U0010ffff", "\u0378", "\u2028", "\u2029", "\n", "\t")


def entry(**overrides):
    base = {
        "id": "demo-app",
        "name": "Demo App",
        "source": {"provider": "github", "repository": "owner/demo", "repositoryId": 42},
        "summary": {"en": "A small demo app.", "hu": "Egy kis példa alkalmazás."},
        "keywords": ["demo", "példa"],
        "category": "system",
    }
    base.update(overrides)
    return base


def full_entry(**overrides):
    return entry(**{
        "assetFilter": r"^demo-[0-9.]+-win-x64\.zip$",
        "installType": "portable",
        "executable": "bin/Demo.exe",
        "signers": [{"cn": "Demo Developer", "o": "Demo Ltd."}, {"cn": "Demo Developer"}],
        "signingCertSha256": ["a" * 64, "b" * 64],
        **overrides,
    })


def errors(value, filename="demo-app.json", built=False):
    return bc.validate_entry(value, filename, CATEGORIES, built=built)


class ValidateEntryTest(unittest.TestCase):
    def test_valid_entries(self):
        self.assertEqual([], errors(entry()))
        self.assertEqual([], errors(full_entry()))
        minimal = {"id": "demo-app", "name": "Demo", "source": {"provider": "github", "repository": "o/demo"}, "category": "other"}
        self.assertEqual([], errors(minimal))

    def test_each_rule(self):
        cases = {
            "id": entry(id="Bad ID"),
            "file name": entry(id="other-id"),
            "name": entry(name=""),
            "provider": entry(source={"provider": "gitlab", "repository": "owner/demo"}),
            "repository": entry(source={"provider": "github", "repository": "../etc/passwd"}),
            "repositoryId": entry(source={"provider": "github", "repository": "owner/demo", "repositoryId": True}),
            "summary": entry(summary={"en": ""}),
            "keywords": entry(keywords=["x" * 41]),
            "category": entry(category="quantum"),
            "assetFilter": entry(assetFilter="([unclosed"),
            "installType": entry(installType="zip"),
            "executable": entry(executable="../evil.exe"),
            "signers": entry(signers=[]),
            "signingCertSha256": entry(signingCertSha256=["ABC"]),
            "unknown field": entry(description="does not belong in the catalog"),
            "unknown source field": entry(source={"provider": "github", "repository": "owner/demo", "url": "x"}),
        }
        for label, value in cases.items():
            with self.subTest(label):
                filename = "demo-app.json" if label != "id" else "other-id.json"
                self.assertTrue(errors(value, filename), f"must be rejected: {label}")

    def test_android_only_fields_are_unknown_here(self):
        for field, value in (("packageName", "com.example.app"), ("minVersionCode", 3)):
            with self.subTest(field):
                self.assertIn("unknown field", "\n".join(errors(entry(**{field: value}))))

    def test_wrong_types_do_not_crash(self):
        for field in ("category", "installType", "summary", "keywords", "signers", "signingCertSha256", "executable", "name"):
            for value in ([], {}, None, 1, True, ["x"]):
                if field == "keywords" and value in ([], ["x"]):
                    continue  # a valid keyword list
                with self.subTest(field=field, value=value):
                    self.assertTrue(errors(entry(**{field: value})))
        self.assertTrue(errors(entry(source={"provider": ["github"], "repository": "o/d"})))
        self.assertEqual(["the entry is not a JSON object"], errors(["not", "an", "object"]))

    def test_unpaired_surrogate_anywhere_is_rejected(self):
        self.assertTrue(errors(entry(installType="portable", executable="app\ud800.exe")))


class IdTest(unittest.TestCase):
    def test_windows_reserved_ids(self):
        for reserved in ("con", "prn", "aux", "nul", "com0", "com1", "com9", "lpt0", "lpt9", "aux.app", "nul.x.y", "com0.tool"):
            with self.subTest(reserved):
                self.assertTrue(errors(entry(id=reserved), f"{reserved}.json"))
        for allowed in ("console", "com10", "lpt", "com", "conx", "my-aux", "x.con"):
            with self.subTest(allowed):
                self.assertEqual([], errors(entry(id=allowed), f"{allowed}.json"))

    def test_trailing_dot_is_rejected(self):
        # Windows drops a trailing dot from folder names ("ab." and "ab" would share a folder).
        for bad in ("ab.", "app.x."):
            with self.subTest(bad):
                self.assertTrue(errors(entry(id=bad), f"{bad}.json"))
        self.assertEqual([], errors(entry(id="a.b"), "a.b.json"))

    def test_id_format(self):
        for bad in ("a", "-app", ".app", "_app", "App", "app app", "app/x", "a" * 65, "appé"):
            with self.subTest(bad):
                self.assertTrue(errors(entry(id=bad), f"{bad}.json"))
        self.assertEqual([], errors(entry(id="a" * 64), f"{'a' * 64}.json"))


class RepositoryTest(unittest.TestCase):
    def repo(self, repository, **extra):
        return errors(entry(source={"provider": "github", "repository": repository, **extra}))

    def test_owner_rules(self):
        self.assertEqual([], self.repo("a" * 39 + "/x"))
        self.assertEqual([], self.repo("a-b-c/x"))
        self.assertEqual([], self.repo("A1/x"))
        for bad in ("a" * 40 + "/x", "a--b/x", "ab-/x", "-ab/x", "a_b/x", "a.b/x", "/x", "ab"):
            with self.subTest(bad):
                self.assertTrue(self.repo(bad))

    def test_name_rules(self):
        for good in ("o/.github", "o/a.b_c-d", "o/" + "n" * 100, "o/..."):
            with self.subTest(good):
                self.assertEqual([], self.repo(good))
        for bad in ("o/.", "o/..", "o/" + "n" * 101, "o/a b", "o/a/b", "o/x.git", "o/X.GIT", "https://github.com/o/x", "o/"):
            with self.subTest(bad):
                self.assertTrue(self.repo(bad))

    def test_repository_id_rules(self):
        self.assertEqual([], self.repo("o/x", repositoryId=1))
        self.assertEqual([], self.repo("o/x", repositoryId=1 << 53))
        for bad in (0, -1, (1 << 53) + 1, 1.0, "42", True, None):
            with self.subTest(bad):
                self.assertTrue(self.repo("o/x", repositoryId=bad))


class SafeTextTest(unittest.TestCase):
    """Safe text (docs/SCHEMA.md): name, summary values, keywords, signers[].cn and signers[].o."""

    def placements(self, text):
        return {
            "name": entry(name=text),
            "summary": entry(summary={"en": text}),
            "keyword": entry(keywords=[text]),
            "cn": entry(signers=[{"cn": text}]),
            "o": entry(signers=[{"cn": "Developer", "o": text}]),
        }

    def test_forbidden_code_points_are_rejected_everywhere(self):
        for hidden in UNSAFE:
            for label, value in self.placements(f"Signal{hidden}x").items():
                with self.subTest(code_point=repr(hidden), field=label):
                    self.assertTrue(errors(value))

    def test_leading_and_trailing_white_space_is_rejected(self):
        for text in (" Signal", "Signal ", "\u00a0Signal", "Signal\u3000", " ", "\u2003"):
            for label, value in self.placements(text).items():
                with self.subTest(text=repr(text), field=label):
                    self.assertTrue(errors(value))

    def test_ordinary_text_is_accepted(self):
        for text in ("Térkép – offline (béta) " + ROCKET, "日本語", "NOTEPAD++", "Ügyfél Kft.", "a  b", "e\u0301"):
            for label, value in self.placements(text).items():
                with self.subTest(text=text, field=label):
                    self.assertEqual([], errors(value))


class LengthTest(unittest.TestCase):
    """Lengths are counted in UTF-16 code units, like the client does."""

    def test_utf16_length(self):
        self.assertEqual(2, bc.utf16_length(ROCKET))
        self.assertEqual(3, bc.utf16_length("aé" + "\u0301"))

    def test_limits(self):
        cases = [
            (lambda t: entry(name=t), 100),
            (lambda t: entry(summary={"en": t}), 200),
            (lambda t: entry(keywords=[t]), 40),
            (lambda t: entry(signers=[{"cn": t}]), 200),
            (lambda t: entry(signers=[{"cn": "x", "o": t}]), 200),
        ]
        for make, limit in cases:
            with self.subTest(limit=limit, sample=str(make("x"))[:60]):
                self.assertEqual([], errors(make("x" * limit)))
                self.assertTrue(errors(make("x" * (limit + 1))))
                self.assertEqual([], errors(make(ROCKET * (limit // 2))))
                self.assertTrue(errors(make(ROCKET * (limit // 2) + "x")), "the client sees one unit too many")
                self.assertTrue(errors(make("")))


class SummaryTest(unittest.TestCase):
    def test_language_keys(self):
        for key in ("en", "hu", "pt-BR", "zh-TW"):
            with self.subTest(key):
                self.assertEqual([], errors(entry(summary={key: "Text."})))
        for key in ("EN", "en-us", "eng", "e", "en_US", "pt-br", "en-", "", "zh-Hant", "1a"):
            with self.subTest(key):
                self.assertTrue(errors(entry(summary={key: "Text."})))

    def test_number_of_languages(self):
        ten = {f"{a}{b}": "Text." for a, b in zip("abcdefghij", "abcdefghij")}
        self.assertEqual([], errors(entry(summary=ten)))
        self.assertTrue(errors(entry(summary=dict(ten, kk="Text."))))
        self.assertTrue(errors(entry(summary={})))

    def test_values(self):
        for value in (None, 1, ["Text"], {"x": "y"}, ""):
            with self.subTest(value=value):
                self.assertTrue(errors(entry(summary={"en": value})))

    def test_summary_is_optional(self):
        value = entry()
        del value["summary"]
        self.assertEqual([], errors(value))


class KeywordTest(unittest.TestCase):
    def test_count_and_type(self):
        self.assertEqual([], errors(entry(keywords=[f"k{i}" for i in range(30)])))
        self.assertTrue(errors(entry(keywords=[f"k{i}" for i in range(31)])))
        self.assertEqual([], errors(entry(keywords=[])))
        self.assertTrue(errors(entry(keywords="demo")))
        self.assertTrue(errors(entry(keywords=[1])))

    def test_duplicates_are_case_insensitive(self):
        for pair in (["Foo", "foo"], ["foo", "foo"], ["ÁRVÍZTŰRŐ", "árvíztűrő"], ["Straße", "STRASSE"], ["ı", "I"],
                     ["é", "e\u0301"], ["ΣΊΣΥΦΟΣ", "σίσυφος"]):
            with self.subTest(pair):
                self.assertIn("duplicate keyword", "\n".join(errors(entry(keywords=pair))))
        # Accents are not case: these are different keywords.
        self.assertEqual([], errors(entry(keywords=["szövegszerkesztő", "szovegszerkeszto", "editor"])))


class InstallTypeTest(unittest.TestCase):
    def test_values(self):
        for value in bc.INSTALL_TYPES:
            with self.subTest(value):
                self.assertEqual([], errors(entry(installType=value)))
        for value in ("zip", "MSI", "Portable", "appx", "", None, 1, ["msi"]):
            with self.subTest(value=value):
                self.assertTrue(errors(entry(installType=value)))


class ExecutableTest(unittest.TestCase):
    GOOD = ["app.exe", "App.EXE", "x.Exe", "bin/app.exe", "My App/My App.exe", "notepad++.exe", "a/b/c/d.exe",
            " lead.exe", "ünnep/Ünnep.exe", "dir.v2/app.exe", "e" * 196 + ".exe"]
    BAD = ["", "/app.exe", "app.exe/", "bin//app.exe", "../app.exe", "./app.exe", "bin/../app.exe",
           "bin\\app.exe", "..\\app.exe", "C:/app.exe", "C:app.exe", "app.com", "app", "app.exe.", "app.exe ",
           "app.ex", "exe", "bin./app.exe", "bin /app.exe", "./", 'a"b.exe', "a<b.exe", "a>b.exe", "a|b.exe",
           "a?.exe", "a*.exe", "a:b.exe", "a\x01.exe", "a\tb.exe", "a\nb.exe", "\x1f.exe", "e" * 197 + ".exe",
           "//server/share/app.exe", "app.exe\n"]

    def test_paths(self):
        for path in self.GOOD:
            with self.subTest(path):
                self.assertIsNone(bc.executable_problem(path))
                self.assertEqual([], errors(entry(executable=path)))
        for path in self.BAD:
            with self.subTest(path):
                self.assertIsNotNone(bc.executable_problem(path))
                self.assertTrue(errors(entry(executable=path)))
        for value in (None, 1, ["app.exe"], {"path": "app.exe"}):
            with self.subTest(value=value):
                self.assertTrue(errors(entry(executable=value)))

    def test_length_is_counted_in_utf16_units(self):
        self.assertIsNone(bc.executable_problem(ROCKET * 98 + ".exe"))
        self.assertIsNotNone(bc.executable_problem(ROCKET * 98 + "x.exe"))

    def test_only_with_portable_or_absent_install_type(self):
        self.assertEqual([], errors(entry(executable="app.exe")))
        self.assertEqual([], errors(entry(executable="app.exe", installType="portable")))
        for install_type in ("msix", "msi", "exe"):
            with self.subTest(install_type):
                self.assertEqual([], errors(entry(installType=install_type)))
                self.assertIn("only allowed when installType", "\n".join(errors(entry(executable="app.exe", installType=install_type))))


class SignersTest(unittest.TestCase):
    def test_valid_signers(self):
        for signers in ([{"cn": "X"}], [{"cn": "X", "o": "Y"}], [{"cn": "X"}, {"cn": "X", "o": "Y"}],
                        [{"cn": f"S{i}"} for i in range(10)], [{"o": "Y", "cn": "X"}]):
            with self.subTest(signers):
                self.assertEqual([], errors(entry(signers=signers)))

    def test_invalid_signers(self):
        cases = {
            "empty list": [],
            "eleven": [{"cn": f"S{i}"} for i in range(11)],
            "not a list": {"cn": "X"},
            "item not an object": ["CN=X"],
            "missing cn": [{"o": "Y"}],
            "empty cn": [{"cn": ""}],
            "cn not a string": [{"cn": 1}],
            "o null": [{"cn": "X", "o": None}],
            "o empty": [{"cn": "X", "o": ""}],
            "unknown key": [{"cn": "X", "ou": "Z"}],
            "duplicate": [{"cn": "X", "o": "Y"}, {"cn": "X", "o": "Y"}],
            "duplicate without o": [{"cn": "X"}, {"cn": "X"}],
        }
        for label, signers in cases.items():
            with self.subTest(label):
                self.assertTrue(errors(entry(signers=signers)))

    def test_signers_are_compared_exactly(self):
        # The client compares CN and O exactly, so differently written values are different signers.
        self.assertEqual([], errors(entry(signers=[{"cn": "Example"}, {"cn": "EXAMPLE"}])))


class SigningCertTest(unittest.TestCase):
    def test_rules(self):
        self.assertEqual([], errors(entry(signingCertSha256=["a" * 64])))
        self.assertEqual([], errors(entry(signingCertSha256=[f"{i:064x}" for i in range(10)])))
        for label, value in {
            "empty": [], "eleven": [f"{i:064x}" for i in range(11)], "upper-case": ["A" * 64], "short": ["a" * 63],
            "duplicate": ["a" * 64, "a" * 64], "colons": [":".join(["aa"] * 32)], "not a list": "a" * 64,
        }.items():
            with self.subTest(label):
                self.assertTrue(errors(entry(signingCertSha256=value)))


class RepoMixin:
    """A minimal catalog repository in a temporary folder."""

    def make_repo(self, entries: dict[str, dict]) -> pathlib.Path:
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "apps").mkdir()
        (root / "categories.json").write_text(json.dumps({"categories": sorted(CATEGORIES)}), encoding="utf-8")
        for name, value in entries.items():
            (root / "apps" / name).write_text(json.dumps(value), encoding="utf-8")
        return root

    def run_main(self, *args) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return bc.main(list(args))


class BuildTest(RepoMixin, unittest.TestCase):
    def test_build_is_sorted_deterministic_and_marked_windows(self):
        root = self.make_repo({
            "b-app.json": entry(id="b-app", source={"provider": "github", "repository": "o/b"}),
            "a-app.json": full_entry(id="a-app", source={"provider": "github", "repository": "o/a"}),
        })
        entries = bc.load_entries(root)
        when = dt.datetime(2026, 12, 21, tzinfo=dt.timezone.utc)
        first = bc.serialize(bc.build(entries, 3, when, 90))
        second = bc.serialize(bc.build(entries, 3, when, 90))
        self.assertEqual(first, second)
        data = json.loads(first)
        self.assertEqual(list(bc.CATALOG_KEYS), list(data))
        self.assertEqual("windows", data["platform"])
        self.assertEqual(["a-app", "b-app"], [a["id"] for a in data["apps"]])
        self.assertEqual("2026-12-21T00:00:00Z", data["generatedAt"])
        self.assertEqual("2027-03-21T00:00:00Z", data["expiresAt"])
        self.assertTrue(first.endswith(b"\n") and b"\r" not in first and not first.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b'\n  "platform": "windows",\n', first)

    def test_duplicate_repository_is_rejected(self):
        root = self.make_repo({
            "a-app.json": entry(id="a-app", source={"provider": "github", "repository": "Owner/Same"}),
            "b-app.json": entry(id="b-app", source={"provider": "github", "repository": "owner/same"}),
        })
        with self.assertRaises(bc.CatalogError):
            bc.load_entries(root)

    def test_serial_must_increase(self):
        root = self.make_repo({"demo-app.json": entry()})
        self.assertEqual(0, self.run_main("--root", str(root), "--serial", "2"))
        self.assertEqual(1, self.run_main("--root", str(root), "--serial", "2"))
        self.assertEqual(0, self.run_main("--root", str(root), "--serial", "3"))

    def test_check_writes_nothing(self):
        root = self.make_repo({"demo-app.json": entry()})
        self.assertEqual(0, self.run_main("--root", str(root), "--check"))
        self.assertFalse((root / "dist").exists())
        self.assertEqual(1, self.run_main("--root", str(root)), "--serial is required to build")

    def test_unreadable_previous_catalog_stops_the_build(self):
        root = self.make_repo({"demo-app.json": entry()})
        out = root / "dist" / "v1" / "catalog.json"
        out.parent.mkdir(parents=True)
        for content in ("{broken", '{"catalogSerial": "7"}', "[]"):
            with self.subTest(content):
                out.write_text(content, encoding="utf-8")
                self.assertEqual(1, self.run_main("--root", str(root), "--serial", "8"))
                self.assertEqual(content, out.read_text(encoding="utf-8"))

    def test_real_catalog_entries_are_valid(self):
        root = pathlib.Path(__file__).resolve().parent.parent
        # The real catalog cannot be empty (the client rejects an empty one); every entry is valid.
        self.assertGreaterEqual(len(bc.load_entries(root)), 1)


class ClientConformanceTest(unittest.TestCase):
    """The validator must never be more permissive than the client."""

    def test_trailing_newline_is_not_hidden_by_dollar_anchors(self):
        # Python's `$` with `match` would accept a final newline; the client expects a full match.
        self.assertTrue(errors(entry(source={"provider": "github", "repository": "owner/demo\n"})))
        self.assertTrue(errors(entry(source={"provider": "github", "repository": "owner\n/demo"})))
        self.assertTrue(errors(entry(signingCertSha256=["a" * 64 + "\n"])))
        self.assertTrue(errors(entry(summary={"en\n": "Text."})))
        self.assertTrue(errors(entry(id="demo-app\n"), "demo-app\n.json"))

    def test_strict_json(self):
        for text in ('{"a": NaN}', '{"a": Infinity}', '{"a": -Infinity}', '{"a": 1, "a": 2}', '{"a": {"b": 1, "b": 1}}'):
            with self.subTest(text):
                with self.assertRaises(ValueError):
                    bc.parse_json(text)

    def test_times(self):
        self.assertIsNotNone(bc.parse_time("2026-12-21T00:00:00Z"))
        for bad in ("2026-1-5T0:0:0Z", "2026-12-21T00:00:00", "2026-12-21 00:00:00Z", "2026-12-21T00:00:00+00:00",
                    "2026-13-01T00:00:00Z", "２０２６-12-21T00:00:00Z", None, 20261221):
            with self.subTest(bad):
                self.assertIsNone(bc.parse_time(bad))


class AssetFilterTest(unittest.TestCase):
    """The same bounded-running-time subset as in the client (AssetFilterSyntax) and in the Android catalog."""

    ACCEPTED = [
        r"^KeePassDX-.*-libre\.apk$",
        r"^app-release-universal\.apk$",
        r"^(?!.*fdroid).*\.apk$",
        r"^cardduel-.*\.apk$",
        r"^NewPipe_v[0-9.]+\.apk$",
        r"^app-(arm64-v8a|armeabi-v7a|x86_64|x86|universal)-release\.apk$",
        r"arm64.*release",
        r"^[A-Za-z]+-[0-9.]+-release\.apk$",
        r"^app-\d\d?\.\d\d?-release\.apk$",
        r"^app[-_]?(?:foss|libre)\.apk$",
        r"^[^-]+-[\w.]+\.apk$",
        r"^npp\.[0-9.]+\.portable\.(?:x64|arm64)\.zip$",
        r"^YTDLPStudio-[0-9.]+-Windows-x64-portable\.zip$",
        r"^(?!.*debug)app-[0-9.]+-win64\.msi$",
    ]
    REJECTED = [
        r"(a+)+$", r"^(app-?)+release\.apk$", r"^(a|a)*$", r"^(.*a){10}$", r"^a{1,50}$", r"^(a)\1$", r"(?<=a)b",
        r"(?<name>a)", r"(?P<name>a)", r"(?i)abc", r"(?>a+)b", r"^.*?a$", r"^.*+a$", r"^a**$", r"^[a[b]]$",
        r"^[a-z&&[^b]]$", r"^\p{L}+$", r"^\x41$", r"^.*a.*b.*c$", r"^app-\d+\.\d+\.\d+-release\.apk$",
        r"^app(?:-foss)?\.apk$", r".*a.*b", r"^a|.*b.*c$", "^" + "a?" * 23 + "$", "^(" + "a|" * 23 + "b)$",
        "^abc(", "^abc)", "^[abc$", "^abc\\", "*abc", "^(*a)$", "", "a" * 201, "^a\x00b$", "^térkép\\.apk$",
    ]

    def test_usual_patterns_are_accepted(self):
        for pattern in self.ACCEPTED:
            with self.subTest(pattern):
                self.assertIsNone(bc.asset_filter_violation(pattern))
                self.assertEqual([], errors(entry(assetFilter=pattern)))

    def test_unbounded_patterns_are_rejected(self):
        for pattern in self.REJECTED:
            with self.subTest(pattern):
                self.assertIsNotNone(bc.asset_filter_violation(pattern))
                self.assertTrue(errors(entry(assetFilter=pattern)))

    def test_real_catalog_filters_are_within_the_subset(self):
        root = pathlib.Path(__file__).resolve().parent.parent
        for pattern in [e["assetFilter"] for e in bc.load_entries(root) if "assetFilter" in e]:
            self.assertIsNone(bc.asset_filter_violation(pattern), pattern)


class HardeningTest(RepoMixin, unittest.TestCase):
    """Limits and inputs that could mislead the reviewer."""

    def test_duplicate_json_keys_are_rejected(self):
        root = self.make_repo({})
        # The reviewer would read the first `source`, the tool would use the last one.
        text = ('{"id":"demo-app","name":"Demo","source":{"provider":"github","repository":"good/repo"},'
                '"source":{"provider":"github","repository":"evil/repo"},"category":"system"}')
        (root / "apps" / "demo-app.json").write_text(text, encoding="utf-8")
        with self.assertRaises(bc.CatalogError) as raised:
            bc.load_entries(root)
        self.assertIn("repeated key", str(raised.exception))

    def test_bom_and_nan_are_rejected(self):
        root = self.make_repo({})
        (root / "apps" / "demo-app.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(entry()).encode("utf-8"))
        with self.assertRaises(bc.CatalogError):
            bc.load_entries(root)
        (root / "apps" / "demo-app.json").write_text(json.dumps(entry()).replace("42", "NaN"), encoding="utf-8")
        with self.assertRaises(bc.CatalogError):
            bc.load_entries(root)

    def test_symlinked_entry_is_rejected(self):
        root = self.make_repo({"demo-app.json": entry()})
        outside = root / "outside.json"
        outside.write_text(json.dumps(entry(id="linked", source={"provider": "github", "repository": "o/linked"})), encoding="utf-8")
        try:
            (root / "apps" / "linked.json").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links cannot be created on this system")
        with self.assertRaises(bc.CatalogError):
            bc.load_entries(root)

    def test_serial_validity_entry_count_and_time_limits(self):
        when = dt.datetime(2026, 12, 21, tzinfo=dt.timezone.utc)
        one = [entry()]
        bc.build(one, bc.MAX_SERIAL, when, bc.MAX_VALIDITY_DAYS)
        many = [entry(id=f"app-{i}") for i in range(bc.MAX_ENTRIES)]
        self.assertEqual(bc.MAX_ENTRIES, len(bc.build(many, 1, when, 90)["apps"]))
        cases = ((bc.MAX_SERIAL + 1, 90, one), (0, 90, one), (True, 90, one), (1, bc.MAX_VALIDITY_DAYS + 1, one), (1, 0, one),
                 (1, 90, []), (1, 90, many + [entry(id="one-too-many")]))
        for serial, days, entries in cases:
            with self.subTest(serial=serial, days=days, count=len(entries)):
                with self.assertRaises(bc.CatalogError):
                    bc.build(entries, serial, when, days)
        for year in (2019, 2100):
            with self.subTest(year=year), self.assertRaises(bc.CatalogError):
                bc.build(one, 1, dt.datetime(year, 6, 1, tzinfo=dt.timezone.utc), 90, now=dt.datetime(2200, 1, 1, tzinfo=dt.timezone.utc))

    def test_generated_at_may_not_be_more_than_24_hours_in_the_future(self):
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        bc.build([entry()], 1, now + dt.timedelta(hours=23), 90)
        with self.assertRaises(bc.CatalogError):
            bc.build([entry()], 1, now + dt.timedelta(hours=25), 90)
        root = self.make_repo({"demo-app.json": entry()})
        future = (now + dt.timedelta(days=2)).strftime(bc.TIME_FORMAT)
        self.assertEqual(1, self.run_main("--root", str(root), "--serial", "1", "--generated-at", future))
        self.assertEqual(1, self.run_main("--root", str(root), "--serial", "1", "--generated-at", "tomorrow"))
        self.assertFalse((root / "dist").exists())
        self.assertEqual(0, self.run_main("--root", str(root), "--serial", "1", "--generated-at", "2026-12-21T00:00:00Z"))

    def test_catalog_size_limit(self):
        root = self.make_repo({"demo-app.json": entry()})
        with mock.patch.object(bc, "MAX_CATALOG_BYTES", 100):
            self.assertEqual(1, self.run_main("--root", str(root), "--serial", "1"))
        self.assertFalse((root / "dist" / "v1" / "catalog.json").exists())
        self.assertEqual(8 * 1024 * 1024, bc.MAX_CATALOG_BYTES)

    def test_serial_cannot_jump_by_a_typo(self):
        root = self.make_repo({"demo-app.json": entry()})
        self.assertEqual(0, self.run_main("--root", str(root), "--serial", "5"))
        self.assertEqual(1, self.run_main("--root", str(root), "--serial", "5000000"))
        self.assertEqual(0, self.run_main("--root", str(root), "--serial", "1005"))


def png(width: int, height: int, extra: int = 0, ihdr_length: int = 13) -> bytes:
    """A minimal PNG header of the given size (the validator only looks at the header and the size)."""
    ihdr = b"IHDR" + width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes([8, 6, 0, 0, 0])
    return bc.PNG_SIGNATURE + ihdr_length.to_bytes(4, "big") + ihdr + b"\0" * 4 + b"\0" * extra


class IconTest(RepoMixin, unittest.TestCase):
    """Icons: the hash of `icons/<id>.png` goes into the built catalog, the image is copied next to it."""

    def make_icon_repo(self, icons: dict[str, bytes]) -> pathlib.Path:
        root = self.make_repo({"demo-app.json": entry()})
        (root / "icons").mkdir()
        for name, data in icons.items():
            (root / "icons" / name).write_bytes(data)
        return root

    def test_icon_hash_is_added_and_the_icon_is_copied_next_to_the_catalog(self):
        icon = png(192, 192)
        root = self.make_icon_repo({"demo-app.png": icon})
        [built] = bc.load_entries(root)
        self.assertEqual(bc.sha256_hex(icon), built["iconSha256"])
        self.assertEqual([], errors(built, built=True))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, bc.main(["--root", str(root), "--serial", "2"]))
        self.assertEqual(icon, (root / "dist" / "v1" / "icons" / "demo-app.png").read_bytes())
        # Once the icon is deleted, it disappears from dist too.
        (root / "icons" / "demo-app.png").unlink()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, bc.main(["--root", str(root), "--serial", "3"]))
        self.assertFalse((root / "dist" / "v1" / "icons" / "demo-app.png").exists())
        self.assertNotIn("iconSha256", json.loads((root / "dist" / "v1" / "catalog.json").read_text(encoding="utf-8"))["apps"][0])

    def test_size_limits(self):
        for size in (bc.MIN_ICON_PX, bc.MAX_ICON_PX):
            with self.subTest(size=size):
                self.assertEqual([], bc.icon_problems(png(size, size)))
        self.assertEqual([], bc.icon_problems(png(192, 192, extra=bc.MAX_ICON_BYTES - len(png(192, 192)))))

    def test_bad_icons_are_rejected(self):
        cases = {
            "not a png": {"demo-app.png": b"GIF89a" + b"\0" * 40},
            "bad IHDR length": {"demo-app.png": png(192, 192, ihdr_length=14)},
            "truncated": {"demo-app.png": png(192, 192)[:20]},
            "not square": {"demo-app.png": png(192, 96)},
            "too small": {"demo-app.png": png(47, 47)},
            "too large": {"demo-app.png": png(513, 513)},
            "too many bytes": {"demo-app.png": png(192, 192, extra=bc.MAX_ICON_BYTES)},
            "orphan": {"other-app.png": png(192, 192)},
            "wrong extension": {"demo-app.webp": png(192, 192)},
            "upper-case extension": {"demo-app.PNG": png(192, 192)},
            "other file": {"demo-app.png": png(192, 192), "desktop.ini": b"[.ShellClassInfo]"},
        }
        for label, icons in cases.items():
            with self.subTest(label):
                with self.assertRaises(bc.CatalogError):
                    bc.load_entries(self.make_icon_repo(icons))

    def test_subfolder_in_icons_is_rejected(self):
        root = self.make_icon_repo({})
        (root / "icons" / "demo-app.png").mkdir()
        with self.assertRaises(bc.CatalogError):
            bc.load_entries(root)

    def test_icon_hash_cannot_be_written_into_an_entry_by_hand(self):
        self.assertIn("iconSha256", "\n".join(errors(entry(iconSha256="a" * 64))))
        self.assertTrue(errors(entry(iconSha256="../x"), built=True))
        self.assertTrue(errors(entry(iconSha256="A" * 64), built=True))
        self.assertEqual([], errors(entry(iconSha256="a" * 64), built=True))

    def test_real_icons_are_valid(self):
        root = pathlib.Path(__file__).resolve().parent.parent
        entries = {e["id"]: e for e in bc.load_entries(root)}
        for path in (root / "icons").glob("*.png"):
            with self.subTest(path.name):
                self.assertEqual(bc.sha256_hex(path.read_bytes()), entries[path.stem]["iconSha256"])


if __name__ == "__main__":
    unittest.main()
