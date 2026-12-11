# -*- coding: utf-8 -*-
"""从 entries.json 挖掘个人情感词典，并给每条记录打分。

方法（参考微词云的情感词典构建流程）：
  1. 分词 + 词性过滤，只留形容词/动词/成语/习用语
  2. 种子字扩展：用带分值的单字给候选词合成初值
  3. 否定与程度副词修正
  4. 输出 data/sentiment.json（词典 + 每条记录的情感值）

用法: python scripts/build_sentiment.py
"""
import json
import os
import re
import collections
import datetime

import jieba
import jieba.posseg as pseg

jieba.setLogLevel(20)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
IN_PATH = os.path.join(ROOT, "data", "entries.json")
OUT_PATH = os.path.join(ROOT, "data", "sentiment.json")

# ---------------------------------------------------------------- 种子词表
# 情感值区间 [-3, 3]。0 不收录。分层依据：表达强度，而非正负。
TIERS = {
    3: "完美 极致 惊艳 幸福 热爱 崇高 神圣 伟大 灿烂 辉煌 无上 狂喜 赞美 "
       "无与伦比 妙不可言 心花怒放 欣喜若狂 心满意足 酣畅淋漓 极好 绝妙 至美 至善",
    2: "美好 快乐 喜悦 开心 喜欢 欣赏 感动 感激 感谢 温暖 温柔 明亮 光明 希望 自由 "
       "纯粹 宁静 平静 安宁 充实 满足 满意 豁然 通透 豁达 清醒 坚定 勇敢 从容 优雅 "
       "优美 精致 细腻 深情 真挚 真诚 善良 纯洁 高贵 尊严 智慧 聪明 才华 有趣 可爱 "
       "生动 鲜活 轻盈 顺畅 痛快 舒适 舒服 轻松 愉悦 欣慰 欢喜 喜爱 珍爱 珍惜 珍贵 "
       "宝贵 美妙 和谐 安详 恬静 澄澈 清澈 干净 清新 辽阔 宽广 开阔 宏大 壮丽 绚丽 "
       "浪漫 天真 率真 坦然 宽容 慷慨 谦逊 敬意 尊重 信任 信赖 可靠 踏实 圆满 完整 "
       "成功 顺利 进步 成长 收获 领悟 觉悟 开悟 睿智 明智 热忱 热情 积极 乐观 安稳 "
       "慈爱 慈悲 温润 柔和 明朗 明媚 澄明 沉静 静好 安然 自在 逍遥 洒脱 旷达 淡泊 "
       "清淡 素净 洁净 单纯 鲜活 轻盈 舒展 惬意 松弛 平静 安稳 妥帖 笃定 冷静 "
       "广阔 宽阔 辽阔 良好 刻苦 坚韧 朴素 简朴",
    1: "不错 还好 尚可 适合 够用 好处 踏实 规律 有序 整齐 简洁 简明 朴素 简朴 平实 "
       "温和 客气 礼貌 体面 得体 平稳 平缓 缓缓 淡淡 微微 轻轻 慢慢 稳稳 妥当 平安 "
       "健康 有力 有趣 耐看 悦耳 动听 顺眼 顺心 舒畅 畅快 轻松 方便 便利 省事 划算 "
       "值得 可贵 难得 新鲜 明亮 丰满 丰厚 富足 宽裕 有余 得力 扎实 稳当",
    -1: "无奈 遗憾 可惜 勉强 困惑 迷惑 迟疑 犹豫 担心 担忧 不安 失落 疲倦 疲惫 "
        "冷淡 疏离 疏远 隔阂 苍白 空泛 敷衍 无聊 乏味 单调 孤单 局促 拘谨 生硬 "
        "僵硬 迟钝 模糊 含混 凌乱 琐碎 繁琐 麻烦 费劲 辛苦 劳累 心累 无语 尴尬 "
        "别扭 拘束 冷清 清淡 稀薄 单薄 薄弱 微弱 窘迫 拮据 落魄 违心 不由 不得 寂静 平淡 "
        "拒绝 疏远 生硬 勉强 担心",
    -2: "痛苦 悲伤 难过 失望 孤独 焦虑 恐惧 害怕 愤怒 生气 厌恶 憎恨 羞耻 愧疚 "
        "后悔 压抑 沉闷 窒息 厌倦 沮丧 消沉 抑郁 苦涩 残酷 冰冷 冷漠 麻木 空虚 "
        "荒芜 破碎 残缺 混乱 迷茫 挣扎 煎熬 折磨 伤害 疼痛 无力 无助 嫉妒 鄙视 "
        "轻蔑 嘲讽 讥讽 挖苦 屈辱 委屈 心酸 辛酸 凄凉 悲凉 荒凉 苍凉 寂寥 寂寞 "
        "萧条 凋零 崩塌 撕裂 碎裂 溃散 溃败 阴暗 幽暗 昏沉 沉重 沉沦 麻木 迟钝 "
        "痛楚 苦楚 酸楚 凄惨 悲惨 可悲 可怜 可耻 可恶 失败 黯淡 阴郁 危险 伤害",
    -3: "绝望 崩溃 毁灭 惨烈 恐怖 可怕 深渊 万念俱灰 撕心裂肺 痛不欲生 生不如死 "
        "痛恨 憎恶 糟糕 恶劣 残忍 血腥 至极 绝境 死寂 毁灭 崩坏 溃烂 腐烂",
}

