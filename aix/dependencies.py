"""HTTP session and workspace dependencies shared by the API routers."""

from decimal import Decimal
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .db import database, utcnow
from .models import LoginSession, User
from .services.accounts import SANDBOX_EMAIL_SUFFIX, find_workspace, token_digest, workspace_options

DB = Annotated[Session, Depends(database)]
PriceBound = Annotated[Decimal | None, Query(ge=0, max_digits=20, decimal_places=8)]
bearer = HTTPBearer(auto_error=False)


def session_key(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> str:
    if auth and len(auth.credentials) == 43 and auth.credentials.isascii():
        return token_digest(auth.credentials)
    raise HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})


def load_session(db: Session, key: str, *, edit: bool = False) -> LoginSession:
    session = db.get(LoginSession, key, with_for_update={"read": not edit}, populate_existing=True)
    if session is None or session.expires_at <= utcnow():
        raise HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})
    return session


def active_session(db: DB, key: Annotated[str, Depends(session_key)]) -> LoginSession:
    return load_session(db, key)


def editing_session(db: DB, key: Annotated[str, Depends(session_key)]) -> LoginSession:
    return load_session(db, key, edit=True)


ActiveSession = Annotated[LoginSession, Depends(active_session)]
EditingSession = Annotated[LoginSession, Depends(editing_session)]


def account_user(db: DB, session: ActiveSession) -> User:
    user = db.get(User, session.user_id)
    if user is None or user.operator_duty == "disabled" or user.email.casefold().endswith(SANDBOX_EMAIL_SUFFIX):
        raise HTTPException(401, "Valid bearer token required", headers={"WWW-Authenticate": "Bearer"})
    return user


AccountUser = Annotated[User, Depends(account_user)]


def scoped_user(
    db: Session, session: LoginSession, request: Request | None = None, *, financial_write: bool = False,
) -> User:
    user = account_user(db, session)
    current = find_workspace(workspace_options(db, user), session.organization_id, session.workspace)
    if current is None:
        raise HTTPException(404, "Workspace no longer available")
    if request is not None:
        if user.operator_duty == "finance" and request.method not in ("GET", "HEAD") and not financial_write:
            raise HTTPException(403, "Operations duty required")
        expected = request.headers.get("X-AIX-Workspace")
        if expected is not None and expected != f"{current.organization_id or ''}:{current.mode}":
            raise HTTPException(403, "Workspace changed")
        if not user.is_operator and any(value != current.organization_id
                                        for value in request.query_params.getlist("organization_id")):
            raise HTTPException(404, "Organization not found")
    # These two attributes live only on this request's ORM instance.
    user.organization_id = current.organization_id
    user.workspace = current.mode
    return user


def recheck_workspace(db: Session, token_hash: str, organization_id: str | None, mode: str) -> User:
    session = load_session(db, token_hash)
    if (session.organization_id, session.workspace) != (organization_id, mode):
        raise HTTPException(403, "Workspace changed")
    return scoped_user(db, session)


def current_user(db: DB, session: ActiveSession, request: Request) -> User:
    return scoped_user(db, session, request)


CurrentUser = Annotated[User, Depends(current_user)]


def catalog_user(db: DB, request: Request, auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if "authorization" not in request.headers:
        return None
    return scoped_user(db, load_session(db, session_key(auth)), request)


CatalogUser = Annotated[User | None, Depends(catalog_user)]


def operator(user: CurrentUser) -> User:
    if not user.is_operator:
        raise HTTPException(403, "Operator access required")
    return user


Operator = Annotated[User, Depends(operator)]


def operations_operator(user: Operator) -> User:
    if user.operator_duty == "finance":
        raise HTTPException(403, "Operations duty required")
    return user


OperationsOperator = Annotated[User, Depends(operations_operator)]


def duty_user(db: DB, session: ActiveSession, request: Request) -> User:
    return scoped_user(db, session, request, financial_write=True)


DutyUser = Annotated[User, Depends(duty_user)]


def any_operator(user: DutyUser) -> User:
    return operator(user)


AnyOperator = Annotated[User, Depends(any_operator)]


def finance_operator(user: AnyOperator) -> User:
    if user.operator_duty == "operations":
        raise HTTPException(403, "Platform finance duty required")
    return user


FinanceOperator = Annotated[User, Depends(finance_operator)]
