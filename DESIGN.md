---
name: QMS+MES
description: 회색 틀 안에 흰 업무 면을 두고, 누를 수 있는 것에만 파랑 한 가지를 쓰는 사내 품질·생산 업무 화면.
colors:
  primary: "#0057d2"
  primary-deep: "#0040b0"
  on-primary: "#ffffff"
  band-blue: "#ebf8ff"
  canvas: "#ffffff"
  chrome: "#f5f6f7"
  band: "#eaecee"
  ink: "#000000"
  ink-body: "#223548"
  ink-list: "#354a5f"
  ink-meta: "#475e75"
  ink-nav: "#545454"
  hairline: "#475e75"
  positive: "#256f3a"
  positive-bg: "#f5fae5"
  critical: "#a33f00"
  critical-bg: "#fff8d6"
  negative: "#aa0808"
  negative-bg: "#ffeaf4"
  dark-canvas: "#12171c"
  dark-chrome: "#1d232a"
  dark-primary: "#6bc0ff"
typography:
  page-title:
    fontFamily: "Segoe UI, Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif"
    fontSize: "32px"
    fontWeight: 500
    lineHeight: "35.2px"
    letterSpacing: "0"
  lead:
    fontFamily: "Segoe UI, Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif"
    fontSize: "28px"
    fontWeight: 500
    lineHeight: "30.8px"
    letterSpacing: "0"
  subhead:
    fontFamily: "Segoe UI, Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif"
    fontSize: "20px"
    fontWeight: 500
    lineHeight: "22px"
    letterSpacing: "0"
  body:
    fontFamily: "Segoe UI, Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif"
    fontSize: "18px"
    fontWeight: 400
    lineHeight: "27px"
    letterSpacing: "0"
  button:
    fontFamily: "Segoe UI, Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 500
    lineHeight: "17.6px"
    letterSpacing: "0"
  field:
    fontFamily: "Segoe UI, Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: "24px"
    letterSpacing: "0"
  nav-link:
    fontFamily: "Segoe UI, Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: "21px"
    letterSpacing: "0"
  list-item:
    fontFamily: "Segoe UI, Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 350
    lineHeight: "21px"
    letterSpacing: "0"
  caption:
    fontFamily: "Segoe UI, Malgun Gothic, Apple SD Gothic Neo, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 500
    lineHeight: "21px"
    letterSpacing: "0"
rounded:
  sm: "4px"
  md: "8px"
  lg: "12px"
spacing:
  sm: "8px"
  md: "9px"
  xl: "12px"
  wide: "16px"
  section: "20px"
  giant: "24px"
  max: "32px"
  huge: "40px"
  band: "56px"
components:
  shell-bar:
    backgroundColor: "{colors.chrome}"
    textColor: "{colors.ink-nav}"
    typography: "{typography.nav-link}"
    height: "60px"
  side-nav-link:
    backgroundColor: "{colors.chrome}"
    textColor: "{colors.ink-nav}"
    typography: "{typography.nav-link}"
    rounded: "{rounded.md}"
    padding: "9px 12px"
  side-nav-link-current:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.primary}"
    rounded: "{rounded.md}"
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.button}"
    rounded: "{rounded.md}"
    padding: "12px 14px"
    height: "44px"
  button-primary-hover:
    backgroundColor: "{colors.primary-deep}"
  button-outline:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.primary-deep}"
    typography: "{typography.button}"
    rounded: "{rounded.md}"
    padding: "12px 14px"
    height: "44px"
  button-outline-hover:
    backgroundColor: "{colors.band-blue}"
  button-field:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.md}"
    padding: "16px 20px"
    height: "58px"
  text-field:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink-body}"
    typography: "{typography.field}"
    rounded: "{rounded.md}"
    padding: "9px 12px"
    height: "44px"
  card:
    backgroundColor: "{colors.canvas}"
    rounded: "{rounded.md}"
    padding: "{spacing.giant}"
  kpi-tile:
    backgroundColor: "{colors.chrome}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "{spacing.section}"
  status-badge:
    typography: "{typography.caption}"
    rounded: "{rounded.sm}"
    padding: "2px 8px"
  table-cell:
    textColor: "{colors.ink-list}"
    typography: "{typography.list-item}"
    padding: "12px 16px"
  table-header:
    textColor: "{colors.ink-meta}"
    typography: "{typography.caption}"
