#!/usr/bin/env python3
"""Guard against broken intra-repo imports.

`from payloads.X import Y` where Y is not defined in module X raises ImportError
at launch - exactly the class of bug that killed cam_finder/livecam (they
imported the removed WardrivingScanner). pyflakes and py_compile do not catch
it (the import statement is syntactically fine). This static AST check verifies
every imported name exists at the target module's top level.

Conservative: skips targets that use `import *` or that it cannot parse, and
counts names defined conditionally (inside if/try).
"""

import ast
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PAYLOADS = ROOT / "payloads"


def _toplevel_names(path):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return None, False
    names, star = set(), False

    def add_target(t):
        if isinstance(t, ast.Name):
            names.add(t.id)
        elif isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                add_target(e)

    def scan(body):
        nonlocal star
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(n.name)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    add_target(t)
            elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                names.add(n.target.id)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    names.add((a.asname or a.name).split(".")[0])
            elif isinstance(n, ast.ImportFrom):
                if any(a.name == "*" for a in n.names):
                    star = True
                for a in n.names:
                    if a.name != "*":
                        names.add(a.asname or a.name)
            elif isinstance(n, (ast.If, ast.Try)):
                for sub in ast.walk(n):
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        names.add(sub.name)
                    elif isinstance(sub, ast.Assign):
                        for t in sub.targets:
                            add_target(t)

    scan(tree.body)
    return names, star


class PayloadImportChecks(unittest.TestCase):
    def test_from_payloads_imports_resolve(self):
        modfiles = {}
        for p in PAYLOADS.rglob("*.py"):
            dotted = ".".join(p.relative_to(ROOT).with_suffix("").parts)
            modfiles[dotted] = p
        cache = {}
        problems = []
        for p in PAYLOADS.rglob("*.py"):
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                continue
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and n.module and n.level == 0 \
                        and n.module.startswith("payloads"):
                    tgt = modfiles.get(n.module)
                    if not tgt:
                        continue
                    if tgt not in cache:
                        cache[tgt] = _toplevel_names(tgt)
                    names, star = cache[tgt]
                    if names is None or star:
                        continue
                    for a in n.names:
                        if a.name != "*" and a.name not in names:
                            problems.append(f"{p.relative_to(ROOT)}: imports '{a.name}' "
                                             f"from {n.module}, which does not define it")
        self.assertEqual(problems, [], "broken intra-repo imports:\n" + "\n".join(problems))


if __name__ == "__main__":
    unittest.main()
