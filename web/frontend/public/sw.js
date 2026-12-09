// 웹 푸시 서비스 워커 — 탭을 닫아도 알람·일정 알림을 띄움 (백엔드 web/backend/push.py 가 보냄)
// fetch 는 가로채지 않음 (캐시 없음). tag 는 화면 알람(Calendar.jsx)과 같아서 화면이 열려 있으면 브라우저가 하나로 합침
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.title || "알림", {
    body: d.body || "",
    tag: d.tag || undefined,
    renotify: false,
    requireInteraction: true,
    data: { url: d.url || "/" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/", self.location.origin).href;
  e.waitUntil((async () => {
    const list = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const c of list) {
      if (c.url.startsWith(self.location.origin) && "focus" in c) return c.focus();
    }
    return self.clients.openWindow(url);
  })());
});
