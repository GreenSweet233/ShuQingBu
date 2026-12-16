#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抒情簿 · 双窗工作区（zettel.html 卡片整理 + 内嵌阅读）端到端验证。

用法（在项目根目录）:
    python tests/split_view_test.py
    python tests/split_view_test.py --filter divider      # 只跑名字/标题含该子串的用例
    python tests/split_view_test.py --list                # 列出所有用例
    python tests/split_view_test.py --headed --wait-ms 12000

约定:
- 只读应用文件，不修改任何应用源码 / 数据；仅往 tests/ 写测试本身。
- 每个用例新建独立的浏览器上下文（全新 localStorage / IndexedDB / Service Worker）。
- 截图等测试产物写到系统临时目录（默认 <temp>/shuqingbu-split-test-artifacts）。
- 每个检查点打印一行 PASS / FAIL；存在任何 FAIL 时退出码为 1。
- 静态服务器：优先 http://127.0.0.1:8765/，探测不到时自动在 8766 起一个（绝不使用 8080）。
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse

try:
    from playwright.sync_api import Error as PWError
    from playwright.sync_api import TimeoutError as PWTimeoutError
    from playwright.sync_api import sync_playwright
except Exception as exc:  # pragma: no cover
    print(f"[FATAL] 无法导入 playwright（需要 Python 3.13 + playwright + msedge）: {exc}")
    sys.exit(2)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = Path(tempfile.gettempdir()) / "shuqingbu-split-test-artifacts"
FALLBACK_PORT = 8766
DEFAULT_PORT = 8765
WAIT_MS = 8000
VIEW_DESKTOP = (1280, 800)
VIEW_MOBILE = (390, 844)
VIEW_LANDSCAPE = (844, 390)
DEFAULT_RATIO = 0.46
RATIO_LO = 0.42
RATIO_HI = 0.50


# --------------------------------------------------------------------------
# 基础输出 / 断言
# --------------------------------------------------------------------------

def short(v: Any, limit: int = 430) -> str:
    s = str(v).replace("\n", " | ").replace("\r", " ")
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    return s


@dataclass
class Check:
    name: str
    ok: bool
    expected: str = ""
    actual: str = ""


class Abort(Exception):
    """当前用例前置条件失败，停止后续依赖步骤。"""


class Case:
    def __init__(self, name: str, title: str, viewport: tuple[int, int]):
        self.name = name
        self.title = title
        self.viewport = viewport
        self.checks: list[Check] = []

    def check(self, name: str, ok: Any, expected: str = "", actual: str = "") -> bool:
        ok = bool(ok)
        exp = short(expected) if expected != "" else ""
        act = short(actual) if actual != "" else ""
        self.checks.append(Check(name, ok, exp, act))
        if ok:
            print(f"PASS  [{self.name}] {name}", flush=True)
        else:
            tail = []
            if exp:
                tail.append(f"expected: {exp}")
            if act:
                tail.append(f"actual: {act}")
            print(f"FAIL  [{self.name}] {name}" + ("  --  " + " ; ".join(tail) if tail else ""), flush=True)
        return ok

    def must(self, name: str, ok: Any, expected: str = "", actual: str = "") -> None:
        if not self.check(name, ok, expected, actual):
            raise Abort()


class Session:
    """一次用例的浏览器上下文 + 页面 + console/pageerror 采集器。"""

    def __init__(self, context: Any, page: Any, base: str, case: Case):
        self.context = context
        self.page = page
        self.base = base
        self.case = case
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.shots: list[Path] = []
        page.on("console", self._on_console)
        page.on("pageerror", self._on_pageerror)

    def _on_console(self, msg: Any) -> None:
        try:
            if msg.type != "error":
                return
            loc = msg.location or {}
            url = loc.get("url") or ""
            self.console_errors.append(short(f"{msg.text} @ {url}:{loc.get('lineNumber', '')}", 360))
        except Exception:
            pass

    def _on_pageerror(self, err: Any) -> None:
        self.page_errors.append(short(str(err), 360))

    def goto(self, rel: str, wait_until: str = "domcontentloaded") -> Any:
        self.page.goto(self.base + rel, wait_until=wait_until, timeout=30000)
        return self.page

    def shot(self, tag: str) -> Optional[Path]:
        try:
            ARTIFACTS.mkdir(parents=True, exist_ok=True)
            path = ARTIFACTS / f"{self.case.name}--{tag}.png"
            self.page.screenshot(path=str(path), full_page=False)
            self.shots.append(path)
            return path
        except Exception:
            return None

    def finish(self) -> None:
        """每个用例结束时统一检查：全程无 console.error / pageerror。"""
        try:
            self.page.wait_for_timeout(350)
        except Exception:
            pass
        problems = []
        if self.console_errors:
            problems.append(f"{len(self.console_errors)} console.error: " + " || ".join(self.console_errors[:4]))
        if self.page_errors:
            problems.append(f"{len(self.page_errors)} pageerror: " + " || ".join(self.page_errors[:4]))
        self.case.check(
            "加载与交互全程无 console.error / pageerror",
            not problems,
            "0 console errors, 0 page errors",
            "; ".join(problems) if problems else "none",
        )


# --------------------------------------------------------------------------
# 种子数据 / 测试注册
# --------------------------------------------------------------------------

@dataclass
class TestDef:
    name: str
    title: str
    fn: Callable
    viewport: tuple[int, int] = VIEW_DESKTOP
    seed_storage: Optional[dict[str, str]] = None
    init_js: str = ""


TESTS: list[TestDef] = []


def test(name: str, *, viewport: tuple[int, int] = VIEW_DESKTOP, title: str = "",
         seed_storage: Optional[dict[str, str]] = None, init_js: str = ""):
    def deco(fn: Callable):
        TESTS.append(TestDef(name, title or (fn.__doc__ or name).strip().splitlines()[0], fn, viewport, seed_storage, init_js))
        return fn
    return deco


def card(cid: str, entry: int, x: int, y: int, w: int = 300, h: int = 160, z: int = 1, **kw) -> dict:
    d = {"id": cid, "entryId": entry, "x": x, "y": y, "w": w, "h": h, "z": z,
         "auto": True, "note": "", "noteOpen": False}
    d.update(kw)
    return d


def make_graph(cards: Optional[list] = None, links: Optional[list] = None, view: Optional[dict] = None) -> dict:
    return {
        "app": "shuqingbu-zettel",
        "version": 1,
        "view": view or {"x": 0, "y": 0, "k": 1},
        "cards": cards or [],
        "links": links or [],
    }


def zettel_seed(cards: Optional[list] = None, links: Optional[list] = None) -> dict[str, str]:
    return {"shuqingbu-zettel-v1": json.dumps(make_graph(cards, links), ensure_ascii=False)}


def make_seed_script(storage: dict[str, str]) -> str:
    """在每个新文档的最早时机（应用脚本之前）把种子写进 zettel 页的 localStorage。

    只在 key 尚不存在时写入，所以刷新后用户/应用自己的状态不会被覆盖。
    只对 zettel.html 主文档生效，不改 iframe（index.html）的存储。
    """
    payload = json.dumps(storage, ensure_ascii=False)
    return (
        "(() => { try { if (!location.pathname.endsWith('/zettel.html')) return; "
        "const seed = " + payload + "; "
        "for (const k of Object.keys(seed)) { if (localStorage.getItem(k) === null) localStorage.setItem(k, seed[k]); } "
        "} catch (e) {} })();"
    )


# 两张卡片：#2 与 #5（短文本，自动高度不会互相遮挡），两者不相邻，便于验证 next 后高亮清空
SEED_CARDS = [card("c1", 2, 36, 36, 300, 160, 1), card("c2", 5, 352, 262, 300, 160, 2)]
SEED_LINKS = [{"id": "l1", "a": "c1", "b": "c2", "dir": 0}]
SEED_CARD_ONLY = zettel_seed([card("c1", 2, 40, 40, 300, 160, 1)])


# --------------------------------------------------------------------------
# 页面结构 / 布局读取
# --------------------------------------------------------------------------

LAYOUT_JS = r"""
() => {
  const q = (s) => document.querySelector(s);
  const g = (id) => document.getElementById(id);
  const box = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {
      x: +r.x.toFixed(2), y: +r.y.toFixed(2), w: +r.width.toFixed(2), h: +r.height.toFixed(2),
      right: +r.right.toFixed(2), bottom: +r.bottom.toFixed(2),
      display: cs.display, visibility: cs.visibility, position: cs.position
    };
  };
  const vis = (el) => {
    if (!el) return false;
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return cs.display !== 'none' && cs.visibility !== 'hidden' &&
      parseFloat(cs.opacity || '1') > 0.01 && r.width > 0.5 && r.height > 0.5;
  };
  const split = g('ztSplit'), cards = g('cardsPane'), reader = g('readerPane'),
        divider = g('splitDivider'), toggle = g('readerToggle'), frame = g('readerFrame');
  const doc = document.documentElement, body = document.body;
  const sw = Math.max(doc.scrollWidth, body ? body.scrollWidth : 0);
  return {
    vw: window.innerWidth, vh: window.innerHeight,
    docScrollW: doc.scrollWidth, docScrollH: doc.scrollHeight,
    bodyScrollW: body ? body.scrollWidth : null,
    scrollW: sw, hasHScroll: sw > window.innerWidth + 1,
    htmlClass: doc.className, bodyClass: body ? body.className : '',
    split: box(split), cards: box(cards), reader: box(reader), divider: box(divider),
    canvas: box(g('canvas')), ztBar: box(q('.zt-bar')), ztHead: box(q('.zt-head')),
    readerVisible: vis(reader), cardsVisible: vis(cards), dividerVisible: vis(divider),
    readerDisplay: reader ? getComputedStyle(reader).display : null,
    dividerDisplay: divider ? getComputedStyle(divider).display : null,
    cardsDisplay: cards ? getComputedStyle(cards).display : null,
    toggle: toggle ? {
      visible: vis(toggle), expanded: toggle.getAttribute('aria-expanded'),
      text: (toggle.innerText || toggle.textContent || '').trim(),
      box: box(toggle)
    } : null,
    frame: frame ? {
      src: frame.getAttribute('src') || '', dataSrc: frame.getAttribute('data-src') || '',
      box: box(frame), visible: vis(frame)
    } : null
  };
}
"""


def get_layout(page: Any) -> dict:
    return page.evaluate(LAYOUT_JS)


def ratio_x(L: Optional[dict]) -> Optional[float]:
    if not L or not L.get("cards") or not L.get("reader"):
        return None
    a, b = L["cards"]["w"], L["reader"]["w"]
    return b / (a + b) if (a + b) > 0 else None


def ratio_y(L: Optional[dict]) -> Optional[float]:
    if not L or not L.get("cards") or not L.get("reader"):
        return None
    a, b = L["cards"]["h"], L["reader"]["h"]
    return b / (a + b) if (a + b) > 0 else None


def near(a: Optional[float], b: Optional[float], tol: float = 1.0) -> bool:
    return a is not None and b is not None and abs(a - b) <= tol


def box_summary(b: Optional[dict]) -> str:
    if not b:
        return "None"
    return f"x={b['x']:.0f},y={b['y']:.0f},w={b['w']:.0f},h={b['h']:.0f},right={b['right']:.0f},bottom={b['bottom']:.0f}"


def desc_layout(L: Optional[dict]) -> str:
    if not L:
        return "layout=None"
    parts = []
    for k in ("split", "cards", "reader", "divider"):
        b = L.get(k)
        if b:
            parts.append(f"{k}={b['w']:.0f}x{b['h']:.0f}@({b['x']:.0f},{b['y']:.0f})[{b['display']}]")
    t = L.get("toggle")
    if t:
        parts.append(f"toggle(visible={t['visible']}, expanded={t['expanded']}, text='{t['text']}', box={box_summary(t['box'])})")
    return "; ".join(parts)


def rects_overlap(a: Optional[dict], b: Optional[dict], tol: float = 1.0) -> bool:
    if not a or not b:
        return False
    return (min(a["right"], b["right"]) - max(a["x"], b["x"]) > tol) and \
           (min(a["bottom"], b["bottom"]) - max(a["y"], b["y"]) > tol)


def box_ok(b: Optional[dict]) -> bool:
    return bool(b) and b.get("display") != "none" and b.get("visibility") != "hidden" \
        and b.get("w", 0) > 0.5 and b.get("h", 0) > 0.5


def el_box(page: Any, selector: str) -> Optional[dict]:
    return page.evaluate(
        """(sel) => {
          const e = document.querySelector(sel);
          if (!e) return null;
          const r = e.getBoundingClientRect();
          const cs = getComputedStyle(e);
          return {x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1),
                  right: +r.right.toFixed(1), bottom: +r.bottom.toFixed(1),
                  display: cs.display, visibility: cs.visibility, position: cs.position};
        }""",
        selector,
    )


def poll_value(fn: Callable[[], Any], pred: Callable[[Any], Any], timeout: Optional[int] = None,
               page: Any = None, interval: int = 80) -> tuple[bool, Any]:
    """反复取值直到 pred 为真；返回 (是否满足, 最后一次取值)。"""
    timeout = WAIT_MS if timeout is None else timeout
    deadline = time.monotonic() + timeout / 1000.0
    last = None
    while True:
        try:
            last = fn()
        except Exception:
            last = None
        try:
            ok = bool(pred(last))
        except Exception:
            ok = False
        if ok:
            return True, last
        if time.monotonic() >= deadline:
            return False, last
        if page is not None:
            try:
                page.wait_for_timeout(interval)
            except Exception:
                time.sleep(interval / 1000.0)
        else:
            time.sleep(interval / 1000.0)


def wait_js(page: Any, expr: str, timeout: int = 4000) -> bool:
    try:
        page.wait_for_function(expr, timeout=timeout)
        return True
    except Exception:
        return False


def wait_frame_js(fr: Any, expr: str, timeout: int = 4000) -> bool:
    try:
        fr.wait_for_function(expr, timeout=timeout)
        return True
    except Exception:
        return False


def click_el(case: Case, container: Any, selector: str, label: Optional[str] = None, timeout: int = 6000) -> None:
    """点击 container（Page 或 Frame）里的 selector；失败记 FAIL 并中止当前用例。"""
    label = label or f"点击 {selector}"
    try:
        n = container.locator(selector).count()
    except Exception as exc:
        case.must(label, False, f"{selector} 存在且可点击", short(str(exc), 240))
        return
    if n == 0:
        case.must(label, False, f"{selector} 存在且可点击", "元素不存在")
        return
    try:
        container.locator(selector).first.click(timeout=timeout)
    except Exception as exc:
        case.must(label, False, f"{selector} 可点击", short(str(exc), 280))
        return
    return


# --------------------------------------------------------------------------
# 嵌入式阅读 iframe 辅助
# --------------------------------------------------------------------------

class WaitTimeout(Exception):
    pass


def _reader_frames(page: Any) -> list:
    out = []
    for f in page.frames:
        if f == page.main_frame:
            continue
        try:
            if f.is_detached():
                continue
        except Exception:
            continue
        u = f.url or ""
        if "index.html" in u and "embed=1" in u:
            out.append(f)
    return out


def find_reader_frame(page: Any, timeout: Optional[int] = None) -> Any:
    timeout = WAIT_MS if timeout is None else timeout
    deadline = time.monotonic() + timeout / 1000.0
    last = "page.frames 中还没有 index.html?embed=1"
    while True:
        for f in _reader_frames(page):
            try:
                ok = f.evaluate(
                    "() => { const e = document.querySelector('#entryPage .entry-num') || document.querySelector('.entry-num');"
                    " return !!(e && /#\\d+/.test(e.textContent || '')); }"
                )
                if ok:
                    return f
                last = "iframe 已存在但 .entry-num 尚未渲染"
            except Exception as exc:
                last = short(str(exc), 160)
        if time.monotonic() >= deadline:
            urls = []
            for f in page.frames:
                try:
                    urls.append(short(f.url, 90))
                except Exception:
                    pass
            raise WaitTimeout(f"{last}; frames={urls}")
        page.wait_for_timeout(100)


def must_reader(case: Case, page: Any, label: str = "嵌入式阅读窗", timeout: Optional[int] = None) -> Any:
    try:
        fr = find_reader_frame(page, timeout)
    except WaitTimeout as exc:
        case.must(
            f"{label}已加载并显示条目（iframe#readerFrame 指向 index.html?embed=1）",
            False,
            "index.html?embed=1 的 iframe 内出现 .entry-num（含 #entryId）",
            str(exc),
        )
        raise
    case.check(f"{label}已加载并显示条目（iframe#readerFrame 指向 index.html?embed=1）", True)
    return fr


def _read_entry_from_frame(f: Any) -> Optional[int]:
    v = f.evaluate(
        "() => { const e = document.querySelector('#entryPage .entry-num') || document.querySelector('.entry-num');"
        " if (!e) return null; const m = (e.textContent || '').match(/#(\\d+)/); return m ? parseInt(m[1], 10) : null; }"
    )
    return int(v) if v else None


def reader_entry(page: Any, timeout: int = 700) -> Optional[int]:
    deadline = time.monotonic() + timeout / 1000.0
    while True:
        for f in _reader_frames(page):
            try:
                v = _read_entry_from_frame(f)
                if v:
                    return v
            except Exception:
                pass
        if time.monotonic() >= deadline:
            return None
        page.wait_for_timeout(70)


def wait_reader_entry(page: Any, expected: Optional[int] = None, not_equal: Optional[int] = None,
                      timeout: Optional[int] = None) -> Optional[int]:
    timeout = WAIT_MS if timeout is None else timeout
    deadline = time.monotonic() + timeout / 1000.0
    last = None
    while True:
        last = reader_entry(page, timeout=400)
        if last is not None:
            if expected is not None and last == expected:
                return last
            if expected is None and not_equal is not None and last != not_equal:
                return last
            if expected is None and not_equal is None:
                return last
        if time.monotonic() >= deadline:
            return last
        page.wait_for_timeout(80)


