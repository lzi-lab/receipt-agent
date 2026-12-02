"""外部 API：匯率與統一發票中獎號碼。只送出幣別，不送任何使用者資料。"""
import re
import xml.etree.ElementTree as ET
from datetime import date

import aiohttp

RATE_URL = "https://open.er-api.com/v6/latest/{}"
LOTTERY_URL = "https://invoice.etax.nat.gov.tw/invoice.xml"
FIRST_PRIZES = {8: ("頭獎", 200_000), 7: ("二獎", 40_000), 6: ("三獎", 10_000),
                5: ("四獎", 4_000), 4: ("五獎", 1_000), 3: ("六獎", 200)}
TIMEOUT = aiohttp.ClientTimeout(total=20)


class ServiceError(Exception):
    pass


async def rate_to_twd(currency: str) -> float:
    if currency == "TWD":
        return 1.0
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as s, s.get(RATE_URL.format(currency)) as resp:
            rate = (await resp.json())["rates"]["TWD"]
    except (aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError) as e:
        raise ServiceError(f"查不到 {currency} 的匯率") from e
    if not isinstance(rate, (int, float)) or rate <= 0:
        raise ServiceError(f"查不到 {currency} 的匯率")
    return float(rate)


def period_of(day: str) -> str:
    """消費日期 → 發票期別，例如 2026-08-03 → 11507（民國年 + 單數月）。"""
    d = date.fromisoformat(day)
    return f"{d.year - 1911}{d.month - 1 + d.month % 2:02d}"


def parse_lottery(xml: str) -> dict[str, dict]:
    result = {}
    try:
        items = list(ET.fromstring(xml).iter("item"))
    except ET.ParseError as e:
        raise ServiceError("中獎號碼格式無法解析") from e
    for item in items:
        link, desc = item.findtext("link") or "", item.findtext("description") or ""
        period = re.search(r"_(\d{5})$", link)
        special = re.search(r"特別獎：(\d{8})", desc)
        grand = re.search(r"特獎：(\d{8})", desc)
        first = re.search(r"頭獎：([\d、]+)", desc)
        if period and special and grand and first:
            result[period[1]] = {"special": special[1], "grand": grand[1],
                                 "first": re.findall(r"\d{8}", first[1])}
    if not result:
        raise ServiceError("中獎號碼格式無法解析")
    return result


async def fetch_lottery() -> dict[str, dict]:
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as s, s.get(LOTTERY_URL) as resp:
            resp.raise_for_status()
            return parse_lottery((await resp.text("utf-8")).strip())
    except (aiohttp.ClientError, TimeoutError) as e:
        raise ServiceError("目前連不上財政部中獎號碼") from e


def check_prize(invoice: str, winning: dict) -> tuple[str, int] | None:
    digits = invoice[-8:]
    if digits == winning["special"]:
        return "特別獎", 10_000_000
    if digits == winning["grand"]:
        return "特獎", 2_000_000
    for n in range(8, 2, -1):
        if any(digits[-n:] == f[-n:] for f in winning["first"]):
            return FIRST_PRIZES[n]
    return None
