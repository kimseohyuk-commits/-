import streamlit as st
import json, os, re
from datetime import datetime
import requests
import streamlit.components.v1 as components

st.set_page_config(page_title="웹툰 리스트", layout="wide")

DATA_FILE = "webtoon_data.json"

# =========================
# 데이터 로드/초기화
# =========================
if os.path.exists(DATA_FILE):
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        saved = json.load(f)
else:
    saved = {}

days = {"mon":"월","tue":"화","wed":"수","thu":"목","fri":"금","sat":"토","sun":"일"}
day_keys = list(days.keys())

def _norm_entry(e, status_default="active"):
    e.setdefault("done", False)
    e.setdefault("title", "")
    e.setdefault("ep", 0)
    e.setdefault("link", "")
    e.setdefault("status", status_default)
    e.setdefault("updated_at", datetime.now().isoformat(timespec="seconds"))
    return e

# 요일별
for k in days:
    base = [_norm_entry(dict(x), "active") for x in saved.get(k, [])]
    st.session_state.setdefault(f"{k}_entries", base)

# 전역 휴재/완결
hi_base = [_norm_entry(dict(x), "hiatus") for x in saved.get("hiatus_entries", [])]
dn_base = [_norm_entry(dict(x), "done")   for x in saved.get("done_entries", [])]
st.session_state.setdefault("hiatus_entries", hi_base)
st.session_state.setdefault("done_entries", dn_base)

# 최근 선택 요일(휴재/완결 → 연재 복귀 기본값)
st.session_state.setdefault("__last_target_day", day_keys[datetime.now().weekday()])

def snapshot():
    return json.dumps({
        **{k: st.session_state[f"{k}_entries"] for k in days},
        "hiatus_entries": st.session_state["hiatus_entries"],
        "done_entries": st.session_state["done_entries"],
    }, ensure_ascii=False, sort_keys=True)

st.session_state.setdefault("__last_saved_snapshot", snapshot())

def autosave_if_changed(show_toast=False):
    snap = snapshot()
    if snap != st.session_state["__last_saved_snapshot"]:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump({
                **{k: st.session_state[f"{k}_entries"] for k in days},
                "hiatus_entries": st.session_state["hiatus_entries"],
                "done_entries": st.session_state["done_entries"],
            }, f, ensure_ascii=False, indent=2)
        st.session_state["__last_saved_snapshot"] = snap
        if show_toast: st.toast("자동 저장 완료 ✅", icon="💾")

def normalize_link(url: str) -> str:
    url = (url or "").strip()
    if url and not (url.startswith("http://") or url.startswith("https://")):
        url = "http://" + url
    return url

def touch(entry):
    entry["updated_at"] = datetime.now().isoformat(timespec="seconds")

# =========================
# 전날 체크박스 초기화 (요일만)
# =========================
today = datetime.now().date().isoformat()
st.session_state.setdefault("__last_cleared_date", "")
if st.session_state["__last_cleared_date"] != today:
    today_idx = datetime.now().weekday()
    y_idx = (today_idx - 1) % 7
    y_key = day_keys[y_idx]
    changed = False
    for it in st.session_state.get(f"{y_key}_entries", []):
        if it.get("done"):
            it["done"] = False; touch(it); changed = True
    if changed: autosave_if_changed()
    st.session_state["__last_cleared_date"] = today
    st.rerun()

# =========================
# 스타일(컴팩트 + 다크)
# =========================
st.markdown("""
<style>
.block-container { padding-top: .6rem; padding-bottom: .6rem; }
.item-card{
  border:1px solid var(--border-color,#e5e7eb);
  border-radius:10px;
  padding:6px 8px; margin-bottom:6px;
  box-shadow:0 1px 3px rgba(0,0,0,.03);
  background: var(--card-bg,#ffffff);
}
.item-row{display:flex; align-items:center; gap:8px; flex-wrap:wrap;}
.item-small{font-size:.8rem; color:var(--muted,#6b7280);}
button[kind="secondary"]{ padding: .22rem .5rem; }
@media (prefers-color-scheme: dark) {
:root { --card-bg:#0f172a; --border-color:#1f2937; --muted:#9ca3af; }
.item-card{ border-color: var(--border-color); background: var(--card-bg); }
.item-small{ color: var(--muted); }
}
</style>
""", unsafe_allow_html=True)