# 种子字：用于给未收录的组合词合成初值。刻意避开"生/活/大/高/深"等中性高频字。
# 单字表刻意避开「美/爱/乐/光/明/容/细/精/生/活/空/沉/重」等中性高频字，
# 这些字在「音乐、说明、容易、细节、精神、生活、空气、重要」里会误判。
# 它们的情感用法由上面的 SEED_WORDS 显式收录。
CHAR_TIERS = {
    2: "好 喜 欣 悦 欢 福 暖 妙 优 善 亮 辉 智 勇 悟 静 纯 甜 香 澄 澈",
    1: "温 柔 宁 顺 畅 舒 适 轻 雅 良 真 净 强 健 康 稳 坚 敢 阔 宽 广 丰 润 滑 透 朗 "
       "坦 淡 细 巧 清 洁 和 妥 微 缓 安",
    -1: "累 闷 抑 躁 冷 寒 暗 灰 黑 昏 滞 钝 破 乱 脏 难 慢 失 错 废 困 薄 迷 疑 屈 酸 害",
    -2: "痛 苦 悲 伤 疼 愁 忧 焦 烦 恼 怒 恨 怨 厌 恶 憎 怕 惧 恐 慌 吓 疲 倦 "
        "寂 寞 孤 败 坏 丑 辱 耻 愧 悔 危 毒 凶 涩 枯 芜 荒 碎 残 缺 虚",
    -3: "毁 崩 溃 腐 怖 惨",
}

# 明显不是情感词，但含种子字的常用词
BLACKLIST = set("""
好像 好些 好多 好几 好久 只好 正好 刚好 好在 要是 同样 平常 平时 一般 一定 一样
一起 一直 一切 一些 一个 一边 一旦 一同 一向 因此 于是 由于 对于 关于 至于 除了
不过 不仅 不但 不管 不论 无论 不同 不断 不再 不如 不是 不能 不会 不可 不知 不要
不用 不必 无法 无数 无穷 无形 无意 无心 无意识 自然 自己 自觉 自动 自身 自我
事实 现实 实际 实在 时间 时候 时代 时期 地方 方式 方向 方面 方法 意义 意思 意见
意识 思想 思考 思维 情绪 感情 感觉 感受 心情 心理 心里 心灵 精神 灵魂 世界 社会
人生 人类 人们 生命 生活 事情 事件 问题 情况 状态 关系 过程 结果 原因 理由 内容
形式 结构 系统 逻辑 概念 定义 判断 认识 理解 观念 观点 理论 哲学 历史 文化 文学
艺术 教育 学习 学生 学校 老师 工作 力量 能力 努力 存在 虚无 本质 现象 经验 知识
极限 最高 最低 最大 最小 很多 更多 更好 更低 更高 变得 成为 觉得 得到 达到 出现
发现 发生 产生 进行 开始 结束 继续 停止 改变 变成 形成 构成 包括 属于 具有 拥有
 获得 失去 需要 要求 提供 支持 帮助 影响 作用 部分 全部 整体 具体 抽象 根本 基本
 爱好 娱乐 谈美 说明 明显 充满 规律 音乐 美术 美学 容易 细节 精神 生活 空气 重要
 重要 美好生活 克服困难 喜怒哀乐 以苦为乐 乐以忘忧 爱情 喜剧 顺序 静止 强烈 广泛
 坚持 提醒 安排 宁愿 巧合 真理 认真 时光 淡薄 善恶 好坏 是非 优化 深刻 深化
 考虑 聚焦 对焦 差异性 成败 绝不能 绝对值 绝对化 绝对运动 缺一不可 缺氧 生于忧患
 苦其心志 深思熟 杞人忧天 故弄玄虚 孤行 孤儿院 心不烦 想坏 磨坏 损坏 发慈悲
 唯恐 强不强 身体健康 广阔无垠 刻苦 绚烂 差不多 强调 强迫 强求 加强 强化 强行
 强于 较强 增强 僵强 健忘 健身 善于 当善 徒善 优劣 惟妙惟肖 亲朋好友 幸福生活
 美好愿望 追求幸福 顺便 顺理成章 有喜 明细 真体 渗透 穿透 看透 细微 细细
 你好 做好 好比 痛感 寡淡 点亮 轻易 适用 顺眼 顺心 适可 有劲
""".split())

NEGATORS = set("不 没 没有 无 未 别 非 勿 莫 毫无 并非 并未 绝不 从不 从未 难以 不会 不能 无法 不是".split())
DEGREES = set("很 太 非常 极 极其 十分 特别 超 最 更 再 挺 颇 格外 分外 尤其 何等 多么 "
              "如此 这般 万分 无比 极度 过分 异常 愈发 越 更加 最为 真是 真 好 太不".split())

POS_OK = {"a", "ad", "an", "ag", "i", "l", "v", "vd", "vn"}


