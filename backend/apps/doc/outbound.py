"""服务端出站请求（WebHook / URL 图片抓取）的安全校验与限额读取。

默认拒绝内网、环回、链路本地、保留地址等目标，避免 SSRF 访问云元数据
或内网服务。内网集成场景可通过环境变量 ISDOC_ALLOW_PRIVATE_OUTBOUND=true 放行。
"""
import ipaddress
import logging
import socket
from urllib.parse import urlparse

from django.conf import settings

logger = logging.getLogger(__name__)


class OutboundURLValidationError(ValueError):
    """出站 URL 校验失败。"""


def allow_private_outbound() -> bool:
    return bool(getattr(settings, "ALLOW_PRIVATE_OUTBOUND", False))


def _is_forbidden_ip(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_outbound_url(url: str, allow_private: bool | None = None,
                          resolve: bool = True) -> str:
    """校验出站 URL 的协议、主机并解析所有地址。

    Raises:
        OutboundURLValidationError: URL 非法或解析到禁止访问的地址。
    """
    if not url or not isinstance(url, str):
        raise OutboundURLValidationError("URL 不能为空")
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise OutboundURLValidationError("仅支持 http/https 协议")
    if not parsed.hostname:
        raise OutboundURLValidationError("URL 缺少主机名")
    if parsed.port is not None and not (0 < parsed.port < 65536):
        raise OutboundURLValidationError("URL 端口非法")

    if allow_private is None:
        allow_private = allow_private_outbound()
    if allow_private:
        return url

    try:
        infos = socket.getaddrinfo(
            parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise OutboundURLValidationError(f"无法解析主机名: {parsed.hostname}") from exc

    addresses = set()
    for info in infos:
        try:
            addresses.add(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    if not addresses:
        raise OutboundURLValidationError("主机名未解析到有效地址")
    for ip in addresses:
        if _is_forbidden_ip(ip):
            raise OutboundURLValidationError(f"目标地址不允许访问: {ip}")
    return url


def read_response_limited(resp, max_bytes: int = 20 * 1024 * 1024) -> bytes:
    """流式读取响应体，超过上限立即中止。"""
    chunks = []
    total = 0
    for chunk in resp.iter_content(chunk_size=64 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise OutboundURLValidationError(f"响应体超过 {max_bytes} 字节限制")
        chunks.append(chunk)
    return b"".join(chunks)
