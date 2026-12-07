"""Lossless in-memory source snapshots for a future Norma Folio editor."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from scripts import check, preflight, storage


@dataclass(frozen=True)
class SourceSnapshot:
    path: Path
    data: bytes
    blocks: tuple[check.Block, ...]
    diagnostics: tuple[check.Diagnostic, ...]

    @classmethod
    def from_bytes(cls, path: Path, data: bytes) -> SourceSnapshot:
        text = data.decode("utf-8")
        metadata, body = preflight.parse_frontmatter(text)
        document = preflight.Document(path, data, metadata, body)
        diagnostics: list[check.Diagnostic] = []
        parsed = check.parse_document(document, set(), diagnostics)
        check.validate_document(parsed, diagnostics)
        if "".join(block.raw for block in parsed.blocks).encode("utf-8") != data:
            raise ValueError("The parser did not preserve the source bytes.")
        return cls(path, data, parsed.blocks, tuple(diagnostics))

    def to_bytes(self) -> bytes:
        return self.data

    def save_new(self, path: Path) -> Path:
        destination = storage.output_location(path)
        storage.publish_bytes(destination, self.data)
        return destination

    def replace_block(self, index: int, replacement: str) -> SourceSnapshot:
        if index < 0 or index >= len(self.blocks):
            raise IndexError("Block index is outside the snapshot.")
        original = self.blocks[index]
        if original.kind not in check.KINDS:
            raise ValueError("Only recognized Norma blocks can be replaced.")
        old_header = check.BLOCK_HEADER.fullmatch(original.raw.splitlines()[0])
        new_lines = replacement.splitlines()
        new_header = check.BLOCK_HEADER.fullmatch(new_lines[0]) if new_lines else None
        if (
            old_header is None or new_header is None
            or old_header.group("kind") != new_header.group("kind")
            or old_header.group("prefix") != new_header.group("prefix")
        ):
            raise ValueError("The block kind and original prefix must be preserved.")

        def line_ending(text: str) -> str:
            if text.endswith("\r\n"):
                return "\r\n"
            if text.endswith("\n"):
                return "\n"
            if text.endswith("\r"):
                return "\r"
            return ""

        if line_ending(original.raw) != line_ending(replacement):
            raise ValueError("The block's final line ending must be preserved.")
        before = "".join(block.raw for block in self.blocks[:index])
        after = "".join(block.raw for block in self.blocks[index + 1:])
        updated = type(self).from_bytes(self.path, (before + replacement + after).encode("utf-8"))
        if (
            len(updated.blocks) != len(self.blocks)
            or updated.blocks[index].raw != replacement
            or updated.blocks[index].kind != original.kind
            or any(
                (block.raw, block.visible, block.kind, block.anchor, block.header)
                != (
                    updated.blocks[position].raw, updated.blocks[position].visible,
                    updated.blocks[position].kind, updated.blocks[position].anchor,
                    updated.blocks[position].header,
                )
                for position, block in enumerate(self.blocks) if position != index
            )
        ):
            raise ValueError("The replacement changes another block or its boundaries.")
        return updated
