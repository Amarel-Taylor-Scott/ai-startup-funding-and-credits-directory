import ast
from pathlib import Path

ALLOWED_NUMBERS = {0, 1, -1, 0.0, 1.0}


def test_zero_hardcoded_numeric_literals_ast_gate():
    script = Path(__file__).parent.parent / "scripts" / "update_index.py"
    tree = ast.parse(script.read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            if node.value not in ALLOWED_NUMBERS:
                offenders.append(f"{script.name}:{node.lineno}:{node.value}")
    assert not offenders, f"Hardcoded numeric literals found: {offenders}"
