"""Small editorial contracts. Advice describes a question; cinema requires judgment."""
import argparse
import hashlib
import json
import re
import sys
from fractions import Fraction
from pathlib import Path

# (rule, diagnostic question, observable evidence to inspect)
COMMON = (
    ("objective", "观众看完要知道、感受或做什么？", "标注对应段落与可见／可听的具体证据"),
    ("sound", "对白、音乐和音效有主次吗？", "指出应独听的位置、声音进入的动机和可能遮挡对白的点"),
    ("continuity", "时间、空间和信息连续性有无刻意或无意的断裂？", "选跨镜头或跨场次接点，说明观众怎样读懂变化"),
)
CONTRACTS = {
    "film": (
        ("viewpoint", "观众现在跟谁？何时比角色多知道或少知道？", "标记视角建立与信息揭示段落"),
        ("performance", "哪个反应、停顿或动作完成情绪转折？", "标记选择的表演，说明不用替代镜头的原因"),
        ("scene_turn", "场次结束时，观众对人物或局势的理解改变了吗？", "标记转折，说明与下一场的因果或情绪关系"),
    ),
    "advertisement": (
        ("claim_evidence", "关键卖点有没有镜头支持，还是只靠文案喊出来？", "标记主张与演示；授权与事实需独立核对"),
        ("brand_recall", "如果观众只记住好看的镜头，会知道是谁在说话吗？", "指出产品或品牌和记忆点如何同场或互相呼应"),
        ("action", "需要行动时，观众明白做什么、去哪里吗？", "标记行动信息与可读区间；品牌片可说明为何不要求行动"),
    ),
    "animated_serial": (
        ("panel_read", "画面、字幕与对白能否按预期顺序被读到？", "标记信息密集的段落，检查视线、阅读时长和字号"),
        ("motion_story", "景别切换或运镜在推进动作／情绪，还是只制造运动？", "标记关键画格、运镜动机与有意静止处"),
        ("episode_hook", "集尾留下的是明确悬念，还是人为截断？", "标记本集回报和下一集的问题；独立篇可说明无需钩子"),
    ),
    "trailer": (
        ("promise", "预告许诺的类型和情绪与正片相符吗？", "标记题材承诺及可见证据"),
        ("escalation", "每次升级有新信息或情绪变化吗？", "标记铺垫、转折、留白和力点；不强制固定段落数"),
        ("spoiler", "需要保留的反转或结果，是否被镜头组合提前说破？", "标记揭示位置与明确不能泄露的事实"),
    ),
    "episode": (
        ("thread", "观众换线之后还能认出人物目标吗？", "标记叙事线出入点与回归线索"),
        ("closure", "单集是否兑现承诺，同时留下后续动力？", "标记局部结局和未解承诺"),
    ),
    "voice": (
        ("meaning", "去停顿或重复后，语义、强调和呼吸还成立吗？", "标记有意义的迟疑和需复听的拼接点"),
        ("illustration", "补画面在解释概念，还是盖住关键信息？", "标记画面与原声的对应关系"),
    ),
    "short": (
        ("entry", "开头给了可理解的观看理由吗？", "标记首次出现的目标、问题或变化"),
        ("payoff", "是否给了开头承诺的回报？", "标记回收点和不必要的重复"),
    ),
}

def contract(kind):
    if kind not in CONTRACTS:
        raise ValueError("unknown kind")
    return {"kind": kind,
            "film_delivery_requires_trusted_approval": kind == "film",
            "checks": [{"rule": key, "ask": q, "evidence": ev}
                       for key, q, ev in COMMON + CONTRACTS[kind]]}

def nonblank(v):
    return isinstance(v, str) and 0 < len(v.strip()) <= 3000

def fps_ok(rate):
    if type(rate) is int:
        return 1 <= rate <= 240
    if not isinstance(rate, str) or not re.fullmatch(r"[1-9][0-9]{0,5}/[1-9][0-9]{0,5}", rate):
        return False
    return 1 <= Fraction(rate) <= 240

def tone_payload(tone):
    return (isinstance(tone, dict) and all(nonblank(tone.get(k))
            for k in ("preview", "decision", "revision")))

def tone_digest(tone):
    if not tone_payload(tone):
        raise ValueError("tone must include nonempty preview, decision and revision")
    payload = {k: tone[k] for k in ("preview", "decision", "revision")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                      separators=(",", ":")).encode()).hexdigest()

