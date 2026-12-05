"""데일리 브리핑 — 분야별 핵심 이슈를 이슈당 1장으로 깊이 있게 정리 (지식 아카이브용).

구성: 농업·농협 합계 4개(각 1개 이상) + 정치·경제·국제사회·스포츠 합계 6개(각 1개 이상) = 최대 10장
흐름: 분야별 RSS 수집 → 교차보도 검증(2곳 이상) → 최근 3일 중복 제거
     → ①Gemini 이슈 선정 → ②Google 검색 근거로 내용 확장(실패 시 기사 제목 근거로만 확장 + 팩트체크)
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone

import requests

from .llm import ask_json, ask_json_grounded
from .news import UA, NewsItem, _parse_feed, _tokens

WEEK = "월화수목금토일"
STOP = {"뉴스", "속보", "단독", "종합", "오늘", "내일", "정부", "기자", "사진", "영상", "포토", "the", "and", "for", "with",
        "says", "new", "news"}

SYSTEM = """너는 개인 지식 아카이브용 '데일리 뉴스 브리핑' 편집자다.
목표: 분야별 핵심 이슈를 정확하고 담백하게, 나중에 다시 찾아봐도 이해되도록 정리한다.
반드시 지킬 규칙:
- 근거(기사·검색 결과)에 있는 사실만 쓴다. 숫자·날짜·이름·발언을 지어내지 않는다.
- 정치·쟁점 이슈는 각 측 입장을 균형 있게 쓰고, 평가·편들기·비꼼을 하지 않는다.
- 감탄사·이모지·유머 없이 간결한 명사형/‘~함·~임·~예정’ 문체.
- 같은 사건을 다룬 여러 기사는 하나의 이슈로 묶는다.
- '여당/야당', '전 대통령/현 대통령' 같은 관계·직함을 스스로 추론해 붙이지 않는다. 정당명·직함은 근거 기사에 쓰인 그대로 쓴다.
  (너의 사전 지식은 오래되었을 수 있다. 근거 기사가 최신 사실이다.)
- 개인 사생활 의혹(불륜 등)은 다루지 않는다.
출력은 JSON 하나만."""

SELECT = """[날짜] {date}
[최근 3일 브리핑에 실린 이슈(정치·경제·국제사회·스포츠) — 같은 사건은 '새로운 결정·수치·국면'이 없으면 다시 고르지 않음.
 농업·농협은 이 제한 없이 유사한 내용도 다시 골라도 됨(같은 기사만 아니면 됨)]
{recent}

[분야별 후보 기사 — 각 분야 안에서 여러 언론이 교차 보도한 순]
{candidates}

[분야별 선정 기준]
{focus}

할 일: 핵심 이슈를 고른다.
- 농업(agri)·농협(nh): 두 분야 합계 정확히 {agrinh}개, 각 1개 이상 (가능하면 각 {agrinh_half}개)
- 정치(politics)·경제(economy)·국제사회(world)·스포츠(sports): 네 분야 합계 정확히 {others}개, 각 1개 이상, 중요도에 따라 배분
- 후보가 부족한 분야는 있는 만큼만.
JSON: {{"one_line": "오늘을 한 문장으로(40자 이내)",
 "issues": [{{"key": "agri|nh|politics|economy|world|sports", "cand": [근거 후보 번호들], "headline": "28자 이내 제목"}}]}}"""

EXPAND = """[날짜] {date}
아래 이슈들을 각각 구체적으로 정리한다. {how}
각 이슈는 나중에 다시 읽어도 맥락을 알 수 있게, 무엇이·왜·어떻게·앞으로를 담는다.

{blocks}

