from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import UUID
from zoneinfo import ZoneInfo

from redis import ConnectionPool, Redis

from app.core.config import settings
from app.core.errors import AppException

KST = ZoneInfo("Asia/Seoul")
GCP_BILLING_TZ = ZoneInfo("America/Los_Angeles")

_INCR_WITH_EXPIRE_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end
local ttl = redis.call("TTL", KEYS[1])
return {current, ttl}
"""

_CONSUME_MONTHLY_QUOTA_LUA = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])

local cur = tonumber(redis.call("GET", key) or "0")
if cur >= limit then
    return {0, cur}
end

local next_val = redis.call("INCR", key)
if next_val == 1 then
    redis.call("EXPIRE", key, ttl)
end
return {1, next_val}
"""

_CONSUME_ANALYSIS_LIMIT_LUA = """
local minute_key = KEYS[1]
local daily_key = KEYS[2]
local minute_limit = tonumber(ARGV[1])
local daily_limit = tonumber(ARGV[2])
local minute_ttl = tonumber(ARGV[3])
local daily_ttl = tonumber(ARGV[4])

local minute_cur = tonumber(redis.call("GET", minute_key) or "0")
if minute_cur >= minute_limit then
    local ttl = redis.call("TTL", minute_key)
    if ttl < 1 then ttl = minute_ttl end
    return {0, 1, ttl}
end

local daily_cur = tonumber(redis.call("GET", daily_key) or "0")
if daily_cur >= daily_limit then
    local ttl = redis.call("TTL", daily_key)
    if ttl < 1 then ttl = daily_ttl end
    return {0, 2, ttl}
end

local new_minute = redis.call("INCR", minute_key)
if new_minute == 1 then
    redis.call("EXPIRE", minute_key, minute_ttl)
end

local new_daily = redis.call("INCR", daily_key)
if new_daily == 1 then
    redis.call("EXPIRE", daily_key, daily_ttl)
end

return {1, 0, 0}
"""

_DECR_FLOOR_ZERO_LUA = """
local cur = tonumber(redis.call("GET", KEYS[1]) or "0")
if cur > 0 then
    return redis.call("DECR", KEYS[1])
end
return 0
"""


_redis_pools: dict[str, ConnectionPool] = {}
_redis_pools_lock = Lock()


def get_redis_client() -> Redis:
    url = settings.redis_url
    pool = _redis_pools.get(url)
    if pool is None:
        with _redis_pools_lock:
            pool = _redis_pools.get(url)
            if pool is None:
                pool = ConnectionPool.from_url(
                    url,
                    decode_responses=True,
                    socket_connect_timeout=1,
                    socket_timeout=1,
                    max_connections=20,
                )
                _redis_pools[url] = pool
    return Redis(connection_pool=pool)


def check_login_rate_limit(client_ip: str, username: str) -> None:
    """로그인 브루트포스 방어(IP/아이디 기준 분당 10회). Redis 장애 시 Fail-Open."""
    limit = settings.login_rate_limit_per_minute
    window_seconds = 60
    keys = [
        f"rate:login:ip:{client_ip}",
        f"rate:login:user:{username.strip().lower()}",
    ]

    client: Redis | None = None
    try:
        client = get_redis_client()
        for key in keys:
            current, ttl = client.eval(_INCR_WITH_EXPIRE_LUA, 1, key, window_seconds)
            if int(current) > limit:
                retry_after = max(1, int(ttl))
                raise AppException(
                    status_code=429,
                    code="RATE_LIMIT_EXCEEDED",
                    message=f"로그인 시도 횟수 한도(분당 {limit}회)를 초과했습니다. 잠시 후 다시 시도해 주세요.",
                    details={"retry_after_seconds": retry_after},
                    headers={"Retry-After": str(retry_after)},
                )
    except AppException:
        raise
    except Exception:
        # Redis 장애 시 로그인·인증 기능을 격리 유지하기 위해 Fail-Open으로 통과
        return
    finally:
        if client is not None:
            client.close()


def _seconds_until_kst_midnight(now_kst: datetime) -> int:
    next_midnight = (now_kst + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((next_midnight - now_kst).total_seconds()))