---

# Design System: QMS+MES

## Overview

**Creative North Star: "현장의 업무 창 (The Plant Window)"**

화면은 홍보물이 아니라 업무를 담는 창이다. 연한 회색 틀(상단 바 60px와 왼쪽 메뉴)이 창틀 역할을 하고, 그 안의 흰 면에 기록과 할 일이 놓인다. 틀은 회색 글자로 조용히 물러나 있고, 사용자의 눈은 흰 면 위의 기록으로 간다. 기준은 SAP 웹 디자인 분석(`DESIGN-sap.md`)이다. 이 시스템은 그 구조와 수치를 업무 화면에 옮겨 쓴다.

색은 거의 쓰지 않는다. 흰색이 바탕, 회색 두 단계(틀·띠)가 구조를 맡고, 파랑 한 가지가 "누를 수 있다"는 뜻만 맡는다. 품질 상태(정상·주의·이상)는 녹색·주황·빨강으로 따로 표시하며, 파랑과 섞어 쓰지 않는다. 깊이는 그림자가 아니라 평평한 면의 색 차이로 만든다.

글자는 SAP 수치를 그대로 쓴다. 본문 18px, 페이지 제목 32px다. 크기가 비슷한 글자끼리는 굵기로 구분한다. 메뉴 글자는 15px·400 회색이고, 표 칸 글자는 15px·350 slate다.

**Key Characteristics:**
- 회색 틀(`chrome`) + 흰 업무 면(`canvas`)의 2층 구조
- 파랑 한 가지(`primary`)는 버튼·링크·현재 메뉴에만 쓴다
- 제목은 검정, 본문은 slate, 틀은 중립 회색. 색상 계열이 바뀌면서 위계가 생긴다
- 그림자 없음. 카드는 얇은 띠색 테두리, KPI 타일은 회색 면
- 모서리는 컨트롤 8px, 사진 12px, 배지 4px. 알약 모양은 쓰지 않는다
- 오프라인 시스템 글꼴, 자간 0

## Colors

흰 바탕에 회색 두 단계와 파랑 하나. 상태색 세 가지는 의미가 있을 때만 쓴다.

### Primary
- **누름 파랑 (Action Blue)** (`primary`): 채운 버튼, 텍스트 링크, 현재 메뉴 글자, 입력 포커스 링, 타임라인 공정 선, SPC 중심선. 이 색이 보이면 누를 수 있거나 지금 선택된 것이다.
- **눌린 파랑 (Pressed Blue)** (`primary-deep`): 버튼 hover·눌림, 외곽선 버튼 글자.
- **연한 파랑 띠 (Selection Wash)** (`band-blue`): 선택된 행, 검색 결과 hover, 외곽선 버튼 hover, 텍스트 선택 배경.

### Neutral
- **업무 면 (Canvas)** (`canvas`): 본문 바탕, 카드, 입력칸.
- **창틀 회색 (Chrome)** (`chrome`): 상단 바, 사이드바, KPI 타일, 저장 줄, 표 행 hover.
- **띠 회색 (Band)** (`band`): 카드 테두리, 표 줄 구분선, 사이드바 hover.
- **제목 검정 (Ink)** (`ink`): 페이지·카드 제목, KPI 숫자.
- **본문 slate (Ink Body)** (`ink-body`): 본문, 입력값.
- **목록 slate (Ink List)** (`ink-list`): 표 칸, 검색 결과.
- **보조 slate (Ink Meta)** (`ink-meta`): 표 머리, 캡션, 도움말, 사이드바 그룹 제목. 같은 값을 입력칸·외곽선 버튼 테두리(`hairline`)에도 쓴다.
- **틀 회색 글자 (Ink Nav)** (`ink-nav`): 메뉴, 경로(breadcrumb), 사용자 메뉴. 본문에는 쓰지 않는다.

