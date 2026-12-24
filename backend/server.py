import argparse
from getpass import getpass
import base64
import binascii
from contextlib import closing
from datetime import datetime, timezone
import hashlib
from hmac import compare_digest
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import secrets
import sqlite3
import struct
import time
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit


BACKEND = Path(__file__).resolve().parent
PROJECT = BACKEND.parent
FRONTEND = (PROJECT / "frontend").resolve()
ADMIN_PAGES = (BACKEND / "admin").resolve()
DATA_DIR = PROJECT / "database"
SCHEMA_PATH = DATA_DIR / "schema.sql"
ADMIN_FILES = {"admin.html", "admin.js", "admin-logo.jpg"}
ROLES = ("need", "give")
MARKET_CATEGORY_ALIASES = {
    "need": {
        "找开发": "开发",
        "找指导": "指导",
        "找产品与服务": "产品和服务",
        "产品与服务": "产品和服务",
    },
    "give": {
        "提供技术": "技术入驻",
        "提供指导": "指导入驻",
        "提供产品与服务": "产品与服务入驻",
        "提供产品和服务": "产品与服务入驻",
        "其他供给": "其他入驻",
        "其他提供": "其他入驻",
    },
}
WISH_CATEGORY = "许愿池"
DEFAULT_AVATAR_URL = "/avatars/1.png"
COOKIE = "wish_pool_session"
ADMIN_COOKIE = "wish_pool_admin_session"
ADMIN_TOKEN_PREFIX = "admin."
SESSION_AGE = 7 * 86400
SUBMISSION_RECEIPT_AGE = 86400
KEYED_SUBMISSIONS = {"/api/posts", "/api/messages", "/api/inbox", "/api/admin/inbox", "/api/support/messages"}
SUBMISSION_KEY_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", re.ASCII | re.I)
MAX_BODY = 32 * 1024
MAX_AVATAR_BYTES = 320 * 1024
MAX_PROFILE_BODY = 448 * 1024
MAX_AVATAR_SIDE = 256
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PUBLIC_WISH_QUEUE_CONDITION = "p.role = 'need' AND p.category = :wish_category AND p.active = 1 AND owner.active = 1"
PUBLIC_MEMBER_CONDITION = f"""
    u.active = 1 AND (
        EXISTS (SELECT 1 FROM market_posts AS p WHERE p.user_id = u.id AND p.active = 1)
        OR EXISTS (
            SELECT 1 FROM post_comments AS c
            JOIN market_posts AS p ON p.id = c.post_id
            JOIN users AS owner ON owner.id = p.user_id
            WHERE c.user_id = u.id AND p.active = 1 AND owner.active = 1
        )
        OR EXISTS (
            SELECT 1 FROM wish_queue AS q
            JOIN market_posts AS p ON p.id = q.post_id
            JOIN users AS owner ON owner.id = p.user_id
            WHERE q.user_id = u.id AND {PUBLIC_WISH_QUEUE_CONDITION}
        )
    )
"""


class ApiError(Exception):
    def __init__(self, status, message, *, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def text_field(value, label, limit, *, multiline=False):
    if isinstance(value, str):
        value = value.strip()
        if 1 <= len(value) <= limit and not any(
            unicodedata.category(char).startswith("C")
            and not (multiline and char in "\r\n\t")
            for char in value
        ):
            return value
    raise ApiError(400, f"{label}需要为 1–{limit} 个有效字符")


def username_field(value, *, label="账号"):
    if isinstance(value, str):
        value = unicodedata.normalize("NFKC", value)
    username = text_field(value, label, 40)
    return username, username.casefold()


def password_field(value, *, new=False):
    minimum = 8 if new else 1
    if not isinstance(value, str) or not minimum <= len(value) <= 128:
        message = "密码需要为 8–128 个字符" if new else "请输入密码"
        raise ApiError(400, message)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ApiError(400, "密码包含无效字符") from None
    return value


def optional_phone(value):
    if isinstance(value, str):
        value = unicodedata.normalize("NFKC", value).strip()
        if not value:
            return None
        if len(value) <= 32 and re.fullmatch(r"\+?[0-9 ()-]+", value):
            digits = re.sub(r"[^0-9]", "", value)
            if 7 <= len(digits) <= 15:
                return ("+" if value.startswith("+") else "") + digits
    raise ApiError(400, "请输入有效的手机号")


def password_hash(value, salt):
    return hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"), salt, 600_000)


def role_field(value):
    if value not in ROLES:
        raise ApiError(400, "请选择需求方或技术提供方")
    return value


def token_hash(token):
    return hashlib.sha256(token.encode("ascii")).digest()


def user_output(row):
    role = "member" if row["neutral"] else row["role"]
    return {"id": row["id"], "username": row["username"], "role": role}


def member_profile(db, user_id):
    return db.execute(
        "SELECT nickname, avatar_choice, avatar_version, wechat FROM member_profiles WHERE user_id = ?", (user_id,),
    ).fetchone()


def avatar_url(choice, version, upload_path):
    if version:
        return f"{upload_path}?v={version}"
    return f"/avatars/{choice}.png" if choice else DEFAULT_AVATAR_URL


def member_avatar_url(user_id, choice, version, *, admin=False):
    path = f"/api/admin/avatars/{user_id}" if admin else f"/api/members/{user_id}/avatar"
    return avatar_url(choice, version, path)


def author_output(row, *, admin=False):
    author = dict(row)
    author["nickname"] = author["nickname"] or author["username"]
    author["avatarUrl"] = member_avatar_url(
        author["userId"], author.pop("avatar_choice"), author.pop("avatar_version"), admin=admin,
    )
    return author


def member_author(db, user, *, personal=False):
    profile = member_profile(db, user["id"])
    choice, version = (profile["avatar_choice"], profile["avatar_version"]) if profile else (None, None)
    url = avatar_url(choice, version, "/api/profile/avatar") if personal else member_avatar_url(user["id"], choice, version)
    return {
        "userId": user["id"], "username": user["username"],
        "nickname": (profile["nickname"] or user["username"]) if profile else user["username"],
        "avatarUrl": url,
    }


def with_member_profile(db, user):
    profile = member_profile(db, user["id"])
    nickname = (profile["nickname"] or "") if profile else ""
    choice = profile["avatar_choice"] if profile else 1
    version = profile["avatar_version"] if profile else None
    return {
        **user, "nickname": nickname or user["username"], "customNickname": nickname,
        "avatarChoice": choice, "avatarUrl": avatar_url(choice, version, "/api/profile/avatar"),
        "wechat": (profile["wechat"] or "") if profile else "",
    }


def revoke(db, token):
    if token:
        db.execute("DELETE FROM sessions WHERE token = ?", (token_hash(token),))


def sign_in(db, user, previous_token):
    revoke(db, previous_token)
    now = int(time.time())
    db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
    token = secrets.token_urlsafe(32)
    if user["role"] == "admin":
        token = ADMIN_TOKEN_PREFIX + token
    else:
        login_at = datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")
        db.execute(
            """INSERT INTO member_logins (user_id, first_login_at, last_login_at) VALUES (?, ?, ?)
               ON CONFLICT (user_id) DO UPDATE SET last_login_at = excluded.last_login_at""",
            (user["id"], login_at, login_at),
        )
    db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token_hash(token), user["id"], now + SESSION_AGE))
    return token


def get_user(db, token, *, admin=False):
    if not token or admin != token.startswith(ADMIN_TOKEN_PREFIX):
        return None
    return db.execute(
        """SELECT u.*, m.user_id IS NOT NULL AS neutral FROM users AS u
           JOIN sessions AS s ON s.user_id = u.id LEFT JOIN neutral_members AS m ON m.user_id = u.id
           WHERE s.token = ? AND s.expires > ? AND u.active = 1 AND (u.role = 'admin') = ?""",
        (token_hash(token), int(time.time()), admin),
    ).fetchone()


