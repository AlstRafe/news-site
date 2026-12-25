"""ニュース地図: which countries the articles are about, counted from headlines and openings (no translation).

A country is found by its name or its capital in the article's own language (English, Traditional
Chinese, Korean); the search (search.py) uses the same words, so a country's search finds what the map counts.
The map's outlines are Natural Earth's 1:110m countries (public domain) as packed by
world-atlas 2.0.2 (ISC licence, Mike Bostock), projected equirectangular to 360 x 150 at build time
(data/world-110m.json: {ISO 3166 numeric: {"n": name, "d": SVG path}}).
"""

from __future__ import annotations

import functools
import json
import math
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
        ("US", "U.S.", "USA", "America", "Washington", "White House", "워싱턴", "華府", "華盛頓", "白宮", "백악관"),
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
    ("208", "デンマーク", "Denmark", "덴마크", "丹麥", ()),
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
        (
            *("Gaza", "West Bank", "Hamas", "Palestinian", "가자", "하마스", "加薩", "哈瑪斯"),
            *("요르단강 서안", "約旦河西岸", "ヨルダン川西岸"),
        ),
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
    ("180", "コンゴ民主共和国", "DR Congo", "콩고민주공화국", "剛果民主共和國", ("Congo", "민주콩고", "콩고", "剛果")),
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
    ("410", "韓国", "South Korea", "한국", "南韓", ("Seoul", "South Korean", "Korean", "서울", "韓國", "首爾", "국내")),
    (
        "408",
        "北朝鮮",
        "North Korea",
        "북한",
        "北韓",
        ("North Korean", "Pyongyang", "Kim Jong Un", "평양", "김정은", "平壤", "金正恩"),
    ),
    ("496", "モンゴル", "Mongolia", "몽골", "蒙古", ()),
    ("398", "カザフスタン", "Kazakhstan", "카자흐스탄", "哈薩克", ()),
    ("036", "オーストラリア", "Australia", "호주", "澳洲", ("Australian", "Canberra", "Sydney", "시드니", "雪梨")),
    ("554", "ニュージーランド", "New Zealand", "뉴질랜드", "紐西蘭", ()),
    # Left out: Georgia (also a state of the US), Chad (also a man's name), Guinea and the two Congos' other half.
    ("400", "ヨルダン", "Jordan", "요르단", "約旦", ("Amman", "安曼")),
    ("414", "クウェート", "Kuwait", "쿠웨이트", "科威特", ()),
    ("512", "オマーン", "Oman", "오만", "阿曼", ()),
    ("196", "キプロス", "Cyprus", "키프로스", "賽普勒斯", ()),
    ("504", "モロッコ", "Morocco", "모로코", "摩洛哥", ()),
    ("012", "アルジェリア", "Algeria", "알제리", "阿爾及利亞", ()),
    ("788", "チュニジア", "Tunisia", "튀니지", "突尼西亞", ()),
    ("728", "南スーダン", "South Sudan", "남수단", "南蘇丹", ()),
    ("706", "ソマリア", "Somalia", "소말리아", "索馬利亞", ()),
    ("262", "ジブチ", "Djibouti", "지부티", "吉布地", ()),
    ("800", "ウガンダ", "Uganda", "우간다", "烏干達", ()),
    ("646", "ルワンダ", "Rwanda", "르완다", "盧安達", ()),
    ("834", "タンザニア", "Tanzania", "탄자니아", "坦尚尼亞", ()),
    ("508", "モザンビーク", "Mozambique", "모잠비크", "莫三比克", ()),
    ("894", "ザンビア", "Zambia", "잠비아", "尚比亞", ()),
    ("716", "ジンバブエ", "Zimbabwe", "짐바브웨", "辛巴威", ()),
    ("516", "ナミビア", "Namibia", "나미비아", "納米比亞", ()),
    ("024", "アンゴラ", "Angola", "앙골라", "安哥拉", ()),
    ("748", "エスワティニ", "Eswatini", "에스와티니", "史瓦帝尼", ()),
    ("450", "マダガスカル", "Madagascar", "마다가스카르", "馬達加斯加", ()),
    ("686", "セネガル", "Senegal", "세네갈", "塞內加爾", ()),
    ("288", "ガーナ", "Ghana", "가나", "迦納", ()),
    ("384", "コートジボワール", "Ivory Coast", "코트디부아르", "象牙海岸", ("Côte d'Ivoire",)),
    ("120", "カメルーン", "Cameroon", "카메룬", "喀麥隆", ()),
    ("466", "マリ", "Mali", "말리", "馬利", ()),
    ("562", "ニジェール", "Niger", "니제르", "尼日", ()),
    ("854", "ブルキナファソ", "Burkina Faso", "부르키나파소", "布吉納法索", ()),
    ("332", "ハイチ", "Haiti", "아이티", "海地", ()),
    ("214", "ドミニカ共和国", "Dominican Republic", "도미니카공화국", "多明尼加", ("도미니카 공화국",)),
    ("388", "ジャマイカ", "Jamaica", "자메이카", "牙買加", ()),
    ("591", "パナマ", "Panama", "파나마", "巴拿馬", ()),
    ("188", "コスタリカ", "Costa Rica", "코스타리카", "哥斯大黎加", ()),
    ("558", "ニカラグア", "Nicaragua", "니카라과", "尼加拉瓜", ()),
    ("340", "ホンジュラス", "Honduras", "온두라스", "宏都拉斯", ()),
    ("222", "エルサルバドル", "El Salvador", "엘살바도르", "薩爾瓦多", ()),
    ("320", "グアテマラ", "Guatemala", "과테말라", "瓜地馬拉", ()),
    ("218", "エクアドル", "Ecuador", "에콰도르", "厄瓜多", ()),
    ("068", "ボリビア", "Bolivia", "볼리비아", "玻利維亞", ()),
    ("600", "パラグアイ", "Paraguay", "파라과이", "巴拉圭", ()),
    ("858", "ウルグアイ", "Uruguay", "우루과이", "烏拉圭", ()),
    ("328", "ガイアナ", "Guyana", "가이아나", "蓋亞那", ()),
    ("440", "リトアニア", "Lithuania", "리투아니아", "立陶宛", ("Vilnius", "빌뉴스", "維爾紐斯")),
    ("428", "ラトビア", "Latvia", "라트비아", "拉脫維亞", ()),
    ("233", "エストニア", "Estonia", "에스토니아", "愛沙尼亞", ()),
    ("100", "ブルガリア", "Bulgaria", "불가리아", "保加利亞", ()),
    ("688", "セルビア", "Serbia", "세르비아", "塞爾維亞", ("Belgrade", "베오그라드", "貝爾格勒")),
    ("191", "クロアチア", "Croatia", "크로아티아", "克羅埃西亞", ()),
    ("705", "スロベニア", "Slovenia", "슬로베니아", "斯洛維尼亞", ()),
    ("703", "スロバキア", "Slovakia", "슬로바키아", "斯洛伐克", ()),
    ("070", "ボスニア・ヘルツェゴビナ", "Bosnia", "보스니아", "波士尼亞", ("Sarajevo", "사라예보", "塞拉耶佛")),
    ("807", "北マケドニア", "North Macedonia", "북마케도니아", "北馬其頓", ()),
    ("008", "アルバニア", "Albania", "알바니아", "阿爾巴尼亞", ()),
    ("499", "モンテネグロ", "Montenegro", "몬테네그로", "蒙特內哥羅", ("黑山共和國",)),
    ("498", "モルドバ", "Moldova", "몰도바", "摩爾多瓦", ()),
    ("442", "ルクセンブルク", "Luxembourg", "룩셈부르크", "盧森堡", ()),
    ("352", "アイスランド", "Iceland", "아이슬란드", "冰島", ()),
    ("051", "アルメニア", "Armenia", "아르메니아", "亞美尼亞", ()),
    ("031", "アゼルバイジャン", "Azerbaijan", "아제르바이잔", "亞塞拜然", ()),
    ("860", "ウズベキスタン", "Uzbekistan", "우즈베키스탄", "烏茲別克", ("우즈벡",)),
    ("417", "キルギス", "Kyrgyzstan", "키르기스스탄", "吉爾吉斯", ("키르기스",)),
    ("762", "タジキスタン", "Tajikistan", "타지키스탄", "塔吉克", ()),
    ("795", "トルクメニスタン", "Turkmenistan", "투르크메니스탄", "土庫曼", ()),
    ("418", "ラオス", "Laos", "라오스", "寮國", ()),
    ("064", "ブータン", "Bhutan", "부탄", "不丹", ()),
    ("096", "ブルネイ", "Brunei", "브루나이", "汶萊", ()),
    ("626", "東ティモール", "Timor-Leste", "동티모르", "東帝汶", ("East Timor",)),
    ("598", "パプアニューギニア", "Papua New Guinea", "파푸아뉴기니", "巴布亞紐幾內亞", ()),
    ("090", "ソロモン諸島", "Solomon Islands", "솔로몬제도", "索羅門群島", ("솔로몬 제도",)),
    ("304", "グリーンランド", "Greenland", "그린란드", "格陵蘭", ()),
    ("430", "リベリア", "Liberia", "라이베리아", "賴比瑞亞", ()),
    ("266", "ガボン", "Gabon", "가봉", "加彭", ()),
    ("140", "中央アフリカ", "Central African Republic", "중앙아프리카공화국", "中非共和國", ()),
    ("454", "マラウイ", "Malawi", "말라위", "馬拉威", ()),
    ("108", "ブルンジ", "Burundi", "부룬디", "蒲隆地", ()),
    ("072", "ボツワナ", "Botswana", "보츠와나", "波札那", ()),
    ("426", "レソト", "Lesotho", "레소토", "賴索托", ()),
    ("478", "モーリタニア", "Mauritania", "모리타니", "茅利塔尼亞", ()),
    ("270", "ガンビア", "Gambia", "감비아", "甘比亞", ()),
    ("232", "エリトリア", "Eritrea", "에리트레아", "厄利垂亞", ()),
    ("740", "スリナム", "Suriname", "수리남", "蘇利南", ()),
    ("084", "ベリーズ", "Belize", "벨리즈", "貝里斯", ()),
    ("044", "バハマ", "Bahamas", "바하마", "巴哈馬", ()),
    ("630", "プエルトリコ", "Puerto Rico", "푸에르토리코", "波多黎各", ()),
    ("780", "トリニダード・トバゴ", "Trinidad and Tobago", "트리니다드토바고", "千里達", ()),
    ("540", "ニューカレドニア", "New Caledonia", "누벨칼레도니", "新喀里多尼亞", ()),
    ("548", "バヌアツ", "Vanuatu", "바누아투", "萬那杜", ()),
    ("732", "西サハラ", "Western Sahara", "서사하라", "西撒哈拉", ()),
    ("238", "フォークランド諸島", "Falkland Islands", "포클랜드", "福克蘭", ()),
]
BY_ID = {row[0]: row for row in COUNTRIES}
NAME_COLUMN = {"ja": 1, "en-GB": 2, "ko": 3, "zh-TW": 4}
#: The period the map counts (days back from now) and the choices offered.
MAP_DAYS = (1, 7, 14)