# =========================
# 전역 툴바
# =========================
with st.container():
    c1, c2, c3, c4, c5 = st.columns([4,2,2,2,2])
    with c1:
        q = st.text_input("검색 (제목/링크)", key="__q", placeholder="예: 나혼렙 / https://...").strip()
    with c2:
        status_filter = st.selectbox("상태", ["전체","연재중","휴재","완결"], index=0, key="__status")
    with c3:
        view = st.selectbox("보기", ["요일별","휴재만","완결만"], index=0, key="__view")
    with c4:
        sort_mode = st.selectbox("일괄 정렬", ["(선택)","가나다(제목)","최근 수정","네이버 인기(요일별)","네이버 인기(전체)"], index=0, key="__sort")
    with c5:
        apply_sort = st.button("정렬 실행", use_container_width=True)

def match_filter(entry):
    if status_filter != "전체":
        m = {"연재중":"active","휴재":"hiatus","완결":"done"}[status_filter]
        if entry.get("status") != m: return False
    if not q: return True
    return (q.lower() in (entry.get("title","").lower())) or (q.lower() in (entry.get("link","").lower()))

# =========================
# 네이버 인기 파싱
# =========================
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

def fetch_naver_titles_by_day(day_key: str, timeout=5.0):
    """
    요일별 인기 리스트(페이지 상 노출 순서)를 가져와 제목 배열 반환.
    URL 예: https://comic.naver.com/webtoon?tab=mon
    """
    url = f"https://comic.naver.com/webtoon?tab={day_key}"
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language":"ko-KR,ko;q=0.9"}, timeout=timeout)
        if r.status_code != 200: return []
        html = r.text
        # 여러 형태 대비: <a ... class="title" ...>제목</a> 또는 aria-label 등
        titles = re.findall(r'class="title"[^>]*>([^<]+)</a>', html)
        if not titles:
            titles = re.findall(r'aria-label="([^"]+)"\s+class="ContentTitle__title', html)
        # 공백 정리
        return [t.strip() for t in titles if t.strip()]
    except Exception:
        return []

def fetch_naver_hot_titles(timeout=5.0):
    """
    실시간 인기웹툰(홈/인덱스 노출)을 가져와 제목 배열 반환.
    URL 예: https://comic.naver.com/index
    """
    url = "https://comic.naver.com/index"
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language":"ko-KR,ko;q=0.9"}, timeout=timeout)
        if r.status_code != 200: return []
        html = r.text
        # '실시간 인기웹툰' 블록 내 타이틀 잡기 (여러 패턴 대비)
        titles = re.findall(r'class="ContentTitle__title"[^>]*>([^<]+)</', html)
        if not titles:
            titles = re.findall(r'<span[^>]*class="title"[^>]*>([^<]+)</span>', html)
        return [t.strip() for t in titles if t.strip()]
    except Exception:
        return []

def sort_by_external_popularity(lst, titles_order):
    """
    titles_order(문자열 리스트)의 순서에 맞춰 lst를 정렬.
    매칭은 '제목' 기준, 없는 항목은 뒤로.
    """
    if not titles_order: return lst
    rank = {t:i for i,t in enumerate(titles_order)}
    return sorted(lst, key=lambda e: rank.get(e.get("title","").strip(), 10_000))

# =========================
# 공통 정렬 실행
# =========================
def apply_bulk_sort():
    mode = st.session_state["__sort"]
    if mode == "(선택)": return

    def sort_local(lst):
        if mode == "가나다(제목)":
            lst.sort(key=lambda e: (e.get("title") or "").lower())
        elif mode == "최근 수정":
            lst.sort(key=lambda e: e.get("updated_at",""), reverse=True)
        return lst

    if mode in ("가나다(제목)","최근 수정"):
        # 현재 탭에 따라 적용 범위 결정
        if st.session_state["__view"] == "요일별":
            for k in day_keys:
                st.session_state[f"{k}_entries"] = sort_local(st.session_state[f"{k}_entries"])
        elif st.session_state["__view"] == "휴재만":
            st.session_state["hiatus_entries"] = sort_local(st.session_state["hiatus_entries"])
        else:
            st.session_state["done_entries"] = sort_local(st.session_state["done_entries"])
        autosave_if_changed(True)
        st.rerun()
    else:
        # 네이버 인기
        if mode == "네이버 인기(요일별)":
            # 오늘 요일 기준으로 가져와 해당 요일 섹션만 정렬
            day_key = day_keys[datetime.now().weekday()]
            orders = fetch_naver_titles_by_day(day_key)
            if not orders:
                st.warning("네이버 인기(요일별) 목록을 불러오지 못했습니다. 잠시 후 다시 시도하세요.")
                return
            st.session_state[f"{day_key}_entries"] = sort_by_external_popularity(
                st.session_state[f"{day_key}_entries"], orders
            )
            autosave_if_changed(True); st.rerun()
        else:
            # 전체 인기: 현재 탭 전체(요일/휴재/완결)에서 제목 매칭
            orders = fetch_naver_hot_titles()
            if not orders:
                st.warning("네이버 인기(전체) 목록을 불러오지 못했습니다. 잠시 후 다시 시도하세요.")
                return
            if st.session_state["__view"] == "요일별":
                for k in day_keys:
                    st.session_state[f"{k}_entries"] = sort_by_external_popularity(
                        st.session_state[f"{k}_entries"], orders
                    )
            elif st.session_state["__view"] == "휴재만":
                st.session_state["hiatus_entries"] = sort_by_external_popularity(
                    st.session_state["hiatus_entries"], orders
                )
            else:
                st.session_state["done_entries"] = sort_by_external_popularity(
                    st.session_state["done_entries"], orders
                )
            autosave_if_changed(True); st.rerun()

