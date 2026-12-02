"""Discord 收發、排隊、指令。

四段防護的位置（用「防護」搜尋就找得到）：
  防護 1 檔案範圍與工具隔離：analyzer.py 的 build_command()
  防護 2 別人的字不進指令：  analyzer.py 的 build_input()
  防護 3 檔名清洗：          store.py 的 safe_filename()
  防護 4 Excel 儲存格清洗：  store.py 的 safe_cell()
"""
import asyncio
import io
import re
from collections import Counter
from datetime import date, datetime, time, timedelta

import discord
from discord.ext import tasks

from . import report, services
from .analyzer import CATEGORIES, MAX_AMOUNT, AnalysisError, Receipt, analyze, normalize_image
from .config import Config, load_config
from .store import NOT_RECEIPT, OK, Store, StoreBusy

MAX_BYTES = 10 * 1024 * 1024
HELP = f"""🧾 **發票收據記帳 agent**（每個人的帳分開算）
傳收據照片 → 自動辨識並記帳
`!記 120 午餐 餐飲` 手動記一筆（類別可省略：{'、'.join(CATEGORIES)}）
`!本月` 本月統計　`!圖表` 本月圓餅圖　`!最近` 最近 5 筆
`!預算 5000` 設定自己的每月預算
`!修改 3 150` 把編號 3 改成 150 元　`!刪除 3` 作廢編號 3
`!對獎` 用記過的發票號碼對統一發票"""


def esc(text) -> str:
    return discord.utils.escape_markdown(str(text))


def parse_amount(text: str) -> int | None:
    if not re.fullmatch(r"[0-9]{1,8}", text):
        return None
    n = int(text)
    return n if 0 < n <= MAX_AMOUNT else None


