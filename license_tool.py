# -*- coding: utf-8 -*-
"""奇异点AI多维剪辑工具 · 商家授权码生成工具（跑在商家电脑/服务器上）

用途：客户软件「设置-授权信息」里复制设备码发给你，你用本工具生成授权码回给客户。
一个授权码绑定一台电脑（设备码），换电脑会校验失败 —— 这就是防"买一个授权批量跑"的关键。

用法（命令行）：
    python license_tool.py gen <设备码> [档位]     # 档位：1一年版 2一年半版 3永久版（默认1）
    python license_tool.py check <授权码> <设备码>  # 校验授权码是否匹配该设备
    python license_tool.py machine                  # 打印本机设备码（自查用）

示例：
    python license_tool.py gen AB2CD3EF4GHJ 2
    -> DGV-2-XXXXX-XXXXX

注意：本工具与软件内置密钥必须一致（core/license.py 的 SECRET），更换密钥需两处同步。
"""
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, __file__ and __import__("os").path.dirname(__import__("os").path.abspath(__file__)) or ".")

from core import license as lic


def main(argv):
    if not argv:
        print(lic.__doc__)
        print("用法：")
        print("  python license_tool.py gen <设备码> [1|2|3]   生成授权码（默认档位 1=一年版；2=一年半版；3=永久版）")
        print("  python license_tool.py check <授权码> <设备码>  校验授权码是否匹配设备")
        print("  python license_tool.py machine                 打印本机设备码")
        return
    cmd = argv[0].lower()
    if cmd == "gen":
        if len(argv) < 2:
            print("缺少设备码：python license_tool.py gen <设备码> [档位]")
            return
        mid = argv[1].strip().upper()
        tier = argv[2] if len(argv) > 2 else "1"
        try:
            code = lic.generate_license_code(mid, tier)
            print("设备码 ：%s" % mid)
            print("档位   ：%s（%s，%s）" % (tier, lic.TIER_NAMES.get(tier, "?"), lic.tier_duration_text(tier)))
            print("授权码 ：%s" % code)
            print("请把授权码发给客户，粘贴到软件「设置-授权信息」中激活。")
        except ValueError as e:
            print("生成失败：%s" % e)
    elif cmd == "check":
        if len(argv) < 3:
            print("用法：python license_tool.py check <授权码> <设备码>")
            return
        ok, tier, msg = lic.verify_license_code(argv[1].strip(), argv[2].strip().upper())
        if ok:
            print("校验通过：%s（%s，%s）" % (tier, lic.TIER_NAMES.get(tier, "?"), lic.tier_duration_text(tier)))
        else:
            print("校验失败：%s" % msg)
    elif cmd == "machine":
        print(lic.get_machine_id())
    else:
        print("未知命令：%s" % cmd)


if __name__ == "__main__":
    main(sys.argv[1:])
