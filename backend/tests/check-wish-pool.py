from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
from http.cookiejar import CookieJar
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from uuid import uuid4
from base64 import b64encode
import json
import socket
import sqlite3
import subprocess
import sys
import time


project = Path(__file__).resolve().parents[2]
avatar_assets = project / "frontend" / "avatars"
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
origin = f"http://127.0.0.1:{port}"


class Client:
    def __init__(self):
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def request(self, path, method="GET", body=None, status=200, extra_headers=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Origin": origin, "Content-Type": "application/json"} if data is not None else {}
        headers.update(extra_headers or {})
        request = Request(origin + path, data=data, headers=headers, method=method)
        try:
            response = self.opener.open(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            assert response.status == status, (method, path, response.status, raw.decode(errors="replace"))
            if "application/json" in response.headers.get("Content-Type", ""):
                parsed = json.loads(raw)
                if status >= 400:
                    assert parsed.get("error"), parsed
                return parsed
            return raw


@contextmanager
def launch(data_dir, base_path=""):
    with (Path(data_dir) / "test-server.log").open("w+", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                sys.executable, "-u", str(project / "backend" / "server.py"),
                "--port", str(port), "--data-dir", str(data_dir), "--base-path", base_path or "/",
            ],
            cwd=project,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(50):
                try:
                    Client().request(base_path + "/api/session")
                    break
                except (URLError, OSError):
                    if process.poll() is not None:
                        break
                    time.sleep(0.1)
            else:
                raise RuntimeError("test server did not respond")
            if process.poll() is not None:
                log.seek(0)
                raise RuntimeError(log.read())
            yield
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


def expected_queue(position, *members):
    return {"count": len(members), "position": position, "members": list(members)}


def submission_headers():
    return {"Idempotency-Key": str(uuid4())}


password = "local-fixture-93"
reader = Client()
administrator = Client()
buyer = Client()
provider = Client()
with TemporaryDirectory(prefix="wish-pool-test-", dir=Path(__file__).resolve().parent) as data_dir:
    with launch(data_dir):
        assert reader.request("/api/session")["user"] is None
        assert reader.request("/api/admin/session") == {"user": None, "setupRequired": True}
        assert reader.request("/api/activity")["number"] == 12
        assert isinstance(reader.request("/"), bytes)
        assert isinstance(reader.request("/admin"), bytes)
        assert reader.request("/wish-pool.html") == reader.request("/")
        reader.request(
            "/api/admin/setup",
            "POST",
            {"username": "off-origin-attempt", "password": password},
            status=403,
            extra_headers={"Origin": "https://example.invalid"},
        )

        admin = administrator.request(
            "/api/admin/setup", "POST", {"username": "本地管理测试", "password": password}, status=201
        )["user"]
        assert admin["role"] == "admin"
        assert admin["avatarUrl"] == "/avatars/1.png"
        assert not reader.request("/api/admin/session")["setupRequired"]
        assert administrator.request("/api/session")["user"] is None
        assert administrator.request("/api/admin/session")["user"]["id"] == admin["id"]
        assert administrator.request("/api/admin/support-messages") == {"messages": []}
        assert administrator.request("/api/admin/support-count") == {"count": 0}
        history_url = "/api/admin/post-history"
        assert administrator.request(history_url) == {"events": []}
        reader.request(history_url, status=401)
        support = {"username": "fixtureNeed", "content": "忘记密码，请联系我。"}
        reader.request("/api/support/messages", "POST", {**support, "content": " "}, status=400)
        reader.request("/api/support/messages", "POST", {**support, "contact": "x" * 121}, status=400)
        reader.request(
            "/api/support/messages", "POST", support, status=403,
            extra_headers={"Origin": "https://example.invalid"},
        )
        support_submission = submission_headers()

        def send_support():
            return Client().request("/api/support/messages", "POST", support, status=201, extra_headers=support_submission)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first_support = pool.submit(send_support)
            retried_support = pool.submit(send_support)
            assert first_support.result() == retried_support.result() == {"received": True}
        reader.request(
            "/api/support/messages", "POST", {**support, "content": "不同提交内容"},
            status=409, extra_headers=support_submission,
        )
        additional_support = {**support, "contact": "fixtureReply", "content": "补充说明\n可以通过这个微信联系。"}
        assert reader.request("/api/support/messages", "POST", additional_support, status=201) == {"received": True}
        assert reader.request("/api/session")["user"] is None
        reader.request("/api/support/messages", status=404)
        reader.request("/api/admin/support-messages", status=401)
        reader.request("/api/admin/support-count", status=401)
        assert administrator.request("/api/admin/support-count") == {"count": 2}
        message_counts_url = "/api/admin/message-counts"
        reader.request(message_counts_url, status=401)
        assert administrator.request(message_counts_url) == {"supportCount": 2, "unreadCount": 0, "byUser": {}}
        inbox = administrator.request("/api/admin/support-messages")["messages"]
        assert [message["content"] for message in inbox] == [additional_support["content"], support["content"]]
        assert [message["contact"] for message in inbox] == ["fixtureReply", ""]
        assert all(message["username"] == "fixtureNeed" and message["createdAt"] for message in inbox)
        assert all(message["userId"] is None and message["avatarUrl"] == "/avatars/1.png" for message in inbox)

        def registration(username, confirmation=password):
            return {
                "username": username, "wechat": "wx_" + username,
                "password": password, "confirmPassword": confirmation,
            }

        missing = buyer.request(
            "/api/auth/login", "POST", {"username": "fixtureNeed", "password": password}, status=401
        )
        assert "code" not in missing
        buyer.request("/api/auth/login", "POST", registration("fixtureNeed"), status=401)
        assert buyer.request("/api/session")["user"] is None
        buyer.request("/api/auth/register", "POST", {"username": "fixtureNeed", "password": password}, status=400)
        buyer.request("/api/auth/register", "POST", registration("fixtureNeed", "different-password"), status=400)
        missing_wechat = registration("fixtureNeed")
        del missing_wechat["wechat"]
        buyer.request("/api/auth/register", "POST", missing_wechat, status=400)
        buyer.request("/api/auth/register", "POST", {**registration("fixtureNeed"), "wechat": "  "}, status=400)
        buyer.request("/api/auth/register", "POST", {**registration("fixtureNeed"), "username": ""}, status=400)
        buyer.request("/api/auth/register", "POST", {**registration("fixtureNeed"), "phone": "无效号码"}, status=400)
        original = buyer.request(
            "/api/auth/register", "POST",
            {**registration("fixtureNeed"), "wechat": "  wx_fixtureNeed  ", "phone": "＋８６ １３８ ００００ ００００"}, status=201,
        )["user"]
        assert original["role"] == "member"
        assert original["username"] == "fixtureNeed" and original["wechat"] == "wx_fixtureNeed"
        assert buyer.request("/api/session")["user"]["wechat"] == "wx_fixtureNeed"
        reader.request("/api/auth/login", "POST", {"username": original["wechat"], "password": password}, status=401)
        assert original["nickname"] == original["username"] and original["avatarChoice"] == 1
        assert original["customNickname"] == "" and original["avatarUrl"] == "/avatars/1.png"
        assert all(reader.request(f"/avatars/{index}.png").startswith(b"\x89PNG\r\n\x1a\n") for index in range(1, 10))
        provider_user = provider.request("/api/auth/register", "POST", registration("fixtureGive"), status=201)["user"]
        assert provider_user["role"] == "member"
        provider_id = provider_user["id"]
        provider_url = f"/api/members/{provider_id}"
        provider_admin_url = f"/api/admin/users/{provider_id}"
        reader.request(provider_url, status=404)
        reader.request(provider_admin_url, status=401)
        reader.request(f"/api/members/{admin['id']}", status=404)
        provider_upload = (avatar_assets / "4.png").read_bytes()
        provider_profile = provider.request(
            "/api/profile", "PATCH", {"avatar": {"image": b64encode(provider_upload).decode("ascii")}},
        )["user"]
        provider_version = provider_profile["avatarUrl"].split("?", 1)[1]
        provider_avatar = f"{provider_url}/avatar?{provider_version}"
        provider_admin_avatar = f"/api/admin/avatars/{provider_id}?{provider_version}"
        assert administrator.request(provider_admin_url)["user"]["avatarUrl"] == provider_admin_avatar
        assert administrator.request(provider_admin_avatar) == provider_upload
        reader.request(provider_admin_avatar, status=401)
        reader.request(provider_avatar, status=404)
        unclassified = administrator.request("/api/admin/users?role=member")["users"]
        assert {person["id"] for person in unclassified} == {original["id"], provider_user["id"]}
        assert {person["id"]: person["phone"] for person in unclassified} == {original["id"]: "+8613800000000", provider_id: ""}
        assert "phone" not in original and "phone" not in buyer.request("/api/session")["user"]
        assert not administrator.request("/api/admin/users?role=need")["users"]
        assert not administrator.request("/api/admin/users?role=give")["users"]
        reader.request("/api/admin/users", status=401)
        all_users = {person["id"]: person for person in administrator.request("/api/admin/users")["users"]}
        assert set(all_users) == {original["id"], provider_id}
        buyer_admin_url = f"/api/admin/users/{original['id']}"
        buyer_registration = all_users[original["id"]]
        assert buyer_registration["phone"] == "+8613800000000"
        assert buyer_registration["wechat"] == "wx_fixtureNeed"
        assert administrator.request(buyer_admin_url)["user"]["wechat"] == "wx_fixtureNeed"
        assert all_users[provider_id]["wechat"] == "wx_fixtureGive" and all_users[provider_id]["phone"] == ""
        assert buyer_registration["roles"] == ["member"] and buyer_registration["postCount"] == 0
        first_login_at = buyer_registration["firstLoginAt"]
        assert datetime.fromisoformat(first_login_at).tzinfo is not None
        assert buyer_registration["lastLoginAt"] == first_login_at
        for person in all_users.values():
            assert not person.keys() & {"password", "passwordHash", "salt", "token", "username_key"}
        buyer.request("/api/admin/support-messages", status=401)
        buyer.request(history_url, status=401)
        reader.request(
            "/api/auth/register", "POST", registration("FIXTURENEED"), status=409
        )
        buyer.request("/api/admin/users?role=need", status=401)
        assert buyer.request("/api/admin/session")["user"] is None
        administrator.request("/api/auth/login", "POST", {"username": "本地管理测试", "password": password}, status=401)
        buyer.request("/api/admin/login", "POST", {"username": "fixtureNeed", "password": password}, status=401)
        assert buyer.request("/api/session")["user"]["id"] == original["id"]
        buyer.request("/api/admin/login", "POST", {"username": "本地管理测试", "password": password})
        assert buyer.request("/api/admin/session")["user"]["id"] == admin["id"]
        assert buyer.request("/api/session")["user"]["id"] == original["id"]
        buyer.request("/api/admin/logout", "POST", {})
        assert buyer.request("/api/admin/session")["user"] is None
        assert buyer.request("/api/session")["user"]["id"] == original["id"]
        reader.request("/api/inbox", status=401)
        buyer.request("/api/admin/inbox/count", status=401)
        administrator.request("/api/inbox", status=401)
        buyer_id = original["id"]
        admin_inbox_url = f"/api/admin/inbox?userId={buyer_id}"
        admin_inbox_count = "/api/admin/inbox/count"
        assert buyer.request("/api/inbox") == {"messages": [], "unreadCount": 0}
        notification_values = {"userId": buyer_id, "kind": "system", "content": "测试活动通知"}
        notification_submission = submission_headers()
        notification = administrator.request(
            "/api/admin/inbox", "POST", notification_values, extra_headers=notification_submission,
        )["message"]
        buyer.request("/api/admin/inbox", "POST", notification_values, status=401, extra_headers=notification_submission)
        assert administrator.request(
            "/api/admin/inbox", "POST", notification_values, extra_headers=notification_submission,
        ) == {"message": notification}
        conversation = administrator.request("/api/admin/inbox", "POST", {
            "userId": buyer_id, "kind": "conversation", "content": "有需要可以回复官方",
        })["message"]
        assert notification["sentByMe"] and conversation["sentByMe"]
        assert buyer.request("/api/inbox/count") == {"unreadCount": 2}
        assert provider.request("/api/inbox?userId=" + str(buyer_id)) == {"messages": [], "unreadCount": 0}
        assert provider.request("/api/inbox/read", "POST", {
            "kind": "system", "throughId": notification["id"],
        }) == {"unreadCount": 0}
        assert buyer.request("/api/inbox") == {"messages": [
            {**conversation, "sentByMe": False, "unread": True},
            {**notification, "sentByMe": False, "unread": True},
        ], "unreadCount": 2}
        assert buyer.request("/api/inbox/read", "POST", {
            "kind": "conversation", "throughId": conversation["id"],
        }) == {"unreadCount": 1}
        assert buyer.request("/api/inbox/count") == {"unreadCount": 1}
        reply_values = {"content": "收到，谢谢", "kind": "system"}
        reply_submission = submission_headers()
        reply = buyer.request("/api/inbox", "POST", reply_values, status=201, extra_headers=reply_submission)["message"]
        assert buyer.request(
            "/api/inbox", "POST", reply_values, status=201, extra_headers=reply_submission,
        ) == {"message": reply}
        assert reply["kind"] == "conversation" and reply["sentByMe"] and not reply["unread"]
        admin_inbox = administrator.request(admin_inbox_url)
        assert admin_inbox == {"messages": [
            {**reply, "sentByMe": False, "unread": True}, conversation, notification,
        ], "unreadCount": 1}
        assert administrator.request(admin_inbox_count) == {"unreadCount": 1, "byUser": {str(buyer_id): 1}}
        assert administrator.request(message_counts_url) == {
            "supportCount": 2, "unreadCount": 1, "byUser": {str(buyer_id): 1},
        }
        assert administrator.request("/api/admin/inbox/read", "POST", {
            "userId": buyer_id, "throughId": reply["id"],
        }) == {"unreadCount": 0, "byUser": {}}
        assert administrator.request(admin_inbox_url)["unreadCount"] == 0
        assert buyer.request("/api/inbox/count") == {"unreadCount": 1}
        assert buyer.request("/api/inbox/read", "POST", {
            "kind": "system", "throughId": notification["id"],
        }) == {"unreadCount": 0}
        post_values = {"role": "need", "category": "找开发", "content": "搭建需求登记小工具"}
        post_submission = submission_headers()
        post = buyer.request("/api/posts", "POST", post_values, status=201, extra_headers=post_submission)["post"]
        reader.request("/api/posts", "POST", post_values, status=401, extra_headers=post_submission)
        assert buyer.request(
            "/api/posts", "POST", dict(reversed(list(post_values.items()))), status=201, extra_headers=post_submission,
        ) == {"post": post}
        buyer.request(
            "/api/posts", "POST", {**post_values, "content": "另一条需求"}, status=409, extra_headers=post_submission,
        )
        assert [event["postId"] for event in administrator.request(history_url)["events"]] == [post["id"]]
        assert post["category"] == "开发"
        assert post["userId"] == original["id"] and post["avatarUrl"] == "/avatars/1.png"
        assert reader.request("/api/posts?role=need")["posts"][0]["id"] == post["id"]
        reader.request("/api/posts/mine", status=401)
        assert buyer.request("/api/posts/mine")["posts"] == [{**post, "active": True, "isWish": False}]
        assert provider.request("/api/posts/mine")["posts"] == []
        detail = reader.request(f"/api/posts/{post['id']}")
        assert detail["post"]["active"] is True and detail["post"]["canEdit"] is False and detail["comments"] == []
        assert detail["queue"] is None
        assert "wechat" not in detail["post"] and "wechat" not in reader.request("/api/posts?role=need")["posts"][0]
        buyer.request(f"/api/posts/{post['id']}/queue", "POST", {"joined": True}, status=400)
        assert buyer.request(f"/api/posts/{post['id']}")["post"]["canEdit"] is True
        provider.request(f"/api/posts/{post['id']}", "PATCH", {"content": "越权更新"}, status=403)
        reader.request(f"/api/posts/{post['id']}/comments", "POST", {"content": "访客留言"}, status=401)
        comments_url = f"/api/posts/{post['id']}/comments"
        comment_values = {"content": "请问交付时间？"}
        comment_submission = submission_headers()
        comment = provider.request(
            comments_url, "POST", comment_values, status=201, extra_headers=comment_submission,
        )["comment"]
        assert provider.request(
            comments_url, "POST", comment_values, status=201, extra_headers=comment_submission,
        ) == {"comment": comment}
        assert comment["id"] and comment["createdAt"]
        assert comment["username"] == "fixtureGive" and comment["content"] == "请问交付时间？"
        assert comment["userId"] == provider_id and comment["avatarUrl"] == provider_avatar
        assert reader.request(provider_url)["user"] == {
            "id": provider_id, "username": "fixtureGive", "nickname": "fixtureGive", "avatarUrl": provider_avatar,
        }
        assert reader.request(provider_avatar) == provider_upload
        assert reader.request(f"/api/posts/{post['id']}")["comments"] == [comment]
        assert buyer.request("/api/messages")["messages"] == []
        edited_post = buyer.request(
            f"/api/posts/{post['id']}", "PATCH", {"content": "编辑后的需求", "category": "找指导"}
        )["post"]
        assert edited_post["content"] == "编辑后的需求" and edited_post["category"] == "指导"
        provider_service = provider.request(
            "/api/posts", "POST", {"role": "give", "category": "开发", "content": "提供前端技术支持"},
            status=201, extra_headers=post_submission,
        )["post"]
        assert len(administrator.request("/api/admin/users?role=need")["users"]) == 1
        assert len(administrator.request("/api/admin/users?role=give")["users"]) == 1
        assert not administrator.request("/api/admin/users?role=member")["users"]
        buyer_service = buyer.request(
            "/api/posts", "POST", {"role": "give", "category": "协作", "content": "可以提供产品测试"}, status=201
        )["post"]
        assert buyer.request("/api/posts/mine?role=give")["posts"] == [{**buyer_service, "active": True, "isWish": False}]
        assert [entry["id"] for entry in buyer.request("/api/posts/mine?role=need")["posts"]] == [post["id"]]
        assert {entry["id"] for entry in buyer.request("/api/posts/mine")["posts"]} == {post["id"], buyer_service["id"]}
        buyer.request("/api/posts/mine?role=admin", status=400)
        assert {entry["id"] for entry in administrator.request("/api/admin/users?role=give")["users"]} == {
            original["id"], provider_user["id"]
        }
        assert administrator.request("/api/admin/posts?role=need")["posts"][0]["id"] == post["id"]
        all_users = {person["id"]: person for person in administrator.request("/api/admin/users")["users"]}
        assert set(all_users[original["id"]]["roles"]) == {"need", "give"}
        assert all_users[original["id"]]["postCount"] == 2
        assert all_users[provider_id]["roles"] == ["give"]
        direct_message_values = {"postId": post["id"], "content": "我可以协助"}
        direct_message_submission = submission_headers()
        direct_message_response = provider.request(
            "/api/messages", "POST", direct_message_values, status=201, extra_headers=direct_message_submission,
        )
        assert provider.request(
            "/api/messages", "POST", direct_message_values, status=201, extra_headers=direct_message_submission,
        ) == direct_message_response
        direct_messages = buyer.request("/api/messages")["messages"]
        assert len(direct_messages) == 1
        direct_message = direct_messages[0]
        assert direct_message["content"] == "我可以协助"
        assert direct_message["fromUserId"] == provider_id and direct_message["fromAvatarUrl"] == provider_avatar
        assert direct_message["toUserId"] == original["id"] and direct_message["toAvatarUrl"] == "/avatars/1.png"
        assert provider.request("/api/messages")["messages"][0]["content"] == "我可以协助"
        assert reader.request(f"/api/posts/{post['id']}")["comments"] == [comment]

        buyer.request("/api/admin/login", "POST", {"username": "本地管理测试", "password": password})
        buyer.request("/api/auth/logout", "POST", {})
        assert buyer.request("/api/session")["user"] is None
        assert buyer.request("/api/admin/session")["user"]["id"] == admin["id"]
        buyer.request("/api/admin/logout", "POST", {})
        wrong_password = password.upper()
        buyer.request(
            "/api/auth/login", "POST",
            {"username": "FIXTURENEED", "password": wrong_password, "confirmPassword": wrong_password}, status=401,
        )
        assert administrator.request(buyer_admin_url)["user"]["lastLoginAt"] == first_login_at
        elapsed = time.time() - datetime.fromisoformat(first_login_at).timestamp()
        if elapsed < 1:
            time.sleep(1 - elapsed)
        renewed = buyer.request("/api/auth/login", "POST", {"username": "FIXTURENEED", "password": password})["user"]
        assert renewed == original
        buyer_login = administrator.request(buyer_admin_url)["user"]
        assert buyer_login["firstLoginAt"] == first_login_at
        assert datetime.fromisoformat(buyer_login["lastLoginAt"]) > datetime.fromisoformat(first_login_at)
        renamed = buyer.request("/api/account", "PATCH", {"username": "新账号Mixed", "password": password})["user"]
        assert renamed["id"] == original["id"] and renamed["username"] == "新账号Mixed"
        assert renamed["wechat"] == original["wechat"]
        assert reader.request("/api/posts?role=need")["posts"][0]["username"] == renamed["username"]
        assert renamed["nickname"] == renamed["username"]
        reader.request(
            "/api/auth/register", "POST", registration("fixtureNeed"), status=409
        )

        reader.request("/api/profile", "PATCH", {"wechat": "wx_unowned"}, status=401)
        reader.request("/api/profile", "PATCH", {"nickname": "访客"}, status=401)
        contact_updated = buyer.request("/api/profile", "PATCH", {"wechat": "  wx_updated  "})["user"]
        assert contact_updated["username"] == renamed["username"] and contact_updated["wechat"] == "wx_updated"
        assert administrator.request(buyer_admin_url)["user"]["wechat"] == "wx_updated"
        preset = buyer.request("/api/profile", "PATCH", {"nickname": "重庆小熊", "avatar": {"choice": 9}})["user"]
        assert preset["nickname"] == preset["customNickname"] == "重庆小熊"
        assert preset["avatarChoice"] == 9 and preset["avatarUrl"] == "/avatars/9.png"
        upload = (avatar_assets / "3.png").read_bytes()
        uploaded = buyer.request("/api/profile", "PATCH", {"avatar": {"image": b64encode(upload).decode("ascii")}})["user"]
        assert uploaded["id"] == original["id"] and uploaded["avatarChoice"] is None
        assert uploaded["wechat"] == "wx_updated"
        assert uploaded["avatarUrl"].startswith("/api/profile/avatar?v=")
        assert buyer.request(uploaded["avatarUrl"]) == upload
        reader.request(uploaded["avatarUrl"], status=401)
        assert provider.request(uploaded["avatarUrl"]) == provider_upload
        owner_id = original["id"]
        owner_url = f"/api/members/{owner_id}"
        version = uploaded["avatarUrl"].split("?", 1)[1]
        owner_avatar = f"{owner_url}/avatar?{version}"
        owner_admin_avatar = f"/api/admin/avatars/{owner_id}?{version}"
        assert reader.request(owner_url) == {"user": {
            "id": owner_id, "username": renamed["username"], "nickname": "重庆小熊", "avatarUrl": owner_avatar,
        }}
        assert reader.request(owner_avatar) == upload
        reader.request(f"{owner_url}/avatar", status=404)
        admin_owner = administrator.request(f"/api/admin/users/{owner_id}")["user"]
        assert admin_owner["nickname"] == "重庆小熊" and admin_owner["avatarUrl"] == owner_admin_avatar
        assert administrator.request(owner_admin_avatar) == upload
        assert reader.request(f"/api/posts/{post['id']}")["post"]["avatarUrl"] == owner_avatar
        buyer.request(
            "/api/profile", "PATCH",
            {"username": "BadRename", "password": password, "avatar": {"image": "dGVzdA=="}}, status=400,
        )
        assert buyer.request("/api/session")["user"] == uploaded
        with closing(sqlite3.connect(Path(data_dir) / "wish-pool.sqlite3")) as db:
            assert db.execute("SELECT avatar_image FROM member_profiles WHERE user_id = ?", (original["id"],)).fetchone() == (upload,)

        event = administrator.request(
            "/api/admin/activity", "PUT", {"number": 23, "drawAt": "2027-01-10T20:00:00+08:00"}
        )
        assert event == reader.request("/api/activity") and event["number"] == 23
        reader.request("/api/wishes/current", status=401)
        reader.request("/api/wishes/clear", "POST", {}, status=401)
        assert buyer.request("/api/wishes/current") == {"wish": None}
        wish_content = "帮助社区整理需求"
        wish = buyer.request("/api/wishes", "POST", {"content": wish_content}, status=201)["wish"]
        assert buyer.request("/api/wishes/current") == {"wish": wish}
        buyer.request("/api/wishes", "POST", {"content": "重复提交本期愿望"}, status=409)
        assert administrator.request("/api/admin/wishes")["wishes"][0]["activityNumber"] == wish["activityNumber"] == 23
        wish_post_id = wish["postId"]
        wish_post = reader.request("/api/posts?role=need")["posts"][0]
        assert wish_post == {
            "id": wish_post_id, "username": renamed["username"], "role": "need",
            "category": "许愿池", "content": wish_content, "createdAt": wish["createdAt"],
            "completedAt": None, "resultUrl": "",
            "userId": owner_id, "nickname": "重庆小熊", "avatarUrl": owner_avatar,
        }
        assert administrator.request("/api/admin/posts?role=need")["posts"][0] == {
            **wish_post, "active": True, "avatarUrl": owner_admin_avatar,
        }
        wish_detail = reader.request(f"/api/posts/{wish_post_id}")
        assert wish_detail["post"]["isWish"] and wish_detail["post"]["canEdit"] is False
        assert buyer.request(f"/api/posts/{wish_post_id}")["post"]["canEdit"] is True
        wish_url = f"/api/posts/{wish_post_id}"
        queue_url = f"{wish_url}/queue"
        buyer_member = {
            "userId": owner_id, "username": renamed["username"], "nickname": "重庆小熊", "avatarUrl": owner_avatar,
        }
        provider_member = {
            "userId": provider_id, "username": "fixtureGive", "nickname": "fixtureGive", "avatarUrl": provider_avatar,
        }
        assert wish_detail["queue"] == expected_queue(None)
        reader.request(queue_url, "POST", {"joined": True}, status=401)
        provider.request(queue_url, "POST", {"joined": 1}, status=400)
        assert provider.request(queue_url, "POST", {"joined": True})["queue"] == expected_queue(1, provider_member)
        assert buyer.request(queue_url, "POST", {"joined": True})["queue"] == expected_queue(2, provider_member, buyer_member)
        assert provider.request(queue_url, "POST", {"joined": True})["queue"] == expected_queue(1, provider_member, buyer_member)
        assert reader.request(wish_url)["queue"] == expected_queue(None, provider_member, buyer_member)
        for _ in range(2):
            assert provider.request(queue_url, "POST", {"joined": False})["queue"] == expected_queue(None, buyer_member)
        assert buyer.request(wish_url)["queue"] == expected_queue(1, buyer_member)
        queue_only = Client()
        queue_username = "fixtureQueue"
        queue_only.request("/api/auth/register", "POST", registration(queue_username), status=201)
        queue_upload = (avatar_assets / "5.png").read_bytes()
        queue_nickname = "只排愿望队列的社区成员"
        queue_profile = queue_only.request("/api/profile", "PATCH", {
            "nickname": queue_nickname, "avatar": {"image": b64encode(queue_upload).decode("ascii")},
        })["user"]
        queue_member_id = queue_profile["id"]
        queue_member_url = f"/api/members/{queue_member_id}"
        queue_member_avatar = f"{queue_member_url}/avatar?{queue_profile['avatarUrl'].split('?', 1)[1]}"
        queue_member = {
            "userId": queue_member_id, "username": queue_username, "nickname": queue_nickname, "avatarUrl": queue_member_avatar,
        }
        reader.request(queue_member_url, status=404)
        reader.request(queue_member_avatar, status=404)
        assert queue_only.request(queue_url, "POST", {"joined": True})["queue"] == expected_queue(2, buyer_member, queue_member)
        assert reader.request(queue_member_url)["user"] == {
            "id": queue_member_id, "username": queue_username, "nickname": queue_nickname, "avatarUrl": queue_member_avatar,
        }
        assert reader.request(queue_member_avatar) == queue_upload
        members = [buyer_member, queue_member, provider_member]
        assert provider.request(queue_url, "POST", {"joined": True})["queue"] == expected_queue(3, *members)

        queue_member_admin_url = f"/api/admin/users/{queue_member_id}"
        administrator.request(queue_member_admin_url, "PATCH", {"active": False})
        assert provider.request(wish_url)["queue"] == expected_queue(2, buyer_member, provider_member)
        reader.request(queue_member_url, status=404)
        reader.request(queue_member_avatar, status=404)
        administrator.request(queue_member_admin_url, "PATCH", {"active": True})
        queue_only.request("/api/auth/login", "POST", registration(queue_username))
        assert queue_only.request(wish_url)["queue"] == expected_queue(2, *members)
        renamed_wish = buyer.request(
            f"/api/posts/{wish_post_id}", "PATCH", {"content": "编辑后的愿望", "category": "许愿池"}
        )["post"]
        assert renamed_wish["isWish"] and renamed_wish["content"] == "编辑后的愿望"
        assert buyer.request("/api/wishes/current")["wish"]["content"] == "编辑后的愿望"
        buyer.request(f"/api/posts/{wish_post_id}", "PATCH", {"category": "开发"}, status=400)
        assert buyer.request("/api/wishes/current")["wish"]["content"] == "编辑后的愿望"
        administrator.request(
            f"/api/posts/{wish_post_id}/comments", "POST", {"content": "管理员身份留言不允许"}, status=401
        )
        wish = {**wish, "content": "编辑后的愿望"}
        administrator.request(f"/api/admin/posts/{wish_post_id}", "PATCH", {"active": False})
        assert wish_post_id not in {item["id"] for item in reader.request("/api/posts?role=need")["posts"]}
        assert buyer.request("/api/posts/mine?role=need")["posts"][0] == {
            **wish_post, "content": "编辑后的愿望", "active": False, "isWish": True,
            "avatarUrl": uploaded["avatarUrl"],
        }
        reader.request(wish_url, status=404)
        provider.request(wish_url, status=404)
        hidden_wish = buyer.request(wish_url)
        assert hidden_wish["post"]["active"] is False and hidden_wish["post"]["canEdit"] is True
        assert hidden_wish["comments"] == [] and hidden_wish["queue"] is None
        reader.request(queue_member_url, status=404)
        reader.request(queue_member_avatar, status=404)
        provider.request(queue_url, "POST", {"joined": False}, status=404)
        provider.request(f"/api/posts/{wish_post_id}/comments", "POST", {"content": "已下线留言"}, status=404)
        assert buyer.request(wish_url, "PATCH", {"content": wish["content"]})["post"]["active"] is False
        reader.request(wish_url, status=404)
        assert buyer.request("/api/wishes/current") == {"wish": wish}
        administrator.request(f"/api/admin/posts/{wish_post_id}", "PATCH", {"active": True})
        assert provider.request(wish_url)["queue"] == expected_queue(3, *members)
        assert reader.request(queue_member_avatar) == queue_upload
        wish_message = provider.request(
            "/api/messages", "POST", {"postId": wish_post_id, "content": "我也关注这个愿望"}, status=201
        )["message"]
        other_wish = provider.request("/api/wishes", "POST", {"content": "整理案例展示"}, status=201)["wish"]
        administrator.request("/api/admin/activity", "PUT", {"number": 24, "drawAt": None})
        assert buyer.request("/api/wishes/current") == {"wish": None}
        later_wish = buyer.request("/api/wishes", "POST", {"content": "策划下一期活动"}, status=201)["wish"]
        stale_clear = buyer.request("/api/wishes/clear", "POST", {"postId": wish_post_id}, status=409)
        assert stale_clear["code"] == "wish_changed"
        assert buyer.request("/api/wishes/current") == {"wish": later_wish}
        administrator.request("/api/admin/activity", "PUT", event)

        completed_wish = administrator.request(f"/api/admin/posts/{wish_post_id}", "PATCH", {"completed": True})["post"]
        assert completed_wish["category"] == "许愿池" and completed_wish["completedAt"]
        assert reader.request(wish_url)["post"]["completedAt"] == completed_wish["completedAt"]
        assert buyer.request("/api/wishes/clear", "POST", {"postId": wish_post_id}) == {"wish": None}
        assert buyer.request("/api/wishes/clear", "POST", {}) == {"wish": None}
        assert buyer.request("/api/wishes/current") == {"wish": None}
        assert provider.request("/api/wishes/current") == {"wish": other_wish}
        assert [item["id"] for item in buyer.request("/api/posts/mine?role=need")["posts"]] == [
            later_wish["postId"], post["id"],
        ]
        assert [item["id"] for item in provider.request("/api/posts/mine?role=need")["posts"]] == [other_wish["postId"]]
        administrator.request("/api/admin/activity", "PUT", {"number": 24, "drawAt": None})
        assert buyer.request("/api/wishes/current") == {"wish": later_wish}
        administrator.request("/api/admin/activity", "PUT", event)
        for path in ("/api/posts?role=need", "/api/admin/posts?role=need"):
            client = administrator if path.startswith("/api/admin/") else reader
            post_ids = {item["id"] for item in client.request(path)["posts"]}
            assert wish_post_id not in post_ids
            assert {post["id"], other_wish["postId"], later_wish["postId"]} <= post_ids
        administrator.request(f"/api/admin/posts/{wish_post_id}", "PATCH", {"active": True}, status=404)
        administrator.request(f"/api/admin/posts/{wish_post_id}", "PATCH", {"completed": True}, status=404)
        provider.request(queue_url, "POST", {"joined": True}, status=404)
        reader.request(queue_member_url, status=404)
        reader.request(queue_member_avatar, status=404)
        provider.request("/api/messages", "POST", {"postId": wish_post_id, "content": "测试"}, status=404)
        assert wish_message["id"] in {item["id"] for item in buyer.request("/api/messages")["messages"]}
        with closing(sqlite3.connect(Path(data_dir) / "wish-pool.sqlite3")) as db:
            assert db.execute("SELECT active, content FROM posts WHERE id = ?", (wish_post_id,)).fetchone() == (0, "")
            assert not db.execute("SELECT 1 FROM wish_queue WHERE post_id = ?", (wish_post_id,)).fetchone()
        replacement = buyer.request("/api/wishes", "POST", {"content": "替换本期愿望"}, status=201)["wish"]
        assert replacement["postId"] != wish_post_id
        replacement_url = f"/api/posts/{replacement['postId']}"
        assert buyer.request(replacement_url)["queue"] == expected_queue(None)
        assert buyer.request(f"{replacement_url}/queue", "POST", {"joined": True})["queue"] == expected_queue(1, buyer_member)
        assert queue_only.request(f"{replacement_url}/queue", "POST", {"joined": True})["queue"] == expected_queue(
            2, buyer_member, queue_member,
        )
        buyer.request("/api/wishes/clear", "POST", {"postId": wish_post_id}, status=409)
        assert buyer.request("/api/wishes/current") == {"wish": replacement}

        post_url = f"/api/posts/{post['id']}"
        admin_post_url = f"/api/admin/posts/{post['id']}"
        assert post["completedAt"] is None and post["resultUrl"] == ""
        buyer.request(admin_post_url, "PATCH", {"completed": True}, status=401)
        reader.request(admin_post_url, "PATCH", {"completed": True}, status=401)
        administrator.request(f"/api/admin/posts/{provider_service['id']}", "PATCH", {"completed": True}, status=400)
        administrator.request(admin_post_url, "PATCH", {"completed": "true"}, status=400)
        for unsafe_url in ("javascript:alert(1)", "//example.com/result", "https://"):
            administrator.request(admin_post_url, "PATCH", {"completed": True, "resultUrl": unsafe_url}, status=400)
        assert reader.request(post_url)["post"]["completedAt"] is None

        completed = administrator.request(admin_post_url, "PATCH", {"completed": True})["post"]
        completed_at = completed["completedAt"]
        assert datetime.fromisoformat(completed_at).tzinfo is not None and completed["resultUrl"] == ""
        result_url = "https://example.com/result?source=wishforge#details"
        completed = administrator.request(admin_post_url, "PATCH", {"completed": True, "resultUrl": result_url})["post"]
        assert completed["completedAt"] == completed_at and completed["resultUrl"] == result_url
        market_posts = {item["id"]: item for item in reader.request("/api/posts?role=need")["posts"]}
        owned_posts = {item["id"]: item for item in buyer.request("/api/posts/mine?role=need")["posts"]}
        for item in (market_posts[post["id"]], owned_posts[post["id"]], reader.request(post_url)["post"]):
            assert item["completedAt"] == completed_at and item["resultUrl"] == result_url

        administrator.request(admin_post_url, "PATCH", {"active": False})
        assert post["id"] not in {item["id"] for item in reader.request("/api/posts?role=need")["posts"]}
        reader.request(post_url, status=404)
        assert buyer.request(post_url)["post"]["completedAt"] == completed_at
        administrator.request(admin_post_url, "PATCH", {"active": True})
        assert reader.request(post_url)["post"]["resultUrl"] == result_url

        administrator.request(f"/api/admin/users/{provider_user['id']}", "PATCH", {"active": False})
        assert provider.request("/api/session")["user"] is None
        reader.request(provider_url, status=404)
        reader.request(provider_avatar, status=404)
        assert administrator.request(provider_admin_url)["user"]["active"] is False
        administrator.request("/api/admin/inbox", "POST", {
            "userId": provider_id, "kind": "system", "content": "停用账号不可接收消息",
        }, status=409)
        assert administrator.request(f"/api/admin/inbox?userId={provider_id}") == {"messages": [], "unreadCount": 0}
        assert administrator.request(provider_admin_avatar) == provider_upload
        administrator.request(f"/api/admin/users/{provider_user['id']}", "PATCH", {"active": True})
        assert provider.request("/api/auth/login", "POST", {"username": "fixtureGive", "password": password})["user"]["id"] == provider_user["id"]

        deletable_post = buyer.request(
            "/api/posts", "POST", {"role": "need", "category": "指导", "content": "用于删除权限回归的需求"}, status=201
        )["post"]
        deletable_url = f"/api/posts/{deletable_post['id']}"
        reader.request(deletable_url, "DELETE", {}, status=401)
        provider.request(deletable_url, "DELETE", {}, status=403)
        buyer.request(
            deletable_url, "DELETE", {}, status=403, extra_headers={"Origin": "https://example.invalid"},
        )
        deletion_comment = provider.request(
            f"{deletable_url}/comments", "POST", {"content": "这条留言随需求删除"}, status=201
        )["comment"]
        deletion_message = provider.request(
            "/api/messages", "POST", {"postId": deletable_post["id"], "content": "这条私信随需求删除"}, status=201
        )["message"]
        assert deletion_comment["content"] == "这条留言随需求删除"
        assert buyer.request(deletable_url, "DELETE", {}) == {"deleted": True}
        reader.request(deletable_url, status=404)
        buyer.request(deletable_url, status=404)
        buyer.request(deletable_url, "DELETE", {}, status=404)
        assert deletable_post["id"] not in {item["id"] for item in buyer.request("/api/posts/mine")["posts"]}
        assert deletion_message["id"] not in {item["id"] for item in buyer.request("/api/messages")["messages"]}
        assert deletion_message["id"] not in {item["id"] for item in provider.request("/api/messages")["messages"]}
        with closing(sqlite3.connect(Path(data_dir) / "wish-pool.sqlite3")) as db:
            assert not db.execute("SELECT 1 FROM post_comments WHERE post_id = ?", (deletable_post["id"],)).fetchone()
            assert not db.execute("SELECT 1 FROM messages WHERE post_id = ?", (deletable_post["id"],)).fetchone()
        service_url = f"/api/posts/{buyer_service['id']}"
        admin_service_url = f"/api/admin/posts/{buyer_service['id']}"
        assert administrator.request(admin_service_url, "PATCH", {"active": False})["post"]["active"] is False
        reader.request(service_url, status=404)
        assert buyer.request("/api/posts/mine?role=give")["posts"][0]["active"] is False
        assert buyer.request(service_url)["post"]["canEdit"] is True
        edited_service = buyer.request(service_url, "PATCH", {"content": "下架后更新的服务"})["post"]
        assert edited_service["active"] is False
        assert buyer.request(service_url, "DELETE", {}) == {"deleted": True}
        assert buyer.request("/api/posts/mine?role=give")["posts"] == []
        assert [entry["id"] for entry in reader.request("/api/posts?role=give")["posts"]] == [provider_service["id"]]
        administrator.request(admin_service_url, "PATCH", {"active": True}, status=404)

        detail_wish = queue_only.request("/api/wishes", "POST", {"content": "通过详情删除的愿望"}, status=201)["wish"]
        detail_wish_url = f"/api/posts/{detail_wish['postId']}"
        assert detail_wish["postId"] > deletable_post["id"]
        buyer.request(f"{detail_wish_url}/queue", "POST", {"joined": True})
        detail_wish_message = buyer.request(
            "/api/messages", "POST", {"postId": detail_wish["postId"], "content": "可以一起完成"}, status=201,
        )["message"]
        buyer.request(detail_wish_url, "DELETE", {}, status=403)
        assert queue_only.request(detail_wish_url, "DELETE", {}) == {"deleted": True}
        assert queue_only.request("/api/wishes/current") == {"wish": None}
        reader.request(detail_wish_url, status=404)
        assert queue_only.request("/api/posts/mine?role=need") == {"posts": []}
        assert detail_wish_message["id"] in {entry["id"] for entry in queue_only.request("/api/messages")["messages"]}
        with closing(sqlite3.connect(Path(data_dir) / "wish-pool.sqlite3")) as db:
            assert not db.execute("SELECT 1 FROM wish_queue WHERE post_id = ?", (detail_wish["postId"],)).fetchone()
        next_wish = queue_only.request("/api/wishes", "POST", {"content": "删除后重新提交愿望"}, status=201)["wish"]
        assert next_wish["postId"] > detail_wish["postId"]
        assert queue_only.request("/api/wishes/clear", "POST", {"postId": next_wish["postId"]}) == {"wish": None}
        assert buyer.request("/api/wishes/current") == {"wish": replacement}

        history_before_restart = administrator.request(history_url)["events"]
        assert [entry["id"] for entry in history_before_restart] == sorted(
            {entry["id"] for entry in history_before_restart}, reverse=True,
        )

        def historical_actions(post_id):
            return [
                (entry["action"], entry["role"], entry["category"], entry["content"],
                 entry["ownerUsername"], entry["actorUsername"])
                for entry in history_before_restart if entry["postId"] == post_id and entry["createdAt"]
            ]

        def history_entries(role, published, owner):
            return [("publish", role, published["category"], published["content"], owner, owner)]

        assert historical_actions(post["id"]) == history_entries("need", post, original["username"])
        assert historical_actions(provider_service["id"]) == history_entries("give", provider_service, provider_user["username"])
        assert historical_actions(deletable_post["id"]) == [
            ("delete", "need", deletable_post["category"], deletable_post["content"], renamed["username"], renamed["username"]),
            *history_entries("need", deletable_post, renamed["username"]),
        ]
        assert historical_actions(buyer_service["id"]) == [
            ("delete", "give", edited_service["category"], edited_service["content"], renamed["username"], renamed["username"]),
            *history_entries("give", buyer_service, original["username"]),
        ]
        assert historical_actions(wish_post_id) == [
            ("delete", "need", "许愿池", wish["content"], renamed["username"], renamed["username"]),
            *history_entries("need", wish_post, renamed["username"]),
        ]
        assert historical_actions(detail_wish["postId"]) == [
            ("delete", "need", "许愿池", detail_wish["content"], queue_username, queue_username),
            ("publish", "need", "许愿池", detail_wish["content"], queue_username, queue_username),
        ]

    with closing(sqlite3.connect(Path(data_dir) / "wish-pool.sqlite3")) as db, db:
        old_date = "2025-01-01T00:00:00+00:00"
        db.execute(
            "INSERT INTO wishes (user_id, activity_number, content, created_at) VALUES (?, 22, ?, ?)",
            (original["id"], "旧版许愿池愿望", old_date),
        )
        db.execute(
            "INSERT INTO posts (user_id, role, category, content, created_at) VALUES (?, 'need', ?, ?, ?)",
            (original["id"], "找产品与服务", "旧版分类需求", old_date),
        )
        tagged_post_id = db.execute(
            "INSERT INTO posts (user_id, role, category, content, created_at) VALUES (?, 'need', ?, ?, ?)",
            (original["id"], "许愿池", "仅带标签的需求", old_date),
        ).lastrowid

    with launch(data_dir):
        assert reader.request("/api/activity")["number"] == 23
        assert buyer.request("/api/posts", "POST", post_values, status=201, extra_headers=post_submission) == {"post": post}
        assert administrator.request("/api/admin/support-messages")["messages"] == inbox
        assert [message["content"] for message in buyer.request("/api/inbox")["messages"]] == [
            reply["content"], conversation["content"], notification["content"],
        ]
        assert buyer.request("/api/inbox/count") == {"unreadCount": 0}
        assert buyer.request("/api/wishes/current") == {"wish": replacement}
        assert buyer.request(replacement_url)["queue"] == expected_queue(1, buyer_member, queue_member)
        assert reader.request(queue_member_avatar) == queue_upload
        tagged_url = f"/api/posts/{tagged_post_id}"
        assert reader.request(tagged_url)["queue"] == expected_queue(None)
        assert buyer.request(f"{tagged_url}/queue", "POST", {"joined": True})["queue"] == expected_queue(1, buyer_member)
        with closing(sqlite3.connect(Path(data_dir) / "wish-pool.sqlite3")) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("DELETE FROM posts WHERE id = ?", (tagged_post_id,))
            assert not db.execute("SELECT 1 FROM wish_queue WHERE post_id = ?", (tagged_post_id,)).fetchone()
        saved_post = reader.request(post_url)
        assert saved_post["comments"] == [comment]
        assert saved_post["post"]["completedAt"] == completed_at and saved_post["post"]["resultUrl"] == result_url
        saved_user = administrator.request(buyer_admin_url)["user"]
        assert saved_user["firstLoginAt"] == buyer_login["firstLoginAt"]
        assert saved_user["lastLoginAt"] == buyer_login["lastLoginAt"]
        assert saved_user["wechat"] == "wx_updated"
        administrator.request(admin_post_url, "PATCH", {"completed": False})
        reopened = reader.request(post_url)["post"]
        assert reopened["completedAt"] is None and reopened["resultUrl"] == ""
        needs = reader.request("/api/posts?role=need")["posts"]
        by_content = {item["content"]: item for item in needs}
        assert needs[0]["id"] == replacement["postId"]
        assert by_content["旧版许愿池愿望"]["category"] == "许愿池"
        assert by_content["旧版许愿池愿望"]["createdAt"] == old_date
        assert by_content["旧版分类需求"]["category"] == "产品和服务"
        assert wish_content not in by_content
        reader.request("/api/auth/login", "POST", {"username": "FIXTURENEED", "password": password}, status=401)
        identity = reader.request("/api/auth/login", "POST", {"username": "新账号mIXED", "password": password})["user"]
        assert identity == uploaded
        assert reader.request(identity["avatarUrl"]) == upload
        assert {item["content"] for item in reader.request("/api/messages")["messages"]} == {
            "我可以协助", wish_message["content"], detail_wish_message["content"],
        }
        history = administrator.request(history_url)["events"]
        previous_event_ids = {entry["id"] for entry in history_before_restart}
        assert [entry for entry in history if entry["id"] in previous_event_ids] == history_before_restart
        legacy_entries = {entry["content"]: entry for entry in history if entry["id"] not in previous_event_ids}
        assert legacy_entries["旧版许愿池愿望"]["category"] == "许愿池"
        assert legacy_entries["旧版分类需求"]["category"] == "产品和服务"
        assert all(entry["action"] == "publish" and entry["createdAt"] == old_date for entry in legacy_entries.values())
        reset = reader.request("/api/profile", "PATCH", {"nickname": "", "avatar": {"choice": 2}})["user"]
        assert reset["nickname"] == identity["username"] and reset["avatarUrl"] == "/avatars/2.png"
        reader.request(owner_avatar, status=404)
        assert reader.request(owner_url)["user"]["avatarUrl"] == "/avatars/2.png"

    with launch(data_dir):
        assert [entry["id"] for entry in administrator.request(history_url)["events"]] == [
            entry["id"] for entry in history
        ]
        assert reader.request("/api/posts?role=need")["posts"] == [
            {**entry, "avatarUrl": reset["avatarUrl"], "nickname": reset["nickname"]} if entry["userId"] == owner_id
            else entry for entry in needs
        ]

        legacy_browser = Client()
        credentials = {"username": reset["username"], "password": password}
        legacy_browser.request("/api/auth/login", "POST", credentials)
        legacy_browser.request("/api/profile", "PATCH", {"avatar": {"image": b64encode(upload).decode("ascii")}})

    with launch(data_dir, base_path="/wishforge"):
        member = legacy_browser.request("/wishforge/api/auth/login", "POST", credentials)["user"]
        assert member["id"] == reset["id"]
        assert member["avatarUrl"].startswith("/wishforge/api/profile/avatar?v=")
        assert legacy_browser.request("/wishforge/api/inbox/count") == {"unreadCount": 0}
        assert legacy_browser.request(member["avatarUrl"]) == upload
        assert Client().request(
            "/wishforge/api/support/messages", "POST", support, status=201, extra_headers=support_submission,
        ) == {"received": True}
        assert Client().request(
            "/wishforge/api/support/messages", "POST", support, status=201, extra_headers=submission_headers(),
        ) == {"received": True}
        with closing(sqlite3.connect(Path(data_dir) / "wish-pool.sqlite3")) as db:
            assert db.execute("SELECT count(*) FROM support_messages").fetchone() == (3,)
        Client().request("/wishforge/api/support/messages", "POST", {**support, "contact": ""}, status=201)
        with closing(sqlite3.connect(Path(data_dir) / "wish-pool.sqlite3")) as db:
            assert db.execute("SELECT contact FROM support_messages ORDER BY id DESC LIMIT 1").fetchone() == ("",)
        legacy_browser.request("/wishforge/api/auth/logout", "POST", {})
        assert legacy_browser.request("/wishforge/api/session")["user"] is None

    with TemporaryDirectory(prefix="before-wechat-", dir=data_dir) as legacy_data_dir:
        db_name = "wish-pool.sqlite3"
        with (
            closing(sqlite3.connect(Path(data_dir) / db_name)) as db,
            closing(sqlite3.connect(Path(legacy_data_dir) / db_name)) as legacy_db,
            legacy_db,
        ):
            db.backup(legacy_db)
            legacy_db.executescript("""
                CREATE TABLE legacy_member_profiles (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    nickname TEXT, avatar_choice INTEGER DEFAULT 1, avatar_image BLOB, avatar_version TEXT, phone TEXT,
                    CHECK ((avatar_choice IS NOT NULL AND avatar_choice BETWEEN 1 AND 9 AND avatar_image IS NULL)
                           OR (avatar_choice IS NULL AND avatar_image IS NOT NULL))
                );
                INSERT INTO legacy_member_profiles
                    SELECT user_id, nickname, avatar_choice, avatar_image, avatar_version, phone FROM member_profiles;
                DROP TABLE member_profiles;
                ALTER TABLE legacy_member_profiles RENAME TO member_profiles;
            """)
        with launch(legacy_data_dir):
            legacy_member = Client()
            migrated = legacy_member.request("/api/auth/login", "POST", credentials)["user"]
            assert migrated["id"] == original["id"] and migrated["username"] == renamed["username"]
            assert migrated["wechat"] == ""
            assert legacy_member.request(migrated["avatarUrl"]) == upload
            migrated_admin_view = administrator.request(buyer_admin_url)["user"]
            assert migrated_admin_view["wechat"] == "" and migrated_admin_view["phone"] == "+8613800000000"
            restored = legacy_member.request("/api/profile", "PATCH", {"wechat": "wx_legacy"})["user"]
            assert restored["wechat"] == "wx_legacy" and restored["username"] == migrated["username"]

print("API flow passed: registration and login, contact privacy, profiles, messaging, discussions, publishing and deletion history, moderation, wishes, queues, retry safety and migration.")