def reader_num_text(page: Any) -> str:
    for f in _reader_frames(page):
        try:
            t = f.evaluate(
                "() => { const e = document.querySelector('#entryPage .entry-num') || document.querySelector('.entry-num');"
                " return e ? (e.textContent || '').trim() : ''; }"
            )
            if t:
                return t
        except Exception:
            pass
    return ""


def reader_html_class(page: Any) -> str:
    for f in _reader_frames(page):
        try:
            return f.evaluate("() => document.documentElement.className")
        except Exception:
            pass
    return ""


def frame_entry_rect(fr: Any) -> Optional[dict]:
    try:
        return fr.evaluate(
            "() => { const e = document.querySelector('#entryPage .entry-num') || document.querySelector('.entry-num');"
            " if (!e) return null; const r = e.getBoundingClientRect();"
            " return {top: +r.top.toFixed(1), bottom: +r.bottom.toFixed(1), left: +r.left.toFixed(1), right: +r.right.toFixed(1), vw: innerWidth, vh: innerHeight}; }"
        )
    except Exception:
        return None


def entry_rect_visible(r: Optional[dict]) -> bool:
    return bool(r) and r["bottom"] > 0 and r["top"] < r["vh"] and r["right"] > 0 and r["left"] < r["vw"]


def embed_btn_info(fr: Any) -> Optional[dict]:
    try:
        return fr.evaluate(
            """() => {
              const e = document.querySelector('#embedAddBtn');
              if (!e) return null;
              const r = e.getBoundingClientRect();
              const cs = getComputedStyle(e);
              return {text: (e.innerText || e.textContent || '').trim(),
                      visible: cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 1 && r.height > 1,
                      x: +r.x.toFixed(1), y: +r.y.toFixed(1), right: +r.right.toFixed(1), bottom: +r.bottom.toFixed(1),
                      vw: innerWidth, vh: innerHeight,
                      inViewport: r.x >= -1 && r.y >= -1 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1};
            }"""
        )
    except Exception:
        return None


# --------------------------------------------------------------------------
# 卡片 / 高亮 / 独立阅读页辅助
# --------------------------------------------------------------------------

CARDS_JS = r"""
() => Array.from(document.querySelectorAll('.zc')).map(el => {
  const r = el.getBoundingClientRect();
  const numEl = el.querySelector('.zc-num');
  const m = (numEl ? numEl.textContent : '').match(/#(\d+)/);
  const note = el.querySelector('.zc-note-input');
  return {
    id: el.dataset.id || '',
    entry: m ? parseInt(m[1], 10) : null,
    numText: (numEl ? numEl.textContent : '').trim(),
    classes: el.className || '',
    x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1),
    z: Number(el.style.zIndex || 0),
    left: el.style.left, top: el.style.top,
    note: note ? note.value : null,
    noteOpen: el.classList.contains('note-open')
  };
})
"""


def cards(page: Any) -> list:
    return page.evaluate(CARDS_JS)


def reading_state(page: Any) -> list:
    return sorted(c["entry"] for c in cards(page) if c["entry"] is not None and "reading" in c["classes"].split())


def expected_reading(page: Any, entry: Optional[int]) -> list:
    ents = {c["entry"] for c in cards(page) if c["entry"] is not None}
    return [entry] if (entry is not None and entry in ents) else []


def wait_reading(page: Any, expected_entries: list, timeout: int = 4000) -> tuple[bool, Any]:
    expected_entries = sorted(expected_entries)
    return poll_value(lambda: reading_state(page), lambda s: s == expected_entries, timeout=timeout, page=page)


def card_by_entry(page: Any, entry: Optional[int]) -> Optional[dict]:
    for c in cards(page):
        if c["entry"] == entry:
            return c
    return None


def click_card_body(case: Case, page: Any, data_id: str, label: Optional[str] = None) -> None:
    sel = f'.zc[data-id="{data_id}"] .zc-body'
    click_el(case, page, sel, label or f"点击卡片 {data_id} 的正文（选中卡片）")


def standalone_entry(page: Any, timeout: int = 700) -> Optional[int]:
    deadline = time.monotonic() + timeout / 1000.0
    while True:
        try:
            v = page.evaluate(
                "() => { const e = document.querySelector('#entryPage .entry-num') || document.querySelector('.entry-num');"
                " if (!e) return null; const m = (e.textContent || '').match(/#(\\d+)/); return m ? parseInt(m[1], 10) : null; }"
            )
            if v:
                return int(v)
        except Exception:
            pass
        if time.monotonic() >= deadline:
            return None
        page.wait_for_timeout(70)


def wait_standalone_entry(page: Any, expected: Optional[int] = None, not_equal: Optional[int] = None,
                         timeout: Optional[int] = None) -> Optional[int]:
    timeout = WAIT_MS if timeout is None else timeout
    deadline = time.monotonic() + timeout / 1000.0
    last = None
    while True:
        last = standalone_entry(page, timeout=400)
        if last is not None:
            if expected is not None and last == expected:
                return last
            if expected is None and not_equal is not None and last != not_equal:
                return last
            if expected is None and not_equal is None:
                return last
        if time.monotonic() >= deadline:
            return last
        page.wait_for_timeout(80)


def must_standalone(case: Case, page: Any, label: str = "index.html 独立阅读页") -> int:
    ok, v = poll_value(lambda: standalone_entry(page, timeout=300), lambda x: x is not None, timeout=WAIT_MS, page=page)
    case.must(f"{label}已加载并显示条目", ok, "存在 .entry-num（#id）", f"entry={v}")
    return int(v)


# ==========================================================================
# 用例
# ==========================================================================

@test("structure.desktop", viewport=VIEW_DESKTOP, title="DOM 结构：#ztSplit 三子元素、旧元素保留、iframe 嵌入")
def test_structure(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    page.wait_for_timeout(250)
    dom = page.evaluate(
        r"""() => {
          const q = (s) => document.querySelector(s);
          const split = q('#ztSplit');
          const kids = split ? Array.from(split.children) : [];
          const pane = q('#cardsPane'), rd = q('#readerPane'), dv = q('#splitDivider'), frame = q('#readerFrame');
          const inPane = (el) => !!(pane && el && pane.contains(el));
          const t = q('#readerToggle');
          return {
            splitExists: !!split,
            splitClass: split ? split.classList.contains('zt-split') : false,
            kids: kids.map(k => ({tag: k.tagName, id: k.id, cls: typeof k.className === 'string' ? k.className : ''})),
            cardsClass: !!(pane && pane.classList.contains('zt-pane-cards')),
            readerClass: !!(rd && rd.classList.contains('zt-pane-reader')),
            dividerRole: dv ? dv.getAttribute('role') : null,
            dividerParentIsSplit: !!(split && dv && dv.parentElement === split),
            frameInReader: !!(frame && rd && rd.contains(frame)),
            frameSrc: frame ? (frame.getAttribute('src') || '') : '',
            frameDataSrc: frame ? (frame.getAttribute('data-src') || '') : '',
            legacy: {head: !!q('.zt-head'), canvas: !!q('#canvas'), addBtn: !!q('#addBtn'), picker: !!q('#picker'),
                     settings: !!q('#settings'), undo: !!q('#undoBtn'), importBtn: !!q('#importBtn'),
                     exportBtn: !!q('#exportBtn'), setBtn: !!q('#setBtn'), ztStat: !!q('#ztStat')},
            headInCards: inPane(q('.zt-head')), canvasInCards: inPane(q('#canvas')),
            addBtnInCards: inPane(q('#addBtn')), ztBarInCards: inPane(q('.zt-bar')),
            toggle: t ? {inHead: !!(q('.zt-head') && q('.zt-head').contains(t)),
                         expanded: t.getAttribute('aria-expanded'),
                         text: (t.innerText || '').trim(),
                         visible: !!(t.getBoundingClientRect().width > 0 && t.getBoundingClientRect().height > 0)} : null
          };
        }"""
    )
    case.must("#ztSplit.zt-split 存在", dom["splitExists"] and dom["splitClass"], "存在 #ztSplit 且带 .zt-split", f"exists={dom['splitExists']} class={dom['splitClass']}")
    ids = [k["id"] for k in dom["kids"]]
    cls = [k["cls"] for k in dom["kids"]]
    case.must("#ztSplit 的直接子元素恰为 #cardsPane → #splitDivider → #readerPane（三个）",
              ids == ["cardsPane", "splitDivider", "readerPane"],
              "['cardsPane', 'splitDivider', 'readerPane']",
              " -> ".join(f"{k['tag']}#{k['id']}.{k['cls']}" for k in dom["kids"]) or "无子元素")
    case.must("#cardsPane 带 .zt-pane-cards，且是 section", dom["cardsClass"], ".zt-pane-cards", str(dom["cardsClass"]))
    case.must("#readerPane 带 .zt-pane-reader", dom["readerClass"], ".zt-pane-reader", str(dom["readerClass"]))
    case.must("#splitDivider 带 role=separator 且是 #ztSplit 的直接子元素", dom["dividerRole"] == "separator" and dom["dividerParentIsSplit"], "role=separator, parent=#ztSplit", f"role={dom['dividerRole']}, parentIsSplit={dom['dividerParentIsSplit']}")
    case.must("#readerFrame iframe 位于 #readerPane 内", dom["frameInReader"], "#readerPane contains iframe#readerFrame", str(dom["frameInReader"]))
    src_ok = ("index.html" in (dom["frameSrc"] or "") and "embed=1" in (dom["frameSrc"] or "")) or \
             ("index.html" in (dom["frameDataSrc"] or "") and "embed=1" in (dom["frameDataSrc"] or ""))
    case.must("readerFrame 指向 index.html?embed=1（src 或 data-src）", src_ok, "index.html?embed=1",
              f"src='{dom['frameSrc']}' data-src='{dom['frameDataSrc']}'")
    legacy_bad = [k for k, v in dom["legacy"].items() if not v]
    case.must("旧元素仍在：#zt-head / #canvas / #addBtn / #picker / #settings / 工具栏 / #ztStat 等",
              not legacy_bad, "全部存在", f"缺失: {legacy_bad}")
    in_bad = [k for k in ("headInCards", "canvasInCards", "addBtnInCards", "ztBarInCards") if not dom[k]]
    case.must("页头、画布、添加按钮、底部工具条都归入 #cardsPane", not in_bad, "全部在 #cardsPane 内", f"不在: {in_bad}")
    t = dom["toggle"]
    case.must("#readerToggle 在 .zt-head 内、可见、初始 aria-expanded=true、文案含「收起阅读」",
              t and t["inHead"] and t["visible"] and t["expanded"] == "true" and "收起阅读" in t["text"],
              "inHead, visible, aria-expanded=true, 含 收起阅读", str(t))
    fr = must_reader(case, page, "嵌入式阅读窗")
    cls_frame = fr.evaluate("() => document.documentElement.className")
    case.must("嵌入阅读 iframe 的 html 带 embed 类", "embed" in (cls_frame or "").split(), "html.embed", f"iframe html.className='{cls_frame}'")
    case.must("嵌入 iframe 的 URL 含 index.html 与 embed=1", "index.html" in fr.url and "embed=1" in fr.url, "index.html?embed=1", fr.url)


@test("layout.desktop", viewport=VIEW_DESKTOP, title="1280×800：左右并排、默认阅读占比约 46%、无溢出")
def test_layout_desktop(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    must_reader(case, page, "嵌入式阅读窗")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["cardsVisible"] and L["readerVisible"] and L["dividerVisible"],
                         timeout=5000, page=page)
    case.must("首次打开：卡片窗、分隔条、阅读窗同时可见（默认展开）", ok, "三者可见", desc_layout(lay))
    t = lay["toggle"]
    case.must("fresh localStorage 默认阅读窗展开：aria-expanded=true 且文案含「收起阅读」",
              t and t["expanded"] == "true" and "收起阅读" in t["text"], "aria-expanded=true, 含 收起阅读", str(t))
    c, r, d = lay["cards"], lay["reader"], lay["divider"]
    case.must("卡片窗在左、阅读窗在右（cards.right <= reader.left）", c["right"] <= r["x"] + 1.0,
              "cards.right <= reader.left", f"cards.right={c['right']:.1f}, reader.left={r['x']:.1f}")
    case.must("分隔条位于两窗之间（cards.right <= divider.left 且 divider.right <= reader.left）",
              c["right"] <= d["x"] + 1.0 and d["right"] <= r["x"] + 1.0,
              "divider 在两窗之间", f"cards.right={c['right']:.1f}, divider=[{d['x']:.1f},{d['right']:.1f}], reader.left={r['x']:.1f}")
    case.must("两窗顶部、底部对齐且与分隔条等高",
              abs(c["y"] - r["y"]) <= 1.5 and abs(c["bottom"] - r["bottom"]) <= 1.5 and abs(d["h"] - r["h"]) <= 1.5,
              "top/bottom 对齐, divider.h≈reader.h", f"cards.y={c['y']}, reader.y={r['y']}, cards.bottom={c['bottom']}, reader.bottom={r['bottom']}, divider.h={d['h']}")
    case.must("#ztSplit 铺满 1280×800 视口（无横向/纵向溢出）",
              near(lay["split"]["w"], lay["vw"], 1.5) and near(lay["split"]["h"], lay["vh"], 1.5),
              "split ≈ 1280x800", f"split={lay['split']['w']}x{lay['split']['h']}, viewport={lay['vw']}x{lay['vh']}")
    case.must("卡片窗与阅读窗都有足够宽度（cards>=560, reader>=450）",
              c["w"] >= 560 and r["w"] >= 450, "cards>=560 且 reader>=450", f"cards.w={c['w']:.1f}, reader.w={r['w']:.1f}")
    rx = ratio_x(lay)
    case.must("默认阅读占比约为可用主轴的 46%（0.42–0.50）",
              rx is not None and RATIO_LO <= rx <= RATIO_HI, "0.42..0.50",
              f"{rx:.3f}" if rx is not None else "n/a")
    fb = lay["frame"]["box"] if lay.get("frame") else None
    case.must("阅读 iframe 铺满阅读窗（宽高与 #readerPane 一致）",
              fb and near(fb["w"], r["w"], 1.5) and near(fb["h"], r["h"], 1.5),
              "iframe.w≈reader.w, iframe.h≈reader.h", f"iframe={box_summary(fb)}, reader={box_summary(r)}")
    case.must("页面无横向溢出（scrollWidth <= 1281）",
              not lay["hasHScroll"] and lay["docScrollW"] <= lay["vw"] + 1,
              "scrollWidth <= 1281", f"scrollWidth={lay['docScrollW']}, bodyScrollWidth={lay['bodyScrollW']}")
    case.must("画布与底部工具条仍完整位于卡片窗内（不越过 reader.left）",
              lay["canvas"] and lay["ztBar"] and lay["canvas"]["right"] <= c["right"] + 1.0 and lay["ztBar"]["right"] <= c["right"] + 1.0,
              "canvas.right/ztBar.right <= cards.right",
              f"canvas.right={lay['canvas']['right'] if lay['canvas'] else None}, ztBar.right={lay['ztBar']['right'] if lay['ztBar'] else None}, cards.right={c['right']}")
    ses.shot("default-1280x800")


@test("layout.landscape", viewport=VIEW_LANDSCAPE, title="844×390 横屏宽视口：左右并排、默认约 46%")
def test_layout_landscape(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    fr = must_reader(case, page, "嵌入式阅读窗")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["cardsVisible"] and L["readerVisible"] and L["dividerVisible"],
                         timeout=5000, page=page)
    case.must("844×390 横屏下两窗与分隔条同时可见", ok, "三者可见", desc_layout(lay))
    c, r, d = lay["cards"], lay["reader"], lay["divider"]
    case.must("844×390（>=600 且 landscape）采用左右并排：cards.right <= reader.left",
              c["right"] <= r["x"] + 1.0, "cards.right <= reader.left",
              f"cards.right={c['right']:.1f}, reader.left={r['x']:.1f}")
    case.must("横屏两窗都保有可用高度（>=300px）", c["h"] >= 300 and r["h"] >= 300, "cards.h>=300 且 reader.h>=300", f"cards.h={c['h']:.1f}, reader.h={r['h']:.1f}")
    rx = ratio_x(lay)
    case.must("横屏默认阅读占比约 46%（0.42–0.50）", rx is not None and RATIO_LO <= rx <= RATIO_HI, "0.42..0.50", f"{rx:.3f}" if rx is not None else "n/a")
    case.must("横屏无横向溢出", not lay["hasHScroll"] and lay["docScrollW"] <= lay["vw"] + 1, "scrollWidth<=845", f"scrollWidth={lay['docScrollW']}, vw={lay['vw']}")
    er = frame_entry_rect(fr)
    case.must("横屏 iframe 内 .entry-num 至少部分落在 iframe 可视区", entry_rect_visible(er), "entry-num 与 iframe 视口有交集", str(er))
    b = el_box(page, "#readerToggle")
    case.must("横屏 #readerToggle 可见且完整位于视口内", box_ok(b) and b["x"] >= -1 and b["right"] <= lay["vw"] + 1, "toggle 在视口内", str(b))
    ses.shot("default-844x390")


@test("layout.mobile", viewport=VIEW_MOBILE, title="390×844 竖屏：上下堆叠、无横向溢出、默认约 46%、头部可用")
def test_layout_mobile(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    fr = must_reader(case, page, "嵌入式阅读窗")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["cardsVisible"] and L["readerVisible"] and L["dividerVisible"],
                         timeout=5000, page=page)
    case.must("390×844 竖屏下两窗与分隔条同时可见", ok, "三者可见", desc_layout(lay))
    c, r, d = lay["cards"], lay["reader"], lay["divider"]
    case.must("采用上下堆叠：卡片在上、阅读在下（cards.bottom <= reader.top）",
              c["bottom"] <= r["y"] + 1.0, "cards.bottom <= reader.top",
              f"cards.bottom={c['bottom']:.1f}, reader.top={r['y']:.1f}")
    case.must("横条分隔条位于两窗之间（cards.bottom <= divider.top 且 divider.bottom <= reader.top）",
              c["bottom"] <= d["y"] + 1.0 and d["bottom"] <= r["y"] + 1.0,
              "divider 在两窗之间", f"cards.bottom={c['bottom']:.1f}, divider=[{d['y']:.1f},{d['bottom']:.1f}], reader.top={r['y']:.1f}")
    case.must("两窗宽度铺满 390px 视口且都完整落在横向视口内",
              near(c["w"], lay["vw"], 1.5) and near(r["w"], lay["vw"], 1.5) and c["x"] >= -1 and r["right"] <= lay["vw"] + 1,
              "cards.w≈reader.w≈390, 0<=x, right<=390", f"cards={box_summary(c)}, reader={box_summary(r)}")
    case.must("390px 下页面无横向溢出（scrollWidth <= 391）", not lay["hasHScroll"] and lay["docScrollW"] <= lay["vw"] + 1,
              "scrollWidth<=391", f"scrollWidth={lay['docScrollW']}, bodyScrollWidth={lay['bodyScrollW']}")
    case.must("竖屏两窗都有可用高度（cards>=250, reader>=250）", c["h"] >= 250 and r["h"] >= 250, "cards.h>=250 且 reader.h>=250", f"cards.h={c['h']:.1f}, reader.h={r['h']:.1f}")
    ry = ratio_y(lay)
    case.must("竖屏默认阅读占比约为可用主轴的 46%（0.42–0.50）", ry is not None and RATIO_LO <= ry <= RATIO_HI, "0.42..0.50", f"{ry:.3f}" if ry is not None else "n/a")
    fb = lay["frame"]["box"] if lay.get("frame") else None
    case.must("移动端阅读 iframe 铺满阅读窗（宽高一致）", fb and near(fb["w"], r["w"], 2.0) and near(fb["h"], r["h"], 2.0),
              "iframe.w≈reader.w, iframe.h≈reader.h", f"iframe={box_summary(fb)}, reader={box_summary(r)}")
    tb = el_box(page, "#readerToggle")
    sb = el_box(page, "#setBtn")
    case.must("390px 下 #readerToggle 可见且完整落在视口内", box_ok(tb) and tb["x"] >= -1 and tb["right"] <= lay["vw"] + 1, "toggle 在视口内", f"toggle={tb}, vw={lay['vw']}")
    case.must("390px 下 #setBtn 可见且完整落在视口内", box_ok(sb) and sb["x"] >= -1 and sb["right"] <= lay["vw"] + 1, "setBtn 在视口内", f"setBtn={sb}, vw={lay['vw']}")
    ab = el_box(page, "#addBtn")
    bar = lay["ztBar"]
    case.must("390px 下底部工具条（含 #addBtn）完整落在视口内、未被挤出",
              box_ok(ab) and ab["x"] >= -1 and ab["right"] <= lay["vw"] + 1 and bar and bar["bottom"] <= lay["vh"] + 1 and bar["bottom"] >= 0,
              "addBtn 在视口内, 工具条 bottom<=vh", f"addBtn={ab}, ztBar={box_summary(bar)}, vh={lay['vh']}")
    er = frame_entry_rect(fr)
    case.must("竖屏 iframe 内 .entry-num 至少部分落在 iframe 可视区", entry_rect_visible(er), "entry-num 与 iframe 视口有交集", str(er))
    ses.shot("default-390x844")


@test("toggle.desktop", viewport=VIEW_DESKTOP, title="收起/展开阅读：aria、文案、卡片窗占满、恢复并排")
def test_toggle_desktop(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    must_reader(case, page, "嵌入式阅读窗")
    lay = get_layout(page)
    t = lay["toggle"]
    case.must("初始：aria-expanded=true，文案含「收起阅读」", t and t["expanded"] == "true" and "收起阅读" in t["text"], "true / 收起阅读", str(t))
    click_el(case, page, "#readerToggle", "点击 #readerToggle 收起阅读窗")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and (not L["readerVisible"]) and L["readerDisplay"] == "none" and L["dividerDisplay"] == "none",
                         timeout=3500, page=page)
    case.must("收起后 #readerPane 与 #splitDivider 均为 display:none 且不可见", ok, "reader/divider display:none",
              desc_layout(lay))
    t = lay["toggle"] if lay else None
    case.must("收起后 aria-expanded=false", t and t["expanded"] == "false", "aria-expanded=false", str(t))
    case.must("收起后按钮文案切换为「展开阅读」（不再含 收起阅读）",
              t and "展开阅读" in t["text"] and "收起阅读" not in t["text"], "含 展开阅读", t["text"] if t else "None")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["cards"] and L["split"] and abs(L["cards"]["w"] - L["split"]["w"]) <= 2.0 and abs(L["cards"]["h"] - L["split"]["h"]) <= 2.0,
                         timeout=3000, page=page)
    case.must("收起后 #cardsPane 铺满整个 #ztSplit 的宽与高", ok, "cards.w≈split.w 且 cards.h≈split.h",
              f"cards={box_summary(lay['cards']) if lay else None}, split={box_summary(lay['split']) if lay else None}")
    case.must("收起后 #ztSplit 仍铺满视口、卡片窗贴住左上、无横向溢出",
              lay and near(lay["split"]["w"], lay["vw"], 1.5) and near(lay["split"]["h"], lay["vh"], 1.5)
              and lay["cards"]["x"] <= 1.0 and lay["cards"]["y"] <= 1.0 and not lay["hasHScroll"],
              "split≈viewport, cards 贴左上, 无溢出", desc_layout(lay))
    ses.shot("collapsed-1280x800")
    click_el(case, page, "#readerToggle", "再次点击 #readerToggle 展开阅读窗")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["readerVisible"] and L["dividerVisible"] and L["cardsVisible"],
                         timeout=3500, page=page)
    case.must("再次点击后阅读窗与分隔条恢复可见", ok, "reader/divider 可见", desc_layout(lay))
    t = lay["toggle"] if lay else None
    case.must("展开后 aria-expanded=true，文案恢复「收起阅读」", t and t["expanded"] == "true" and "收起阅读" in t["text"], "true / 收起阅读", str(t))
    rx = ratio_x(lay)
    case.must("展开后恢复左右并排（cards.right <= reader.left）且阅读占比仍约 46%",
              lay and lay["cards"]["right"] <= lay["reader"]["x"] + 1.0 and rx is not None and RATIO_LO <= rx <= RATIO_HI,
              "并排, 0.42..0.50", f"cards.right={lay['cards']['right'] if lay else None}, reader.left={lay['reader']['x'] if lay else None}, ratio={rx}")
    must_reader(case, page, "重新展开后的嵌入式阅读窗")
    ses.shot("expanded-1280x800")