### Status
- **정상** (`positive` / `positive-bg`), **주의** (`critical` / `critical-bg`), **이상** (`negative` / `negative-bg`): 배지, 판정 배너, KPI 숫자, SPC 관리한계·경보점. 주의 글자색은 `#a33f00`이다. 노란 배경 위에서 AA 대비(4.5:1)를 맞추려고 SAP 주황을 어둡게 했다.

### Dark
다크 모드는 `dark-canvas` 바탕, `dark-chrome` 틀, `dark-primary`(밝은 하늘 파랑) 누름 색으로 같은 구조를 유지한다. 대비는 라이트와 같은 AA 기준이다.

### Named Rules
**The One Blue Rule.** 파랑은 누를 수 있는 것과 현재 위치에만 쓴다. 장식, 제목, 아이콘 바탕에 파랑을 칠하지 않는다.
**The Status Is Not Brand Rule.** 품질 상태는 녹색·주황·빨강만 쓴다. 파랑으로 상태를 표시하지 않는다(정보 배지 하나는 예외).

## Typography

**Body Font:** Segoe UI (Malgun Gothic → Apple SD Gothic Neo → system-ui)
**Display Font:** 같은 글꼴. 두 번째 글꼴과 고정폭 글꼴은 쓰지 않는다.

**Character:** SAP의 "72" 글꼴은 사내 전용이고, 이 시스템은 외부 폰트를 내려받지 않는다. 그래서 Windows 기본 글꼴로 대신한다. 굵기 350·500은 Segoe UI Semilight/Semibold가 맡는다. 한글은 Malgun Gothic에 해당 굵기가 없으면 가장 가까운 굵기로 표시된다.

### Hierarchy
- **Page Title** (500, 32px, 35.2px): 화면마다 하나 있는 h1. 모바일(767px 이하)에서는 28px.
- **Lead** (500, 28px, 30.8px): 검사 판정 배너(합격/불합격).
- **Subhead** (500, 20px, 22px): 카드·모듈 제목, 로고 옆 시스템 이름.
- **Body** (400, 18px, 27px): 본문 기본. 현장 검사 화면은 20px/30px로 키운다.
- **Button** (500, 16px, 17.6px): 버튼과 상단 도구 버튼.
- **Field** (400, 16px, 24px): 입력칸 값과 placeholder.
- **Nav Link** (400, 15px, 21px): 사이드바, 경로, 사용자 메뉴.
- **List Item** (350, 15px, 21px): 표 칸, 타임라인, 검색 결과.
- **Caption** (500, 14px, 21px): 표 머리, 배지, 도움말(도움말은 400).

### Named Rules
**The Weight-Not-Size Rule.** 15px 글자 두 종류는 크기가 아니라 굵기와 색으로 나눈다. 메뉴는 400 회색, 표 칸은 350 slate다. 굵기를 400·700 두 가지로 줄이지 않는다.
**The Zero Tracking Rule.** 자간은 어디에서나 0이다. 대문자 라벨이나 넓은 자간 라벨을 쓰지 않는다.

## Layout

- **틀:** 상단 바(높이 60px, 좌우 여백 24px)와 왼쪽 사이드바(240px)가 회색 창틀이 된다. 본문은 `.main > .content`가 남은 폭을 채운다. 넓은 표가 화면을 밀어내지 않도록 그 안에서 가로로 스크롤된다.
- **여백 리듬:** 본문 여백은 위 24px, 좌우 32px, 아래 56px다. 카드 간격은 24px, 카드 안쪽은 24px(모바일 16px), KPI 타일 간격은 16px다. 제목 아래 24px를 둔다.
- **그리드:**
  - 대시보드는 1100px 이상에서 4칸 × 최대 10줄(줄 높이 10rem, 간격 16px) 격자다. 보통 위젯은 1×1, 넓은 위젯은 2×2 칸을 차지하고 저장된 칸에 놓인다. 그보다 좁으면 2칸으로 저장 순서대로 흐른다.
  - 카드 묶음은 `minmax(24rem, 1fr)`, KPI 타일은 `minmax(12rem, 1fr)`이다.