def review(plan, approval=None):
    if not isinstance(plan, dict):
        return {"ok": False, "errors": ["plan must be an object"], "advice": [], "notes": []}
    kind, frames, fps = (plan.get(k) for k in ("kind", "frames", "fps"))
    phase = plan.get("phase", "delivery")
    errors, advice, notes, segment_ids = [], [], [], set()
    if not isinstance(kind, str) or kind not in CONTRACTS:
        errors.append("unknown kind")
    if type(frames) is not int or frames < 1 or not fps_ok(fps):
        errors.append("positive integer frames and valid project fps required")
    if phase not in ("preview", "delivery"):
        errors.append("phase must be preview or delivery")
    segments = plan.get("segments")
    if not isinstance(segments, list) or not segments:
        errors.append("at least one bounded segment is required")
        segments = []
    for idx, v in enumerate(segments):
        if (not isinstance(v, dict) or not nonblank(v.get("id"))
          or v["id"] in segment_ids or not nonblank(v.get("purpose"))
          or type(v.get("start")) is not int or type(v.get("end")) is not int
          or type(frames) is not int or not 0 <= v["start"] < v["end"] <= frames):
            errors.append(f"invalid/duplicate segment at index {idx}")
        else:
            segment_ids.add(v["id"])
    if kind == "film" and phase == "delivery":
        tone, pid = plan.get("tone"), plan.get("project_id")
        if (not tone_payload(tone) or not nonblank(pid) or
            not isinstance(approval, dict) or approval.get("project_id") != pid or
            approval.get("approved") is not True or approval.get("tone_sha256") != tone_digest(tone)):
            errors.append("film delivery requires separate trusted approval for this project's current tone")
    if isinstance(kind, str) and kind in CONTRACTS:
        rules = {r[0]: r for r in COMMON + CONTRACTS[kind]}
        evidence, overrides = {}, {}
        for key, result in (("evidence", evidence), ("overrides", overrides)):
            entries = plan.get(key, [])
            if not isinstance(entries, list):
                notes.append(f"{key} is not a list; ignored")
                continue
            for idx, v in enumerate(entries):
                if not isinstance(v, dict):
                    notes.append(f"ignored malformed {key}[{idx}]")
                    continue
                rule, why, seg = (v.get(k) for k in ("rule", "why", "segment"))
                if (not isinstance(rule, str) or rule not in rules or not nonblank(why) or
                    (key == "evidence" and (not isinstance(seg, str) or seg not in segment_ids))):
                    notes.append(f"ignored malformed {key}[{idx}]")
                    continue
                result.setdefault(rule, []).append({"why": why, **({"segment":seg} if key == "evidence" else {})})
        for rule, (_, ask, ev) in rules.items():
            state = "override" if rule in overrides else "documented" if rule in evidence else "unreviewed"
            advice.append({"rule": rule, "status": state, "ask": ask, "inspect": ev,
                           **({"evidence": evidence[rule]} if rule in evidence else {}),
                           **({"overrides": overrides[rule]} if rule in overrides else {})})
    return {"ok": not errors, "errors": errors, "advice": advice, "notes": notes,
            "meaning": "structural checks only; editorial evidence and rendered media need separate review"}

def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))

def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    c = sub.add_parser("contract"); c.add_argument("kind", choices=CONTRACTS)
    r = sub.add_parser("review"); r.add_argument("plan"); r.add_argument("--trusted-approval")
    d = sub.add_parser("tone-digest"); d.add_argument("plan")
    a = p.parse_args()
    try:
        if a.command == "list":
            out = {"kinds":list(CONTRACTS)}
        elif a.command == "contract":
            out = contract(a.kind)
        elif a.command == "tone-digest":
            out = {"tone_sha256":tone_digest(read(a.plan)["tone"])}
        else:
            out = review(read(a.plan), read(a.trusted_approval) if a.trusted_approval else None)
        # ASCII output travels unchanged through Windows terminals and MCP hosts.
        print(json.dumps(out,separators=(",",":")))
        return 0 if out.get("ok",True) else 2
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(json.dumps({"ok":False,"errors":[str(e)]}))
        return 2

if __name__ == "__main__":
    sys.exit(main())

