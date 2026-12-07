"""Source-code parsers.

Right now only Python is parsed deeply, using Python's built-in `ast` module
(Abstract Syntax Tree) — no third-party dependency. `ast.parse` turns source
text into a tree of nodes (FunctionDef, ClassDef, Import, ...) that we can walk
to pull out structure. JavaScript / TypeScript deep parsing (tree-sitter) is a
later step; for now those files are stored with file-level metadata only.
"""

import ast


def _node_name(node: ast.AST) -> str:
    """Render a name/attribute/call node back to a dotted string, e.g. app.get."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_node_name(node.value)}.{node.attr}"
    if isinstance(node, ast.Call):
        return _node_name(node.func)
    try:
        return ast.unparse(node)
    except Exception:
        return "?"


def _function_info(node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict:
    return {
        "name": node.name,
        "start_line": node.lineno,
        "end_line": getattr(node, "end_lineno", node.lineno) or node.lineno,
        "args": [a.arg for a in node.args.args],
        "is_async": isinstance(node, ast.AsyncFunctionDef),
        "docstring": ast.get_docstring(node),
        "decorators": [_node_name(d) for d in node.decorator_list],
    }


def parse_python(source: str) -> dict:
    """Extract top-level functions, classes (with methods), and imports.

    Raises SyntaxError if the source does not parse — the caller records that
    as a parse error rather than crashing the whole ingestion run.
    """
    tree = ast.parse(source)

    functions: list[dict] = []
    classes: list[dict] = []

    # Top-level definitions only (a function's inner helpers are rarely useful
    # as standalone retrieval units; class methods are captured under the class).
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(_function_info(node))
        elif isinstance(node, ast.ClassDef):
            methods = [
                _function_info(n)
                for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            classes.append(
                {
                    "name": node.name,
                    "start_line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno) or node.lineno,
                    "bases": [_node_name(b) for b in node.bases],
                    "docstring": ast.get_docstring(node),
                    "methods": methods,
                }
            )

    # Imports can appear anywhere, so walk the whole tree.
    imports: list[dict] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(
                    {"module": alias.name, "name": alias.asname or alias.name, "line": node.lineno}
                )
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            for alias in node.names:
                imports.append(
                    {"module": module, "name": alias.name, "line": node.lineno}
                )

    return {"functions": functions, "classes": classes, "imports": imports}
