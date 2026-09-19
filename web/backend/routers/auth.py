"""Auth router: 登录 / setup / 注销 / 当前用户。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from .. import auth, database
from ..deps import DB_PATH
from ..schemas import LoginRequest, SetupRequest, UserView

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/status")
def auth_status() -> dict:
    return auth.auth_status(DB_PATH)


@router.post("/setup", response_model=UserView)
def setup(req: SetupRequest, response: Response) -> UserView:
    if database.count_users(DB_PATH) > 0:
        from fastapi import HTTPException
        raise HTTPException(400, "已经初始化过账号")
    user_id = database.create_user(DB_PATH, req.username, auth.hash_password(req.password))
    token = auth.make_token(user_id)
    response.set_cookie(
        auth.COOKIE_NAME, token,
        httponly=True, samesite="lax", max_age=auth.JWT_TTL_SECONDS, path="/",
    )
    user = database.get_user_by_id(DB_PATH, user_id)
    return UserView.from_row(user)


@router.post("/login", response_model=UserView)
def login(req: LoginRequest, response: Response) -> UserView:
    user = database.get_user_by_username(DB_PATH, req.username)
    if not user or not auth.verify_password(req.password, user["password_hash"]):
        from fastapi import HTTPException
        raise HTTPException(401, "用户名或密码错误")
    token = auth.make_token(user["id"])
    response.set_cookie(
        auth.COOKIE_NAME, token,
        httponly=True, samesite="lax", max_age=auth.JWT_TTL_SECONDS, path="/",
    )
    return UserView.from_row(user)


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me", response_model=UserView)
def me(user: dict = Depends(auth.get_current_user)) -> UserView:
    return UserView.from_row(user)
