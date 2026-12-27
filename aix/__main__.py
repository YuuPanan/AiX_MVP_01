from argparse import ArgumentParser
from getpass import getpass
import json

import uvicorn
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .adapters.provider import provider_review
from .db import engine
from .errors import BusinessError
from .readiness import operator_plan, run_checks
from .services.accounts import OPERATOR_DUTIES, change_operator_duty, create_operator
from .settings import WEB_LOOP


def main() -> None:
    parser = ArgumentParser(description="AIX local administration")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("provider-check", help="Validate planned provider slots offline without a database or API call")
    commands.add_parser("preflight", help="Check the local release, roles and market configuration without trading")
    operator = commands.add_parser("operator", help="Create a platform operator")
    operator.add_argument("email")
    operator.add_argument("--duty", choices=OPERATOR_DUTIES, default="operations")
    plan = commands.add_parser("operator-plan", help="Preview a staff change, active sessions and handover counts")
    plan.add_argument("email")
    plan.add_argument("--duty", required=True, choices=(*OPERATOR_DUTIES, "disabled"))
    change = commands.add_parser("operator-duty", help="Change a platform duty and revoke old sessions")
    change.add_argument("email")
    change.add_argument("--duty", required=True, choices=(*OPERATOR_DUTIES, "disabled"))
    change.add_argument("--reason", required=True)
    change.add_argument("--expected-duty", choices=(*OPERATOR_DUTIES, "disabled"))
    serve = commands.add_parser("serve", help="Run the pilot API and SVG workbench on loopback")
    serve.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.command == "provider-check":
        _, report = provider_review()
        print(json.dumps(report))
        if report["status"] == "blocked":
            raise SystemExit(2)
        return
    if args.command == "preflight":
        try:
            report = run_checks()
        except (RuntimeError, BusinessError, SQLAlchemyError, ValueError, OSError):
            report = {"status": "blocked", "blockers": ["installation"]}
        print(json.dumps(report))
        if report["blockers"]:
            raise SystemExit(2)
        return
    if args.command == "serve":
        if not 1 <= args.port <= 65535:
            parser.error("--port must be between 1 and 65535")
        uvicorn.run("aix.main:app", host="127.0.0.1", port=args.port, lifespan="on",
                    access_log=False, proxy_headers=False, loop=WEB_LOOP)
        return
    if args.command == "operator-plan":
        try:
            print(json.dumps(operator_plan(args.email, args.duty)))
        except BusinessError as error:
            parser.exit(2, error.detail + "\n")
        except (ValueError, RuntimeError, SQLAlchemyError, OSError):
            parser.exit(2, "Check the staff account and local database configuration\n")
        return
    if args.command == "operator-duty":
        with Session(engine()) as db:
            try:
                change_operator_duty(db, args.email, args.duty, args.reason, expected_duty=args.expected_duty)
                db.commit()
            except ValueError as error:
                parser.exit(2, f"{error}\n")
        print("Operator duty applied")
        return
    password = getpass("Password: ")
    if password != getpass("Repeat password: "):
        parser.exit(2, "Passwords differ\n")
    with Session(engine()) as db:
        try:
            create_operator(db, args.email, password, duty=args.duty)
            db.commit()
        except ValidationError:
            parser.exit(2, "Invalid email or password\n")
        except (BusinessError, ValueError) as error:
            parser.exit(2, f"{getattr(error, 'detail', error)}\n")
    print("Operator created")


if __name__ == "__main__":
    main()
