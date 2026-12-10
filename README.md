# 모여락 (MeetMap)

친구 그룹이 **약속을 잡고, 서로 위치를 공유하고, 만난 기억을 지도에 남기는** 웹 앱이에요.

## 주요 기능

| 영역      | 내용                                                                      |
| --------- | ------------------------------------------------------------------------- |
| 그룹      | 그룹 만들기, 초대 링크로 참여, 방장 위임, 멤버 내보내기·나가기            |
| 채팅      | 그룹 채팅, 사진·문서 첨부, 채팅방 투표                                    |
| 약속      | 약속 만들기·수정·삭제, 달력에서 되는 날/안 되는 날 표시, 후보 투표와 확정 |
| 위치 공유 | 약속 시간 전후로 위치 공유, Meet Mode(도착 현황 확인)                     |
| 장소 추천 | 멤버들의 출발지를 모아 중간 장소 추천, 대중교통 이동시간 계산             |
| 사진·기록 | 그룹 사진 모음, 약속 날짜별 지난 기록 자동 생성                           |
| 추억지도  | 사진을 찍은 장소를 지도 위에 표시, 마커를 누르면 그 장소의 사진·기록 카드 |
| 계정      | 이메일 가입·로그인, 카카오·구글 소셜 로그인, 계정 연동·해제, 탈퇴         |

## 기술 스택

- **프론트엔드**: Next.js 16 (App Router), React 19, TypeScript, 카카오맵
- **백엔드**: FastAPI, SQLAlchemy 2, PostgreSQL
- **저장소**: Supabase Storage (사진 파일, 비공개 버킷)
- **배포**: Vercel (프론트)

## 구조

```
브라우저 ──(로그인 쿠키)──> Next.js /api ──> FastAPI ──> PostgreSQL
                                              └──> Supabase Storage (비공개 버킷)
```

- 브라우저는 Supabase에 직접 접속하지 않아요. (anon key 필요 없음)
- 서버가 `service_role` 키로만 Storage에 접근해요.
- 모든 그룹 API는 로그인과 그룹 멤버 여부를 확인해요.

## 폴더 구조

```
.
├── backend/
│   ├── app/             # 서버 본체 (라우터, 모델, 인증, 보안 설정)
│   ├── meeting_tools/   # 장소 추천 · 대중교통 경로 계산
│   ├── memory_api/      # 추억지도 조회 API
│   ├── migrations/      # DB 변경 스크립트
│   ├── scripts_seed_dev.py  # 개발용 더미 계정·그룹 생성
│   └── tests/           # 백엔드 테스트
└── frontend/
    └── src/
        ├── app/         # 페이지 (로그인, 그룹, 약속, 지도, 추억 ...)
        ├── features/    # 기능별 화면 (map, memory, calendar, location, recommendation, transit ...)
        ├── components/
        ├── hooks/
        └── lib/
```

## 실행 방법

### 1. 사전 준비 (처음 한 번)

**Supabase Storage** (사진 저장소)

- 버킷 이름 `memory-photos`
- **Public 끄기 (비공개)**
- 파일 크기 제한 20MB, 허용 형식 jpeg / png / webp / heic

**카카오 개발자 콘솔**

- Web 플랫폼에 `http://localhost:3000` 등록 (지도가 뜨려면 필요해요)

### 2. 백엔드

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

`backend/.env` 파일을 만들고 값을 채워요. (이 파일은 깃에 올리지 않아요)

```env
DATABASE_URL=postgresql+psycopg://postgres:비밀번호@localhost:5432/meetmap
FRONTEND_URL=http://localhost:3000

# 소셜 로그인 (쓸 때만)
KAKAO_CLIENT_ID=
KAKAO_CLIENT_SECRET=
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=

# 사진 저장소
SUPABASE_URL=https://프로젝트.supabase.co
SUPABASE_SERVICE_KEY=service_role 키

# 장소 · 교통
KAKAO_REST_API_KEY=
TAGO_BUS_SERVICE_KEY=
SEOUL_BUS_STATION_SERVICE_KEY=
```

서버를 켜요.

```bash
python -m uvicorn app.main:app --reload --port 8000
```

