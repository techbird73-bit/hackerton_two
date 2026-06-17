# -*- coding: utf-8 -*-
"""
화재 시 맞바람 대피 방향 안내 (기상청 초단기실황 연계)
- 지도 클릭으로 위경도 선택
- 위경도 → 기상청 격자(nx, ny) 변환
- 초단기실황(getUltraSrtNcst) 호출로 풍향(VEC)/풍속(WSD) 조회
- 바람이 불어오는 방향(맞바람)으로 대피 방향 산출
"""

import datetime as dt
import math

import requests
import streamlit as st
import folium
from streamlit_folium import st_folium

# ──────────────────────────────────────────────
# 설정
# ──────────────────────────────────────────────
SERVICE_KEY = st.secrets.get("KMA_SERVICE_KEY", "d5444eb6b56fd06b5dabfb964c8855018e1e40856cdb9bb5fa7a7c8782df4403")
ENDPOINT = (
    "https://apis.data.go.kr/1360000/"
    "VilageFcstInfoService_2.0/getUltraSrtNcst"
)

st.set_page_config(page_title="맞바람 대피 안내", page_icon="🧭", layout="wide")


# ──────────────────────────────────────────────
# 1. 위경도 → 기상청 격자(nx, ny) 변환 (Lambert Conformal Conic)
# ──────────────────────────────────────────────
def latlon_to_grid(lat: float, lon: float):
    RE, GRID = 6371.00877, 5.0
    SLAT1, SLAT2 = 30.0, 60.0
    OLON, OLAT = 126.0, 38.0
    XO, YO = 43, 136

    DEGRAD = math.pi / 180.0
    re = RE / GRID
    slat1, slat2 = SLAT1 * DEGRAD, SLAT2 * DEGRAD
    olon, olat = OLON * DEGRAD, OLAT * DEGRAD

    sn = math.tan(math.pi * 0.25 + slat2 * 0.5) / math.tan(math.pi * 0.25 + slat1 * 0.5)
    sn = math.log(math.cos(slat1) / math.cos(slat2)) / math.log(sn)
    sf = math.tan(math.pi * 0.25 + slat1 * 0.5)
    sf = (sf ** sn) * math.cos(slat1) / sn
    ro = math.tan(math.pi * 0.25 + olat * 0.5)
    ro = re * sf / (ro ** sn)

    ra = math.tan(math.pi * 0.25 + lat * DEGRAD * 0.5)
    ra = re * sf / (ra ** sn)
    theta = lon * DEGRAD - olon
    if theta > math.pi:
        theta -= 2.0 * math.pi
    if theta < -math.pi:
        theta += 2.0 * math.pi
    theta *= sn

    nx = int(ra * math.sin(theta) + XO + 0.5)
    ny = int(ro - ra * math.cos(theta) + YO + 0.5)
    return nx, ny


# ──────────────────────────────────────────────
# 2. base_date / base_time 자동 보정
#    초단기실황은 매시각 발표, 약 40분 후 안정 조회
# ──────────────────────────────────────────────
def get_base_datetime():
    now = dt.datetime.now()  # 서버 시각 (배포 시 UTC일 수 있으므로 KST 보정)
    # Streamlit Cloud는 UTC → KST(+9) 보정
    kst = now + dt.timedelta(hours=9) if now.utcoffset() is None else now
    if kst.minute < 40:
        kst -= dt.timedelta(hours=1)
    return kst.strftime("%Y%m%d"), kst.strftime("%H00")


# ──────────────────────────────────────────────
# 3. 기상청 초단기실황 호출
# ──────────────────────────────────────────────
@st.cache_data(ttl=300)
def fetch_wind(nx: int, ny: int):
    base_date, base_time = get_base_datetime()
    params = {
        "serviceKey": SERVICE_KEY,
        "pageNo": 1,
        "numOfRows": 100,
        "dataType": "JSON",
        "base_date": base_date,
        "base_time": base_time,
        "nx": nx,
        "ny": ny,
    }
    r = requests.get(ENDPOINT, params=params, timeout=10)
    r.raise_for_status()
    data = r.json()
    items = data["response"]["body"]["items"]["item"]
    out = {it["category"]: it["obsrValue"] for it in items}
    vec = float(out.get("VEC"))   # 풍향(deg, 불어오는 방향)
    wsd = float(out.get("WSD"))   # 풍속(m/s)
    return vec, wsd, base_date, base_time


