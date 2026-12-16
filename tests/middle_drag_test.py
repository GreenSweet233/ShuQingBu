#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抒情簿 · 中键拖动平移卡片画布（左窗 / 右阅读窗）回归验证。

用法（项目根目录，需要 Python + playwright + Edge）：
    python tests/middle_drag_test.py

- 默认使用 http://127.0.0.1:8765/，探测不到时自动在 8766 起一个临时静态服务。
- 每个用例用独立浏览器上下文（全新 localStorage），结束时关闭。
- 任一检查失败则退出码为 1。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 8765
FALLBACK_PORT = 8766
BASE = f"http://127.0.0.1:{DEFAULT_PORT}/"


def ensure_server():
    """有现成的 8765 就用；没有则自己起一个 8766 的静态服务。"""
    global BASE
    try:
        urllib.request.urlopen(BASE + "zettel.html", timeout=2).read(64)
        return None
    except Exception:
        pass
    proc = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(FALLBACK_PORT), "--bind", "127.0.0.1"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    BASE = f"http://127.0.0.1:{FALLBACK_PORT}/"
    for _ in range(40):
        time.sleep(0.25)
        try:
            urllib.request.urlopen(BASE + "zettel.html", timeout=1).read(64)
            return proc
        except Exception:
            continue
    proc.terminate()
    raise RuntimeError("静态服务没起来（8765 / 8766）")


class Checks:
    def __init__(self):
        self.passed = 0
        self.failed = 0

    def ok(self, cond, label, detail=""):
        if cond:
            self.passed += 1
            print(f"PASS  {label}" + (f" — {detail}" if detail else ""))
        else:
            self.failed += 1
            print(f"FAIL  {label}" + (f" — {detail}" if detail else ""))


def tf(page):
    """当前 world 的 translate3d 值，解析成 (x, y)。"""
    s = page.evaluate("document.querySelector('#world').style.transform")
    # translate3d(120px, 80px, 0px) scale(1)
    inside = s[s.find("(") + 1:s.find(")")]
    parts = [p.strip() for p in inside.split(",")]
    return float(parts[0].replace("px", "")), float(parts[1].replace("px", ""))


def near(a, b, tol=1.0):
    return abs(a - b) <= tol


def reader_frame(page):
    for f in page.frames:
        if "index.html?embed=1" in f.url:
            return f
    return None


def entry_id(fr):
    return fr.locator(".entry-num").inner_text().split("（")[0].strip()


def middle_drag(page, x1, y1, x2, y2, steps=10, hold_reader=None):
    """在宿主页坐标里做中键拖动；可选地中途停留一次再继续（跨窗测试用）。"""
    page.mouse.move(x1, y1)
    page.mouse.down(button="middle")
    page.mouse.move(x2, y2, steps=steps)
    if hold_reader is not None:
        page.wait_for_timeout(150)
        page.mouse.move(hold_reader[0], hold_reader[1], steps=steps)
    page.mouse.up(button="middle")
    page.wait_for_timeout(450)


def run_case(ctx, name, fn, ck):
    page = ctx.new_page()
    errs = []
    page.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
    page.on("console", lambda m: errs.append("console.error: " + m.text) if m.type == "error" else None)
    try:
        fn(page, ck)
    except Exception as exc:  # noqa: BLE001
        ck.ok(False, name + " 脚本异常", repr(exc))
    ck.ok(not errs, name + " 无 pageerror / console.error", "; ".join(errs[:3]))
    page.close()