- **화면 폭 단계:**
  - 960px 미만: 사이드바가 "메뉴" 버튼으로 접히고, 타임라인이 세로로 쌓인다.
  - 767px 이하: 대시보드가 한 줄로 쌓인다(위→아래, 왼→오른쪽 순서). 검색칸은 로고 아래 한 줄을 차지하고, 본문 여백은 16px로 줄어든다.
- **터치:** 버튼과 입력칸은 높이 44px 이상이다. 현장 검사 화면은 입력칸 56px, 버튼 58px다.

## Elevation & Depth

이 시스템은 평평하다. 버튼, 카드, 상단 바, 메시지에는 그림자가 없다. 깊이는 면의 색 차이로 만든다: 흰 업무 면 → 회색 창틀·KPI 타일 → 띠색 테두리.

### Shadow Vocabulary
- **떠 있는 목록** (`box-shadow: 0 8px 24px rgba(34, 53, 72, .12)`): 통합 검색 결과 목록 하나에만 쓴다. 본문 위에 겹쳐 뜨는 유일한 면이라서 그림자가 필요하다.

### Named Rules
**The Flat Frame Rule.** 그림자는 본문 위에 겹쳐 뜨는 임시 목록에만 허용한다. 카드나 버튼을 그림자로 띄우지 않는다.

## Shapes

모서리는 짧은 단계에서 멈춘다.
- 4px(`sm`): 상태 배지, 타임라인 사진, KPI 막대.
- 8px(`md`): 버튼, 입력칸, 카드, KPI 타일, 메뉴 항목, 메시지.
- 12px(`lg`): 큰 사진 틀.

상단 바, 사이드바, 저장 줄처럼 화면 폭을 차지하는 면은 각지게(0) 둔다. 알약 모양과 원형은 쓰지 않는다.

강조 선은 타임라인 카드 위쪽 3px 선 하나뿐이다. 공정은 파랑, 부적합은 빨강이다. 카드나 알림의 왼쪽에 굵은 색 선을 넣지 않는다.

## Components

### Buttons
- **Shape:** 8px 모서리, 높이 44px, 안쪽 여백 12px 14px.
- **Primary:** 파랑 바탕에 흰 글자, 16px·500. hover 때 진한 파랑으로 바뀐다. 비활성은 투명도 45%에 `not-allowed` 커서.
- **Outline (`.ghost`, 상단 도구 버튼):** 흰 바탕, 보조 slate 테두리, 진한 파랑 글자. hover 때 연한 파랑 띠와 진한 파랑 테두리.
- **Field (검사 입력):** 높이 58px, 안쪽 여백 16px 20px, 18px. 장갑 낀 손가락용.

### Cards / Containers
- **Corner Style:** 8px.
- **Background:** 흰 업무 면, 1px 띠 회색 테두리, 그림자 없음.
- **Internal Padding:** 24px(모바일 16px). 제목은 20px·500 검정. 안의 표가 넓으면 카드 안에서 가로로 스크롤된다.
- **KPI Tile:** 회색 창틀 면, 테두리 없음, 안쪽 여백 20px. 제목 15px·500, 설명 14px 보조 slate, 숫자 36px·500. 상태(정상·주의·이상)는 숫자 색으로 표시한다.

### Inputs / Fields
- **Style:** 흰 바탕, 1px 보조 slate 테두리, 8px 모서리, 높이 44px, 16px 글자. placeholder는 보조 slate(불투명).
- **Hover:** 창틀 회색 바탕.
- **Focus:** 2px 파랑 외곽선, 1px 띄움. 커서(caret)와 체크박스 색도 파랑이다.
- **Error:** 오류 문구와 오류 상자는 이상 빨강 글자, 연분홍 바탕, 1px 빨강 테두리.

