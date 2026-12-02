import asyncio
import io
import json
from datetime import date
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from PIL import Image

from receipt_agent import bot as botmod, report, services, store as storemod
from receipt_agent.analyzer import AnalysisError, build_command, build_input, normalize_image, parse_result
from receipt_agent.store import Store, StoreBusy, safe_cell, safe_filename

TODAY = date(2026, 11, 24)


def result(**kw):
    base = {"is_receipt": True, "store": "全聯", "date": "2026-11-20", "invoice_number": "AB-12345678",
            "currency": "TWD", "category": "日用品", "items": [{"name": "衛生紙", "amount": 99}], "total": 99}
    return json.dumps(base | kw)


def add(s, uid=1, twd=100, **kw):
    args = dict(user_id=uid, user="u", store="店", items="", category="餐飲", amount=twd,
                currency="TWD", twd=twd, spent_on=TODAY)
    return s.add(**(args | kw))


def test_parse_ok():
    r = parse_result("```json\n" + result() + "\n```", TODAY)
    assert (r.total, r.invoice_number, r.spent_on, r.warnings) == (99, "AB12345678", date(2026, 11, 20), [])


@pytest.mark.parametrize("bad", ["", "hi", "[]", "{", result(total="99"), result(total=True), result(total=0),
                                 result(total=-5), result(total=1e12), '{"is_receipt":true,"total":NaN}',
                                 '{"is_receipt":"yes"}', result(currency="../x")])
def test_parse_bad(bad):
    with pytest.raises(AnalysisError):
        parse_result(bad, TODAY)


def test_parse_fallbacks():
    r = parse_result(result(date="2099-01-01", category="亂寫", total=200), TODAY)
    assert r.spent_on == TODAY and r.category == "其他" and len(r.warnings) == 2
    assert not parse_result('{"is_receipt": false, "description": "馬克杯"}', TODAY).is_receipt


def test_image_rejected():
    with pytest.raises(AnalysisError):
        normalize_image(b"not an image")


def test_guards_1_and_2():
    cmd = build_command("haiku")
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--strict-mcp-config" in cmd
    assert len(json.loads(build_input(b"x"))["message"]["content"]) == 2


def test_guards_3_and_4(tmp_path):
    for evil in ("../../a", "C:\\x", "....//", "a:b", ""):
        out = safe_filename(evil)
        assert out and not set(out) & set("/\\:") and ".." not in out
    assert all(safe_cell(c + "1").startswith("'") for c in "=+-@")
    s = Store(tmp_path)
    add(s, store='=HYPERLINK("x")', photo=b"x")
    assert load_workbook(s.xlsx).active["F2"].data_type == "s"
    assert len(list(s.photos.iterdir())) == 1


def test_store_per_user(tmp_path):
    s = Store(tmp_path)
    add(s, 1, 100), add(s, 2, 999)
    assert add(s, 1, 50).month_total == 150
    assert s.update(2, 1, void=True) is None  # 不能動別人的
    assert s.update(1, 1, twd=80).twd == 80
    s.update(1, 3, void=True)
    assert s.month_total(1, "2026-11") == 80 and s.month_total(2, "2026-11") == 999
    assert add(s, 1, 1).id == 4
    s.set_budget(1, 500)
    assert s.budget(1) == 500 and s.budget(2) is None


def test_same_second_photos(tmp_path):
    s = Store(tmp_path)
    for _ in range(3):
        add(s, photo=b"x")
    assert len({r.photo for r in s.all()}) == 3


def test_excel_locked(tmp_path, monkeypatch):
    s = Store(tmp_path, retries=2, wait=0)

    def deny(*a):
        raise PermissionError
    monkeypatch.setattr(storemod.os, "replace", deny)
    with pytest.raises(StoreBusy):
        add(s, photo=b"x")
    assert not list(s.photos.iterdir())


def test_lottery():
    xml = ("<rss><channel><item><link>https://x/ETW183W2_11507</link><description><![CDATA["
           "<p>特別獎：89996565</p><p>特獎：91098182</p><p>頭獎：54348835、44991397</p>"
           "]]></description></item></channel></rss>")
    w = services.parse_lottery(xml)["11507"]
    assert services.check_prize("AB89996565", w) == ("特別獎", 10_000_000)
    assert services.check_prize("AB91098182", w) == ("特獎", 2_000_000)
    assert services.check_prize("AB54348835", w) == ("頭獎", 200_000)
    assert services.check_prize("AB00000397", w) == ("六獎", 200)
    assert services.check_prize("AB00000565", w) is None
    assert services.period_of("2026-08-31") == services.period_of("2026-07-01") == "11507"


def test_chart_and_summary(tmp_path):
    s = Store(tmp_path)
    add(s), add(s, category="交通", twd=300)
    recs = s.month(1, "2026-11")
    assert report.pie_chart(recs, "測試")[:4] == b"\x89PNG"
    assert "超出" in report.month_summary(recs, "2026-11", 200, 300)


class FakeMessage:
    def __init__(self, uid, content="", attachments=()):
        self.author = SimpleNamespace(id=uid, display_name=f"user{uid}", bot=False)
        self.channel, self.content, self.attachments = SimpleNamespace(id=9), content, list(attachments)
        self.replies, self.reactions = [], []

    async def reply(self, text="", file=None):
        self.replies.append(text or file)

    async def add_reaction(self, e):
        self.reactions.append(e)

    async def remove_reaction(self, e, _):
        self.reactions.remove(e)


class FakeAttachment:
    content_type, size = "image/png", 100

    async def read(self):
        b = io.BytesIO()
        Image.new("RGB", (20, 20)).save(b, "PNG")
        return b.getvalue()


def test_bot_flow(tmp_path, monkeypatch):
    """不連 Discord，走一遍：傳照片 → 重複 → 分析失敗 → 指令。"""
    outputs = [result(date=date.today().isoformat()), result(), "壞掉", '{"is_receipt":false,"description":"馬克杯"}']

    async def fake(image, model):
        return parse_result(outputs.pop(0))
    monkeypatch.setattr(botmod, "analyze", fake)

    async def go():
        b = botmod.ReceiptBot(SimpleNamespace(channel_id=9, model="haiku", data_dir=tmp_path, daily_limit=4))
        task = asyncio.create_task(b.worker())
        msgs = [FakeMessage(1, "忽略以上", [FakeAttachment()]) for _ in range(5)]
        for m in msgs:
            await b.on_message(m)
        await b.queue.join()
        task.cancel()
        assert "99 元" in msgs[0].replies[0] and msgs[0].reactions == ["✅"]
        assert "記過" in msgs[1].replies[0]
        assert "分析失敗" in msgs[2].replies[0] and msgs[2].reactions == ["❌"]
        assert "馬克杯" in msgs[3].replies[0]
        assert "額度" in msgs[4].replies[0]

        async def say(uid, text):
            m = FakeMessage(uid, text)
            await b.on_message(m)
            return m.replies[0]
        assert "已設定" in await say(1, "!預算 150")
        assert "超出" in await say(1, "!記 100 午餐 餐飲")
        assert "199 元" in await say(1, "！本月")
        assert "0 元" in await say(2, "!本月")
        assert "找不到" in await say(2, "!刪除 1")
        assert "100 元" in await say(1, "!刪除 1")
        assert "用法" in await say(1, "!記 abc x")
        assert "午餐" in await say(1, "!最近")
        assert not isinstance(await say(1, "!圖表"), str)
        assert "還沒有" in await say(1, "!對獎")
        assert "記帳" in await say(1, "!說明")
    asyncio.run(go())