@test("toggle.persist", viewport=VIEW_DESKTOP, title="收起状态跨刷新持久化；折叠/展开不丢 iframe 状态")
def test_toggle_persist(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    fr = must_reader(case, page, "嵌入式阅读窗")
    r0 = reader_entry(page)
    case.must("初始阅读条目有效", r0 is not None, "entry id", str(r0))
    click_el(case, fr, "#nextBtn", "iframe 内点击 #nextBtn 翻页")
    n = wait_reader_entry(page, not_equal=r0, timeout=5000)
    case.must("点击 #nextBtn 后阅读条目变化（得到非初始条目 n）", n is not None and n != r0, f"!= #{r0}", f"#{n}")
    page.evaluate("() => { window.__splitTestOrigFrame = document.querySelector('#readerFrame'); }")
    # 折叠
    click_el(case, page, "#readerToggle", "点击 #readerToggle 收起")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and not L["readerVisible"] and L["dividerDisplay"] == "none", timeout=3000, page=page)
    case.must("收起后阅读窗不可见（display:none）", ok, "reader display:none", desc_layout(lay))
    # 不刷新直接展开：iframe 状态（条目 + 同一元素）应保留
    click_el(case, page, "#readerToggle", "点击 #readerToggle 重新展开")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and L["readerVisible"] and L["dividerVisible"], timeout=3500, page=page)
    case.must("重新展开后阅读窗与分隔条可见", ok, "reader/divider 可见", desc_layout(lay))
    same = page.evaluate("() => document.querySelector('#readerFrame') === window.__splitTestOrigFrame")
    case.check("收起/展开后仍是同一个 iframe DOM 节点（未销毁重建）", same, "同一 DOM 节点", "false" if not same else "")
    got = wait_reader_entry(page, expected=n, timeout=4500)
    case.must("收起/展开后阅读器仍停在原条目（不丢 iframe 状态）", got == n, f"#{n}", f"#{got}")
    # 再次收起并刷新
    click_el(case, page, "#readerToggle", "再次收起阅读窗后准备刷新")
    poll_value(lambda: get_layout(page), lambda L: L and not L["readerVisible"] and L["dividerDisplay"] == "none", timeout=3000, page=page)
    page.reload(wait_until="domcontentloaded")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["toggle"] is not None and L["readerDisplay"] == "none" and L["toggle"]["expanded"] == "false",
                         timeout=WAIT_MS, page=page)
    case.must("刷新后仍保持收起：readerPane display:none 且 aria-expanded=false", ok, "收起状态持久化", desc_layout(lay))
    case.must("刷新后收起态：divider display:none 且文案含「展开阅读」",
              lay and lay["dividerDisplay"] == "none" and lay["toggle"] and "展开阅读" in lay["toggle"]["text"],
              "divider none, 含 展开阅读", desc_layout(lay))
    case.must("刷新后收起态：#cardsPane 铺满 #ztSplit（宽高）",
              lay and abs(lay["cards"]["w"] - lay["split"]["w"]) <= 2.0 and abs(lay["cards"]["h"] - lay["split"]["h"]) <= 2.0,
              "cards.w≈split.w 且 cards.h≈split.h", f"cards={box_summary(lay['cards']) if lay else None}, split={box_summary(lay['split']) if lay else None}")
    # 刷新后展开
    click_el(case, page, "#readerToggle", "刷新后点击 #readerToggle 展开")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["readerVisible"] and L["dividerVisible"] and L["toggle"] and L["toggle"]["expanded"] == "true",
                         timeout=3500, page=page)
    case.must("刷新后点击展开：阅读窗/分隔条出现、aria-expanded=true、文案含「收起阅读」",
              ok and lay and "收起阅读" in (lay["toggle"]["text"] or ""), "可见 + true + 收起阅读", desc_layout(lay))
    must_reader(case, page, "刷新后展开的嵌入式阅读窗")
    # 展开状态再刷新
    page.reload(wait_until="domcontentloaded")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["toggle"] is not None and L["readerVisible"] and L["toggle"]["expanded"] == "true",
                         timeout=WAIT_MS, page=page)
    case.must("再次刷新后保持展开：readerPane 可见且 aria-expanded=true", ok, "展开状态持久化", desc_layout(lay))
    must_reader(case, page, "再次刷新后的嵌入式阅读窗")


@test("divider.desktop", viewport=VIEW_DESKTOP, title="桌面分隔条：拖拽调整 / 比例持久化 / 双击复位 / 夹取边界")
def test_divider_desktop(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    must_reader(case, page, "嵌入式阅读窗")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and L["cardsVisible"] and L["readerVisible"] and L["dividerVisible"], timeout=4000, page=page)
    case.must("初始：两窗与分隔条可见", ok, "可见", desc_layout(lay))
    r0 = ratio_x(lay)
    w0 = lay["reader"]["w"]
    cw0 = lay["cards"]["w"]
    case.must("初始阅读占比约 46%", r0 is not None and RATIO_LO <= r0 <= RATIO_HI, "0.42..0.50", f"{r0}")
    case.must("1280 宽下默认阅读窗宽约 588.8px（46% × 1280，含 24px 分隔条之外的整轴百分比）",
              abs(w0 - 588.8) <= 2.5, "588.8 ± 2.5", f"{w0:.1f}")

    def drag_divider(dx: float, dy: float, steps: int = 12) -> None:
        L = get_layout(page)
        d = L["divider"]
        cx = d["x"] + d["w"] / 2.0
        cy = d["y"] + d["h"] / 2.0
        page.mouse.move(cx, cy)
        page.wait_for_timeout(70)
        page.mouse.down()
        page.wait_for_timeout(70)
        page.mouse.move(cx + dx, cy + dy, steps=steps)
        page.wait_for_timeout(90)
        page.mouse.up()
        page.wait_for_timeout(320)

    # 1) 向右拖 160px：阅读窗变窄
    drag_divider(160, 0)
    lay = get_layout(page)
    r1 = ratio_x(lay)
    w1 = lay["reader"]["w"]
    case.must("向右拖动分隔条 160px 后阅读窗变窄（宽度至少减少 100px）",
              w1 <= w0 - 100, f"reader.w <= {w0 - 100:.0f}", f"before={w0:.1f}, after={w1:.1f}")
    case.must("拖动后阅读占比明显下降（至少 0.06）", r1 is not None and r0 is not None and r0 - r1 >= 0.06, f"ratio <= {r0 - 0.06:.3f}", f"before={r0:.3f}, after={r1 if r1 is None else round(r1, 3)}")
    case.must("拖动后两窗仍相邻、都在视口内且无溢出",
              lay["cards"]["right"] <= lay["reader"]["x"] + 1.5 and lay["cards"]["x"] >= -1 and lay["reader"]["right"] <= lay["vw"] + 1.5 and not lay["hasHScroll"],
              "相邻, 无溢出", desc_layout(lay) + f"; scrollW={lay['docScrollW']}")
    # 2) 刷新后比例持久化
    page.reload(wait_until="domcontentloaded")
    must_reader(case, page, "刷新后的嵌入式阅读窗")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and ratio_x(L) is not None and abs(ratio_x(L) - r1) <= 0.015 and L["cardsVisible"] and L["dividerVisible"],
                         timeout=4500, page=page)
    r1b = ratio_x(lay)
    case.must("刷新后拖动后的阅读占比仍保持（±0.015）", ok, f"~{r1:.3f}", f"{r1b if r1b is None else round(r1b, 3)}")
    case.must("刷新后阅读窗宽度保持（±10px）", lay and abs(lay["reader"]["w"] - w1) <= 10, f"~{w1:.0f}px", f"{lay['reader']['w'] if lay else None}")
    # 3) 双击复位到默认 46%
    d = get_layout(page)["divider"]
    page.mouse.dblclick(d["x"] + d["w"] / 2.0, d["y"] + d["h"] / 2.0)
    page.wait_for_timeout(380)
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and ratio_x(L) is not None and abs(ratio_x(L) - r0) <= 0.02 and L["dividerVisible"],
                         timeout=3000, page=page)
    r2 = ratio_x(lay)
    case.must("双击分隔条复位到默认占比（与初始相差 <= 0.02）", ok, f"~{r0:.3f}", f"{r2 if r2 is None else round(r2, 3)}")
    case.must("双击复位后阅读窗宽约 588.8px 且两窗宽度回到初始（±8px）",
              lay and abs(lay["reader"]["w"] - 588.8) <= 2.5 and abs(lay["reader"]["w"] - w0) <= 8 and abs(lay["cards"]["w"] - cw0) <= 8,
              f"reader≈588.8 且 ~{w0:.0f}, cards~{cw0:.0f}", f"reader={lay['reader']['w'] if lay else None}, cards={lay['cards']['w'] if lay else None}")
    page.reload(wait_until="domcontentloaded")
    must_reader(case, page, "复位后刷新得到的嵌入式阅读窗")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and ratio_x(L) is not None and abs(ratio_x(L) - r0) <= 0.02, timeout=4500, page=page)
    r2b = ratio_x(lay)
    case.must("双击复位后的占比在刷新后仍保持默认（±0.02）", ok, f"~{r0:.3f}", f"{r2b if r2b is None else round(r2b, 3)}")
    # 4) 夹取：拖到最左（阅读窗最大）/ 最右（阅读窗最小）。契约：宽屏卡片窗 >=340px、阅读窗 >=300px。
    for direction, dx in (("最左", -3000), ("最右", 3000)):
        L = get_layout(page)
        d = L["divider"]
        drag_divider(dx, 0, steps=10)
        L = get_layout(page)
        av = L["split"]["w"] - (L["divider"]["w"] if L["divider"] else 24)
        cw, rw = L["cards"]["w"], L["reader"]["w"]
        if direction == "最左":
            case.must("分隔条拖到最左后被夹取：卡片窗宽约 340px（不小于 340），阅读窗 ≈ 可用宽 - 340",
                      cw >= 339 and abs(cw - 340) <= 2.0 and abs(rw - (av - 340)) <= 3.0,
                      "cards.w≈340, reader.w≈available-340",
                      f"cards.w={cw:.1f}, reader.w={rw:.1f}, available={av:.1f}")
        else:
            case.must("分隔条拖到最右后被夹取：阅读窗宽约 300px（不小于 300），卡片窗 ≈ 可用宽 - 300",
                      rw >= 299 and abs(rw - 300) <= 2.0 and abs(cw - (av - 300)) <= 3.0,
                      "reader.w≈300, cards.w≈available-300",
                      f"cards.w={cw:.1f}, reader.w={rw:.1f}, available={av:.1f}")
        case.must(f"分隔条拖到{direction}后两窗仍在视口内、紧邻、无横向溢出",
                  cw >= 80 and rw >= 80 and cw + rw <= av + 4 and L["cards"]["x"] >= -1 and L["cards"]["right"] <= L["reader"]["x"] + 1.5 and L["reader"]["right"] <= L["vw"] + 1.5 and not L["hasHScroll"] and L["cardsVisible"] and L["readerVisible"],
                  "相邻, 在视口内, 无溢出, 两窗可见",
                  f"cards={box_summary(L['cards'])}, reader={box_summary(L['reader'])}, scrollW={L['docScrollW']}")
        tb = el_box(page, "#readerToggle")
        case.check(f"分隔条拖到{direction}后 #readerToggle 仍完整可见（窄卡片窗下不溢出）",
                   box_ok(tb) and tb["x"] >= -1 and tb["right"] <= L["vw"] + 1,
                   "toggle 可见且 right<=vw", f"toggle={tb}, vw={L['vw']}")
        if direction == "最左":
            # 卡片窗被夹到最窄（340px）时，底部 6 个控件不能被压扁/裁出卡片窗；允许换行
            bar = page.evaluate(
                """() => {
                  const pane = document.getElementById('cardsPane').getBoundingClientRect();
                  const bar = document.querySelector('.zt-bar').getBoundingClientRect();
                  const kids = ['addBtn', 'undoBtn', 'dirBtn', 'fitBtn', 'importBtn', 'exportBtn'].map(id => {
                    const e = document.getElementById(id); const r = e.getBoundingClientRect();
                    return {id, x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1), right: +r.right.toFixed(1), bottom: +r.bottom.toFixed(1)};
                  });
                  return {pane: {x: +pane.x.toFixed(1), right: +pane.right.toFixed(1), bottom: +pane.bottom.toFixed(1)},
                          bar: {x: +bar.x.toFixed(1), y: +bar.y.toFixed(1), w: +bar.width.toFixed(1), h: +bar.height.toFixed(1), right: +bar.right.toFixed(1), bottom: +bar.bottom.toFixed(1)},
                          kids};
                }"""
            )
            kids = bar["kids"]
            bad = [k["id"] for k in kids if not (k["w"] > 20 and k["h"] >= 30 and k["x"] >= bar["pane"]["x"] - 1 and k["right"] <= bar["pane"]["right"] + 1 and k["y"] >= bar["bar"]["y"] - 1 and k["bottom"] <= bar["pane"]["bottom"] + 1)]
            case.must("最左夹取（卡片窗 340px）后底部工具条 6 个控件全部完整落在卡片窗内、未被压扁或裁切",
                      not bad and bar["bar"]["bottom"] <= bar["pane"]["bottom"] + 1 and bar["bar"]["right"] <= bar["pane"]["right"] + 1,
                      "全部控件 w>20,h>=30 且位于 cardsPane 内", f"越界/被裁: {bad}; bar={bar['bar']}, kids={kids}")
            rows_by_y: dict = {}
            for k in kids:
                rows_by_y.setdefault(round(k["y"] / 6.0), []).append(k)
            overlaps = []
            for row in rows_by_y.values():
                row.sort(key=lambda k: k["x"])
                for a, b in zip(row, row[1:]):
                    if b["x"] < a["right"] - 1:
                        overlaps.append((a["id"], b["id"]))
            case.check("最左夹取后底部工具条控件互不重叠（换行或单行均可）", not overlaps, "无重叠", str(overlaps))