### Navigation
- **상단 바:** 회색 창틀, 60px. 로고(없으면 파랑 "Q" 상자와 "QMS+MES"), 통합 검색(Ctrl+K), 오른쪽 끝 사용자 메뉴(15px 회색)가 있다.
- **사이드바:** 회색 창틀, 240px. 그룹 제목은 14px·500 보조 slate. 항목은 15px 회색 글자, 9px 12px 여백, 8px 모서리. hover 때 띠 회색 바탕과 검정 글자. 현재 화면은 흰 바탕, 파랑 글자 500, 1px 띠색 안쪽 테두리. 업무 영역 7묶음(통합 업무 홈·생산관리 (MES)·품질관리 (QMS)·품질보증 및 개선·고객 및 협력사·분석 및 보고서·기준정보 및 시스템 관리)으로 묶고 각 기능은 한 묶음에만 둔다(`core/nav.py`, 근거 `docs/ux-improvement-plan.md`). 전체 메뉴는 "기준정보 및 시스템 관리" 묶음에 있다. 묶음 제목(14px·500 보조 slate, 오른쪽 꺾쇠)을 누르면 접고 편다. 처음에는 "통합 업무 홈"과 지금 화면이 속한 묶음만 펼치고, 사용자가 펴고 접은 상태는 그 브라우저에 기억한다(`shell.js`). 지금 화면의 묶음은 항상 펼친다.
- **모바일:** 960px 미만에서 사이드바가 높이 44px의 "메뉴" 버튼으로 접힌다. 버튼은 회색 틀 그대로이며 파랑으로 칠하지 않는다.
- **경로(breadcrumb):** 15px 회색. 링크는 파랑이고, hover 때만 밑줄이 생긴다.
- **페이지 머리 (`.page-head`):** 모든 화면 제목 줄. 위에 현재 묶음 이름(`.page-head__where`, 14px·500 보조 slate), 아래 업무명 h1, 오른쪽에 주요 버튼(`.page-head__actions`, 외곽선 버튼). 화면 템플릿은 `page_actions` 블록에 버튼만 넣는다(`templates/admin/base_site.html`). 좁은 화면에서는 버튼이 제목 아래로 내려간다.

### Master Forms (기준정보 입력 화면)
부서·거래처 관리 화면(`MasterAdmin`)의 입력 칸은 `fieldset.grid` 카드에 놓는다. 칸은 최소 18rem 자동 채움(넓은 화면 3열, 휴대폰 1열, 1.5rem 간격)이고, 이름표는 칸 위에 쌓이며 입력 상자는 칸 폭을 채운다. 긴 글 칸(textarea)은 한 줄 전체를 쓴다. 순서는 그 기준정보의 칸 → "사용자 정의 칸" 카드 → "관리" 카드(사용·비고 3줄)이다. 하위 클래스가 `fieldsets`를 정하면 그것을 쓴다.

### Overview Cards (공장 종합현황)
`.overview` 섹션(생산 현황·품질 현황)마다 h2 제목과 `.overview__grid`(최소 20rem 칸 자동 채움, 1rem 간격)에 넓은 위젯 카드(`size="wide"`)를 놓는다. 카드는 제목·계산 기준 한 줄·숫자 머리 + 최대 10줄 목록 + "전체 보기"이고, 머리를 누르면 걸러진 목록으로 간다. 볼 권한이 없는 카드는 그리지 않는다.

### Related Records (상세 화면 관련 기록)
상세 화면 본문 아래 `.card.related`. 제목 "관련 기록", "LOT 이력 조회" 외곽선 버튼, 그 아래 `.related__list` 정의 목록(기록 종류 dt · 링크 dd, 2단). 없으면 `.related__none` 보조 slate "없음". 40rem 미만에서는 1단으로 쌓인다.

