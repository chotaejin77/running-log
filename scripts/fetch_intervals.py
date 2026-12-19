"""Intervals.icu에서 러닝·트레일러닝·등산 활동의 요약 + 초 단위 스트림을 받아 data/runs/ 에 저장한다.

- 공개 저장소이므로 위치 정보(GPS 좌표, 지도 polyline 등)는 저장하지 않는다.
- 이미 받은 활동은 건너뛴다. 단, 최근 2일 활동은 다시 받는다(분석이 늦게 끝나는 경우 대비).

환경변수
  INTERVALS_API_KEY  (필수, GitHub Secret)
  ATHLETE_ID         예: i631177
  BACKFILL_DAYS      처음/수동 실행 시 며칠 전까지 볼지 (기본 45)
"""
import base64
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://intervals.icu/api/v1"
RUN_TYPES = {"Run", "VirtualRun", "TrailRun", "Hike", "RockClimbing"}
# Zepp에서 등산이 Walk로 들어오는 경우가 있어, 오르막이 큰 Walk는 등산으로 보고 같이 받는다
WALK_AS_HIKE_MIN_GAIN_M = 150


def wanted(a):
    if a.get("type") in RUN_TYPES:
        return True
    if a.get("type") == "Walk":
        return (a.get("total_elevation_gain") or 0) >= WALK_AS_HIKE_MIN_GAIN_M
    return False
LOCATION_HINTS = ("lat", "lng", "polyline", "map", "location", "route")
DROP_STREAMS = {"latlng"}

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "runs"


def get(path, params=None):
    key = os.environ["INTERVALS_API_KEY"]
    url = f"{API}{path}"
    if params:
        url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
    token = base64.b64encode(f"API_KEY:{key}".encode()).decode()
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Basic {token}",
            "User-Agent": "running-log-fetch/1.0 (github.com/chotaejin77/running-log)",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        print(f"HTTP {e.code} {path} → {body}")
        raise


def strip_location(obj):
    if isinstance(obj, dict):
        return {
            k: strip_location(v)
            for k, v in obj.items()
            if not any(h in k.lower() for h in LOCATION_HINTS)
        }
    if isinstance(obj, list):
        return [strip_location(v) for v in obj]
    return obj


def sampling_report(streams):
    t = streams.get("time")
    if not t or len(t) < 2:
        return None
    gaps = [b - a for a, b in zip(t, t[1:])]
    gaps_sorted = sorted(gaps)
    return {
        "points": len(t),
        "duration_s": t[-1] - t[0],
        "median_gap_s": gaps_sorted[len(gaps_sorted) // 2],
        "max_gap_s": gaps_sorted[-1],
        "share_1s": round(sum(1 for g in gaps if g <= 1) / len(gaps), 3),
    }


def main():
    athlete = os.environ.get("ATHLETE_ID", "i631177")
    days = int(os.environ.get("BACKFILL_DAYS") or 45)
    today = dt.date.today()
    oldest = (today - dt.timedelta(days=days)).isoformat()
    newest = (today + dt.timedelta(days=1)).isoformat()

    OUT.mkdir(parents=True, exist_ok=True)
    have = {p.stem.split("_", 1)[1] for p in OUT.glob("*.json")}
    recent_cutoff = (today - dt.timedelta(days=2)).isoformat()

    acts = get(f"/athlete/{athlete}/activities", {"oldest": oldest, "newest": newest})
    runs = [a for a in acts if wanted(a)]
    from collections import Counter
    print("전체 활동 유형:", dict(Counter(a.get("type") for a in acts)))
    print(f"활동 {len(acts)}건 중 대상(러닝·트레일·등산·클라이밍) {len(runs)}건 ({oldest}~)")

    saved, report_lines = 0, []
    for a in runs:
        aid = str(a["id"])
        day = (a.get("start_date_local") or "")[:10]
        if "_note" in a:
            print(f"  {day} {aid}: API 제공 안 됨 ({a['_note']})")
            continue
        if aid in have and day < recent_cutoff:
            continue
        try:
            detail = get(f"/activity/{aid}", {"intervals": "true"})
            raw = get(f"/activity/{aid}/streams.json")
        except urllib.error.HTTPError as e:
            print(f"  {day} {aid}: HTTP {e.code} — 건너뜀")
            continue

        streams = {
            s["type"]: s.get("data")
            for s in raw
            if s.get("type") not in DROP_STREAMS
        }
        rep = sampling_report(streams)
        record = {
            "id": aid,
            "date": day,
            "fetched_at": dt.datetime.utcnow().isoformat() + "Z",
            "sampling": rep,
            "summary": strip_location(detail),
            "streams": streams,
        }
        path = OUT / f"{day}_{aid}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        saved += 1
        line = f"{day} {aid} {a.get('type')} streams={sorted(streams)} sampling={rep}"
        print("  저장:", line)
        report_lines.append(line)

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write(f"### Intervals 수집: 러닝 {len(runs)}건 확인, {saved}건 저장\n\n")
            for line in report_lines:
                f.write(f"- `{line}`\n")
    print(f"완료: {saved}건 저장")


if __name__ == "__main__":
    if not os.environ.get("INTERVALS_API_KEY"):
        print("::warning::INTERVALS_API_KEY가 없습니다 (저장소 Settings > Secrets에 추가 필요)")
        sys.exit(0)
    main()
