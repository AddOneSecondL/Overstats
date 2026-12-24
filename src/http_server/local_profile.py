"""Loopback-only player profiles. No caller-supplied role or token is accepted."""
import asyncio
import base64
import secrets
import uuid
from contextlib import suppress

try:
    from overstats.config import config, dashen_login, local_accounts
except ModuleNotFoundError:
    from config import config, dashen_login, local_accounts

from ..client.apiclient import DashenAPIClient, DashenCredential, DashenCredentialPool, dashen_api_client
from ..modules.dashen_summary import DashenSummaryQuery, dashen_summary_module
from ..modules.errors import ModuleError
from ..modules.dashen_profile import DashenProfileModule, DashenProfileQuery


def local_origin(handler):
    host, port = handler.server.server_address[:2]
    authority = handler.headers.get("Host", "").lower()
    return (host == "127.0.0.1" and handler.client_address[0] == "127.0.0.1"
            and authority in (f"127.0.0.1:{port}", f"localhost:{port}")
            and handler.headers.get("Origin") == "http://" + authority
            and handler.headers.get("X-Overstats-View") == "profile"
            and handler.headers.get_content_type() == "application/json"
            and not any(k in handler.headers for k in ("Forwarded", "X-Forwarded-For", "X-Real-IP")))


def _configured():
    return [a for a in local_accounts.merged_accounts(config.DASHEN_ACCOUNTS)
            if not local_accounts.is_example(a)]


def _accounts():
    # Keep browser additions out of the shared API pool even after a restart.
    return local_accounts.merged_accounts(_configured(), directory=local_accounts.ACCOUNT_DIR / "web")


def _source(role):
    if any(str(a.get("role_id")) == role and not local_accounts.is_example(a)
           for a in config.DASHEN_ACCOUNTS):
        return "manual"
    if (local_accounts.ACCOUNT_DIR / f"{role}.json").is_file():
        return "terminal"
    return "web"


class OwnProfileClient:
    """Only expose the operations used by the profile renderer, bound to one role."""

    def __init__(self, item):
        self.account = DashenCredential(
            name="local-" + str(item["role_id"]), role_id=int(item["role_id"]),
            token=item["token"], dts=int(config.DASHEN_DTS), server=int(config.DASHEN_SERVER),
        )
        self.client = DashenAPIClient(
            netease_client=dashen_api_client.netease_client, proxy_client=dashen_api_client.proxy_client,
            credential_pool=DashenCredentialPool([self.account]),
            match_detail_recorder=dashen_api_client.match_detail_recorder,
        )

    async def _get(self, path, **params):
        return await self.client._query_account_api(
            path, self.account, {k: v for k, v in params.items() if v is not None},
        )

    async def query_card(self, _):
        return await self._get("queryCard")

    async def query_count_info(self, _, game_mode, season=None):
        return await self._get("queryCountInfo", gameMode=game_mode, season=season)

    async def query_match_list(self, _, game_mode, page=1, season=None):
        return await self._get("queryMatchList", gameMode=game_mode, page=page, season=season)

    async def query_match_info(self, _, match_id):
        return await self._get("queryMatchInfo", matchId=match_id)

    async def fight_query_match_info(self, _, match_id):
        return await self._get("fight/queryMatchInfo", matchId=match_id)

    async def fight_query_count(self, _, season=None):
        return await self._get("fight/queryCount", season=season)

    async def fight_leisure_role_card(self, _, season=None):
        return await self._get("fight/getLeisureFightRoleCard", season=season)

    async def fight_query_match_list(self, _, game_mode="SportFight", page=1, season=None):
        return await self._get("fight/queryMatchList", gameMode=game_mode, page=page, season=season)

    async def get_billboard_user(self, _):
        return await self._get("billboard/getUserHeroBillboard")

    async def get_icon(self, url):
        return await self.client.get_icon(url)