@test("divider.mobile", viewport=VIEW_MOBILE, title="390×844 竖屏分隔条：上下拖拽调整 / 双击复位")
def test_divider_mobile(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    must_reader(case, page, "嵌入式阅读窗")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and L["cardsVisible"] and L["readerVisible"] and L["dividerVisible"], timeout=4500, page=page)
    case.must("初始：两窗与分隔条可见", ok, "可见", desc_layout(lay))
    r0 = ratio_y(lay)
    rh0 = lay["reader"]["h"]
    ch0 = lay["cards"]["h"]
    case.must("竖屏初始阅读占比约 46%（0.42–0.50）", r0 is not None and RATIO_LO <= r0 <= RATIO_HI, "0.42..0.50", f"{r0}")
    d = lay["divider"]
    cx = d["x"] + d["w"] / 2.0
    cy = d["y"] + d["h"] / 2.0
    page.mouse.move(cx, cy)
    page.wait_for_timeout(70)
    page.mouse.down()
    page.wait_for_timeout(70)
    page.mouse.move(cx, cy - 100, steps=12)
    page.wait_for_timeout(90)
    page.mouse.up()
    page.wait_for_timeout(350)
    lay2 = get_layout(page)
    r1 = ratio_y(lay2)
    case.must("向上拖动分隔条 100px 后阅读窗变高（高度至少 +40px）", lay2["reader"]["h"] >= rh0 + 40, f"reader.h >= {rh0 + 40:.0f}", f"before={rh0:.1f}, after={lay2['reader']['h']:.1f}")
    case.must("竖屏拖动后阅读占比上升（至少 0.04）", r1 is not None and r0 is not None and r1 - r0 >= 0.04, f"ratio >= {r0 + 0.04:.3f}", f"before={r0:.3f}, after={r1 if r1 is None else round(r1, 3)}")
    case.must("竖屏拖动后卡片窗变矮、两窗仍可见、无横向溢出",
              lay2["cards"]["h"] <= ch0 - 40 and lay2["cardsVisible"] and lay2["readerVisible"] and not lay2["hasHScroll"],
              f"cards.h <= {ch0 - 40:.0f} 且可见", desc_layout(lay2))
    d2 = lay2["divider"]
    page.mouse.dblclick(d2["x"] + d2["w"] / 2.0, d2["y"] + d2["h"] / 2.0)
    page.wait_for_timeout(380)
    ok, lay3 = poll_value(lambda: get_layout(page), lambda L: L and ratio_y(L) is not None and abs(ratio_y(L) - r0) <= 0.02 and L["dividerVisible"], timeout=3000, page=page)
    r2 = ratio_y(lay3)
    case.must("竖屏双击分隔条复位到默认占比（与初始相差 <= 0.02）", ok, f"~{r0:.3f}", f"{r2 if r2 is None else round(r2, 3)}")
    case.must("竖屏双击复位后两窗高度回到初始（±8px）",
              lay3 and abs(lay3["reader"]["h"] - rh0) <= 8 and abs(lay3["cards"]["h"] - ch0) <= 8,
              f"reader.h~{rh0:.0f}, cards.h~{ch0:.0f}", f"reader={lay3['reader']['h'] if lay3 else None}, cards={lay3['cards']['h'] if lay3 else None}")
    ses.shot("divider-mobile-reset")


@test("link.selection_highlight", viewport=VIEW_DESKTOP, title="点选卡片 → 阅读对应条目 → .zc.reading 随翻页/随机更新", seed_storage=zettel_seed(SEED_CARDS))
def test_link_selection_highlight(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    fr = must_reader(case, page, "嵌入式阅读窗")
    ok, cs = poll_value(lambda: cards(page), lambda x: x and len(x) == 2 and {c["entry"] for c in x} == {2, 5}, timeout=5000, page=page)
    case.must("种子卡片渲染成功（#2 与 #5 两张 .zc）", ok, "两张卡片: #2, #5", [(c["id"], c["entry"]) for c in (cs or [])])
    # 让阅读器先离开卡片上的条目，避免初始正好是 2/5
    for _ in range(8):
        r0 = reader_entry(page)
        if r0 not in (2, 5):
            break
        click_el(case, fr, "#nextBtn", "initial #nextBtn")
        wait_reader_entry(page, not_equal=r0, timeout=4000)
        page.wait_for_timeout(120)
    r0 = reader_entry(page)
    case.must("初始阅读条目不在画布上时无 .reading 高亮", r0 not in (2, 5) and reading_state(page) == [], "reading=[]", f"reader=#{r0}, reading={reading_state(page)}")
    # 点击 #2 卡片
    click_card_body(case, page, "c1", "点击 .zc[data-id=c1]（#2）正文")
    got = wait_reader_entry(page, expected=2, timeout=5500)
    case.must("选中/点击 #2 卡片后阅读窗切到 #2（.entry-num 解析为 2）", got == 2, "#2", f"#{got}")
    txt = reader_num_text(page)
    case.must("阅读窗 .entry-num 文本包含 '#2'", re.search(r"#2(?!\d)", txt) is not None, "文本含 #2", txt)
    ok, rd = wait_reading(page, [2], timeout=4500)
    case.must("阅读窗显示 #2 时：c1 卡片获得 .zc.reading，c2 没有（reading=[2]）", ok, "reading=[2]", f"reading={rd}; cards={[(c['id'], c['entry'], c['classes']) for c in cards(page)]}")
    c1 = card_by_entry(page, 2)
    c2 = card_by_entry(page, 5)
    case.must("c1 的 class 含 reading 且 c2 不含", c1 and c2 and "reading" in c1["classes"].split() and "reading" not in c2["classes"].split(), "c1.reading, c2 非 reading", f"c1='{c1['classes'] if c1 else None}', c2='{c2['classes'] if c2 else None}'")
    # iframe #nextBtn：从 #2 → 下一条（不在画布上）→ reading 清空
    click_el(case, fr, "#nextBtn", "iframe 内点击 #nextBtn")
    n = wait_reader_entry(page, not_equal=2, timeout=5000)
    case.must("iframe #nextBtn 切换了阅读条目（不再是 #2）", n is not None and n != 2, "!= #2", f"#{n}")
    exp = expected_reading(page, n)
    ok, rd = wait_reading(page, exp, timeout=4500)
    case.must("阅读器翻到新条目后 .reading 高亮同步（新条目不在画布上 → 无高亮）", ok, f"reading={exp}", f"reader=#{n}, reading={rd}")
    # 点击 #5 卡片
    click_card_body(case, page, "c2", "点击 .zc[data-id=c2]（#5）正文")
    got = wait_reader_entry(page, expected=5, timeout=5500)
    case.must("再点击 #5 卡片后阅读窗切到 #5", got == 5, "#5", f"#{got}")
    ok, rd = wait_reading(page, [5], timeout=4500)
    case.must("阅读窗显示 #5 时 reading=[5]（c2 高亮，c1 不再高亮）", ok, "reading=[5]", f"reading={rd}")
    c1 = card_by_entry(page, 2)
    c2 = card_by_entry(page, 5)
    case.must("c2.reading 且 c1 非 reading（ckass 切换干净）", c2 and c1 and "reading" in c2["classes"].split() and "reading" not in c1["classes"].split(), "c2.reading, c1 非 reading", f"c1='{c1['classes'] if c1 else None}', c2='{c2['classes'] if c2 else None}'")
    # iframe #randomBtn：高亮必须与当前条目一致（可能为 none）
    for attempt in range(3):
        click_el(case, fr, "#randomBtn", "iframe 内点击 #randomBtn")
        page.wait_for_timeout(350)
        rr = reader_entry(page)
        if rr is None:
            continue
        exp = expected_reading(page, rr)
        ok, rd = wait_reading(page, exp, timeout=3500)
        if ok:
            break
    case.must("点击 iframe #randomBtn 后阅读条目有效，且 .reading 与当前条目一致（可能为空）", ok, f"reading={exp}", f"reader=#{reader_entry(page)}, reading={rd}")
    # 再点一次 #2 卡片，验证可逆
    click_card_body(case, page, "c1", "再次点击 c1（#2）正文")
    got = wait_reader_entry(page, expected=2, timeout=5500)
    ok, rd = wait_reading(page, [2], timeout=4500)
    case.must("再次点选 #2 卡片仍能回到 #2 且 reading=[2]", got == 2 and ok, "#2 且 reading=[2]", f"reader=#{got}, reading={rd}")


@test("selection.collapsed", viewport=VIEW_DESKTOP, title="阅读窗收起时选中卡片会被记住，展开后应用并高亮", seed_storage=zettel_seed(SEED_CARDS))
def test_selection_collapsed(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    must_reader(case, page, "嵌入式阅读窗")
    ok, cs = poll_value(lambda: cards(page), lambda x: x and len(x) == 2, timeout=5000, page=page)
    case.must("种子卡片渲染成功（2 张）", ok, "2 cards", str(len(cs or [])))
    r = reader_entry(page)
    # 选一张当前阅读窗没有显示的卡片
    target_id, target_entry = ("c2", 5) if r == 2 else ("c1", 2)
    other_id, other_entry = ("c1", 2) if target_id == "c2" else ("c2", 5)
    # 第一次折叠 → 点卡片 → 展开
    click_el(case, page, "#readerToggle", "点击 #readerToggle 收起阅读窗")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and not L["readerVisible"] and L["dividerDisplay"] == "none", timeout=3000, page=page)
    case.must("阅读窗已收起（reader display:none）", ok, "reader display:none", desc_layout(lay))
    click_card_body(case, page, target_id, f"阅读窗收起时点击 {target_id}（#{target_entry}）")
    page.wait_for_timeout(500)
    click_el(case, page, "#readerToggle", "点击 #readerToggle 展开阅读窗")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and L["readerVisible"] and L["dividerVisible"], timeout=3500, page=page)
    case.must("展开后阅读窗重新可见", ok, "可见", desc_layout(lay))
    got = wait_reader_entry(page, expected=target_entry, timeout=5500)
    case.must(f"收起时选中的卡片被记住：展开后阅读窗显示 #{target_entry}", got == target_entry, f"#{target_entry}", f"#{got}")
    okr, rd = wait_reading(page, [target_entry], timeout=4500)
    case.must(f"展开后 {target_id} 获得 .reading（reading=[{target_entry}]）", okr, f"reading=[{target_entry}]", f"reading={rd}")
    # 第二次折叠 → 点另一张 → 展开
    click_el(case, page, "#readerToggle", "再次收起阅读窗")
    ok, _ = poll_value(lambda: get_layout(page), lambda L: L and not L["readerVisible"], timeout=3000, page=page)
    case.must("再次收起成功", ok, "reader 不可见", desc_layout(_))
    click_card_body(case, page, other_id, f"收起时点击 {other_id}（#{other_entry}）")
    page.wait_for_timeout(500)
    click_el(case, page, "#readerToggle", "再次展开阅读窗")
    got = wait_reader_entry(page, expected=other_entry, timeout=5500)
    case.must(f"收起时选中的另一张卡片被记住：展开后阅读窗显示 #{other_entry}", got == other_entry, f"#{other_entry}", f"#{got}")
    okr, rd = wait_reading(page, [other_entry], timeout=4500)
    case.must(f"展开后高亮切到 {other_id}（reading=[{other_entry}]）", okr, f"reading=[{other_entry}]", f"reading={rd}")