def test_desktop_reader_and_canvas(page, ck):
    page.goto(BASE + "zettel.html")
    page.wait_for_timeout(1800)
    fr = reader_frame(page)
    ck.ok(fr is not None, "阅读窗 iframe 已加载")
    if fr is None:
        return
    x0, y0 = tf(page)
    e0 = entry_id(fr)

    # 1) 左侧卡片画布中键拖动（原来的功能）
    middle_drag(page, 300, 420, 420, 500)
    x1, y1 = tf(page)
    ck.ok(near(x1 - x0, 120) and near(y1 - y0, 80),
          "左窗空白处中键拖动平移画布", f"Δ=({x1 - x0:.0f},{y1 - y0:.0f}) 期望 (120,80)")

    # 2) 从右侧阅读窗里开始中键拖动：应在阅读窗内部先平移一段
    rc = page.locator("#readerPane").bounding_box()
    sx, sy = int(rc["x"] + rc["width"] * 0.62), int(rc["y"] + rc["height"] * 0.5)
    page.mouse.move(sx, sy)
    page.mouse.down(button="middle")
    page.mouse.move(sx - 90, sy + 60, steps=10)
    page.wait_for_timeout(250)
    x2, y2 = tf(page)
    ck.ok(near(x2 - x1, -90) and near(y2 - y1, 60),
          "阅读窗内按住中键拖动 → 左侧画布镜头跟着平移", f"Δ=({x2 - x1:.0f},{y2 - y1:.0f}) 期望 (-90,60)")

    # 3) 不松手继续跨过分隔条拖到左窗：平移要跟完整段位移
    page.mouse.move(300, 300, steps=16)
    page.wait_for_timeout(300)
    x3, y3 = tf(page)
    ck.ok(near(x3 - x1, (300 - sx)) and near(y3 - y1, (300 - sy)),
          "中键拖动跨出阅读窗后继续平移（总位移对得上）",
          f"pos=({x3:.0f},{y3:.0f}) 期望 ({x1 + 300 - sx:.0f},{y1 + 300 - sy:.0f})")
    page.mouse.up(button="middle")
    page.wait_for_timeout(500)
    x4, y4 = tf(page)
    ck.ok(near(x4, x3) and near(y4, y3), "松开中键后镜头停在原处")

    # 4) 拖动不改变阅读条目、不触发选中/翻页
    ck.ok(entry_id(fr) == e0, "中键拖动不改变当前阅读条目", f"{e0} -> {entry_id(fr)}")

    # 5) 拖动结果持久化
    saved = page.evaluate("JSON.parse(localStorage.getItem('shuqingbu-zettel-v1') || '{}').view")
    ck.ok(bool(saved) and near(saved["x"], x4, 2) and near(saved["y"], y4, 2),
          "平移后的视图写入 localStorage", str(saved))

    # 6) 拖完还能正常点阅读窗按钮
    before = entry_id(fr)
    fr.locator("#nextBtn").click()
    page.wait_for_timeout(500)
    after_next = entry_id(fr)
    ck.ok(after_next != before, "阅读窗翻页按钮仍可用", f"{before} -> {after_next}")
    ck.ok(near(tf(page)[0], x4) and near(tf(page)[1], y4), "翻页不会重置镜头位置")
    before = after_next

    # 7) 滤镜抽屉打开时，中键拖动依然只平移、不改条目
    fr.locator("#filterBtn").click()
    page.wait_for_timeout(350)
    bx, by = sx - 20, sy + 30
    page.mouse.move(bx, by)
    page.mouse.down(button="middle")
    page.mouse.move(bx - 40, by + 30, steps=6)
    page.mouse.up(button="middle")
    page.wait_for_timeout(400)
    ck.ok("show" in fr.locator("#sheet").get_attribute("class"), "阅读筛选抽屉仍保持打开")
    ck.ok(entry_id(fr) == before, "抽屉打开时中键拖动不改变条目")


def test_mobile_reader_pan(page, ck):
    page.goto(BASE + "zettel.html")
    page.wait_for_timeout(1800)
    fr = reader_frame(page)
    if fr is None:
        ck.ok(False, "移动端阅读窗 iframe 已加载")
        return
    x0, y0 = tf(page)
    rb = page.locator("#readerPane").bounding_box()
    sx, sy = int(rb["x"] + rb["width"] * 0.55), int(rb["y"] + rb["height"] * 0.55)
    page.mouse.move(sx, sy)
    page.mouse.down(button="middle")
    page.mouse.move(sx - 80, sy - 70, steps=10)
    page.mouse.up(button="middle")
    page.wait_for_timeout(450)
    x1, y1 = tf(page)
    ck.ok(near(x1 - x0, -80) and near(y1 - y0, -70),
          "390×844 堆叠布局：阅读窗里中键拖动也平移左侧画布",
          f"Δ=({x1 - x0:.0f},{y1 - y0:.0f}) 期望 (-80,-70)")


def main():
    proc = ensure_server()
    ck = Checks()
    print(f"使用服务：{BASE}")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)

            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            run_case(ctx, "desktop", test_desktop_reader_and_canvas, ck)
            ctx.close()

            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            run_case(ctx, "mobile", test_mobile_reader_pan, ck)
            ctx.close()

            browser.close()
    finally:
        if proc is not None:
            proc.terminate()

    print("=" * 72)
    print(f"汇总: PASS {ck.passed} / FAIL {ck.failed}")
    sys.exit(1 if ck.failed else 0)


if __name__ == "__main__":
    main()
