import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from norma_folio.folio import SourceSnapshot


class SourceSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.path = Path("/fictional/document.norma.md")
        self.data = (
            "---\r\nspec_version: '1.0'\r\ndoc_id: EDIT\r\ntitle: Edit\r\n"
            "version: 1.0.0\r\nstatus: draft\r\n---\r\n\r\n"
            "# Example\r\n\r\n"
            "```markdown\r\n[FAKE-01] Rule: code example\r\n```\r\n\r\n"
            "Actor: [@Gateway]\r\n  Kind: system\r\n\r\n"
            "[REQ-01] [RESTRICTED] Rule: [@Gateway] MUST respond.\r\n"
            "  Cites: [#SOURCE-01]\r\n\r\n"
            "Unknown **Markdown** remains.\r\n"
        ).encode("utf-8")

    def test_open_and_noop_preserve_source_bytes(self):
        snapshot = SourceSnapshot.from_bytes(self.path, self.data)
        self.assertEqual(snapshot.to_bytes(), self.data)
        self.assertEqual(sum(block.kind == "Rule" for block in snapshot.blocks), 1)

    def test_edit_changes_only_one_block_and_preserves_line_endings(self):
        snapshot = SourceSnapshot.from_bytes(self.path, self.data)
        index = next(i for i, block in enumerate(snapshot.blocks) if block.kind == "Rule")
        original = snapshot.blocks[index].raw
        replacement = original.replace("MUST respond", "MUST respond promptly")
        updated = snapshot.replace_block(index, replacement)
        self.assertEqual(updated.to_bytes(), self.data.replace(original.encode(), replacement.encode()))
        self.assertEqual(snapshot.to_bytes(), self.data)
        self.assertEqual(updated.blocks[index].kind, "Rule")

    def test_edit_rejects_changed_identity_and_cross_block_content(self):
        snapshot = SourceSnapshot.from_bytes(self.path, self.data)
        index = next(i for i, block in enumerate(snapshot.blocks) if block.kind == "Rule")
        original = snapshot.blocks[index].raw
        for replacement in (
            original.replace("REQ-01", "REQ-02"),
            original.replace("[RESTRICTED] ", ""),
            original + "\r\n[REQ-02] Rule: [@Gateway] MUST stop.\r\n",
            original.rstrip("\r\n"),
        ):
            with self.subTest(replacement=replacement):
                with self.assertRaises(ValueError):
                    snapshot.replace_block(index, replacement)
        with self.assertRaises(IndexError):
            snapshot.replace_block(len(snapshot.blocks), original)

    def test_raw_markdown_and_invalid_utf8_cannot_be_edited_as_blocks(self):
        snapshot = SourceSnapshot.from_bytes(self.path, self.data)
        index = next(i for i, block in enumerate(snapshot.blocks) if block.kind == "Raw")
        with self.assertRaises(ValueError):
            snapshot.replace_block(index, "Changed\r\n")
        with self.assertRaises(UnicodeDecodeError):
            SourceSnapshot.from_bytes(self.path, b"\xff")

    def test_edit_cannot_change_interpretation_of_later_blocks(self):
        data = self.data + b"\r\n[REQ-02] Rule: [@Gateway] MUST continue.\r\n"
        snapshot = SourceSnapshot.from_bytes(self.path, data)
        index = next(i for i, block in enumerate(snapshot.blocks) if block.anchor == "REQ-01")
        replacement = snapshot.blocks[index].raw + "  <!--\r\n"
        with self.assertRaises(ValueError):
            snapshot.replace_block(index, replacement)

    def test_syntax_diagnostics_are_exposed_after_edit(self):
        snapshot = SourceSnapshot.from_bytes(self.path, self.data)
        index = next(i for i, block in enumerate(snapshot.blocks) if block.kind == "Rule")
        updated = snapshot.replace_block(
            index, snapshot.blocks[index].raw.replace("MUST respond", "responds"),
        )
        self.assertTrue(any(item.code == "PARSE-MODAL-ERR" for item in updated.diagnostics))

    def test_save_as_creates_exact_private_copy_without_overwriting(self):
        snapshot = SourceSnapshot.from_bytes(self.path, self.data)
        index = next(i for i, block in enumerate(snapshot.blocks) if block.kind == "Rule")
        snapshot = snapshot.replace_block(index, snapshot.blocks[index].raw.replace("MUST respond", "MUST respond promptly"))
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "copy.norma.md"
            saved = snapshot.save_new(target)
            self.assertEqual(saved, target.resolve())
            self.assertEqual(target.read_bytes(), snapshot.to_bytes())
            self.assertNotEqual(target.read_bytes(), self.data)
            if os.name == "posix":
                self.assertEqual(target.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                snapshot.save_new(target)
            self.assertEqual(target.read_bytes(), snapshot.to_bytes())

    def test_save_as_cleans_temporary_output_on_failure(self):
        snapshot = SourceSnapshot.from_bytes(self.path, self.data)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "copy.norma.md"
            with patch("scripts.storage.os.link", side_effect=OSError("link failed")):
                with self.assertRaises(OSError):
                    snapshot.save_new(target)
            self.assertFalse(target.exists())
            self.assertFalse((target.parent / ".copy.norma.md.tmp").exists())

    def test_save_as_preserves_existing_temporary_file(self):
        snapshot = SourceSnapshot.from_bytes(self.path, self.data)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "copy.norma.md"
            temporary = target.parent / ".copy.norma.md.tmp"
            temporary.write_bytes(b"existing")
            with self.assertRaises(FileExistsError):
                snapshot.save_new(target)
            self.assertEqual(temporary.read_bytes(), b"existing")
            self.assertFalse(target.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX directory permissions are required")
    def test_save_as_rejects_shared_output_parent(self):
        snapshot = SourceSnapshot.from_bytes(self.path, self.data)
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory) / "shared"
            parent.mkdir(mode=0o700)
            parent.chmod(0o777)
            try:
                with self.assertRaises(ValueError):
                    snapshot.save_new(parent / "copy.norma.md")
                self.assertFalse((parent / "copy.norma.md").exists())
            finally:
                parent.chmod(0o700)


if __name__ == "__main__":
    unittest.main()