JSON: {{"issues": [{{
  "id": "이슈 id 그대로",
  "headline": "28자 이내 제목(필요시 다듬기)",
  "background": "배경·경위 1~2문장(90자 이내)",
  "points": ["핵심 내용 4~5개, 각 50자 이내, 수치·주체·날짜 등 구체적으로"],
  "positions": "쟁점이 있으면 각 측 입장 요약(80자 이내), 없으면 빈 문자열",
  "outlook": "향후 일정·전망(60자 이내, 근거 없으면 빈 문자열)",
  "why": "의미·영향 한 줄(45자 이내). 제목을 되풀이하지 말고 '누구에게 어떤 영향인지'를 근거 사실에서 논리적으로 쓴다(새 사실·수치는 추가 금지)"
}}]}}"""

VERIFY = """너는 깐깐한 팩트체커다. 각 이슈 정리가 [근거]와 일치하는지 검토한다.
{blocks}
근거에 없는 숫자·이름·주장·전망, 과장, 정치적 편향 표현은 고치거나 지운다. 근거와 무관한 이슈는 drop=true.
특히 확인: ①'여당/야당'·'전/현' 직함을 근거 없이 붙였는지(있으면 근거의 정당명·직함으로 교체) ②각 측 입장이 근거와 반대로 서술됐는지
③why가 제목을 거의 그대로 되풀이하는지(그런 경우만 영향 중심으로 고쳐 씀; 근거 사실에서 논리적으로 도출된 영향은 유지) ④사생활 의혹이 섞였는지(있으면 해당 문장 삭제)
JSON: {{"results": [{{"id": "...", "drop": false, "background": "...", "points": ["..."], "positions": "...", "outlook": "...", "why": "..."}}]}}"""


def today_label(now: datetime) -> str:
    return f"{now.year}년 {now.month}월 {now.day}일 ({WEEK[now.weekday()]})"


def _fetch(url: str, cat: str, limit: int) -> list[NewsItem]:
    try:
        r = requests.get(url, headers=UA, timeout=20)
        r.raise_for_status()
        return _parse_feed(r.text, cat, limit)
    except Exception as e:
        print(f"[brief] feed fail {cat} {url[:80]}: {e}")
        return []


def _recent_overlap(item: NewsItem, recent_texts: list[str]) -> str | None:
    t = _tokens(item.title + " " + " ".join(item.related_titles[:3])) - STOP
    for r in recent_texts:
        common = t & (_tokens(r) - STOP)
        if len(common) >= 3 or (len(common) >= 2 and len(t) <= 6):
            return ", ".join(sorted(common)[:3])
    return None


def collect(cfg: dict, recent_texts: list[str], used_links: set) -> dict[str, list[NewsItem]]:
    """분야별 후보: 교차보도 검증(min_sources) + 최근 3일 중복 제외 + 분야 내 화제성 정렬."""
    b = cfg["briefing"]
    now = datetime.now(timezone.utc)
    out = {}
    for sec in b["sections"]:
        items: list[NewsItem] = []
        for url in sec["feeds"]:
            items += _fetch(url, sec["key"], b.get("max_items_per_feed", 40))
            time.sleep(0.4)
        items = [i for i in items if i.link not in used_links and (not i.published or
                 (now - i.published).total_seconds() <= b.get("lookback_hours", 30) * 3600)]
        # 같은 사건(키워드 3개 이상 겹침)을 다룬 다른 언론사를 합산 → 교차보도 수
        toks = [_tokens(i.title + " " + " ".join(i.related_titles)) - STOP for i in items]
        for x, ix in enumerate(items):
            for y, iy in enumerate(items):
                if x != y and len(toks[x] & toks[y]) >= 3:
                    ix.sources |= {iy.source}
                    ix.related_titles = (ix.related_titles + [iy.title])[:8]
        avoid = [k.lower() for k in b.get("avoid_keywords", []) + sec.get("avoid_keywords", [])]
        verified, single, seen = [], [], []
        for it in sorted(items, key=lambda i: (i.n_sources, i.published or now), reverse=True):
            text = (it.title + " " + " ".join(it.related_titles)).lower()
            if any(k in text for k in avoid):
                continue
            hit = _recent_overlap(it, recent_texts) if sec.get("dedupe", True) else None
            if hit:
                print(f"[brief] 최근 3일 중복 제외({hit}): {it.title}")
                continue
            t = _tokens(it.title) - STOP
            if any(len(t & s) >= max(2, len(t) // 2) for s in seen):
                continue
            seen.append(t)
            (verified if it.n_sources >= b.get("min_sources", 2) else single).append(it)
        # 교차보도 기사 우선, 부족하면(농업·농협 등 보도량 적은 분야) 단독 보도로 보충
        need = sec.get("min_candidates", 4)
        cands = verified + (single[: max(0, need - len(verified))] if sec.get("allow_single", False) else [])
        out[sec["key"]] = cands[: sec.get("max_candidates", 12)]
        print(f"[brief] {sec['name']}: 수집 {len(items)} → 교차검증 {len(verified)} / 후보 {len(out[sec['key']])}")
    return out


def _cand_text(cands: dict[str, list[NewsItem]], names: dict) -> tuple[str, list[NewsItem]]:
    flat, lines = [], []
    for key, items in cands.items():
        lines.append(f"\n## {names[key]} ({key})")
        for it in items:
            idx = len(flat)
            flat.append(it)
            lines.append(f"[{idx}] ({it.n_sources}개 언론: {', '.join(sorted(it.sources)[:4])}) {it.title}"
                         + (f"\n     관련: {' / '.join(it.related_titles[:4])}" if it.related_titles else "")
                         + (f"\n     요약: {it.summary[:220]}" if it.summary else ""))
    return "\n".join(lines), flat


def _evidence(idx_list, flat) -> str:
    ev = []
    for i in idx_list:
        if 0 <= i < len(flat):
            it = flat[i]
            ev += [it.title, *it.related_titles[:6]] + ([it.summary[:300]] if it.summary else [])
    return "\n".join(f"- {e}" for e in dict.fromkeys(ev) if e)


def _idx(v) -> list[int]:
    if isinstance(v, list):
        return [int(x) for x in v if str(x).strip().isdigit()]
    return [int(x) for x in re.findall(r"\d+", str(v))]


def _allocate(issues: list[dict], b: dict) -> list[dict]:
    """개수 규칙 강제: 농업+농협 = agri_nh_total(각 1↑), 나머지 4분야 = others_total(각 1↑)."""
    def trim(group_keys, total):
        g = [i for i in issues if i["key"] in group_keys]
        while len(g) > total:
            counts = {k: sum(1 for i in g if i["key"] == k) for k in group_keys}
            k = max(counts, key=counts.get)            # 가장 많은 분야의 마지막 이슈부터 제거
            for j in range(len(g) - 1, -1, -1):
                if g[j]["key"] == k:
                    g.pop(j); break
        return g
    order = [s["key"] for s in b["sections"]]
    kept = trim(("agri", "nh"), b["agri_nh_total"]) + trim(("politics", "economy", "world", "sports"), b["others_total"])
    return sorted(kept, key=lambda i: order.index(i["key"]))


def build(cfg: dict, recent_texts: list[str], used_links: set) -> dict:
    b = cfg["briefing"]
    names = {s["key"]: s["name"] for s in b["sections"]}
    now = datetime.now()
    date = today_label(now)
    cands = collect(cfg, recent_texts, used_links)
    text, flat = _cand_text(cands, names)

    # ① 이슈 선정
    nodedupe = tuple(f"[{s['name']}]" for s in b["sections"] if not s.get("dedupe", True))
    recent_for_llm = [r for r in recent_texts if not r.startswith(nodedupe)]
    focus = "\n".join(f"- {s['name']}: {s['focus']}" for s in b["sections"] if s.get("focus"))
    sel = ask_json(SELECT.format(focus=focus or "(없음)", date=date, recent="\n".join(f"- {r}" for r in recent_for_llm[-40:]) or "(없음)",
                                 candidates=text, agrinh=b["agri_nh_total"], agrinh_half=b["agri_nh_total"] // 2,
                                 others=b["others_total"]), cfg, SYSTEM)
    if isinstance(sel, list):
        sel = sel[0]
    issues = []
    for n, it in enumerate(sel.get("issues", [])):
        if it.get("key") in names:
            it["cand"] = [i for i in _idx(it.get("cand", [])) if 0 <= i < len(flat)]
            it["id"] = f"{it['key']}-{n}"
            issues.append(it)
    issues = _allocate(issues, b)

    # ② 내용 확장: 검색 근거 사용 → 실패 시 기사 근거만으로 확장 후 팩트체크
    blocks = "\n\n".join(f"### {i['id']} [{names[i['key']]}] {i['headline']}\n[관련 보도]\n{_evidence(i['cand'], flat)}"
                         for i in issues)
    grounded, webs = False, []
    if b.get("use_search", True):
        try:
            exp, webs = ask_json_grounded(EXPAND.format(
                date=date, blocks=blocks,
                how="Google 검색으로 각 이슈의 최신 기사를 찾아 확인된 사실만 쓴다. 관련 보도와 다른 내용이면 관련 보도를 우선한다."),
                cfg, SYSTEM)
            grounded = True
        except Exception as e:
            print(f"[brief] ⚠️ 검색 근거 확장 실패 → 기사 근거로만 정리. 원인: {e}")
    if not grounded:
        exp = ask_json(EXPAND.format(date=date, blocks=blocks,
                                     how="반드시 [관련 보도]에 있는 내용만 쓴다. 근거가 부족하면 항목을 짧게 쓴다."), cfg, SYSTEM)
    exp = exp.get("issues", []) if isinstance(exp, dict) else exp
    by_id = {e.get("id"): e for e in exp if isinstance(e, dict)}
    for i in issues:
        e = by_id.get(i["id"], {})
        for k in ("headline", "background", "points", "positions", "outlook", "why"):
            if e.get(k):
                i[k] = e[k]
        i.setdefault("points", [])

    if True:                              # 팩트체크: 기사 근거와 대조(검색 근거 사용 시에도 정당·직함·입장 오류 점검)
        vb = "\n\n".join(f"### {i['id']}\n[정리] " + json.dumps({k: i.get(k) for k in ("background", "points", "positions", "outlook", "why")},
                                                              ensure_ascii=False) + f"\n[근거]\n{_evidence(i['cand'], flat)}" for i in issues)
        try:
            note = ("\n[주의] 이 정리는 Google 검색으로 확인한 내용이 포함되어 있다. [근거] 목록에 없는 세부 수치·내용은 "
                    "그 자체로 지우지 말고, 아래 ①~④ 항목과 근거와의 명백한 모순만 고친다.\n") if grounded else ""
            res = ask_json(VERIFY.format(blocks=note + vb), cfg, "출력은 JSON 하나만.")
            for r in (res.get("results", []) if isinstance(res, dict) else res):
                tgt = next((i for i in issues if i["id"] == r.get("id")), None)
                if not tgt:
                    continue
                if r.get("drop"):
                    tgt["_drop"] = True
                    continue
                for k in ("background", "points", "positions", "outlook", "why"):
                    if k in r and r[k] is not None:
                        tgt[k] = r[k]
        except Exception as e:
            print(f"[verify] 건너뜀: {e}")

    out = []
    for i in issues:
        if i.get("_drop"):
            print(f"[verify] 제외: {i.get('headline')}")
            continue
        src = sorted({s for c in i["cand"] for s in flat[c].sources})
        i.update(sources=src[:4], n_sources=len(src), links=[flat[c].link for c in i["cand"]][:3],
                 cand_titles=[flat[c].title for c in i["cand"]][:3],
                 points=[p for p in i.get("points", []) if p][:5])
        out.append(i)
    return {"date": date, "one_line": sel.get("one_line", ""), "issues": out, "grounded": grounded,
            "web_sources": sorted({w.get("title", "") for w in webs if w.get("title")})[:10]}


def caption(brief: dict, cfg: dict) -> str:
    """지식 아카이브용 캡션: 이슈별 제목 + 핵심 요약 + 출처 (인스타 2,200자 제한에 맞춰 자동 조절)."""
    names = {s["key"]: s["name"] for s in cfg["briefing"]["sections"]}
    tags = " ".join(cfg["briefing"].get("hashtags", []))
    head = f"📌 {brief['date']} 데일리 브리핑\n{brief.get('one_line', '')}\n"
    tail = "\n※ 여러 언론 보도를 교차 확인해 자동 정리했습니다. 세부 내용은 원문을 확인하세요.\n" + tags
    n = max(1, len(brief["issues"]))
    for per in (190, 160, 130, 100, 80):                  # 이슈당 요약 길이를 줄여가며 2,200자에 맞춤
        parts = []
        for k, i in enumerate(brief["issues"], 1):
            summ = i.get("background") or ""
            if i.get("points"):
                summ = (summ + " " if summ else "") + " / ".join(i["points"][:2])
            summ = summ if len(summ) <= per else summ[: per - 1] + "…"
            src = ", ".join(i.get("sources", [])[:3])
            parts.append(f"\n{k}. [{names[i['key']]}] {i['headline']}\n{summ}\n(출처: {src})")
        text = head + "".join(parts) + "\n" + tail
        if len(text) <= 2200:
            return text
    return text[:2200]
