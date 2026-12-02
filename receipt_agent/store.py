"""Excel 紀錄、照片、預算。防護 3、4 在這個檔案。"""
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook

HEADERS = ["編號", "記錄時間", "消費日期", "上傳者ID", "上傳者", "店家", "品項", "類別",
           "原幣金額", "幣別", "台幣金額", "記錄當下該月累計", "發票號碼", "照片位置", "狀態"]
OK, VOID, NOT_RECEIPT = "有效", "作廢", "不是收據"


class StoreBusy(Exception):
    """Excel 一直被占用，寫不進去。"""


@dataclass
class Record:
    id: int
    created: str
    spent_on: str
    user_id: str
    user: str
    store: str
    items: str
    category: str
    amount: float
    currency: str
    twd: int
    month_total: int
    invoice: str
    photo: str
    status: str


def safe_filename(name: str) -> str:
    # ==== 防護 3：檔名清洗　開始 ====
    # 店名來自模型，拿去當檔名前清掉 / \ .. 冒號等會讓路徑亂跑的字。
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name)
    name = name.replace("..", "").strip(" .")
    # ==== 防護 3 結束 ====
    return name[:20].strip(" .") or "未命名"


def safe_cell(value):
    # ==== 防護 4：Excel 儲存格清洗　開始 ====
    # 以 = + - @ 開頭的文字前面加單引號，Excel 就不會當成公式執行。
    if isinstance(value, str):
        value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)
        if value.lstrip()[:1] in ("=", "+", "-", "@"):
            value = "'" + value
    # ==== 防護 4 結束 ====
    return value


class Store:
    """同步、非執行緒安全；bot 用一把 asyncio.Lock 確保一次只有一個操作。"""

    def __init__(self, data_dir: Path, retries: int = 12, wait: float = 5):
        self.dir, self.retries, self.wait = data_dir, retries, wait
        self.xlsx = data_dir / "receipts.xlsx"
        self.budget_file = data_dir / "budgets.json"
        self.photos = data_dir / "photos"
        self.photos.mkdir(parents=True, exist_ok=True)

    def _open(self):
        if self.xlsx.exists():
            return load_workbook(self.xlsx)
        wb = Workbook()
        wb.active.title = "紀錄"
        wb.active.append(HEADERS)
        return wb

    def _save(self, wb):
        """先寫暫存檔再換上去，中途斷電也不會弄壞原檔；被 Excel 開著就重試。"""
        tmp = self.xlsx.with_suffix(".tmp")
        wb.save(tmp)
        for i in range(self.retries):
            try:
                os.replace(tmp, self.xlsx)
                return
            except PermissionError:
                print(f"[警告] Excel 正被開啟，{self.wait} 秒後重試（{i + 1}/{self.retries}），請關閉檔案")
                time.sleep(self.wait)
        raise StoreBusy

    def all(self) -> list[Record]:
        if not self.xlsx.exists():
            return []
        wb = load_workbook(self.xlsx, read_only=True)
        try:
            rows = list(wb.active.iter_rows(min_row=2, max_col=len(HEADERS), values_only=True))
        finally:
            wb.close()
        out = []
        for row in rows:
            try:
                r = Record(*[("" if v is None else v) for v in row])
                r.id, r.amount, r.twd, r.user_id = int(r.id), float(r.amount), int(r.twd), str(r.user_id)
                r.spent_on = date.fromisoformat(str(r.spent_on)[:10]).isoformat()
            except (TypeError, ValueError):
                continue  # 有人手動改壞的列跳過，不要當掉
            out.append(r)
        return out

    def valid(self, user_id: int | str) -> list[Record]:
        return [r for r in self.all() if r.user_id == str(user_id) and r.status == OK]

    def month(self, user_id, month: str) -> list[Record]:
        return [r for r in self.valid(user_id) if r.spent_on.startswith(month)]

    def month_total(self, user_id, month: str) -> int:
        return sum(r.twd for r in self.month(user_id, month))

    def find_invoice(self, user_id, invoice: str) -> Record | None:
        return next((r for r in self.valid(user_id) if invoice and r.invoice == invoice), None)

    def add(self, *, user_id, user, store, items, category, amount, currency, twd,
            spent_on: date, invoice="", photo: bytes | None = None, status=OK) -> Record:
        wb = self._open()
        ids = [v for (v,) in wb.active.iter_rows(min_row=2, max_col=1, values_only=True) if isinstance(v, int)]
        now = datetime.now()
        total = self.month_total(user_id, spent_on.isoformat()[:7]) + (twd if status == OK else 0)
        path = self._save_photo(photo, now, store if status == OK else status) if photo else None
        rec = Record(max(ids, default=0) + 1, now.strftime("%Y-%m-%d %H:%M:%S"), spent_on.isoformat(),
                     str(user_id), user, store, items, category, amount, currency, twd, total, invoice,
                     str(path.relative_to(self.dir)) if path else "", status)
        try:
            wb.active.append([safe_cell(v) for v in vars(rec).values()])
            self._save(wb)
        except BaseException:
            if path:
                path.unlink(missing_ok=True)  # 沒記成功就不留孤兒照片
            raise
        return rec

    def _save_photo(self, data: bytes, now: datetime, name: str) -> Path:
        base = f"{now:%Y-%m-%d %H-%M-%S} {safe_filename(name)}"
        n = 1
        while True:
            path = self.photos / (f"{base}.jpg" if n == 1 else f"{base}-{n}.jpg")
            try:
                with path.open("xb") as f:
                    f.write(data)
                return path
            except FileExistsError:
                n += 1

    def update(self, user_id, record_id: int, *, twd: int | None = None, void=False) -> Record | None:
        """只能改自己的有效紀錄。"""
        if not any(r.id == record_id for r in self.valid(user_id)):
            return None
        wb = self._open()
        for row in wb.active.iter_rows(min_row=2):
            if row[0].value == record_id:
                if twd is not None:
                    row[HEADERS.index("原幣金額")].value = twd
                    row[HEADERS.index("幣別")].value = "TWD"
                    row[HEADERS.index("台幣金額")].value = twd
                if void:
                    row[HEADERS.index("狀態")].value = VOID
        self._save(wb)
        return next(r for r in self.all() if r.id == record_id)

    def _budgets(self) -> dict:
        try:
            data = json.loads(self.budget_file.read_text("utf-8"))
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, ValueError):
            return {}

    def budget(self, user_id) -> int | None:
        return self._budgets().get(str(user_id))

    def set_budget(self, user_id, amount: int):
        data = self._budgets() | {str(user_id): amount}
        tmp = self.budget_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), "utf-8")
        os.replace(tmp, self.budget_file)
