"""ニュース地図: which countries the articles are about, counted from headlines and openings (no translation).

A country is found by its name or its capital in the article's own language (English, Traditional
Chinese, Korean). The map's outlines are Natural Earth's 1:110m countries (public domain) as packed by
world-atlas 2.0.2 (ISC licence, Mike Bostock), projected equirectangular to 360 x 150 at build time
(data/world-110m.json: {ISO 3166 numeric: {"n": name, "d": SVG path}}).
"""

from __future__ import annotations

import functools
import json
import re
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

# ISO numeric, names (ja, en-GB, ko, zh-TW), then more words that mean the country in the news.
COUNTRIES = [
    (
        "840",
        "米国",
        "United States",
        "미국",
        "美國",
        ("US", "U.S.", "America", "Washington", "White House", "워싱턴", "華府", "華盛頓", "白宮", "백악관"),
    ),
    ("124", "カナダ", "Canada", "캐나다", "加拿大", ("Ottawa", "오타와", "渥太華")),
    ("484", "メキシコ", "Mexico", "멕시코", "墨西哥", ()),
    ("076", "ブラジル", "Brazil", "브라질", "巴西", ()),
    ("032", "アルゼンチン", "Argentina", "아르헨티나", "阿根廷", ()),
    ("862", "ベネズエラ", "Venezuela", "베네수엘라", "委內瑞拉", ()),
    ("170", "コロンビア", "Colombia", "콜롬비아", "哥倫比亞", ()),
    ("152", "チリ", "Chile", "칠레", "智利", ()),
    ("604", "ペルー", "Peru", "페루", "秘魯", ()),
    ("192", "キューバ", "Cuba", "쿠바", "古巴", ()),
    (
        "826",
        "英国",
        "United Kingdom",
        "영국",
        "英國",
        ("UK", "Britain", "British", "London", "England", "Scotland", "Wales", "런던", "倫敦"),
    ),
    ("372", "アイルランド", "Ireland", "아일랜드", "愛爾蘭", ("Dublin",)),
    ("250", "フランス", "France", "프랑스", "法國", ("Paris", "French", "파리", "巴黎")),
    ("276", "ドイツ", "Germany", "독일", "德國", ("Berlin", "German", "베를린", "柏林")),
    ("380", "イタリア", "Italy", "이탈리아", "義大利", ("Rome", "Italian", "로마", "羅馬")),
    ("724", "スペイン", "Spain", "스페인", "西班牙", ("Madrid", "마드리드", "馬德里")),
    ("620", "ポルトガル", "Portugal", "포르투갈", "葡萄牙", ()),
    ("528", "オランダ", "Netherlands", "네덜란드", "荷蘭", ("Dutch", "Amsterdam", "The Hague")),
    ("056", "ベルギー", "Belgium", "벨기에", "比利時", ("Brussels", "브뤼셀", "布魯塞爾")),
    ("756", "スイス", "Switzerland", "스위스", "瑞士", ("Geneva", "제네바", "日內瓦")),
    ("040", "オーストリア", "Austria", "오스트리아", "奧地利", ("Vienna",)),
    ("616", "ポーランド", "Poland", "폴란드", "波蘭", ("Warsaw", "Polish")),
    ("203", "チェコ", "Czech Republic", "체코", "捷克", ("Prague", "Czech")),
    ("348", "ハンガリー", "Hungary", "헝가리", "匈牙利", ()),
    ("642", "ルーマニア", "Romania", "루마니아", "羅馬尼亞", ()),
    ("300", "ギリシャ", "Greece", "그리스", "希臘", ("Athens", "Greek")),
    ("752", "スウェーデン", "Sweden", "스웨덴", "瑞典", ("Swedish", "Stockholm")),
    ("578", "ノルウェー", "Norway", "노르웨이", "挪威", ()),
    ("246", "フィンランド", "Finland", "핀란드", "芬蘭", ()),
    ("208", "デンマーク", "Denmark", "덴마크", "丹麥", ("Greenland", "그린란드", "格陵蘭")),
    ("804", "ウクライナ", "Ukraine", "우크라이나", "烏克蘭", ("Kyiv", "Ukrainian", "키이우", "基輔")),
    (
        "643",
        "ロシア",
        "Russia",
        "러시아",
        "俄羅斯",
        ("Moscow", "Kremlin", "Russian", "모스크바", "크렘린", "莫斯科", "克里姆林宮", "俄國", "俄"),
    ),
    ("112", "ベラルーシ", "Belarus", "벨라루스", "白俄羅斯", ()),
    ("792", "トルコ", "Turkey", "튀르키예", "土耳其", ("Türkiye", "Ankara", "Istanbul", "터키")),
    ("376", "イスラエル", "Israel", "이스라엘", "以色列", ("Israeli", "Jerusalem", "Tel Aviv", "예루살렘", "耶路撒冷")),
    (
        "275",
        "パレスチナ",
        "Palestine",
        "팔레스타인",
        "巴勒斯坦",
        ("Gaza", "West Bank", "Hamas", "Palestinian", "가자", "하마스", "加薩", "哈瑪斯"),
    ),
    ("422", "レバノン", "Lebanon", "레바논", "黎巴嫩", ("Hezbollah", "Beirut", "헤즈볼라", "真主黨")),
    ("760", "シリア", "Syria", "시리아", "敘利亞", ("Damascus",)),
    ("368", "イラク", "Iraq", "이라크", "伊拉克", ("Baghdad",)),
    ("364", "イラン", "Iran", "이란", "伊朗", ("Tehran", "Iranian", "테헤란", "德黑蘭")),
    (
        "682",
        "サウジアラビア",
        "Saudi Arabia",
        "사우디아라비아",
        "沙烏地阿拉伯",
        ("Saudi", "Riyadh", "사우디", "沙烏地"),
    ),
    (
        "784",
        "アラブ首長国連邦",
        "United Arab Emirates",
        "아랍에미리트",
        "阿拉伯聯合大公國",
        ("UAE", "Dubai", "Abu Dhabi", "두바이", "杜拜"),
    ),
    ("634", "カタール", "Qatar", "카타르", "卡達", ("Doha",)),
    ("887", "イエメン", "Yemen", "예멘", "葉門", ("Houthi", "후티", "胡塞")),
    ("818", "エジプト", "Egypt", "이집트", "埃及", ("Cairo",)),
    ("434", "リビア", "Libya", "리비아", "利比亞", ()),
    ("729", "スーダン", "Sudan", "수단", "蘇丹", ()),
    ("231", "エチオピア", "Ethiopia", "에티오피아", "衣索比亞", ()),
    ("404", "ケニア", "Kenya", "케냐", "肯亞", ("Nairobi",)),
    ("566", "ナイジェリア", "Nigeria", "나이지리아", "奈及利亞", ()),
    ("710", "南アフリカ", "South Africa", "남아프리카공화국", "南非", ("South African", "남아공")),
    ("180", "コンゴ民主共和国", "DR Congo", "콩고민주공화국", "剛果民主共和國", ("Congo", "콩고", "剛果")),
    ("004", "アフガニスタン", "Afghanistan", "아프가니스탄", "阿富汗", ("Taliban", "Kabul", "탈레반", "塔利班")),
    ("586", "パキスタン", "Pakistan", "파키스탄", "巴基斯坦", ()),
    ("356", "インド", "India", "인도", "印度", ("Delhi", "Indian", "Modi", "뉴델리", "新德里")),
    ("050", "バングラデシュ", "Bangladesh", "방글라데시", "孟加拉", ()),
    ("144", "スリランカ", "Sri Lanka", "스리랑카", "斯里蘭卡", ()),
    ("524", "ネパール", "Nepal", "네팔", "尼泊爾", ()),
    ("104", "ミャンマー", "Myanmar", "미얀마", "緬甸", ()),
    ("764", "タイ", "Thailand", "태국", "泰國", ("Bangkok", "Thai", "방콕", "曼谷")),
    ("116", "カンボジア", "Cambodia", "캄보디아", "柬埔寨", ()),
    ("704", "ベトナム", "Vietnam", "베트남", "越南", ("Hanoi", "Vietnamese", "하노이", "河內")),
    ("458", "マレーシア", "Malaysia", "말레이시아", "馬來西亞", ("Kuala Lumpur",)),
    ("702", "シンガポール", "Singapore", "싱가포르", "新加坡", ()),
    ("360", "インドネシア", "Indonesia", "인도네시아", "印尼", ("Jakarta", "자카르타", "雅加達")),
    ("608", "フィリピン", "Philippines", "필리핀", "菲律賓", ("Manila", "Filipino", "마닐라", "馬尼拉")),
    (
        "156",
        "中国",
        "China",
        "중국",
        "中國",
        ("Beijing", "Chinese", "Xi Jinping", "베이징", "시진핑", "北京", "中共", "習近平", "陸方", "中方"),
    ),
    ("158", "台湾", "Taiwan", "대만", "台灣", ("Taipei", "Taiwanese", "타이베이", "台北", "臺灣", "臺北")),
    ("392", "日本", "Japan", "일본", "日本", ("Tokyo", "Japanese", "도쿄", "東京")),
    ("410", "韓国", "South Korea", "한국", "南韓", ("Seoul", "Korean", "서울", "韓國", "首爾", "국내")),
    ("408", "北朝鮮", "North Korea", "북한", "北韓", ("Pyongyang", "Kim Jong Un", "평양", "김정은", "平壤", "金正恩")),
    ("496", "モンゴル", "Mongolia", "몽골", "蒙古", ()),
    ("398", "カザフスタン", "Kazakhstan", "카자흐스탄", "哈薩克", ()),
    ("036", "オーストラリア", "Australia", "호주", "澳洲", ("Australian", "Canberra", "Sydney", "시드니", "雪梨")),
    ("554", "ニュージーランド", "New Zealand", "뉴질랜드", "紐西蘭", ()),
]
BY_ID = {row[0]: row for row in COUNTRIES}
NAME_COLUMN = {"ja": 1, "en-GB": 2, "ko": 3, "zh-TW": 4}
#: The period the map counts (days back from now) and the choices offered.
MAP_DAYS = (1, 7, 14)