@test("embed.add", viewport=VIEW_DESKTOP, title="嵌入模式：放到画布 / 去重聚焦 / 标签随条目变化 / 新卡片高亮")
def test_embed_add(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    fr = must_reader(case, page, "嵌入式阅读窗")
    e = reader_entry(page)
    case.must("初始阅读条目有效", e is not None, "entry id", str(e))
    btn = embed_btn_info(fr)
    case.must("嵌入模式 #embedAddBtn 存在、可见且完整位于 iframe 视口内",
              bool(btn and btn["visible"] and btn["inViewport"]), "visible && inViewport",
              json.dumps(btn, ensure_ascii=False) if btn else "missing")
    case.must("未上画布时按钮文案含「放到画布」", bool(btn and "放到画布" in btn["text"]), "含 放到画布", btn["text"] if btn else "missing")
    click_el(case, fr, "#embedAddBtn", "点击 iframe 内 #embedAddBtn 放到画布")
    ok, cc = poll_value(lambda: len(cards(page)), lambda n: n == 1, timeout=4500, page=page)
    case.must("点击「放到画布」后左侧画布卡片数 0→1", ok and cc == 1, "1 card", f"{cc} cards")
    cs = cards(page)
    case.must("新卡片对应阅读器当前条目", bool(cs) and cs[0]["entry"] == e, f"entry #{e}", str(cs[0]["entry"] if cs else None))
    ok, info = poll_value(lambda: embed_btn_info(fr), lambda b: bool(b and "已在画布" in (b.get("text") or "")), timeout=3500, page=page)
    case.must("添加后按钮文案变为「已在画布」", ok, "含 已在画布", (info or {}).get("text") if isinstance(info, dict) else info)
    ok, rd = poll_value(lambda: reading_state(page), lambda s: s == [e], timeout=4500, page=page)
    case.must("新添加的当前条目卡片获得 .zc.reading 高亮", ok, f"reading=[{e}]", f"reading={rd}")
    # 再点一次：不重复添加 + 聚焦已有卡片
    before = page.evaluate("() => { const c = document.querySelector('.zc'); return c ? {z: Number(c.style.zIndex || 0), sel: c.classList.contains('sel'), flash: c.classList.contains('flash')} : null; }")
    click_el(case, fr, "#embedAddBtn", "再次点击 #embedAddBtn（条目已在画布）")
    page.wait_for_timeout(420)
    after = page.evaluate("() => { const c = document.querySelector('.zc'); return c ? {z: Number(c.style.zIndex || 0), sel: c.classList.contains('sel'), flash: c.classList.contains('flash')} : null; }")
    case.must("再次点击不重复添加：卡片数仍为 1", len(cards(page)) == 1, "1 card", f"{len(cards(page))} cards")
    focus_ok = bool(before and after and (after["z"] > before["z"] or (after["flash"] and not before["flash"]) or (after["sel"] and not before["sel"])))
    case.check("再次点击聚焦已存在的卡片（z-index 提升 / 新 sel / 新 flash 之一）", focus_ok, "z-index 提升或新 sel/flash", f"before={before}, after={after}")
    # 翻页到未上画布的条目：标签回到 放到画布，高亮清空
    click_el(case, fr, "#nextBtn", "iframe 内点击 #nextBtn 翻到下一条")
    n = wait_reader_entry(page, not_equal=e, timeout=5000)
    case.must("阅读器翻到另一条（不在画布上）", n is not None and n != e, f"!= #{e}", f"#{n}")
    ok, info = poll_value(lambda: embed_btn_info(fr), lambda b: bool(b and "放到画布" in (b.get("text") or "")), timeout=4500, page=page)
    case.must("翻到未上画布的条目后按钮文案回到「放到画布」", ok, "含 放到画布", (info or {}).get("text") if isinstance(info, dict) else info)
    ok, rd = poll_value(lambda: reading_state(page), lambda s: s == [], timeout=4500, page=page)
    case.must("翻到未上画布的条目后 .reading 高亮清空", ok, "reading=[]", f"reading={rd}")
    ses.shot("embed-added")


@test("embed.entry_param", viewport=VIEW_DESKTOP, title="?entry= 深链：同条目、默认展开、「已在画布」标签与去重", seed_storage=SEED_CARD_ONLY)
def test_embed_entry_param(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html?entry=2")
    fr = must_reader(case, page, "带 ?entry=2 的嵌入式阅读窗")
    got = wait_reader_entry(page, expected=2, timeout=5500)
    case.must("带 ?entry=2 打开时阅读窗显示 #2", got == 2, "#2", f"#{got}")
    lay = get_layout(page)
    t = lay["toggle"]
    case.must("带 ?entry= 打开时阅读窗默认展开：aria-expanded=true、#readerPane 可见",
              bool(t and t["expanded"] == "true" and lay["readerVisible"]), "expanded=true & 可见", desc_layout(lay))
    btn = embed_btn_info(fr)
    case.must("#embedAddBtn 可见（嵌入模式）", bool(btn and btn["visible"]), "visible", json.dumps(btn, ensure_ascii=False) if btn else "missing")
    ok, info = poll_value(lambda: embed_btn_info(fr), lambda b: bool(b and "已在画布" in (b.get("text") or "")), timeout=4500, page=page)
    case.must("当前条目已在画布时按钮文案含「已在画布」", ok, "含 已在画布", (info or {}).get("text") if isinstance(info, dict) else info)
    before = page.evaluate("() => { const c = document.querySelector('.zc'); return c ? {z: Number(c.style.zIndex || 0), sel: c.classList.contains('sel'), flash: c.classList.contains('flash')} : null; }")
    click_el(case, fr, "#embedAddBtn", "点击「已在画布」按钮")
    page.wait_for_timeout(420)
    after = page.evaluate("() => { const c = document.querySelector('.zc'); return c ? {z: Number(c.style.zIndex || 0), sel: c.classList.contains('sel'), flash: c.classList.contains('flash')} : null; }")
    cnt = len(cards(page))
    case.must("已有卡片时不重复添加（卡片数仍为 1）", cnt == 1, "1", str(cnt))
    focus_ok = bool(before and after and (after["z"] > before["z"] or (after["flash"] and not before["flash"]) or (after["sel"] and not before["sel"])))
    case.check("点击「已在画布」会聚焦已有卡片（z-index 提升 / 新 sel / 新 flash 之一）", focus_ok, "z-index 提升或新 sel/flash", f"before={before}, after={after}")
    ok, rd = poll_value(lambda: reading_state(page), lambda s: s == [2], timeout=4500, page=page)
    case.must("阅读窗显示 #2 时画布上的 #2 卡片带 .reading", ok, "[2]", f"reading={rd}")


@test("entry.from_reader", viewport=VIEW_DESKTOP, title="独立页入口：筛选 → 卡片整理 → zettel.html?entry=<当前条目> 并带入阅读窗")
def test_entry_from_reader(case: Case, ses: Session):
    page = ses.page
    ses.goto("index.html")
    id1 = must_standalone(case, page, "独立阅读页 index.html")
    click_el(case, page, "#nextBtn", "独立页点击 #nextBtn")
    id2 = wait_standalone_entry(page, not_equal=id1, timeout=4500)
    case.must("独立页 #nextBtn 翻到下一条", id2 is not None and id2 != id1, f"!= #{id1}", f"#{id2}")
    page.wait_for_timeout(380)
    getattr(ses, "shot")( "standalone-before-entry")
    click_el(case, page, "#filterBtn", "独立页点击 #filterBtn 打开筛选")
    ok = wait_js(page, "() => document.querySelector('#sheet')?.classList.contains('show') === true", 3000)
    case.must("独立页筛选抽屉打开（#sheet.show）", ok, "#sheet.show", "not shown")
    click_el(case, page, "#zettelRow", "点击 #zettelRow（卡片整理）")
    try:
        page.wait_for_url(re.compile(r"zettel\.html"), timeout=8000)
    except Exception:
        pass
    page.wait_for_timeout(350)

    def _query() -> dict:
        return parse_qs(urlparse(page.url).query)

    okq, q = poll_value(_query, lambda q: (q.get("entry") or [None])[0] == str(id2) and "reader" not in q, timeout=4500, page=page)
    case.must("跳转后 URL 保留 ?entry=<当前条目ID>，且 reader=1 已被消费剥离", okq, f"entry={id2} 且无 reader", f"url={page.url}")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["toggle"] is not None and L["toggle"]["expanded"] == "true" and L["readerVisible"],
                         timeout=WAIT_MS, page=page)
    case.must("跳转后阅读窗默认展开（aria-expanded=true 且 #readerPane 可见）", ok, "expanded=true & 可见", desc_layout(lay))
    fr = must_reader(case, page, "跳转后的嵌入式阅读窗")
    got = wait_reader_entry(page, expected=id2, timeout=5500)
    case.must("嵌入阅读窗显示从独立页带入的同一条目", got == id2, f"#{id2}", f"#{got}")
    txt = reader_num_text(page)
    case.must("嵌入阅读窗 .entry-num 文本包含 '#<entryId>'（非前缀误匹配）",
              re.search(rf"#{id2}(?!\d)", txt) is not None, f"含 #{id2}", txt)
    case.must("嵌入阅读窗 html 带 embed 类", "embed" in (fr.evaluate("() => document.documentElement.className") or "").split(), "html.embed", fr.evaluate("() => document.documentElement.className"))
    ses.shot("entry-from-reader")


@test("sync.theme", viewport=VIEW_DESKTOP, title="主题双向同步：iframe 内切换 → 父页 light；父页设置切换 → iframe；刷新一致")
def test_sync_theme(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    fr = must_reader(case, page, "嵌入式阅读窗")

    def parent_cls() -> str:
        return page.evaluate("() => document.documentElement.className") or ""

    def child_cls() -> str:
        return reader_html_class(page) or ""

    p0, c0 = parent_cls(), child_cls()
    case.must("初始：父页与 iframe 均为深色（无 light 类）", "light" not in p0.split() and "light" not in c0.split(), "均无 light", f"parent='{p0}' iframe='{c0}'")
    click_el(case, fr, "#filterBtn", "iframe 内点击 #filterBtn 打开筛选")
    ok = wait_frame_js(fr, "() => document.querySelector('#sheet')?.classList.contains('show') === true", 3500)
    case.must("iframe 内筛选抽屉打开（#sheet.show）", ok, "#sheet.show", "not shown")
    click_el(case, fr, "#themeItem", "iframe 内点击 #themeItem 切换主题")
    ok, pc = poll_value(parent_cls, lambda c: "light" in (c or "").split(), timeout=5000, page=page)
    case.must("在阅读器里切主题 → 父页 html 获得 light 类", ok, "parent html.light", f"parent='{pc}'")
    ok2, fc = poll_value(child_cls, lambda c: "light" in (c or "").split(), timeout=3000, page=page)
    case.check("阅读器自身 html 也处于 light", ok2, "iframe html.light", f"iframe='{fc}'")
    ls = page.evaluate("() => localStorage.getItem('theme')")
    case.must("主题写入共享 localStorage['theme']='light'", ls == "light", "theme=light", f"theme={ls}")
    page.wait_for_timeout(300)
    page.reload(wait_until="domcontentloaded")
    fr = must_reader(case, page, "刷新后的嵌入式阅读窗")
    okp, pc = poll_value(parent_cls, lambda c: "light" in (c or "").split(), timeout=WAIT_MS, page=page)
    okf, fc = poll_value(child_cls, lambda c: "light" in (c or "").split(), timeout=WAIT_MS, page=page)
    case.must("刷新后加载即一致：父页与 iframe 均为 light", okp and okf, "均 light", f"parent='{pc}' iframe='{fc}'")
    click_el(case, page, "#setBtn", "父页点击 #setBtn 打开设置")
    ok = wait_js(page, "() => document.querySelector('#settings')?.classList.contains('show') === true", 3000)
    case.must("父页设置面板打开（#settings.show）", ok, "#settings.show", "not shown")
    click_el(case, page, "#themeItem", "父页点击 #themeItem 切换主题")
    ok, pc = poll_value(parent_cls, lambda c: "light" not in (c or "").split(), timeout=5000, page=page)
    case.must("在卡片窗设置里切主题 → 父页 html 移除 light 类", ok, "parent 无 light", f"parent='{pc}'")
    ok2, fc = poll_value(child_cls, lambda c: "light" not in (c or "").split(), timeout=5000, page=page)
    case.must("父页切主题后 iframe html.light 同步移除", ok2, "iframe 无 light", f"iframe='{fc}'")
    ls = page.evaluate("() => localStorage.getItem('theme')")
    case.must("主题写回共享 localStorage['theme']='dark'", ls == "dark", "theme=dark", f"theme={ls}")
    click_el(case, page, "#setDone", "点击 #setDone 关闭设置")
    ses.shot("theme-synced")


@test("sync.font", viewport=VIEW_DESKTOP, title="字体双向同步：iframe 内切换 → 父页 font-kai；父页设置切换 → iframe font-serif；刷新一致")
def test_sync_font(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    fr = must_reader(case, page, "嵌入式阅读窗")

    def parent_fonts() -> list:
        c = page.evaluate("() => document.documentElement.className") or ""
        return sorted(x for x in c.split() if x.startswith("font-"))

    def child_fonts() -> list:
        c = reader_html_class(page) or ""
        return sorted(x for x in c.split() if x.startswith("font-"))

    click_el(case, fr, "#filterBtn", "iframe 内点击 #filterBtn 打开筛选")
    ok = wait_frame_js(fr, "() => document.querySelector('#sheet')?.classList.contains('show') === true", 3500)
    case.must("iframe 内筛选抽屉打开", ok, "#sheet.show", "not shown")
    click_el(case, fr, '#segFont [data-f="kai"]', "iframe 内点击 #segFont [data-f=kai]")
    ok, pf = poll_value(parent_fonts, lambda f: "font-kai" in (f or []), timeout=5000, page=page)
    case.must("在阅读器里切楷体 → 父页 html 获得 font-kai", ok, "parent 含 font-kai", f"parent={pf}")
    case.must("父页字体类切换干净：只剩 font-kai（无残留 font-sans 等）", pf == ["font-kai"], "['font-kai']", f"{pf}")
    ok2, cf = poll_value(child_fonts, lambda f: "font-kai" in (f or []), timeout=3000, page=page)
    case.check("iframe 自身也只剩 font-kai", ok2 and cf == ["font-kai"], "['font-kai']", f"iframe={cf}")
    ls = page.evaluate("() => localStorage.getItem('shuqingbu-font')")
    case.must("字体写入共享 localStorage['shuqingbu-font']='kai'", ls == "kai", "kai", f"{ls}")
    click_el(case, fr, "#doneBtn", "iframe 内点击 #doneBtn 关闭筛选")
    page.wait_for_timeout(200)
    click_el(case, page, "#setBtn", "父页点击 #setBtn 打开设置")
    ok = wait_js(page, "() => document.querySelector('#settings')?.classList.contains('show') === true", 3000)
    case.must("父页设置面板打开", ok, "#settings.show", "not shown")
    click_el(case, page, '#segFont [data-f="serif"]', "父页点击 #segFont [data-f=serif]")
    ok, cf = poll_value(child_fonts, lambda f: "font-serif" in (f or []), timeout=5000, page=page)
    case.must("在卡片窗设置里切宋体 → iframe html 同步获得 font-serif", ok, "iframe 含 font-serif", f"iframe={cf}")
    case.must("iframe 字体类切换干净：只剩 font-serif（无残留 font-kai）", cf == ["font-serif"], "['font-serif']", f"{cf}")
    okp, pf = poll_value(parent_fonts, lambda f: "font-serif" in (f or []), timeout=3000, page=page)
    case.must("父页自身也只剩 font-serif", okp and pf == ["font-serif"], "['font-serif']", f"parent={pf}")
    ls = page.evaluate("() => localStorage.getItem('shuqingbu-font')")
    case.must("字体写回共享 localStorage['shuqingbu-font']='serif'", ls == "serif", "serif", f"{ls}")
    click_el(case, page, "#setDone", "点击 #setDone 关闭设置")
    page.wait_for_timeout(250)
    page.reload(wait_until="domcontentloaded")
    fr = must_reader(case, page, "刷新后的嵌入式阅读窗")
    okp, pf = poll_value(parent_fonts, lambda f: f == ["font-serif"], timeout=WAIT_MS, page=page)
    okc, cf = poll_value(child_fonts, lambda f: f == ["font-serif"], timeout=WAIT_MS, page=page)
    case.must("刷新后加载即一致：父页与 iframe 的字体类都是 ['font-serif']", okp and okc, "均 ['font-serif']", f"parent={pf} iframe={cf}")


@test("scope.overlays", viewport=VIEW_DESKTOP, title="遮罩/抽屉/Toast/连线条限制在 #cardsPane 内，不覆盖阅读窗", seed_storage=zettel_seed(SEED_CARDS, SEED_LINKS))
def test_scope_overlays(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    must_reader(case, page, "嵌入式阅读窗")
    ok, counts = poll_value(
        lambda: page.evaluate("() => ({c: document.querySelectorAll('.zc').length, l: document.querySelectorAll('.zt-link').length})"),
        lambda v: bool(v and v.get("c") == 2 and v.get("l") == 1), timeout=4500, page=page)
    case.must("种子数据渲染：2 张卡片 + 1 条连线（.zt-link）", ok, "2 cards, 1 link", str(counts))

    overlay_js = r"""
    () => {
      const q = (s) => document.querySelector(s);
      const box = (el) => {
        if (!el) return null;
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        return {x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1),
                right: +r.right.toFixed(1), bottom: +r.bottom.toFixed(1), position: cs.position, display: cs.display};
      };
      const cards = q('#cardsPane'), reader = q('#readerPane');
      const info = {};
      for (const id of ['mask', 'picker', 'settings', 'toast', 'linkBar']) {
        const el = document.getElementById(id);
        info[id] = {exists: !!el, inCards: !!(cards && el && cards.contains(el)), box: el ? box(el) : null};
      }
      const rc = box(reader);
      const at = rc ? document.elementFromPoint(rc.x + rc.w / 2, rc.y + rc.h / 2) : null;
      return {
        cards: box(cards), reader: rc, overlays: info,
        readerHit: at ? (at.id || at.tagName) : null,
        readerHitInReader: !!(reader && at && (at === reader || reader.contains(at))),
        pickerShown: !!(q('#picker') && q('#picker').classList.contains('show')),
        settingsShown: !!(q('#settings') && q('#settings').classList.contains('show')),
        linkBarHidden: q('#linkBar') ? q('#linkBar').hidden : true,
        toastShown: !!(q('#toast') && q('#toast').classList.contains('show')),
        cardCount: document.querySelectorAll('.zc').length
      };
    }
    """
    g = page.evaluate(overlay_js)
    case.must("#cardsPane 与 #readerPane 存在", bool(g["cards"] and g["reader"]), "both exist", f"cards={bool(g['cards'])}, reader={bool(g['reader'])}")
    not_in = [k for k, v in g["overlays"].items() if not v["inCards"]]
    case.must("遮罩/抽屉/Toast/连线条（#mask #picker #settings #toast #linkBar）都是 #cardsPane 的后代",
              not not_in, "全部在 #cardsPane 内", f"不在 #cardsPane 内: {not_in}")
    pos_bad = [f"{k}={v['box']['position'] if v['box'] else 'missing'}" for k, v in g["overlays"].items() if not v["box"] or v["box"]["position"] != "absolute"]
    case.must("上述浮层的 computed position 均为 absolute", not pos_bad, "全部 position:absolute", "; ".join(pos_bad))

    # --- 添加面板 ---
    click_el(case, page, "#addBtn", "点击 #addBtn 打开添加面板")
    ok = wait_js(page, "() => document.querySelector('#picker')?.classList.contains('show') === true", 3500)
    case.must("添加面板 #picker 打开（.show）", ok, "#picker.show", "not shown")
    page.wait_for_timeout(420)
    g = page.evaluate(overlay_js)
    c, r = g["cards"], g["reader"]
    p = g["overlays"]["picker"]["box"]
    m = g["overlays"]["mask"]["box"]
    case.must("打开添加面板：面板完整落在卡片窗内",
              bool(p and p["x"] >= c["x"] - 1.5 and p["right"] <= c["right"] + 1.5 and p["y"] >= c["y"] - 1.5 and p["bottom"] <= c["bottom"] + 1.5),
              "picker 在 cardsPane 内", f"picker={box_summary(p)}, cards={box_summary(c)}")
    case.must("打开添加面板：遮罩只覆盖卡片窗（mask≈cardsPane 且 mask.right <= reader.left）",
              bool(m and near(m["x"], c["x"], 2.0) and near(m["right"], c["right"], 2.0) and near(m["y"], c["y"], 2.0) and near(m["bottom"], c["bottom"], 2.0) and m["right"] <= r["x"] + 1.5),
              "mask≈cardsPane 且不越过 reader.left", f"mask={box_summary(m)}, cards={box_summary(c)}, reader.left={r['x']:.1f}")
    case.must("打开添加面板：阅读窗中心仍能命中 #readerPane/#readerFrame（未被 mask 盖住）",
              bool(g["readerHitInReader"] and g["readerHit"] != "mask"), "elementFromPoint 属于 #readerPane", f"hit={g['readerHit']}, inReader={g['readerHitInReader']}")
    click_el(case, page, "#pickerDone", "点击 #pickerDone 关闭添加面板")
    page.wait_for_timeout(420)

    # --- 设置面板 ---
    click_el(case, page, "#setBtn", "点击 #setBtn 打开设置")
    ok = wait_js(page, "() => document.querySelector('#settings')?.classList.contains('show') === true", 3500)
    case.must("设置面板 #settings 打开（.show）", ok, "#settings.show", "not shown")
    page.wait_for_timeout(420)
    g = page.evaluate(overlay_js)
    c, r = g["cards"], g["reader"]
    sbox = g["overlays"]["settings"]["box"]
    m = g["overlays"]["mask"]["box"]
    case.must("打开设置：面板完整落在卡片窗内",
              bool(sbox and sbox["x"] >= c["x"] - 1.5 and sbox["right"] <= c["right"] + 1.5 and sbox["y"] >= c["y"] - 1.5 and sbox["bottom"] <= c["bottom"] + 1.5),
              "settings 在 cardsPane 内", f"settings={box_summary(sbox)}, cards={box_summary(c)}")
    case.must("打开设置：遮罩不覆盖阅读窗（mask.right <= reader.left），阅读窗中心仍可命中",
              bool(m and m["right"] <= r["x"] + 1.5 and g["readerHitInReader"]), "mask.right<=reader.left 且 reader 可命中",
              f"mask={box_summary(m)}, reader.left={r['x']:.1f}, hit={g['readerHit']}")
    click_el(case, page, "#setDone", "点击 #setDone 关闭设置")
    page.wait_for_timeout(420)

    # --- Toast：通过添加一张卡再撤销来触发 ---
    click_el(case, page, "#addBtn", "再次点击 #addBtn 打开添加面板")
    wait_js(page, "() => document.querySelector('#picker')?.classList.contains('show') === true", 3000)
    page.locator("#pickerSearch").fill("#3")
    ok, n = poll_value(lambda: page.locator('.zp-row[data-id="3"]').count(), lambda x: x == 1, timeout=3500, page=page)
    case.must("在添加面板搜索 #3 命中唯一一条", ok, "1 行", str(n))
    click_el(case, page, '.zp-row[data-id="3"]', "点击 .zp-row[data-id=3] 把 #3 放到画布")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 3, timeout=4000, page=page)
    case.must("从面板添加后画布卡片数 2→3", ok, "3 cards", f"{cc} cards")
    if page.evaluate("() => document.querySelector('#picker')?.classList.contains('show') === true"):
        click_el(case, page, "#pickerDone", "关闭添加面板")
        page.wait_for_timeout(400)
    click_el(case, page, "#undoBtn", "点击 #undoBtn 撤销（触发 Toast）")
    ok = wait_js(page, "() => document.querySelector('#toast')?.classList.contains('show') === true", 2500)
    case.must("撤销后 Toast 显示（#toast.show）", ok, "#toast.show", "not shown")
    g = page.evaluate(overlay_js)
    c, r = g["cards"], g["reader"]
    tb = g["overlays"]["toast"]["box"]
    case.must("Toast 完整落在卡片窗内且不与阅读窗相交",
              bool(tb and tb["w"] > 0 and tb["x"] >= c["x"] - 1.5 and tb["right"] <= c["right"] + 1.5 and tb["y"] >= c["y"] - 1.5 and tb["bottom"] <= c["bottom"] + 1.5 and not rects_overlap(tb, r)),
              "toast 在 cardsPane 内且不与 reader 相交", f"toast={box_summary(tb)}, cards={box_summary(c)}, reader={box_summary(r)}")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 2, timeout=2500, page=page)
    case.must("撤销生效：卡片数回到 2", ok and cc == 2, "2", str(cc))

    # --- 连线条：选中种子连线 ---
    dispatched = page.evaluate(
        """() => { const hit = document.querySelector('.zt-link-hit'); if (!hit) return false;
             hit.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, cancelable: true, pointerId: 41, pointerType: 'mouse', button: 0}));
             return true; }"""
    )
    case.must("存在可命中的连线 .zt-link-hit（种子连线）", dispatched, "true", str(dispatched))
    ok, _ = poll_value(lambda: page.evaluate("() => { const b = document.querySelector('#linkBar'); return !!(b && !b.hidden && b.getBoundingClientRect().height > 0); }"),
                       lambda v: v, timeout=2500, page=page)
    case.must("选中连线后 #linkBar 显示", ok, "#linkBar 可见", "hidden/missing")
    g = page.evaluate(overlay_js)
    c, r = g["cards"], g["reader"]
    lb = g["overlays"]["linkBar"]["box"]
    case.must("连线操作条只在卡片窗内、不覆盖阅读窗",
              bool(lb and lb["w"] > 0 and lb["x"] >= c["x"] - 1.5 and lb["right"] <= c["right"] + 1.5 and lb["y"] >= c["y"] - 1.5 and lb["bottom"] <= c["bottom"] + 1.5 and not rects_overlap(lb, r)),
              "linkBar 在 cardsPane 内且不与 reader 相交", f"linkBar={box_summary(lb)}, cards={box_summary(c)}, reader={box_summary(r)}")


@test("zettel.regression", viewport=VIEW_DESKTOP, title="旧功能回归：#addBtn 添加 / 撤销 / 批注持久化 / 拖动 / 导入导出入口")
def test_zettel_regression(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    must_reader(case, page, "嵌入式阅读窗")
    case.must("初始画布为空（0 张卡片）", len(cards(page)) == 0, "0 cards", f"{len(cards(page))} cards")

    def open_picker_and_search(query: str) -> None:
        click_el(case, page, "#addBtn", "点击 #addBtn 打开添加面板")
        if not wait_js(page, "() => document.querySelector('#picker')?.classList.contains('show') === true", 3000):
            case.must("#picker 打开", False, "#picker.show", "not shown")
        page.locator("#pickerSearch").fill(query)
        page.wait_for_timeout(120)

    def close_picker() -> None:
        if page.evaluate("() => document.querySelector('#picker')?.classList.contains('show') === true"):
            click_el(case, page, "#pickerDone", "点击 #pickerDone 关闭添加面板")
            page.wait_for_timeout(80)

    # 1) 通过抽屉添加 #3、#5
    open_picker_and_search("#3")
    ok, n = poll_value(lambda: page.locator('.zp-row[data-id="3"]').count(), lambda x: x == 1, timeout=3500, page=page)
    case.must("搜索 #3 命中唯一行", ok, "1 行", str(n))
    click_el(case, page, '.zp-row[data-id="3"]', "点击 .zp-row[data-id=3] 添加卡片")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 1, timeout=4000, page=page)
    case.must("添加 #3 后卡片数 0→1，且卡片 .zc-num 为 #3", ok and cc == 1 and cards(page)[0]["entry"] == 3, "1 card #3", f"{cc} cards, entries={[c['entry'] for c in cards(page)]}")
    case.must("添加卡片后统计 #ztStat 更新为 1 张卡片", "1 张卡片" in (page.evaluate("() => document.getElementById('ztStat')?.textContent || ''") or ""), "含 1 张卡片", page.evaluate("() => document.getElementById('ztStat')?.textContent || ''"))
    close_picker()
    open_picker_and_search("#5")
    ok, n = poll_value(lambda: page.locator('.zp-row[data-id="5"]').count(), lambda x: x == 1, timeout=3500, page=page)
    case.must("搜索 #5 命中唯一行", ok, "1 行", str(n))
    click_el(case, page, '.zp-row[data-id="5"]', "点击 .zp-row[data-id=5] 添加卡片")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 2, timeout=4000, page=page)
    case.must("添加 #5 后卡片数 1→2，条目为 {3,5}", ok and cc == 2 and {c["entry"] for c in cards(page)} == {3, 5}, "2 cards {3,5}", f"{cc} cards, {[c['entry'] for c in cards(page)]}")
    close_picker()

    # 2) 撤销两次回到空画布
    click_el(case, page, "#undoBtn", "点击 #undoBtn 撤销第 2 次添加")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 1, timeout=3000, page=page)
    case.must("撤销一次后回到 1 张卡片（仅剩 #3）", ok and cc == 1 and cards(page)[0]["entry"] == 3, "1 card #3", f"{cc} cards, {[c['entry'] for c in cards(page)]}")
    toast_txt = page.evaluate("() => document.getElementById('toast')?.textContent || ''")
    case.must("撤销后 Toast 显示「已撤销…」", "已撤销" in toast_txt, "含 已撤销", toast_txt)
    click_el(case, page, "#undoBtn", "再次点击 #undoBtn 撤销第 1 次添加")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 0, timeout=3000, page=page)
    case.must("再撤销一次后画布清空（0 张卡片）", ok and cc == 0, "0 cards", f"{cc} cards")
    case.must("空画布时 #undoBtn 置灰（.off）", page.evaluate("() => document.getElementById('undoBtn')?.classList.contains('off') === true"), "undoBtn.off", page.evaluate("() => document.getElementById('undoBtn')?.className"))

    # 3) 重新添加 #3，写批注并验证持久化
    open_picker_and_search("#3")
    ok, n = poll_value(lambda: page.locator('.zp-row[data-id="3"]').count(), lambda x: x == 1, timeout=3500, page=page)
    click_el(case, page, '.zp-row[data-id="3"]', "再次点击 .zp-row[data-id=3] 添加卡片")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 1, timeout=4000, page=page)
    case.must("重新添加 #3 成功", ok and cc == 1 and cards(page)[0]["entry"] == 3, "1 card #3", f"{cc} cards, {[c['entry'] for c in cards(page)]}")
    close_picker()
    click_el(case, page, ".zc .zc-note-btn", "点击卡片批注按钮 .zc-note-btn")
    ok = wait_js(page, "() => document.querySelector('.zc')?.classList.contains('note-open') === true", 3000)
    case.must("点击批注后卡片带 note-open 类、批注框显示", ok, ".zc.note-open", "not opened")
    NOTE = "我的批注：慢一点，再慢一点。"
    page.locator(".zc .zc-note-input").fill(NOTE)
    page.wait_for_timeout(550)
    val = page.evaluate("() => document.querySelector('.zc .zc-note-input')?.value")
    case.must("批注输入框内容为写入文本", val == NOTE, NOTE, str(val))
    stored_note = page.evaluate("() => { try { const g = JSON.parse(localStorage.getItem('shuqingbu-zettel-v1') || 'null'); return g && g.cards && g.cards[0] ? g.cards[0].note : null; } catch (e) { return null; } }")
    case.must("批注已写入 localStorage['shuqingbu-zettel-v1'].cards[0].note", stored_note == NOTE, NOTE, str(stored_note))

    # 4) 刷新后批注与卡片仍在
    page.reload(wait_until="domcontentloaded")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 1, timeout=WAIT_MS, page=page)
    case.must("刷新后卡片仍在（1 张 #3）", ok and cc == 1 and cards(page)[0]["entry"] == 3, "1 card #3", f"{cc} cards, {[c['entry'] for c in cards(page)]}")
    case.must("刷新后批注内容保留且 note-open", cards(page) and cards(page)[0]["note"] == NOTE and cards(page)[0]["noteOpen"], f"note={NOTE!r} + note-open", f"note={cards(page)[0]['note'] if cards(page) else None!r}, open={cards(page)[0]['noteOpen'] if cards(page) else None}")
    must_reader(case, page, "刷新后的嵌入式阅读窗")

    # 5) 拖动卡片头，位置变化并持久化
    head = el_box(page, ".zc .zc-head")
    case.must("卡片头 .zc-head 可定位", box_ok(head), "head box", str(head))
    before = page.evaluate("() => { const c = document.querySelector('.zc'); return {left: parseFloat(c.style.left) || 0, top: parseFloat(c.style.top) || 0}; }")
    hx = head["x"] + min(28.0, head["w"] * 0.25)
    hy = head["y"] + head["h"] / 2.0
    page.mouse.move(hx, hy)
    page.wait_for_timeout(80)
    page.mouse.down()
    page.wait_for_timeout(80)
    page.mouse.move(hx + 48, hy + 34, steps=10)
    page.wait_for_timeout(90)
    page.mouse.up()
    page.wait_for_timeout(520)
    after = page.evaluate("() => { const c = document.querySelector('.zc'); return {left: parseFloat(c.style.left) || 0, top: parseFloat(c.style.top) || 0}; }")
    case.must("拖动卡片头 (48,34) 后卡片位置随之改变（±3px）",
              abs((after["left"] - before["left"]) - 48) <= 3 and abs((after["top"] - before["top"]) - 34) <= 3,
              f"dx≈48, dy≈34", f"before=(left={before['left']}, top={before['top']}), after=(left={after['left']}, top={after['top']})")
    stored_pos = page.evaluate("() => { try { const g = JSON.parse(localStorage.getItem('shuqingbu-zettel-v1') || 'null'); return g && g.cards && g.cards[0] ? {x: g.cards[0].x, y: g.cards[0].y} : null; } catch (e) { return null; } }")
    case.must("拖动后的坐标写入 localStorage", stored_pos and abs(stored_pos["x"] - after["left"]) <= 2 and abs(stored_pos["y"] - after["top"]) <= 2, f"x≈{after['left']:.0f}, y≈{after['top']:.0f}", str(stored_pos))
    page.reload(wait_until="domcontentloaded")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 1, timeout=WAIT_MS, page=page)
    cs_after = cards(page)
    pos_ok = False
    if ok and cc == 1 and cs_after:
        pos_ok = abs(float(cs_after[0]["left"].replace("px", "")) - after["left"]) <= 2 and abs(float(cs_after[0]["top"].replace("px", "")) - after["top"]) <= 2
    case.must("刷新后卡片位置保持（left/top 与拖动后一致 ±2px）", pos_ok,
              f"left≈{after['left']:.0f}, top≈{after['top']:.0f}",
              f"left={cs_after[0]['left'] if cs_after else None}, top={cs_after[0]['top'] if cs_after else None}")
    case.must("刷新后批注仍保留", cs_after and cs_after[0]["note"] == NOTE, NOTE, str(cs_after[0]["note"] if cs_after else None))

    # 6) 导入 / 导出入口仍在
    boxes = {k: el_box(page, k) for k in ("#importBtn", "#exportBtn", "#addBtn")}
    for k, b in boxes.items():
        case.check(f"工具栏 {k} 可见且位于视口内", bool(box_ok(b) and b["x"] >= -1 and b["right"] <= 1281), f"{k} visible", str(b))
    fi = page.evaluate("() => { const e = document.getElementById('fileInput'); return e ? {type: e.type, accept: e.accept, hidden: e.hidden || getComputedStyle(e).display === 'none'} : null; }")
    case.must("#fileInput 仍存在（type=file，hidden）", bool(fi and fi["type"] == "file" and fi["hidden"]), "file input hidden", str(fi))
    ses.shot("regression-card")


