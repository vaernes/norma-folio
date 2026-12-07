# Norma Folio

Norma Folio is an experimental local editor for Norma documents. It provides
block and source editing, local structural diagnostics, and exclusive
save-as. It does not evaluate classification, authorize distribution, or
verify requirements.

Folio is maintained separately from the [Norma language and tools](https://github.com/vaernes/norma).
Its source model uses Norma's parser and validation modules as a dependency.

## Install and run

Requires Python 3.10 or later:

```bash
python -m pip install .
norma-folio path/to/document.norma.md --save-as path/to/new-copy.norma.md
```

Open the complete URL printed by the command on the same machine and stop the
server with Ctrl+C. The token in that URL grants access to the document: do
not share it. The editor binds to loopback and saves only to the new file
specified at startup; existing files are never overwritten.

Apply or revert edits before switching views or saving. The source view
preserves consistent LF or CRLF line endings; files with mixed or CR-only
endings are read-only there. Imports, classification, verification, redaction,
and the full proposed Folio lenses are not implemented. Do not rely on this
prototype for classified content or clearance. Protect the source and output.
On POSIX, the save-as destination must have a suitably protected parent
directory, and the filesystem must support hard links.

## Development

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```
