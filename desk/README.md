# The ACT desk, bundled

This folder is the desk's `actdesk/` package at commit `7b3bafc9faf9ac193f06e9fb3fbd28049abc19dd`, the commit
this toolkit pins in `scripts/export-toolkit.sh`. `COMMIT` holds that commit.
The desk is under the MIT license in `LICENSE`.

Changed for this public copy: docstrings and comments in the tests (and one
in `server.py`) that cited internal reviews now say what each test checks;
two test files and two test classes are renamed; two short passages of the
Poppy specification in test docstrings are paraphrased; two notes on project
decisions say "the project"; and the tests' email addresses use
`example.test`, or are split in two where a test needs an address outside
it. No code path changes, and the desk's tests run as before.

`scripts/demo.sh` and `scripts/export-toolkit.sh` use this folder unless you
give them `--desk-repo PATH`. The desk needs Python 3.11 or later and nothing
outside the standard library. Start with `actdesk/README.md`; the tools,
settings and identity modes are in `actdesk/REFERENCE.md`.

Left out: the tests that need a live Easy!Appointments test bed
(`actdesk/tests/test_*_live.py`).
