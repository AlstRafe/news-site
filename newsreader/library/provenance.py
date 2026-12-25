"""情報の出どころ (D-73): how an article was reported, read from its own text.

* the dateline: a correspondent abroad (中央社「記者 … 東京19日專電」, 聯合「(도쿄=연합뉴스) … 특파원」),
  a desk reporter at home, or foreign wires compiled at the desk (中央社「綜合外電報導」);
* the other news organisations the article cites ("according to Reuters", 「法新社報導」,
  「교도통신에 따르면」) or only names;
* signs of its own reporting ("told the BBC", 「接受中央社訪問」, 「연합뉴스와 통화에서」).

Nothing is translated or fetched: patterns over the saved text only. A name next to a reporting
verb counts as cited; a name without one ("CNN was barred from the White House") only as named.
"""

from __future__ import annotations

import copy
import re
import threading
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from newsreader.library import names
from newsreader.library import places as countries

# --- organisations ---------------------------------------------------------------

#: Korean particles that may follow a name written in Hangul.
_KO_END = r"(?=[은는이가을를의와과에도로]|[\s,.·)\"'”’]|$)"


@dataclass(frozen=True)
class Org:
    key: str
    label: str  # Japanese
    pattern: str  # English | Korean | Chinese variants


ORGS = [
    Org("reuters", "ロイター", r"Reuters|로이터|路透"),
    Org("ap", "AP通信", r"Associated Press|(?<![A-Za-z])AP(?![A-Za-z])|美聯社|美联社"),
    Org("afp", "AFP通信", r"(?<![A-Za-z])AFP(?![A-Za-z])|Agence France-Presse|法新社"),
    Org("yonhap", "聯合ニュース", r"Yonhap|연합뉴스|韓聯社|韩联社"),
    Org("cna", "中央社", r"Taiwan's Central News Agency|中央社|대만\s?중앙통신"),
    Org("bbc", "BBC", r"(?<![A-Za-z])BBC(?![A-Za-z])|英國廣播公司|英国广播公司|영국\s?(?:공영\s?)?방송"),
    Org("kyodo", "共同通信", r"Kyodo|교도\s?통신|共同社"),
    Org("jiji", "時事通信", r"Jiji|지지\s?통신|時事通信"),
    Org("nhk", "NHK", r"(?<![A-Za-z])NHK(?![A-Za-z])"),
    Org("xinhua", "新華社", r"Xinhua|신화\s?(?:통신|사)|新華社|新华社"),
    Org(
        "kcna",
        "朝鮮中央通信",
        r"(?<![A-Za-z])KCNA(?![A-Za-z])|Korean Central News Agency|조선중앙통신|朝中社|朝鮮中央通訊社",
    ),
    Org(
        "tass",
        "タス通信",
        r"(?<![A-Za-z])Tass(?![A-Za-z])|(?<![A-Za-z])TASS(?![A-Za-z])|타스\s?통신|(?<![가-힣])타스"
        + _KO_END
        + r"|塔斯社",
    ),
    Org("ria", "RIAノーボスチ", r"RIA Novosti|리아\s?노보스티|俄新社"),
    Org("interfax", "インタファクス", r"Interfax|인테르팍스|國際文傳電訊社"),
    Org("bloomberg", "ブルームバーグ", r"Bloomberg|블룸버그|彭博"),
    Org("nyt", "ニューヨーク・タイムズ", r"New York Times|뉴욕\s?타임스|(?<![A-Za-z])NYT(?![A-Za-z])|紐約時報|紐時"),
    Org(
        "wsj",
        "ウォール・ストリート・ジャーナル",
        r"Wall Street Journal|월스트리트\s?저널|(?<![A-Za-z])WSJ(?![A-Za-z])|華爾街日報",
    ),
    Org("wapo", "ワシントン・ポスト", r"Washington Post|워싱턴\s?포스트|華盛頓郵報"),
    Org("ft", "フィナンシャル・タイムズ", r"Financial Times|파이낸셜\s?타임스|金融時報|(?<=told the )FT(?![A-Za-z])"),
    Org("cnn", "CNN", r"(?<![A-Za-z])CNN(?![A-Za-z])|有線電視新聞網"),
    Org("cbs", "CBS", r"(?<![A-Za-z])CBS(?![A-Za-z])|哥倫比亞廣播公司"),
    Org("nbc", "NBC", r"(?<![A-Za-z])NBC(?![A-Za-z])|國家廣播公司"),
    Org("abc", "ABC", r"(?<![A-Za-z])ABC(?![A-Za-z])|美國廣播公司"),
    Org("fox", "FOXニュース", r"Fox News|폭스\s?뉴스|福斯新聞|霍士新聞"),
    Org("aljazeera", "アルジャジーラ", r"Al Jazeera|알자지라|半島電視台"),
    Org("guardian", "ガーディアン", r"(?<![A-Za-z])Guardian(?! Council)(?![A-Za-z])|가디언|衛報"),
    Org("politico", "ポリティコ", r"Politico|폴리티코|政治新聞網"),
    Org("axios", "アクシオス", r"Axios|악시오스"),
    Org("thehill", "ザ・ヒル", r"The Hill(?![A-Za-z])|더\s?힐" + _KO_END + r"|國會山莊報"),
    Org("nikkei", "日本経済新聞", r"Nikkei|닛케이|니혼게이자이|日經|日本經濟新聞"),
    Org("yomiuri", "読売新聞", r"Yomiuri|요미우리|讀賣"),
    Org("asahi", "朝日新聞", r"Asahi Shimbun|아사히\s?신문|朝日新聞"),
    Org("mainichi", "毎日新聞", r"Mainichi|마이니치|每日新聞"),
    Org("sankei", "産経新聞", r"Sankei|산케이|產經"),
    Org("globaltimes", "環球時報", r"Global Times|환구시보|環球時報|环球时报"),
    Org("peoplesdaily", "人民日報", r"People's Daily|인민일보|人民日報|人民日报"),
    Org("rodong", "労働新聞", r"Rodong Sinmun|노동신문|勞動新聞|劳动新闻"),
    Org(
        "scmp",
        "サウスチャイナ・モーニングポスト",
        r"South China Morning Post|사우스차이나모닝포스트|(?<![A-Za-z])SCMP(?![A-Za-z])|南華早報",
    ),
    Org("chosun", "朝鮮日報", r"Chosun Ilbo|조선일보|朝鮮日報"),
    Org("joongang", "中央日報", r"JoongAng|중앙일보|中央日報"),
    Org("dpa", "dpa通信", r"(?<![A-Za-z])dpa(?![A-Za-z])|(?<![A-Za-z])DPA(?![A-Za-z])|德新社"),
    Org("ansa", "ANSA通信", r"(?<![A-Za-z])ANSA(?![A-Za-z])|安莎社"),
    Org("irna", "IRNA通信", r"(?<![A-Za-z])IRNA(?![A-Za-z])|이르나|伊朗國家通訊社"),
    Org("anadolu", "アナドル通信", r"Anadolu|아나돌루|安納杜魯"),
]
_ORG_RE = re.compile("|".join(f"(?P<{org.key}>{org.pattern})" for org in ORGS))
_ORG_BY_KEY = {org.key: org for org in ORGS}


