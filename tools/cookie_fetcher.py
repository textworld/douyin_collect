#!/usr/bin/env python3
"""
抖音 Cookie 获取工具
使用 playwright 自动获取抖音登录 Cookie
"""
import json
import os
from pathlib import Path
import playwright
from playwright.sync_api import sync_playwright

COOKIES_PATH = Path.home() / ".config" / "jiji262" / "cookies.json"
COOKIES_PATH.parent.mkdir(parents=True, exist_ok=True)

print("=" * 60)
print("抖音 Cookie 获取工具")
print("=" * 60)
print(f"\nCookie 将保存到：{COOKIES_PATH}")
print("\n1. 启动浏览器进行抖音登录")
print("2. 登录成功后，请刷新页面")
print("3. Cookie 将自动保存")
print("\n准备启动浏览器...")
print("=" * 60)

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)
    context = browser.new_context()
    page = context.new_page()

    print("\n浏览器已启动，请在新标签页中登录抖音...")
    page.goto("https://www.douyin.com/")

    print("\n请在浏览器中：")
    print("1. 登录你的抖音账号")
    print("2. 等待页面加载完成")
    print("3. 按回车键继续...")
    input()

    # 获取 Cookie
    cookies = context.cookies()

    # 过滤抖音相关的 Cookie
    douyin_cookies = []
    for cookie in cookies:
        if "douyin.com" in cookie['domain'] or "douyin-inc.com" in cookie['domain']:
            douyin_cookies.append(cookie)

    # 保存 Cookie
    cookies_data = {
        "cookies": douyin_cookies,
        "url": "https://www.douyin.com"
    }

    with open(COOKIES_PATH, 'w', encoding='utf-8') as f:
        json.dump(cookies_data, f, ensure_ascii=False, indent=2)

    print(f"\n✓ Cookie 已保存: {COOKIES_PATH}")
    print(f"✓ Cookie 数量: {len(douyin_cookies)}")

    browser.close()

    print("\n完成！请返回项目继续下载任务。")
