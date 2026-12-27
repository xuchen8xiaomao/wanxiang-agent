# -*- coding: utf-8 -*-
"""从「北京时尚购物中心」截图里批量裁出店铺缩略图。

做法：每张卡片的图片固定在左侧一列（x≈40~240），背景是纯白。
沿这一列逐行统计「非白像素数」，超过阈值的就是图片区域，
连续的若干行合成一个方块，再按顺序对应到店铺编码。

输出：data/beijing/images/{编码}.jpg
      data/beijing/images/index.html  （预览页，浏览器直接打开）

用法：python -m tools.extract_images
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "data" / "beijing" / "images"

# 附图：路径 + 该图里出现的店铺编码（按从上到下顺序）
SHEETS = [
    (r"C:\Users\24186\.dsh\attachments\v1\objects\f1\f14cb772b44eff4f70e7c528ea4cecf45d3bc24027a5ac44e1d3189971602ec6",
     ["8101", "8102", "8103", "8104", "8105", "8106", "8107"]),
    (r"C:\Users\24186\.dsh\attachments\v1\objects\ef\ef82ee219600dc05c3e710fea8b5c00f3f77af4668b1e6633a27176b2e656a0f",
     ["8108", "8109", "8110", "8111", "8112", "8113"]),
    (r"C:\Users\24186\.dsh\attachments\v1\objects\5f\5f1d79857c79568824c40f098bcdc9102a1d0de603ab9c439efff7dcb018a607",
     ["8114", "8115", "8116", "8117", "8118", "8119", "8120"]),
    (r"C:\Users\24186\.dsh\attachments\v1\objects\ff\ffa48e7bfee9dd0b579018e8a5562319228f8925398d08216e26fe5f78b2a575",
     ["8121", "8122", "8123", "8124", "8125", "8126", "8127"]),
    (r"C:\Users\24186\.dsh\attachments\v1\objects\68\68860be6881b1b203bee415882e70ce69641dbbdf418afa185a174dae9c9f9c7",
     ["8128", "8129", "8130", "8131", "8132", "8133", "8134"]),
    (r"C:\Users\24186\.dsh\attachments\v1\objects\0d\0dd005648d01bf09bc64eb7ee2fe26324e3d790f6a8c360d453587c1b36770fd",
     ["8135", "8136", "8137", "8138", "8139", "8140"]),
    (r"C:\Users\24186\.dsh\attachments\v1\objects\4c\4ca6381ac75bd136b229a0929431a6b6953d783393a5c7343e79913f00c8c9d1",
     ["8141", "8142", "8143", "8144", "8145"]),
    (r"C:\Users\24186\.dsh\attachments\v1\objects\bb\bb4b7bbf9122485ef3b24f5cc548be257ce2f9c3a87d469ce121f19ef7f1a297",
     ["8201", "8202", "8203", "8204", "8205", "8206"]),
]

X0, X1 = 30, 250          # 用于"找暗行"的探测列
CX0 = 64                  # 缩略图瓷砖左边界（实测）
THUMB_H = 194             # 瓷砖是正方形 194×194
CX1 = CX0 + THUMB_H       # 右边界 = 64+194 = 258
MIN_H, GAP = 90, 18       # 最小块高 / 允许的断行间隙
DARK_DEFAULT = 240

# 白底 LOGO（如 sisley、LANCOME、周生生）暗像素很少，固定阈值会漏检。
# 因此按「候选阈值」逐个试，谁切出来的块数正好等于店铺数就用谁。
CANDIDATES = [
    (240, 60), (238, 30), (236, 15), (233, 8), (230, 4), (226, 2),
]


THUMB_H = 194


def find_bands(img: Image.Image, expected: int, min_top: int = 250) -> list[tuple[int, int]]:
    """定位每张卡片的缩略图，并保证返回数量 == 店铺数。

    思路：
      1. 左侧图像列（x 30~250）里找"有暗像素"的行 → 缩略图所在行
      2. 高度不足 120px 的段（顶部工具栏文字）直接丢弃
      3. 缩略图高度固定 194px，统一归一化
      4. 白底 LOGO 可能漏检，用相邻卡片的间距（pitch）把缺的补回来
    """
    arr = np.asarray(img.convert("L"), dtype=np.uint8)
    left_dark = (arr[:, X0:X1] < 240).sum(axis=1)

    # 1) 粗定位
    raw, start, gap = [], None, 0
    for y in range(arr.shape[0]):
        if left_dark[y] >= 2:
            if start is None:
                start = y
            gap = 0
        elif start is not None:
            gap += 1
            if gap > 18:
                raw.append((start, y - gap))
                start = None
    if start is not None:
        raw.append((start, arr.shape[0] - 1))

    # 2) 丢掉太矮的段（工具栏文字只有 ~30px）
    starts = [a for a, b in raw if b - a >= 120 and a > min_top]
    tops = starts
    # 2) 合并相邻过近的（同一张图被切成两段）
    merged: list[int] = []
    for t in tops:
        if not merged or t - merged[-1] > THUMB_H * 0.6:
            merged.append(t)
    tops = merged

    # 3) 用中位间距补齐漏检
    if len(tops) >= 2:
        diffs = sorted(b - a for a, b in zip(tops, tops[1:]))
        pitch = diffs[len(diffs) // 2]
    else:
        pitch = 281

    guard = 0
    while len(tops) < expected and guard < 50:
        guard += 1
        if len(tops) < 2:
            tops.append(tops[0] + pitch if tops else 430)
            continue
        gaps = [(tops[i + 1] - tops[i], i) for i in range(len(tops) - 1)]
        biggest, idx = max(gaps)
        if biggest < pitch * 1.4:
            tops.append(tops[-1] + pitch)        # 末尾缺
        else:
            tops.insert(idx + 1, tops[idx] + pitch)
        tops.sort()

    while len(tops) > expected:
        diffs = [(tops[i + 1] - tops[i], i) for i in range(len(tops) - 1)]
        _, idx = min(diffs)
        del tops[idx]

    return [(t, t + THUMB_H - 1) for t in tops]


def check_alignment(bands: list[tuple[int, int]], height: int) -> str | None:
    """自检：间距是否均匀、是否越界。返回问题描述，没问题返回 None。"""
    tops = [b[0] for b in bands]
    if not tops:
        return "没有检测到缩略图"
    if tops[0] < 400:
        return f"首个缩略图位置异常（y={tops[0]}），疑似把导航区当成了图片"
    if tops[-1] + THUMB_H > height + 12:
        return f"末个缩略图超出画面（y={tops[-1]}+194 > {height}）"
    if len(tops) >= 3:
        diffs = [b - a for a, b in zip(tops, tops[1:])]
        med = sorted(diffs)[len(diffs) // 2]
        bad = [d for d in diffs if not (0.75 * med <= d <= 1.35 * med)]
        if bad:
            return f"间距不均匀 {bad}（中位 {med}），可能漏检或错位"
    return None


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    total, problems = 0, []
    cards_html: list[str] = []

    for path, codes in SHEETS:
        p = Path(path)
        if not p.exists():
            problems.append(f"找不到图片：{p.name[:12]}…")
            continue
        img = Image.open(p)
        bands = find_bands(img, len(codes))
        name = p.name[:8]
        problem = check_alignment(bands, img.height)
        ok = len(bands) == len(codes) and problem is None
        print(f"{name}…  检测 {len(bands)} / 预期 {len(codes)}"
              + ("  ✓" if ok else f"  ✗ {problem or '数量不符'}，跳过该图"))

        if not ok:
            problems.append(f"{name}: {problem or f'图块 {len(bands)} ≠ {len(codes)}'}，未输出")
            continue

        for (y0, y1), code in zip(bands, codes):
            h = y1 - y0 + 1
            # 严格裁到瓷砖边界：正方形 194×194，不留白边
            top = y0
            y1c = min(img.height, top + THUMB_H)
            crop = img.crop((CX0, top, min(CX1, img.width), y1c)).convert("RGB")
            # 兜底：若因贴边不够 194，补成正方形
            side = THUMB_H
            if crop.size != (side, side):
                canvas = Image.new("RGB", (side, side), "white")
                canvas.paste(crop, (0, 0))
                crop = canvas
            out = OUT / f"{code}.jpg"
            crop.save(out, quality=92)
            total += 1
            cards_html.append(
                f'<figure><img src="{code}.jpg" loading="lazy">'
                f'<figcaption>{code}</figcaption></figure>'
            )
            print(f"   {code}  y={y0}~{y1}  高{h}px → {out.name}")

    (OUT / "index.html").write_text(
        """<!DOCTYPE html><html><head><meta charset="utf-8"><title>店铺图</title>
<style>body{background:#111;color:#ddd;font:13px system-ui;padding:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:14px}
figure{margin:0;background:#1b1e24;border-radius:10px;padding:10px;text-align:center}
img{width:100%;border-radius:8px;background:#fff}
figcaption{margin-top:6px;color:#8b93a7;font-size:12px}
h1{font-size:15px;font-weight:600}</style></head><body>
<h1>北京时尚购物中心 · 店铺图（共 __N__ 张，B1/B2）</h1>
<div class="grid">__CARDS__</div></body></html>""".replace(
            "__CARDS__", "\n".join(cards_html)
        ).replace("__N__", str(total)),
        encoding="utf-8",
    )

    print(f"\n共裁出 {total} 张 → {OUT}")
    print(f"预览：{OUT / 'index.html'}")
    if problems:
        print("\n需要人工核对：")
        for x in problems:
            print("  !", x)


if __name__ == "__main__":
    main()
