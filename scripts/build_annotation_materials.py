#!/usr/bin/env python3
"""Render readable, fictional annotation materials for #2182.

Materials are deterministic from the same seed as the evaluation rows.
Every pair gets a unique business evidence narrative ending in
"反馈记录 F-<demand>-<candidate>".  Independent annotator sessions read
only one batch plus docs/ANNOTATION-SPEC.md; they never see production_score,
production_rank, prior labels or the raw feedback-event code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.generate_eval_set import (  # noqa: E402
    CARDS_PATH,
    CANDIDATES_PATH,
    EXCLUDED_PATH,
    MATERIALS_DIR,
    build_base,
)

BATCH_SIZE = 25
MATERIALS_VERSION = "ann-materials-2"

TRACKS = (
    "企业服务", "消费零售", "医疗健康", "先进制造", "文化教育", "物流供应链",
    "金融服务", "能源环保", "农业食品", "信息技术", "文旅酒店", "汽车出行",
)
MARKETS = ("华东", "华南", "华北", "华中", "西部", "海外")
COOPS = ("渠道代理", "联合营销", "技术合作", "供应链采购", "投资孵化")
TAGS = (
    "数字化转型", "品牌营销", "会员运营", "SaaS 交付", "数据治理", "供应链金融",
    "跨境贸易", "智能制造", "绿色低碳", "内容运营", "私域增长", "渠道管理",
    "产品共创", "联合活动", "行业研究", "人才培训", "合规咨询", "仓储物流",
    "支付结算", "客户成功", "出海服务", "产业园区", "投资并购", "标准制定",
)
ORG_TYPES = ("产业园区运营方", "品牌方", "渠道服务商", "成长型企业", "区域经销商", "平台服务商")
BUDGETS = ("20–50 万元", "50–100 万元", "100–300 万元", "300 万元以上", "暂未确定")
TIMELINES = ("一个月内启动", "本季度内启动", "半年内启动", "明年上半年启动")
REASONS = ("赛道不符", "合作方式无法匹配", "区域覆盖不足", "阶段目标不一致", "预算与投入不匹配")

CHANNELS = ("站内信", "电话回访", "线下拜访", "平台工单", "微信沟通", "邮件")
AMBIGUOUS_RATE = 0.08
AMBIGUOUS_NOTES = {
    0: (
        "会员表示“暂不考虑”，经理复核记录“暂缓”，候选仍在观察名单。反馈记录 {fid}。",
        "经理复核后未推进，备注“预算与投入不匹配”，会员未再回复。反馈记录 {fid}。",
    ),
    1: (
        "会员回复“稍后了解”，经理口头同意推荐，但系统尚未登记采纳；尚无进一步动作。反馈记录 {fid}。",
        "会员表示愿意进一步了解，经理已转交资料，尚未提交复核结论。反馈记录 {fid}。",
    ),
    2: (
        "经理复核采纳并发出对接邀请，对方尚未回复；撮合流程未开始。反馈记录 {fid}。",
        "会员认可候选，经理完成采纳登记；对接时间未定，尚无撮合记录。反馈记录 {fid}。",
    ),
    3: (
        "经理采纳后双方进入撮合流程，首次会议尚未排期。反馈记录 {fid}。",
        "双方已进入撮合，对接人已交换，会议时间待定。反馈记录 {fid}。",
    ),
}
REJECT_PHRASES = ("暂不考虑", "目前不推进", "没有合作意向", "不需要此类服务", "不感兴趣", "先不看了")
INTEREST_PHRASES = ("愿意进一步了解", "可以安排一次沟通", "希望看到更多落地案例", "稍后了解", "先保持联系", "请转交资料")
DATE_START = datetime(2026, 6, 1, 9, 0)
DATE_END = datetime(2026, 11, 20, 19, 0)

LEVEL_FOR_EVENT = {
    "rejected_or_not_interested": 0,
    "member_interested": 1,
    "manager_adopted": 2,
    "matchmaking_or_deal": 3,
}

LEVEL_KEYWORDS = {
    0: ("驳回", "不感兴趣", "关闭", "暂不考虑", "不推进", "未推进", "没有合作意向", "不需要", "先不看"),
    1: ("感兴趣", "兴趣", "了解", "沟通", "联系", "资料", "关注", "保持"),
    2: ("采纳", "推荐清单", "对接邀请"),
    3: ("撮合", "成交", "首次对接", "会议"),
}

OBJECTS = (
    "候选的{track}背景与{markets}覆盖",
    "候选在{markets}的落地案例与{coop}经验",
    "候选的{track}项目经验与{topic}方向",
    "需求卡的{topic}方向与候选的{coop}方式",
    "候选近期的活跃度与历史对接成功率",
    "候选在{topic}上的案例与{coop}资源",
)

LEVEL_OBSERVATIONS = {
    0: (
        "{date}，会员在{channel}回复“{phrase}”；经理复核后驳回，备注“{reason}”；{obj}与需求不匹配，配对关闭。反馈记录 {fid}。",
        "{date}，经理复核后驳回 {candidate_pid}，备注“{reason}”；会员未再表达合作意向；{obj}不再推进。反馈记录 {fid}。",
        "{date}，运营在{channel}回访，会员明确表示“{phrase}”；{obj}无法满足当前需求，未进入复核。反馈记录 {fid}。",
        "{date}，会员要求关闭该推荐；经理复核记录“{reason}”，并确认{obj}不符合；配对关闭。反馈记录 {fid}。",
        "{date}，会员在{channel}直接拒绝进一步沟通；经理复核驳回，理由为“{reason}”；{obj}被移出候选池。反馈记录 {fid}。",
        "{date}，经理复核后判定{reason}；会员回复“{phrase}”；{obj}，配对关闭。反馈记录 {fid}。",
        "{date}，会员经理在{channel}确认会员“{phrase}”；复核结论为驳回，备注“{reason}”；{obj}不再跟进。反馈记录 {fid}。",
        "{date}，会员查看{obj}后表示“{phrase}”；经理复核驳回，记录“{reason}”；配对关闭。反馈记录 {fid}。",
    ),
    1: (
        "{date}，会员在{channel}点击“感兴趣”并留言“{phrase}”；{obj}是会员关注点；经理尚未复核，未进入推荐清单。反馈记录 {fid}。",
        "{date}，会员回复“{phrase}”，并要求经理转交{obj}的资料；尚无正式采纳记录。反馈记录 {fid}。",
        "{date}，会员主动询问{obj}的合作方式，表示愿意进一步沟通；经理尚未提交复核。反馈记录 {fid}。",
        "{date}，会员在{channel}回复“稍后了解”，要求保留{obj}的资料；经理未登记采纳。反馈记录 {fid}。",
        "{date}，经理口头同意推荐 {candidate_pid}，但系统未登记采纳；会员表示愿意进一步了解{obj}。反馈记录 {fid}。",
        "{date}，会员查看{obj}后留下“先保持联系”的意向；经理仅转交资料，尚未采纳。反馈记录 {fid}。",
        "{date}，会员在{channel}表示“可以安排一次沟通”，并询问{obj}；尚无采纳记录。反馈记录 {fid}。",
        "{date}，会员对{obj}表示兴趣，要求补充案例；经理未提交复核。反馈记录 {fid}。",
    ),
    2: (
        "{date}，会员表示认可{obj}；经理复核后采纳 {candidate_pid}，加入推荐清单；撮合流程尚未开始。反馈记录 {fid}。",
        "{date}，经理复核采纳并发出对接邀请，对方已接受；{obj}进入对接准备，撮合流程尚未登记。反馈记录 {fid}。",
        "{date}，会员愿意推进，经理完成采纳登记并补充对接角色；{obj}等待排期，尚未进入撮合。反馈记录 {fid}。",
        "{date}，经理复核后采纳 {candidate_pid}，推荐理由为{obj}；撮合记录尚未产生。反馈记录 {fid}。",
        "{date}，会员确认{obj}符合需求；经理采纳并加入推荐清单，尚未发出对接邀请。反馈记录 {fid}。",
        "{date}，经理复核采纳，安排后续对接；双方尚未进入撮合流程。反馈记录 {fid}。",
        "{date}，会员表示愿意合作，经理采纳并登记；{obj}等待对接排期，撮合未开始。反馈记录 {fid}。",
        "{date}，经理复核后采纳 {candidate_pid}；会员已收到推荐，{obj}进入准备阶段，尚无撮合记录。反馈记录 {fid}。",
    ),
    3: (
        "{date}，经理采纳后，双方已进入撮合流程；首次对接会议已排期，尚未成交。反馈记录 {fid}。",
        "{date}，双方已进入撮合，完成首次对接沟通；{obj}进入后续排期，成交凭证尚未回填。反馈记录 {fid}。",
        "{date}，候选进入撮合流程，双方约定后续对接；尚未成交。反馈记录 {fid}。",
        "{date}，双方已成交，成交凭证已回填；撮合记录完整。反馈记录 {fid}。",
        "{date}，经理采纳后双方进入撮合，首次会议已完成；{obj}等待下一阶段。反馈记录 {fid}。",
        "{date}，双方进入撮合并完成首轮洽谈；尚未签约。反馈记录 {fid}。",
        "{date}，候选已进入撮合流程，双方安排实地对接；尚未成交。反馈记录 {fid}。",
        "{date}，双方已完成撮合登记并召开首次会议；成交待回填。反馈记录 {fid}。",
    ),
}


def _text(rng: random.Random, options: tuple[str, ...]) -> str:
    return options[rng.randrange(len(options))]


def _codes(values, table: tuple[str, ...]) -> list[str]:
    return [table[int(value[1:]) - 1] for value in sorted(values)]


def build_cards_and_candidates() -> tuple[dict, dict]:
    rows, _feedback, demands, candidates, _excluded = build_base()
    rng = random.Random(20261126)
    cards = {}
    for demand in demands:
        track = TRACKS[demand["track"]]
        markets = _codes(demand["markets"], MARKETS)
        coops = _codes(demand["coops"], COOPS)
        tags = _codes(demand["tags"], TAGS)
        cards[demand["pid"]] = {
            "demand_pid": demand["pid"],
            "title": f"{track}渠道与生态合作需求",
            "org_type": _text(rng, ORG_TYPES),
            "industry": track,
            "markets": markets,
            "cooperation": coops,
            "topics": tags,
            "need": (
                f"寻找{track}方向的{('、'.join(coops))}伙伴，覆盖{'、'.join(markets)}市场，"
                f"重点关注{'、'.join(tags[:2])}。"
            ),
            "budget": _text(rng, BUDGETS),
            "timeline": _text(rng, TIMELINES),
        }
    profiles = {}
    for candidate in candidates:
        profiles[candidate["pid"]] = {
            "candidate_pid": candidate["pid"],
            "org": f"虚构企业 {candidate['pid']}",
            "industry": TRACKS[candidate["track"]],
            "markets": _codes(candidate["markets"], MARKETS),
            "cooperation": _codes(candidate["coops"], COOPS),
            "topics": _codes(candidate["tags"], TAGS),
            "activity": f"近 90 天活跃度 {candidate['activity']:.0f}",
            "history": f"历史对接成功率 {candidate['history']:.0f}%",
            "events": "近一年未参与平台活动"
            if not candidate["event"]
            else f"近一年参与 {max(1, round(candidate['event'] / 20))} 次平台活动",
        }
    return cards, profiles


def render_evidence(level: int, demand: dict, candidate: dict, profile: dict, rng: random.Random) -> tuple[str, str]:
    fid = f"F-{demand['pid']}-{candidate['pid']}"
    date = DATE_START + timedelta(
        days=rng.randrange((DATE_END - DATE_START).days + 1),
        minutes=rng.randrange(9 * 60),
    )
    obj = _text(rng, OBJECTS).format(
        track=profile["industry"],
        markets="、".join(profile["markets"]),
        coop="、".join(profile["cooperation"]),
        topic="、".join(profile["topics"][:2]),
    )
    template = _text(rng, LEVEL_OBSERVATIONS[level])
    if rng.random() < AMBIGUOUS_RATE:
        template = _text(rng, AMBIGUOUS_NOTES[level])
    text = template.format(
        date=date.strftime("%Y-%m-%d %H:%M"),
        channel=_text(rng, CHANNELS),
        phrase=_text(rng, REJECT_PHRASES if level == 0 else INTEREST_PHRASES),
        reason=_text(rng, REASONS),
        obj=obj,
        candidate_pid=candidate["pid"],
        fid=fid,
    )
    return fid, text


def demands_by_pid(demands: list[dict]) -> dict:
    return {row["pid"]: row for row in demands}


def candidates_by_pid(candidates: list[dict]) -> dict:
    return {row["pid"]: row for row in candidates}


def render_excluded(excluded: list[dict]) -> bytes:
    lines = [
        json.dumps(
            {
                "demand_pid": row["demand_pid"],
                "candidate_pid": row["candidate_pid"],
                "feedback_event": row["feedback_event"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        for row in excluded
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def build_outputs() -> tuple[dict[str, bytes], dict]:
    rows, feedback, demands, candidates, excluded = build_base()
    cards, profiles = build_cards_and_candidates()
    demand_map = demands_by_pid(demands)
    candidate_map = candidates_by_pid(candidates)
    rng = random.Random(20261127)
    by_demand: dict[str, list[dict]] = {}
    for row in rows:
        level = LEVEL_FOR_EVENT[row["feedback_event"]]
        fid, evidence = render_evidence(
            level, demand_map[row["demand_pid"]],
            candidate_map[row["candidate_pid"]], profiles[row["candidate_pid"]], rng,
        )
        by_demand.setdefault(row["demand_pid"], []).append(
            {
                "candidate_pid": row["candidate_pid"],
                "candidate": profiles[row["candidate_pid"]],
                "feedback_id": fid,
                "evidence": evidence,
                "level": level,
            }
        )
    for pairs in by_demand.values():
        pairs.sort(key=lambda item: item["candidate_pid"])

    demand_ids = sorted(by_demand)
    batches = []
    for index in range(0, len(demand_ids), BATCH_SIZE):
        chunk = demand_ids[index : index + BATCH_SIZE]
        batches.append(
            {
                "materials_version": MATERIALS_VERSION,
                "batch": len(batches) + 1,
                "demands": [
                    {"card": cards[demand_pid], "pairs": by_demand[demand_pid]}
                    for demand_pid in chunk
                ],
            }
        )

    def card_line(card: dict) -> str:
        return (
            f"{card['demand_pid']} | {card['industry']} | 市场 {'、'.join(card['markets'])} | "
            f"合作 {'、'.join(card['cooperation'])} | 话题 {'、'.join(card['topics'])} | "
            f"预算 {card['budget']} | 时间 {card['timeline']} | 需求 {card['need']}"
        )

    def pair_line(pair: dict) -> str:
        candidate = pair["candidate"]
        return (
            f"{pair['candidate_pid']} | {candidate['industry']} | 市场 {'、'.join(candidate['markets'])} | "
            f"合作 {'、'.join(candidate['cooperation'])} | {candidate['activity']} | {candidate['history']} | "
            f"{candidate['events']} | 反馈记录 {pair['feedback_id']} | 证据：{pair['evidence']}"
        )

    outputs: dict[str, bytes] = {}
    for batch in batches:
        lines = [
            f"# 匹配校准标注材料 batch {batch['batch']:02d}/{len(batches)}（{MATERIALS_VERSION}）",
            "# 每张需求卡下列出 20 个配对。证据是业务系统中已经发生的事实记录；",
            "# 请按 docs/ANNOTATION-SPEC.md 的相关性等级定义，独立给出 0/1/2/3。",
            "",
        ]
        for demand in batch["demands"]:
            lines.append(card_line(demand["card"]))
            for pair in demand["pairs"]:
                lines.append(pair_line(pair))
            lines.append("")
        path = MATERIALS_DIR / f"batch-{batch['batch']:02d}.txt"
        outputs[path.name] = "\n".join(lines).encode("utf-8")

    manifest = validate_and_manifest(batches, by_demand, outputs, excluded, feedback)
    outputs["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    outputs[EXCLUDED_PATH.name] = render_excluded(excluded)
    return outputs, manifest


def validate_and_manifest(batches, by_demand, outputs, excluded, feedback) -> dict:
    pairs = [pair for demand in by_demand.values() for pair in demand]
    if len(by_demand) != 200:
        raise AssertionError(f"expected 200 demand cards, got {len(by_demand)}")
    if len(pairs) != 4000:
        raise AssertionError(f"expected 4000 pairs, got {len(pairs)}")
    if len({pair["candidate_pid"] for pair in pairs}) != 385:
        raise AssertionError("candidate count changed")
    if any(len(demand) != 20 for demand in by_demand.values()):
        raise AssertionError("a demand does not have exactly 20 pairs")

    evidences = [pair["evidence"] for pair in pairs]
    fids = [pair["feedback_id"] for pair in pairs]
    if len(set(evidences)) != 4000:
        raise AssertionError("evidence narratives are not unique")
    if len(set(fids)) != 4000:
        raise AssertionError("feedback ids are not unique")
    normalized = set(re.sub(r"F-D\d{4}-C\d{4}|\d+", "#", item) for item in evidences)
    if len(normalized) < 600:
        raise AssertionError(f"normalized evidence diversity too low: {len(normalized)}")

    by_level = {}
    for pair in pairs:
        level = pair["level"]
        by_level[level] = by_level.get(level, 0) + 1
        if not any(word in pair["evidence"] for word in LEVEL_KEYWORDS[level]):
            raise AssertionError(f"level {level} evidence lacks a level keyword: {pair['feedback_id']} :: {pair['evidence']}")
    if set(by_level) != {0, 1, 2, 3}:
        raise AssertionError(f"not all levels present: {by_level}")

    if len(excluded) != feedback["no_feedback_excluded"]:
        raise AssertionError(
            f"excluded count mismatch: file={len(excluded)} summary={feedback['no_feedback_excluded']}"
        )
    if len({(row["demand_pid"], row["candidate_pid"]) for row in excluded}) != len(excluded):
        raise AssertionError("duplicate excluded pairs")

    manifest = {
        "materials_version": MATERIALS_VERSION,
        "batches": len(batches),
        "demands": len(by_demand),
        "pairs": len(pairs),
        "by_level": dict(sorted(by_level.items())),
        "unique_evidence": len(set(evidences)),
        "normalized_unique": len(normalized),
        "excluded_pairs": len(excluded),
        "files": {
            name: hashlib.sha256(payload).hexdigest()
            for name, payload in sorted(outputs.items())
        },
    }
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare rendered bytes with disk")
    args = parser.parse_args()

    outputs, manifest = build_outputs()
    if args.check:
        for name, payload in outputs.items():
            if name == EXCLUDED_PATH.name:
                path = EXCLUDED_PATH
            else:
                path = MATERIALS_DIR / name
            if not path.exists() or path.read_bytes() != payload:
                print(f"FAIL: {path} differs")
                return 1
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0

    for name, payload in outputs.items():
        if name == EXCLUDED_PATH.name:
            path = EXCLUDED_PATH
        else:
            path = MATERIALS_DIR / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