### Status Badge
4px 모서리, 1px 같은 색 테두리, 14px·500, 2px 8px 여백. 정상·주의·이상·정보·중립 다섯 종류가 있다. 글자가 상태 이름을 직접 말하므로 색만으로 전달하지 않는다.

### Tables
- 머리: 14px·500 보조 slate, 1px 보조 slate 아래 선.
- 칸: 15px·350 목록 slate, 12px 16px 여백, 1px 띠 회색 줄 구분.
- 행 hover: 창틀 회색. 숫자 칸은 오른쪽 정렬에 고정폭 숫자(tabular-nums).

### LOT Timeline (Signature)
공정 순서대로 가로로 놓인 회색 카드 줄이다. 카드 위쪽 3px 선은 공정이면 파랑, 부적합이면 빨강이다. 시간은 14px 보조 slate, 사진 썸네일은 64px에 4px 모서리. 960px 미만에서는 세로로 쌓인다.

### React 화면 (`/app/`)
`frontend/src/app.css`의 규칙이다. 색은 `frontend/src/theme.ts`의 Fiori 값을 따르고, 다크 모드 값은 `prefers-color-scheme`으로 맞춘다.
- 밀도: 표·속성(`.grid-table`, `.prop-grid`) 글자는 14px, 페이지 제목(`.page-title`)은 24px·600이다.
- 구분선: 1px `--app-border`(`#eaecee`, 다크 `#2d3540`)만 쓴다. 칸은 `4px 8px` 여백이다.
- 이전 개정 비교 색: 바뀐 칸 `.diff-changed`(주황 계열 면), 추가 `.diff-added`(초록 계열 면), 삭제 `.diff-removed`(빨강 글자 + 취소선). 색만으로 전달하지 않도록 비교 결과 글(`diff_text`)을 함께 보인다. 저장 오류 칸은 `.cell-error`(빨강 테두리)다.
- 인쇄: 문서 화면(`.doc-page`)은 A4 세로, 여백 12mm, 글자 10pt, 흰 바탕에 검정 글자다. `@media print`에서 `.print-bar`는 숨긴다. 승인 전 문서에는 `.doc-watermark`로 `초안 — 승인 전`을 대각선으로 크게 깐다. 표 행은 쪽 중간에서 끊지 않는다(`break-inside: avoid`).

- 한눈에 보기(`/app/hub/<묶음>`): 카드 나열 대신 「처리할 것」 세 칸(`.hub-tile`: 지연 `.hub-tile-late` 오류 색·7일 안 기한 `.hub-tile-soon` 주의 색·승인 전, 0이면 회색) → 상태 보드(`.hub-row`: 목록 이름 | 탭 칩 `.hub-chip` | 「추가」, 지연 칩 `.hub-chip-late`, 0건 칩 `.hub-chip-zero` 흐리게) + 오른쪽 「주의 필요」(`.hub-attention`, 기한 꼬리표 `.due`). 900px 이하에서 한 줄로 내린다.
- 조직도(`/app/users` 「조직도」 보기, `.org-chart`): 부서 상자(`.org-node`: 머리 `.org-dept` 부서명·부서장, 아래 인원 줄 `.org-person`)를 위에서 아래로 1px `--app-label` 선으로 잇는다. 고른 상자·인원은 2px 기본색 테두리(`.org-picked`), 사용 안 함은 흐리게(`.org-off`). 누르면 antd `Drawer`(오른쪽 창)에서 고친다. 인원 줄·부서 머리를 끌어 다른 상자에 놓으면 옮긴다(HTML 끌어 놓기, 놓일 곳은 2px 점선 `.org-drop`). 넓으면 가로로 스크롤한다.

