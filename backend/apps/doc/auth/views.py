"""统一 OAuth 认证视图。

路由：
    /auth/login/<provider>/       — 跳转到 OAuth 提供方登录页
    /auth/callback/<provider>/    — OAuth 回调处理
    /auth/sso/<provider>/         — 钉钉/企微自建应用免登录
    /auth/bind/<provider>/        — 绑定已有账号
"""

import logging
import re
import secrets

from django.contrib import auth
from django.contrib.auth.models import User
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from backend.apps.doc.models import UserProfile

from .config import get_auth_backend, get_enabled_backends

logger = logging.getLogger(__name__)

STATE_PREFIX = "oauth_state_"


class OAuthLoginError(Exception):
    """可安全展示给登录用户的认证错误。"""


def _provider_enabled(provider: str) -> bool:
    """只有配置中显式启用的认证后端才允许登录/绑定。"""
    try:
        return provider in get_enabled_backends()
    except Exception:
        logger.exception("读取认证后端配置失败 provider=%s", provider)
        return False


def _find_binding(provider: str, provider_uid: str):
    """按 provider + provider_uid 精确查找第三方绑定。"""
    from backend.apps.doc.models_v2 import IspOAuthBinding

    if not provider_uid:
        return None
    return (
        IspOAuthBinding.objects.select_related("user")
        .filter(provider=provider, provider_user_id=provider_uid)
        .first()
    )


def _resolve_login_user(user_info) -> User:
    """把第三方身份解析为本地用户。

    安全约束：
    - 只允许使用 provider + provider_uid 的既有绑定；
    - 绝不按 email / username 自动关联已有本地账号（否则同名 LDAP 用户或
      可控 email 的 IdP 用户可登录成任意本地用户，包括超级管理员）；
    - 未绑定时创建新用户并建立绑定，已有账号绑定必须由已登录用户显式完成。
    """
    binding = _find_binding(user_info.provider, user_info.provider_uid)
    if binding is not None:
        user = binding.user
        if not user.is_active:
            raise OAuthLoginError("账号已被禁用")
        return user
    return _get_or_create_user(user_info)


def _save_state(request, provider: str) -> str:
    """生成并保存 OAuth state 参数。"""
    state = secrets.token_urlsafe(32)
    request.session[f"{STATE_PREFIX}{provider}"] = state
    return state


def _verify_state(request, provider: str, state: str) -> bool:
    """验证 OAuth state 参数。"""
    key = f"{STATE_PREFIX}{provider}"
    saved = request.session.pop(key, "")
    return secrets.compare_digest(saved, state)


def _get_or_create_user(user_info) -> User:
    """为未绑定的第三方身份创建新的本地 User（不关联任何已有账号）。"""
    # 用户名冲突处理：清理非法字符并加数字后缀
    base_username = (user_info.username or user_info.provider_uid or "user").strip()
    base_username = re.sub(r"[^\w.@+-]", "_", base_username)[:140] or "user"
    username = base_username
    suffix = 0
    while User.objects.filter(username__iexact=username).exists():
        suffix += 1
        username = f"{base_username}_{suffix}"

    # 邮箱处理
    email = ""
    if user_info.email:
        if User.objects.filter(email=user_info.email).exists():
            email = ""  # 邮箱已被占用，不设置
        else:
            email = user_info.email

    user = User.objects.create_user(
        username=username,
        email=email,
        # 随机密码（OAuth 用户不使用密码登录）
        password=secrets.token_urlsafe(32),
    )
    UserProfile.objects.get_or_create(
        user=user,
        defaults={"gender": "U"},
    )

    _save_oauth_bind(user, user_info)
    return user