class ReceiptBot(discord.Client):
    def __init__(self, cfg: Config):
        intents = discord.Intents.default()
        intents.message_content = True
        # 回覆裡的文字可能來自照片，一律不觸發 @everyone 之類的通知
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.cfg = cfg
        self.store = Store(cfg.data_dir)
        self.lock = asyncio.Lock()
        self.queue: asyncio.Queue = asyncio.Queue()
        self.usage: Counter = Counter()
        self.weekly.change_interval(time=time(20, 0, tzinfo=datetime.now().astimezone().tzinfo))

    async def db(self, func, *args, **kw):
        """Excel 操作放到別的執行緒，一次一個，不卡住 Discord 連線。"""
        async with self.lock:
            return await asyncio.to_thread(func, *args, **kw)

    async def setup_hook(self):
        self.worker_task = asyncio.create_task(self.worker())
        self.weekly.start()

    async def on_ready(self):
        print(f"已連線：{self.user}，只聽頻道 {self.cfg.channel_id}，紀錄放在 {self.cfg.data_dir}")

    async def on_message(self, message: discord.Message):
        if message.author.bot or message.channel.id != self.cfg.channel_id:
            return
        images = [a for a in message.attachments if (a.content_type or "").startswith("image/")]
        try:
            if images:
                await self.enqueue(message, images)
            elif message.attachments:
                await message.reply("我只看得懂圖片，請傳 JPG 或 PNG 的收據照片。")
            elif message.content.startswith(("!", "！")):
                await self.command(message)
        except (StoreBusy, PermissionError):
            await self.quiet(message.reply("❌ 紀錄檔正被開啟，這次沒有存進去，請稍後再試。"))
        except services.ServiceError as e:
            await self.quiet(message.reply(f"❌ {e}，請稍後再試。"))
        except discord.HTTPException as e:
            print(f"[警告] Discord 操作失敗：{e}")

    # ---------- 照片 ----------
    async def enqueue(self, message, images):
        for a in images:
            key = (date.today(), message.author.id)
            if self.usage[key] >= self.cfg.daily_limit:
                await message.reply(f"你今天的 {self.cfg.daily_limit} 張額度用完了，可以改用 `!記`。")
                return
            if a.size > MAX_BYTES:
                await message.reply("照片超過 10 MB，請縮小後再傳。")
                continue
            self.usage[key] += 1
            await self.quiet(message.add_reaction("⏳"))
            await self.queue.put((message, a))

    async def worker(self):
        while True:
            message, attachment = await self.queue.get()
            mark = "✅"
            try:
                await self.process(message, attachment)
            except Exception as e:  # 一張失敗不可以讓整支程式停掉
                mark = "❌"
                if isinstance(e, (AnalysisError, services.ServiceError)):
                    text = f"❌ 分析失敗，請再傳一次（{e}）"
                elif isinstance(e, (StoreBusy, PermissionError)):
                    text = "❌ 紀錄檔正被開啟，這次沒有存進去，請稍後再傳一次。"
                else:
                    text = "❌ 處理時發生錯誤，請再傳一次。"
                    print(f"[錯誤] {type(e).__name__}: {e}")
                await self.quiet(message.reply(text))
            await self.quiet(message.remove_reaction("⏳", self.user))
            await self.quiet(message.add_reaction(mark))
            self.queue.task_done()

    @staticmethod
    async def quiet(coro):
        """Discord 端的失敗（訊息被刪、斷線…）只印警告。"""
        try:
            await coro
        except Exception as e:
            print(f"[警告] Discord 操作失敗：{type(e).__name__}: {e}")

    async def process(self, message, attachment):
        image = await asyncio.to_thread(normalize_image, await attachment.read())
        # 只傳照片，message.content 不會交給模型（防護 2）
        r = await analyze(image, self.cfg.model)
        uid, name = message.author.id, message.author.display_name
        if not r.is_receipt:
            rec = await self.db(self.store.add, user_id=uid, user=name, store=NOT_RECEIPT, items=r.description,
                                category="", amount=0, currency="TWD", twd=0, spent_on=date.today(),
                                photo=image, status=NOT_RECEIPT)
            await self.quiet(message.reply(
                f"這不是收據，看起來是「{esc(r.description)}」。已建檔（編號 {rec.id}），不計入花費。"))
            return
        dup = await self.db(self.store.find_invoice, uid, r.invoice_number)
        if dup:
            await message.reply(f"🔁 發票 {r.invoice_number} 你已經記過了（編號 {dup.id}），這次不重複計算。")
            return
        rate = await services.rate_to_twd(r.currency)
        twd = round(r.total * rate)
        if not 0 < twd <= MAX_AMOUNT:
            raise AnalysisError("換算後的金額不合理")
        items = "、".join(f"{n} {a:g}" for n, a in r.items)
        rec = await self.db(self.store.add, user_id=uid, user=name, store=r.store, items=items,
                            category=r.category, amount=r.total, currency=r.currency, twd=twd,
                            spent_on=r.spent_on, invoice=r.invoice_number, photo=image)
        budget = await self.db(self.store.budget, uid)
        # 已經記好了，回覆失敗時不可以叫使用者重傳（會重複記帳）
        await self.quiet(message.reply(self.receipt_text(r, rec, rate, budget)[:2000]))

    @staticmethod
    def receipt_text(r: Receipt, rec, rate: float, budget) -> str:
        lines = [f"🧾 **{esc(r.store)}**（編號 {rec.id}）", f"日期：{r.spent_on}　類別：{r.category}"]
        lines += [f"・{esc(n)}　{a:g}" for n, a in r.items[:15]]
        if len(r.items) > 15:
            lines.append(f"・…另有 {len(r.items) - 15} 項")
        if r.currency == "TWD":
            lines.append(f"總額：**{rec.twd:,} 元**")
        else:
            lines.append(f"總額：{r.total:,g} {r.currency} × {rate:.4f} ≈ **{rec.twd:,} 元**")
        if r.invoice_number:
            lines.append(f"發票號碼：{r.invoice_number}")
        lines += [f"⚠️ {w}" for w in r.warnings]
        lines.append(f"你在 {rec.spent_on[:7]} 的累計：**{rec.month_total:,} 元**")
        lines.append(report.budget_line(rec.month_total, budget))
        return "\n".join(lines)

    # ---------- 指令 ----------
    async def command(self, message):
        parts = message.content[1:].split()
        if not parts:
            return
        name, args, uid = parts[0], parts[1:], message.author.id
        month = date.today().strftime("%Y-%m")
        if name == "記":
            await self.cmd_add(message, args)
        elif name == "本月":
            records = await self.db(self.store.month, uid, month)
            last = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
            previous = await self.db(self.store.month_total, uid, last)
            budget = await self.db(self.store.budget, uid)
            await message.reply(report.month_summary(records, month, previous, budget))
        elif name == "圖表":
            records = await self.db(self.store.month, uid, month)
            if not records:
                await message.reply("你這個月還沒有紀錄。")
                return
            png = await asyncio.to_thread(report.pie_chart, records, f"{month} 支出分布")
            await message.reply(file=discord.File(io.BytesIO(png), "chart.png"))
        elif name == "最近":
            records = (await self.db(self.store.valid, uid))[-5:]
            lines = [f"編號 {r.id}　{r.spent_on}　{esc(r.store)}　{r.category}　{r.twd:,} 元"
                     for r in reversed(records)]
            await message.reply("\n".join(lines)[:2000] or "你還沒有紀錄。")
        elif name == "預算":
            amount = parse_amount(args[0]) if args else None
            if amount is None:
                await message.reply("用法：`!預算 5000`（正整數）")
                return
            await self.db(self.store.set_budget, uid, amount)
            total = await self.db(self.store.month_total, uid, month)
            await message.reply(f"已設定。本月已花 {total:,} 元。\n{report.budget_line(total, amount)}")
        elif name in ("修改", "刪除"):
            await self.cmd_update(message, name, args)
        elif name == "對獎":
            await self.cmd_lottery(message)
        else:
            await message.reply(HELP)

    async def cmd_add(self, message, args):
        amount = parse_amount(args[0]) if args else None
        if amount is None or len(args) < 2:
            await message.reply("用法：`!記 120 午餐 餐飲`")
            return
        has_category = len(args) > 2 and args[-1] in CATEGORIES
        category = args[-1] if has_category else "其他"
        item = " ".join(args[1:-1] if has_category else args[1:])[:60]
        uid = message.author.id
        rec = await self.db(self.store.add, user_id=uid, user=message.author.display_name, store=item,
                            items="手動輸入", category=category, amount=amount, currency="TWD", twd=amount,
                            spent_on=date.today())
        budget = await self.db(self.store.budget, uid)
        await message.reply(f"✍️ 已記錄 {esc(item)} {amount:,} 元（{category}，編號 {rec.id}）\n"
                            f"你本月累計：**{rec.month_total:,} 元**\n{report.budget_line(rec.month_total, budget)}")

    async def cmd_update(self, message, name, args):
        rid = parse_amount(args[0]) if args else None
        amount = parse_amount(args[1]) if len(args) > 1 else None
        if rid is None or (name == "修改" and amount is None):
            await message.reply("用法：`!修改 3 150` 或 `!刪除 3`")
            return
        uid = message.author.id
        rec = await self.db(self.store.update, uid, rid,
                            twd=amount if name == "修改" else None, void=name == "刪除")
        if rec is None:
            await message.reply("找不到這筆，或它不是你的紀錄。")
            return
        total = await self.db(self.store.month_total, uid, rec.spent_on[:7])
        await message.reply(f"已{name}編號 {rid}。你在 {rec.spent_on[:7]} 的累計：**{total:,} 元**")

    async def cmd_lottery(self, message):
        records = [r for r in await self.db(self.store.valid, message.author.id) if r.invoice]
        if not records:
            await message.reply("你還沒有含發票號碼的紀錄。")
            return
        winning = await services.fetch_lottery()
        checked, pending, other, won, prize_sum = 0, 0, 0, [], 0
        for r in records:
            period = services.period_of(r.spent_on)
            if period not in winning:
                if period > max(winning):
                    pending += 1
                else:
                    other += 1
                continue
            checked += 1
            if prize := services.check_prize(r.invoice, winning[period]):
                won.append(f"🎉 {r.invoice}（{r.spent_on}）中了{prize[0]} {prize[1]:,} 元")
                prize_sum += prize[1]
        lines = [f"🎟️ 已對 {checked} 張，尚未開獎 {pending} 張" + (f"，太舊無法對 {other} 張" if other else "")]
        lines += won[:20] + ([f"獎金合計 {prize_sum:,} 元"] if won else ["目前沒有中獎。"] if checked else [])
        lines.append("結果僅供參考，以財政部公告為準；此處未比對雲端發票專屬獎。")
        await message.reply("\n".join(lines)[:2000])

    # ---------- 每週日 20:00 主動發週報 ----------
    @tasks.loop(hours=24)
    async def weekly(self):
        if date.today().weekday() != 6:
            return
        try:
            since, today = (date.today() - timedelta(days=6)).isoformat(), date.today().isoformat()
            totals, names = Counter(), {}
            for r in await self.db(self.store.all):
                if r.status == OK and since <= r.spent_on <= today:
                    totals[r.user_id] += r.twd
                    names[r.user_id] = r.user
            channel = self.get_channel(self.cfg.channel_id)
            if totals and channel:
                body = "\n".join(f"・{esc(names[u])}：{t:,} 元" for u, t in totals.most_common(30))
                await channel.send(f"🗓️ 本週（{since} 起）花費\n{body}"[:2000])
        except Exception as e:
            print(f"[警告] 週報失敗：{type(e).__name__}: {e}")

    @weekly.before_loop
    async def before_weekly(self):
        await self.wait_until_ready()


def main():
    cfg = load_config()
    ReceiptBot(cfg).run(cfg.token)