def _triggers(pattern: str) -> tuple[str, ...]:
    """The leading literal of every alternative ("교도\\s?통신" -> "교도"): a cheap substring test
    decides which organisations' patterns are worth running on a paragraph."""
    out = []
    for alternative in re.split(r"\|(?![^(]*\))", pattern):
        bare = re.sub(r"\(\?<?[!=][^)]*\)", "", alternative)
        literal = re.match(r"[^\\()\[\]?*+|{}^$]+", bare)
        if literal:
            out.append(literal.group(0).rstrip())
    return tuple(t for t in out if t)


_SCAN = [(org.key, _triggers(org.pattern), re.compile(org.pattern)) for org in ORGS]
# 全組織の手がかりを 1 つの正規表現に: 大半の段落はどの組織の名前も含まないので、まずこれで
# 調べて、含むときだけ組織ごとに調べる（媒体くらべ 7 日分で 1 回 1.5 秒かかっていた、2026-12-07）
_ANY_TRIGGER = re.compile(
    "|".join(re.escape(t) for t in sorted({t for _, ts, _ in _SCAN for t in ts}, key=len, reverse=True))
)


def _mentions(paragraph: str):
    """(key, start, end) of every organisation named in the paragraph, in text order."""
    if not _ANY_TRIGGER.search(paragraph):
        return []
    found = []
    for key, triggers, regex in _SCAN:
        if any(t in paragraph for t in triggers):
            found += [(key, m.start(), m.end()) for m in regex.finditer(paragraph)]
    found.sort(key=lambda f: f[1])
    return found


#: The outlets this library collects, by their source name (self-mentions are not citations).
SELF = {"BBC": "bbc", "CNA": "cna", "Yonhap": "yonhap"}

# A reporting word just before or after a name makes it a citation. English allows a few words
# between the verb and the name ("told news agency Reuters", "according to the BBC's US partner CBS").
_CUE_BEFORE_EN = re.compile(
    r"\b(?:according to|told|tells|telling|reported by|reports|reported|citing|cited by|quoted by|"
    r"quoting|interview with|interview on|speaking to|spoke to|comments to|statement to|"
    r"obtained by|wrote in|writing in|via)(?:\s+[\w'’.-]+){0,4}\s*$"
    r"|\b(?:confirmed|revealed|reveal|described|explained|said)(?:\s+[\w'’.-]+){0,3}\s+to\s*$",
    re.IGNORECASE,
)
_CUE_BEFORE_ZH = re.compile(r"(?:據|根據|綜合|综合|告訴|接受|引述|援引|轉述|引用|向|對|給|回應|回覆)[^，。、；]{0,6}$")
_CUE_AFTER_EN = re.compile(
    r"^[^.!?]{0,40}?\b(?:reported|reports|reporting|report|said|says|cited|quoted|revealed|obtained|"
    r"analysis|poll|survey|investigation|news agency)\b",
    re.IGNORECASE,
)
_CUE_AFTER_CJK = re.compile(
    r"^[^。！？]{0,24}?(?:報導|报道|報道|指出|披露|引述|分析|稱|表示|消息|調查|民調|取得|獲得|專訪|"
    r"訪問|認為|舉例|提到|證實|無法|置評|查詢|記者|說法|따르면|인용|논평|질의|인터뷰|통화|여론조사)"
)
#: 「華盛頓郵報」（The Washington Post）報導: the quote mark and the original name do not count as distance.
_ASIDE = re.compile(r"^[」”\"]?\s?[（(][^）)]{0,40}[）)]|^[」”\"]")
# Korean: "로이터통신은 … 보도했다", "블룸버그·로이터 통신이 보도했다" (the name as the subject of a
# reporting verb), and "더힐에 … 말했다" (told The Hill).
_KO_SUBJECT = re.compile(
    r"^(?:[·,]\s?[^\s·,]{1,12})*(?:\s?통신|\([A-Za-z]+\))?(?:은|는|이|가|도)\s(?P<rest>[^.。]{0,300})"
)
_KO_TOLD = re.compile(r"^(?:\s?통신)?(?:에|에게)\s(?P<rest>[^.。]{0,200})")
_KO_REPORTING = re.compile(
    r"보도|전했|밝혔|분석했|지적했|설명했|해설했|평가했|평했|진단했|내다봤|전망했|덧붙였|보냈|썼다|소개했|"
    r"주장했|꼬집었|추산했|추정했|집계했|비판했|주목했|예상했|관측했|짚었|논평했|인용했|확인했|입수했|공개했|폭로했"
)
_KO_SAID = re.compile(r"말했|밝혔|전했|설명했|털어놨")


def _cited(text: str, start: int, end: int) -> bool:
    before, after = text[max(0, start - 50) : start], text[end : end + 300]
    after = _ASIDE.sub("", after, count=1)
    if _CUE_BEFORE_EN.search(before) or _CUE_BEFORE_ZH.search(before[-12:]):
        return True
    if _CUE_AFTER_EN.search(after) or _CUE_AFTER_CJK.search(after):
        return True
    subject = _KO_SUBJECT.match(after)
    if subject and _KO_REPORTING.search(subject["rest"]):
        return True
    told = _KO_TOLD.match(after)
    return bool(told and _KO_SAID.search(told["rest"]))


# --- the outlet's own reporting -------------------------------------------------------

