"""A made-up day of news for tests/ui/serve.py: every event, person and figure here is invented.

``STORIES``: what several outlets report, each in its own language, so that the pages have groups to compare (the
numbers of two outlets differ on purpose). ``SINGLES``: what one outlet has, among them a headline as long as they get
and one without a photo. ``PLAIN``: older English headlines nobody has translated yet, enough for a second page.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from html import escape

#: Titles and openings in the readers' four languages (ja only as a translation), what follows in the outlets' three.
#: ``by``: the outlet and how many hours ago it reported.
STORIES: list[dict] = [
    {
        "by": [("BBC", 3.0), ("CNA", 2.5), ("Yonhap", 2.1), ("iThome", 1.6), ("BBC", 0.7)],
        "section": "tech",
        "title": {
            "en": "Undersea cable between Japan, Taiwan and South Korea doubles its capacity",
            "ja": "日本・台湾・韓国を結ぶ海底ケーブル、容量を2倍に",
            "ko": "일본·대만·한국 잇는 해저케이블, 용량 두 배로",
            "zh": "連接日本、台灣與韓國的海底電纜　容量提高一倍",
        },
        "lead": {
            "en": "Engineers have finished work on a 2,700 km undersea cable between Japan, Taiwan and South Korea. It "
            "now carries twice as much data, without a new line on the sea floor.",
            "ja": "日本・台湾・韓国を結ぶ全長2,700キロの海底ケーブルの改良工事が終わった。新しい線を敷かずに、"
            "運べるデータの量が2倍になった。",
            "ko": "일본과 대만, 한국을 잇는 길이 2천700㎞ 해저케이블의 개량 공사가 끝났다. 새 케이블을 깔지 않고도 "
            "보낼 수 있는 데이터양이 두 배로 늘었다.",
            "zh": "連接日本、台灣與韓國、全長2700公里的海底電纜完成升級，不必另鋪新線，傳輸量就提高一倍。",
        },
        "more": {
            "en": [
                "The work took 11 weeks. Ships lifted the cable at 14 places and replaced the amplifiers that keep the "
                "light strong on its way.",
                '"It is the same cable on the same sea floor, but it now carries twice as much," said Mina Aldous, the '
                "chief engineer.",
                "Operators expect shorter waits for video calls at busy hours. The next upgrade is planned for 2031.",
            ],
            "zh": [
                "工程歷時12週，作業船在14處將電纜吊上海面，更換讓光訊號維持強度的放大器。",
                "總工程師艾爾德絲說：「同一條電纜、同一片海床，現在能載送兩倍的資料。」",
                "業者預期尖峰時段的視訊通話會更順暢，下一次升級預定在2031年。",
            ],
            "ko": [
                "공사는 11주가 걸렸다. 작업선이 14곳에서 케이블을 끌어 올려 빛 신호를 키워 주는 증폭기를 교체했다.",
                '미나 올더스 수석 엔지니어는 "같은 바다 밑의 같은 케이블이지만 이제 두 배를 실어 나른다"고 말했다.',
                "통신사들은 붐비는 시간대의 영상통화가 한결 매끄러워질 것으로 보고 있다. 다음 개량은 2031년이다.",
            ],
        },
        "update": "Ships will return in March to look at two places where the sea floor has moved.",
    },
    {
        "by": [("BBC", 5.2), ("Yonhap", 4.4)],
        "section": "science",
        "title": {
            "en": "Iceland opens a greenhouse warmed by a volcano to visitors",
            "ja": "アイスランド、火山の熱で暖める温室を一般公開",
            "ko": "아이슬란드, 화산 열로 데우는 온실 일반에 공개",
            "zh": "冰島開放火山地熱溫室供民眾參觀",
        },
        "lead": {
            "en": "A greenhouse that grows tomatoes with the heat of a volcano in southern Iceland now lets in 60 "
            "visitors a day.",
            "ja": "アイスランド南部で火山の熱を使ってトマトを育てる温室が、1日60人の見学者を受け入れ始めた。",
            "ko": "아이슬란드 남부에서 화산의 열로 토마토를 키우는 온실이 하루 60명의 관람객을 받기 시작했다.",
            "zh": "冰島南部一座以火山地熱栽種番茄的溫室開放參觀，每天可接待60人。",
        },
        "more": {
            "en": [
                "Hot water from 900 metres below keeps the glass houses at 22C while it snows outside.",
                '"People come for the volcano and leave with a tomato," said the grower, Einar Solberg.',
            ],
            "ko": [
                "지하 900ｍ에서 끌어 올린 뜨거운 물 덕분에 바깥에 눈이 내려도 온실 안은 22도를 유지한다.",
                '재배자 에이나르 솔베르그는 "화산을 보러 왔다가 토마토를 들고 간다"고 말했다.',
            ],
        },
    },
    {
        "by": [("CNA", 7.5), ("BBC", 6.3)],
        "section": "society",
        "title": {
            "en": "Mountain roads in central Taiwan closed after first heavy snow in nine years",
            "ja": "台湾中部の山道が通行止め、9年ぶりの大雪",
            "ko": "대만 중부 산간도로 통제…9년 만의 폭설",
            "zh": "9年來首場大雪　台灣中部山區道路封閉",
        },
        "lead": {
            "en": "Police closed two mountain roads in central Taiwan on Thursday after 31 cm of snow fell overnight, "
            "the most in nine years.",
            "ja": "台湾中部で一晩に31センチの雪が積もり、警察は木曜日、山を越える2本の道路を通行止めにした。"
            "この9年でいちばん多い。",
            "ko": "대만 중부에 밤사이 9년 만에 가장 많은 31㎝의 눈이 내려 경찰이 목요일 산간도로 두 곳을 통제했다.",
            "zh": "台灣中部山區一夜積雪31公分，創9年來新高，警方週四封閉2條山區道路。",
        },
        "more": {
            "en": [
                "About 140 people were evacuated to a school at the foot of the pass. Nobody was hurt.",
                "The roads are to open again on Saturday, for cars with snow chains.",
            ],
            "zh": [
                "約160人撤離，在山腳下的學校過夜，無人受傷。",
                "道路預計週六重新開放，車輛須加掛雪鏈。",
            ],
        },
    },
    {
        "by": [("Yonhap", 9.6), ("CNA", 9.0), ("BBC", 8.2)],
        "section": "culture",
        "title": {
            "en": "Seoul film festival opens with a silent film and a live orchestra",
            "ja": "ソウルの映画祭、無声映画とオーケストラの生演奏で開幕",
            "ko": "서울 영화제, 무성영화와 오케스트라 연주로 개막",
            "zh": "首爾影展開幕　默片搭配管弦樂團現場演奏",
        },
        "lead": {
            "en": "A film festival in Seoul opened on Wednesday with a silent film from 1927, played by an orchestra of "
            "48 musicians.",
            "ja": "ソウルで水曜日に映画祭が始まり、48人のオーケストラの演奏とともに1927年の無声映画が上映された。",
            "ko": "서울에서 수요일 영화제가 개막해 48인조 오케스트라의 연주와 함께 1927년 무성영화가 상영됐다.",
            "zh": "首爾影展週三登場，以1927年的默片揭幕，由48人管弦樂團現場配樂。",
        },
        "more": {
            "en": [
                "The festival shows 118 films from 37 countries over nine days. Every seat for the first night was "
                "taken within four minutes.",
                '"You could hear people breathe between the notes," said one of the musicians.',
            ],
            "zh": [
                "影展為期9天，放映37國118部影片，開幕場門票4分鐘內售罄。",
                "一名樂手說：「音符之間，連觀眾的呼吸聲都聽得見。」",
            ],
            "ko": [
                "영화제는 9일 동안 37개국 118편을 상영한다. 개막일 좌석은 4분 만에 매진됐다.",
                '한 연주자는 "음과 음 사이로 관객의 숨소리가 들렸다"고 말했다.',
            ],
        },
    },
    {
        "by": [("BBC", 11.8), ("CNA", 11.1)],
        "section": "economy",
        "title": {
            "en": "Norwegian ferry company switches to batteries and cuts its fares by 15%",
            "ja": "ノルウェーのフェリー会社、電池船に切り替えて運賃を15%値下げ",
            "ko": "노르웨이 페리 회사, 배터리 선박으로 바꾸고 요금 15% 인하",
            "zh": "挪威渡輪公司改用電池船　票價調降15%",
        },
        "lead": {
            "en": "A ferry company in western Norway has replaced its last diesel ship and lowered its fares by 15%, "
            "because electricity costs it less than oil.",
            "ja": "ノルウェー西部のフェリー会社が最後のディーゼル船を入れ替え、運賃を15%下げた。電気代が石油より"
            "安く済むためだという。",
            "ko": "노르웨이 서부의 페리 회사가 마지막 디젤선을 교체하고 요금을 15% 내렸다. 전기료가 석유보다 싸기 "
            "때문이다.",
            "zh": "挪威西部一家渡輪公司汰換最後一艘柴油船，由於電費低於油價，票價調降15%。",
        },
        "more": {
            "en": [
                "The five ships charge for nine minutes at each quay while cars drive on and off.",
                "The company spent 84 million dollars on the ships and expects to earn it back in 11 years.",
            ],
            "zh": [
                "5艘船每次靠岸時，利用車輛上下船的9分鐘充電。",
                "公司投入8400萬美元購船，預計11年回本。",
            ],
        },
    },
    {
        "by": [("Yonhap", 13.9), ("BBC", 13.2)],
        "section": "health",
        "title": {
            "en": "Hospitals in Denmark and South Korea prescribe walks with a doctor",
            "ja": "デンマークと韓国の病院、医師と歩く「散歩の処方」を開始",
            "ko": "덴마크·한국 병원, 의사와 함께 걷는 '산책 처방' 시작",
            "zh": "丹麥與韓國醫院開出「散步處方」　醫師陪病患走路",
        },
        "lead": {
            "en": "Patients at six hospitals in Denmark and South Korea can now be sent for a walk: 40 minutes a week, "
            "with a doctor beside them.",
            "ja": "デンマークと韓国の6つの病院で、患者に「散歩」が処方されるようになった。週に40分、医師と並んで歩く。",
            "ko": "덴마크와 한국의 병원 6곳에서 환자에게 '산책'을 처방한다. 일주일에 40분, 의사와 나란히 걷는다.",
            "zh": "丹麥與韓國6家醫院開始為病患開立「散步」處方，每週40分鐘，由醫師陪同步行。",
        },
        "more": {
            "en": [
                "In a trial with 420 patients, one in three slept better after eight weeks.",
                '"They ask questions on a path that they never ask in my room," said one doctor.',
            ],
            "ko": [
                "환자 420명이 참여한 시험에서 8주 뒤 세 명 중 한 명이 잠을 더 잘 잤다.",
                '한 의사는 "진료실에서는 하지 않던 질문을 길 위에서는 한다"고 말했다.',
            ],
        },
    },
    {
        "by": [("InfoQ", 16.4), ("The New Stack", 15.8), ("iThome", 15.1), ("ZDNet Korea", 14.6)],
        "section": "dev",
        "title": {
            "en": "Open source database Lanternfish 4.0 adds built-in replication",
            "ja": "オープンソースのデータベースLanternfish 4.0、レプリケーションを標準で搭載",
            "ko": "오픈소스 데이터베이스 Lanternfish 4.0, 복제 기능 기본 탑재",
            "zh": "開源資料庫Lanternfish 4.0發布　內建資料複寫",
        },
        "lead": {
            "en": "Version 4.0 of the open source database Lanternfish copies its data to other servers by itself. "
            "Until now this took a separate tool.",
            "ja": "オープンソースのデータベースLanternfishのバージョン4.0は、データをほかのサーバーへ自分で複製する。"
            "これまでは別のツールが必要だった。",
            "ko": "오픈소스 데이터베이스 Lanternfish 4.0은 데이터를 다른 서버로 스스로 복제한다. 지금까지는 별도의 "
            "도구가 필요했다.",
            "zh": "開源資料庫Lanternfish 4.0版可自行將資料複寫到其他伺服器，以往需要另外安裝工具。",
        },
        "more": {
            "en": [
                "A cluster of three servers survives the loss of one without a restart. Upgrading from 3.x needs no "
                "export and import.",
                "The project counts 312 developers in 41 countries. Reads are up to 40% faster than in version 3.9.",
            ],
            "zh": [
                "由3台伺服器組成的叢集，即使一台故障也不必重新啟動；從3.x升級不需匯出再匯入。",
                "該專案有來自41國的312名開發者參與，讀取速度比3.9版最多快40%。",
            ],
            "ko": [
                "서버 3대로 구성한 클러스터는 한 대가 멈춰도 재시작이 필요 없다. 3.x에서 올릴 때 내보내기와 "
                "가져오기도 필요 없다.",
                "이 프로젝트에는 41개국 개발자 312명이 참여한다. 읽기는 3.9 버전보다 최대 40% 빠르다.",
            ],
        },
    },
    {
        "by": [("BBC", 19.0), ("Yonhap", 18.4), ("CNA", 17.7)],
        "section": "politics",
        "title": {
            "en": "Ministers from 12 countries sign treaty to share Antarctic research stations",
            "ja": "12か国の閣僚、南極の観測基地を共同で使う条約に署名",
            "ko": "12개국 장관, 남극 연구기지 공동 사용 조약에 서명",
            "zh": "12國部長簽署條約　共用南極研究站",
        },
        "lead": {
            "en": 'Ministers from 12 countries have agreed to share their stations in Antarctica. "A storm does not ask '
            'for a passport," one of them said.',
            "ja": "12か国の閣僚が、南極の観測基地を共同で使うことに合意した。「嵐はパスポートを見せろとは言わない」と"
            "閣僚の一人は話した。",
            "ko": '12개국 장관이 남극 기지를 함께 쓰기로 합의했다. 한 장관은 "폭풍은 여권을 묻지 않는다"고 말했다.',
            "zh": "12國部長同意共用南極的研究站。其中一位部長說：「暴風雪不會查護照。」",
        },
        "more": {
            "en": [
                "The treaty covers 29 stations and takes effect in October. Flights and fuel are to be shared as well.",
                "It was signed in New Zealand, where most of the flights to the south begin.",
            ],
            "zh": [
                "條約涵蓋29座研究站，將於10月生效，班機與燃料也將共用。",
                "簽署儀式在紐西蘭舉行，前往南極的班機多半從當地起飛。",
            ],
            "ko": [
                "조약은 기지 29곳을 대상으로 하며 10월에 발효된다. 항공편과 연료도 함께 쓴다.",
                "서명식은 남극행 항공편이 많이 출발하는 뉴질랜드에서 열렸다.",
            ],
        },
    },
    {  # the count goes up from report to report (数字が増えている)
        "by": [("BBC", 23.0), ("CNA", 19.5), ("Yonhap", 14.2)],
        "section": "weather",
        "title": {
            "en": "Hundreds of people evacuated as rain fills the Arven valley",
            "ja": "アルベン谷で大雨、住民が避難",
            "ko": "아르벤 계곡 폭우…주민 3천400명 대피",
            "zh": "亞爾文谷豪雨　2500人撤離",
        },
        "told": [  # these headlines translated each by itself, as they are in the round on GitHub (言葉の違い)
            {
                "en": "Hundreds of people evacuated as rain fills the Arven valley",
                "ja": "アルベン谷に雨水があふれ、数百人が避難",
                "ko": "아르벤 계곡에 빗물 넘쳐 수백 명 대피",
                "zh": "雨水灌滿亞爾文谷　數百人撤離",
            },
            {
                "en": "Downpour in the Arven valley, 2,500 people leave their homes",
                "ja": "アルベン谷で豪雨、2500人が自宅を離れる",
                "ko": "아르벤 계곡 호우…2천500명 집 떠나",
                "zh": "亞爾文谷豪雨　2500人撤離",
            },
            {
                "en": "Heavy rain in the Arven valley: 3,400 residents evacuated",
                "ja": "アルベン谷で大雨、住民3400人が避難",
                "ko": "아르벤 계곡 폭우…주민 3천400명 대피",
                "zh": "亞爾文谷暴雨　居民3400人避難",
            },
        ],
        "lead": {
            "en": "About 1,200 people were evacuated overnight after two days of rain filled the Arven valley.",
            "ja": "2日続いた雨でアルベン谷に水があふれ、住民が夜のうちに避難した。",
            "ko": "이틀째 이어진 비로 아르벤 계곡에 물이 차오르면서 주민 3천400명이 대피했다.",
            "zh": "連下兩天的雨使亞爾文谷積水，已有2500人撤離。",
        },
        "more": {
            "en": [
                "School gyms in 9 villages were opened for the night. No one was injured.",
                "The river is expected to fall by the weekend.",
            ],
            "zh": ["9個村莊的學校體育館整夜開放，沒有人受傷。", "河水預計週末前消退。"],
            "ko": ["마을 9곳의 학교 체육관이 밤새 문을 열었다. 다친 사람은 없다.", "강물은 주말까지 줄어들 전망이다."],
        },
    },
    {  # two outlets do not agree at about the same time (数字が違う)
        "by": [("BBC", 21.0), ("Yonhap", 20.6), ("CNA", 20.1)],
        "section": "society",
        "title": {
            "en": "Two trams touch at a crossing in Eastmere, 17 people injured",
            "ja": "イーストミアの交差点で路面電車どうしが接触、けが人",
            "ko": "이스트미어 교차로서 노면전차 접촉…21명 다쳐",
            "zh": "伊斯特米爾路口兩電車擦撞　21人輕傷",
        },
        "lead": {
            "en": "Seventeen people were injured, none of them badly, when two trams touched at a crossing in Eastmere.",
            "ja": "イーストミアの交差点で路面電車2両が接触し、乗客が軽いけがをした。",
            "ko": "이스트미어의 한 교차로에서 노면전차 두 대가 접촉해 승객 21명이 가벼운 상처를 입고 다쳤다.",
            "zh": "伊斯特米爾一處路口有兩輛電車擦撞，21人受傷，傷勢都不重。",
        },
        "more": {
            "en": [
                "The line was running again after 3 hours.",
                "Both drivers had seen a green light, the operator said.",
            ],
            "zh": ["路線3小時後恢復行駛。", "營運公司表示，兩名司機看到的都是綠燈。"],
            "ko": ["노선은 3시간 만에 운행을 재개했다.", "운영사는 두 기관사 모두 초록 신호를 봤다고 밝혔다."],
        },
    },
]

#: (outlet, hours ago, section, photo, its headline and opening, the same in ja, ko, zh, en: the outlet's own left out)
SINGLES: list[tuple] = [
    (
        "BBC",
        10.3,
        "society",
        True,
        {
            "en": (
                "A 340-page report by teachers, bus drivers, nurses and engineers in 27 towns finds that the cheapest "
                "way to make a street safer is to plant trees, paint the kerbs and let children choose the crossings",
                "The authors counted 1.2 million cars, bicycles and walkers over two years.",
            ),
            "ja": (
                "27の町の教師・バス運転手・看護師・技術者がまとめた340ページの報告書「道を安全にするいちばん安い"
                "方法は、木を植え、縁石を塗り、横断歩道の場所を子どもに選ばせること」",
                "執筆者たちは2年間で、のべ120万の車と自転車と歩行者を数えた。",
            ),
            "ko": (
                '27개 도시의 교사·버스 기사·간호사·엔지니어가 쓴 340쪽 보고서 "길을 안전하게 만드는 가장 싼 방법은 '
                '나무를 심고 연석을 칠하고 횡단보도 자리를 아이들이 고르게 하는 것"',
                "저자들은 2년 동안 자동차와 자전거, 보행자 120만을 셌다.",
            ),
            "zh": (
                "27個城鎮的教師、公車司機、護理師與工程師合寫340頁報告：讓街道更安全最省錢的辦法，是種樹、漆好路緣石，"
                "並讓孩子決定斑馬線的位置",
                "作者群在2年間統計了120萬輛次的汽車、自行車與行人。",
            ),
        },
    ),
    (
        "CNA",
        4.0,
        "culture",
        True,
        {
            "zh": ("水族館小企鵝滿月　第一次下水", "屏東一家水族館的小企鵝滿月，週四第一次下水游了6分鐘。"),
            "ja": (
                "水族館のペンギンのひな、生後1か月で初めて水に入る",
                "台湾南部の水族館で生まれたペンギンのひなが木曜日、初めて6分間泳いだ。",
            ),
            "ko": (
                "수족관 아기 펭귄, 한 달 만에 첫 수영",
                "대만 남부 수족관의 아기 펭귄이 목요일 처음으로 6분간 헤엄쳤다.",
            ),
            "en": (
                "Aquarium's penguin chick takes its first swim at one month old",
                "A penguin chick at an aquarium in southern Taiwan swam for six minutes on Thursday.",
            ),
        },
    ),
    (
        "Yonhap",
        6.9,
        "culture",
        True,
        {
            "ko": (
                "제주 감귤 축제 개막…귤 5천 상자 나눔",
                "제주에서 감귤 축제가 열려 방문객에게 귤 5천 상자를 나눠 준다.",
            ),
            "ja": ("済州でミカン祭り開幕、5,000箱を配布", "済州島でミカン祭りが始まり、来場者に5,000箱が配られる。"),
            "zh": ("濟州柑橘節登場　發送5000箱橘子", "濟州柑橘節開幕，將發送5000箱橘子給遊客。"),
            "en": (
                "Jeju's tangerine festival opens with 5,000 boxes to give away",
                "Visitors to the festival on the island of Jeju are given tangerines, 5,000 boxes in all.",
            ),
        },
    ),
    (
        "BBC",
        12.4,
        "culture",
        False,
        {
            "en": (
                "Chess club with an average age of 91 wins its league",
                "The youngest member of the team is 86. The final game lasted five hours.",
            ),
            "ja": (
                "平均年齢91歳のチェスクラブ、リーグ優勝",
                "チームでいちばん若い選手は86歳。最後の対局は5時間かかった。",
            ),
            "ko": ("평균 91세 체스 클럽, 리그 우승", "팀의 막내는 86세다. 마지막 대국은 다섯 시간 걸렸다."),
            "zh": ("平均91歲的西洋棋社　奪下聯賽冠軍", "隊上最年輕的成員86歲，最後一局下了5小時。"),
        },
    ),
    (
        "ZDNet Korea",
        8.8,
        "tech",
        False,
        {
            "ko": ("재난문자에 지도 넣는다…내년 3월부터", "내년 3월부터 재난문자에 대피소까지 가는 지도가 함께 온다."),
            "ja": ("災害メールに地図、来年3月から", "来年3月から、韓国の災害メールに避難所までの地図が付く。"),
            "zh": ("災防簡訊將附地圖　明年3月上路", "韓國明年3月起，災防簡訊將附上前往避難所的地圖。"),
            "en": (
                "Disaster alerts to come with a map from March",
                "From March, disaster alerts in South Korea show the way to the nearest shelter.",
            ),
        },
    ),
    (
        "InfoQ",
        20.6,
        "dev",
        False,
        {
            "en": (
                "How a team of five moved 2,000 scripts to typed Python",
                "They began with the scripts that had woken somebody at night.",
            ),
            "ja": (
                "5人のチームが2,000本のスクリプトを型つきのPythonに移した方法",
                "最初に手を付けたのは、夜中にだれかを起こしたことのあるスクリプトだった。",
            ),
            "ko": (
                "다섯 명이 스크립트 2천 개를 타입 있는 Python으로 옮긴 방법",
                "밤중에 누군가를 깨운 적이 있는 스크립트부터 손댔다.",
            ),
            "zh": ("5人團隊如何將2000支腳本改寫為具型別的Python", "他們從曾在半夜把人吵醒的腳本著手。"),
        },
    ),
    (
        "CNA",
        21.5,
        "economy",
        True,
        {
            "zh": ("茶葉出口創新高　日本訂單增三成", "台灣今年茶葉出口創下10年新高，日本訂單增加三成。"),
            "ja": ("台湾茶の輸出が過去最高、日本からの注文3割増", "今年の台湾茶の輸出はこの10年で最も多かった。"),
            "ko": ("대만 차 수출 역대 최고…일본 주문 30% 늘어", "올해 대만의 차 수출이 10년 만에 가장 많았다."),
            "en": (
                "Taiwan's tea exports reach a ten-year high",
                "Orders from Japan grew by nearly a third this year.",
            ),
        },
    ),
    (
        "Yonhap",
        22.7,
        "society",
        True,
        {
            "ko": ("부산 도서관, 24시간 문 연다", "부산의 한 도서관이 밤에 일하는 사람들을 위해 24시간 문을 연다."),
            "ja": ("釜山の図書館、24時間開館に", "釜山のある図書館が、夜に働く人のために24時間開くことになった。"),
            "zh": ("釜山圖書館將24小時開放", "釜山一座圖書館為夜間工作者改為24小時開放。"),
            "en": (
                "Library in Busan to stay open all night",
                "A library in Busan will open 24 hours a day for people who work at night.",
            ),
        },
    ),
]

#: Nobody has translated these yet: what a reader of another language sees in the hours before the next round.
PLAIN = (
    "Village bakery reopens after a repair its customers paid for",
    "Night train returns to the coast",
    "School swaps homework for a shared garden",
    "Old tram becomes a repair shop for radios",
    "Library lends out telescopes",
    "Town clock stops, and nobody is late",
    "Bridge repainted in the colour children chose",
    "Beekeepers draw a map of the city's flowers",
    "Island post office turns 100",
    "River swimmers get a lifeguard at last",
    "Museum asks its visitors to finish a painting",
    "Bus stop gets a bookshelf",
    "Lighthouse keeper's diary found behind a wall",
    "Under-12s football final decided by the 38th penalty",
)

#: How each outlet names its sections (newsreader/library/genres.py reads them back).
_BBC = {
    "tech": "Technology",
    "science": "Science & Environment",
    "society": "Education & Family",
    "culture": "Culture",
    "economy": "Business",
    "health": "Health",
    "politics": "Politics",
}
_YONHAP = {
    "tech": "IT/과학",
    "science": "과학",
    "society": "사회",
    "culture": "문화",
    "economy": "경제",
    "health": "건강",
    "politics": "정치",
}
_CNA = {"tech": "ait", "society": "asoc", "culture": "acul", "economy": "afe", "health": "ahel", "politics": "aipl"}
LANGUAGE = {"BBC": "en", "InfoQ": "en", "The New Stack": "en", "CNA": "zh", "iThome": "zh"}  # the rest: ko


def language(outlet: str) -> str:
    return LANGUAGE.get(outlet, "ko")


def page(outlet: str, number: int, when: datetime, section: str, title: str, body: list[str], photo: bool) -> str:
    """The saved page of an article, in the shape of the outlet's own pages (newsreader/sources)."""
    at = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    head, title = f'<meta property="article:published_time" content="{at}">', escape(title)
    if outlet == "BBC":
        picture = f'<figure><img src="https://ichef.bbci.co.uk/sample/{number}.jpg" alt="A drawing"></figure>'
        text = "".join(f'<p class="Paragraph-styles__ParagraphStyled-x">{escape(p)}</p>' for p in body)
        return (
            f'<html><head><meta name="pagetype" content="News Article">{head}'
            f'<link rel="canonical" href="https://www.bbc.com/news/articles/sample{number}">'
            f'<meta property="article:section" content="{escape(_BBC.get(section, "World"))}"></head><body>'
            f'<main id="bbc-main"><h1>{title}</h1>{picture if photo else ""}'
            f'<article><div data-component="layout-block">{text}</div></article></main></body></html>'
        )
    if outlet == "CNA":
        picture = f'<img src="https://imgcdn.cna.com.tw/sample/{number}.jpg" alt="示意圖">'
        text = "".join(f"<p>{escape(p)}</p>" for p in [f"（中央社記者王小明台北電）{body[0]}", *body[1:]])
        return (
            f'<html><head>{head}<link rel="canonical" href="https://www.cna.com.tw/news/{_CNA.get(section, "aopl")}/'
            f'{number:012d}.aspx"></head><body><article class="article"><h1>{title}</h1><div class="centralContent">'
            f'{picture if photo else ""}<div class="paragraph">{text}</div></div></article></body></html>'
        )
    if outlet == "Yonhap":
        picture = (
            f'<figure class="image-zone01"><img src="https://img1.yna.co.kr/sample/{number}.jpg" alt="그림"></figure>'
        )
        text = "".join(f"<p>{escape(p)}</p>" for p in [f"(서울=연합뉴스) 홍길동 기자 = {body[0]}", *body[1:]])
        return (
            f'<html><head>{head}<link rel="canonical" href="https://www.yna.co.kr/view/AKR{number:014d}">'
            f'<meta property="article:section" content="{escape(_YONHAP.get(section, "국제"))}"></head><body>'
            f'<article id="articleWrap"><h1 class="tit01">{title}</h1><div class="story-news article">'
            f"{picture if photo else ''}{text}</div></article></body></html>"
        )
    host = {
        "InfoQ": "www.infoq.com/news",
        "The New Stack": "thenewstack.io",
        "iThome": "www.ithome.com.tw/news",
        "ZDNet Korea": "zdnet.co.kr/view",
    }[outlet]
    text = "".join(f"<p>{escape(p)}</p>" for p in body)
    return (
        f'<html><head>{head}<link rel="canonical" href="https://{host}/sample-{number}"></head>'
        f"<body><h1>{title}</h1><div>{text}</div></body></html>"
    )


