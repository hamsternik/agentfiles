#!/usr/bin/env python3
"""Render an HTML report to an A4 PDF; print the word count, page count and phone overflow.

Usage: pdfcheck.py REPORT.html OUT.pdf   (needs a Python with playwright + chromium)
"""
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright

src = pathlib.Path(sys.argv[1]).resolve().as_uri()
out = sys.argv[2]
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1100, "height": 900})
    pg.goto(src)
    pg.wait_for_load_state("networkidle")
    words = pg.evaluate("document.body.innerText.split(/\\s+/).filter(Boolean).length")
    pg.pdf(path=out, format="A4", print_background=True)
    m = b.new_page(viewport={"width": 375, "height": 812})
    m.goto(src)
    m.wait_for_load_state("networkidle")
    over = m.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    m.screenshot(path=out.replace(".pdf", "-phone.png"), full_page=False)
    b.close()
pages = len(re.findall(rb"/Type\s*/Page[^s]", open(out, "rb").read()))
print("words", words, "pages", pages, "phone overflow px", over)