def name(country: str, lang: str) -> str:
    row = BY_ID.get(country)
    return row[NAME_COLUMN.get(lang, 1)] if row else ""


#: Other names a reader types for a country; the first ones are also looked for in translated headlines.
OTHER_NAMES = {
    "840": ("アメリカ", "US", "U.S.", "USA", "America"),
    "826": ("イギリス", "UK", "U.K.", "Britain"),
    "682": ("サウジ", "Saudi", "사우디", "沙烏地"),
    "784": ("UAE",),
    "180": ("コンゴ", "Congo", "콩고", "剛果"),
    "410": ("Korea", "대한민국", "韓國", "大韓民國"),
    "158": ("臺灣",),
    "792": ("Türkiye", "터키"),
    "710": ("남아공",),
}
#: What stands before (or after) a word when it is not the country: "보호주의" (protectionism) has 호주
#: (Australia) in it, "인도적 지원" is humanitarian aid, 中國信託 a bank of Taiwan.
_NOT_AFTER = {
    **{"Korean": ("North ",), "Mexico": ("New ",), "England": ("New ",), "Ireland": ("Northern ",)},
    **{"America": ("Latin ", "South ", "Central ", "North "), "Sudan": ("South ",), "蘇丹": ("南",)},
    **{"Jordan": ("Michael ", "Jim ", "Vernon "), "Niger": ("the ",), "尼日": ("印", "突", "肯")},
    **{"海地": tuple("沿上近黑南東北西渤紅中比濱臨深公外領內"), "加彭": tuple("參增更添外")},
    "멕시코": ("뉴",),
}
_NOT_BEFORE = {
    "인도": "적|주의|양|차이나|로 돌진",
    "수단": "과|을|으로|은|도|화|이|인|의 하나",
    "가자": "[!?.…]|고|며",
    "이란": "성",
    "러시아": "워",
    "그리스": "도",
    "파리": "바게|크라상|채|목숨",
    "로마": "자|네",
    "Indian": " Ocean",
    "印度": "洋|尼西亞",
    # the river (and the bank west of it), a politician, a supermarket; Amanda, the coast, Bloomberg
    "요르단": "강",
    "約旦": "河",
    "Jordan": " [A-Z]",
    "Iceland": " (?:boss|stores?|shops?|supermarket)",
    "阿曼": "[達尼蘇特德多諾森]",
    "尼日": "利亞|河|惹",
    "加彭": "[博帥啟佳于湃]",
    "中國": "信託|時報|醫藥大學|鋼鐵",
    "インド": "洋",
    # a newspaper, an airline, a car: not the place in its name
    "Washington": " Post",
    "ワシントン": "・ポスト",
    "워싱턴": " ?포스트",
    "華盛頓": "郵報",
    "New York": " (?:Times|Post)",
    "ニューヨーク": "・タイムズ",
    "뉴욕": " ?(?:타임스|포스트)",
    "紐約": "時報|郵報",
    "아시아": "나",
    "부산": "물",
    "메타": "버스",
    "카니": "발",
}

