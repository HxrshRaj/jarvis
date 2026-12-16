from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import session_token, verify_token

CSRF_HEADER = "X-Jarvis-CSRF"


def current_user(request: Request, authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> User:
    """Bearer token (API clients) or the browser's httpOnly session cookie."""
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated",
                                 headers={"WWW-Authenticate": "Bearer"})
    token, from_cookie = session_token(request)
    if not token:
        raise unauthorized
    # Browsers attach cookies to requests other sites trigger, but those sites cannot add this header: it forces a CORS
    # preflight, which is refused. SameSite=Lax already blocks most of these; this covers the rest.
    if from_cookie and request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing {CSRF_HEADER} header")
    user_id = verify_token(token)
    user = db.get(User, user_id) if user_id else None
    if user is None:
        raise unauthorized
    return user
