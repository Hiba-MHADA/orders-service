import os

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
KEY = os.getenv("JWT_KEY", "")
bearer = HTTPBearer(auto_error=False)


def current_user(cred: HTTPAuthorizationCredentials = Depends(bearer)) -> dict:
    if cred is None:
        raise HTTPException(401, "Authentication required")
    try:
        claims = jwt.decode(
            cred.credentials, KEY, algorithms=[ALGORITHM],
            options={"require": ["sub", "exp"]},
        )
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Invalid or expired token")
    return {
        "id": claims["sub"],
        "role": str(claims.get("role", "customer")).lower(),
        "headers": {"Authorization": f"Bearer {cred.credentials}"},
    }


def check_owner(user: dict, owner_id: str) -> None:
    if user["role"] != "admin" and user["id"] != owner_id:
        raise HTTPException(403, "Access denied")


def require_admin(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Admin role required")
    return user
