import concurrent.futures
import hashlib
import os
from pathlib import Path
from unittest.mock import patch

from runtime_fixture import Fixture, fixture_plan
from reproproof.research_runtime import evidence
from reproproof.research_runtime.contracts import Fault, MIB, canonical, ref, stable, uid
from reproproof.research_runtime.store import Registry, validate_plan


class RegistryTests(Fixture):
    def test_A01_A04_same_plan_bytes_full_schema_and_conflict(self):
        p = fixture_plan()
        original = canonical(p)
        path = self.src / "plan.json"
        path.write_bytes(original)
        result = self.reg.register(path)
        r = result["record"]
        self.assertEqual(len(r), 18)
        self.assertEqual(r["kind"], "plan")
        self.assertEqual(r["plan_id"], p["plan_id"])
        self.assertIs(p["execution_allowed"], False)
        self.assertFalse(self.reg.register(path)["created"])
        with self.reg.db() as db:
            self.assertEqual(self.reg.read(db, r["ref"]), original)
        path.write_bytes(original + b" ")
        self.fault("PLAN_ID_CONFLICT", self.reg.register, path)
        for mod in (
            {"topological_order": []},
            {"execution_allowed": True},
            {"extra": 1},
            {"schema_version": True},
            {"status": "succeeded"},
        ):
            self.fault("INVALID_PLAN", validate_plan, canonical({**p, **mod}))

    def test_A02_project_and_new_root_read_only(self):
        self.fault("REGISTRY_EXISTS", self.reg.init)
        other = Registry(self.reg.root, "other")
        self.fault("PROJECT_MISMATCH", other.register, self.csv, "new")
        absent = Registry(self.base / "absent", "other")
        with self.assertRaises(Fault), absent.db():
            pass
        self.assertFalse(absent.root.exists())
        empty = self.base / "empty"
        empty.mkdir()
        self.fault("REGISTRY_EXISTS", Registry(empty, "p").init)
        self.cli("artifact-show", "--ref", uid() + "@1", expected=2)

    def test_A03_A06_idempotence_and_historical_dependencies(self):
        a = self.reg.register(self.note, "alpha", deps=[self.table, self.text])["record"]
        self.assertFalse(self.reg.register(self.note, "alpha", deps=[self.text, self.table])["created"])
        b = self.reg.register(self.note, "alpha", deps=[self.table])["record"]
        c = self.reg.register(self.note, "alpha", deps=[self.text, self.table])["record"]
        self.assertEqual([a["version"], b["version"], c["version"]], [1, 2, 3])
        self.assertNotEqual(a["artifact_id"], self.text.split("@")[0])
        with self.reg.db() as db:
            self.assertEqual(self.reg.record(db, a["ref"]), a)
        for bad in (
            True,
            a["artifact_id"] + "@01",
            a["artifact_id"].upper() + "@1",
            a["artifact_id"] + "@9999999999999999999",
            "latest",
            "../x",
        ):
            self.fault("INVALID_REFERENCE", ref, bad)
        self.fault("REFERENCE_NOT_FOUND", self.reg.register, self.note, "alpha", None, [uid() + "@9"])
        self.fault("INVALID_REFERENCE", self.reg.register, self.note, "alpha", self.table)
        self.fault("INVALID_KEY", self.reg.register, self.note, "plan:fake")
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(lambda _: self.reg.register(self.csv, "parallel"), range(8)))
        self.assertEqual(sum(r["created"] for r in rows), 1)
        self.assertEqual(len({r["record"]["ref"] for r in rows}), 1)

    def test_A05_stable_stream_limits_and_change(self):
        with self.reg.db() as db:
            p = self.reg.path(self.reg.record(db, self.table))
        self.fault("INVALID_SOURCE", self.reg.register, p, "copy")
        self.fault("INVALID_SOURCE", self.reg.register, self.src, "dir")
        self.fault("SOURCE_TOO_LARGE", stable, self.csv, 2)
        payload = self.csv.read_bytes()
        stat = self.csv.stat()
        real = os.fstat
        calls = []

        def changed(fd):
            result = real(fd)
            calls.append(1)
            if len(calls) == 2:
                from types import SimpleNamespace

                return SimpleNamespace(
                    st_dev=stat.st_dev,
                    st_ino=stat.st_ino,
                    st_size=stat.st_size,
                    st_mtime_ns=stat.st_mtime_ns + 1,
                )
            return result

        with patch("os.fstat", side_effect=changed):
            self.fault("SOURCE_CHANGED", stable, self.csv, MIB)
        self.csv.unlink()
        with self.reg.db() as db:
            self.assertEqual(self.reg.read(db, self.table), payload)

    def test_A07_integrity_states_and_no_healing(self):
        d = self.reg.register(self.note, "derived", deps=[self.table])["record"]
        with self.reg.db() as db:
            p = self.reg.path(self.reg.record(db, self.table))
            self.assertTrue(self.reg.check(db, d["ref"])["integrity_ok"])
            with patch.object(Path, "read_bytes", side_effect=PermissionError()):
                self.assertEqual(self.reg.check(db, self.table)["checks"][0]["status"], "content_unreadable")
            p.write_bytes(b"corrupt")
            self.assertEqual(self.reg.check(db, d["ref"])["checks"][1]["status"], "content_mismatch")
            p.unlink()
            self.assertEqual(self.reg.check(db, d["ref"])["checks"][1]["status"], "content_missing")
        self.fault("INTEGRITY_ERROR", self.reg.register, self.csv, "any")
        with self.reg.db(True) as db:
            db.execute("DELETE FROM artifact_edges WHERE target=?", (self.table,))
            db.execute("DELETE FROM artifacts WHERE ref=?", (self.table,))
            self.assertEqual(self.reg.check(db, d["ref"])["checks"][1]["status"], "reference_missing")
            record = {**d, "snapshot_relative_path": "../foreign"}
            db.execute("UPDATE artifacts SET record=? WHERE ref=?", (canonical(record).decode(), d["ref"]))
            self.assertEqual(self.reg.check(db, d["ref"])["checks"][0]["status"], "unsafe_path")

    def test_A08_protected_ancestor_before_init_and_write(self):
        (self.src / "manifest.json").write_text("{}")
        self.fault("UNSAFE_PATH", Registry(self.src / "nested", "x").init)
        (self.reg.root / "published.json").write_text("{}")
        self.fault("UNSAFE_PATH", self.reg.register, self.csv, "later")

    def test_A08_real_symlink_if_supported(self):
        link = self.base / "alias"
        try:
            link.symlink_to(self.reg.root, target_is_directory=True)
        except OSError:
            self.skipTest("Host does not allow creating symbolic links")
        self.fault("UNSAFE_PATH", Registry, link, "fixture")
        with self.reg.db() as db:
            p = self.reg.path(self.reg.record(db, self.table))
            p.unlink()
            p.symlink_to(self.csv)
            self.assertEqual(self.reg.check(db, self.table)["checks"][0]["status"], "unsafe_path")

    def test_A08_windows_junction_escape(self):
        if os.name != "nt":
            self.skipTest("Windows-only junction test")
        import _winapi

        alias = self.base / "alias"
        _winapi.CreateJunction(str(self.reg.root), str(alias))
        self.fault("UNSAFE_PATH", Registry, alias, "fixture")
        inside = self.reg.root / "junction"
        _winapi.CreateJunction(str(self.src), str(inside))
        self.fault("UNSAFE_PATH", self.reg.local, "junction/source.txt")
        from reproproof.research_runtime.bundles import collect

        self.fault("UNSAFE_PATH", collect, self.reg.root, ["junction/source.txt"])

    def test_A09_exact_character_selection(self):
        text = "\ufeff测😀\r\ne\u0301"
        self.note.write_bytes(text.encode())
        r = self.reg.register(self.note, "unicode")["record"]
        selector = dict(type="text_span", char_start=0, char_end=6)
        with self.reg.db(True) as db:
            a = evidence.register(self.reg, db, r["ref"], selector)
            v = a["evidence"]
            self.assertEqual(v["selected_value"], text[:6])
            self.assertEqual(v["scientific_status"], "not_assessed")
            self.assertEqual(v["selected_sha256"], hashlib.sha256(text[:6].encode()).hexdigest())
            self.assertFalse(evidence.register(self.reg, db, r["ref"], selector)["created"])
            self.assertTrue(evidence.check(self.reg, db, v["evidence_id"])["locator_ok"])
        for raw, start, end in [
            (b"\xff", 0, 1),
            (b"x", False, 1),
            (b"x", 1, 1),
            (b"x", 0, 2),
            (b"x" * 4001, 0, 4001),
        ]:
            self.fault(
                "EVIDENCE_LOCATION_MISMATCH",
                evidence.locate,
                raw,
                dict(type="text_span", char_start=start, char_end=end),
            )

    def test_A10_pointer_types_limits_and_strict_json(self):
        def select(raw, p):
            return evidence.locate(raw, dict(type="json_pointer", pointer=p))

        self.assertEqual(
            select(b'{"a/b":{"~":["a"]}}', "/a~1b/~0/0"), ("a", hashlib.sha256(b'"a"').hexdigest())
        )
        self.assertEqual(select(b" [false,2] ", "")[0], [False, 2])
        for raw, p in [
            (b'{"x":1,"x":2}', "/x"),
            (b"NaN", ""),
            (b"1e999", ""),
            (b"Infinity", ""),
            (b"\xff", ""),
            (b"[]", "/-"),
            (b"[2]", "/00"),
            (b"[2]", "/3"),
            (b"{}", "/~2"),
            (b"[" * 65 + b"0" + b"]" * 65, ""),
            (b'"' + b"x" * 16384 + b'"', ""),
        ]:
            with self.assertRaises(Fault):
                select(raw, p)
