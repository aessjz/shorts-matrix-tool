# -*- coding: utf-8 -*-
"""字幕行业专业词纠正。

原则：只纠“有明显上下文”的同音/近音错词，不做全局硬替换。
规则字段：
    right     标准词
    wrongs    常见错写
    triggers  同句必须出现的上下文词（为空表示不启用该规则）
    excludes  出现这些词时放弃替换
"""
from __future__ import annotations

INDUSTRIES = [
    {"key": "general", "name": "通用", "rules": []},
    {
        "key": "psychology", "name": "心理学",
        "rules": [
            {"right": "强迫", "wrongs": ["强波", "强破", "墙迫"], "triggers": ["余光", "恐惧", "焦虑", "思维", "症状", "强迫"], "excludes": ["音响", "功率", "声波"]},
            {"right": "恐惧", "wrongs": ["恐距", "恐具", "恐拒"], "triggers": ["焦虑", "强迫", "余光", "害怕", "症状", "总是", "经常", "最近"], "excludes": []},
            {"right": "余光", "wrongs": ["余广", "于光"], "triggers": ["恐惧", "焦虑", "强迫", "视线"], "excludes": []},
            {"right": "焦虑", "wrongs": ["焦绿", "焦率"], "triggers": ["情绪", "压力", "症状", "恐惧"], "excludes": []},
            {"right": "思维反刍", "wrongs": ["思维反除", "思维反厨"], "triggers": ["反复", "想法", "焦虑", "强迫"], "excludes": []},
            {"right": "躯体化", "wrongs": ["驱体化", "躯体华"], "triggers": ["症状", "焦虑", "身体"], "excludes": []},
            {"right": "暴露疗法", "wrongs": ["暴漏疗法", "暴露疗发"], "triggers": ["治疗", "焦虑", "恐惧"], "excludes": []},
            {"right": "认知行为", "wrongs": ["认知行维"], "triggers": ["治疗", "心理", "咨询"], "excludes": []},
        ],
    },
    {
        "key": "restaurant", "name": "餐饮",
        "rules": [
            {"right": "翻台率", "wrongs": ["翻台绿", "翻台律"], "triggers": ["门店", "桌", "营业", "餐厅"], "excludes": []},
            {"right": "客单价", "wrongs": ["客单家", "客单架"], "triggers": ["顾客", "消费", "营业额", "门店"], "excludes": []},
            {"right": "预制菜", "wrongs": ["预治菜", "预制采"], "triggers": ["菜品", "厨房", "供应链"], "excludes": []},
            {"right": "毛利率", "wrongs": ["毛利绿", "毛利律"], "triggers": ["成本", "营收", "利润"], "excludes": []},
            {"right": "出餐口", "wrongs": ["出餐扣", "出餐口扣"], "triggers": ["厨房", "取餐", "窗口"], "excludes": []},
        ],
    },
    {
        "key": "decoration", "name": "装修",
        "rules": [
            {"right": "瓷砖", "wrongs": ["磁砖", "瓷专"], "triggers": ["地面", "墙面", "铺"], "excludes": []},
            {"right": "腻子", "wrongs": ["泥子", "腻紫"], "triggers": ["墙面", "找平", "乳胶漆"], "excludes": []},
            {"right": "踢脚线", "wrongs": ["踢角线", "踢脚县"], "triggers": ["墙角", "地面", "收口"], "excludes": []},
            {"right": "水电改造", "wrongs": ["水电改照", "水电改灶"], "triggers": ["施工", "隐蔽", "管线"], "excludes": []},
            {"right": "乳胶漆", "wrongs": ["乳胶膝", "乳胶柒"], "triggers": ["墙面", "涂刷", "腻子"], "excludes": []},
            {"right": "找平", "wrongs": ["找坪"], "triggers": ["地面", "墙面", "施工"], "excludes": []},
        ],
    },
    {
        "key": "education", "name": "教育",
        "rules": [
            {"right": "知识点", "wrongs": ["知识电", "知识店"], "triggers": ["课程", "考试", "讲解"], "excludes": []},
            {"right": "错题本", "wrongs": ["错题笨"], "triggers": ["复习", "考试", "整理", "课程"], "excludes": []},
            {"right": "完课率", "wrongs": ["完课绿", "完课律"], "triggers": ["课程", "学员", "数据"], "excludes": []},
            {"right": "转化率", "wrongs": ["转化绿", "转化律"], "triggers": ["招生", "课程", "报名"], "excludes": []},
        ],
    },
    {
        "key": "medical", "name": "医疗",
        "rules": [
            {"right": "适应症", "wrongs": ["适应正", "适应征"], "triggers": ["药物", "治疗", "患者"], "excludes": []},
            {"right": "禁忌症", "wrongs": ["禁忌正", "禁忌征"], "triggers": ["药物", "治疗", "患者"], "excludes": []},
            {"right": "并发症", "wrongs": ["病发症", "并发正"], "triggers": ["手术", "治疗", "患者"], "excludes": []},
            {"right": "血常规", "wrongs": ["血常归", "血常轨"], "triggers": ["检查", "化验", "指标"], "excludes": []},
        ],
    },
    {
        "key": "legal", "name": "法律",
        "rules": [
            {"right": "诉讼时效", "wrongs": ["诉讼时校", "诉讼时笑"], "triggers": ["起诉", "权利", "期间"], "excludes": []},
            {"right": "违约金", "wrongs": ["违约今", "违约经"], "triggers": ["合同", "赔偿", "条款"], "excludes": []},
            {"right": "不可抗力", "wrongs": ["不可抗利", "不可抗立"], "triggers": ["合同", "免责", "条款"], "excludes": []},
        ],
    },
    {
        "key": "finance", "name": "金融",
        "rules": [
            {"right": "市盈率", "wrongs": ["市营率", "市盈绿"], "triggers": ["估值", "股票", "PE"], "excludes": []},
            {"right": "股息率", "wrongs": ["股息绿", "股息律"], "triggers": ["分红", "股息", "投资"], "excludes": []},
            {"right": "回撤", "wrongs": ["回折"], "triggers": ["净值", "风险", "最大"], "excludes": []},
            {"right": "复利", "wrongs": ["复力"], "triggers": ["收益", "长期", "投资"], "excludes": []},
        ],
    },
    {
        "key": "manufacturing", "name": "制造",
        "rules": [
            {"right": "公差", "wrongs": ["公查", "工差"], "triggers": ["尺寸", "零件", "加工"], "excludes": []},
            {"right": "夹具", "wrongs": ["夹俱", "夹句"], "triggers": ["加工", "零件", "工装"], "excludes": []},
            {"right": "良率", "wrongs": ["良律", "良绿"], "triggers": ["生产", "产品", "质检"], "excludes": []},
        ],
    },
    {
        "key": "mother_baby", "name": "母婴",
        "rules": [
            {"right": "辅食", "wrongs": ["副食"], "triggers": ["宝宝", "喂养", "月龄"], "excludes": []},
            {"right": "湿疹", "wrongs": ["湿诊", "湿症"], "triggers": ["宝宝", "皮肤", "护理"], "excludes": []},
            {"right": "纸尿裤", "wrongs": ["纸尿库", "纸尿酷"], "triggers": ["宝宝", "护理", "用品"], "excludes": []},
        ],
    },
    {
        "key": "beauty", "name": "美妆",
        "rules": [
            {"right": "粉底液", "wrongs": ["粉底夜"], "triggers": ["妆容", "底妆", "皮肤"], "excludes": []},
            {"right": "遮瑕", "wrongs": ["遮暇"], "triggers": ["底妆", "痘印", "妆容"], "excludes": []},
            {"right": "敏感肌", "wrongs": ["敏敢肌"], "triggers": ["护肤", "皮肤", "泛红"], "excludes": []},
        ],
    },
    {
        "key": "auto", "name": "汽车",
        "rules": [
            {"right": "变速箱", "wrongs": ["变速相"], "triggers": ["发动机", "汽车", "维修"], "excludes": []},
            {"right": "涡轮增压", "wrongs": ["涡轮增加"], "triggers": ["发动机", "汽车", "动力"], "excludes": []},
            {"right": "刹车片", "wrongs": ["杀车片", "刹车篇"], "triggers": ["制动", "汽车", "维修"], "excludes": []},
        ],
    },
    {
        "key": "realestate", "name": "房产",
        "rules": [
            {"right": "容积率", "wrongs": ["容积律", "容积绿"], "triggers": ["楼盘", "小区", "规划"], "excludes": []},
            {"right": "得房率", "wrongs": ["得房律", "得房绿"], "triggers": ["户型", "公摊", "楼盘"], "excludes": []},
            {"right": "公摊", "wrongs": ["公滩"], "triggers": ["面积", "得房率", "户型"], "excludes": []},
        ],
    },
]

DEFAULT_INDUSTRY = "general"
_BY_KEY = {x["key"]: x for x in INDUSTRIES}


def normalize(value):
    """非法/空值统一回落到通用。"""
    key = str(value or "").strip().lower()
    return key if key in _BY_KEY else DEFAULT_INDUSTRY


def industry_list():
    return [{"key": x["key"], "name": x["name"]} for x in INDUSTRIES]


def correct_text(text, industry=""):
    """按行业词表纠正一句话里的专业词；无上下文命中时原样返回。"""
    raw = str(text or "")
    if not raw:
        return raw
    pack = _BY_KEY.get(normalize(industry)) or _BY_KEY[DEFAULT_INDUSTRY]
    out = raw
    for rule in pack.get("rules") or []:
        right = rule.get("right") or ""
        if not right:
            continue
        wrongs = [w for w in (rule.get("wrongs") or []) if w and w != right and w in out]
        if not wrongs:
            continue
        excludes = rule.get("excludes") or []
        if excludes and any(x and x in out for x in excludes):
            continue
        triggers = rule.get("triggers") or []
        if triggers and not any(x and x in out for x in triggers):
            continue
        for w in wrongs:
            out = out.replace(w, right)
    return out