def name(country: str, lang: str) -> str:
    row = BY_ID.get(country)
    return row[NAME_COLUMN.get(lang, 1)] if row else ""


@functools.cache
def _patterns() -> list[tuple[str, re.Pattern]]:
    out = []
    for row in COUNTRIES:
        words = [row[2], row[3], row[4], *row[5]]
        latin = [w for w in words if re.fullmatch(r"[\x20-\x7e’]+", w)]
        other = [w for w in words if w not in latin]
        parts = [r"(?<![A-Za-z])" + re.escape(w) + r"(?![A-Za-z])" for w in latin] + [re.escape(w) for w in other]
        out.append((row[0], re.compile("|".join(sorted(parts, key=len, reverse=True)))))
    return out


def countries_in(text: str) -> set[str]:
    return {country for country, pattern in _patterns() if pattern.search(text)}


@functools.cache
def outlines() -> dict[str, dict]:
    return json.loads((Path(__file__).parent / "data" / "world-110m.json").read_text(encoding="utf-8"))


_COUNTS: dict[tuple, tuple] = {}


def counts(db_path: Path, days: int) -> dict:
    """{"countries": {id: {"count", "sources": {source: n}, "level": 0-4}}, "total": articles read}, kept
    until the index changes or the hour turns."""
    from newsreader.library import index

    now = datetime.now(UTC)
    key = (str(db_path), days, now.strftime("%Y%m%d%H"))
    stamp = index.db_stamp(db_path)
    hit = _COUNTS.get(key)
    if hit and hit[0] == stamp and stamp:
        return hit[1]
    since = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found: dict[str, dict] = {}
    with closing(index.connect(db_path)) as db:
        rows = db.execute(
            "SELECT source, title, lead FROM articles WHERE error = '' AND published >= ?", (since,)
        ).fetchall()
    for row in rows:
        for country in countries_in(f"{row['title']}\n{row['lead']}"):
            entry = found.setdefault(country, {"count": 0, "sources": {}})
            entry["count"] += 1
            entry["sources"][row["source"]] = entry["sources"].get(row["source"], 0) + 1
    most = max((e["count"] for e in found.values()), default=1)
    for entry in found.values():
        entry["level"] = min(4, 1 + int(4 * entry["count"] / (most + 1)))
    value = {"countries": found, "total": len(rows)}
    if len(_COUNTS) > 12:
        _COUNTS.clear()
    _COUNTS[key] = (stamp, value)
    return value
