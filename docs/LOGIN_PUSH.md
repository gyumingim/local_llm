# 구글 로그인 · 브라우저 푸시 알림 설정

## 1. 구글 로그인 켜기 (직접 해야 하는 일)

설정 전에는 로그인 기능이 **꺼져 있고** 지금처럼 그냥 쓸 수 있다. 아래 값을 넣고 백엔드를 다시 켜면 켜진다.

### 1-1. Google Cloud Console 에서 OAuth 클라이언트 만들기

1. https://console.cloud.google.com 에 로그인 → 위쪽에서 프로젝트를 하나 만든다 (이름 아무거나, 예: `assistant`).
2. 왼쪽 메뉴 **API 및 서비스 → OAuth 동의 화면** (또는 "Google 인증 플랫폼 → 브랜딩/대상"):
   - 사용자 유형: **외부(External)**.
   - 앱 이름·지원 이메일·개발자 연락처: 본인 것.
   - 범위(Scopes): 따로 추가하지 않아도 된다 (`openid`, `email`, `profile` 은 기본).
   - 게시 상태: **테스트(Testing)** 그대로 둔다.
   - **테스트 사용자**에 본인 구글 계정을 추가한다 (테스트 모드에서는 여기 있는 계정만 로그인 가능).
3. **API 및 서비스 → 사용자 인증 정보 → 사용자 인증 정보 만들기 → OAuth 클라이언트 ID**:
   - 애플리케이션 유형: **웹 애플리케이션**.
   - 승인된 리디렉션 URI: `https://imaginaldisk.tailf5bb68.ts.net/api/auth/callback` (정확히 이대로).
   - 승인된 JavaScript 원본은 비워도 된다.
4. 만들면 **클라이언트 ID** 와 **클라이언트 보안 비밀번호(secret)** 가 나온다. 이 둘은 남에게 보여 주지 말 것.

### 1-2. 노트북에 값 넣기

노트북에서 메모장으로 `%USERPROFILE%\local_llm\data\auth.env` 파일을 만들고 (data 폴더는 git 에 안 올라감):

```
GOOGLE_CLIENT_ID=여기에_클라이언트_ID
GOOGLE_CLIENT_SECRET=여기에_보안_비밀번호
ALLOWED_EMAILS=내계정@gmail.com
```

- `ALLOWED_EMAILS` 는 쉼표로 여러 개 가능. 여기 없는 계정은 구글 로그인에 성공해도 막힌다.
- 메모장 저장 시 인코딩은 UTF-8 이면 된다. 따옴표는 없어도 된다.
- (선택) `PUBLIC_URL` — 주소가 바뀌면 넣는다. 기본값 `https://imaginaldisk.tailf5bb68.ts.net`.
- (선택) `SESSION_SECRET` — 없으면 `data\session_secret.txt` 에 자동으로 만든다. 이 파일을 지우고 재시작하면 모든 기기가 로그아웃된다.
- 환경변수(`setx`)로 넣어도 되지만 백엔드는 예약 작업으로 뜨므로 파일이 더 간단하다. 환경변수가 파일보다 우선한다.

### 1-3. 백엔드 다시 켜기

`schtasks /End` 만으로는 옛 uvicorn 이 남는다. 노트북 PowerShell (관리자 아니어도 됨):

```powershell
Get-NetTCPConnection -LocalPort 8010 -State Listen | % { Stop-Process -Id $_.OwningProcess -Force }
schtasks /Run /TN local_llm_backend
```

브라우저에서 `https://imaginaldisk.tailf5bb68.ts.net` 을 열면 "Google로 로그인" 화면이 나와야 한다.
로그인은 30일 유지된다. 사이드바 맨 아래에 계정과 로그아웃 버튼이 있다.

끄려면 `auth.env` 에서 `GOOGLE_CLIENT_ID` 줄을 지우고(또는 `#` 로 막고) 백엔드를 다시 켠다.

### 1-4. 안드로이드 앱

구글은 앱 안 화면(WebView)에서 로그인을 막는다. 그래서 새 APK(`mobile/dist/assistant-debug.apk`)는
"Google로 로그인" 을 누르면 **크롬(시스템 브라우저)** 에서 로그인한 뒤 "로그인 완료 → 앱으로 돌아가기" 로 앱에 돌아온다.
자동으로 안 넘어가면 그 화면의 **앱으로 돌아가기** 버튼을 누른다 (돌아올 때 쓰는 1회용 코드는 60초 안에 써야 한다).
옛 APK 는 이 기능이 없으니 새 APK 를 깔아야 한다 (같은 PC 에서 빌드했으므로 덮어 설치 가능).

## 2. 브라우저 푸시 알림 (데스크톱, 탭을 닫아도)

1. PC 크롬/엣지에서 웹 채팅 → 사이드바 **캘린더 · 알람** → 아래쪽 **이 브라우저로 알림 받기**.
2. 알림 허용을 물으면 허용. 버튼이 "브라우저 알림 켜짐 · 끄기" 로 바뀌면 끝.
3. 이제 탭을 닫아도 (브라우저 프로그램은 켜져 있어야 함) 알람·일정 알림 시각에 윈도우 알림이 뜬다. 누르면 웹 채팅이 열린다.

- 보내는 쪽은 노트북 백엔드다: 20초마다 확인하고, 시각이 된 알림을 한 번씩만 보낸다. 노트북이 꺼져 있으면 안 온다 (켜진 뒤 10분 안에 놓친 것은 보낸다).
- 탭이 열려 있으면 화면 알람(삐 소리 창)도 같이 뜬다. 윈도우 알림은 같은 표시(tag)라서 하나로 합쳐진다.
- 앱(안드로이드)에서는 이 버튼이 안 보인다 — 앱은 폰 알람으로 따로 울린다.
- 파일: VAPID 키 `data\vapid_private.pem` (자동 생성, 지우면 모든 브라우저가 다시 "알림 받기" 를 눌러야 함), 구독 `data\push_subs.json`, 보낸 기록 `data\push_sent.json`.
