# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""No function in the daemon may reference a global name that nothing binds.

On 2026-09-05 (153ce210) the F10 source-origin stamp in `handle_message`
referenced `_dt`. The only `import datetime as _dt` in the file lives in a
different function, so in `handle_message` the compiler classified `_dt`
as a GLOBAL — and no module-level binding existed. NameError at runtime,
swallowed by the surrounding try/except as one warning: every ordinary
owner-turn trace since then was dropped, and with it the Formation pass
that runs later in the same block. Twenty-two turns, five days, noticed
only when a natural owner turn on 2026-09-10 was checked by hand.

This uses `symtable` — the compiler's own scope analysis, so the
classification is the interpreter's, not a heuristic — and asserts that
every referenced global in every function is bound at module level or is
a builtin.
"""
from __future__ import annotations

import builtins
import symtable
import unittest


def _tables(t):
    yield t
    for c in t.get_children():
        yield from _tables(c)


def undefined_globals(source: str, filename: str = "<src>") -> list[str]:
    top = symtable.symtable(source, filename, "exec")
    bound = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported()}
    bound |= set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__spec__", "__loader__", "__package__", "__builtins__"}
    out: list[str] = []
    for tbl in _tables(top):
        if tbl.get_type() != "function":
            continue
        for s in tbl.get_symbols():
            if s.is_global() and s.is_referenced() and s.get_name() not in bound:
                out.append(f"{filename}: {tbl.get_name()} (line {tbl.get_lineno()}) references unbound global '{s.get_name()}'")
    return sorted(set(out))


class NoUnboundGlobalInDaemon(unittest.TestCase):
    def test_the_original_defect_is_caught(self):
        src = (
            "def handle():\n"
            "    return _dt.datetime.now()\n"
            "def other():\n"
            "    import datetime as _dt\n"
            "    return _dt\n"
        )
        found = undefined_globals(src)
        self.assertEqual(len(found), 1, found)
        self.assertIn("'_dt'", found[0])

    def test_daemon_references_no_unbound_global(self):
        self.assertEqual(
            undefined_globals(open("daemon/maez_daemon.py", encoding="utf-8").read(), "daemon/maez_daemon.py"),
            [],
        )


if __name__ == "__main__":
    unittest.main()
