#!/usr/bin/env python3
"""Offline maintenance checks for US Stocks Scanner (Swing).

Safety contract:
- Standard-library only; never imports the production bot.
- No network, Telegram, Render, broker, or database connections.
- Never prints secret values; reports presence only.
- REPAIR is advisory/dry-run only. This tool never changes project files.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_FILES = ("bot.py", "market_data.py", "requirements.txt")
REQUIRED_ENV_KEYS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_WEBHOOK_SECRET", "DATABASE_URL")
REQUIRED_PACKAGES = ("flask", "requests", "gunicorn", "yfinance", "pandas", "psycopg", "pillow")


def check_files(root: Path = ROOT) -> list[dict[str, Any]]:
    results = []
    for name in REQUIRED_FILES:
        path = root / name
        results.append({
            "check": f"required_file:{name}",
            "status": "PASS" if path.is_file() else "FAIL",
            "detail": "present" if path.is_file() else "missing",
        })
    return results


def check_python_syntax(root: Path = ROOT) -> list[dict[str, Any]]:
    results = []
    excluded = {".git", ".venv", "venv", "__pycache__", "site-packages"}
    for path in sorted(root.rglob("*.py")):
        if any(part in excluded for part in path.parts):
            continue
        try:
            source = path.read_text(encoding="utf-8")
            ast.parse(source, filename=str(path))
            results.append({"check": f"python_syntax:{path.relative_to(root)}",
                            "status": "PASS", "detail": "AST parse succeeded"})
        except (OSError, UnicodeError, SyntaxError) as exc:
            results.append({"check": f"python_syntax:{path.relative_to(root)}",
                            "status": "FAIL", "detail": f"{type(exc).__name__}: {exc}"})
    if not results:
        results.append({"check": "python_syntax", "status": "WARN",
                        "detail": "no Python files found"})
    return results


def check_requirements(root: Path = ROOT) -> list[dict[str, Any]]:
    path = root / "requirements.txt"
    if not path.is_file():
        return [{"check": "requirements", "status": "FAIL", "detail": "requirements.txt missing"}]
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        return [{"check": "requirements", "status": "FAIL",
                 "detail": f"cannot read requirements: {type(exc).__name__}"}]
    normalized = {
        line.strip().split("=", 1)[0].split("[", 1)[0].lower()
        for line in lines
        if line.strip() and not line.lstrip().startswith("#")
    }
    missing = [name for name in REQUIRED_PACKAGES if name not in normalized]
    return [{"check": "requirements",
             "status": "PASS" if not missing else "WARN",
             "detail": "required runtime packages declared" if not missing
                       else "possibly missing: " + ", ".join(missing)}]


def check_environment_presence() -> list[dict[str, Any]]:
    return [{
        "check": f"environment_presence:{key}",
        "status": "PASS" if bool(os.environ.get(key, "").strip()) else "WARN",
        "detail": "present (value withheld)" if bool(os.environ.get(key, "").strip())
                  else "not present in this local process; Render values are not inspected",
    } for key in REQUIRED_ENV_KEYS]


def build_report(root: Path = ROOT) -> dict[str, Any]:
    checks = (
        check_files(root)
        + check_python_syntax(root)
        + check_requirements(root)
        + check_environment_presence()
    )
    failed = sum(item["status"] == "FAIL" for item in checks)
    warned = sum(item["status"] == "WARN" for item in checks)
    return {
        "project": "US Stocks Scanner — Swing",
        "mode": "offline",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "root": str(root),
        "safety": {
            "network_used": False,
            "database_accessed": False,
            "production_bot_imported": False,
            "secret_values_recorded": False,
            "repairs_applied": False,
        },
        "summary": {"checks": len(checks), "failed": failed, "warnings": warned,
                    "passed": len(checks) - failed - warned},
        "checks": checks,
    }


def repair_plan(report: dict[str, Any]) -> list[str]:
    """Return suggestions only; no file or environment mutation is permitted."""
    plan = []
    for item in report["checks"]:
        if item["status"] == "FAIL":
            plan.append(f"Review and correct: {item['check']} ({item['detail']})")
        elif item["status"] == "WARN":
            plan.append(f"Manually verify: {item['check']} ({item['detail']})")
    return plan or ["No maintenance action suggested by offline checks."]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("CHECK", "DIAGNOSE", "REPAIR", "REPORT"),
                        default="CHECK")
    parser.add_argument("--report", default="swing_maintenance_report.json",
                        help="local report path (used only with REPORT)")
    parser.add_argument("--root", default=str(ROOT), help="project root to inspect")
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    report = build_report(root)
    print(json.dumps(report, indent=2, ensure_ascii=False))

    if args.mode == "REPAIR":
        print("\nDRY-RUN REPAIR PLAN (no changes will be made):")
        for item in repair_plan(report):
            print(f"- {item}")
    elif args.mode == "REPORT":
        destination = Path(args.report).expanduser().resolve()
        destination.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
        print(f"\nReport written locally: {destination}")

    return 1 if report["summary"]["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