### 기록 화면 규칙 (`/app/` 상세)
품번·검사기준·관리계획서·검사 상세는 모두 `frontend/src/components/RecordPage.tsx` 한 틀을 쓴다. 클래스는 `frontend/src/app.css`의 `.record-*`다.
- 배치: 머리 띠(`.record-head`) → 왼쪽 본문(`.record-main`: 기본정보 + 하위 표) + 오른쪽 열(`.record-side`: 연결·메모·첨부 탭, 320px). 960px 이하에서는 오른쪽 열이 본문 아래로 내려간다. 1920×1080에서 머리 띠·기본정보·첫 하위 표가 스크롤 없이 보여야 한다.
- 머리 띠: 제목(24px·600) + 상태 태그 + 오른쪽 버튼 묶음. 아래 1px `--app-border` 선, 아래 여백 16px. 카드는 한 겹만, 그라데이션 없이 여백과 구분선으로 구역을 나눈다.
- 버튼: 「주요 1개(primary) · 이력 · ⋯」 순서다. 「이력」은 `/app/audit?model=…&id=…`로 간다. 나머지 동작(비교, 내보내기 · 엑셀, 엑셀 양식, 내보내기 · PDF, 수정 요청 등)은 「⋯」(antd `Dropdown`, `aria-label="더보기"`)에 넣는다. 삭제는 「⋯」 맨 아래 구분선 밑에 한 번만 두고, 시스템 관리자에게는 「삭제」, 그 밖에는 「삭제 요청」으로 보인다. 둘 다 서버 요청 화면(`/request/DELETE/…`, 사유·비밀번호)으로 가며 권한은 서버가 검사한다.
- 주요 버튼: 검사기준·관리계획서는 승인 대기면 「승인 서명」, 승인됨이면 「새 개정」, 초안이면 「이력 남기기」. 검사는 「내보내기 · PDF」. 품번은 없음(「이력」·「⋯」만).
- 다음 행동 띠(`.record-next`): 머리 띠 아래 한 줄. 「다음 행동」 이름 + 지금 할 일 문구 + 주 버튼 하나. 우선순위는 처분 대기 > 승인 대기 > 열람 확인 > 지난 기한(버튼 없음, 주의 색 `.record-next-warning`). 띠에 올린 버튼은 머리 띠 버튼 줄에서 뺀다. 고치는 중에는 숨긴다.
- 기록이 어디서 와서 어디로 가는지(여정)는 다음 행동 띠와 구역 카드 사이(`RecordPage` `intro`)에 둔다. 단계는 `.flow` 상자 줄, 빠진 단계는 `.flow-empty`(「없음」), 문제 단계는 `.flow-bad`. 출하 기록의 `ShipmentTrace`가 예다.
- 기본정보는 구역 카드(`.record-sections` 안 `.record-card`)로 나눈다. 구역은 `core/recordspec.py` `Spec.sections`(구역 이름, 칸들)로 정하고, 빠진 칸은 「기타」, 정하지 않은 기록은 「기본 정보」 한 구역이다. 카드는 넓은 화면에서 440px 이상이면 2개씩 나란히, 좁으면 한 줄.
- 카드 안은 「이름 | 값」 줄 목록(`dl.kv`): 이름 열 136px(767px 이하 104px) 13px `--app-label`(라이트 `#475e75`, 다크 `#a9b4be`), 값은 15px 본문색, 줄 사이 1px `--app-border` 선. 표·긴 글·여러 줄 값은 한 줄 전체(`.wide`). 볼 때 빈 값은 「빈 항목 N개 보기」(`.kv-more`)로 접고, 고칠 때는 모두 편다. 사람은 이름으로 보이고 아이디를 앞세우지 않는다.
- 기한 꼬리표(`.due`): 기한 이름 칸(`due_date`·`valid_until`·`next_due`·`next_pm`·`closure_due`)이고 종결·사용 중지·완료가 아닌 기록이면 값 옆에 붙는다. 지남 「n일 지남」 `.due-late`(오류 색), 7일 안 「D-n」·「오늘」 `.due-soon`(주의 색), 그 밖 회색.
- 판정 띠(`.verdict`, 검사): 제목 옆 28px·500 글자. 합격 `--app-positive`, 불합격 `--app-negative`, 미판정 `--app-neutral`과 같은 계열 면색. 색과 글자를 함께 쓴다.
- 측정값 표(검사): 열은 항목 | 하한 | 기준(중앙) | 상한 | 단위 | 측정값 | 위치 | 판정 | 계측기. 항목 옆 CC·SC는 12px 주의 색 글자. 숫자 칸은 오른쪽 정렬·`tabular-nums`, 자릿수는 하한·상한 중 소수 자릿수가 큰 쪽(측정값이 더 길면 줄이지 않음, `frontend/src/lib/num.ts`). 기준(중앙)은 회색, 한쪽 규격이면 「—」. 계수형은 하한·기준·상한·단위가 「—」, 판정은 「합격/불합격」 글자. 판정은 서버 값을 그대로 쓴다.
- 위치 막대(`.pos-bar`): 80px 막대 위 점. 하한~상한 안이면 정상 색, 양 끝 10% 안이면 주의 색, 한계 밖이면 오류 색(막대 끝에 붙음). 한쪽 규격·계수형이면 그리지 않는다.

