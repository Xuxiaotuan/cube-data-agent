from __future__ import annotations

import ast
from pathlib import Path

from app.cube.contracts import EvidencePack, ResultEvidence


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = REPOSITORY_ROOT / "app"
POSTGRES_ADAPTER = APP_ROOT / "infrastructure" / "postgres_ontology_gateway.py"
PROTECTED_MODULE_NAMES = {"actions", "evidence", "ontology", "infrastructure"}
POSTGRES_DRIVERS = {"asyncpg", "psycopg", "psycopg_pool", "psycopg2", "sqlalchemy"}


def test_cube_evidence_pack_public_schema_is_frozen() -> None:
    assert tuple(EvidencePack.model_fields) == (
        "intent",
        "query_summary",
        "row_count",
        "result_sets",
        "key_values",
        "calculations",
        "time_range",
        "semantic_context",
        "warnings",
    )
    assert tuple(ResultEvidence.model_fields) == (
        "query_id",
        "purpose",
        "columns",
        "rows",
        "row_count",
    )


def _forbidden_import_violations(app_root: Path, allowed_postgres_adapters: set[Path]) -> list[str]:
    violations: list[str] = []

    for path in app_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported: list[str] = []
            if isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported = [node.module]
            for module in imported:
                is_postgres_driver = any(
                    module == driver or module.startswith(f"{driver}.")
                    for driver in POSTGRES_DRIVERS
                )
                in_protected_module = path.relative_to(app_root).parts[0] in PROTECTED_MODULE_NAMES
                is_cube_client = module == "app.cube.client" or module.startswith("app.cube.client.")
                if is_postgres_driver and path not in allowed_postgres_adapters:
                    violations.append(f"{path.relative_to(app_root)}:{node.lineno} -> {module}")
                elif is_cube_client and in_protected_module:
                    violations.append(f"{path.relative_to(app_root)}:{node.lineno} -> {module}")

    return violations


def test_l5_modules_cannot_bypass_cube_or_open_postgres() -> None:
    violations = _forbidden_import_violations(APP_ROOT, {POSTGRES_ADAPTER})

    assert violations == [], "L5 modules bypass the governed Cube boundary:\n" + "\n".join(violations)


def test_postgres_drivers_are_rejected_everywhere_except_the_infrastructure_adapter(tmp_path: Path) -> None:
    """Breaks if API or domain code can add a direct PostgreSQL driver import."""
    app_root = tmp_path / "app"
    adapter = app_root / "infrastructure" / "postgres_ontology_gateway.py"
    api = app_root / "api.py"
    adapter.parent.mkdir(parents=True)
    adapter.write_text("import psycopg_pool\n", encoding="utf-8")
    api.write_text("import psycopg_pool\n", encoding="utf-8")

    assert _forbidden_import_violations(app_root, {adapter}) == ["api.py:1 -> psycopg_pool"]
