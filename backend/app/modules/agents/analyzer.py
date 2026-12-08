"""Static code analysis (no LLM): fast, deterministic checks for common problems.

For Python the checks walk the AST, so they understand the code's structure.
For every language a few line-based regex checks look for risky patterns.
The agents use this as evidence, instead of guessing from reading the text.
"""

import ast
import re

from app.modules.guardrails.detectors import detect_secrets

_MAX_FUNCTION_LINES = 60
_MAX_ARGS = 6
_DANGEROUS_CALLS = {
    "eval": ("high", "eval() executes arbitrary code"),
    "exec": ("high", "exec() executes arbitrary code"),
    "os.system": ("high", "os.system() runs a shell command; prefer subprocess with a list"),
    "pickle.loads": ("high", "pickle.loads() on untrusted data can execute code"),
    "pickle.load": ("medium", "pickle.load() on untrusted data can execute code"),
    "yaml.load": ("medium", "yaml.load() without SafeLoader can execute code; use yaml.safe_load"),
    "hashlib.md5": ("medium", "MD5 is not safe for security purposes"),
    "hashlib.sha1": ("medium", "SHA-1 is not safe for security purposes"),
    "random.random": ("low", "random is not suitable for security tokens; use secrets"),
}

_LINE_PATTERNS = [
    ("high", "sql_injection",
     re.compile(r"""(execute|executemany|raw)\s*\(\s*(f["']|["'][^"']*["']\s*(%|\+)|["'][^"']*\{)""", re.I),
     "SQL built with string formatting; use parameterised queries"),
    ("medium", "debug_enabled", re.compile(r"\bdebug\s*=\s*True\b"), "Debug mode enabled"),
    ("medium", "tls_verification_off", re.compile(r"\bverify\s*=\s*False\b"), "TLS certificate verification disabled"),
    ("medium", "cors_wildcard", re.compile(r"""allow_origins\s*=\s*\[\s*["']\*["']\s*\]"""), "CORS allows every origin"),
    ("low", "todo", re.compile(r"#\s*(TODO|FIXME|HACK|XXX)\b", re.I), "Unfinished work marker"),
    ("medium", "js_eval", re.compile(r"\beval\s*\(|new Function\s*\("), "Dynamic code execution"),
    ("medium", "inner_html", re.compile(r"\.innerHTML\s*=|dangerouslySetInnerHTML"), "Raw HTML injection point (XSS risk)"),
]


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_call_name(node.value)}.{node.attr}"
    return ""


def _finding(severity: str, rule: str, line: int, message: str) -> dict:
    return {"severity": severity, "rule": rule, "line": line, "message": message}


def _python_findings(source: str) -> list[dict]:
    findings: list[dict] = []
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [_finding("high", "syntax_error", exc.lineno or 1, f"Syntax error: {exc.msg}")]

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                findings.append(_finding("medium", "bare_except", node.lineno,
                                         "Bare `except:` catches everything, including KeyboardInterrupt"))
            if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                findings.append(_finding("medium", "swallowed_exception", node.lineno,
                                         "Exception is silently ignored (`except ...: pass`)"))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            length = (getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1
            if length > _MAX_FUNCTION_LINES:
                findings.append(_finding("low", "long_function", node.lineno,
                                         f"Function `{node.name}` is {length} lines long"))
            if len(node.args.args) > _MAX_ARGS:
                findings.append(_finding("low", "too_many_arguments", node.lineno,
                                         f"Function `{node.name}` takes {len(node.args.args)} arguments"))
            for default in node.args.defaults + node.args.kw_defaults:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    findings.append(_finding("medium", "mutable_default", node.lineno,
                                             f"Function `{node.name}` has a mutable default argument"))
        elif isinstance(node, ast.Call):
            name = _call_name(node.func)
            if name in _DANGEROUS_CALLS:
                severity, message = _DANGEROUS_CALLS[name]
                findings.append(_finding(severity, "dangerous_call", node.lineno, message))
            if name.startswith("subprocess."):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        findings.append(_finding("high", "shell_injection", node.lineno,
                                                 "subprocess called with shell=True"))
        elif isinstance(node, ast.Assert) and isinstance(node.test, ast.Tuple):
            findings.append(_finding("medium", "assert_tuple", node.lineno,
                                     "assert on a tuple is always true"))
        elif isinstance(node, ast.Compare):
            for op, right in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(right, ast.Constant) and right.value is None:
                    findings.append(_finding("low", "none_comparison", node.lineno,
                                             "Compare with None using `is` / `is not`"))
    return findings


def analyze_source(path: str, source: str) -> list[dict]:
    """Return findings sorted by severity then line: [{severity, rule, line, message}]."""
    findings: list[dict] = []
    if path.endswith(".py"):
        findings.extend(_python_findings(source))

    for number, line in enumerate(source.splitlines(), start=1):
        for severity, rule, pattern, message in _LINE_PATTERNS:
            if rule.startswith("js_") and path.endswith(".py"):
                continue
            if pattern.search(line):
                findings.append(_finding(severity, rule, number, message))

    for secret in detect_secrets(source):
        findings.append(_finding("high", "hardcoded_secret", secret["line"],
                                 f"Possible hardcoded secret ({secret['type']})"))

    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda f: (order[f["severity"]], f["line"]))
    return findings
