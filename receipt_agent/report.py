"""統計文字與圓餅圖。"""
import io
from collections import Counter

from matplotlib import rcParams
from matplotlib.figure import Figure

from .store import Record

rcParams["font.sans-serif"] = ["Microsoft JhengHei", "PingFang TC", "Heiti TC", "Noto Sans CJK TC", "DejaVu Sans"]


def by_category(records: list[Record]) -> list[tuple[str, int]]:
    c = Counter()
    for r in records:
        c[r.category] += r.twd
    return c.most_common()


def budget_line(total: int, budget: int | None) -> str:
    if not budget:
        return "尚未設定預算（輸入 `!預算 5000` 設定）"
    pct = total / budget * 100
    if total > budget:
        return f"⚠️ 已超出預算 {total - budget:,} 元（{pct:.0f}%）"
    return f"{'🔶' if pct >= 80 else '🟢'} 預算 {budget:,} 元，已用 {pct:.0f}%，剩 {budget - total:,} 元"


def month_summary(records: list[Record], month: str, previous: int, budget: int | None) -> str:
    total = sum(r.twd for r in records)
    lines = [f"📊 {month} 共 {len(records)} 筆，合計 **{total:,} 元**"]
    lines += [f"・{c}：{v:,} 元（{v / total:.0%}）" for c, v in by_category(records) if total]
    if previous:
        lines.append(f"與上個月全月（{previous:,} 元）相比：{total - previous:+,} 元（{(total - previous) / previous:+.0%}）")
    lines.append(budget_line(total, budget))
    return "\n".join(lines)


def pie_chart(records: list[Record], title: str) -> bytes:
    data = by_category(records)
    fig = Figure(figsize=(6, 5), dpi=120)
    ax = fig.subplots()
    ax.pie([v for _, v in data], labels=[f"{c}\n{v:,} 元" for c, v in data], autopct="%1.0f%%", startangle=90)
    ax.set_title(title)
    out = io.BytesIO()
    fig.savefig(out, format="png")
    return out.getvalue()
