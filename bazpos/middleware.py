import logging
import time
from datetime import timedelta
from threading import Lock
from urllib.parse import parse_qsl, urlencode

from django.contrib.auth import get_user_model
from django.utils import timezone

logger = logging.getLogger(__name__)

IGNORED_PATH_PREFIXES = (
    "/health/",
    "/api/chat/state/",
    "/static/",
    "/favicon.ico",
    "/admin/logs/",
    "/admin/jsi18n/",
)

REDACTED_QUERY_KEYS = frozenset({
    "token",
    "access",
    "refresh",
    "password",
    "passwd",
    "secret",
    "key",
    "api_key",
    "authorization",
    "rut",
    "search",
    "email",
    "telefono",
})

LOG_RETENTION_DAYS = 14
LOG_MAX_ROWS = 10_000
_PRUNE_EVERY_N_WRITES = 200
_USERNAME_CACHE_MAX = 200
_write_counter = 0
_write_lock = Lock()
_username_cache = {}


def _should_log(path):
    return not any(path.startswith(prefix) for prefix in IGNORED_PATH_PREFIXES)


def _sanitize_query_string(raw_query):
    if not raw_query:
        return ""
    try:
        pairs = parse_qsl(raw_query, keep_blank_values=True)
        sanitized = [
            (k, "[REDACTED]" if k.lower() in REDACTED_QUERY_KEYS else v)
            for k, v in pairs
        ]
        return urlencode(sanitized)[:500]
    except Exception:
        return ""


def _extract_ip(request):
    real_ip = (request.META.get("HTTP_X_REAL_IP", "") or "").strip()
    if real_ip:
        return real_ip[:45]
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()[:45]
    return (request.META.get("REMOTE_ADDR", "") or "")[:45]


def _extract_username(request):
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return (user.get_username() or "")[:150]

    auth_header = request.META.get("HTTP_AUTHORIZATION", "")
    if auth_header.startswith("Bearer "):
        raw_token = auth_header[7:].strip()
        if raw_token:
            try:
                from rest_framework_simplejwt.tokens import AccessToken

                token = AccessToken(raw_token)
                user_id = token.get("user_id")
                if user_id is not None:
                    cached = _username_cache.get(user_id)
                    if cached is not None:
                        return cached
                    User = get_user_model()
                    username = User.objects.filter(pk=user_id).values_list("username", flat=True).first()
                    if username:
                        val = username[:150]
                        if len(_username_cache) >= _USERNAME_CACHE_MAX:
                            _username_cache.clear()
                        _username_cache[user_id] = val
                        return val
            except Exception:
                pass
    return ""


def get_request_log(limit=500):
    from gerenteApp.models import RequestLog

    return list(RequestLog.objects.all()[:limit])


class RequestLogMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.monotonic()
        response = self.get_response(request)

        if not _should_log(request.path):
            return response

        try:
            username = _extract_username(request)
            # Skip unauthenticated 404 bot/scanner noise to keep the log table clean and bounded.
            if not username and response.status_code == 404:
                return response

            elapsed_ms = int((time.monotonic() - start) * 1000)
            size = (
                len(response.content)
                if hasattr(response, "content") and not getattr(response, "streaming", False)
                else 0
            )
            query_string = _sanitize_query_string(request.META.get("QUERY_STRING", "") or "")

            from gerenteApp.models import RequestLog

            RequestLog.objects.create(
                method=(request.method or "")[:10],
                path=(request.path or "")[:255],
                query_string=query_string,
                status_code=response.status_code,
                username=username,
                ip=_extract_ip(request),
                response_size=size,
                elapsed_ms=elapsed_ms,
            )

            global _write_counter
            should_prune = False
            with _write_lock:
                _write_counter += 1
                if _write_counter >= _PRUNE_EVERY_N_WRITES:
                    _write_counter = 0
                    should_prune = True
            if should_prune:
                cutoff = timezone.now() - timedelta(days=LOG_RETENTION_DAYS)
                RequestLog.objects.filter(timestamp__lt=cutoff).delete()
                overflow_id = (
                    RequestLog.objects.order_by("-id")
                    .values_list("id", flat=True)[LOG_MAX_ROWS:LOG_MAX_ROWS + 1]
                    .first()
                )
                if overflow_id is not None:
                    RequestLog.objects.filter(id__lte=overflow_id).delete()
        except Exception as exc:
            logger.warning("RequestLogMiddleware failed to persist log: %s", exc)

        return response
