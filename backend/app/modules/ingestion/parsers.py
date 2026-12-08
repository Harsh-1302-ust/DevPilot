"""Source-code parsers.

- Python uses the built-in `ast` module. `ast.parse` turns source text into a
  tree of nodes (FunctionDef, ClassDef, Import, ...) that we walk.
- JavaScript and TypeScript use tree-sitter, a parser generator with ready-made
  grammars. It also produces a syntax tree, and it tolerates syntax errors, so
  a half-broken file still yields its functions and classes.

Both return the same shape:
  {"functions": [...], "classes": [...], "imports": [...]}
so the rest of the pipeline does not care which language a file is.
"""

import ast
from functools import lru_cache


# --------------------------------------------------------------------------- #
# Python (ast)
# --------------------------------------------------------------------------- #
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


# --------------------------------------------------------------------------- #
# JavaScript / TypeScript (tree-sitter)
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=4)
def _ts_parser(grammar: str):
    from tree_sitter import Language, Parser

    if grammar == "javascript":
        import tree_sitter_javascript as mod

        language = Language(mod.language())
    else:
        import tree_sitter_typescript as mod

        language = Language(mod.language_tsx() if grammar == "tsx" else mod.language_typescript())
    return Parser(language)


def _text(node) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None else ""


def _params(node) -> list[str]:
    params = node.child_by_field_name("parameters")
    if params is None:
        single = node.child_by_field_name("parameter")  # arrow function: x => ...
        return [_text(single)] if single is not None else []
    names = []
    for child in params.named_children:
        # TypeScript wraps the name: required_parameter -> pattern
        pattern = child.child_by_field_name("pattern") or child
        names.append(_text(pattern).split(":")[0].split("=")[0].strip())
    return names


def _js_function(name: str, node, span=None) -> dict:
    span = span or node
    return {
        "name": name,
        "start_line": span.start_point[0] + 1,
        "end_line": span.end_point[0] + 1,
        "args": _params(node),
        "is_async": any(c.type == "async" for c in node.children),
        "docstring": None,
        "decorators": [],
    }


_FUNCTION_VALUES = {"arrow_function", "function_expression", "function"}
_CLASS_TYPES = {"class_declaration", "abstract_class_declaration"}
_METHOD_TYPES = {"method_definition", "abstract_method_signature"}


def parse_js_ts(source: str, grammar: str) -> dict:
    """Extract top-level functions, classes (with methods), and imports.

    grammar is "javascript", "typescript" or "tsx".
    """
    tree = _ts_parser(grammar).parse(source.encode("utf-8"))
    functions: list[dict] = []
    classes: list[dict] = []
    imports: list[dict] = []

    def visit_top(node, span=None):
        kind = node.type
        if kind == "export_statement":
            inner = node.child_by_field_name("declaration") or node.child_by_field_name("value")
            if inner is not None:
                visit_top(inner, span=node)
            return
        if kind in ("function_declaration", "generator_function_declaration"):
            functions.append(_js_function(_text(node.child_by_field_name("name")), node, span))
        elif kind in _CLASS_TYPES:
            body = node.child_by_field_name("body")
            methods = []
            if body is not None:
                for member in body.named_children:
                    if member.type in _METHOD_TYPES:
                        methods.append(_js_function(_text(member.child_by_field_name("name")), member))
            heritage = [
                _text(c).replace("extends", "").replace("implements", "").strip()
                for c in node.children if c.type == "class_heritage"
            ]
            whole = span or node
            classes.append(
                {
                    "name": _text(node.child_by_field_name("name")),
                    "start_line": whole.start_point[0] + 1,
                    "end_line": whole.end_point[0] + 1,
                    "bases": [h for h in heritage if h],
                    "docstring": None,
                    "methods": methods,
                }
            )
        elif kind in ("lexical_declaration", "variable_declaration"):
            # const handler = () => {...}  /  const fn = function () {...}
            for declarator in node.named_children:
                if declarator.type != "variable_declarator":
                    continue
                value = declarator.child_by_field_name("value")
                if value is not None and value.type in _FUNCTION_VALUES:
                    name = _text(declarator.child_by_field_name("name"))
                    functions.append(_js_function(name, value, span or node))
        elif kind == "import_statement":
            source_node = node.child_by_field_name("source")
            module = _text(source_node).strip("'\"`")
            imports.append({"module": module, "name": module, "line": node.start_point[0] + 1})

    for child in tree.root_node.named_children:
        visit_top(child)

    return {"functions": functions, "classes": classes, "imports": imports}


# --------------------------------------------------------------------------- #
# dispatch
# --------------------------------------------------------------------------- #
def parse_source(path: str, language: str, source: str) -> dict | None:
    """Parse a file by language. Returns None for languages we do not parse deeply."""
    if language == "python":
        return parse_python(source)
    if language == "javascript":
        return parse_js_ts(source, "javascript")
    if language == "typescript":
        return parse_js_ts(source, "tsx" if path.lower().endswith(".tsx") else "typescript")
    return None