# ──────────────────────────────────────────────
# 4. 풍향 → 방위 / 대피(맞바람) 방향
#    VEC = 바람이 불어오는 방향. 맞바람 대피 = VEC 방향으로 이동.
# ──────────────────────────────────────────────
DIRS = ["북", "북동", "동", "남동", "남", "남서", "서", "북서"]


def deg_to_name(deg: float) -> str:
    return DIRS[int((deg + 22.5) % 360 // 45)]


def escape_offset(deg: float, dist_m: float = 600):
    """바람이 불어오는 방향(VEC)으로 dist_m 만큼 떨어진 좌표 오프셋."""
    rad = math.radians(deg)
    dlat = (dist_m * math.cos(rad)) / 111_000
    dlon = (dist_m * math.sin(rad)) / (111_000 * math.cos(math.radians(36.5)))
    return dlat, dlon


# ──────────────────────────────────────────────
# UI
# ──────────────────────────────────────────────
st.title("🧭 화재 시 맞바람 대피 방향 안내")
st.caption(
    "지도에서 집 위치를 클릭하면, 기상청 실시간 풍향·풍속을 받아 "
    "**바람이 불어오는 방향(맞바람)**으로 대피 방향을 안내합니다."
)

if "lat" not in st.session_state:
    st.session_state.lat, st.session_state.lon = 36.480, 127.289  # 세종시 기본값

col_map, col_info = st.columns([3, 2])

with col_map:
    m = folium.Map(
        location=[st.session_state.lat, st.session_state.lon],
        zoom_start=15,
        tiles="CartoDB positron",
    )
    folium.Marker(
        [st.session_state.lat, st.session_state.lon],
        tooltip="내 위치",
        icon=folium.Icon(color="red", icon="home"),
    ).add_to(m)
    map_state = st_folium(m, height=480, width=None, key="map")

    if map_state and map_state.get("last_clicked"):
        st.session_state.lat = map_state["last_clicked"]["lat"]
        st.session_state.lon = map_state["last_clicked"]["lng"]

with col_info:
    lat, lon = st.session_state.lat, st.session_state.lon
    st.metric("선택 위치", f"{lat:.5f}, {lon:.5f}")
    nx, ny = latlon_to_grid(lat, lon)
    st.write(f"기상청 격자: **nx={nx}, ny={ny}**")

    if st.button("🌬️ 풍향·풍속 조회", type="primary", use_container_width=True):
        try:
            vec, wsd, bd, bt = fetch_wind(nx, ny)
            wind_from = deg_to_name(vec)
            st.success(f"발표 {bd} {bt} 기준")
            c1, c2 = st.columns(2)
            c1.metric("풍향(불어오는 쪽)", f"{wind_from} ({vec:.0f}°)")
            c2.metric("풍속", f"{wsd:.1f} m/s")

            st.markdown(
                f"### ➡️ 대피 방향: **{wind_from}쪽**\n"
                f"불은 바람을 타고 **{deg_to_name((vec + 180) % 360)}쪽**으로 번집니다. "
                f"반대인 **{wind_from}쪽(맞바람)**으로 대피하세요."
            )
            st.session_state.update(vec=vec, wsd=wsd)
        except Exception as e:
            st.error(f"조회 실패: {e}")
            st.info(
                "발급키·격자좌표를 확인하세요. base_time은 정시 발표 후 "
                "약 40분 뒤 조회됩니다."
            )

# 대피 방향 화살표를 지도에 표시 (조회 후)
if "vec" in st.session_state:
    dlat, dlon = escape_offset(st.session_state.vec)
    st.caption(
        f"맞바람 대피 목표점(약 600m): "
        f"{lat + dlat:.5f}, {lon + dlon:.5f} 방향"
    )

st.divider()
st.caption(
    "⚠️ 초단기실황은 정시 기준값으로 최대 약 1시간 지연될 수 있습니다. "
    "실제 화재 시에는 119 지시와 현장 상황을 최우선으로 따르세요."
)