#: Words that are a country only before one of these (or alone): "어디로 가나" (where is it going), 부탄 is butane, 오만 arrogance, 아이티
#: an IT company's name, "말리지" (do not stop), 歐巴馬利用.
_ONLY_BEFORE = {
    "가나": " ?(?:정부|대통령|대표팀|축구|에서|의 |공화국|출신|북부|수도)",
    "말리": " ?(?:정부|대통령|군부|군 |에서|의 |북부|남부|수도|반군|공화국|주둔)",
    "오만": " ?(?:외무|외교|정부|만 |만에|만서|국왕|왕실|술탄|에서|인근|앞바다|중재|측|해안|살랄라|무스카트)",
    "부탄": " ?(?:정부|총리|국왕|왕국|에서|출신)",
    "가봉": " ?(?:정부|대통령|군부|에서|의 |공화국|쿠데타)",
    "아이티": " ?(?:갱|대통령|총리|정부|수도|에서|의 |이민|난민|지진|국민|사태|주민|출신|파견|임시|치안|폭력)",
    "海地": "首都|總統|總理|政府|黑幫|幫派|武裝|移民|難民|裔|籍|人|的|、|，|與|和|警|國|過渡|機場|太子港|情勢|局勢|危機|暴力|民眾|境內|遭",
    "馬利": "政府|總統|軍|北部|南部|首都|共和國|與|和|的|叛|境內|聖戰|過渡|外長|局勢",
}