서버가 켜질 때 없는 테이블과 컬럼이 자동으로 만들어져요. 기존 테이블의 데이터는 건드리지 않아요.

### 3. 프론트엔드

```bash
cd frontend
npm install
```

`frontend/.env.local` 파일을 만들어요. (파일 이름 앞의 점에 주의해요. 만든 뒤에는 `npm run dev`를 다시 실행해요)

```env
NEXT_PUBLIC_KAKAO_JS_KEY=발급받은_JavaScript_키
# 백엔드 주소 (기본값 http://localhost:8000)
BACKEND_URL=http://localhost:8000
```

```bash
npm run dev
```

브라우저에서 http://localhost:3000 을 열어요.

카카오 키가 없으면 지도와 장소 검색 자리에 안내 문구가 나오고, 사진 올리기는 장소 없이도 그대로 돼요.

### 4. 개발용 더미 계정 (선택)

테스트용 팀원 계정과 그룹을 한 번에 만들 수 있어요. 비밀번호는 코드에 적지 않고 환경변수로 정해요.

```bash
cd backend
set "SEED_PASSWORD=원하는비밀번호"     # 8자 이상. macOS/Linux: export SEED_PASSWORD=...
python scripts_seed_dev.py
```

> 개발용 임시 인증(`ALLOW_DEV_AUTH=true`)은 **개발 환경에서만** 켜고, 배포 환경에서는 절대 켜지 않아요.

### 환경 변수 요약

