"""기본 템플릿 목록: 원본 litpage-ref/apps/server/src/content/catalog.ts를 한국어로 옮긴 것.

원본과 다른 점: 내용·이름·태그가 한국어이고 만든 이 이름이 "Sentinel Workspace"이다. 저장소에 없는 표지
(gradient-1, gradient-6)는 있는 표지로 바꿨다. ID·분류·구성(블록 종류, 데이터베이스 속성·보기·행 수)은 원본과 같다.
`build()`는 부를 때마다 오늘 날짜를 기준으로 명세를 만든다(원본 dayOffset).
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

CREATOR = "Sentinel Workspace"
_WEEKDAYS = ("월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일")


def day_offset(n: int, base: date | None = None) -> str:
    """원본 dayOffset: 오늘(서버 시각)에서 n일 뒤의 YYYY-MM-DD."""
    return ((base or date.today()) + timedelta(days=n)).isoformat()


def T(s: str) -> dict:
    return {"type": "text", "text": s}


def H2(s: str) -> dict:
    return {"type": "sub_header", "text": s}


def H3(s: str) -> dict:
    return {"type": "sub_sub_header", "text": s}


def B(s: str, children: list[dict] | None = None) -> dict:
    return {"type": "bulleted_list", "text": s, **({"children": children} if children else {})}


def N(s: str) -> dict:
    return {"type": "numbered_list", "text": s}


def TODO(s: str, checked: bool = False) -> dict:
    return {"type": "to_do", "text": s, "checked": checked}


def CALLOUT(icon: str, s: Any, color: str = "gray_background") -> dict:
    return {"type": "callout", "icon": icon, "text": s, "format": {"block_color": color}}


DIV = {"type": "divider"}


def TOGGLE(s: str, children: list[dict]) -> dict:
    return {"type": "toggle", "text": s, "children": children}


def QUOTE(s: str) -> dict:
    return {"type": "quote", "text": s}


def _meeting_body(agenda: list[str], notes: list[str], actions: list[tuple[str, bool]]) -> list[dict]:
    return [H3("안건"), *(B(s) for s in agenda), H3("메모"), *(B(s) for s in notes), H3("할 일"), *(TODO(s, c) for s, c in actions)]


@dataclass(frozen=True)
class TemplateDef:
    id: str
    name: str
    description: str
    icon: str
    cover: str
    category: str  # 'work' | 'life' | 'school'
    tags: list[str]
    build: Callable[[], dict]
    featured: bool = False
    creator: str = CREATOR

    def meta(self) -> dict:
        out = {"id": self.id, "name": self.name, "description": self.description, "icon": self.icon, "cover": self.cover,
               "category": self.category, "tags": list(self.tags), "creator": self.creator}
        if self.featured:
            out["featured"] = True
        return out


def _meeting_notes() -> dict:
    return {
        "type": "collection_view_page", "icon": "📝", "cover": "/covers/gradient-2.svg",
        "db": {
            "name": "회의록", "description": "모든 회의, 최근 것부터.",
            "schema": {
                "title": {"name": "이름", "type": "title"},
                "mDat": {"name": "날짜", "type": "date"},
                "mTyp": {"name": "종류", "type": "select", "options": [
                    {"value": "스탠드업", "color": "blue"}, {"value": "기획", "color": "purple"},
                    {"value": "1:1", "color": "green"}, {"value": "회고", "color": "orange"}]},
                "mTag": {"name": "태그", "type": "multi_select", "options": ["제품", "개발", "디자인"]},
            },
            "rows": [
                {"values": {"title": "주간 회의", "mDat": {"date": day_offset(-1)}, "mTyp": "스탠드업", "mTag": ["제품", "개발"]}, "icon": "🗓️",
                 "children": _meeting_body(["지난주 성과", "막힌 일", "이번 주 계획"], ["출시 점검표 80% 완료", "QA는 수요일 시작"],
                                           [("출시 점검표 공유", True), ("QA 회의실 예약", False)])},
                {"values": {"title": "4분기 기획", "mDat": {"date": day_offset(-3)}, "mTyp": "기획", "mTag": ["제품"]}, "icon": "🎯",
                 "children": _meeting_body(["목표 검토", "로드맵 우선순위", "담당자 정하기"], ["온보딩과 성능에 집중"],
                                           [("4분기 OKR 초안 작성", False), ("팀에 요약 공유", False)])},
                {"values": {"title": "디자인 리뷰", "mDat": {"date": day_offset(-6)}, "mTyp": "회고", "mTag": ["디자인"]}, "icon": "🎨",
                 "children": _meeting_body(["새 설정 흐름 살펴보기", "열린 질문"], ["첫 단계를 단순하게", "다크 모드도 똑같이"],
                                           [("시안 수정", True)])},
            ],
            "views": [
                {"type": "table", "name": "모든 회의", "visible": ["mDat", "mTyp", "mTag"], "sort": [{"property": "mDat", "direction": "descending"}]},
                {"type": "board", "name": "종류별", "group_by": "mTyp", "visible": ["mDat"]},
            ],
        },
    }


def _project_tracker() -> dict:
    return {
        "type": "collection_view_page", "icon": "🚀", "cover": "/covers/gradient-4.svg",
        "db": {
            "name": "프로젝트",
            "schema": {
                "title": {"name": "프로젝트 이름", "type": "title"},
                "pSta": {"name": "상태", "type": "status"},
                "pPri": {"name": "우선순위", "type": "select", "options": [
                    {"value": "높음", "color": "red"}, {"value": "보통", "color": "yellow"}, {"value": "낮음", "color": "gray"}]},
                "pDue": {"name": "마감일", "type": "date"},
                "pPro": {"name": "진행률", "type": "number", "number_format": "percent"},
            },
            "rows": [
                {"values": {"title": "웹사이트 개편", "pSta": "진행 중", "pPri": "높음", "pDue": {"date": day_offset(14)}, "pPro": 0.6}, "icon": "🌐",
                 "children": [H2("목표"), T("새 브랜드에 맞춰 홍보 사이트를 새로 단장합니다."), H2("마일스톤"),
                              TODO("와이어프레임", True), TODO("시각 디자인", True), TODO("페이지 만들기"), TODO("출시")]},
                {"values": {"title": "모바일 온보딩", "pSta": "시작 전", "pPri": "보통", "pDue": {"date": day_offset(30)}, "pPro": 0}, "icon": "📱",
                 "children": [T("첫 실행 과정을 세 단계로 줄입니다.")]},
                {"values": {"title": "결제 시스템 이전", "pSta": "진행 중", "pPri": "높음", "pDue": {"date": day_offset(7)}, "pPro": 0.35}, "icon": "💳"},
                {"values": {"title": "도움말 센터 정비", "pSta": "완료", "pPri": "낮음", "pDue": {"date": day_offset(-5)}, "pPro": 1}, "icon": "📚"},
            ],
            "views": [
                {"type": "board", "name": "상태별", "group_by": "pSta", "visible": ["pPri", "pDue"]},
                {"type": "table", "name": "모든 프로젝트"},
            ],
        },
    }


def _todo_list() -> dict:
    return {
        "type": "page", "text": "오늘의 체크리스트", "icon": "✅", "cover": "/covers/solid-blue.svg",
        "children": [
            CALLOUT("💡", "하나씩 체크해 나가세요. 항목을 다른 구역으로 끌어 일정을 바꿀 수 있습니다."),
            H2("오늘"), TODO("중요한 메일 답장"), TODO("30분 집중해서 일하기"), TODO("산책하기", True),
            H2("이번 주"), TODO("주말 여행 계획"), TODO("치과 예약 전화"), TODO("읽던 책 마저 읽기"),
            H2("나중에"), TODO("사진 정리"), TODO("새 요리 배워 보기"),
        ],
    }


def _weekly_planner() -> dict:
    return {
        "type": "page", "text": "주간 계획", "icon": "🗓️", "cover": "/covers/gradient-8.svg",
        "children": [
            QUOTE("“계획 자체는 아무것도 아니다. 계획하는 과정이 전부다.”"),
            H2("이번 주 가장 중요한 세 가지"), N("프로젝트 진행 상황 공유"), N("운동 네 번"), N("가족에게 안부 전화"),
            DIV,
            {"type": "column_list", "children": [
                {"type": "column", "children": [H3("월요일"), TODO("팀 회의"), TODO("헬스장"), H3("화요일"), TODO("초안 쓰기"), H3("수요일"), TODO("코드 리뷰")]},
                {"type": "column", "children": [H3("목요일"), TODO("1:1 면담"), H3("금요일"), TODO("주간 돌아보기"), H3("주말"), TODO("등산"), TODO("밀프렙")]},
            ]},
            DIV,
            H2("돌아보기"),
            TOGGLE("이번 주에 좋았던 점은?", [T("")]),
            TOGGLE("더 나아질 수 있는 점은?", [T("")]),
        ],
    }


def _reading_list() -> dict:
    return {
        "type": "collection_view_page", "icon": "📚", "cover": "/covers/texture-vintage-paper.svg",
        "db": {
            "name": "읽을거리",
            "schema": {
                "title": {"name": "제목", "type": "title"},
                "rAut": {"name": "저자", "type": "text"},
                "rSta": {"name": "상태", "type": "select", "options": [
                    {"value": "읽을 예정", "color": "gray"}, {"value": "읽는 중", "color": "blue"}, {"value": "다 읽음", "color": "green"}]},
                "rTyp": {"name": "종류", "type": "select", "options": [
                    {"value": "책", "color": "brown"}, {"value": "글", "color": "purple"}, {"value": "팟캐스트", "color": "pink"}]},
                "rRat": {"name": "평점", "type": "select", "options": [
                    {"value": "⭐️⭐️⭐️⭐️⭐️", "color": "yellow"}, {"value": "⭐️⭐️⭐️⭐️", "color": "yellow"}, {"value": "⭐️⭐️⭐️", "color": "yellow"}]},
                "rLnk": {"name": "링크", "type": "url"},
            },
            "rows": [
                {"values": {"title": "실용주의 프로그래머", "rAut": "앤드류 헌트, 데이비드 토머스", "rSta": "다 읽음", "rTyp": "책", "rRat": "⭐️⭐️⭐️⭐️⭐️"}, "icon": "📗",
                 "children": [H2("핵심 내용"), B("자기 일에 관심을 가져라"), B("깨진 창문을 내버려 두지 마라"), B("탐색할 때는 프로토타입보다 예광탄")]},
                {"values": {"title": "딥 워크", "rAut": "칼 뉴포트", "rSta": "읽는 중", "rTyp": "책"}, "icon": "📘"},
                {"values": {"title": "제텔카스텐", "rAut": "숀케 아렌스", "rSta": "읽을 예정", "rTyp": "책"}, "icon": "📙"},
                {"values": {"title": "파인만 학습법", "rAut": "블로그 글", "rSta": "읽을 예정", "rTyp": "글",
                            "rLnk": "https://ko.wikipedia.org/wiki/리처드_파인만"}, "icon": "📰"},
            ],
            "views": [
                {"type": "board", "name": "상태별", "group_by": "rSta", "visible": ["rAut", "rTyp"]},
                {"type": "table", "name": "전체"},
                {"type": "gallery", "name": "갤러리", "visible": ["rAut"]},
            ],
        },
    }


def _journal() -> dict:
    return {
        "type": "collection_view_page", "icon": "📓", "cover": "/covers/gradient-10.svg",
        "db": {
            "name": "일기",
            "schema": {
                "title": {"name": "제목", "type": "title"},
                "jDat": {"name": "날짜", "type": "date"},
                "jMoo": {"name": "기분", "type": "select", "options": [
                    {"value": "😊 아주 좋음", "color": "green"}, {"value": "🙂 좋음", "color": "blue"},
                    {"value": "😐 그럭저럭", "color": "gray"}, {"value": "😔 별로", "color": "purple"}]},
                "jTag": {"name": "태그", "type": "multi_select", "options": ["일", "가족", "건강", "아이디어"]},
            },
            "rows": [
                {"values": {"title": "알찬 월요일", "jDat": {"date": day_offset(0)}, "jMoo": "😊 아주 좋음", "jTag": ["일"]},
                 "children": [T("큰 발표를 마쳤고 반응이 좋았다."), H3("감사한 일"), B("친구와 아침 커피"), B("맑은 날씨")]},
                {"values": {"title": "긴 산책과 새 아이디어", "jDat": {"date": day_offset(-1)}, "jMoo": "🙂 좋음", "jTag": ["건강", "아이디어"]},
                 "children": [T("8km를 걷고 사이드 프로젝트 아이디어를 적어 두었다.")]},
                {"values": {"title": "느긋한 하루", "jDat": {"date": day_offset(-2)}, "jMoo": "😐 그럭저럭", "jTag": ["가족"]}},
            ],
            "views": [
                {"type": "table", "name": "기록", "visible": ["jDat", "jMoo", "jTag"], "sort": [{"property": "jDat", "direction": "descending"}]},
                {"type": "gallery", "name": "갤러리", "visible": ["jDat", "jMoo"]},
            ],
        },
    }


def _travel_planner() -> dict:
    return {
        "type": "page", "text": "여행 계획", "icon": "✈️", "cover": "/covers/gradient-3.svg",
        "children": [
            CALLOUT("🧳", [["여행지: "], ["포르투갈 리스본", [["b"]]], [f" · {day_offset(30)} → {day_offset(36)}"]], "blue_background"),
            H2("일정"),
            TOGGLE("1일차 — 도착", [B("호텔 체크인"), B("알파마에서 저녁")]),
            TOGGLE("2일차 — 시내 걷기", [B("28번 트램"), B("벨렝 탑"), B("에그타르트")]),
            TOGGLE("3일차 — 신트라 당일치기", [B("페나 성"), B("헤갈레이라 별장")]),
            H2("짐 목록"), TODO("여권"), TODO("충전기와 어댑터"), TODO("편한 신발"), TODO("선크림"),
            H2("예산"),
            {"type": "table", "table_header": True, "table": [
                ["항목", "예상", "실제"], ["항공권", "55만 원", ""], ["호텔(6박)", "100만 원", ""], ["식비", "40만 원", ""], ["체험", "20만 원", ""]]},
        ],
    }


def _team_wiki() -> dict:
    return {
        "type": "page", "text": "팀 위키", "icon": "📖", "cover": "/covers/pattern-grid.svg",
        "children": [
            CALLOUT("👋", "팀에 오신 것을 환영합니다! 온보딩부터 시작해서 위키의 나머지를 둘러보세요."),
            H2("시작하기"),
            {"type": "page", "text": "온보딩", "icon": "🚀", "children": [
                H2("첫 주"), TODO("노트북 설정"), TODO("온보딩 버디 만나기"), TODO("‘우리가 일하는 방식’ 읽기"),
                H2("유용한 링크"), B("회사 안내서"), B("복지 안내")]},
            {"type": "page", "text": "우리가 일하는 방식", "icon": "🧭", "children": [
                H2("가치"), N("기본은 투명하게"), N("글로 남기기"), N("작게, 자주 내보내기"),
                H2("정기 일정"), B("월요일 계획"), B("금요일 데모")]},
            {"type": "page", "text": "개발 가이드", "icon": "🛠️", "children": [
                H2("코드 리뷰"), B("풀 리퀘스트는 작게"), B("설명에 ‘왜’를 적기"),
                H2("배포 절차"), N("main에 병합"), N("스테이징에 배포"), N("간단히 확인한 뒤 운영으로"),
                {"type": "code", "language": "Shell", "text": "npm run test && npm run deploy:staging"}]},
            H2("규정"),
            {"type": "page", "text": "휴가", "icon": "🌴", "children": [T("필요한 만큼 쉬세요. 팀에는 미리 알려 주세요.")]},
            {"type": "page", "text": "경비", "icon": "🧾", "children": [T("영수증은 결제일로부터 30일 안에 제출합니다.")]},
        ],
    }


def _roadmap() -> dict:
    return {
        "type": "collection_view_page", "icon": "🗺️", "cover": "/covers/gradient-5.svg",
        "db": {
            "name": "로드맵",
            "schema": {
                "title": {"name": "기능", "type": "title"},
                "rmSt": {"name": "상태", "type": "status", "options": ["시작 전", "계획", "진행 중", "출시"]},
                "rmQ": {"name": "분기", "type": "select", "options": [
                    {"value": "1분기", "color": "gray"}, {"value": "2분기", "color": "blue"},
                    {"value": "3분기", "color": "purple"}, {"value": "4분기", "color": "green"}]},
                "rmTm": {"name": "팀", "type": "select", "options": [
                    {"value": "성장", "color": "orange"}, {"value": "플랫폼", "color": "blue"}, {"value": "모바일", "color": "pink"}]},
                "rmDt": {"name": "목표일", "type": "date"},
            },
            "rows": [
                {"values": {"title": "다크 모드", "rmSt": "출시", "rmQ": "3분기", "rmTm": "플랫폼", "rmDt": {"date": day_offset(-20)}}, "icon": "🌙"},
                {"values": {"title": "오프라인 동기화", "rmSt": "진행 중", "rmQ": "4분기", "rmTm": "플랫폼", "rmDt": {"date": day_offset(40)}}, "icon": "📡"},
                {"values": {"title": "추천 프로그램", "rmSt": "계획", "rmQ": "4분기", "rmTm": "성장", "rmDt": {"date": day_offset(60)}}, "icon": "🎁"},
                {"values": {"title": "위젯", "rmSt": "시작 전", "rmQ": "1분기", "rmTm": "모바일"}, "icon": "🧩"},
            ],
            "views": [
                {"type": "board", "name": "상태별", "group_by": "rmSt", "visible": ["rmQ", "rmTm"]},
                {"type": "table", "name": "모든 기능"},
                {"type": "list", "name": "리스트", "visible": ["rmQ"]},
            ],
        },
    }


def _habit_tracker() -> dict:
    today = date.today()
    rows = []
    for i in range(7):
        d = today - timedelta(days=6 - i)
        rows.append({"values": {
            "title": f"{d.month}월 {d.day}일 {_WEEKDAYS[d.weekday()]}", "hDat": {"date": d.isoformat()},
            "hExe": i % 2 == 0, "hRea": i % 3 != 0, "hMed": i > 2, "hWat": i % 2 == 1,
        }})
    return {
        "type": "collection_view_page", "icon": "🔁", "cover": "/covers/pattern-dots.svg",
        "db": {
            "name": "습관 기록",
            "schema": {
                "title": {"name": "날", "type": "title"},
                "hDat": {"name": "날짜", "type": "date"},
                "hExe": {"name": "운동", "type": "checkbox"},
                "hRea": {"name": "독서", "type": "checkbox"},
                "hMed": {"name": "명상", "type": "checkbox"},
                "hWat": {"name": "물 8잔", "type": "checkbox"},
            },
            "rows": rows,
            "views": [{"type": "table", "name": "이번 주"}],
        },
    }


TEMPLATES: list[TemplateDef] = [
    TemplateDef("meeting-notes", "회의록", "모든 회의의 안건·결정·할 일을 검색할 수 있는 데이터베이스 하나에 모읍니다.",
                "📝", "/covers/gradient-2.svg", "work", ["회의", "문서"], _meeting_notes, featured=True),
    TemplateDef("project-tracker", "프로젝트 관리", "아이디어부터 출시까지 상태·우선순위·진행률을 한눈에 봅니다.",
                "🚀", "/covers/gradient-4.svg", "work", ["프로젝트", "제품 관리"], _project_tracker, featured=True),
    TemplateDef("todo-list", "오늘의 체크리스트", "하루와 한 주, 그 이후까지 계획하는 간단한 체크리스트입니다.",
                "✅", "/covers/solid-blue.svg", "life", ["개인", "생산성"], _todo_list, featured=True),
    TemplateDef("weekly-planner", "주간 계획", "요일마다 우선순위와 할 일을 정하고 짧게 돌아봅니다.",
                "🗓️", "/covers/gradient-8.svg", "life", ["개인", "계획"], _weekly_planner),
    TemplateDef("reading-list", "읽을거리", "책·글·팟캐스트를 기록합니다. 다음에 읽을 것과 읽고 난 생각까지.",
                "📚", "/covers/texture-vintage-paper.svg", "life", ["개인", "배움"], _reading_list, featured=True),
    TemplateDef("journal", "일기", "기분과 태그로 기억할 순간을 남기는 나만의 일기장입니다.",
                "📓", "/covers/gradient-10.svg", "life", ["개인", "건강"], _journal),
    TemplateDef("travel-planner", "여행 계획", "일정·짐 목록·예산을 한 페이지에 담습니다.",
                "✈️", "/covers/gradient-3.svg", "life", ["여행", "계획"], _travel_planner),
    TemplateDef("team-wiki", "팀 위키", "온보딩, 일하는 방식, 쓰는 도구까지 팀의 지식을 한곳에 모읍니다.",
                "📖", "/covers/pattern-grid.svg", "work", ["문서", "회사 위키"], _team_wiki, featured=True),
    TemplateDef("roadmap", "제품 로드맵", "분기마다 만들 것을 계획하고 팀 간에 진행 상황을 공유합니다.",
                "🗺️", "/covers/gradient-5.svg", "work", ["제품 관리", "프로젝트"], _roadmap),
    TemplateDef("habit-tracker", "습관 기록", "매일 습관을 체크하며 꾸준함을 쌓아 갑니다.",
                "🔁", "/covers/pattern-dots.svg", "life", ["건강", "개인"], _habit_tracker),
]

BY_ID: dict[str, TemplateDef] = {t.id: t for t in TEMPLATES}