@test("standalone.desktop", viewport=VIEW_DESKTOP, title="index.html 独立阅读页（桌面）：无 embed 控件，翻页/随机/收藏/主题照常")
def test_standalone_desktop(case: Case, ses: Session):
    page = ses.page
    ses.goto("index.html")
    e1 = must_standalone(case, page, "独立阅读页 index.html")
    info = page.evaluate(
        """() => {
          const q = (s) => document.querySelector(s);
          const box = (el) => { if (!el) return null; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
            return {x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1), right: +r.right.toFixed(1), bottom: +r.bottom.toFixed(1), display: cs.display, visibility: cs.visibility}; };
          const emb = q('#embedAddBtn');
          return {
            htmlClass: document.documentElement.className,
            embedBtn: {exists: !!emb, visible: !!(emb && (emb.offsetWidth || emb.offsetHeight || emb.getClientRects().length))},
            split: !!q('#ztSplit'), readerFrame: !!q('#readerFrame'),
            header: box(q('header')), card: box(q('.card')), bar: box(q('.bottom-bar')),
            btns: {prev: box(q('#prevBtn')), next: box(q('#nextBtn')), random: box(q('#randomBtn')), fav: box(q('#favBtn')), filter: box(q('#filterBtn'))},
            vw: innerWidth, vh: innerHeight,
            scrollW: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth)
          };
        }"""
    )
    case.must("独立页 html 不带 embed 类", "embed" not in (info["htmlClass"] or "").split(), "no embed class", info["htmlClass"])
    case.must("#embedAddBtn 在独立页隐藏（不存在或不可见）", not info["embedBtn"]["visible"], "hidden", str(info["embedBtn"]))
    case.must("独立页不出现双窗结构（无 #ztSplit / #readerFrame）", not info["split"] and not info["readerFrame"], "absent", f"split={info['split']}, frame={info['readerFrame']}")
    btns_ok = all(box_ok(info["btns"][k]) for k in ("prev", "next", "random", "fav", "filter"))
    case.must("独立页控件齐全：#prevBtn #nextBtn #randomBtn #favBtn #filterBtn 可见", btns_ok, "all visible", json.dumps(info["btns"], ensure_ascii=False))
    case.must("独立页页头、阅读卡片、底栏可见且无横向溢出",
              box_ok(info["header"]) and box_ok(info["card"]) and box_ok(info["bar"]) and info["scrollW"] <= info["vw"] + 1,
              "header/card/bar 可见, scrollW<=1281", f"header={box_ok(info['header'])}, card={box_ok(info['card'])}, bar={box_ok(info['bar'])}, scrollW={info['scrollW']}")
    click_el(case, page, "#nextBtn", "独立页点击 #nextBtn")
    e2 = wait_standalone_entry(page, not_equal=e1, timeout=4000)
    case.must("#nextBtn 切到下一条", e2 is not None and e2 != e1, f"!= #{e1}", f"#{e2}")
    page.wait_for_timeout(380)
    click_el(case, page, "#prevBtn", "独立页点击 #prevBtn")
    e3 = wait_standalone_entry(page, expected=e1, timeout=4000)
    case.must("#prevBtn 回到上一条", e3 == e1, f"#{e1}", f"#{e3}")
    page.wait_for_timeout(380)
    cur = e1
    changed = False
    for _ in range(5):
        click_el(case, page, "#randomBtn", "独立页点击 #randomBtn")
        got = wait_standalone_entry(page, not_equal=cur, timeout=1400)
        if got is not None and got != cur:
            changed = True
            cur = got
            break
        page.wait_for_timeout(150)
    case.must("#randomBtn 可随机切到另一条", changed, "entry 变化", f"still #{cur}")
    page.wait_for_timeout(380)
    click_el(case, page, "#favBtn", "独立页点击 #favBtn 收集")
    ok, label = poll_value(lambda: page.evaluate("() => (document.getElementById('favLabel')?.textContent || '').trim()"), lambda t: t == "已收集", timeout=3500, page=page)
    faved = page.evaluate("() => document.getElementById('favBtn')?.classList.contains('faved') === true")
    case.must("#favBtn 点击后文案变「已收集」且带 faved 类", ok and faved, "已收集 + faved", f"label={label}, faved={faved}")
    click_el(case, page, "#favBtn", "再次点击 #favBtn 取消收集")
    ok, label = poll_value(lambda: page.evaluate("() => (document.getElementById('favLabel')?.textContent || '').trim()"), lambda t: t == "收集", timeout=3500, page=page)
    case.must("#favBtn 再点取消，文案恢复「收集」", ok, "收集", str(label))
    click_el(case, page, "#filterBtn", "独立页点击 #filterBtn 打开筛选")
    ok = wait_js(page, "() => document.querySelector('#sheet')?.classList.contains('show') === true", 3000)
    case.must("独立页筛选抽屉打开（#sheet.show）", ok, "#sheet.show", "not shown")
    rows = {k: el_box(page, k) for k in ("#sentimentRow", "#catPageRow", "#zettelRow")}
    case.must("独立页筛选抽屉里 #sentimentRow / #catPageRow / #zettelRow 仍可见（未被嵌入模式规则误伤）",
              all(box_ok(rows[k]) for k in ("#sentimentRow", "#catPageRow", "#zettelRow")),
              "三个导航入口均可见", str({k: box_ok(v) for k, v in rows.items()}))
    click_el(case, page, "#themeItem", "独立页点击 #themeItem 切浅色")
    ok, cls = poll_value(lambda: page.evaluate("() => document.documentElement.className"), lambda c: "light" in (c or "").split(), timeout=3000, page=page)
    ls = page.evaluate("() => localStorage.getItem('theme')")
    case.must("独立页主题切换仍生效（html.light 且 localStorage.theme=light）", ok and ls == "light", "light + theme=light", f"class='{cls}', theme={ls}")
    click_el(case, page, "#doneBtn", "独立页点击 #doneBtn 关闭筛选")
    ok = wait_js(page, "() => document.querySelector('#sheet')?.classList.contains('show') !== true", 2500)
    case.must("独立页筛选抽屉可关闭", ok, "closed", "still shown")
    ses.shot("standalone-1280x800")