def require_user(user, *, admin=False):
    if user is None:
        raise ApiError(401, "请先登录")
    if admin and user["role"] != "admin":
        raise ApiError(403, "需要管理员权限")
    return user


def admin_exists(db):
    return db.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone() is not None


def name_is_claimed(db, key):
    return db.execute("SELECT 1 FROM account_names WHERE username_key = ?", (key,)).fetchone() is not None


def add_user(db, data, role):
    username, key = username_field(data.get("username"))
    password = password_field(data.get("password"), new=True)
    if role == "member":
        if not data.get("confirmPassword"):
            raise ApiError(400, "请再次输入密码")
        if password != data["confirmPassword"]:
            raise ApiError(400, "两次输入的密码不一致")
        wechat = text_field(data.get("wechat"), "微信号", 40)
        phone = optional_phone(data.get("phone", ""))
    if name_is_claimed(db, key) or (role == "member" and key == "admin"):
        raise ApiError(409, "这个账号已注册，请直接登录")
    # Keep the original role constraint intact. The separate membership record
    # distinguishes neutral accounts from legacy accounts that chose a role.
    stored_role = "need" if role == "member" else role
    salt = secrets.token_bytes(16)
    result = db.execute(
        """INSERT INTO users (username, username_key, salt, password, role, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (username, key, salt, password_hash(password, salt), stored_role, now_iso()),
    )
    db.execute("INSERT INTO account_names VALUES (?, ?)", (key, result.lastrowid))
    if role == "member":
        db.execute("INSERT INTO neutral_members VALUES (?)", (result.lastrowid,))
        db.execute(
            "INSERT INTO member_profiles (user_id, wechat, phone) VALUES (?, ?, ?)", (result.lastrowid, wechat, phone),
        )
    return {"id": result.lastrowid, "username": username, "role": role}


def lookup_user(db, key):
    return db.execute(
        """SELECT u.*, m.user_id IS NOT NULL AS neutral FROM users AS u
           LEFT JOIN neutral_members AS m ON m.user_id = u.id WHERE u.username_key = ?""",
        (key,),
    ).fetchone()


def verify_login(user, password, *, admin=False):
    password = password_field(password)
    if user and (user["role"] == "admin") != admin:
        user = None
    salt = user["salt"] if user else b"\0" * 16
    expected = user["password"] if user else b"\0" * 32
    if not compare_digest(password_hash(password, salt), expected) or not user:
        raise ApiError(401, "账号或密码有误")
    if not user["active"]:
        raise ApiError(403, "这个账号已停用，请联系管理员")
    return user_output(user)


def rename_account(db, user, data):
    username, key = username_field(data.get("username"))
    password = password_field(data.get("password"))
    if not compare_digest(password_hash(password, user["salt"]), user["password"]):
        raise ApiError(401, "当前密码有误")
    if key == "admin" and user["role"] != "admin":
        raise ApiError(409, "这个微信名不可使用")
    if db.execute(
        "SELECT 1 FROM account_names WHERE username_key = ? AND user_id <> ?", (key, user["id"])
    ).fetchone():
        raise ApiError(409, "这个微信名已被使用")
    db.execute("INSERT OR IGNORE INTO account_names VALUES (?, ?)", (key, user["id"]))
    db.execute("UPDATE users SET username = ?, username_key = ? WHERE id = ?", (username, key, user["id"]))
    return {**user_output(user), "username": username}


def png_avatar(value):
    if not isinstance(value, str):
        raise ApiError(400, "请上传有效的 PNG 头像")
    try:
        image = base64.b64decode(value, validate=True)
    except ValueError:
        raise ApiError(400, "请上传有效的 PNG 头像") from None
    if len(image) > MAX_AVATAR_BYTES:
        raise ApiError(413, "头像大小不能超过 320 KB")
    if len(image) < 33 or not image.startswith(PNG_SIGNATURE) or image[8:16] != b"\0\0\0\rIHDR":
        raise ApiError(400, "请上传有效的 PNG 头像")
    width, height = struct.unpack_from(">II", image, 16)
    if not 1 <= width <= MAX_AVATAR_SIDE or not 1 <= height <= MAX_AVATAR_SIDE:
        raise ApiError(400, "头像的宽高不能超过 256 像素")

    offset = len(PNG_SIGNATURE)
    has_image_data = False
    while offset + 12 <= len(image):
        size, chunk = struct.unpack_from(">I4s", image, offset)
        end = offset + 8 + size
        if end + 4 > len(image):
            break
        checksum, = struct.unpack_from(">I", image, end)
        if binascii.crc32(image[offset + 4:end]) != checksum:
            break
        offset = end + 4
        if chunk == b"IDAT" and size:
            has_image_data = True
        if chunk == b"IEND":
            if has_image_data and size == 0 and offset == len(image):
                return image
            break
    raise ApiError(400, "请上传有效的 PNG 头像")


def avatar_field(value):
    if isinstance(value, dict):
        if value.keys() == {"choice"}:
            choice = value["choice"]
            if type(choice) is int and 1 <= choice <= 9:
                return choice, None
        if value.keys() == {"image"}:
            return None, png_avatar(value["image"])
    raise ApiError(400, "请选择有效的默认头像或上传图片")


def save_profile(db, user, data):
    account = user_output(user)
    if "username" in data and username_field(data["username"])[0] != user["username"]:
        account = rename_account(db, user, data)
    if {"avatar", "nickname", "wechat"} & data.keys():
        db.execute("INSERT OR IGNORE INTO member_profiles (user_id) VALUES (?)", (user["id"],))
    if "wechat" in data:
        value = data["wechat"]
        wechat = None if isinstance(value, str) and not value.strip() else text_field(value, "微信号", 40)
        db.execute("UPDATE member_profiles SET wechat = ? WHERE user_id = ?", (wechat, user["id"]))
    if "nickname" in data:
        value = data["nickname"]
        nickname = None if isinstance(value, str) and not value.strip() else text_field(value, "昵称", 40)
        db.execute("UPDATE member_profiles SET nickname = ? WHERE user_id = ?", (nickname, user["id"]))
    if "avatar" in data:
        choice, image = avatar_field(data["avatar"])
        version = secrets.token_hex(8) if image is not None else None
        db.execute(
            "UPDATE member_profiles SET avatar_choice = ?, avatar_image = ?, avatar_version = ? WHERE user_id = ?",
            (choice, image, version, user["id"]),
        )
    return with_member_profile(db, account)


def read_avatar(db, user):
    profile = db.execute("SELECT avatar_image FROM member_profiles WHERE user_id = ?", (user["id"],)).fetchone()
    if not profile or profile["avatar_image"] is None:
        raise ApiError(404, "未上传头像")
    return profile["avatar_image"]


def public_member(db, user_id):
    row = db.execute(
        f"""SELECT u.id, u.username, p.nickname, p.avatar_choice, p.avatar_version
           FROM users AS u LEFT JOIN member_profiles AS p ON p.user_id = u.id
           WHERE u.id = :user_id AND u.role IN ('need', 'give') AND {PUBLIC_MEMBER_CONDITION}""",
        {"user_id": user_id, "wish_category": WISH_CATEGORY},
    ).fetchone()
    if not row:
        raise ApiError(404, "用户不存在")
    return {
        "id": row["id"], "username": row["username"], "nickname": row["nickname"] or row["username"],
        "avatarUrl": member_avatar_url(user_id, row["avatar_choice"], row["avatar_version"]),
    }


def read_member_avatar(db, user_id, version, *, admin=False):
    row = db.execute(
        f"""SELECT p.avatar_image FROM member_profiles AS p JOIN users AS u ON u.id = p.user_id
           WHERE u.id = :user_id AND u.role IN ('need', 'give') AND (:admin OR ({PUBLIC_MEMBER_CONDITION}))
             AND p.avatar_version = :version AND p.avatar_image IS NOT NULL""",
        {"user_id": user_id, "admin": admin, "version": version, "wish_category": WISH_CATEGORY},
    ).fetchone()
    if not row:
        raise ApiError(404, "未上传头像")
    return row["avatar_image"]


def get_activity(db):
    return dict(db.execute("SELECT number, draw_at AS drawAt FROM activity").fetchone())


def set_activity(db, data):
    number, draw_at = data.get("number"), data.get("drawAt")
    if type(number) is not int or not 1 <= number <= 999999:
        raise ApiError(400, "活动期数需要为 1–999999 的整数")
    if draw_at is not None:
        try:
            if not isinstance(draw_at, str) or not 10 <= len(draw_at) <= 40:
                raise ValueError
            draw = datetime.fromisoformat(draw_at)
            if draw.tzinfo is None:
                raise ValueError
            draw_at = draw.isoformat(timespec="seconds")
        except ValueError:
            raise ApiError(400, "请选择有效的开奖时间") from None
    db.execute("UPDATE activity SET number = ?, draw_at = ? WHERE id = 1", (number, draw_at))
    return get_activity(db)


def list_posts(db, role=None, *, admin=False, post_id=None):
    rows = db.execute(
        """SELECT p.id, u.id AS userId, u.username, mp.nickname, mp.avatar_choice, mp.avatar_version,
                  p.role, p.category, p.content, p.active, p.created_at AS createdAt,
                  dc.completed_at AS completedAt, COALESCE(dc.result_url, '') AS resultUrl
           FROM market_posts AS p JOIN users AS u ON u.id = p.user_id
           LEFT JOIN member_profiles AS mp ON mp.user_id = u.id
           LEFT JOIN demand_completions AS dc ON dc.post_id = p.id
           WHERE (? IS NULL OR p.role = ?) AND (? IS NULL OR p.id = ?)
             AND (? OR (u.active = 1 AND p.active = 1))
           ORDER BY p.created_at DESC, p.id DESC""",
        (role, role, post_id, post_id, admin),
    )
    posts = []
    for row in rows:
        post = author_output(row, admin=admin)
        active = post.pop("active")
        if admin:
            post["active"] = bool(active)
        posts.append(post)
    return posts


def list_member_posts(db, user, role=None):
    rows = db.execute(
        """SELECT p.id, p.role, p.category, p.content, p.active, p.created_at AS createdAt,
                  wp.wish_id IS NOT NULL AS isWish,
                  dc.completed_at AS completedAt, COALESCE(dc.result_url, '') AS resultUrl
           FROM market_posts AS p
           LEFT JOIN wish_posts AS wp ON wp.post_id = p.id
           LEFT JOIN demand_completions AS dc ON dc.post_id = p.id
           WHERE p.user_id = ? AND (? IS NULL OR p.role = ?)
           ORDER BY p.created_at DESC, p.id DESC""",
        (user["id"], role, role),
    )
    author = member_author(db, user, personal=True)
    return [{**dict(row), **author, "active": bool(row["active"]), "isWish": bool(row["isWish"])} for row in rows]


def get_post(db, post_id, *, viewer=None):
    row = db.execute(
        """SELECT p.id, u.id AS userId, u.username, mp.nickname, mp.avatar_choice, mp.avatar_version,
                  p.role, p.category, p.content, p.active,
                  p.created_at AS createdAt, wp.wish_id AS wishId,
                  dc.completed_at AS completedAt, COALESCE(dc.result_url, '') AS resultUrl
           FROM market_posts AS p JOIN users AS u ON u.id = p.user_id
           LEFT JOIN member_profiles AS mp ON mp.user_id = u.id
           LEFT JOIN wish_posts AS wp ON wp.post_id = p.id
           LEFT JOIN demand_completions AS dc ON dc.post_id = p.id
           WHERE p.id = ? AND u.active = 1 AND (p.active = 1 OR p.user_id = ?)""",
        (post_id, viewer["id"] if viewer else None),
    ).fetchone()
    if not row:
        raise ApiError(404, "信息不存在")
    return row


def detail_post_output(row, user):
    post = author_output(row)
    post["active"] = bool(post["active"])
    post["isWish"] = post.pop("wishId") is not None
    post["canEdit"] = bool(user and user["id"] == post["userId"])
    return post


def supports_wish_queue(post):
    return post["role"] == "need" and post["category"] == WISH_CATEGORY


def wish_queue_status(db, post_id, user):
    rows = db.execute(
        f"""SELECT u.id AS userId, u.username, mp.nickname, mp.avatar_choice, mp.avatar_version
            FROM wish_queue AS q
            JOIN users AS u ON u.id = q.user_id
            LEFT JOIN member_profiles AS mp ON mp.user_id = u.id
            JOIN market_posts AS p ON p.id = q.post_id
            JOIN users AS owner ON owner.id = p.user_id
            WHERE q.post_id = :post_id AND u.active = 1 AND u.role IN ('need', 'give')
              AND {PUBLIC_WISH_QUEUE_CONDITION}
            ORDER BY q.id ASC""",
        {"post_id": post_id, "wish_category": WISH_CATEGORY},
    )
    members = [author_output(row) for row in rows]
    position = None
    if user:
        position = next((index for index, member in enumerate(members, 1) if member["userId"] == user["id"]), None)
    return {"count": len(members), "position": position, "members": members}


def update_wish_queue(db, user, post_id, data):
    post = get_post(db, post_id)
    if not supports_wish_queue(post):
        raise ApiError(400, "只有许愿池需求可以加入愿望队列")
    joined = data.get("joined")
    if type(joined) is not bool:
        raise ApiError(400, "请选择加入或退出愿望队列")
    if joined:
        db.execute(
            """INSERT INTO wish_queue (post_id, user_id) VALUES (?, ?)
               ON CONFLICT (post_id, user_id) DO NOTHING""",
            (post_id, user["id"]),
        )
    else:
        db.execute("DELETE FROM wish_queue WHERE post_id = ? AND user_id = ?", (post_id, user["id"]))
    return wish_queue_status(db, post_id, user)


def post_detail(db, post_id, user):
    post = detail_post_output(get_post(db, post_id, viewer=user), user)
    if not post["active"]:
        return {"post": post, "comments": [], "queue": None}
    comments = db.execute(
        """SELECT c.id, u.id AS userId, u.username, mp.nickname, mp.avatar_choice, mp.avatar_version,
                  c.content, c.created_at AS createdAt
           FROM post_comments AS c JOIN users AS u ON u.id = c.user_id
           LEFT JOIN member_profiles AS mp ON mp.user_id = u.id
           WHERE c.post_id = ? AND u.active = 1 ORDER BY c.id ASC""",
        (post_id,),
    )
    return {
        "post": post,
        "comments": [author_output(comment) for comment in comments],
        "queue": wish_queue_status(db, post_id, user) if supports_wish_queue(post) else None,
    }


def update_post(db, user, post_id, data):
    row = get_post(db, post_id, viewer=user)
    if row["userId"] != user["id"]:
        raise ApiError(403, "只能编辑自己发布的信息")
    wish_id = row["wishId"]
    if wish_id is not None:
        content = text_field(data.get("content", row["content"]), "愿望", 200, multiline=True)
        category = data.get("category", WISH_CATEGORY)
        if category != WISH_CATEGORY:
            raise ApiError(400, "许愿池内容不能修改分类")
        db.execute("UPDATE wishes SET content = ? WHERE id = ?", (content, wish_id))
    else:
        content = text_field(data.get("content", row["content"]), "内容", 1200, multiline=True)
        category = text_field(data.get("category", row["category"]), "分类", 40)
        category = MARKET_CATEGORY_ALIASES[row["role"]].get(category, category)
    db.execute("UPDATE posts SET content = ?, category = ? WHERE id = ?", (content, category, post_id))
    return {**detail_post_output(row, user), "content": content, "category": category}


def record_post_event(db, post, action, actor, created_at):
    db.execute(
        """INSERT INTO post_history
           (post_id, action, role, category, content, owner_id, owner_username, actor_id, actor_username, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (post["id"], action, post["role"], post["category"], post["content"], post["userId"], post["username"],
         actor["id"], actor["username"], created_at),
    )


def list_post_history(db):
    rows = db.execute(
        """SELECT h.id, h.post_id AS postId, h.action, h.role, h.category, h.content, h.created_at AS createdAt,
                  h.owner_id AS ownerId, h.owner_username AS ownerUsername,
                  h.actor_id AS actorId, h.actor_username AS actorUsername,
                  owner.avatar_choice AS owner_choice, owner.avatar_version AS owner_version,
                  actor.avatar_choice AS actor_choice, actor.avatar_version AS actor_version
           FROM post_history AS h
           LEFT JOIN member_profiles AS owner ON owner.user_id = h.owner_id
           LEFT JOIN member_profiles AS actor ON actor.user_id = h.actor_id
           ORDER BY h.created_at DESC, h.id DESC"""
    )
    events = []
    for row in rows:
        event = dict(row)
        for name in ("owner", "actor"):
            event[f"{name}AvatarUrl"] = member_avatar_url(
                event[f"{name}Id"], event.pop(f"{name}_choice"), event.pop(f"{name}_version"), admin=True,
            )
        events.append(event)
    return events


def delete_post(db, user, post_id):
    row = get_post(db, post_id, viewer=user)
    if row["userId"] != user["id"]:
        raise ApiError(403, "只能删除自己发布的信息")
    record_post_event(db, row, "delete", user, now_iso())
    if row["wishId"] is not None:
        # Preserve existing private conversations when a wish is withdrawn.
        db.execute("UPDATE posts SET active = 0, content = '' WHERE id = ?", (post_id,))
        db.execute("DELETE FROM wish_queue WHERE post_id = ?", (post_id,))
        db.execute("DELETE FROM wishes WHERE id = ?", (row["wishId"],))
        return
    db.execute("DELETE FROM messages WHERE post_id = ?", (post_id,))
    db.execute("DELETE FROM posts WHERE id = ?", (post_id,))


def add_post_comment(db, user, post_id, data):
    get_post(db, post_id)
    content = text_field(data.get("content"), "留言", 1000, multiline=True)
    created_at = now_iso()
    result = db.execute(
        "INSERT INTO post_comments VALUES (NULL, ?, ?, ?, ?)",
        (post_id, user["id"], content, created_at),
    )
    return {"id": result.lastrowid, **member_author(db, user), "content": content, "createdAt": created_at}


def add_post(db, user, data):
    role = role_field(data.get("role"))
    if user["role"] == "admin":
        raise ApiError(403, "请使用社区账号发布")
    category = text_field(data.get("category"), "分类", 40)
    category = MARKET_CATEGORY_ALIASES[role].get(category, category)
    content = text_field(data.get("content"), "内容", 1200, multiline=True)
    created_at = now_iso()
    post_id = insert_post(db, user["id"], role, category, content, created_at)
    post = list_posts(db, role, post_id=post_id)[0]
    record_post_event(db, post, "publish", user, created_at)
    return post


def insert_post(db, user_id, role, category, content, created_at):
    # An id recorded in the audit log must keep identifying the same publication.
    post = db.execute(
        """INSERT INTO posts (id, user_id, role, category, content, created_at)
           VALUES (MAX(COALESCE((SELECT MAX(id) FROM posts), 0),
                       COALESCE((SELECT MAX(post_id) FROM post_history), 0)) + 1, ?, ?, ?, ?, ?)""",
        (user_id, role, category, content, created_at),
    )
    return post.lastrowid


def publish_wish(db, wish_id, user_id, content, created_at):
    post_id = insert_post(db, user_id, "need", WISH_CATEGORY, content, created_at)
    db.execute("INSERT INTO wish_posts (post_id, wish_id) VALUES (?, ?)", (post_id, wish_id))
    return post_id


def migrate_market(db):
    db.executemany(
        "UPDATE posts SET category = ? WHERE role = ? AND category = ?",
        (
            (category, role, alias)
            for role, aliases in MARKET_CATEGORY_ALIASES.items()
            for alias, category in aliases.items()
        ),
    )
    legacy_wishes = db.execute(
        """SELECT w.id, w.user_id, w.content, w.created_at FROM wishes AS w
           LEFT JOIN wish_posts AS wp ON wp.wish_id = w.id WHERE wp.post_id IS NULL
           ORDER BY w.id"""
    ).fetchall()
    for wish in legacy_wishes:
        publish_wish(db, wish["id"], wish["user_id"], wish["content"], wish["created_at"])
    db.execute(
        """INSERT INTO post_history
           (post_id, action, role, category, content, owner_id, owner_username, actor_id, actor_username, created_at)
           SELECT p.id, 'publish', p.role, p.category, p.content, u.id, u.username, u.id, u.username, p.created_at
           FROM market_posts AS p JOIN users AS u ON u.id = p.user_id
           WHERE NOT EXISTS (SELECT 1 FROM post_history AS h WHERE h.post_id = p.id AND h.action = 'publish')
           ORDER BY p.created_at, p.id"""
    )


def current_wish(db, user):
    wish = db.execute(
        """SELECT w.id, w.content, w.activity_number AS activityNumber, w.created_at AS createdAt,
                  wp.post_id AS postId FROM wishes AS w
           JOIN activity AS a ON w.activity_number = a.number
           JOIN wish_posts AS wp ON wp.wish_id = w.id
           WHERE w.user_id = ?""",
        (user["id"],),
    ).fetchone()
    return {**dict(wish), **member_author(db, user, personal=True)} if wish else None


def add_wish(db, user, data):
    if user["role"] == "admin":
        raise ApiError(403, "请使用社区账号提交愿望")
    content = text_field(data.get("content"), "愿望", 200, multiline=True)
    created_at, number = now_iso(), get_activity(db)["number"]
    if db.execute(
        "SELECT 1 FROM wishes WHERE user_id = ? AND activity_number = ?", (user["id"], number)
    ).fetchone():
        raise ApiError(409, "你已提交本期愿望")
    result = db.execute(
        "INSERT INTO wishes VALUES (NULL, ?, ?, ?, ?)",
        (user["id"], number, content, created_at),
    )
    post_id = publish_wish(db, result.lastrowid, user["id"], content, created_at)
    record_post_event(db, get_post(db, post_id), "publish", user, created_at)
    return {
        "id": result.lastrowid, **member_author(db, user, personal=True), "content": content,
        "activityNumber": number, "createdAt": created_at, "postId": post_id,
    }


def clear_wish(db, user, data):
    wish = current_wish(db, user)
    if "postId" in data:
        post_id = data["postId"]
        if type(post_id) is not int or not 1 <= post_id <= 2**63 - 1:
            raise ApiError(400, "请选择有效的愿望")
        if not wish or wish["postId"] != post_id:
            raise ApiError(409, "当前愿望已变更，请刷新后重试", code="wish_changed")
    if wish:
        delete_post(db, user, wish["postId"])


def list_messages(db, user, *, message_id=None):
    rows = db.execute(
        """SELECT m.id, m.post_id AS postId, (m.sender_id = ?) AS sentByMe,
                  s.id AS fromUserId, s.username AS fromUsername,
                  sp.avatar_choice AS from_choice, sp.avatar_version AS from_version,
                  r.id AS toUserId, r.username AS toUsername,
                  rp.avatar_choice AS to_choice, rp.avatar_version AS to_version,
                  m.content, m.created_at AS createdAt
           FROM messages AS m
           JOIN users AS s ON s.id = m.sender_id
           JOIN users AS r ON r.id = m.recipient_id
           LEFT JOIN member_profiles AS sp ON sp.user_id = s.id AND s.active = 1
           LEFT JOIN member_profiles AS rp ON rp.user_id = r.id AND r.active = 1
           WHERE (m.sender_id = ? OR m.recipient_id = ?) AND (? IS NULL OR m.id = ?)
           ORDER BY m.id DESC""",
        (user["id"], user["id"], user["id"], message_id, message_id),
    )
    messages = []
    for row in rows:
        message = dict(row)
        message["sentByMe"] = bool(row["sentByMe"])
        for participant in ("from", "to"):
            message[f"{participant}AvatarUrl"] = member_avatar_url(
                message[f"{participant}UserId"], message.pop(f"{participant}_choice"), message.pop(f"{participant}_version"),
            )
        messages.append(message)
    return messages


def add_message(db, user, data):
    post_id = data.get("postId")
    if type(post_id) is not int or not 1 <= post_id <= 2**63 - 1:
        raise ApiError(400, "请选择有效的需求或技能")
    post = db.execute(
        """SELECT p.user_id FROM market_posts AS p JOIN users AS u ON u.id = p.user_id
           WHERE p.id = ? AND p.active = 1 AND u.active = 1""",
        (post_id,),
    ).fetchone()
    if not post:
        raise ApiError(404, "这条信息已下线")
    if user["role"] == "admin" or user["id"] == post["user_id"]:
        raise ApiError(403, "请使用社区账号给其他成员留言")
    content = text_field(data.get("content"), "留言", 1000, multiline=True)
    result = db.execute(
        "INSERT INTO messages VALUES (NULL, ?, ?, ?, ?, ?)",
        (post_id, user["id"], post["user_id"], content, now_iso()),
    )
    return list_messages(db, user, message_id=result.lastrowid)[0]


def inbox_record_id(value, label):
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ApiError(400, f"请选择有效的{label}")
    return value


def inbox_kind(value):
    if value not in ("system", "conversation"):
        raise ApiError(400, "请选择消息类型")
    return value


def inbox_member(db, user_id):
    member = db.execute("SELECT active FROM users WHERE id = ? AND role IN ('need', 'give')", (user_id,)).fetchone()
    if not member:
        raise ApiError(404, "用户不存在")
    return member


def list_official_messages(db, user_id, *, admin=False):
    rows = db.execute(
        """SELECT id, user_id AS userId, kind, content, created_at AS createdAt,
                  (admin_id IS NOT NULL) = :admin AS sentByMe,
                  (admin_id IS NULL) = :admin AND read_at IS NULL AS unread
           FROM official_messages WHERE user_id = :user_id ORDER BY id DESC""",
        {"user_id": user_id, "admin": admin},
    )
    messages = [{**row, "sentByMe": bool(row["sentByMe"]), "unread": bool(row["unread"])} for row in rows]
    return {"messages": messages, "unreadCount": sum(message["unread"] for message in messages)}


def official_unread_count(db, user_id):
    return {"unreadCount": db.execute(
        "SELECT count(*) FROM official_messages WHERE user_id = ? AND admin_id IS NOT NULL AND read_at IS NULL",
        (user_id,),
    ).fetchone()[0]}


def admin_inbox_unread_count(db):
    rows = db.execute(
        """SELECT user_id, count(*) AS unread FROM official_messages
           WHERE admin_id IS NULL AND read_at IS NULL GROUP BY user_id"""
    )
    by_user = {str(row["user_id"]): row["unread"] for row in rows}
    return {"unreadCount": sum(by_user.values()), "byUser": by_user}


def support_message_count(db):
    return db.execute("SELECT count(*) FROM support_messages").fetchone()[0]


def mark_official_messages_read(db, user_id, kind, through_id, *, admin=False):
    recipient = "admin_id IS NULL" if admin else "admin_id IS NOT NULL"
    db.execute(
        f"""UPDATE official_messages SET read_at = ?
            WHERE user_id = ? AND kind = ? AND id <= ? AND read_at IS NULL AND {recipient}""",
        (now_iso(), user_id, kind, through_id),
    )


def send_official_message(db, user_id, kind, data, *, admin_id=None):
    content = text_field(data.get("content"), "消息内容", 1000, multiline=True)
    created_at = now_iso()
    result = db.execute(
        "INSERT INTO official_messages (user_id, admin_id, kind, content, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, admin_id, kind, content, created_at),
    )
    return {"message": {
        "id": result.lastrowid, "userId": user_id, "kind": kind, "content": content, "createdAt": created_at,
        "sentByMe": True, "unread": False,
    }}


def add_support_message(db, data):
    username, _ = username_field(data.get("username"), label="账号")
    contact = data.get("contact", "")
    if not isinstance(contact, str) or contact.strip():
        contact = text_field(contact, "联系方式", 120)
    else:
        contact = ""
    content = text_field(data.get("content"), "留言", 1000, multiline=True)
    db.execute(
        "INSERT INTO support_messages (username, contact, content, created_at) VALUES (?, ?, ?, ?)",
        (username, contact, content, now_iso()),
    )


def list_users(db, role=None, *, user_id=None):
    rows = db.execute(
        """SELECT u.id, u.username, u.role, m.user_id IS NOT NULL AS neutral,
                  u.active, u.created_at AS createdAt, mp.nickname, mp.avatar_choice, mp.avatar_version,
                  mp.phone, mp.wechat,
                  ml.first_login_at AS firstLoginAt, ml.last_login_at AS lastLoginAt,
                  (SELECT count(*) FROM market_posts WHERE user_id = u.id AND role = 'need') AS need_count,
                  (SELECT count(*) FROM market_posts WHERE user_id = u.id AND role = 'give') AS give_count
           FROM users AS u LEFT JOIN neutral_members AS m ON m.user_id = u.id
           LEFT JOIN member_profiles AS mp ON mp.user_id = u.id
           LEFT JOIN member_logins AS ml ON ml.user_id = u.id
           WHERE u.role IN ('need', 'give') AND (? IS NULL OR u.id = ?) ORDER BY u.id DESC""",
        (user_id, user_id),
    )
    results = []
    for row in rows:
        need_count, give_count = row["need_count"], row["give_count"]
        roles = {role_name for role_name, count in (("need", need_count), ("give", give_count)) if count}
        if not row["neutral"]:
            roles.add(row["role"])
        if not roles:
            roles.add("member")
        if role is not None and role not in roles:
            continue
        results.append({
            "id": row["id"], "username": row["username"],
            "nickname": row["nickname"] or row["username"],
            "avatarUrl": member_avatar_url(row["id"], row["avatar_choice"], row["avatar_version"], admin=True),
            "phone": row["phone"] or "", "wechat": row["wechat"] or "",
            "role": role if role is not None else user_output(row)["role"],
            "roles": sorted(roles), "active": bool(row["active"]), "createdAt": row["createdAt"],
            "firstLoginAt": row["firstLoginAt"], "lastLoginAt": row["lastLoginAt"],
            "needCount": need_count, "giveCount": give_count,
            "postCount": {"need": need_count, "give": give_count}.get(role, need_count + give_count),
        })
    return results


def get_role(query, *, required=False):
    role = query.get("role", [None])[0]
    return role_field(role) if role is not None or required else None


def demand_result_url(value):
    if isinstance(value, str) and not value.strip():
        return ""
    url = text_field(value, "成果链接", 2048)
    try:
        parts = urlsplit(url)
        port = parts.port
        if (parts.scheme in {"http", "https"} and parts.hostname and parts.username is None
                and port != 0 and "\\" not in url and not any(char.isspace() for char in url)):
            return url
    except ValueError:
        pass
    raise ApiError(400, "请输入以 http:// 或 https:// 开头的有效成果链接")


def set_demand_completion(db, post_id, data):
    completed = data["completed"]
    if type(completed) is not bool:
        raise ApiError(400, "请选择是否完成需求")
    posts = list_posts(db, admin=True, post_id=post_id)
    if not posts:
        raise ApiError(404, "信息不存在")
    post = posts[0]
    if post["role"] != "need":
        raise ApiError(400, "只有需求可以标记为已完成")
    if completed:
        url = demand_result_url(data.get("resultUrl", post["resultUrl"]))
        db.execute(
            """INSERT INTO demand_completions (post_id, completed_at, result_url) VALUES (?, ?, ?)
               ON CONFLICT (post_id) DO UPDATE SET result_url = excluded.result_url""",
            (post_id, now_iso(), url),
        )
    else:
        db.execute("DELETE FROM demand_completions WHERE post_id = ?", (post_id,))
    return list_posts(db, admin=True, post_id=post_id)[0]


def admin_request(db, user, method, path, query, data):
    if method == "POST" and path == "/api/admin/inbox":
        member_id = inbox_record_id(data.get("userId"), "用户")
        if not inbox_member(db, member_id)["active"]:
            raise ApiError(409, "该用户已停用")
        return send_official_message(db, member_id, inbox_kind(data.get("kind")), data, admin_id=user["id"])
    if method == "POST" and path == "/api/admin/inbox/read":
        member_id = inbox_record_id(data.get("userId"), "用户")
        inbox_member(db, member_id)
        through_id = inbox_record_id(data.get("throughId"), "消息")
        mark_official_messages_read(db, member_id, "conversation", through_id, admin=True)
        return admin_inbox_unread_count(db)
    if method == "GET":
        if path == "/api/admin/inbox":
            raw_id = query.get("userId", [""])[0]
            member_id = inbox_record_id(int(raw_id) if re.fullmatch(r"[1-9][0-9]{0,18}", raw_id) else None, "用户")
            inbox_member(db, member_id)
            return list_official_messages(db, member_id, admin=True)
        if path == "/api/admin/inbox/count":
            return admin_inbox_unread_count(db)
        if path == "/api/admin/message-counts":
            return {"supportCount": support_message_count(db), **admin_inbox_unread_count(db)}
        if path == "/api/admin/users":
            role = query.get("role", [None])[0]
            return {"users": list_users(db, "member" if role == "member" else get_role(query))}
        if path == "/api/admin/posts":
            return {"posts": list_posts(db, get_role(query), admin=True)}
        if path == "/api/admin/post-history":
            return {"events": list_post_history(db)}
        if path == "/api/admin/support-messages":
            rows = db.execute(
                "SELECT id, username, contact, content, created_at AS createdAt FROM support_messages ORDER BY id DESC"
            )
            return {"messages": [{**dict(row), "userId": None, "avatarUrl": DEFAULT_AVATAR_URL} for row in rows]}
        if path == "/api/admin/support-count":
            return {"count": support_message_count(db)}
        if path == "/api/admin/wishes":
            rows = db.execute(
                """SELECT w.id, u.id AS userId, u.username, mp.nickname, mp.avatar_choice, mp.avatar_version,
                          w.content, w.activity_number AS activityNumber,
                          w.created_at AS createdAt
                   FROM wishes AS w JOIN users AS u ON u.id = w.user_id
                   LEFT JOIN member_profiles AS mp ON mp.user_id = u.id ORDER BY w.id DESC"""
            )
            return {"wishes": [author_output(row, admin=True) for row in rows]}
        if path == "/api/admin/activity":
            return get_activity(db)
    if method == "PUT" and path == "/api/admin/activity":
        return set_activity(db, data)
    target = re.fullmatch(r"/api/admin/(users|posts)/([1-9][0-9]{0,18})", path)
    if not target or int(target[2]) > 2**63 - 1:
        raise ApiError(404, "接口不存在")
    record_id = int(target[2])
    if method == "GET" and target[1] == "users":
        users = list_users(db, user_id=record_id)
        if not users:
            raise ApiError(404, "用户不存在")
        return {"user": users[0]}
    if method == "PATCH":
        if target[1] == "posts" and "completed" in data:
            return {"post": set_demand_completion(db, record_id, data)}
        active = data.get("active")
        if type(active) is not bool:
            raise ApiError(400, "请选择启用或停用")
        if target[1] == "users":
            result = db.execute(
                "UPDATE users SET active = ? WHERE id = ? AND role IN ('need', 'give')", (active, record_id)
            )
            if result.rowcount != 1:
                raise ApiError(404, "用户不存在")
            if not active:
                db.execute("DELETE FROM sessions WHERE user_id = ?", (record_id,))
            return {"user": list_users(db, user_id=record_id)[0]}
        result = db.execute(
            "UPDATE posts SET active = ? WHERE id IN (SELECT id FROM market_posts WHERE id = ?)",
            (active, record_id),
        )
        if result.rowcount != 1:
            raise ApiError(404, "信息不存在")
        return {"post": list_posts(db, admin=True, post_id=record_id)[0]}
    raise ApiError(404, "接口不存在")


def dispatch_api(db, method, path, query, data, token, *, submission_key=None):
    admin = path.startswith("/api/admin/")
    user = get_user(db, token, admin=admin)
    if submission_key is None:
        return dispatch_operation(db, method, path, query, data, token, user, admin=admin)

    actor_id = 0 if path == "/api/support/messages" else require_user(user, admin=admin)["id"]
    receipt_id = (actor_id, path, submission_key)
    body_digest = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")).digest()
    now = int(time.time())
    db.execute("DELETE FROM submission_receipts WHERE expires <= ?", (now,))
    receipt = db.execute(
        """SELECT body_digest, status, response FROM submission_receipts
           WHERE actor_id = ? AND path = ? AND request_key = ?""",
        receipt_id,
    ).fetchone()
    if receipt:
        if receipt["body_digest"] != body_digest:
            raise ApiError(409, "请求编号已用于另一条提交，请重新提交", code="submission_key_conflict")
        return receipt["status"], json.loads(receipt["response"]), None

    status, response, cookie = dispatch_operation(db, method, path, query, data, token, user, admin=admin)
    # Store the receipt in the same write transaction as the submission.
    db.execute(
        """INSERT INTO submission_receipts (actor_id, path, request_key, body_digest, status, response, expires)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (*receipt_id, body_digest, status, json.dumps(response, ensure_ascii=False), now + SUBMISSION_RECEIPT_AGE),
    )
    return status, response, cookie


def dispatch_operation(db, method, path, query, data, token, user, *, admin):
    previous_token = token if user else None
    if method == "GET" and path in {"/api/session", "/api/admin/session"}:
        account = user_output(user) if user else None
        if account:
            account = {**account, "avatarUrl": DEFAULT_AVATAR_URL} if admin else with_member_profile(db, account)
        session = {"user": account}
        if admin:
            session["setupRequired"] = not admin_exists(db)
        return 200, session, None
    if method == "POST" and path in {"/api/auth/logout", "/api/admin/logout"}:
        revoke(db, previous_token)
        return 200, {"user": None}, ""
    if method == "POST" and path == "/api/auth/login":
        _, key = username_field(data.get("username"), label="账号")
        member = verify_login(lookup_user(db, key), data.get("password"))
        return 200, {"user": with_member_profile(db, member)}, sign_in(db, member, previous_token)
    if method == "POST" and path == "/api/auth/register":
        member = add_user(db, data, "member")
        return 201, {"user": with_member_profile(db, member)}, sign_in(db, member, previous_token)
    if method == "POST" and path == "/api/support/messages":
        add_support_message(db, data)
        return 201, {"received": True}, None
    if method == "POST" and path == "/api/admin/login":
        _, key = username_field(data.get("username"), label="账号")
        administrator = verify_login(lookup_user(db, key), data.get("password"), admin=True)
        return 200, {"user": {**administrator, "avatarUrl": DEFAULT_AVATAR_URL}}, sign_in(db, administrator, previous_token)
    if method == "POST" and path == "/api/admin/setup":
        if admin_exists(db):
            raise ApiError(409, "管理员已设置，请登录")
        administrator = add_user(db, data, "admin")
        return 201, {"user": {**administrator, "avatarUrl": DEFAULT_AVATAR_URL}}, sign_in(db, administrator, previous_token)
    if method == "PATCH" and path == "/api/account":
        account = rename_account(db, require_user(user), data)
        return 200, {"user": with_member_profile(db, account)}, None
    if method == "PATCH" and path == "/api/profile":
        return 200, {"user": save_profile(db, require_user(user), data)}, None
    if method == "GET" and path == "/api/profile/avatar":
        return 200, read_avatar(db, require_user(user)), None
    if admin:
        require_user(user, admin=True)
        avatar = re.fullmatch(r"/api/admin/avatars/([1-9][0-9]{0,18})", path)
        if method == "GET" and avatar and int(avatar[1]) <= 2**63 - 1:
            return 200, read_member_avatar(db, int(avatar[1]), query.get("v", [None])[0], admin=True), None
        return 200, admin_request(db, user, method, path, query, data), None
    member = re.fullmatch(r"/api/members/([1-9][0-9]{0,18})(/avatar)?", path)
    if method == "GET" and member and int(member[1]) <= 2**63 - 1:
        user_id = int(member[1])
        if member[2]:
            return 200, read_member_avatar(db, user_id, query.get("v", [None])[0]), None
        return 200, {"user": public_member(db, user_id)}, None
    if method == "GET" and path == "/api/activity":
        return 200, get_activity(db), None
    if method == "GET" and path == "/api/posts":
        return 200, {"posts": list_posts(db, get_role(query, required=True))}, None
    if method == "GET" and path == "/api/posts/mine":
        return 200, {"posts": list_member_posts(db, require_user(user), get_role(query))}, None
    post_match = re.fullmatch(r"/api/posts/([1-9][0-9]{0,18})(?:/(comments|queue))?", path)
    if post_match and int(post_match[1]) <= 2**63 - 1:
        post_id, section = int(post_match[1]), post_match[2]
        if method == "GET" and section is None:
            return 200, post_detail(db, post_id, user), None
        if method == "PATCH" and section is None:
            return 200, {"post": update_post(db, require_user(user), post_id, data)}, None
        if method == "DELETE" and section is None:
            delete_post(db, require_user(user), post_id)
            return 200, {"deleted": True}, None
        if method == "POST" and section == "comments":
            return 201, {"comment": add_post_comment(db, require_user(user), post_id, data)}, None
        if method == "POST" and section == "queue":
            return 200, {"queue": update_wish_queue(db, require_user(user), post_id, data)}, None
    if method == "POST" and path == "/api/posts":
        return 201, {"post": add_post(db, require_user(user), data)}, None
    if method == "POST" and path == "/api/wishes":
        return 201, {"wish": add_wish(db, require_user(user), data)}, None
    if method == "GET" and path == "/api/wishes/current":
        return 200, {"wish": current_wish(db, require_user(user))}, None
    if method == "POST" and path == "/api/wishes/clear":
        clear_wish(db, require_user(user), data)
        return 200, {"wish": None}, None
    if method == "GET" and path == "/api/messages":
        return 200, {"messages": list_messages(db, require_user(user))}, None
    if method == "POST" and path == "/api/messages":
        return 201, {"message": add_message(db, require_user(user), data)}, None
    if method == "GET" and path == "/api/inbox":
        return 200, list_official_messages(db, require_user(user)["id"]), None
    if method == "GET" and path == "/api/inbox/count":
        return 200, official_unread_count(db, require_user(user)["id"]), None
    if method == "POST" and path == "/api/inbox/read":
        user_id = require_user(user)["id"]
        through_id = inbox_record_id(data.get("throughId"), "消息")
        mark_official_messages_read(db, user_id, inbox_kind(data.get("kind")), through_id)
        return 200, official_unread_count(db, user_id), None
    if method == "POST" and path == "/api/inbox":
        user_id = require_user(user)["id"]
        return 201, send_official_message(db, user_id, "conversation", data), None
    raise ApiError(404, "接口不存在")


class WishPoolServer(ThreadingHTTPServer):
    def __init__(self, port, database, public_origin=None, base_path=""):
        self.database = database
        self.public_origin = public_origin
        self.public_host = urlsplit(public_origin).netloc if public_origin else None
        self.base_path = base_path
        super().__init__(("127.0.0.1", port), RequestHandler)


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "WishPool/1.0"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def do_GET(self):
        self.handle_request("GET")

    def do_HEAD(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def do_PATCH(self):
        self.handle_request("PATCH")

    def do_PUT(self):
        self.handle_request("PUT")

    def do_DELETE(self):
        self.handle_request("DELETE")

    def handle_request(self, method):
        try:
            self.check_host()
            url = urlsplit(self.path)
            if url.scheme or url.netloc:
                raise ApiError(400, "请求地址有误")
            path = unquote(url.path, errors="strict")
            if self.server.base_path:
                if path == self.server.base_path:
                    if method in {"GET", "HEAD"}:
                        self.redirect(self.server.base_path + "/")
                        return
                    raise ApiError(404, "接口不存在")
                if not path.startswith(self.server.base_path + "/"):
                    raise ApiError(404, "页面不存在")
                path = path[len(self.server.base_path):]
            if path == "/admin":
                if method in {"GET", "HEAD"}:
                    self.redirect((self.server.base_path or "") + "/admin/")
                    return
                raise ApiError(404, "页面不存在")
            if path.startswith("/api/"):
                self.handle_api(method, path, url.query)
            elif method == "GET":
                self.serve_file(path)
            else:
                raise ApiError(404, "页面不存在")
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except ApiError as error:
            response = {"error": str(error)}
            if error.code is not None:
                response["code"] = error.code
            self.send_json(error.status, response)
        except (RecursionError, ValueError, UnicodeError):
            self.send_json(400, {"error": "请求格式有误"})
        except sqlite3.Error as error:
            self.log_error("SQLite %s", type(error).__name__)
            self.send_json(503, {"error": "暂时无法访问数据，请稍后重试"})

    def check_host(self):
        port = self.server.server_port
        if self.server.public_host:
            allowed_hosts = {self.server.public_host}
        else:
            allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if port == 80:
                allowed_hosts.update({"127.0.0.1", "localhost"})
        names = self.headers.get_all("Host", [])
        if self.client_address[0] != "127.0.0.1" or len(names) != 1 or names[0].lower() not in allowed_hosts:
            raise ApiError(403, "请通过配置的站点地址访问许愿池")

    def check_request_origin(self):
        origins = self.headers.get_all("Origin", [])
        expected = self.server.public_origin or "http://" + self.headers["Host"].lower()
        if len(origins) > 1 or (origins and origins[0] != expected):
            raise ApiError(403, "请从许愿池页面提交请求")
        if self.headers.get("Sec-Fetch-Site", "").lower() not in {"", "same-origin", "none"}:
            raise ApiError(403, "请从许愿池页面提交请求")

    def read_json(self, max_body):
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal():
            raise ApiError(400, "请求长度有误")
        length = int(lengths[0])
        if not 1 <= length <= max_body:
            raise ApiError(413, "请求内容过长或为空")
        if self.headers.get_content_type() != "application/json":
            raise ApiError(415, "请求需要使用 JSON")
        body = self.rfile.read(length)
        if len(body) != length:
            raise ApiError(400, "请求内容不完整")
        data = json.loads(body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ApiError(400, "请求需要包含 JSON 对象")
        return data

    def session_cookie(self, name):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        token = cookies.get(name)
        prefix = re.escape(ADMIN_TOKEN_PREFIX) if name == ADMIN_COOKIE else ""
        return token.value if token and re.fullmatch(prefix + r"[A-Za-z0-9_-]{43}", token.value) else None

    def submission_key(self, method, path):
        if method != "POST" or not (
            path in KEYED_SUBMISSIONS or re.fullmatch(r"/api/posts/[1-9][0-9]{0,18}/comments", path)
        ):
            return None
        keys = self.headers.get_all("Idempotency-Key", [])
        if not keys:
            return None
        if len(keys) != 1 or not SUBMISSION_KEY_PATTERN.fullmatch(keys[0]):
            raise ApiError(400, "提交请求编号无效")
        return keys[0].lower()

    def handle_api(self, method, path, raw_query):
        data = {}
        if self.server.public_origin and path == "/api/admin/setup":
            raise ApiError(404, "接口不存在")
        if method != "GET":
            self.check_request_origin()
            data = self.read_json(MAX_PROFILE_BODY if method == "PATCH" and path == "/api/profile" else MAX_BODY)
        query = parse_qs(raw_query, keep_blank_values=True, max_num_fields=8)
        cookie_name = ADMIN_COOKIE if path.startswith("/api/admin/") else COOKIE
        token = self.session_cookie(cookie_name)
        submission_key = self.submission_key(method, path)
        with closing(connect(self.server.database)) as db, db:
            if method != "GET":
                db.execute("BEGIN IMMEDIATE")
            status, response, cookie = dispatch_api(db, method, path, query, data, token, submission_key=submission_key)
        if isinstance(response, bytes):
            self.send_payload(status, response, "image/png")
        else:
            self.send_json(status, response, cookie=(cookie_name, cookie) if cookie is not None else None)
    def send_payload(self, status, body, content_type, *, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "img-src 'self' blob:; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        if cookie is not None:
            name, value = cookie
            base_path = self.server.base_path
            path = f"{base_path}/api/admin" if name == ADMIN_COOKIE else f"{base_path}/" if base_path else "/"
            age = SESSION_AGE if value else 0
            secure = "; Secure" if self.server.public_origin else ""
            self.send_header("Set-Cookie", f"{name}={value}; Path={path}; Max-Age={age}; HttpOnly; SameSite=Strict{secure}")
            if base_path and name == COOKIE:
                # Expire the root-path member cookie issued before subpath deployment.
                self.send_header("Set-Cookie", f"{name}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict{secure}")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status, body, *, cookie=None):
        payload = json.dumps(self.prefix_response_urls(body), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_payload(status, payload, "application/json; charset=utf-8", cookie=cookie)

    def prefix_response_urls(self, value):
        if isinstance(value, list):
            return [self.prefix_response_urls(item) for item in value]
        if isinstance(value, dict):
            return {
                key: self.prefix_response_url(item) if key.endswith("Url") and isinstance(item, str)
                else self.prefix_response_urls(item)
                for key, item in value.items()
            }
        return value

    def prefix_response_url(self, value):
        if self.server.base_path and (value.startswith("/api/") or value.startswith("/avatars/")):
            return self.server.base_path + value
        return value

    def send_error(self, code, message=None, explain=None):
        self.send_json(code, {"error": HTTPStatus(code).phrase})

    def redirect(self, location):
        self.send_response(308)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def serve_file(self, path):
        if path in {"/", "/wish-pool.html"}:
            path = "/index.html"
        elif path == "/admin/":
            path = "/admin.html"
        if path == "/app-config.js":
            content = f"window.WISH_POOL_BASE_PATH = {json.dumps(self.server.base_path)};\n".encode("utf-8")
            self.send_payload(200, content, "application/javascript; charset=utf-8")
            return
        relative = path[1:] if path.startswith("/") else ""
        if not relative or any(not part or part.startswith(".") for part in relative.split("/")) or any(
            char in relative for char in ("\\", ":", "\x00")
        ):
            raise ApiError(404, "页面不存在")
        static_root = ADMIN_PAGES if relative in ADMIN_FILES else FRONTEND
        target = (static_root / relative).resolve()
        if not target.is_relative_to(static_root) or not target.is_file():
            raise ApiError(404, "页面不存在")
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type += "; charset=utf-8"
        self.send_payload(200, target.read_bytes(), content_type)


def public_origin_arg(value):
    try:
        url = urlsplit(value)
        authority = url.netloc.lower()
        if (url.scheme != "https" or url.path not in ("", "/") or url.query or url.fragment
                or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]+)?", authority)
                or url.port == 0):
            raise ValueError
        if url.port == 443:
            authority = url.hostname
        return "https://" + authority
    except ValueError:
        raise argparse.ArgumentTypeError("请输入 HTTPS 站点来源，例如 https://wish.example.com") from None


def base_path_arg(value):
    if value in ("", "/"):
        return ""
    path = value[:-1] if value.endswith("/") else value
    if not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", path):
        raise argparse.ArgumentTypeError("基础路径需要以 / 开头，例如 /wishforge")
    return path


def prepare_database(database):
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(database)) as db, db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM submission_receipts WHERE expires <= ?", (int(time.time()),))
        profile_columns = {column["name"] for column in db.execute("PRAGMA table_info(member_profiles)")}
        if "phone" not in profile_columns:
            db.execute("ALTER TABLE member_profiles ADD COLUMN phone TEXT")
        if "wechat" not in profile_columns:
            db.execute("ALTER TABLE member_profiles ADD COLUMN wechat TEXT")
        migrate_market(db)


def init_admin(database):
    with closing(connect(database)) as db:
        if admin_exists(db):
            raise ApiError(409, "管理员已设置，请登录")
        password = getpass("设置 admin 密码：")
        if password != getpass("再次输入密码："):
            raise ApiError(400, "两次输入的密码不一致")
        with db:
            db.execute("BEGIN IMMEDIATE")
            if admin_exists(db):
                raise ApiError(409, "管理员已设置，请登录")
            add_user(db, {"username": "admin", "password": password}, "admin")
    print("管理员 admin 已创建。")


def main():
    parser = argparse.ArgumentParser(description="运行本地许愿池与管理后台")
    parser.add_argument("--port", type=int, default=8775, help="本地 HTTP 端口，默认 8775")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR, help="SQLite 数据目录")
    parser.add_argument("--public-origin", type=public_origin_arg, help="HTTPS 反向代理使用的站点来源")
    parser.add_argument("--base-path", type=base_path_arg, default="", help="反向代理下的应用基础路径，例如 /wishforge")
    parser.add_argument("--init-admin", action="store_true", help="交互式创建管理员 admin")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口需要为 1–65535")
    data_dir = args.data_dir.resolve()
    database = (data_dir / "wish-pool.sqlite3").resolve()
    if any(path.is_relative_to(root) for path in (data_dir, database) for root in (FRONTEND, ADMIN_PAGES)):
        parser.error("SQLite 数据不能保存在静态页面目录内")
    if args.init_admin:
        prepare_database(database)
        try:
            init_admin(database)
        except ApiError as error:
            parser.exit(1, str(error) + "\n")
        return
    with WishPoolServer(args.port, database, args.public_origin, args.base_path) as server:
        prepare_database(database)
        if args.public_origin:
            with closing(connect(database)) as db:
                if not admin_exists(db):
                    parser.exit(1, "请使用 --init-admin 初始化管理员后再启用公网模式。\n")
        address = args.public_origin or f"http://127.0.0.1:{args.port}"
        print(f"Wish Pool: {address}{args.base_path}/", flush=True)
        print(f"Admin: {address}{args.base_path}/admin/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