### 관리대장 화면 규칙 (`/app/ledger`)
종이 관리대장처럼 한 줄 = 기록 한 건, 열 = 항목이다. 입력도 대장 안에서 한다.
- 위: 구분 `Segmented`(화면 표기 「수입검사(IQC)·공정검사(LQC)·출하검사(OQC)」) · 품목 선택 · 검색 · 「내보내기」(`ExportMenu`: 엑셀(.xlsx) · PDF). 제목 아래에 대장의 목적을 한 줄(`.page-hint`)로 적는다.
- 「대장에 바로 입력」 카드: LOT 칸(스캔 + Enter) → 검사항목 칸이 가로로 이어진다. 칸 위 이름은 `.ledger-label`(12px 보조색), 규격은 `.ledger-spec`(11px 3차색). 이탈 값은 입력칸 `status="error"`, 합격 값은 정상 색 글자. 판정 규칙은 화면이 아니라 서버가 정한다.
- 대장 표: 측정값 열은 오른쪽 정렬, 열 머리 아래 줄에 규격. 이탈 값은 오류 색 굵은 글자, 불합격 줄은 `.row-ng` 바탕. 넓으면 표만 가로로 스크롤한다(쪽 전체 가로 스크롤 없음).

## Do's and Don'ts

### Do:
- **Do** 파랑(`#0057d2`)은 버튼·링크·현재 메뉴·포커스에만 쓴다.
- **Do** 구역은 회색 면(`#f5f6f7`)이나 1px 띠색 선(`#eaecee`)으로 나눈다.
- **Do** 제목은 검정, 본문은 slate(`#223548`), 틀은 회색(`#545454`)으로 색 계열을 나눈다.
- **Do** 버튼·입력칸은 높이 44px 이상, 현장 화면은 56~58px로 만든다.
- **Do** 새 색은 `core/static/qms/fiori.css`의 `--f-*` 토큰으로만 추가하고, 다크 모드 값도 함께 정의한다.
- **Do** 글자 대비는 라이트·다크 모두 4.5:1 이상을 지킨다.

### Don't:
- **Don't** 카드, 버튼, 상단 바에 그림자를 넣지 않는다.
- **Don't** 카드·알림·목록 항목의 왼쪽이나 오른쪽에 1px보다 굵은 색 선을 넣지 않는다.
- **Don't** 알약 모양(완전히 둥근) 배지나 버튼을 만들지 않는다. 배지는 4px다.
- **Don't** 본문에 틀 회색(`#545454`)을 쓰지 않는다. 그 색은 메뉴·경로 전용이다.
- **Don't** 자간을 넣거나 대문자 라벨을 쓰지 않는다.
- **Don't** 외부 글꼴·아이콘·CDN을 불러오지 않는다. 오프라인에서 동작해야 한다.
- **Don't** 파랑이나 두 번째 강조색을 장식에 쓰지 않는다.
