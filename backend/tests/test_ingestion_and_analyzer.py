from app.modules.agents.analyzer import analyze_source
from app.modules.ingestion.parsers import parse_source


def test_python_parser_extracts_structure():
    source = '''
import os
from fastapi import FastAPI

class UserService(Base):
    """Handles users."""
    def get(self, user_id):
        return user_id
    async def create(self, name):
        return name

@app.get("/items")
async def list_items(limit):
    """List items."""
    return []
'''
    result = parse_source("a.py", "python", source)
    assert [f["name"] for f in result["functions"]] == ["list_items"]
    assert result["functions"][0]["is_async"] is True
    assert result["functions"][0]["decorators"] == ["app.get"]
    cls = result["classes"][0]
    assert cls["name"] == "UserService" and cls["bases"] == ["Base"]
    assert [m["name"] for m in cls["methods"]] == ["get", "create"]
    assert {i["module"] for i in result["imports"]} == {"os", "fastapi"}


def test_javascript_and_typescript_parsers():
    js = 'import x from "lib";\nexport function App({ title }) { return null; }\nconst add = (a, b) => a + b;\nclass Cart extends Base { total() { return 1; } }\n'
    result = parse_source("a.jsx", "javascript", js)
    assert {f["name"] for f in result["functions"]} == {"App", "add"}
    assert result["classes"][0]["name"] == "Cart"
    assert result["classes"][0]["methods"][0]["name"] == "total"
    assert result["imports"][0]["module"] == "lib"

    ts = "export class UserService { find(id: number): string { return ''; } }\nexport async function load(url: string): Promise<void> {}\n"
    result = parse_source("b.ts", "typescript", ts)
    assert result["classes"][0]["name"] == "UserService"
    assert result["functions"][0]["name"] == "load" and result["functions"][0]["args"] == ["url"]


def test_unparsed_languages_return_none():
    assert parse_source("a.md", "markdown", "# hi") is None


def test_analysis_statistics(repo):
    stats = repo["index_stats"]
    assert repo["status"] == "indexed"
    assert stats["functions"] == 10 and stats["classes"] == 2
    assert stats["languages"]["python"] == 5 and stats["languages"]["javascript"] == 1


def test_static_analyzer_finds_the_planted_problems():
    cart = "def total(prices, seen=[]):\n    return eval('1')\n"
    rules = {f["rule"] for f in analyze_source("cart.py", cart)}
    assert {"mutable_default", "dangerous_call"} <= rules

    auth = 'import hashlib\nKEY = "sk-live-9f8e7d6c5b4a3f2e1d0c9b8a7f6e5d4c"\ntry:\n    x = 1\nexcept:\n    pass\nh = hashlib.md5(b"x")\n'
    findings = analyze_source("auth.py", auth)
    rules = {f["rule"] for f in findings}
    assert {"hardcoded_secret", "bare_except", "swallowed_exception", "dangerous_call"} <= rules
    assert findings[0]["severity"] == "high"  # sorted by severity

    sql = "cursor.execute(\"SELECT * FROM t WHERE name = '%s'\" % name)\n"
    assert "sql_injection" in {f["rule"] for f in analyze_source("orders.py", sql)}

    assert analyze_source("ok.py", "def add(a, b):\n    return a + b\n") == []
    assert analyze_source("bad.py", "def broken(:\n")[0]["rule"] == "syntax_error"