if apply_sort:
    apply_bulk_sort()

# =========================
# 정렬(유사 드래그)
# =========================
def move_item(lst, i, where):
    if not (0 <= i < len(lst)): return
    if where == "up" and i > 0:
        lst[i-1], lst[i] = lst[i], lst[i-1]
    elif where == "down" and i < len(lst)-1:
        lst[i+1], lst[i] = lst[i], lst[i+1]
    elif where == "top":
        item = lst.pop(i); lst.insert(0, item)
    elif where == "bottom":
        item = lst.pop(i); lst.append(item)

# =========================
# 카드 렌더
# =========================
def render_card(section, section_key, idx, entry):
    entry = _norm_entry(entry, "active" if section=="day" else section)
    if section=="day":
        lst = st.session_state[f"{section_key}_entries"]
    elif section=="hiatus":
        lst = st.session_state["hiatus_entries"]
    else:
        lst = st.session_state["done_entries"]

    # 필터
    if st.session_state["__status"] != "전체":
        m = {"연재중":"active","휴재":"hiatus","완결":"done"}[st.session_state["__status"]]
        if entry.get("status") != m: return
    if st.session_state["__q"]:
        q = st.session_state["__q"].lower()
        if q not in (entry.get("title","").lower()) and q not in (entry.get("link","").lower()):
            return

    st.markdown('<div class="item-card">', unsafe_allow_html=True)
    c_chk, c_title, c_ep, c_link, c_move, c_order, c_edit, c_del = st.columns([1, 4, 1.5, 2.5, 2.6, 2.2, 1, 1])

    with c_chk:
        new_done = st.checkbox("", value=entry.get("done", False), key=f"{section}_{section_key}_{idx}_done")
        if new_done != entry.get("done", False):
            entry["done"] = new_done; touch(entry)

    with c_title:
        new_title = st.text_input("", value=entry.get("title",""), key=f"{section}_{section_key}_{idx}_title",
                                placeholder="제목", label_visibility="collapsed")
        if new_title != entry.get("title",""):
            entry["title"] = new_title; touch(entry)

    with c_ep:
        new_ep = st.number_input("", value=int(entry.get("ep",0)), min_value=0, step=1,
                                key=f"{section}_{section_key}_{idx}_ep", label_visibility="collapsed")
        if new_ep != entry.get("ep",0):
            entry["ep"] = new_ep; touch(entry)

    # 링크(입력 ↔ 버튼)
    edit_key = f"{section}_{section_key}_{idx}_edit"
    if edit_key not in st.session_state:
        st.session_state[edit_key] = not bool(entry.get("link"))

    with c_link:
        if st.session_state[edit_key]:
            tmp_key = f"{section}_{section_key}_{idx}_link_tmp"
            link_input = st.text_input("", value=entry.get("link",""), key=tmp_key,
                                    placeholder="https://...", label_visibility="collapsed")
            if link_input.strip():
                entry["link"] = normalize_link(link_input); touch(entry)
                st.session_state[edit_key] = False
                autosave_if_changed(); st.rerun()
        else:
            link = (entry.get("link") or "").strip()
            if link: st.link_button("🔗 링크", link)
            else:    st.caption("—")

    # 이동(섹션 전환)
    with c_move:
        if section == "day":
            col1, col2 = st.columns(2)
            with col1:
                if st.button("⏸ 휴재", key=f"{section}_{section_key}_{idx}_toH"):
                    item = lst.pop(idx); item["status"]="hiatus"; touch(item)
                    st.session_state["hiatus_entries"].append(item)
                    autosave_if_changed(); st.rerun()
            with col2:
                if st.button("✅ 완결", key=f"{section}_{section_key}_{idx}_toD"):
                    item = lst.pop(idx); item["status"]="done"; touch(item)
                    st.session_state["done_entries"].append(item)
                    autosave_if_changed(); st.rerun()
        else:
            default_day = st.session_state["__last_target_day"]
            opt = st.selectbox("연재 요일", options=day_keys, index=day_keys.index(default_day),
                            key=f"{section}_{section_key}_{idx}_dayopt",
                            format_func=lambda k: days[k], label_visibility="collapsed")
            if st.button("▶ 연재", key=f"{section}_{section_key}_{idx}_toA"):
                st.session_state["__last_target_day"] = opt
                src = st.session_state["hiatus_entries"] if section=="hiatus" else st.session_state["done_entries"]
                item = src.pop(idx); item["status"]="active"; touch(item)
                st.session_state[f"{opt}_entries"].append(item)
                autosave_if_changed(); st.rerun()

    # 정렬(유사 드래그)
    with c_order:
        r1, r2, r3, r4 = st.columns(4)
        with r1:
            if st.button("⤒", key=f"{section}_{section_key}_{idx}_top", help="맨 위"):
                move_item(lst, idx, "top"); autosave_if_changed(); st.rerun()
        with r2:
            if st.button("▲", key=f"{section}_{section_key}_{idx}_up", help="위로"):
                move_item(lst, idx, "up"); autosave_if_changed(); st.rerun()
        with r3:
            if st.button("▼", key=f"{section}_{section_key}_{idx}_down", help="아래로"):
                move_item(lst, idx, "down"); autosave_if_changed(); st.rerun()
        with r4:
            if st.button("⤓", key=f"{section}_{section_key}_{idx}_bot", help="맨 아래"):
                move_item(lst, idx, "bottom"); autosave_if_changed(); st.rerun()

    with c_edit:
        if (entry.get("link") or "").strip():
            if st.button("✏️", key=f"{section}_{section_key}_{idx}_editbtn", help="링크 수정"):
                st.session_state[edit_key] = True; st.rerun()

    with c_del:
        if st.button("🗑️", key=f"{section}_{section_key}_{idx}_del", help="삭제"):
            lst.pop(idx); autosave_if_changed(); st.rerun()

    st.markdown("</div>", unsafe_allow_html=True)

