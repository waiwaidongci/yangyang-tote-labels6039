from fastapi import APIRouter, Depends

from src.config import settings
from src.errors import Problem
from src.models import audit, get_repository
from src.principal import current_user
from src.schemas.auth import AccessToken, Credentials
from src.security import issue_token, password_matches


router = APIRouter(prefix="/auth", tags=["Access"])


@router.post("/login", response_model=AccessToken)
def login(data: Credentials):
    username = data.username.lower()
    repo = get_repository()
    user = repo.user_by_username(username)
    if not password_matches(data.password, user["password_hash"] if user else None):
        raise Problem(401, "bad_credentials", "Verify the username and password.")
    audit.record(user["id"], "auth.login", user["id"], {})
    return {"access_token": issue_token(str(user["id"])), "role": user["role"],
            "expires_in": settings.token_seconds}


@router.get("/me")
def me(user=Depends(current_user)):
    return user