#: Korean words that are often a part of another one (태평양 is the Pacific, 볼리비아 Bolivia, 기대만큼 "as hoped"):
#: only at the start of a word, or after 대 (towards), 친 (pro-), 반 (anti-) and 남 (남북한).
_WHOLE = frozenset(
    "평양 리비아 아일랜드 이란 수단 인도 가자 호주 파리 로마 터키 대만 국내 영국 독일 북한 칠레 페루 태국 말리 아이티 부탄 가나 오만 가봉".split()
)


def pattern(word: str) -> str:
    """The word where it is the country's: a whole word in English and in katakana.
    It starts with the word itself (what may not stand before it is looked at afterwards), which lets ``re``
    skip most places at once."""
    text = re.escape(word)
    if re.match(r"[A-Za-z]", word):
        out = rf"{text}(?<![A-Za-z]{text}){'s?' if len(word) > 4 else ''}(?![A-Za-z])"  # Houthis, Iranians
    elif word in _WHOLE:
        out = rf"{text}(?:(?<![가-힣]{text})|(?<=(?<![가-힣])[대친반남]{text}))"
    elif re.match("[ァ-ヴ]", word):
        out = rf"{text}(?<![ァ-ヴー]{text})(?![ァ-ヴー])"
    else:
        out = text
    out += "".join(f"(?<!{before}{text})" for before in _NOT_AFTER.get(word, ()))
    out += f"(?!{_NOT_BEFORE[word]})" if word in _NOT_BEFORE else ""
    return out + (f"(?:(?={_ONLY_BEFORE[word]})|(?<=^{text})$)" if word in _ONLY_BEFORE else "")