_OWN = {
    "bbc": [
        (
            re.compile(r"(?:told|tells|telling|speaking to|spoke to|spoken to|interview with|said to)\s(?:the\s)?BBC"),
            "独自インタビュー",
        ),
        (re.compile(r"BBC Verify"), "BBC Verify の検証"),
        (
            re.compile(r"BBC (?:has |had )?(?:seen|obtained|analysed|analyzed|verified|established|confirmed)"),
            "BBC が独自に確認",
        ),
    ],
    "cna": [
        (
            re.compile(r"(?:接受|告訴|向|對|回覆|回應)中央社(?:記者)?|中央社(?:記者)?(?:訪問|專訪|採訪|詢問|查證)"),
            "独自取材",
        )
    ],
    "yonhap": [
        (
            re.compile(
                r"연합뉴스(?:와의|와|에|에게)\s*(?:전화\s*|서면\s*)?(?:인터뷰|통화|말했|밝혔|전했)"
                r"|연합뉴스(?:가|는)\s*(?:입수|취재|확인)"
            ),
            "独自取材",
        )
    ],
}

# --- datelines ---------------------------------------------------------------------

_CNA_DATELINE = re.compile(
    r"^[（(]中央社(?:記者\s*(?P<reporter>[^）)]*?)\s+)?(?P<place>[^\s\d（）()]{1,30}?)\s*\d{1,2}日"
    r"(?:\d{1,2}時)?\s*(?P<kind>專電|綜合外電報導|外電報導|綜合報導|電)[）)]"
)
_YONHAP_DATELINE = re.compile(r"^\((?P<place>[^=()]{1,12})=연합뉴스\)\s*(?:[^=]*?(?P<kind>특파원|기자))?[^=]*=")