def consume_analysis_rate_limit(user_id: UUID, now: datetime | None = None) -> None:
    """분석 요청 Rate Limit(분당 5회 / 일 50회, KST 자정 리셋). Redis 장애 시 Fail-Closed(503)."""
    now_kst = (now.astimezone(KST) if now is not None else datetime.now(KST))
    today_kst = now_kst.strftime("%Y-%m-%d")
    minute_key = f"rate:analysis:minute:{user_id}"
    daily_key = f"rate:analysis:daily:{user_id}:{today_kst}"
    daily_ttl = _seconds_until_kst_midnight(now_kst)

    client: Redis | None = None
    try:
        client = get_redis_client()
        allowed, reason, retry_after = client.eval(
            _CONSUME_ANALYSIS_LIMIT_LUA,
            2,
            minute_key,
            daily_key,
            settings.minute_analysis_limit,
            settings.daily_analysis_limit,
            60,
            daily_ttl,
        )
    except Exception:
        raise AppException(
            status_code=503,
            code="ANALYSIS_SERVICE_UNAVAILABLE",
            message="분석 요청 제한 확인 서버에 일시적 장애가 발생했습니다. 잠시 후 다시 시도해 주세요.",
        )
    finally:
        if client is not None:
            client.close()

    if int(allowed) == 0:
        retry_seconds = max(1, int(retry_after))
        if int(reason) == 1:
            msg = f"분당 분석 요청 한도({settings.minute_analysis_limit}회)를 초과했습니다. 잠시 후 다시 시도해 주세요."
        else:
            msg = f"일일 분석 요청 한도({settings.daily_analysis_limit}회)를 초과했습니다. 내일(KST 자정) 이후 다시 시도해 주세요."
        raise AppException(
            status_code=429,
            code="RATE_LIMIT_EXCEEDED",
            message=msg,
            details={"retry_after_seconds": retry_seconds},
            headers={"Retry-After": str(retry_seconds)},
        )


def refund_analysis_rate_limit(user_id: UUID, now: datetime | None = None) -> None:
    """동시 Idempotency-Key 충돌 또는 DB 저장 실패 시 차감된 Rate Limit(분당+일일) 보상."""
    now_kst = (now.astimezone(KST) if now is not None else datetime.now(KST))
    today_kst = now_kst.strftime("%Y-%m-%d")
    minute_key = f"rate:analysis:minute:{user_id}"
    daily_key = f"rate:analysis:daily:{user_id}:{today_kst}"

    client: Redis | None = None
    try:
        client = get_redis_client()
        client.eval(_DECR_FLOOR_ZERO_LUA, 1, minute_key)
        client.eval(_DECR_FLOOR_ZERO_LUA, 1, daily_key)
    except Exception:
        return
    finally:
        if client is not None:
            client.close()


def refund_daily_analysis_quota(user_id: UUID, now: datetime | None = None) -> None:
    """워커·배치에서 최종 FAILED 마감 시 일일 할당량 1회 환급 (분당 제한은 DoS 방어용으로 유지)."""
    now_kst = (now.astimezone(KST) if now is not None else datetime.now(KST))
    today_kst = now_kst.strftime("%Y-%m-%d")
    daily_key = f"rate:analysis:daily:{user_id}:{today_kst}"

    client: Redis | None = None
    try:
        client = get_redis_client()
        client.eval(_DECR_FLOOR_ZERO_LUA, 1, daily_key)
    except Exception:
        return
    finally:
        if client is not None:
            client.close()


def get_daily_analysis_quota(user_id: UUID, now: datetime | None = None) -> dict[str, int] | None:
    """KST 자정 기준 오늘 일일 분석 사용량 조회. Redis 장애 시 None 폴백."""
    now_kst = (now.astimezone(KST) if now is not None else datetime.now(KST))
    today_kst = now_kst.strftime("%Y-%m-%d")
    key = f"rate:analysis:daily:{user_id}:{today_kst}"
    client: Redis | None = None
    try:
        client = get_redis_client()
        raw_used = client.get(key)
        used = int(raw_used) if raw_used is not None else 0
        limit = settings.daily_analysis_limit
        return {
            "daily_limit": limit,
            "daily_used": used,
            "daily_remaining": max(0, limit - used),
        }
    except Exception:
        return None
    finally:
        if client is not None:
            client.close()