def build_seed_tables():
    words = {}
    for tier, line in TIERS.items():
        for w in line.split():
            words.setdefault(w, tier)
    chars = {}
    for tier, line in CHAR_TIERS.items():
        for c in line.split():
            chars.setdefault(c, tier)
    return words, chars


SEED_WORDS, SEED_CHARS = build_seed_tables()


def clamp(v, lo=-3, hi=3):
    return max(lo, min(hi, v))


NEG_PREFIX = set("不没无未非别莫勿")


def _sum_chars(word):
    total = 0
    strongest = 0
    for c in word:
        v = SEED_CHARS.get(c)
        if v:
            total += v
            strongest = max(strongest, abs(v))
    # 必须含一个强情感字，否则「广播、强化、细节」这类词会被误判为正向
    if strongest < 2:
        return 0, False
    return total, True


def char_value(word):
    """按种子字合成词的情感值，返回 (value, 是否可用)。"""
    if len(word) < 2:
        return 0, False
    # 否定式合成词：不苦 / 无忧 / 无悔 —— 先翻转再衰减
    if word[0] in NEG_PREFIX:
        inner, ok = _sum_chars(word[1:])
        if ok:
            return clamp(round(-inner * 0.8)), True
    total, ok = _sum_chars(word)
    if not ok:
        return 0, False
    return clamp(round(total)), True


def normalize_word(word):
    """去掉分词里残留的空格/标点，返回可用于词表的写法或 None。"""
    w = re.sub(r"\s+", "", word)
    if not re.fullmatch(r"[\u4e00-\u9fa5]{2,6}", w):
        return None
    return w


def mine(entries):
    """统计候选词，产出词表。"""
    freq = collections.Counter()
    pos_of = collections.defaultdict(collections.Counter)
    ctx = collections.defaultdict(list)

    for e in entries:
        text = e["content"]
        for w, flag in pseg.cut(text):
            w = normalize_word(w)
            if not w or w in BLACKLIST:
                continue
            if w in SEED_WORDS:
                pass
            elif flag not in POS_OK:
                continue
            freq[w] += 1
            pos_of[w][flag] += 1
            if len(ctx[w]) < 3 and len(text) <= 60:
                ctx[w].append(e["id"])

    lexicon = []
    for w, n in freq.items():
        v = SEED_WORDS.get(w)
        if v is None:
            if n < 2:  # 只出现一次的词，多半是分词残片
                continue
            v, ok = char_value(w)
            if not ok:
                continue
        lexicon.append({
            "w": w,
            "v": v,
            "n": n,
            "pos": pos_of[w].most_common(1)[0][0] if pos_of[w] else "",
            "ex": ctx[w][:2],
        })

    lexicon.sort(key=lambda d: (-d["v"], -d["n"], d["w"]))
    return lexicon


def score_entries(entries, lex_map):
    """给每条记录算情感值。处理否定翻转与程度副词强化。"""
    out = []
    for e in entries:
        toks = [(w, f) for w, f in pseg.cut(e["content"])]
        total = 0.0
        hits = []
        seen = set()
        for i, (w, _f) in enumerate(toks):
            w = re.sub(r"\s+", "", w)
            if w not in lex_map or w in seen:
                continue
            seen.add(w)
            v = lex_map[w]

            # 否定：往左看两格
            negated = False
            for j in range(i - 1, max(-1, i - 3), -1):
                if toks[j][0] in NEGATORS:
                    negated = True
                    break
                if toks[j][0] in lex_map:
                    break
            # 程度：紧邻前一格
            degree = 1.0
            if i > 0 and toks[i - 1][0] in DEGREES:
                degree = 1.5

            val = -v * 0.8 if negated else v
            total += val * degree
            hits.append(w)

        out.append({
            "id": e["id"],
            "v": round(total, 1),
            "h": hits[:8],
        })
    return out


def main():
    with open(IN_PATH, encoding="utf-8") as f:
        entries = json.load(f)

    lexicon = mine(entries)
    lex_map = {d["w"]: d["v"] for d in lexicon}
    scored = score_entries(entries, lex_map)

    values = [s["v"] for s in scored]
    dist = {
        "正": sum(1 for v in values if v > 0.5),
        "中性": sum(1 for v in values if -0.5 <= v <= 0.5),
        "负": sum(1 for v in values if v < -0.5),
    }

    payload = {
        "meta": {
            "built": datetime.date.today().isoformat(),
            "entries": len(entries),
            "words": len(lexicon),
            "mean": round(sum(values) / len(values), 2),
            "dist": dist,
        },
        "words": lexicon,
        "entries": scored,
    }

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

    size = os.path.getsize(OUT_PATH) / 1024
    print(f"词典 {len(lexicon)} 词，记录 {len(entries)} 条，输出 {size:.0f} KB")
    print(f"均值 {payload['meta']['mean']}，分布 {dist}")
    for tier in (3, 2, 1, -1, -2, -3):
        pool = [d for d in lexicon if d["v"] == tier]
        print(f"\n[{tier:+d}] {len(pool)} 词: " + " ".join(f"{d['w']}{d['n']}" for d in pool[:24]))


if __name__ == "__main__":
    main()