| 변수                                                    | 위치     | 설명                                                                          |
| ------------------------------------------------------- | -------- | ----------------------------------------------------------------------------- |
| `DATABASE_URL`                                          | backend  | PostgreSQL 주소                                                               |
| `FRONTEND_URL`                                          | backend  | 로그인 후 돌아갈 프론트 주소. `https://`이면 쿠키 보안 설정이 자동으로 켜져요 |
| `ALLOWED_ORIGINS`                                       | backend  | 요청을 허용할 추가 사이트 주소 (쉼표로 구분, 선택)                            |
| `ENABLE_DOCS`                                           | backend  | `true`면 `/docs` 열림. 개발할 때만 사용                                       |
| `ALLOW_DEV_AUTH`                                        | backend  | 개발용 임시 인증. 배포에서는 켜지 않아요                                      |
| `SESSION_TTL_DAYS`                                      | backend  | 로그인 유지 기간 (기본 7일)                                                   |
| `KAKAO_CLIENT_ID` / `KAKAO_CLIENT_SECRET`               | backend  | 카카오 로그인                                                                 |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`             | backend  | 구글 로그인                                                                   |
| `SUPABASE_URL` / `SUPABASE_SERVICE_KEY`                 | backend  | 사진 저장소. 키는 서버에서만 사용해요                                         |
| `KAKAO_REST_API_KEY`                                    | backend  | 장소 검색·지명 조회                                                           |
| `TAGO_BUS_SERVICE_KEY`, `SEOUL_BUS_STATION_SERVICE_KEY` | backend  | 버스 정보                                                                     |
| `NEXT_PUBLIC_KAKAO_JS_KEY`                              | frontend | 카카오맵 JavaScript 키                                                        |
| `BACKEND_URL`                                           | frontend | 백엔드 주소                                                                   |

> `SUPABASE_SERVICE_KEY` 같은 비밀 키는 `.env`에만 넣고, 깃·보고서·카톡에 올리지 않아요.
> 이미 어딘가에 붙여넣은 적이 있다면 Supabase에서 재발급하는 걸 추천해요.

## 사진 · 추억지도

- 사진을 올릴 때 **"어디에서 찍었나요?"**에서 카카오 장소 검색으로 장소를 고를 수 있어요. (선택 사항)
- 장소가 있는 사진은 추억지도에 마커로 표시되고, 마커를 누르면 그 장소의 사진과 기록 카드가 나와요.
- 사진은 비공개 버킷에 저장하고, 볼 때만 30분짜리 임시 주소(signed URL)를 만들어 줘요.
- Storage 경로: `groups/{group_id}/photos/{uuid}/original.{확장자}`
- 사진 수정·삭제는 올린 사람 또는 방장만 할 수 있어요.
- 채팅으로 보낸 사진도 사진 모음에 같이 등록돼요.
- 한 번에 올린 사진은 `batch_id`로 묶여서 갤러리에 콜라주 한 장으로 보여요.
- 약속 날짜(한국 시간)에 올린 사진은 그날의 약속 기록에 자동으로 붙어요. (그날 확정된 약속이 하나일 때)

### 사진 제한 (서버가 다시 검사)

- 한 번에 최대 20장, 장당 20MB
- jpg / jpeg / png / webp / heic만 가능해요. 파일 내용도 확인해서 확장자만 바꾼 가짜 파일은 거부해요.
- 여러 장을 올리다 하나라도 실패하면 이번에 올린 것을 전부 취소해요. (반쪽짜리 묶음 방지)

### 관련 코드

| 위치                                      | 역할                                             |
| ----------------------------------------- | ------------------------------------------------ |
| `backend/app/storage.py`                  | Supabase Storage 호출 (업로드·삭제·임시 주소)    |
| `backend/app/routers/photos.py`           | 사진 API (`/groups/{id}/photos ...`)             |
| `backend/memory_api/routes.py`            | 추억지도 조회 API (`/memory/groups/{id}/photos`) |
| `frontend/src/features/memory/`           | 추억지도·사진 콜라주 화면                        |
| `frontend/src/components/PlacePicker.tsx` | "어디에서 찍었나요?" 장소 선택                   |

## 테스트 (백엔드)

테스트는 `backend/tests/`에 있어요. **임시 SQLite 파일과 가짜 외부 API만 사용**해서 진짜 DB, Supabase, 카카오 서버에는 접속하지 않아요.

`backend` 폴더에서 **파일 하나씩** 실행해요.

```bash
cd backend
python tests/test_meetings.py
```

마지막 줄에 `N checks passed`가 나오면 통과예요. 실패하면 어떤 항목인지 `AssertionError`로 알려줘요.

> 여러 파일을 한꺼번에 `pytest`로 돌리면 `test_hardening.py`가 다른 테스트와 섞여서 실패할 수 있어요. 파일 하나씩 실행하는 걸 권장해요.

| 테스트 파일                     | 확인하는 것                                                    |
| ------------------------------- | -------------------------------------------------------------- |
| `test_auth_account.py`          | 가입, 로그인, 로그아웃, 내 정보 수정, 탈퇴                     |
| `test_oauth.py`                 | 카카오·구글 로그인, 계정 연동·해제                             |
| `test_security_core.py`         | 비밀번호 해시, 세션 토큰, 입력 검증, 요청 횟수 제한, 보안 헤더 |
| `test_groups_invites.py`        | 그룹, 멤버, 방장 위임, 초대 링크                               |
| `test_messages.py`              | 채팅 보내기·불러오기·페이지 나누기                             |
| `test_meetings.py`              | 약속 생성·수정·삭제, 달력, 후보 투표·확정                      |
| `test_location_arrivals.py`     | 위치 공유, Meet Mode 도착 현황                                 |
| `test_records_geo.py`           | 지난 기록 자동 생성, 지명 조회                                 |
| `test_photos_chatfiles.py`      | 사진 올리기·수정·삭제, 채팅 첨부                               |
| `test_storage_avatar_memory.py` | 사진 저장소, 프로필 사진, 추억지도 조회                        |
| `test_api_routes.py`            | 서버 전체 연결, 로그인 필요한 API, 교통·추천 API               |

그 밖의 기존 테스트(`test_hardening.py`, `test_linked_delete.py`, `test_day_covers.py` 등)도 같은 방식으로 실행해요.

## 보안 메모

- 비밀번호는 argon2로 해시해서 저장하고, 세션 토큰은 해시값만 DB에 둬요.
- 세션 쿠키는 `HttpOnly`, `SameSite=lax`예요.
- 다른 그룹의 번호를 넣으면 "없음"으로 응답해서 존재 여부가 드러나지 않아요.
- 업로드는 확장자뿐 아니라 파일 앞부분(시그니처)도 확인해요.
- 브라우저가 Supabase에 직접 붙지 않아요. 예전 개발용으로 만든 anon 허용 정책이 남아 있다면 Supabase SQL Editor에서 삭제하세요.