def _save_oauth_bind(user: User, user_info):
    """保存 OAuth 绑定信息到 UserProfile 和 IspOAuthBinding。

    同一 provider_user_id 不允许绑定到多个本地用户；否则抛 OAuthLoginError。
    """
    provider = user_info.provider
    provider_uid = user_info.provider_uid
    if not provider_uid:
        raise OAuthLoginError("第三方账号标识为空")

    # 更新 UserProfile 上的提供商特定字段
    profile, _ = UserProfile.objects.get_or_create(user=user, defaults={"gender": "U"})
    update_fields = []
    if provider == 'wecom':
        # 从 extra 或 provider_uid 中提取原始 user_id（用于通知渠道 API 调用）
        raw_user_id = ''
        if user_info.extra and isinstance(user_info.extra, dict):
            raw_user_id = user_info.extra.get('userid', '')
        if not raw_user_id and ':' in provider_uid:
            # provider_uid 格式: wecom:corp_id:user_id
            raw_user_id = provider_uid.rsplit(':', 1)[-1]
        profile.wecom_userid = raw_user_id
        update_fields.append('wecom_userid')
    elif provider == 'dingtalk':
        profile.dingtalk_userid = provider_uid
        update_fields.append('dingtalk_userid')

    from backend.apps.doc.models_v2 import IspOAuthBinding

    existing = (
        IspOAuthBinding.objects.filter(provider=provider, provider_user_id=provider_uid)
        .exclude(user=user)
        .first()
    )
    if existing is not None:
        raise OAuthLoginError("该第三方账号已绑定其他用户，请先解除原绑定")

    binding, created = IspOAuthBinding.objects.update_or_create(
        user=user,
        provider=provider,
        defaults={
            'provider_user_id': provider_uid,
            'provider_user_name': user_info.nickname or '',
            'extra_data': {},
        },
    )
    logger.info('[OAuth绑定] %s绑定 user=%s provider=%s',
                "创建" if created else "更新", user.username, provider)

    if update_fields:
        profile.save(update_fields=update_fields)


def oauth_login(request, provider: str):
    """跳转到 OAuth 提供方登录页面。"""
    if not _provider_enabled(provider):
        return JsonResponse({"error": "该登录方式未启用"}, status=400)
    state = _save_state(request, provider)
    redirect_uri = request.build_absolute_uri(
        reverse("oauth_callback", kwargs={"provider": provider})
    )
    backend = get_auth_backend(provider)
    url = backend.get_authorize_url(state, redirect_uri)
    if not url:
        return JsonResponse({"error": f"{provider} 不支持浏览器 OAuth 登录"}, status=400)
    return redirect(url)


def oauth_callback(request, provider: str):
    """OAuth 回调处理。

    流程:
        1. 验证 state 防 CSRF
        2. 用 code 换取 access_token + 用户信息
        3. 查找或创建本地用户
        4. Django login() 建立会话
        5. 重定向到首页
    """
    if not _provider_enabled(provider):
        return JsonResponse({"error": "该登录方式未启用"}, status=400)

    state = request.GET.get("state", "")
    if not _verify_state(request, provider, state):
        return JsonResponse({"error": "state 验证失败"}, status=400)

    try:
        redirect_uri = request.build_absolute_uri(
            reverse("oauth_callback", kwargs={"provider": provider})
        )
        backend = get_auth_backend(provider)
        result = backend.authenticate(request.GET, redirect_uri)
    except Exception:
        logger.exception(f"{provider} OAuth 回调处理失败")
        return JsonResponse({"error": "第三方登录失败，请稍后重试或联系管理员"}, status=400)

    user_info = result.user_info

    try:
        user = _resolve_login_user(user_info)
    except OAuthLoginError as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except Exception:
        logger.exception(f"{provider} 绑定用户失败")
        return JsonResponse({"error": "登录失败，请联系管理员"}, status=400)

    auth.login(request, user)
    return redirect("/")


def oauth_sso(request, provider: str):
    """自建应用免登录（钉钉/企业微信）。"""
    if not _provider_enabled(provider):
        return JsonResponse({"error": "该登录方式未启用"}, status=400)
    if provider not in ("dingtalk", "wecom"):
        return JsonResponse({"error": f"{provider} 不支持免登录"}, status=400)
    try:
        backend = get_auth_backend(provider)
        result = backend.authenticate_sso(request.GET)
    except Exception:
        logger.exception(f"{provider} 免登录失败")
        return JsonResponse({"error": "免登录失败，请稍后重试或联系管理员"}, status=400)

    user_info = result.user_info

    try:
        user = _resolve_login_user(user_info)
    except OAuthLoginError as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except Exception:
        logger.exception(f"{provider} 绑定用户失败")
        return JsonResponse({"error": "登录失败，请联系管理员"}, status=400)

    auth.login(request, user)
    return redirect("/")


def oauth_bind(request, provider: str):
    """绑定 OAuth 账号到当前登录用户。"""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "请先登录"}, status=401)
    if not _provider_enabled(provider):
        return JsonResponse({"error": "该登录方式未启用"}, status=400)

    state = _save_state(request, provider)
    bind_redirect_uri = request.build_absolute_uri(
        reverse("oauth_bind_callback", kwargs={"provider": provider})
    )
    backend = get_auth_backend(provider)
    url = backend.get_bind_url(state, bind_redirect_uri)
    return redirect(url)