def _seconds_until_next_month(now_tz: datetime) -> int:
    if now_tz.month == 12:
        next_month = now_tz.replace(year=now_tz.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        next_month = now_tz.replace(month=now_tz.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    # 월말 경계 여유분(1일) 추가
    return max(3600, int((next_month - now_tz).total_seconds()) + 86400)


def _consume_monthly_quota(
    key_prefix: str,
    tz: ZoneInfo | timezone,
    effective_limit: int,
    now: datetime | None = None,
) -> tuple[bool, int, int]:
    if effective_limit <= 0:
        return (False, 0, 0)

    now_tz = now.astimezone(tz) if now is not None else datetime.now(tz)
    month_key = f"{key_prefix}:{now_tz.strftime('%Y-%m')}"
    ttl = _seconds_until_next_month(now_tz)

    client: Redis | None = None
    try:
        client = get_redis_client()
        allowed, count = client.eval(_CONSUME_MONTHLY_QUOTA_LUA, 1, month_key, effective_limit, ttl)
        return (int(allowed) == 1, int(count), effective_limit)
    except Exception:
        # Redis 장애 시 과금 폭주를 막기 위해 Fail-Closed
        return (False, -1, effective_limit)
    finally:
        if client is not None:
            client.close()


def _get_monthly_quota(
    key_prefix: str,
    tz: ZoneInfo | timezone,
    *,
    enabled: bool,
    effective_limit: int,
    now: datetime | None = None,
) -> dict[str, int | str | bool] | None:
    now_tz = now.astimezone(tz) if now is not None else datetime.now(tz)
    month_str = now_tz.strftime("%Y-%m")
    month_key = f"{key_prefix}:{month_str}"

    client: Redis | None = None
    try:
        client = get_redis_client()
        raw_used = client.get(month_key)
        used = int(raw_used) if raw_used is not None else 0
        return {
            "enabled": enabled,
            "month": month_str,
            "monthly_limit": effective_limit,
            "monthly_used": used,
            "monthly_remaining": max(0, effective_limit - used),
        }
    except Exception:
        return None
    finally:
        if client is not None:
            client.close()


def consume_vision_monthly_quota(
    limit: int | None = None,
    now: datetime | None = None,
) -> tuple[bool, int, int]:
    """Google Cloud Vision 월간 무료 한도(America/Los_Angeles 월 기준) 원자적 차감."""
    effective_limit = settings.google_vision_monthly_limit if limit is None else limit
    return _consume_monthly_quota("quota:google_vision:monthly", GCP_BILLING_TZ, effective_limit, now)


def get_vision_monthly_quota(
    limit: int | None = None,
    now: datetime | None = None,
) -> dict[str, int | str | bool] | None:
    """Google Cloud Vision 월간 무료 한도 사용량 조회. Redis 장애 시 None 폴백."""
    effective_limit = settings.google_vision_monthly_limit if limit is None else limit
    enabled = bool(
        settings.google_vision_enabled
        and settings.google_vision_api_key.strip()
        and effective_limit > 0
    )
    return _get_monthly_quota(
        "quota:google_vision:monthly",
        GCP_BILLING_TZ,
        enabled=enabled,
        effective_limit=effective_limit,
        now=now,
    )


def consume_openai_web_search_monthly_quota(
    limit: int | None = None,
    now: datetime | None = None,
) -> tuple[bool, int, int]:
    """OpenAI Responses API web_search 월간 한도(UTC 월 기준) 원자적 차감."""
    effective_limit = settings.openai_web_search_monthly_limit if limit is None else limit
    return _consume_monthly_quota("quota:openai_web_search:monthly", timezone.utc, effective_limit, now)


def record_extra_openai_web_search_calls(
    extra_calls: int,
    now: datetime | None = None,
) -> None:
    """1회 요청에서 web_search가 2회 이상 수행된 경우 초과분을 월간 카운터에 추가 반영한다."""
    if extra_calls <= 0:
        return
    now_utc = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    month_key = f"quota:openai_web_search:monthly:{now_utc.strftime('%Y-%m')}"
    ttl = _seconds_until_next_month(now_utc)

    client: Redis | None = None
    try:
        client = get_redis_client()
        client.incrby(month_key, extra_calls)
        if client.ttl(month_key) < 0:
            client.expire(month_key, ttl)
    except Exception:
        return
    finally:
        if client is not None:
            client.close()


def get_openai_web_search_monthly_quota(
    limit: int | None = None,
    now: datetime | None = None,
) -> dict[str, int | str | bool] | None:
    """OpenAI Responses API web_search 월간 한도 사용량 조회. Redis 장애 시 None 폴백."""
    effective_limit = settings.openai_web_search_monthly_limit if limit is None else limit
    enabled = bool(
        settings.ai_provider.strip().lower() == "openai"
        and settings.openai_web_search_enabled
        and settings.ai_api_key.strip()
        and effective_limit > 0
    )
    return _get_monthly_quota(
        "quota:openai_web_search:monthly",
        timezone.utc,
        enabled=enabled,
        effective_limit=effective_limit,
        now=now,
    )