def articles(now: datetime | None = None) -> list[tuple[str, str, float, str]]:
    """Every article: the outlet's folder, the file's name, when it was published (seconds) and the page."""
    now = now or datetime.now(UTC)
    made: list[tuple[str, str, float, str]] = []

    def add(outlet: str, hours: float, section: str, title: str, body: list[str], photo: bool) -> None:
        when, number = now - timedelta(hours=hours), len(made) + 1
        made.append(
            (outlet, f"{number:03d}.html", when.timestamp(), page(outlet, number, when, section, title, body, photo))
        )

    for story in STORIES:
        seen: set[str] = set()
        for outlet, hours in story["by"]:
            lang = language(outlet)
            title, body = story["title"][lang], [story["lead"][lang], *story["more"][lang]]
            if outlet in seen:  # the outlet's later report on the same event
                title, body = f"{title}, with two repairs to come", [*body, story["update"]]
            seen.add(outlet)
            add(outlet, hours, story["section"], title, body, photo=outlet in ("BBC", "CNA", "Yonhap"))
    for outlet, hours, section, photo, texts in SINGLES:
        title, lead = texts[language(outlet)]
        add(outlet, hours, section, title, [lead], photo)
    for place, title in enumerate(PLAIN):
        add(
            "BBC", 24 + 5 * place, "", title, [f"{title}. The people who live there told us how it came to that."], True
        )
    return made


def translations() -> list[tuple[str, dict[str, str]]]:
    """Every translated text: (``title`` or ``lead``, {language: text})."""
    texts = [(kind, story[kind]) for story in STORIES for kind in ("title", "lead")]
    texts += [("title", said) for story in STORIES for said in story.get("told", [])]
    for *_, said in SINGLES:
        texts += [
            (kind, {lang: both[place] for lang, both in said.items()}) for place, kind in enumerate(("title", "lead"))
        ]
    return texts