@test("standalone.mobile", viewport=VIEW_MOBILE, title="index.html 独立阅读页（390×844）：无 embed 控件、无横向溢出、翻页正常")
def test_standalone_mobile(case: Case, ses: Session):
    page = ses.page
    ses.goto("index.html")
    e1 = must_standalone(case, page, "独立阅读页 index.html")
    info = page.evaluate(
        """() => {
          const q = (s) => document.querySelector(s);
          const box = (el) => { if (!el) return null; const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
            return {x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1), right: +r.right.toFixed(1), bottom: +r.bottom.toFixed(1), display: cs.display, visibility: cs.visibility}; };
          const emb = q('#embedAddBtn');
          return {
            htmlClass: document.documentElement.className,
            embedBtn: {exists: !!emb, visible: !!(emb && (emb.offsetWidth || emb.offsetHeight || emb.getClientRects().length))},
            split: !!q('#ztSplit'), readerFrame: !!q('#readerFrame'),
            card: box(q('.card')), bar: box(q('.bottom-bar')), header: box(q('header')),
            btns: {prev: box(q('#prevBtn')), next: box(q('#nextBtn')), random: box(q('#randomBtn')), fav: box(q('#favBtn')), filter: box(q('#filterBtn'))},
            vw: innerWidth, vh: innerHeight,
            scrollW: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth)
          };
        }"""
    )
    case.must("独立页 html 不带 embed 类", "embed" not in (info["htmlClass"] or "").split(), "no embed class", info["htmlClass"])
    case.must("#embedAddBtn 在独立页隐藏（不存在或不可见）", not info["embedBtn"]["visible"], "hidden", str(info["embedBtn"]))
    case.must("独立页不出现双窗结构（无 #ztSplit / #readerFrame）", not info["split"] and not info["readerFrame"], "absent", f"split={info['split']}, frame={info['readerFrame']}")
    case.must("390px 下页头、阅读卡片、底栏、四个操作按钮均可见",
              box_ok(info["header"]) and box_ok(info["card"]) and box_ok(info["bar"]) and all(box_ok(info["btns"][k]) for k in ("prev", "next", "random", "fav", "filter")),
              "header/card/bar/btns visible", f"header={box_ok(info['header'])}, card={box_ok(info['card'])}, bar={box_ok(info['bar'])}, btns={ {k: box_ok(v) for k, v in info['btns'].items()} }")
    case.must("390px 下页面无横向溢出（scrollWidth <= 391）", info["scrollW"] <= info["vw"] + 1, "scrollW<=391", f"scrollW={info['scrollW']}, vw={info['vw']}")
    case.must("底栏完整落在 390×844 视口内、未被挤出",
              info["bar"] and info["bar"]["bottom"] <= info["vh"] + 1 and info["bar"]["y"] >= -1 and info["bar"]["right"] <= info["vw"] + 1,
              "bar.bottom<=844", f"bar={box_summary(info['bar'])}, vh={info['vh']}")
    click_el(case, page, "#nextBtn", "移动端独立页点击 #nextBtn")
    e2 = wait_standalone_entry(page, not_equal=e1, timeout=4000)
    case.must("390px 独立页 #nextBtn 仍可翻到下一条", e2 is not None and e2 != e1, f"!= #{e1}", f"#{e2}")
    ses.shot("standalone-390x844")


@test("url.sync", viewport=VIEW_DESKTOP, title="zettel URL 的 entry 参数随阅读窗变化同步（next / random / 点卡片），刷新后保持", seed_storage=zettel_seed(SEED_CARDS))
def test_url_sync(case: Case, ses: Session):
    page = ses.page

    def query() -> dict:
        return parse_qs(urlparse(page.url).query)

    ses.goto("zettel.html?entry=2")
    fr = must_reader(case, page, "嵌入式阅读窗")
    got = wait_reader_entry(page, expected=2, timeout=5500)
    case.must("?entry=2 打开后阅读窗显示 #2", got == 2, "#2", f"#{got}")
    ok, q = poll_value(query, lambda q: (q.get("entry") or [None])[0] == "2" and "reader" not in q, timeout=3000, page=page)
    case.check("初始 URL 保留 entry=2 且不含 reader 参数", ok, "entry=2, no reader", f"url={page.url}")
    # next
    click_el(case, fr, "#nextBtn", "iframe 内点击 #nextBtn")
    n = wait_reader_entry(page, not_equal=2, timeout=5000)
    case.must("iframe #nextBtn 切换条目", n is not None and n != 2, "!= #2", f"#{n}")
    ok, q = poll_value(query, lambda q: (q.get("entry") or [None])[0] == str(n) and "reader" not in q, timeout=4500, page=page)
    case.must("阅读窗翻到下一条后，父页 URL 的 entry 同步为新条目（无 reader 参数）", ok, f"entry={n}, no reader", f"url={page.url}")
    # random
    before = reader_entry(page)
    rr = None
    for _ in range(4):
        click_el(case, fr, "#randomBtn", "iframe 内点击 #randomBtn")
        page.wait_for_timeout(330)
        rr = reader_entry(page)
        if rr is not None and rr != before:
            break
        before = rr
    case.must("iframe #randomBtn 切到另一条", rr is not None and rr != before, f"!= #{before}", f"#{rr}")
    ok, q = poll_value(query, lambda q: (q.get("entry") or [None])[0] == str(rr), timeout=4500, page=page)
    case.must("阅读窗随机后，父页 URL 的 entry 同步为随机到的条目", ok, f"entry={rr}", f"url={page.url}")
    # card click (c2 → #5)
    click_card_body(case, page, "c2", "点击 c2（#5）正文")
    got = wait_reader_entry(page, expected=5, timeout=5500)
    case.must("点选 c2 后阅读窗显示 #5", got == 5, "#5", f"#{got}")
    ok, q = poll_value(query, lambda q: (q.get("entry") or [None])[0] == "5", timeout=4500, page=page)
    case.must("点选卡片让阅读窗切换后，父页 URL 的 entry 同步为 5", ok, "entry=5", f"url={page.url}")
    # reload at the synced URL shows same entry
    page.reload(wait_until="domcontentloaded")
    fr = must_reader(case, page, "刷新后的嵌入式阅读窗")
    got = wait_reader_entry(page, expected=5, timeout=5500)
    case.must("按同步后的 URL（?entry=5）刷新，阅读窗仍显示 #5", got == 5, "#5", f"#{got}")


@test("link.drag_and_header_click", viewport=VIEW_DESKTOP, title="拖动卡片不触发阅读同步；轻点卡片头（不只是正文）才同步", seed_storage=zettel_seed(SEED_CARDS))
def test_link_drag_and_header_click(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    fr = must_reader(case, page, "嵌入式阅读窗")
    ok, cs = poll_value(lambda: cards(page), lambda x: x and len(x) == 2 and {c["entry"] for c in x} == {2, 5}, timeout=5000, page=page)
    case.must("种子卡片渲染成功（2 张：#2、#5）", ok, "2 cards", str([(c["id"], c["entry"]) for c in (cs or [])]))
    for _ in range(8):
        r0 = reader_entry(page)
        if r0 not in (2, 5):
            break
        click_el(case, fr, "#nextBtn", "initial #nextBtn")
        wait_reader_entry(page, not_equal=r0, timeout=4000)
        page.wait_for_timeout(120)
    r0 = reader_entry(page)
    case.must("初始阅读条目不在画布上（无高亮）", r0 not in (2, 5) and reading_state(page) == [], "reading=[]", f"reader=#{r0}, reading={reading_state(page)}")
    # 1) 拖动 c1 的卡片头：位置改变但阅读窗不动
    head = el_box(page, '.zc[data-id="c1"] .zc-head')
    case.must("c1 卡片头可定位", box_ok(head), "head box", str(head))
    before = page.evaluate("() => { const c = document.querySelector('.zc[data-id=\"c1\"]'); return {left: parseFloat(c.style.left) || 0, top: parseFloat(c.style.top) || 0}; }")
    hx = head["x"] + min(28.0, head["w"] * 0.25)
    hy = head["y"] + head["h"] / 2.0
    page.mouse.move(hx, hy)
    page.wait_for_timeout(80)
    page.mouse.down()
    page.wait_for_timeout(70)
    page.mouse.move(hx + 44, hy + 26, steps=10)
    page.wait_for_timeout(90)
    page.mouse.up()
    page.wait_for_timeout(750)
    after = page.evaluate("() => { const c = document.querySelector('.zc[data-id=\"c1\"]'); return {left: parseFloat(c.style.left) || 0, top: parseFloat(c.style.top) || 0}; }")
    case.must("拖动 c1 卡片头后卡片确实移动（dx≈44, dy≈26）",
              abs((after["left"] - before["left"]) - 44) <= 3 and abs((after["top"] - before["top"]) - 26) <= 3,
              "dx≈44, dy≈26", f"before={before}, after={after}")
    case.must("拖动卡片后阅读窗条目不变（拖拽不触发同步）", reader_entry(page) == r0, f"#{r0}", f"#{reader_entry(page)}")
    case.must("拖动卡片后 .reading 高亮不变（仍没有高亮）", reading_state(page) == [], "reading=[]", f"reading={reading_state(page)}")
    us = parse_qs(urlparse(page.url).query).get("entry", [None])[0]
    case.check("拖动卡片后 URL 的 entry 仍是原阅读条目", us == str(r0), f"entry={r0}", f"entry={us}")
    # 2) 轻点 c2 的卡片头（.zc-num），应触发同步
    page.wait_for_timeout(450)
    click_el(case, page, '.zc[data-id="c2"] .zc-num', "轻点 c2 卡片头中的 .zc-num")
    got = wait_reader_entry(page, expected=5, timeout=5500)
    case.must("轻点 c2 卡片头（不是正文）后阅读窗切到 #5", got == 5, "#5", f"#{got}")
    okr, rd = wait_reading(page, [5], timeout=4500)
    case.must("轻点卡片头后 c2 获得 .reading（reading=[5]）", okr, "reading=[5]", f"reading={rd}")


@test("toggle.entry_param", viewport=VIEW_DESKTOP, title="收起持久化 × ?entry= 深链：普通刷新保持收起、展开显示同条目；reader=1 强制展开并消费", seed_storage=zettel_seed(SEED_CARDS))
def test_toggle_entry_param(case: Case, ses: Session):
    page = ses.page

    def query() -> dict:
        return parse_qs(urlparse(page.url).query)

    ses.goto("zettel.html")
    must_reader(case, page, "嵌入式阅读窗")
    click_el(case, page, "#readerToggle", "点击 #readerToggle 收起阅读窗")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and L["readerDisplay"] == "none" and L["toggle"] and L["toggle"]["expanded"] == "false", timeout=3500, page=page)
    case.must("先收起阅读窗（收起状态写入 localStorage）", ok, "收起", desc_layout(lay))
    page.wait_for_timeout(250)
    # 普通 ?entry= 深链：持久化收起状态优先
    page.goto(ses.base + "zettel.html?entry=2", wait_until="domcontentloaded")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["toggle"] is not None and L["readerDisplay"] == "none" and L["toggle"]["expanded"] == "false" and L["cards"] and L["split"] and abs(L["cards"]["w"] - L["split"]["w"]) <= 2.0,
                         timeout=WAIT_MS, page=page)
    case.must("收起后打开 ?entry=2：仍保持收起（reader display:none、aria-expanded=false、卡片窗铺满）", ok, "保持收起", desc_layout(lay))
    case.must("收起 + ?entry=2 时文案含「展开阅读」且 divider 隐藏", bool(lay and "展开阅读" in (lay["toggle"]["text"] or "") and lay["dividerDisplay"] == "none"), "展开阅读 & divider none", desc_layout(lay))
    ok, q = poll_value(query, lambda q: (q.get("entry") or [None])[0] == "2", timeout=3000, page=page)
    case.check("收起 + ?entry=2 时 URL 仍保留 entry=2", ok, "entry=2", f"url={page.url}")
    page.reload(wait_until="domcontentloaded")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and L["toggle"] is not None and L["readerDisplay"] == "none" and L["toggle"]["expanded"] == "false", timeout=WAIT_MS, page=page)
    case.must("带 ?entry=2 刷新后仍保持收起（持久化收起状态优先）", ok, "保持收起", desc_layout(lay))
    click_el(case, page, "#readerToggle", "点击 #readerToggle 展开（?entry=2，收起刷新后）")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and L["readerVisible"] and L["dividerVisible"] and L["toggle"] and L["toggle"]["expanded"] == "true", timeout=3500, page=page)
    case.must("展开后阅读窗出现、aria-expanded=true", ok, "展开", desc_layout(lay))
    fr = must_reader(case, page, "收起刷新后展开的嵌入式阅读窗")
    got = wait_reader_entry(page, expected=2, timeout=5500)
    case.must("收起刷新后展开：阅读窗显示 ?entry=2 的同一条目", got == 2, "#2", f"#{got}")
    okr, rd = wait_reading(page, [2], timeout=4500)
    case.must("展开后 c1（#2）获得 .reading（reading=[2]）", okr, "reading=[2]", f"reading={rd}")
    # reader=1：强制展开并消费参数
    click_el(case, page, "#readerToggle", "再次收起阅读窗")
    poll_value(lambda: get_layout(page), lambda L: L and L["readerDisplay"] == "none" and L["toggle"] and L["toggle"]["expanded"] == "false", timeout=3000, page=page)
    page.wait_for_timeout(250)
    page.goto(ses.base + "zettel.html?entry=5&reader=1", wait_until="domcontentloaded")
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["toggle"] is not None and L["readerVisible"] and L["toggle"]["expanded"] == "true" and L["dividerVisible"],
                         timeout=WAIT_MS, page=page)
    case.must("已持久化收起时带 ?entry=5&reader=1 打开：强制展开阅读窗（aria-expanded=true、divider 可见）", ok, "强制展开", desc_layout(lay))
    ok, q = poll_value(query, lambda q: (q.get("entry") or [None])[0] == "5" and "reader" not in q, timeout=4500, page=page)
    case.must("reader=1 被消费剥除，URL 只保留 entry=5", ok, "entry=5 且无 reader", f"url={page.url}")
    fr = must_reader(case, page, "reader=1 强制展开的嵌入式阅读窗")
    got = wait_reader_entry(page, expected=5, timeout=5500)
    case.must("reader=1 强制展开后阅读窗显示 #5", got == 5, "#5", f"#{got}")
    okr, rd = wait_reading(page, [5], timeout=4500)
    case.must("强制展开后 c2（#5）获得 .reading（reading=[5]）", okr, "reading=[5]", f"reading={rd}")