#: Dateline places as written by CNA (Traditional Chinese) and Yonhap (Hangul), in Japanese.
PLACES = {
    "台北": "台北",
    "臺北": "台北",
    "華盛頓": "ワシントン",
    "東京": "東京",
    "巴黎": "パリ",
    "基輔": "キーウ",
    "首爾": "ソウル",
    "倫敦": "ロンドン",
    "雪梨": "シドニー",
    "梵蒂岡": "バチカン",
    "利雅德": "リヤド",
    "曼谷": "バンコク",
    "杜拜": "ドバイ",
    "布魯塞爾": "ブリュッセル",
    "吉隆坡": "クアラルンプール",
    "德黑蘭": "テヘラン",
    "新德里": "ニューデリー",
    "維爾紐斯": "ビリニュス",
    "紐約": "ニューヨーク",
    "莫斯科": "モスクワ",
    "新加坡": "シンガポール",
    "斯德哥爾摩": "ストックホルム",
    "洛杉磯": "ロサンゼルス",
    "布拉格": "プラハ",
    "奈洛比": "ナイロビ",
    "索菲亞": "ソフィア",
    "華沙": "ワルシャワ",
    "雅加達": "ジャカルタ",
    "日內瓦": "ジュネーブ",
    "馬尼拉": "マニラ",
    "開羅": "カイロ",
    "舊金山": "サンフランシスコ",
    "貝爾法斯特": "ベルファスト",
    "北京": "北京",
    "上海": "上海",
    "香港": "香港",
    "柏林": "ベルリン",
    "羅馬": "ローマ",
    "耶路撒冷": "エルサレム",
    "特拉維夫": "テルアビブ",
    "河內": "ハノイ",
    "胡志明市": "ホーチミン",
    "大阪": "大阪",
    "釜山": "釜山",
    "平壤": "平壌",
    "渥太華": "オタワ",
    "坎培拉": "キャンベラ",
    "墨西哥城": "メキシコ市",
    "聖保羅": "サンパウロ",
    "伊斯坦堡": "イスタンブール",
    "安卡拉": "アンカラ",
    "多哈": "ドーハ",
    "巴格達": "バグダッド",
    "喀布爾": "カブール",
    "伊斯蘭堡": "イスラマバード",
    "仰光": "ヤンゴン",
    "金邊": "プノンペン",
    "威靈頓": "ウェリントン",
    "芝加哥": "シカゴ",
    "哥本哈根": "コペンハーゲン",
    "奧斯陸": "オスロ",
    "赫爾辛基": "ヘルシンキ",
    "維也納": "ウィーン",
    "馬德里": "マドリード",
    "里斯本": "リスボン",
    "阿姆斯特丹": "アムステルダム",
    "海牙": "ハーグ",
    "雅典": "アテネ",
    "布達佩斯": "ブダペスト",
    "聯合國": "国連",
    "台中": "台中",
    "高雄": "高雄",
    "台南": "台南",
    "新竹": "新竹",
    "花蓮": "花蓮",
    "桃園": "桃園",
    "宜蘭": "宜蘭",
    "嘉義": "嘉義",
    "屏東": "屏東",
    "金門": "金門",
    "워싱턴": "ワシントン",
    "카이로": "カイロ",
    "런던": "ロンドン",
    "샌프란시스코": "サンフランシスコ",
    "멕시코시티": "メキシコ市",
    "바티칸": "バチカン",
    "뉴욕": "ニューヨーク",
    "베를린": "ベルリン",
    "베이징": "北京",
    "도쿄": "東京",
    "서울": "ソウル",
    "파리": "パリ",
    "브뤼셀": "ブリュッセル",
    "모스크바": "モスクワ",
    "상하이": "上海",
    "홍콩": "香港",
    "타이베이": "台北",
    "하노이": "ハノイ",
    "방콕": "バンコク",
    "자카르타": "ジャカルタ",
    "뉴델리": "ニューデリー",
    "시드니": "シドニー",
    "제네바": "ジュネーブ",
    "로마": "ローマ",
    "예루살렘": "エルサレム",
    "이스탄불": "イスタンブール",
    "두바이": "ドバイ",
    "테헤란": "テヘラン",
    "키이우": "キーウ",
    "오사카": "大阪",
    "부산": "釜山",
    "평양": "平壌",
    "오타와": "オタワ",
    "상파울루": "サンパウロ",
    "로스앤젤레스": "ロサンゼルス",
    "시카고": "シカゴ",
    "마드리드": "マドリード",
    "빈": "ウィーン",
    "프라하": "プラハ",
    "바르샤바": "ワルシャワ",
    "쿠알라룸푸르": "クアラルンプール",
    "싱가포르": "シンガポール",
    "마닐라": "マニラ",
    "리야드": "リヤド",
    "요하네스버그": "ヨハネスブルク",
    "나이로비": "ナイロビ",
    "부에노스아이레스": "ブエノスアイレス",
    "리우데자네이루": "リオデジャネイロ",
    "토론토": "トロント",
    "밴쿠버": "バンクーバー",
    "휴스턴": "ヒューストン",
    "실리콘밸리": "シリコンバレー",
    "선양": "瀋陽",
    "광저우": "広州",
    "프랑크푸르트": "フランクフルト",
    "암스테르담": "アムステルダム",
    "스톡홀름": "ストックホルム",
    "헬싱키": "ヘルシンキ",
    "오슬로": "オスロ",
    "코펜하겐": "コペンハーゲン",
    "아테네": "アテネ",
    "부다페스트": "ブダペスト",
    "리스본": "リスボン",
    "유엔": "国連",
    "세종": "世宗",
    "인천": "仁川",
    "대전": "大田",
    "대구": "大邱",
    "광주": "光州",
    "수원": "水原",
    "춘천": "春川",
    "청주": "清州",
    "전주": "全州",
    "창원": "昌原",
    "울산": "蔚山",
    "제주": "済州",
    "안동": "安東",
    "포항": "浦項",
    "판문점": "板門店",
    "파주": "坡州",
    "의정부": "議政府",
    "홍성": "洪城",
    "무안": "務安",
    "강릉": "江陵",
    "曼徹斯特": "マンチェスター",
    "蒙特婁": "モントリオール",
    "西雅圖": "シアトル",
    "克里夫蘭": "クリーブランド",
    "伊斯蘭馬巴德": "イスラマバード",
    "巴拿馬市": "パナマ市",
    "米蘭": "ミラノ",
    "地拉那": "ティラナ",
    "波士頓": "ボストン",
    "休士頓": "ヒューストン",
    "邁阿密": "マイアミ",
    "溫哥華": "バンクーバー",
    "多倫多": "トロント",
    "布宜諾斯艾利斯": "ブエノスアイレス",
    "里約熱內盧": "リオデジャネイロ",
    "約翰尼斯堡": "ヨハネスブルク",
    "阿布達比": "アブダビ",
    "貝魯特": "ベイルート",
    "大馬士革": "ダマスカス",
    "安曼": "アンマン",
    "加薩": "ガザ",
    "巴庫": "バクー",
    "第比利斯": "トビリシ",
    "明斯克": "ミンスク",
    "塔林": "タリン",
    "里加": "リガ",
    "布加勒斯特": "ブカレスト",
    "貝爾格勒": "ベオグラード",
    "都柏林": "ダブリン",
    "愛丁堡": "エディンバラ",
    "法蘭克福": "フランクフルト",
    "慕尼黑": "ミュンヘン",
    "蘇黎世": "チューリッヒ",
    "伯恩": "ベルン",
    "盧森堡": "ルクセンブルク",
    "斯特拉斯堡": "ストラスブール",
    "墨爾本": "メルボルン",
    "奧克蘭": "オークランド",
    "達卡": "ダッカ",
    "可倫坡": "コロンボ",
    "加德滿都": "カトマンズ",
    "烏蘭巴托": "ウランバートル",
    "海參崴": "ウラジオストク",
    "永珍": "ビエンチャン",
    "沖繩": "沖縄",
    "那霸": "那覇",
    "福岡": "福岡",
    "札幌": "札幌",
    "京都": "京都",
    "廣島": "広島",
    "長崎": "長崎",
    "名古屋": "名古屋",
    "橫濱": "横浜",
    "神戶": "神戸",
    "이슬라마바드": "イスラマバード",
    "베이루트": "ベイルート",
    "앙카라": "アンカラ",
    "아부다비": "アブダビ",
    "도하": "ドーハ",
    "바그다드": "バグダッド",
    "카불": "カブール",
    "다카": "ダッカ",
    "양곤": "ヤンゴン",
    "프놈펜": "プノンペン",
    "울란바토르": "ウランバートル",
    "블라디보스토크": "ウラジオストク",
    "비엔티안": "ビエンチャン",
    "웰링턴": "ウェリントン",
    "캔버라": "キャンベラ",
    "멜버른": "メルボルン",
    "오클랜드": "オークランド",
    "상트페테르부르크": "サンクトペテルブルク",
    "민스크": "ミンスク",
    "탈린": "タリン",
    "리가": "リガ",
    "빌뉴스": "ビリニュス",
    "부쿠레슈티": "ブカレスト",
    "베오그라드": "ベオグラード",
    "더블린": "ダブリン",
    "에든버러": "エディンバラ",
    "뮌헨": "ミュンヘン",
    "취리히": "チューリッヒ",
    "베른": "ベルン",
    "보스턴": "ボストン",
    "마이애미": "マイアミ",
    "시애틀": "シアトル",
    "애틀랜타": "アトランタ",
    "텔아비브": "テルアビブ",
    "가자": "ガザ",
    "바쿠": "バクー",
    "트빌리시": "トビリシ",
    "하바나": "ハバナ",
    "보고타": "ボゴタ",
    "리마": "リマ",
    "산티아고": "サンティアゴ",
    "카라카스": "カラカス",
    "브라질리아": "ブラジリア",
    "아디스아바바": "アディスアベバ",
    "라고스": "ラゴス",
    "다마스쿠스": "ダマスカス",
    "암만": "アンマン",
    "쿠웨이트": "クウェート",
    "앙골라": "アンゴラ",
    # the other cities of Korea (市), and the province and city merged in 2026
    "성남": "城南",
    "안양": "安養",
    "부천": "富川",
    "광명": "光明",
    "평택": "平沢",
    "동두천": "東豆川",
    "안산": "安山",
    "고양": "高陽",
    "과천": "果川",
    "구리": "九里",
    "남양주": "南楊州",
    "오산": "烏山",
    "시흥": "始興",
    "군포": "軍浦",
    "의왕": "義王",
    "하남": "河南",
    "용인": "龍仁",
    "이천": "利川",
    "안성": "安城",
    "김포": "金浦",
    "화성": "華城",
    "양주": "楊州",
    "포천": "抱川",
    "여주": "驪州",
    "원주": "原州",
    "동해": "東海",
    "태백": "太白",
    "속초": "束草",
    "삼척": "三陟",
    "충주": "忠州",
    "제천": "堤川",
    "천안": "天安",
    "공주": "公州",
    "보령": "保寧",
    "아산": "牙山",
    "서산": "瑞山",
    "논산": "論山",
    "계룡": "鶏龍",
    "당진": "唐津",
    "군산": "群山",
    "익산": "益山",
    "정읍": "井邑",
    "남원": "南原",
    "김제": "金堤",
    "목포": "木浦",
    "여수": "麗水",
    "순천": "順天",
    "나주": "羅州",
    "광양": "光陽",
    "경주": "慶州",
    "김천": "金泉",
    "구미": "亀尾",
    "영주": "栄州",
    "영천": "永川",
    "상주": "尚州",
    "문경": "聞慶",
    "경산": "慶山",
    "진주": "晋州",
    "통영": "統営",
    "사천": "泗川",
    "김해": "金海",
    "밀양": "密陽",
    "거제": "巨済",
    "양산": "梁山",
    "전남광주": "全南光州",
    "棕櫚灘": "パームビーチ",
    "팜비치": "パームビーチ",
    "西棕櫚灘": "ウェストパームビーチ",
    "웨스트팜비치": "ウェストパームビーチ",
    "拉斯維加斯": "ラスベガス",
    "라스베이거스": "ラスベガス",
    "聖荷西": "サンノゼ",
    "새너제이": "サンノゼ",
    "奧斯汀": "オースティン",
    "오스틴": "オースティン",
    "達拉斯": "ダラス",
    "댈러스": "ダラス",
    "底特律": "デトロイト",
    "디트로이트": "デトロイト",
    "費城": "フィラデルフィア",
    "필라델피아": "フィラデルフィア",
    "明尼亞波利斯": "ミネアポリス",
    "미니애폴리스": "ミネアポリス",
    "檀香山": "ホノルル",
    "호놀룰루": "ホノルル",
    "卡加利": "カルガリー",
    "캘거리": "カルガリー",
    "達沃斯": "ダボス",
    "다보스": "ダボス",
    "巴塞隆納": "バルセロナ",
    "바르셀로나": "バルセロナ",
    "威尼斯": "ベネチア",
    "베네치아": "ベネチア",
    "尼斯": "ニース",
    "니스": "ニース",
    "馬賽": "マルセイユ",
    "마르세유": "マルセイユ",
    "里昂": "リヨン",
    "리옹": "リヨン",
    "漢堡": "ハンブルク",
    "함부르크": "ハンブルク",
    "鹿特丹": "ロッテルダム",
    "로테르담": "ロッテルダム",
    "根特": "ヘント",
    "헨트": "ヘント",
    "雷克雅維克": "レイキャビク",
    "레이캬비크": "レイキャビク",
    "哈爾科夫": "ハルキウ",
    "哈爾基夫": "ハルキウ",
    "하르키우": "ハルキウ",
    "奧德薩": "オデーサ",
    "敖德薩": "オデーサ",
    "오데사": "オデーサ",
    "利沃夫": "リビウ",
    "르비우": "リビウ",
    "奇西瑙": "キシナウ",
    "키시너우": "キシナウ",
    "葉里溫": "エレバン",
    "예레반": "エレバン",
    "阿斯塔納": "アスタナ",
    "아스타나": "アスタナ",
    "塔什干": "タシケント",
    "타슈켄트": "タシケント",
    "約旦河西岸": "ヨルダン川西岸",
    "요르단강서안": "ヨルダン川西岸",
    "伯利恆": "ベツレヘム",
    "베들레헴": "ベツレヘム",
    "拉瑪拉": "ラマラ",
    "拉馬拉": "ラマラ",
    "拉姆安拉": "ラマラ",
    "라말라": "ラマラ",
    "沙那": "サヌア",
    "사나": "サヌア",
    "麥納瑪": "マナマ",
    "마나마": "マナマ",
    "馬斯喀特": "マスカット",
    "무스카트": "マスカット",
    "吉達": "ジッダ",
    "제다": "ジッダ",
    "白夏瓦": "ペシャワル",
    "페샤와르": "ペシャワル",
    "喀拉蚩": "カラチ",
    "카라치": "カラチ",
    "拉合爾": "ラホール",
    "라호르": "ラホール",
    "孟買": "ムンバイ",
    "뭄바이": "ムンバイ",
    "邦加羅爾": "ベンガルール",
    "벵갈루루": "ベンガルール",
    "瑪萊": "マレ",
    "말레": "マレ",
    "峴港": "ダナン",
    "다낭": "ダナン",
    "清邁": "チェンマイ",
    "치앙마이": "チェンマイ",
    "普吉": "プーケット",
    "普吉島": "プーケット",
    "푸껫": "プーケット",
    "峇里島": "バリ島",
    "발리": "バリ島",
    "宿霧": "セブ",
    "세부": "セブ",
    "奈比多": "ネピドー",
    "奈比都": "ネピドー",
    "네피도": "ネピドー",
    "澳門": "マカオ",
    "마카오": "マカオ",
    "深圳": "深圳",
    "선전": "深圳",
    "天津": "天津",
    "톈진": "天津",
    "重慶": "重慶",
    "충칭": "重慶",
    "成都": "成都",
    "청두": "成都",
    "武漢": "武漢",
    "우한": "武漢",
    "青島": "青島",
    "칭다오": "青島",
    "大連": "大連",
    "다롄": "大連",
    "丹東": "丹東",
    "단둥": "丹東",
    "廈門": "アモイ",
    "샤먼": "アモイ",
    "仙台": "仙台",
    "센다이": "仙台",
    "塞內加爾達卡": "ダカール",
    "다카르": "ダカール",
    "開普敦": "ケープタウン",
    "케이프타운": "ケープタウン",
    "普利托利亞": "プレトリア",
    "프리토리아": "プレトリア",
    "金夏沙": "キンシャサ",
    "킨샤사": "キンシャサ",
    "喀土木": "ハルツーム",
    "喀土穆": "ハルツーム",
    "하르툼": "ハルツーム",
    "的黎波里": "トリポリ",
    "트리폴리": "トリポリ",
    "突尼斯": "チュニス",
    "튀니스": "チュニス",
    "阿爾及爾": "アルジェ",
    "알제": "アルジェ",
    "拉巴特": "ラバト",
    "라바트": "ラバト",
    "伯斯": "パース",
    "퍼스": "パース",
    "布里斯本": "ブリスベン",
    "브리즈번": "ブリスベン",
    "阿得雷德": "アデレード",
    "애들레이드": "アデレード",
    "基多": "キト",
    "키토": "キト",
    "拉巴斯": "ラパス",
    "라파스": "ラパス",
    "亞松森": "アスンシオン",
    "아순시온": "アスンシオン",
    "蒙特維多": "モンテビデオ",
    "몬테비데오": "モンテビデオ",
    "太子港": "ポルトープランス",
    "포르토프랭스": "ポルトープランス",
    "新北": "新北",
    "基隆": "基隆",
    "苗栗": "苗栗",
    "彰化": "彰化",
    "南投": "南投",
    "雲林": "雲林",
    "台東": "台東",
    "臺東": "台東",
    "澎湖": "澎湖",
    "馬祖": "馬祖",
    "連江": "馬祖",
    "科威特": "クウェート",
    "科威特市": "クウェート",
    "墨西哥市": "メキシコ市",
    "矽谷": "シリコンバレー",
    "波哥大": "ボゴタ",
    "利馬": "リマ",
    "卡拉卡斯": "カラカス",
    "巴西利亞": "ブラジリア",
    "阿迪斯阿貝巴": "アディスアベバ",
    "拉哥斯": "ラゴス",
    "哈瓦那": "ハバナ",
    "亞特蘭大": "アトランタ",
    "聖彼得堡": "サンクトペテルブルク",
    "瀋陽": "瀋陽",
    "廣州": "広州",
    "聯合國總部": "国連",
    "臺中": "台中",
    "臺南": "台南",
}
#: Home bases: a reporter here is at the outlet's own desk, not a correspondent abroad.
HOME = {
    "cna": {
        "台北",
        "臺北",
        "台中",
        "高雄",
        "台南",
        "新竹",
        "花蓮",
        "桃園",
        "宜蘭",
        "嘉義",
        "屏東",
        "金門",
        "新北",
        "基隆",
        "苗栗",
        "彰化",
        "南投",
        "雲林",
        "台東",
        "臺東",
        "澎湖",
        "馬祖",
        "連江",
        "臺中",
        "臺南",
    },
    "yonhap": {
        "서울",
        "세종",
        "인천",
        "대전",
        "대구",
        "광주",
        "수원",
        "춘천",
        "청주",
        "전주",
        "창원",
        "울산",
        "제주",
        "안동",
        "포항",
        "판문점",
        "파주",
        "의정부",
        "홍성",
        "무안",
        "강릉",
        "부산",
        "성남",
        "안양",
        "부천",
        "광명",
        "평택",
        "동두천",
        "안산",
        "고양",
        "과천",
        "구리",
        "남양주",
        "오산",
        "시흥",
        "군포",
        "의왕",
        "하남",
        "용인",
        "이천",
        "안성",
        "김포",
        "화성",
        "양주",
        "포천",
        "여주",
        "원주",
        "동해",
        "태백",
        "속초",
        "삼척",
        "충주",
        "제천",
        "천안",
        "공주",
        "보령",
        "아산",
        "서산",
        "논산",
        "계룡",
        "당진",
        "군산",
        "익산",
        "정읍",
        "남원",
        "김제",
        "목포",
        "여수",
        "순천",
        "나주",
        "광양",
        "경주",
        "김천",
        "구미",
        "영주",
        "영천",
        "상주",
        "문경",
        "경산",
        "진주",
        "통영",
        "사천",
        "김해",
        "밀양",
        "거제",
        "양산",
        "전남광주",
    },
}