class LocalProfiles:
    """All state is owned by the server's async loop."""

    def __init__(self, queue):
        self.queue = queue
        self.names = {}
        self.name_lock = asyncio.Lock()
        self.task = None
        self.session_id = None
        self.choice = None
        self.state = {}

    @staticmethod
    def key(role):
        # Public selection ID, never a credential. Revalidate against disk on every use.
        return uuid.uuid5(uuid.NAMESPACE_URL, f"overstats:local-profile:{int(role)}").hex

    def accounts(self):
        options = []
        for item in _accounts():
            role = str(int(item["role_id"]))
            name = self.names.get(role) or item.get("name")
            if not name or name == f"qr-{role}":
                name = "本地账号"
            options.append({"id": self.key(role), "name": f"{name}({role})", "source": _source(role)})
        return options

    async def delete_account(self, body):
        if body.get("confirmed") is not True:
            raise ValueError
        async with self.name_lock:
            role = next((str(int(a["role_id"])) for a in _accounts()
                         if self.key(a["role_id"]) == body.get("account")), None)
            if not role or not role.isascii() or not role.isdigit():
                raise ValueError
            source = _source(role)
            if source == "manual" or source != body.get("source"):
                raise ValueError
            root = local_accounts.ACCOUNT_DIR
            directory = root / "web" if source == "web" else root
            try:
                (directory / f"{role}.json").unlink()
            except OSError:
                return {"ok": False, "message": "删除失败，请检查凭据文件是否存在及目录权限"}
            self.names.pop(role, None)
            with suppress(OSError):
                (root / "nicknames" / f"{role}.txt").unlink()
            return {"accounts": self.accounts()}

    async def load_names(self):
        async with self.name_lock:
            for item in _accounts():
                role = str(int(item["role_id"]))
                if role in self.names:
                    continue
                path = local_accounts.ACCOUNT_DIR / "nicknames" / f"{role}.txt"
                with suppress(OSError, UnicodeError):
                    cached = path.read_text(encoding="utf-8").strip()
                    if cached:
                        self.names[role] = cached
                        continue
                try:
                    card = await asyncio.wait_for(OwnProfileClient(item).query_card(None), 6)
                    data = card.get("data") or {}
                    if card.get("code") not in (None, 0, "0") or str(data.get("bnetId") or role) != role:
                        continue
                    name = (data.get("name") or "").partition("#")[0].strip()
                except Exception:
                    # A stale credential must not block selecting other accounts.
                    continue
                if name:
                    self.names[role] = name
                    with suppress(OSError):
                        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                        path.write_text(name, encoding="utf-8")

    async def close(self):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        self.task = self.session_id = self.choice = None
        self.state = {}

    def display(self, image, message):
        if image:
            self.state = {"stage": "scan", "qr": base64.b64encode(image).decode("ascii")}
        self.state["message"] = message.split("（Ctrl+C")[0]

    async def login(self):
        server = int(config.DASHEN_SERVER)
        async with dashen_login._DashenHttpSession() as session:
            await dashen_login.scan_qr(session, self.display)
            self.state = {"stage": "loading", "message": "正在读取绑定角色…"}
            await session.establish_dashen_session()
            data = await session.post("role-web/list/getRoleBindingListByAppKey", {"appKey": "bn"})
            roles = dashen_login._extract_roles(data, server)
            role = roles[0]
            if len(roles) > 1:
                self.choice = asyncio.get_running_loop().create_future()
                self.state = {"stage": "choose", "roles": [r[-4:] for r in roles]}
                role = roles[await self.choice]
            self.state = {"stage": "loading", "message": "正在验证凭据…"}
            token = await dashen_login.report_token(session, role, server)
            if any(str(item["role_id"]) == role for item in _accounts()):
                self.state = {"stage": "done", "id": self.key(role), "message": "该账号已存在"}
                return
            local_accounts.save_account(_configured(), int(role), f"qr-{role}", token,
                                        directory=local_accounts.ACCOUNT_DIR / "web")
            self.state = {"stage": "done", "id": self.key(role)}

    async def run_login(self):
        try:
            await asyncio.wait_for(self.login(), timeout=300)
        except asyncio.TimeoutError:
            self.state = {"stage": "error", "message": "扫码超时，请重试"}
        except Exception:
            self.state = {"stage": "error", "message": "登录失败，请检查网络和战网角色绑定后重试"}

    async def profile(self, body):
        allowed = {
            "hero_cloud": {"season", "mode", "include_previous_season"},
            "rank": {"start_season", "end_season"},
            "today": {"scope", "date", "end_date"},
            "match": {"match_id", "review", "page", "limit", "include_fight", "include_previous_season", "filters"},
            "profile": {"season", "mode", "include_previous_season"},
        }[body["action"]]
        if set(body) - {"action", "account"} - allowed:
            raise ValueError
        item = next((a for a in _accounts() if self.key(a["role_id"]) == body.get("account")), None)
        season = body.get("season")
        mode = body.get("mode", "quick")
        if not item:
            return {"ok": False, "message": "账号列表已更新，请刷新页面后重新选择账号"}
        if body["action"] == "hero_cloud":
            from .hero_cloud import preview_hero_cloud
            return await self.queue.run("local_hero_cloud", lambda: preview_hero_cloud(body, OwnProfileClient(item)))
        if body["action"] == "rank":
            from .rank_preview import preview_rank_history
            return await self.queue.run("local_rank", lambda: preview_rank_history(body, OwnProfileClient(item)))
        if body["action"] == "match":
            from .match_preview import preview_match
            role = str(item["role_id"])
            return await self.queue.run("local_match", lambda: preview_match(
                body, client=OwnProfileClient(item), role=role, name=self.names.get(role, "")))
        if body["action"] == "today":
            role = str(item["role_id"])
            query = DashenSummaryQuery(customer_token="local-self-" + role, bnet_id=role,
                                       full_id=self.names.get(role) or role)
            try:
                return await self.queue.run("local_today", lambda: dashen_summary_module.preview_summary(
                    query, body, OwnProfileClient(item)))
            except ModuleError as exc:
                if exc.error in ("summary_empty", "invalid_summary_date", "summary_season_history_unavailable"):
                    return {"ok": False, "message": exc.message}
                raise
        if mode not in ("competitive", "quick") or (
                season is not None and (type(season) is not int or season < 1)):
            return {"ok": False, "message": "请检查赛季和资料模式"}
        regions = []
        module = DashenProfileModule(api_client=OwnProfileClient(item))
        # A non-secret marker skips player search. All upstream calls are bound
        # to the credential above and never resolve a teammate's credentials.
        query = DashenProfileQuery(customer_token="local-self", season=season,
                                   include_previous_season=body.get("include_previous_season", True) is True)
        result = await self.queue.run("local_profile", lambda: module.query_profile(
            query, render=True, render_mode=mode, regions=regions))
        return {"image": base64.b64encode(result.image.content).decode("ascii"), "regions": regions}

    async def dispatch(self, body):
        action = body.get("action")
        if action in ("settings_read", "settings_save"):
            from .runtime_settings import settings
            return await asyncio.to_thread(settings, body)
        if action in ("history_size", "history_clear"):
            from ..modules.preview_history import storage_info
            clear = action == "history_clear"
            if clear and body.get("confirmed") is not True:
                raise ValueError
            try:
                return await asyncio.to_thread(storage_info, clear)
            except OSError:
                return {"ok": False, "message": "无法访问历史对局缓存"}
        if action == "list":
            await self.load_names()
            return {"accounts": self.accounts()}
        if action in ("profile", "today", "match", "rank", "hero_cloud"):
            return await self.profile(body)
        if action == "delete":
            return await self.delete_account(body)
        if action == "start":
            if self.task and not self.task.done():
                return {"stage": "error", "message": "已有扫码登录进行中"}
            self.session_id = secrets.token_urlsafe(24)
            self.state = {"stage": "loading", "message": "正在加载二维码…"}
            self.task = asyncio.create_task(self.run_login())
            return {"session": self.session_id, **self.state}
        if not self.session_id or body.get("session") != self.session_id:
            raise ValueError
        if action == "cancel":
            await self.close()
            return {}
        if action == "choose":
            index = body.get("index")
            if (self.state["stage"] != "choose" or self.choice.done() or type(index) is not int
                    or not 0 <= index < len(self.state["roles"])):
                raise ValueError
            self.choice.set_result(index)
            return {"stage": "loading", "message": "正在验证凭据…"}
        if action == "poll":
            return dict(self.state)
        raise ValueError
