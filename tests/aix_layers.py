"""Offline dependency rules. Includes local imports inside functions and dynamic JS page imports."""

import ast
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path
import re
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "AIX-UI-SVG-Sources" / "app"


def imports(path, package):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            source = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                candidate = f"{source}.{alias.name}"
                if source.split(".")[0] == "aix" and (
                    source == "aix" or ROOT.joinpath(*candidate.split(".")).with_suffix(".py").is_file()
                ):
                    yield candidate
                else:
                    yield source


def python_graph():
    graph = {}
    routers = set()
    for path in sorted((ROOT / "aix").rglob("*.py")):
        module = ".".join(path.relative_to(ROOT).with_suffix("").parts)
        package = module.rsplit(".", 1)[0]
        key = module.removesuffix(".__init__")
        graph[key] = set(imports(path, package))
        if re.search(r"^\w+\s*=\s*APIRouter\(", path.read_text(encoding="utf-8"), re.M):
            routers.add(key)
    graph["migrations.env"] = set(imports(ROOT / "migrations/env.py", "migrations"))
    return graph, routers


def web_graph():
    # Both static imports and the literal import() calls used by main.js.
    pattern = r"""(?:\bfrom\s*|\bimport\s*(?:\(\s*)?)['"]\./([^'"]+\.js)['"]"""
    return {path.name: set(re.findall(pattern, path.read_text(encoding="utf-8")))
            for path in sorted(WEB.glob("*.js"))}


def check_cycles(graph, failures):
    try:
        tuple(TopologicalSorter({key: sorted(nodes) for key, nodes in graph.items()}).static_order())
    except CycleError as err:
        failures.append("cycle: " + " -> ".join(err.args[1]))


def main():
    graph, routers = python_graph()
    failures = []
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared = {re.match(r"[\w.-]+", item).group().lower() for item in project["dependencies"]}
    distribution = {"PIL": "pillow"}
    for name, dependencies in graph.items():
        group = name.partition(".")[2].partition(".")[0]
        for target in dependencies:
            package = target.split(".")[0]
            local = package == "aix"
            if (not local and package not in sys.stdlib_module_names
                    and distribution.get(package, package) not in declared):
                failures.append(f"undeclared dependency: {name} -> {package}")
            if group == "adapters" and (package in {"fastapi", "starlette", "sqlalchemy", "psycopg"} or (
                local and target.split(".")[1] not in {"adapters", "domain", "errors", "settings"}
            )):
                failures.append(f"adapter depends on application or storage: {name} -> {target}")
            if local and target not in graph:
                failures.append(f"missing {target} in {name}")
            if name != "aix.main" and target in routers:
                failures.append(f"endpoint dependency: {name} -> {target}")
            if name != "aix.main" and target == "aix.main":
                failures.append(f"application startup dependency: {name} -> {target}")
            if group in {"models", "db", "services", "domain", "audit", "env"}:
                if package in {"fastapi", "starlette", "httpx", "uvicorn"}:
                    failures.append(f"web dependency: {name} -> {target}")
                if local and target.split(".")[1] not in {"models", "db", "domain", "services", "audit", "errors", "settings"}:
                    failures.append(f"outer layer: {name} -> {target}")
            if group in {"models", "db", "env"} and local and target.split(".")[1] not in {"models", "db", "settings"}:
                failures.append(f"persistence dependency: {name} -> {target}")
            if group == "domain" and (package in {"sqlalchemy", "psycopg", "alembic"} or (
                local and target.split(".")[1] not in {"domain", "errors"}
            )):
                failures.append(f"impure rule: {name} -> {target}")
    check_cycles(graph, failures)
    # All purchase writes belong to the service that coordinates the lock, audit and commit.
    purchase = ast.parse((ROOT / "aix/procurement.py").read_text(encoding="utf-8"))
    for node in ast.walk(purchase):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "db"
                and node.func.attr in {"add", "add_all", "delete", "commit", "flush", "rollback"}):
            failures.append(f"transaction in procurement route: db.{node.func.attr} at line {node.lineno}")
    web = web_graph()
    pages = {"main.js", "market.js", "solutions.js", "orders.js", "monitor.js", "trade.js", "wallet.js", "supplier.js", "operations.js"}
    for name, dependencies in web.items():
        for target in dependencies:
            if target not in web:
                failures.append(f"missing JS file: {name} -> {target}")
        if name != "main.js":
            for target in pages & dependencies:
                failures.append(f"page dependency: {name} -> {target}")
    check_cycles(web, failures)
    assert not failures, "\n".join(sorted(set(failures)))
    print(f"PASS {len(graph)} Python modules, {len(routers)} endpoint modules, {len(web)} JS modules, acyclic")


if __name__ == "__main__":
    main()