#: Between two places of one dateline: 「巴黎／米蘭」, "서울·이스탄불".
PLACE_SPLIT = re.compile(r"[／/、·・]")


#: Every place the locale files can say.
_TOLD = frozenset(PLACES.values())
_HANGUL = re.compile("[가-힣]")


def _place_ja(place: str) -> str:
    """「奈及利亞拉哥斯」 -> 「ラゴス」, 「嘉義縣」 -> 「嘉義」: CNA writes the country or the state before a town."""
    if place in PLACES or _HANGUL.search(place):
        return PLACES.get(place, place)
    endings = (place[at:] for at in range(len(place) - 1))
    return next((PLACES[word] for end in endings for word in (end, end.rstrip("縣市")) if word in PLACES), place)


def place_ja(place: str) -> str:
    """「巴黎／米蘭」 -> 「パリ・ミラノ」 (a place not in the table is kept as written: ``_told`` finds words for it)."""
    return "・".join(_place_ja(part.strip()) for part in PLACE_SPLIT.split(place) if part.strip())


def _at_home(outlet: str, place: str) -> bool:
    """Whether a reporter there is at the outlet's own desk: no correspondent."""
    towns = HOME[outlet] | (names.table()["places"].keys() if outlet == "yonhap" else set())
    return all(part.strip() in towns or part.strip().rstrip("縣市") in towns for part in PLACE_SPLIT.split(place))


