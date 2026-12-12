import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
now_dt = datetime.now(KST)
now_str = now_dt.strftime("%Y-%m-%d %H:%M KST")

DATA_PATH = "data.json"
CUSTOMS_API_KEY = os.getenv("CUSTOMS_API_KEY", "").strip()

CUSTOMS_AIR_URL = "https://apis.data.go.kr/1220000/airImportFreightService/getAirImportFreightList"
SCFI_SOURCE_URLS = [
    "https://www.forwarder.kr/freight/index/scfi",
]


def load_data(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_data(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def fetch_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            )
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def update_fx(data: dict) -> None:
    try:
        raw = fetch_text("https://open.er-api.com/v6/latest/USD", timeout=10)
        fx_json = json.loads(raw)
        rate = fx_json.get("rates", {}).get("KRW")
        if rate:
            rounded = round(float(rate), 1)
            data["usdKrw"] = rounded
            if "fx" in data.get("kpis", {}):
                data["kpis"]["fx"]["value"] = f"{rounded:,.1f}원"
            print(f"[FX] 원/달러 환율 갱신: {rounded:,.1f}원")
    except Exception as e:
        print(f"[FX] 조회 실패 (기존 값 유지): {e}")


def update_scfi(data: dict) -> None:
    parsed_value = None
    for url in SCFI_SOURCE_URLS:
        try:
            html = fetch_text(url, timeout=12)
            match = re.search(r"SCFI[^0-9]{0,80}([\d,]{3,6}\.\d{1,2})", html, re.IGNORECASE)
            if match:
                parsed_value = float(match.group(1).replace(",", ""))
                break
        except Exception as e:
            print(f"[SCFI] 소스 접속 실패 ({url}): {e}")

    if parsed_value is None:
        print("[SCFI] 신규 수치 미탐지 (기존 값 유지)")
        return

    scfi_kpi = data.get("kpis", {}).get("scfi")
    if scfi_kpi:
        prev_text = scfi_kpi.get("value", "")
        prev_match = re.search(r"[\d,]+\.\d+", prev_text)
        prev_val = float(prev_match.group(0).replace(",", "")) if prev_match else None

        scfi_kpi["value"] = f"{parsed_value:,.2f} pt"
        if prev_val and prev_val > 0 and abs(parsed_value - prev_val) > 0:
            diff = parsed_value - prev_val
            pct = (diff / prev_val) * 100
            sign = "+" if diff >= 0 else ""
            scfi_kpi["change"] = f"{sign}{pct:.2f}% (직전 대비)"
            scfi_kpi["up"] = diff >= 0

    trend_scfi = data.get("scfiTrend", {}).get("scfi")
    if isinstance(trend_scfi, list) and trend_scfi:
        trend_scfi[-1] = parsed_value

    print(f"[SCFI] 지수 갱신: {parsed_value:,.2f} pt")


def update_customs_air_freight(data: dict) -> None:
    if not CUSTOMS_API_KEY:
        print("[CUSTOMS] CUSTOMS_API_KEY 미설정 (기존 운임 값 유지)")
        return

    target_dt = (now_dt.replace(day=1) - timedelta(days=1)).strftime("%Y%m")
    params = {
        "serviceKey": CUSTOMS_API_KEY,
        "pageNo": "1",
        "numOfRows": "50",
        "srchYymm": target_dt,
    }
    url = f"{CUSTOMS_AIR_URL}?{urllib.parse.urlencode(params)}"

    try:
        xml_text = fetch_text(url, timeout=15)
        root = ET.fromstring(xml_text)

        usd_krw = float(data.get("usdKrw") or 1395)
        updated_count = 0

        for item in root.findall(".//item"):
            nat_cd = (item.findtext("natCd") or item.findtext("cntyCd") or "").strip().upper()
            cost_raw = (
                item.findtext("avgCost")
                or item.findtext("costPerKg")
                or item.findtext("frtCost")
                or ""
            ).replace(",", "").strip()

            if not cost_raw:
                continue

            try:
                val = float(cost_raw)
                air_usd_kg = round(val / usd_krw, 2) if val > 100 else round(val, 2)
            except ValueError:
                continue

            for route in data.get("routes", []):
                r_name = route.get("name", "")
                if nat_cd in ("US", "USA") and ("미서안" in r_name or "미동안" in r_name):
                    route["airKg"] = air_usd_kg
                    updated_count += 1
                elif nat_cd in ("DE", "NL", "GB", "FR", "EU") and ("북유럽" in r_name or "지중해" in r_name):
                    route["airKg"] = air_usd_kg
                    updated_count += 1

        print(f"[CUSTOMS] ({target_dt}) 항공 단가 반영 완료: {updated_count}개 항로")
    except Exception as e:
        print(f"[CUSTOMS] API 호출/파싱 실패 (기존 값 유지): {e}")


def main() -> None:
    data = load_data(DATA_PATH)
    update_fx(data)
    update_scfi(data)
    update_customs_air_freight(data)
    data["lastUpdated"] = now_str
    save_data(DATA_PATH, data)
    print(f"[DONE] {DATA_PATH} 저장 완료 ({now_str})")


if __name__ == "__main__":
    main()
