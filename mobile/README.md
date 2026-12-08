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

## 네이티브 알람 계획 (아직 구현 안 함)

웹 페이지(App.jsx) 쪽에서 앱 안인지 확인하고, 다가오는 알람을 폰의 로컬 알림으로 예약한다.

```js
const cap = window.Capacitor;
if (cap?.isNativePlatform?.()) {
  const { LocalNotifications } = cap.Plugins;
  await LocalNotifications.requestPermissions();
  const res = await fetch('/api/alarms/upcoming');   // 다른 작업에서 추가 중인 엔드포인트
  const alarms = await res.json();                    // 예: [{id, at, title, body}]
  await LocalNotifications.schedule({
    notifications: alarms.map(a => ({
      id: a.id,                       // 32비트 정수
      title: a.title,
      body: a.body,
      schedule: { at: new Date(a.at), allowWhileIdle: true },
    })),
  });
}
```

- 앱을 열 때·알람이 바뀔 때마다 `getPending()` → 지난 것 `cancel()` → 새로 `schedule()` 로 맞춘다.
- 노트북이 꺼져 있어도 이미 예약된 알림은 폰에서 울린다 (예약은 앱이 열려 있을 때만 갱신됨).
- 권한(POST_NOTIFICATIONS, SCHEDULE_EXACT_ALARM/USE_EXACT_ALARM, RECEIVE_BOOT_COMPLETED 등)은 이미 매니페스트에 넣어 두었다.