def dateline(source: str, first: str) -> dict | None:
    """{"kind": correspondent|staff|wire|compiled, "place", "place_ja", "label"} from an opening paragraph."""
    me = SELF.get(source)
    text = (first or "").lstrip()
    if me == "cna":
        match = _CNA_DATELINE.match(text)
        if not match:
            return None
        place, kind = match["place"], match["kind"]
        if kind in ("綜合外電報導", "外電報導"):
            kind = "wire"
        elif kind == "綜合報導":
            kind = "compiled"
        elif match["reporter"] is not None and not _at_home("cna", place):
            kind = "correspondent"
        else:
            kind = "staff"
    elif me == "yonhap":
        match = _YONHAP_DATELINE.match(text)
        if not match:
            return None
        place = match["place"].strip()
        kind = "correspondent" if match["kind"] == "특파원" or not _at_home("yonhap", place) else "staff"
    else:
        return None
    ja = place_ja(place)
    label = {
        "correspondent": f"{ja}の特派員",
        "staff": f"{ja}の記者",
        "wire": f"外電のまとめ（{ja}発）",
        "compiled": "複数の報道のまとめ",
    }[kind]
    return {"kind": kind, "place": place, "place_ja": ja, "label": label}


# --- in the page's language ----------------------------------------------------------------
# Analyses are kept (in memory) in Japanese; what a page shows is said in its own language when it
# is made (newsreader/i18n.py; Japanese outside a page). Organisations and places are looked up by
# their Japanese names.


