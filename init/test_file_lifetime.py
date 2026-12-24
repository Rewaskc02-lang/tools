"""Files and pinned directory descriptors must close on every exit path."""
from contextlib import contextmanager
import errno
from hashlib import sha256
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import rattle_add as add
import rattle_setup as setup
import rattle_stack as stack
import rattle_vendor as vendor


class FileLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(stack, "build_opener", side_effect=AssertionError("network access")))

    @contextmanager
    def watch(self):
        """Track only these operations, including descriptors reused between opens."""
        original_open = os.open
        opened = []

        def record(*args, **kwargs):
            fd = original_open(*args, **kwargs)
            opened.append(fd)
            return fd

        with patch.object(os, "open", side_effect=record):
            yield opened
        self.assertTrue(opened)
        for fd in set(opened):
            with self.assertRaises(OSError) as closed:
                os.fstat(fd)
            self.assertEqual(closed.exception.errno, errno.EBADF)

    def test_stream_constructor_failure_closes_raw_file_and_ancestors(self):
        source = self.root / "src/lib.rt"
        source.parent.mkdir()
        source.write_bytes(b"example")
        with self.watch() as opened:
            with patch.object(os, "fdopen", side_effect=OSError("stream setup failed")), \
                    self.assertRaisesRegex(OSError, "stream setup failed"):
                vendor.read_member(self.root, "src/lib.rt")
            self.assertEqual(len(opened), 3 if os.name == "posix" else 1)

    def test_local_catalog_closes_after_a_late_metadata_error(self):
        relative = "modules/sample/1.0.0/catalog.json"
        catalog = self.root / relative
        catalog.parent.mkdir(parents=True)
        catalog.write_bytes(b"{}")
        index = self.root / "local index.json"
        index.write_bytes(b"index")
        with self.watch():
            self.assertEqual(stack.fetch(index, "index.json"), b"index")
            self.assertEqual(stack.fetch(index, relative), b"{}")
        with self.watch() as opened:
            with patch.object(os, "fstat", side_effect=OSError("late metadata error")), \
                    self.assertRaisesRegex(OSError, "late metadata error"):
                stack.fetch(index, relative)
            self.assertEqual(len(opened), 5 if os.name == "posix" else 1)

    @unittest.skipUnless(os.name == "posix", "descriptor-relative directory operations")
    def test_failure_to_open_last_directory_closes_all_ancestors(self):
        (self.root / "library/src").mkdir(parents=True)
        with self.watch() as opened:
            with self.assertRaises(FileNotFoundError):
                vendor.read_member(self.root, "library/src/missing/leaf.rt")
            self.assertEqual(len(opened), 3)

    def vendor_fixture(self, root):
        source = root / "stage"
        target = root / "project"
        target.mkdir()
        module = source / "vendor/sample-1.0.0"
        module.mkdir(parents=True)
        contents = b'module(name = "sample", version = "1.0.0")\n'
        (module / "MODULE.bazel").write_bytes(contents)
        spec = SimpleNamespace(module="sample", version="1.0.0", vendor_path="vendor/sample-1.0.0",
                               files={"MODULE.bazel": sha256(contents).hexdigest()})
        return source, target, spec, contents

    def test_vendor_move_preserves_content_with_and_without_a_vendor_parent(self):
        for nested in (False, True):
            root = Path(tempfile.mkdtemp(dir=self.root))
            source, target, spec, contents = self.vendor_fixture(root)
            path = Path(spec.vendor_path) if nested else Path("vendor")
            (target / path.parent).mkdir(exist_ok=True)
            with self.subTest(nested=nested), self.watch():
                add._move_vendor(source, target, path, spec)
            self.assertEqual((target / spec.vendor_path / "MODULE.bazel").read_bytes(), contents)
            self.assertFalse((source / path).exists())

    @unittest.skipUnless(os.name == "posix", "descriptor-relative directory operations")
    def test_failed_vendor_rename_keeps_both_parents_pinned_then_closes_them(self):
        source, target, spec, contents = self.vendor_fixture(self.root)

        def fail_move(old, new, *, src_dir_fd, dst_dir_fd):
            self.assertEqual((old, new), (path.name, path.name))
            self.assertTrue(os.path.samestat(os.fstat(src_dir_fd), (source / path.parent).stat()))
            self.assertTrue(os.path.samestat(os.fstat(dst_dir_fd), (target / path.parent).stat()))
            raise OSError("rename failed")

        for path in (Path("vendor"), Path(spec.vendor_path)):
            (target / path.parent).mkdir(exist_ok=True)
            with self.subTest(path=path), self.watch(), patch.object(os, "rename", side_effect=fail_move):
                with self.assertRaisesRegex(OSError, "rename failed"):
                    add._move_vendor(source, target, path, spec)
                self.assertEqual((source / spec.vendor_path / "MODULE.bazel").read_bytes(), contents)
                self.assertFalse((target / path).exists())

    @unittest.skipUnless(os.name == "posix", "descriptor-relative directory operations")
    def test_setup_closes_after_an_error_inside_the_final_file(self):
        class Broken(str):
            def encode(self, encoding):
                raise OSError("final file failed")

        with self.watch() as opened:
            with self.assertRaisesRegex(OSError, "final file failed"):
                setup._write(self.root, {"MODULE.bazel": "module", "example/src/main.rt": Broken()})
            self.assertEqual(len(opened), 5)
        self.assertEqual((self.root / "MODULE.bazel").read_bytes(), b"module")

    @unittest.skipUnless(os.name == "posix", "directory replacement requires POSIX symlinks")
    def test_setup_writes_siblings_to_the_original_pinned_directory(self):
        outside = self.root / "outside"
        outside.mkdir()
        path, saved = self.root / "src", self.root / "saved"

        class ReplaceDirectory(str):
            def encode(self, encoding):
                path.rename(saved)
                path.symlink_to(outside, target_is_directory=True)
                return super().encode(encoding)

        with self.watch():
            setup._write(self.root, {"src/first.rt": ReplaceDirectory("one"), "src/next.rt": "two"})
        self.assertEqual((saved / "first.rt").read_bytes(), b"one")
        self.assertEqual((saved / "next.rt").read_bytes(), b"two")
        self.assertEqual(list(outside.iterdir()), [])

    def test_path_based_fallback_and_exclusive_setup(self):
        class PathOS:
            name = "nt"

            def __getattr__(self, key):
                return getattr(os, key)

        files = {"example/src/main.rt": "example"}
        with patch.object(setup, "os", PathOS()), patch.object(vendor, "os", PathOS()):
            setup._write(self.root, files)
            self.assertEqual(vendor.read_member(self.root, "example/src/main.rt"), b"example")
            with self.assertRaises(FileExistsError):
                setup._write(self.root, files)