def oauth_bind_callback(request, provider: str):
    """OAuth 绑定回调处理。"""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "请先登录"}, status=401)
    if not _provider_enabled(provider):
        return JsonResponse({"error": "该登录方式未启用"}, status=400)

    state = request.GET.get("state", "")
    if not _verify_state(request, provider, state):
        return JsonResponse({"error": "state 验证失败"}, status=400)

    try:
        backend = get_auth_backend(provider)
        result = backend.authenticate(request.GET, "")
    except Exception:
        logger.exception(f"{provider} 绑定失败")
        return JsonResponse({"error": "绑定失败，请稍后重试"}, status=400)

    try:
        _save_oauth_bind(request.user, result.user_info)
    except OAuthLoginError as exc:
        return JsonResponse({"error": str(exc)}, status=409)

    # 企业微信绑定后补推未读通知
    if provider == 'wecom':
        _backfill_wecom_notifications(request.user)

    # 绑定成功后重定向到个人中心通知设置页
    return redirect('/my/?tab=notify')


def _backfill_wecom_notifications(user):
    """企业微信绑定后，补推用户未读通知（含欢迎通知）到企微通道。"""
    try:
        from backend.apps.doc.models import Notification
        from backend.apps.doc.notification_channels import (
            get_channel_manager,
            WeComChannel,
        )

        # 检查用户是否已绑定企微且有未读通知
        from backend.apps.doc.models import UserProfile
        profile = UserProfile.objects.only('wecom_userid').get(user=user)
        if not profile.wecom_userid:
            return

        unread = Notification.objects.filter(recipient=user, is_read=False)
        if not unread.exists():
            return

        manager = get_channel_manager()
        wecom = manager.get_channel('wecom')
        if wecom is None:
            wecom = WeComChannel()
            manager.register(wecom)

        sent = 0
        for notification in unread:
            try:
                if wecom.send(notification, user):
                    sent += 1
            except Exception:
                logger.exception(f'[绑定补推] 通知发送失败 id={notification.pk}')
        logger.info(f'[绑定补推] 用户 {user.username} 绑定企微后补推 {sent}/{unread.count()} 条通知')
    except Exception:
        logger.exception(f'[绑定补推] 补推异常 user={user.pk}')


def oauth_login_form(request, provider: str):
    """用户名密码表单登录（LDAP 等非 OAuth 后端）。

    POST /auth/<provider>/login/form/
    """
    if request.method != "POST":
        return JsonResponse({"error": "仅支持 POST"}, status=405)
    if not _provider_enabled(provider):
        return JsonResponse({"error": "该登录方式未启用"}, status=400)

    import json
    try:
        body = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        body = {}

    username = body.get("username", request.POST.get("username", ""))
    password = body.get("password", request.POST.get("password", ""))

    if not username or not password:
        return JsonResponse({"error": "请输入用户名和密码"}, status=400)

    try:
        backend = get_auth_backend(provider)
        result = backend.authenticate({"username": username, "password": password})
    except Exception:
        logger.exception(f"{provider} 表单登录失败")
        return JsonResponse({"error": "用户名或密码错误"}, status=400)

    user_info = result.user_info

    try:
        user = _resolve_login_user(user_info)
    except OAuthLoginError as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except Exception:
        logger.exception(f"{provider} 绑定用户失败")
        return JsonResponse({"error": "登录失败，请联系管理员"}, status=400)

    auth.login(request, user)
    return JsonResponse({"status": "ok", "redirect": "/"})


def auth_providers(request):
    """返回已启用的认证提供方列表。

    每个 provider 返回：
    - name: 后端标识
    - url: 登录入口 URL
    - type: "redirect"（OAuth 跳转）或 "form"（用户名密码表单登录，如 LDAP）
    """
    FORM_BACKENDS = {"ldap"}  # 需要前端弹出表单的后端
    providers = get_enabled_backends()
    result = []
    for p in providers:
        if p in FORM_BACKENDS:
            result.append({
                "name": p,
                "url": reverse("oauth_login_form", kwargs={"provider": p}),
                "type": "form",
            })
        else:
            result.append({
                "name": p,
                "url": reverse("oauth_login", kwargs={"provider": p}),
                "type": "redirect",
            })
    return JsonResponse({"providers": result})