def _say(ja: str, **values) -> str:
    from newsreader import i18n

    return i18n.text(ja, **values)


def _listed(said: list[str], limit: int = 0) -> str:
    """「東京・ソウル ほか2」 of names that are in the page's language already."""
    shown = _say("・").join(said[:limit] if limit else said)
    return shown + (_say(" ほか{n}", n=len(said) - limit) if limit and len(said) > limit else "")


def _told(place: str, staff: bool = False) -> str:
    """A place in the page's language. One the table does not know stays as written for those who read that writing;
    for the others it is a Korean town in Han characters, else the country (named with it, or the outlet's own for its
    ``staff``), else "": a page in Japanese or Korean said 「科威特市発」 and 「진도の特派員」."""
    from newsreader import i18n

    lang, korean = i18n.current(), bool(_HANGUL.search(place))
    if place in _TOLD or place.isascii() or lang == ("ko" if korean else "zh-TW"):
        return _say(place)
    if korean and lang != "en-GB" and place in names.table()["places"]:
        return names.table()["places"][place]
    own = "410" if korean else "158"
    return countries.name(own if staff else min(countries.countries_in(place), default=""), lang)


def _towns(places: list[str], kind: str) -> list[str]:
    return list(dict.fromkeys(filter(None, (_told(place, kind == "staff") for place in places))))


def dateline_label(dateline: dict) -> str:
    """「東京の特派員」, 「外電のまとめ（キーウ発）」 … in the page's language."""
    if not dateline:
        return ""
    kind = dateline["kind"]
    towns = [] if kind == "compiled" else _towns([part for part in dateline["place_ja"].split("・") if part], kind)
    if not towns:
        return _say(KIND_LABELS[kind])
    return _say(
        {"correspondent": "{place}の特派員", "staff": "{place}の記者", "wire": "外電のまとめ（{place}発）"}[kind],
        place=_listed(towns),
    )


# --- one article ---------------------------------------------------------------------


def analyze(source: str, paragraphs: list[str]) -> dict:
    """{"dateline", "cites": [{"key", "label", "count"}], "named": [...], "own": [labels]}."""
    me = SELF.get(source, "")
    paragraphs = [p for p in (paragraphs or []) if p]
    found: dict[str, dict] = {}
    for paragraph in paragraphs:
        seen_here: set[str] = set()
        for key, start, end in _mentions(paragraph):
            if key == me:
                continue
            entry = found.setdefault(
                key, {"key": key, "label": _ORG_BY_KEY[key].label, "count": 0, "cited": False, "order": len(found)}
            )
            if key not in seen_here:
                entry["count"] += 1
                seen_here.add(key)
            if not entry["cited"] and _cited(paragraph, start, end):
                entry["cited"] = True
    ordered = sorted(found.values(), key=lambda e: (-e["count"], e["order"]))
    clean = [{"key": e["key"], "label": e["label"], "count": e["count"]} for e in ordered]
    own = []
    text = "\n".join(paragraphs)
    for pattern, label in _OWN.get(me, []):
        if pattern.search(text) and label not in own:
            own.append(label)
    return {
        "dateline": dateline(source, paragraphs[0]) if paragraphs else None,
        "cites": [c for c, e in zip(clean, ordered) if e["cited"]],
        "named": [c for c, e in zip(clean, ordered) if not e["cited"]],
        "own": own,
    }


def _kind_label(kind: str, places: list[str], limit: int = 4) -> str:
    """Several articles of one outlet: 「外電のまとめ（キーウ・モスクワ発）」, 「特派員（東京・ソウル）」."""
    towns = [] if kind == "compiled" else _towns(places, kind)
    if not towns:
        return _say(KIND_LABELS[kind])
    return _say(
        {"correspondent": "特派員（{places}）", "staff": "記者（{places}）", "wire": "外電のまとめ（{places}発）"}[
            kind
        ],
        places=_listed(towns, limit),
    )


def summary_line(info: dict, limit: int = 3) -> str:
    """One short line: 「東京の特派員 · 出典: 共同通信・NHK」."""
    parts = []
    if info.get("dateline"):
        parts.append(dateline_label(info["dateline"]))
    parts += [_say(label) for label in info.get("own", [])[:1]]
    cites = info.get("cites") or []
    if cites:
        parts.append(_say("出典: {list}", list=_listed([_say(c["label"]) for c in cites], limit)))
    return " · ".join(parts)


# --- a group of articles -----------------------------------------------------------------


def compare(members: list[dict]) -> dict:
    """members: [{"id", "source", "info"}]. Organisations cited by two or more outlets (the
    reports may not be independent), and members citing another outlet of the same group."""
    outlets_in_group = {SELF.get(m["source"]): m["source"] for m in members if SELF.get(m["source"])}
    by_org: dict[str, dict] = {}
    internal: list[dict] = []
    for m in members:
        for cite in m["info"]["cites"]:
            entry = by_org.setdefault(cite["key"], {"label": cite["label"], "outlets": []})
            if m["source"] not in entry["outlets"]:
                entry["outlets"].append(m["source"])
            target = outlets_in_group.get(cite["key"])
            if (
                target
                and target != m["source"]
                and not any(i["from"] == m["source"] and i["to"] == target for i in internal)
            ):
                internal.append({"from": m["source"], "to": target, "id": m["id"]})
    shared = [{"label": v["label"], "outlets": v["outlets"]} for v in by_org.values() if len(v["outlets"]) > 1]
    shared.sort(key=lambda s: -len(s["outlets"]))
    kinds = {}
    for m in members:
        if m["info"]["dateline"]:
            kinds.setdefault(m["source"], [])
            label = m["info"]["dateline"]["label"]
            if label not in kinds[m["source"]]:
                kinds[m["source"]].append(label)
    own = {}
    for m in members:
        for label in m["info"]["own"]:
            own.setdefault(m["source"], [])
            if label not in own[m["source"]]:
                own[m["source"]].append(label)
    return {
        "shared": shared,
        "internal": internal,
        "datelines": kinds,
        "own": own,
        "any": bool(shared or internal or kinds or own or by_org),
    }