def _any_of(words) -> str:
    """One pattern for all of ``words``, a longer one before a shorter one it starts with."""
    words = sorted(set(words), key=lambda word: (-len(word), word))
    first = "".join(sorted({re.escape(word[0]) for word in words}))
    return f"(?=[{first}])(?:{'|'.join(map(pattern, words))})"


@functools.cache
def _finder() -> tuple[re.Pattern, dict[str, str]]:
    owner = {word: row[0] for row in COUNTRIES for word in (row[2], row[3], row[4], *row[5])}
    return re.compile(_any_of(owner)), owner


def countries_in(text: str) -> set[str]:
    pattern, owner = _finder()
    return {owner.get(word) or owner[word.removesuffix("s")] for word in pattern.findall(text)}  # Houthis: Houthi


@functools.cache
def _named() -> dict[str, str]:
    return {name.casefold(): row[0] for row in COUNTRIES for name in names_of(row[0])}


def names_of(country: str) -> tuple[str, ...]:
    """What a country is called in the four languages, its short names included."""
    return (*BY_ID[country][1:5], *OTHER_NAMES.get(country, ()))


def words_of(name: str) -> tuple[str, ...]:
    """Every word for a country in any language (its names, its capital, …) when ``name`` is one of its names;
    () for anything else."""
    row = BY_ID.get(_named().get(name.casefold(), ""))
    return tuple(dict.fromkeys((*row[1:5], *row[5], *OTHER_NAMES.get(row[0], ())))) if row else ()


@functools.cache
def pattern_of(words: tuple[str, ...]) -> str:
    return _any_of(words)


@functools.cache
def outlines() -> dict[str, dict]:
    return json.loads((Path(__file__).parent / "data" / "world-110m.json").read_text(encoding="utf-8"))


_COUNTS: dict[tuple, tuple] = {}


def level(count: int, most: int) -> int:
    """How dark a country is, 1 to 4: each step is a multiple of the one before. In equal steps 67 of 71 countries
    shared the palest colour, with 1 article or with 122 (two of the outlets are Korean: 685 for Korea)."""
    return min(4, 1 + int(4 * math.log(count) / math.log(most + 1)))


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
        entry["level"] = level(entry["count"], most)
    value = {"countries": found, "total": len(rows)}
    if len(_COUNTS) > 12:
        _COUNTS.clear()
    _COUNTS[key] = (stamp, value)
    return value