# =========================
# 탭: 요일/휴재/완결
# =========================
st.markdown("### 웹툰 리스트")
tabs = st.tabs(["📅 요일별", "⏸ 휴재", "✅ 완결"])

with tabs[0]:
    today_key = day_keys[datetime.now().weekday()]
    for k in day_keys:
        st.markdown(f'<div id="day-{k}"></div>', unsafe_allow_html=True)
        with st.expander(f"{days[k]}", expanded=(k==today_key and st.session_state["__view"]=="요일별")):
            left, _ = st.columns([1,5])
            with left:
                if st.button("+ 추가", key=f"{k}_add"):
                    st.session_state[f"{k}_entries"].append(
                        _norm_entry({"title":"","ep":0,"link":""}, "active")
                    )
                    autosave_if_changed(); st.rerun()
            entries = st.session_state[f"{k}_entries"]
            if not entries:
                st.caption("항목이 없습니다.")
            else:
                for i in list(range(len(entries))):
                    if i < len(st.session_state[f"{k}_entries"]):
                        render_card("day", k, i, st.session_state[f"{k}_entries"][i])

with tabs[1]:
    cadd, _ = st.columns([1,5])
    with cadd:
        if st.button("+ 휴재에 추가", key="hi_add"):
            st.session_state["hiatus_entries"].append(
                _norm_entry({"title":"","ep":0,"link":""}, "hiatus")
            ); autosave_if_changed(); st.rerun()
    hlist = st.session_state["hiatus_entries"]
    if not hlist:
        st.caption("휴재 항목이 없습니다.")
    else:
        for i in list(range(len(hlist))):
            if i < len(st.session_state["hiatus_entries"]):
                render_card("hiatus", None, i, st.session_state["hiatus_entries"][i])

with tabs[2]:
    cadd, _ = st.columns([1,5])
    with cadd:
        if st.button("+ 완결에 추가", key="dn_add"):
            st.session_state["done_entries"].append(
                _norm_entry({"title":"","ep":0,"link":""}, "done")
            ); autosave_if_changed(); st.rerun()
    dlist = st.session_state["done_entries"]
    if not dlist:
        st.caption("완결 항목이 없습니다.")
    else:
        for i in list(range(len(dlist))):
            if i < len(st.session_state["done_entries"]):
                render_card("done", None, i, st.session_state["done_entries"][i])

# 저장
autosave_if_changed()

# 오늘 요일 자동 스크롤(요일 보기일 때)
if st.session_state["__view"] == "요일별":
    target_id = f"day-{day_keys[datetime.now().weekday()]}"
    components.html(
        f"""
        <script>
        const scrollToTarget = () => {{
            const el = parent.document.getElementById("{target_id}");
            if (el) {{
            el.scrollIntoView({{ behavior: "smooth", block: "start" }});
            }}
        }};
        setTimeout(scrollToTarget, 120);
        </script>
        """,
        height=0,
    )