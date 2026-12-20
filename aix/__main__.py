from argparse import ArgumentParser
from getpass import getpass

import uvicorn
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session

from .db import engine
from .identity import create_operator


def main() -> None:
    parser = ArgumentParser(description="AIX local administration")
    commands = parser.add_subparsers(dest="command", required=True)
    operator = commands.add_parser("operator", help="Create a platform operator")
    operator.add_argument("email")
    serve = commands.add_parser("serve", help="Run the pilot API and SVG workbench on loopback")
    serve.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.command == "serve":
        if not 1 <= args.port <= 65535:
            parser.error("--port must be between 1 and 65535")
        uvicorn.run("aix.main:app", host="127.0.0.1", port=args.port, lifespan="on",
                    access_log=False, proxy_headers=False)
        return
    password = getpass("Password: ")
    if password != getpass("Repeat password: "):
        parser.exit(2, "Passwords differ\n")
    with Session(engine()) as db:
        try:
            create_operator(db, args.email, password)
            db.commit()
        except ValidationError:
            parser.exit(2, "Invalid email or password\n")
        except (HTTPException, ValueError) as error:
            parser.exit(2, f"{getattr(error, 'detail', error)}\n")
    print("Operator created")


if __name__ == "__main__":
    main()
