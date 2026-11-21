#!/usr/bin/env python3
"""
抖音 Cookie 获取工具（简化版）
手动在浏览器中登录后，按 F12 查看 Network 中的 Cookie，然后粘贴到这里
"""

print("=" * 60)
print("抖音 Cookie 获取工具 - 手动模式")
print("=" * 60)
print()
print("请按以下步骤操作:")
print()
print("1. 打开浏览器，访问 https://www.douyin.com/")
print("2. 登录你的抖音账号")
print("3. 按 F12 打开开发者工具")
print("4. 切换到 'Application' (应用) 标签页")
print("5. 左侧选择 'Cookies' -> 'https://www.douyin.com'")
print("6. 复制所有 Cookie 的 'Name=Value' 对 (例如: msToken=xxx; ttwid=yyy)")
print()
print("或者:")
print("3. 切换到 'Network' (网络) 标签页")
print("4. 刷新页面，随便点一个请求")
print("5. 右侧查看 'Request Headers' 中的 'Cookie:' 行")
print("6. 复制整行 Cookie (从 msToken 开始到最后一个 Cookie)")
print()
print("-" * 60)
cookie_input = input("请粘贴 Cookie (直接按回车如果已保存): ").strip()

if cookie_input:
    import json
    from pathlib import Path
    
    COOKIES_PATH = Path.home() / ".config" / "jiji262" / "cookies.json"
    COOKIES_PATH.parent.mkdir(parents=True, exist_ok=True)
    
    # 解析 Cookie
    cookies_dict = {}
    for item in cookie_input.split(';'):
        if '=' in item:
            name, value = item.strip().split('=', 1)
            cookies_dict[name] = value
    
    # 保存
    cookies_data = {
        "cookies": [{"name": k, "value": v, "domain": ".douyin.com"} for k, v in cookies_dict.items()],
        "url": "https://www.douyin.com"
    }
    
    with open(COOKIES_PATH, 'w', encoding='utf-8') as f:
        json.dump(cookies_data, f, ensure_ascii=False, indent=2)
    
    print()
    print(f"✓ Cookie 已保存到：{COOKIES_PATH}")
    print(f"✓ Cookie 数量：{len(cookies_dict)}")
    
    # 检查关键 Cookie
    required = {'msToken', 'ttwid', 'odin_tt', 'passport_csrf_token'}
    missing = required - set(cookies_dict.keys())
    if missing:
        print(f"⚠ 缺少关键 Cookie: {missing}")
    else:
        print("✓ 所有关键 Cookie 都存在")
else:
    print("未输入 Cookie，跳过保存")

print("=" * 60)
