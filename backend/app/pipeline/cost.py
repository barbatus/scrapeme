"""Cost evaluation for scraping and AI operations."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel

from app.db.models.execution import (
    ChallengeProvider,
    ChallengeStatus,
    ChallengeType,
    ScrapeItemStats,
    ScrapeResult,
)
from app.pipeline.usage import AIUsageStats

VAT_RATE = Decimal("0.23")

# ---------------------------------------------------------------------------
# Infrastructure cost
# ---------------------------------------------------------------------------
# 500 active users, $300/month each, 100 requests/day
# Monthly infra revenue = 500 * 300 = $150,000
# Monthly requests = 500 * 100 * 30 = 1,500,000
# Cost per request = $150,000 / 1,500,000 = $0.10
# With 5x margin: $0.10 / 5 = $0.02 actual infra cost per request
INFRA_COST_PER_REQUEST = Decimal("0.02")


PROXY_COST_PER_GB = Decimal("0.49")


CDP_COST_PER_GB = Decimal("8.40")


CAPTCHA_PRICES: dict[ChallengeProvider, dict[ChallengeType, Decimal]] = {
    ChallengeProvider.CAPSOLVER: {
        ChallengeType.RECAPTCHA_V2: Decimal("0.0008"),
        ChallengeType.RECAPTCHA_V2_ENTERPRISE: Decimal("0.001"),
        ChallengeType.HCAPTCHA: Decimal("0.0008"),
        ChallengeType.CLOUDFLARE: Decimal("0.0012"),
        ChallengeType.DATADOME: Decimal("0.002"),
        ChallengeType.PRESS_AND_HOLD: Decimal(0),
    },
    ChallengeProvider.TWOCAPTCHA: {
        ChallengeType.RECAPTCHA_V2: Decimal("0.002"),
        ChallengeType.RECAPTCHA_V2_ENTERPRISE: Decimal("0.002"),
        ChallengeType.HCAPTCHA: Decimal("0.002"),
        ChallengeType.CLOUDFLARE: Decimal("0.00145"),
        ChallengeType.DATADOME: Decimal("0.003"),
        ChallengeType.PRESS_AND_HOLD: Decimal(0),
    },
}

AI_MARGIN = Decimal("0.20")


class CostBreakdown(BaseModel):
    """Detailed cost breakdown for a scrape operation."""

    infra_cost: Decimal = Decimal(0)
    proxy_cost: Decimal = Decimal(0)
    cdp_cost: Decimal = Decimal(0)
    captcha_cost: Decimal = Decimal(0)
    ai_cost: Decimal = Decimal(0)
    search_cost: Decimal = Decimal(0)
    total_cost: Decimal = Decimal(0)
    total_traffic_bytes: int = 0


def _captcha_cost(stats: ScrapeItemStats) -> Decimal:
    cost = Decimal(0)
    for challenge in stats.challenges:
        if challenge.status != ChallengeStatus.SOLVED:
            continue
        provider = challenge.provider
        if provider is None:
            continue
        provider_prices = CAPTCHA_PRICES.get(provider, {})
        cost += provider_prices.get(challenge.challenge_type, Decimal(0))
    return cost


def _ai_cost(ai_usage: AIUsageStats | None) -> Decimal:
    if not ai_usage or not ai_usage.by_model:
        return Decimal(0)
    return ai_usage.estimate_cost() * (1 + VAT_RATE) * (1 + AI_MARGIN)


def evaluate_cost(result: ScrapeResult) -> CostBreakdown:
    all_items = list(result.scrapes)
    if result.search:
        all_items.extend(result.search)

    num_requests = len(all_items)
    infra_cost = num_requests * INFRA_COST_PER_REQUEST

    proxy_cost = Decimal(0)
    cdp_cost = Decimal(0)
    captcha_cost = Decimal(0)
    total_traffic_bytes = 0

    for item in all_items:
        if not item.stats:
            continue

        traffic_bytes = item.stats.traffic_bytes or 0
        total_traffic_bytes += traffic_bytes
        traffic_gb = Decimal(traffic_bytes) / Decimal(1024**3)

        if item.stats.proxy_used:
            proxy_cost += traffic_gb * PROXY_COST_PER_GB * (1 + VAT_RATE)

        if item.stats.stealth_used:
            cdp_cost += traffic_gb * CDP_COST_PER_GB * (1 + VAT_RATE)

        captcha_cost += _captcha_cost(item.stats)

    search_cost = Decimal(0)
    for ss in result.search_stats:
        search_cost += INFRA_COST_PER_REQUEST
        search_traffic_gb = Decimal(ss.traffic_bytes) / Decimal(1024**3)
        total_traffic_bytes += ss.traffic_bytes
        if ss.proxy_used:
            search_cost += search_traffic_gb * PROXY_COST_PER_GB * (1 + VAT_RATE)
        if ss.stealth_used:
            search_cost += search_traffic_gb * CDP_COST_PER_GB * (1 + VAT_RATE)

    ai_cost = _ai_cost(result.ai_usage)
    total = infra_cost + proxy_cost + cdp_cost + captcha_cost + search_cost + ai_cost

    return CostBreakdown(
        infra_cost=infra_cost,
        proxy_cost=proxy_cost,
        cdp_cost=cdp_cost,
        captcha_cost=captcha_cost,
        ai_cost=ai_cost,
        search_cost=search_cost,
        total_cost=total,
        total_traffic_bytes=total_traffic_bytes,
    )
