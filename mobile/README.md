# 비서 안드로이드 앱 (Capacitor)

웹 채팅(https://imaginaldisk.tailf5bb68.ts.net)을 그대로 띄우는 껍데기 앱이다.
화면은 노트북의 웹 채팅이 그리고, 앱은 알림·알람 같은 기기 기능(Capacitor 플러그인)만 더해 준다.
`www/` 는 연결 전 잠깐 보이는 안내 페이지일 뿐이다.

## 다시 빌드하기 (Windows PC)

필요: JDK 21 (Temurin), Android SDK (platform 37, build-tools 37), Node.

```powershell
$env:JAVA_HOME = "C:\Program Files\Eclipse Adoptium\jdk-21.0.13.10002-hotspot"
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
cd mobile
npm install
npx cap sync android
cd android
.\gradlew.bat assembleDebug
copy app\build\outputs\apk\debug\app-debug.apk ..\dist\assistant-debug.apk
```

`android/local.properties` (sdk.dir) 는 PC마다 다르므로 git 에 올리지 않는다. 없으면 ANDROID_HOME 으로 찾는다.
웹 채팅만 바뀌면 앱은 다시 빌드할 필요 없다 (매번 서버에서 불러온다).
주소·권한·플러그인을 바꿀 때만 다시 빌드한다.

## 폰에 설치하기

1. `dist/assistant-debug.apk` 를 폰으로 옮긴다 (USB, 메신저, 드라이브 등).
2. 파일을 열면 "알 수 없는 앱 설치" 허용을 묻는다 → 그 앱(파일 관리자 등)에 허용.
3. 설치 후 **Tailscale 을 켠 상태**에서 "비서" 앱을 연다.
   Tailscale 이 꺼져 있으면 페이지를 못 불러온다.
4. 첫 알림 때 알림 권한을 허용한다. 정확한 알람은 설정 > 앱 > 비서 > "알람 및 리마인더" 허용이 필요할 수 있다.

디버그 키로 서명된 APK 라서 Play 스토어용이 아니다. 다른 PC에서 빌드하면 서명이 달라 기존 앱을 지우고 다시 깔아야 한다.

## 네이티브 알람 (구현됨 — 웹 쪽 `web/frontend/src/Calendar.jsx` 의 `NativeAlarms`)

앱 다시 빌드 없이 동작한다: 페이지가 `window.Capacitor.isNativePlatform()` 으로 앱 안인지 보고,
전역 `window.Capacitor.Plugins.LocalNotifications` 로 부른다 (웹 프런트에 @capacitor 패키지를 넣지 않음). 일반 브라우저는 영향 없음.

- 언제 맞추나: 페이지 열 때, 앱이 다시 보일 때(visibilitychange), 5분마다, 화면에서 알람·일정을 바꿨을 때, 에이전트가 바꿨을 때.
- 어떻게: `/api/alarms/upcoming?hours=168` (7일, 반복 펼침, 최대 300개) → 목록에 없는 예약은 `cancel`, 나머지는 `schedule` (같은 id 는 덮어씀).
  id 는 `kind:id@fire_at` 의 31비트 해시. 채널 `alarms` (중요도 5, 진동, 기본 소리), `allowWhileIdle`.
- 권한: 알림 권한은 한 번만 묻는다. "알람 및 리마인더"(정확한 알람)가 꺼져 있으면 한 번 안내 창 → "설정 열기".
- 앱 안에서는 웹의 15초 삐 소리·화면 알람 창을 끈다 (두 번 울리지 않게). 알림을 누르면 캘린더·알람 창이 열린다.
- 한계: 예약은 앱(페이지)이 열릴 때만 갱신된다. 앱을 7일 넘게 안 열면 그 뒤 반복 알람은 안 울린다.
  노트북이 꺼져 있으면 갱신을 건너뛰고 이미 예약된 것은 그대로 울린다. 한 번 알람은 울린 뒤 자동으로 꺼지지 않지만(웹의 "끄기"가 하던 일) 지난 시각이라 다시 예약되지 않는다.
- 폰에서 직접 시험해 보지는 않았다.

## 구글 로그인 (앱) — 설정은 `docs/LOGIN_PUSH.md`

구글이 WebView 안 로그인을 막으므로(disallowed_useragent) 앱은 `@capacitor/browser` 로 시스템 브라우저(크롬 맞춤 탭)에서
`/api/auth/login?app=1` 을 연다. 로그인 뒤 서버가 `com.personal.assistant://auth?code=<1회용 60초 코드>` 로 앱을 부르고
(AndroidManifest 의 intent-filter), 페이지(`web/frontend/src/Auth.jsx`)가 App `appUrlOpen` 을 받아 `/api/auth/exchange?code=` 로 세션 쿠키를 받는다.
이 때문에 2026-12-09 APK 부터 Browser 플러그인이 들어 있다 (옛 APK 는 로그인 불가 → 새로 설치).