# --- reading from the library ------------------------------------------------------------

#: Analyses kept in memory, keyed by (id, mtime, size): an article's text changes only when re-saved.
_CACHE: OrderedDict[tuple, dict] = OrderedDict()
_CACHE_SIZE = 4000
_CACHE_LOCK = threading.Lock()


def _cached(row, decode) -> dict:
    key = (row["id"], row["mtime"], row["size"])
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    content = decode(row["content"], row) if row["content"] is not None else None
    info = analyze(row["source"] or "", (content or {}).get("paragraphs") or [])
    with _CACHE_LOCK:
        _CACHE[key] = info
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    return info


def for_ids(db_path: Path, ids: list[int]) -> dict[int, dict]:
    from newsreader.library import index

    if not ids:
        return {}
    with closing(index.connect(db_path)) as db:
        rows = db.execute(
            "SELECT id, source, title, url, published, mtime, size, content FROM articles "
            "WHERE error = '' AND id IN (%s)" % ",".join("?" * len(ids)),
            tuple(ids),
        ).fetchall()
    return {row["id"]: _cached(row, index.decode_content) for row in rows}


def story(db_path: Path, members: list[dict]) -> dict:
    """For a group page: a line per article, each outlet's summary, and the notes of compare()."""
    infos = for_ids(db_path, [m["id"] for m in members])
    rows = [
        {"id": m["id"], "source": m.get("source") or "", "info": infos[m["id"]]} for m in members if m["id"] in infos
    ]
    lines = {row["id"]: summary_line(row["info"]) for row in rows}
    outlets: dict[str, dict] = {}
    for row in rows:
        entry = outlets.setdefault(row["source"], {"source": row["source"], "places": {}, "own": [], "cites": {}})
        info = row["info"]
        if info["dateline"]:
            places = entry["places"].setdefault(info["dateline"]["kind"], [])
            for place in info["dateline"]["place_ja"].split("・"):
                if place and place not in places:
                    places.append(place)
        for label in info["own"]:
            if label not in entry["own"]:
                entry["own"].append(label)
        for cite in info["cites"]:
            entry["cites"][cite["label"]] = entry["cites"].get(cite["label"], 0) + 1
    for e in outlets.values():
        e["datelines"] = [_kind_label(kind, places) for kind, places in e["places"].items()]
    summary = [
        {
            "source": e["source"],
            "datelines": e["datelines"],
            "own": e["own"],
            "cites": [label for label, _ in sorted(e["cites"].items(), key=lambda kv: -kv[1])],
        }
        for e in outlets.values()
        if e["datelines"] or e["own"] or e["cites"]
    ]
    notes = compare(rows)
    return {
        "lines": {k: v for k, v in lines.items() if v},
        "outlets": summary,
        "shared": notes["shared"],
        "internal": notes["internal"],
    }


#: (database, days, hour) -> (index stamp, result): 媒体くらべ is worked out again only after the
#: index changes or the hour turns (the window moves), not on every visit.
_PROFILES: dict[tuple, tuple] = {}


def profiles(db_path: Path, days: int = 7, now: datetime | None = None) -> dict[str, dict]:
    """媒体くらべ: per outlet, how its articles were reported and whom they cite most."""
    from newsreader.library import index

    if now is not None:
        return _profiles(db_path, days, now)
    now = datetime.now(UTC)
    key = (str(db_path), days, now.strftime("%Y%m%d%H"))
    stamp = index.db_stamp(db_path)
    hit = _PROFILES.get(key)
    if hit is not None and hit[0] == stamp and stamp:
        return copy.deepcopy(hit[1])
    value = _profiles(db_path, days, now)
    if len(_PROFILES) > 16:
        _PROFILES.clear()
    _PROFILES[key] = (stamp, value)
    return copy.deepcopy(value)


def _profiles(db_path: Path, days: int, now: datetime) -> dict[str, dict]:
    from newsreader.library import index

    now = now.replace(tzinfo=None)
    since = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with closing(index.connect(db_path)) as db:
        rows = db.execute(
            "SELECT id, source, title, url, published, mtime, size, content FROM articles "
            "WHERE error = '' AND source != '' AND published >= ?",
            (since,),
        ).fetchall()
    out: dict[str, dict] = {}
    for row in rows:
        info = _cached(row, index.decode_content)
        entry = out.setdefault(row["source"], {"articles": 0, "kinds": {}, "own": 0, "cites": {}, "citing": 0})
        entry["articles"] += 1
        if info["dateline"]:
            kind = info["dateline"]["kind"]
            entry["kinds"][kind] = entry["kinds"].get(kind, 0) + 1
        if info["own"]:
            entry["own"] += 1
        if info["cites"]:
            entry["citing"] += 1
        for cite in info["cites"]:
            entry["cites"][cite["label"]] = entry["cites"].get(cite["label"], 0) + 1
    for entry in out.values():
        entry["top_cites"] = sorted(entry["cites"].items(), key=lambda kv: -kv[1])[:5]
        entry["bias"] = bias(entry["cites"])
        entry["kind_rows"] = [(KIND_LABELS[k], entry["kinds"][k]) for k in KIND_LABELS if entry["kinds"].get(k)]
    return out


#: 出典の偏り目安: at least this many citations before a lean is shown at all.
BIAS_MIN_CITES = 5


def bias(cites: dict[str, int]) -> dict | None:
    """出典の偏り目安: how much an outlet's citations lean on one source. {"share": % of citations that
    go to the most cited source, "top": its label, "level": "分散" | "やや偏り" | "偏りが大きい", "spread":
    how many sources make up 80 % of the citations}; None with too few citations to say."""
    total = sum(cites.values())
    if total < BIAS_MIN_CITES:
        return None
    ranked = sorted(cites.items(), key=lambda kv: -kv[1])
    share = round(100 * ranked[0][1] / total)
    covered, spread = 0, 0
    for _, n in ranked:
        covered += n
        spread += 1
        if covered >= 0.8 * total:
            break
    level = "偏りが大きい" if share >= 50 else "やや偏り" if share >= 30 else "分散"
    return {"share": share, "top": ranked[0][0], "level": level, "spread": spread}


KIND_LABELS = {
    "correspondent": "特派員",
    "staff": "本社・国内の記者",
    "wire": "外電のまとめ",
    "compiled": "複数の報道のまとめ",
}