@test("keyboard.space", viewport=VIEW_DESKTOP, title="键盘：焦点在阅读器按钮上按空格激活按钮，不触发随机；无按钮焦点时空格仍随机")
def test_keyboard_space(case: Case, ses: Session):
    page = ses.page
    entries = json.loads((ROOT / "data" / "entries.json").read_text(encoding="utf-8"))
    ids = [int(e["id"]) for e in entries]
    idx = ids.index(2)
    nxt = ids[(idx + 1) % len(ids)]
    ses.goto("zettel.html?entry=2")
    fr = must_reader(case, page, "嵌入式阅读窗")
    got = wait_reader_entry(page, expected=2, timeout=5500)
    case.must("?entry=2 打开后阅读窗显示 #2", got == 2, "#2", f"#{got}")
    # 焦点 nextBtn + Space → 激活 next（到 nxt），而不是随机
    fr.locator("#nextBtn").focus()
    page.wait_for_timeout(150)
    active = fr.evaluate("() => document.activeElement ? document.activeElement.id : null")
    case.must("iframe 内 #nextBtn 已获得焦点", active == "nextBtn", "nextBtn", str(active))
    page.keyboard.press("Space")
    got = wait_reader_entry(page, expected=nxt, timeout=5000)
    case.must(f"焦点在 #nextBtn 上按空格：激活 next 按钮，阅读窗到 #{nxt}（不是随机）", got == nxt, f"#{nxt}", f"#{got}")
    page.wait_for_timeout(420)
    # 焦点 prevBtn + Space → 回到 #2
    fr.locator("#prevBtn").focus()
    page.wait_for_timeout(150)
    active = fr.evaluate("() => document.activeElement ? document.activeElement.id : null")
    case.must("iframe 内 #prevBtn 已获得焦点", active == "prevBtn", "prevBtn", str(active))
    page.keyboard.press("Space")
    got = wait_reader_entry(page, expected=2, timeout=5000)
    case.must("焦点在 #prevBtn 上按空格：激活 prev 按钮，阅读窗回到 #2（不是随机）", got == 2, "#2", f"#{got}")
    page.wait_for_timeout(420)
    # 焦点 filterBtn + Space → 打开筛选抽屉，不随机
    fr.locator("#filterBtn").focus()
    page.wait_for_timeout(150)
    page.keyboard.press("Space")
    ok = wait_frame_js(fr, "() => document.querySelector('#sheet')?.classList.contains('show') === true", 3500)
    case.must("焦点在 #filterBtn 上按空格：打开阅读器筛选抽屉（#sheet.show）", ok, "#sheet.show", "not shown")
    case.must("按空格打开筛选时阅读条目保持不变（仍 #2，非随机）", reader_entry(page) == 2, "#2", f"#{reader_entry(page)}")
    click_el(case, fr, "#doneBtn", "点击 iframe #doneBtn 关闭筛选")
    page.wait_for_timeout(350)
    # 焦点不在按钮上时，空格仍是随机（旧行为）
    fr.evaluate("() => { const a = document.activeElement; if (a && a.blur) a.blur(); }")
    page.wait_for_timeout(120)
    changed = False
    cur = reader_entry(page)
    for _ in range(4):
        page.keyboard.press("Space")
        page.wait_for_timeout(430)
        now = reader_entry(page)
        if now is not None and now != cur:
            changed = True
            cur = now
            break
    case.check("焦点不在按钮上时按空格仍触发随机（旧行为保留）", changed, "entry 变化", f"still #{cur}")


@test("picker.refresh_on_embed_add", viewport=VIEW_DESKTOP, title="添加面板打开时从阅读窗「放到画布」：面板保持打开、行刷新为已上画布、遮罩不挡阅读窗")
def test_picker_refresh_on_embed_add(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html?entry=3")
    fr = must_reader(case, page, "嵌入式阅读窗")
    got = wait_reader_entry(page, expected=3, timeout=5500)
    case.must("?entry=3 打开后阅读窗显示 #3", got == 3, "#3", f"#{got}")
    btn = embed_btn_info(fr)
    case.must("未上画布时 #embedAddBtn 文案含「放到画布」", bool(btn and "放到画布" in btn["text"]), "含 放到画布", (btn or {}).get("text") if btn else "missing")
    click_el(case, page, "#addBtn", "点击 #addBtn 打开添加面板")
    ok = wait_js(page, "() => document.querySelector('#picker')?.classList.contains('show') === true", 3000)
    case.must("#picker 打开", ok, "#picker.show", "not shown")
    page.locator("#pickerSearch").fill("#3")
    ok, n = poll_value(lambda: page.locator('.zp-row[data-id="3"]').count(), lambda x: x == 1, timeout=3500, page=page)
    case.must("搜索 #3 命中唯一行", ok, "1 行", str(n))
    page.wait_for_timeout(250)

    def row_info() -> dict:
        return page.evaluate(
            """() => { const r = document.querySelector('.zp-row[data-id="3"]'); if (!r) return {exists: false};
                 return {exists: true, cls: r.className, used: r.classList.contains('used'),
                         add: (r.querySelector('.zp-add')?.textContent || '').trim(),
                         stat: (document.getElementById('pickerStat')?.textContent || '').trim(),
                         pickerShown: document.getElementById('picker')?.classList.contains('show') === true,
                         cards: document.querySelectorAll('.zc').length}; }"""
        )

    before = row_info()
    case.must("添加前：#3 行未标记 used、按钮文案含「放到画布」、统计显示画布上 0 张",
              bool(before.get("exists") and not before.get("used") and "放到画布" in before.get("add", "") and "画布上 0 张" in before.get("stat", "")),
              "未 used, 放到画布, 画布上 0 张", str(before))
    # 添加面板保持打开、遮罩只盖左侧时，直接点右侧 iframe 的「放到画布」
    click_el(case, fr, "#embedAddBtn", "添加面板打开时点击 iframe 内 #embedAddBtn")
    ok, cc = poll_value(lambda: len(cards(page)), lambda x: x == 1, timeout=4500, page=page)
    case.must("从阅读窗「放到画布」后画布卡片数 0→1", ok and cc == 1, "1 card", f"{cc} cards, {[c['entry'] for c in cards(page)]}")
    ok, after = poll_value(row_info, lambda r: bool(r.get("exists") and r.get("used") and "定位到画布" in r.get("add", "")), timeout=4000, page=page)
    case.must("添加面板保持打开（.show）且 #3 行刷新为 used、按钮文案「定位到画布」", ok and after.get("pickerShown") is True, "picker 仍 show, 行 used + 定位到画布", str(after))
    case.must("面板统计刷新为「画布上 1 张」", "画布上 1 张" in after.get("stat", ""), "含 画布上 1 张", after.get("stat"))
    info = embed_btn_info(fr)
    case.must("阅读窗按钮文案同步为「已在画布」", bool(info and "已在画布" in info["text"]), "含 已在画布", (info or {}).get("text") if info else "missing")
    # 点已上画布的行：定位并关闭面板，不重复加卡
    click_el(case, page, '.zp-row[data-id="3"]', "点击已上画布的 #3 行（定位到画布）")
    ok = wait_js(page, "() => document.querySelector('#picker')?.classList.contains('show') !== true", 2500)
    page.wait_for_timeout(200)
    picker_after = page.evaluate("() => document.querySelector('#picker')?.classList.contains('show') === true")
    case.must("点击已上画布的行后面板关闭、卡片数仍为 1（不重复加卡）", ok and (not picker_after) and len(cards(page)) == 1, "picker 关闭 + 1 card", f"pickerShown={picker_after}, cards={len(cards(page))}")


@test("embed.nav_hidden", viewport=VIEW_DESKTOP, title="嵌入模式 iframe 内 #sentimentRow / #catPageRow / #zettelRow 为 display:none（打开抽屉后也不可见）")
def test_embed_nav_hidden(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    fr = must_reader(case, page, "嵌入式阅读窗")
    info = fr.evaluate(
        """() => {
          const out = {};
          for (const id of ['sentimentRow', 'catPageRow', 'zettelRow']) {
            const e = document.getElementById(id);
            out[id] = e ? {exists: true, display: getComputedStyle(e).display, visible: !!(e.getClientRects().length && e.getBoundingClientRect().width > 0 && e.getBoundingClientRect().height > 0)} : {exists: false};
          }
          return out;
        }"""
    )
    for rid in ("sentimentRow", "catPageRow", "zettelRow"):
        d = info.get(rid) or {}
        case.must(f"嵌入模式 iframe 中 #{rid} 存在且 display:none", bool(d.get("exists")) and d.get("display") == "none", "存在且 display:none", str(d))
    click_el(case, fr, "#filterBtn", "iframe 内点击 #filterBtn 打开筛选（确认导航项仍不出现）")
    ok = wait_frame_js(fr, "() => document.querySelector('#sheet')?.classList.contains('show') === true", 3500)
    case.must("iframe 内筛选抽屉打开", ok, "#sheet.show", "not shown")
    page.wait_for_timeout(400)
    vis = fr.evaluate(
        """() => { const out = {}; for (const id of ['sentimentRow', 'catPageRow', 'zettelRow']) {
             const e = document.getElementById(id); const r = e ? e.getBoundingClientRect() : null;
             out[id] = !!(e && getComputedStyle(e).display !== 'none' && r && r.width > 0 && r.height > 0 && e.getClientRects().length > 0);
           } return out; }"""
    )
    case.must("打开筛选抽屉后，三个导航项在嵌入模式仍全部不可见", not any(vis.values()), "全部不可见", str(vis))
    click_el(case, fr, "#doneBtn", "点击 iframe #doneBtn 关闭筛选")


@test("layout.resize", viewport=VIEW_DESKTOP, title="运行中改变视口：1280 并排 → 390 堆叠 → 844×390 并排，占比/iframe/条目保持")
def test_layout_resize(case: Case, ses: Session):
    page = ses.page
    ses.goto("zettel.html")
    must_reader(case, page, "嵌入式阅读窗")
    ok, lay = poll_value(lambda: get_layout(page), lambda L: L and L["cardsVisible"] and L["readerVisible"] and L["dividerVisible"], timeout=4500, page=page)
    case.must("初始 1280×800 并排", ok and lay["cards"]["right"] <= lay["reader"]["x"] + 1.0, "并排", desc_layout(lay))
    e0 = reader_entry(page)
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(550)
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["cards"] and L["cards"]["bottom"] <= L["reader"]["y"] + 1.5 and abs(L["cards"]["w"] - 390) <= 2,
                         timeout=4000, page=page)
    case.must("1280→390 运行中切换为上下堆叠：cards.bottom <= reader.top 且两窗宽 390", ok, "堆叠 & 宽 390", desc_layout(lay))
    case.must("390 宽 resize 后无横向溢出", not lay["hasHScroll"] and lay["docScrollW"] <= 391, "scrollW<=391", f"scrollW={lay['docScrollW']}")
    ry = ratio_y(lay)
    case.must("resize 到竖屏后阅读占比仍约 46%（0.42–0.50）", ry is not None and RATIO_LO <= ry <= RATIO_HI, "0.42..0.50", f"{ry if ry is None else round(ry, 3)}")
    case.must("390 宽 resize 后两窗均可见（高度 >=250）", lay["cardsVisible"] and lay["readerVisible"] and lay["cards"]["h"] >= 250 and lay["reader"]["h"] >= 250, "可见 & 高度>=250", desc_layout(lay))
    page.set_viewport_size({"width": 844, "height": 390})
    page.wait_for_timeout(550)
    ok, lay = poll_value(lambda: get_layout(page),
                         lambda L: L and L["cards"] and L["cards"]["right"] <= L["reader"]["x"] + 1.5 and abs(L["split"]["w"] - 844) <= 2,
                         timeout=4000, page=page)
    case.must("390→844×390 运行中切换为左右并排", ok, "并排", desc_layout(lay))
    case.must("844×390 resize 后无横向溢出", not lay["hasHScroll"] and lay["docScrollW"] <= 845, "scrollW<=845", f"scrollW={lay['docScrollW']}")
    rx = ratio_x(lay)
    case.must("resize 到横屏后阅读占比仍约 46%（0.42–0.50）", rx is not None and RATIO_LO <= rx <= RATIO_HI, "0.42..0.50", f"{rx if rx is None else round(rx, 3)}")
    fb = lay["frame"]["box"] if lay.get("frame") else None
    case.must("resize 后阅读 iframe 仍铺满阅读窗", fb and near(fb["w"], lay["reader"]["w"], 2.0) and near(fb["h"], lay["reader"]["h"], 2.0), "iframe≈reader", f"iframe={box_summary(fb)}, reader={box_summary(lay['reader'])}")
    e1 = reader_entry(page)
    case.must("多次 resize 后阅读器仍显示同一条目（未重载丢状态）", e1 is not None and e1 == e0, f"#{e0}", f"#{e1}")
    ses.shot("resize-844x390")


# --------------------------------------------------------------------------
# 服务器 / 主流程
# --------------------------------------------------------------------------

def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return 200 <= getattr(resp, "status", 200) < 400
    except Exception:
        return False


def ensure_server(explicit: Optional[str]) -> str:
    def norm(u: str) -> str:
        return u if u.endswith("/") else u + "/"

    if explicit:
        base = norm(explicit)
        if not http_ok(base + "zettel.html"):
            print(f"[ERROR] 指定的 --base-url 不可用: {base}zettel.html")
            sys.exit(2)
        return base
    env = os.environ.get("SPLIT_TEST_BASE_URL")
    if env:
        base = norm(env)
        if http_ok(base + "zettel.html"):
            return base
        print(f"[ERROR] 环境变量 SPLIT_TEST_BASE_URL 不可用: {base}")
        sys.exit(2)
    default = f"http://127.0.0.1:{DEFAULT_PORT}/"
    if http_ok(default + "zettel.html"):
        return default
    alt = f"http://127.0.0.1:{FALLBACK_PORT}/"
    if http_ok(alt + "zettel.html"):
        return alt
    print(f"[info] {default} 未在运行，自动在 {FALLBACK_PORT} 启动临时静态服务器（cwd={ROOT}）")
    proc = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(FALLBACK_PORT), "--bind", "127.0.0.1"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    def _stop() -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass

    atexit.register(_stop)
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        if http_ok(alt + "zettel.html", timeout=0.6):
            return alt
        time.sleep(0.15)
    print(f"[ERROR] 无法连接 {DEFAULT_PORT}，也未能在 {FALLBACK_PORT} 启动静态服务器")
    sys.exit(2)


def main(argv: Optional[list[str]] = None) -> int:
    global WAIT_MS
    ap = argparse.ArgumentParser(description="抒情簿双窗工作区（zettel.html + 内嵌阅读）Playwright 端到端验证")
    ap.add_argument("--base-url", default=None, help="静态服务器地址；默认探测 http://127.0.0.1:8765/，不可用时自启 8766")
    ap.add_argument("--filter", default="", help="只运行 name 或 title 含该子串的用例（不区分大小写）")
    ap.add_argument("--list", action="store_true", help="只列出用例，不执行")
    ap.add_argument("--wait-ms", type=int, default=8000, help="等待异步状态/iframe 就绪的超时毫秒（默认 8000）")
    ap.add_argument("--headed", action="store_true", help="显示 Edge 窗口（默认 headless）")
    ap.add_argument("--keep-artifacts", action="store_true", help="不清空上次的截图产物目录")
    args = ap.parse_args(argv)
    WAIT_MS = max(500, args.wait_ms)

    if args.list:
        for t in TESTS:
            print(f"{t.name:28s} {t.viewport[0]}x{t.viewport[1]:<4d} {t.title}")
        return 0

    flt = args.filter.lower()
    selected = [t for t in TESTS if not flt or flt in t.name.lower() or flt in t.title.lower()]
    if not selected:
        print(f"[ERROR] --filter={args.filter!r} 没有匹配的用例；可用 --list 查看全部")
        return 2

    if not args.keep_artifacts and ARTIFACTS.exists():
        shutil.rmtree(ARTIFACTS, ignore_errors=True)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)

    base = ensure_server(args.base_url)
    print("抒情簿 · 双窗工作区验证 | 服务器:", base, "| browser: msedge (headless=" + str(not args.headed) + ")")
    print(f"用例 {len(selected)} 个 | 等待超时 {WAIT_MS}ms | 产物目录 {ARTIFACTS}")
    started = time.monotonic()
    results: list[tuple[TestDef, Case]] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=not args.headed)
        try:
            for td in selected:
                case = Case(td.name, td.title, td.viewport)
                results.append((td, case))
                print(f"\n=== [{td.name}] {td.title} ({td.viewport[0]}x{td.viewport[1]}) ===", flush=True)
                context = None
                ses: Optional[Session] = None
                try:
                    context = browser.new_context(
                        viewport={"width": td.viewport[0], "height": td.viewport[1]},
                        locale="zh-CN", accept_downloads=True,
                    )
                    seed = dict(td.seed_storage or {})
                    if seed:
                        context.add_init_script(make_seed_script(seed))
                    if td.init_js:
                        context.add_init_script(td.init_js)
                    page = context.new_page()
                    page.set_default_timeout(7000)
                    ses = Session(context, page, base, case)
                    td.fn(case, ses)
                except Abort:
                    pass
                except PWTimeoutError as exc:
                    case.check("测试流程未发生意外的 Playwright 超时", False, "无超时", short(str(exc), 280))
                except Exception as exc:
                    case.check("测试流程未抛出未预期异常", False, "无异常", f"{type(exc).__name__}: {short(str(exc), 300)}")
                    traceback.print_exc(limit=3)
                finally:
                    if ses is not None:
                        try:
                            ses.finish()
                        except Exception as exc:
                            print(f"[warn] finish() 失败: {exc}")
                        if any(not c.ok for c in case.checks):
                            try:
                                ARTIFACTS.mkdir(parents=True, exist_ok=True)
                                fp = ARTIFACTS / f"{td.name}--FAIL.png"
                                ses.page.screenshot(path=str(fp), full_page=False)
                                print(f"      失败截图: {fp}", flush=True)
                            except Exception:
                                pass
                    if context is not None:
                        try:
                            context.close()
                        except Exception:
                            pass
        finally:
            try:
                browser.close()
            except Exception:
                pass

    elapsed = time.monotonic() - started
    total_checks = sum(len(c.checks) for _, c in results)
    passed_checks = sum(sum(1 for x in c.checks if x.ok) for _, c in results)
    failed_checks = [(td, x) for td, c in results for x in c.checks if not x.ok]
    failed_tests = [td.name for td, c in results if any(not x.ok for x in c.checks)]

    print("\n" + "=" * 78)
    print(f"汇总: 用例 {len(results)} 个（通过 {len(results) - len(failed_tests)}，失败 {len(failed_tests)}） | "
          f"检查点 {total_checks} 个（PASS {passed_checks} / FAIL {len(failed_checks)}） | 耗时 {elapsed:.1f}s")
    if failed_checks:
        print("失败明细:")
        for td, x in failed_checks:
            print(f"  FAIL [{td.name}] {x.name}")
            if x.expected:
                print(f"       expected: {x.expected}")
            if x.actual:
                print(f"       actual:   {x.actual}")
        print(f"截图等产物目录: {ARTIFACTS}")
        return 1
    print(f"全部通过。截图等产物目录: {ARTIFACTS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
