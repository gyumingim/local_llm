// 캘린더·알람·할 일·가계부 창 + 오른쪽 상시 패널 + 알람 울리기 (웹 화면이 열려 있는 동안)
// 자료는 백엔드 /api/events · /api/alarms · /api/todos (data/calendar.json), /api/ledger (data/ledger.json) — 에이전트와 같은 파일
import { useEffect, useRef, useState } from "react";
import { Mascot } from "./Mascot.jsx";
import { Icon, store } from "./lib.jsx";

const sv = (d, w = 18, sw = 1.6) => (
  <svg viewBox="0 0 20 20" width={w} height={w} fill="none" stroke="currentColor" strokeWidth={sw} strokeLinecap="round" strokeLinejoin="round">{d}</svg>
);
export const CalIcon = sv(<><rect x="3.5" y="4.5" width="13" height="12" rx="2" /><path d="M3.5 8.5h13M7 3v3M13 3v3" /></>, 17);
const BellIcon = sv(<path d="M6 13.5V9a4 4 0 0 1 8 0v4.5l1.5 1.5h-11zM8.5 17h3" />, 16);
export const TodoIcon = sv(<><rect x="3.5" y="3.5" width="13" height="13" rx="3" /><path d="M7 10l2.2 2.2L13.5 8" /></>, 16);
export const WonIcon = sv(<><rect x="3" y="5" width="14" height="10.5" rx="2" /><path d="M3 8.5h14M6.5 12.5h3" /></>, 16);
const ExpandIcon = sv(<path d="M12 3.5h4.5V8M8 16.5H3.5V12M16.5 3.5L11.5 8.5M3.5 16.5l5-5" />, 15);
const PanelIcon = sv(<><rect x="3" y="4" width="14" height="12" rx="2" /><path d="M12.5 4v12" /></>, 17);
export { PanelIcon };

// 알림 제목·본문 (웹 알림·폰 알람 공통). kind: alarm | event | todo
export const notifTitle = (x) => (x.kind === "event" ? "📅 일정" : x.kind === "todo" ? "✅ 할 일" : "⏰ 알람");
export const notifBody = (x) =>
  x.kind === "event" ? `${x.start ? x.start.slice(11, 16) + " " : ""}${x.label} (${x.remind_min}분 전 알림)`
  : x.kind === "todo" ? `${(x.fire_at || "").slice(11, 16)} ${String(x.label || "").replace(/^할 일: /, "")} (마감)`
  : `${(x.fire_at || "").slice(11, 16)} ${x.label}`;

const WD = "일월화수목금토";          // 달력 칸 (일요일 먼저)
const WD_MON = "월화수목금토일";      // 백엔드 days (0=월)
const pad = (n) => String(n).padStart(2, "0");
const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const kDate = (s) => { const d = new Date(s.slice(0, 10) + "T00:00"); return `${d.getMonth() + 1}월 ${d.getDate()}일(${WD[d.getDay()]})`; };
const repText = (a) => ({ daily: "매일", weekdays: "평일", weekly: "매주 " + (a.days || []).map((i) => WD_MON[i]).join("·") }[a.repeat] || "한 번");

async function api(method, url, body) {
  const r = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
  if (!r.ok) throw new Error((await r.text()) || r.statusText);
  if (method !== "GET") window.dispatchEvent(new Event("cal-changed")); // 앱 안이면 폰 알람 다시 예약
  return r.json();
}

// ── 안드로이드 앱(Capacitor) 안인지. 앱은 이 페이지를 서버에서 불러오므로 플러그인은 전역 window.Capacitor 로만 부름
const capNative = () => { try { return !!window.Capacitor?.isNativePlatform?.(); } catch { return false; } };
const LN = () => window.Capacitor?.Plugins?.LocalNotifications;
// 알림 id = kind+id+fire_at 의 31비트 해시 (같은 알람은 늘 같은 id → 다시 예약해도 겹치지 않음)
function nid(s) { let h = 0; for (let i = 0; i < s.length; i++) h = (Math.imul(h, 31) + s.charCodeAt(i)) | 0; return (h & 0x7fffffff) || 1; }
const NATIVE_HOURS = 168;  // 7일 앞까지 예약 (안드로이드 예약 한도 ~500 — 넉넉함)
const NATIVE_MAX = 300;

// 앱 안에서만: 다가오는 알람·일정 알림을 폰의 로컬 알림(정확한 알람)으로 예약 → 화면을 닫아도·노트북이 꺼져도 울림
export function NativeAlarms({ bump, onOpen }) {
  const [hint, setHint] = useState(false);  // 정확한 알람 권한 안내 (한 번만)
  const openRef = useRef(onOpen);
  openRef.current = onOpen;

  useEffect(() => {
    if (!capNative() || !LN()) return undefined;
    const ln = LN();
    let dead = false, busy = false, again = false;
    (async () => {
      try {
        await ln.createChannel({ id: "alarms", name: "알람·일정", description: "비서 알람과 일정 알림", importance: 5, visibility: 1, vibration: true });
      } catch { /* 이미 있음 */ }
      try {
        const p = await ln.checkPermissions();
        if (p.display !== "granted" && !store.get("native.permAsked", false)) { store.set("native.permAsked", true); await ln.requestPermissions(); }
      } catch { /* 무시 */ }
      try {
        if (ln.checkExactNotificationSetting) {
          const e = await ln.checkExactNotificationSetting();
          if (e?.exact_alarm && e.exact_alarm !== "granted" && !store.get("native.exactHint", false)) setHint(true);
        }
      } catch { /* 옛 안드로이드는 필요 없음 */ }
      try { ln.addListener("localNotificationActionPerformed", () => openRef.current?.()); } catch { /* 무시 */ }
      if (dead) return;
      window.__nativeAlarmSync = sync;  // 채널을 만든 뒤부터 bump 로 다시 예약
      sync();
    })();

    async function sync() {
      if (dead) return;
      if (busy) { again = true; return; }
      busy = true;
      try {
        const r = await fetch(`/api/alarms/upcoming?hours=${NATIVE_HOURS}`);
        if (!r.ok) throw new Error(r.statusText);
        const now = Date.now();
        const items = ((await r.json()).items || []).filter((x) => x.epoch * 1000 > now + 2000).slice(0, NATIVE_MAX);
        const list = items.map((x) => ({
          id: nid(`${x.kind}:${x.id}@${x.fire_at}`),
          title: notifTitle(x),
          body: notifBody(x),
          schedule: { at: new Date(x.epoch * 1000), allowWhileIdle: true },
          channelId: "alarms",
          extra: { kind: x.kind, id: x.id },
        }));
        const want = new Set(list.map((n) => n.id));
        const pend = (await ln.getPending())?.notifications || [];
        const stale = pend.filter((n) => !want.has(Number(n.id))).map((n) => ({ id: Number(n.id) }));
        if (stale.length) await ln.cancel({ notifications: stale });
        if (list.length) await ln.schedule({ notifications: list });  // 같은 id 는 덮어씀
      } catch { /* 노트북이 꺼져 있으면 이미 예약된 것을 그대로 둠 */ }
      busy = false;
      if (again) { again = false; sync(); }
    }

    const onVis = () => { if (document.visibilityState === "visible") sync(); };
    document.addEventListener("visibilitychange", onVis);
    window.addEventListener("cal-changed", sync);
    const id = setInterval(sync, 5 * 60000);
    return () => { dead = true; if (window.__nativeAlarmSync === sync) delete window.__nativeAlarmSync; clearInterval(id); document.removeEventListener("visibilitychange", onVis); window.removeEventListener("cal-changed", sync); };
  }, []);

  useEffect(() => { window.__nativeAlarmSync?.(); }, [bump]);  // 에이전트가 일정·알람을 바꿈

  if (!hint) return null;
  const close = () => { store.set("native.exactHint", true); setHint(false); };
  const openSetting = () => { LN()?.changeExactNotificationSetting?.().catch(() => {}); close(); };
  return (
    <div className="modal-back" onClick={close}>
      <div className="modal" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 360 }}>
        <h3 style={{ marginTop: 0 }}>정확한 알람 허용</h3>
        <p className="hint">알람이 제시간에 울리려면 "알람 및 리마인더" 권한이 필요합니다. 설정에서 이 앱을 허용해 주세요.</p>
        <div className="ring-btns">
          <button className="btn ghost" onClick={close}>나중에</button>
          <button className="btn" onClick={openSetting}>설정 열기</button>
        </div>
      </div>
    </div>
  );
}

// ── 소리 (WebAudio 로 만든 삐 소리 — 파일 없음). 휴대폰은 사용자가 한 번 누른 뒤에야 소리가 나므로 첫 터치에 깨워 둠
let actx = null;
function audio() {
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return null;
  if (!actx) actx = new AC();
  if (actx.state === "suspended") actx.resume();
  return actx;
}
if (typeof window !== "undefined") {
  const wake = () => { audio(); window.removeEventListener("pointerdown", wake); };
  window.addEventListener("pointerdown", wake);
}
function beep() {
  const c = audio();
  if (!c) return;
  const t = c.currentTime;
  [0, 0.25, 0.5].forEach((dt) => {
    const o = c.createOscillator(), g = c.createGain();
    o.type = "square"; o.frequency.value = 880;
    g.gain.setValueAtTime(0.0001, t + dt);
    g.gain.exponentialRampToValueAtTime(0.25, t + dt + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dt + 0.18);
    o.connect(g).connect(c.destination);
    o.start(t + dt); o.stop(t + dt + 0.2);
  });
}

// ── 알람 울리기: 15초마다 곧 울릴 것을 보고, 시각이 된 것(10분 안에 놓친 것 포함)을 울림
const FIRED = "alarm.fired";    // {키: 울린 시각 ms} — 같은 알람을 두 번 울리지 않게
const SNOOZE = "alarm.snooze";  // [{key, label, kind, at}]
export function AlarmRinger({ bump }) {
  const [ring, setRing] = useState([]);
  const timer = useRef(null);

  useEffect(() => {
    if (capNative()) return undefined; // 앱 안에서는 폰 알람(NativeAlarms)이 울림 — 두 번 울리지 않게
    let dead = false, soon = null;
    async function tick() {
      const now = Date.now();
      let items = [];
      try { items = (await api("GET", "/api/alarms/upcoming?hours=1&past_min=10")).items || []; } catch { /* 백엔드가 잠깐 꺼져 있으면 다음에 */ }
      if (dead) return;
      // 15초 사이에 울릴 것이 있으면 그 시각에 한 번 더 확인 ("3초 뒤" 알람이 15초 늦지 않게)
      const next = items.map((x) => x.epoch * 1000).filter((t) => t > now + 1000).sort((a, b) => a - b)[0];
      clearTimeout(soon); if (next && next - now < 16000) soon = setTimeout(tick, next - now + 300);
      const fired = store.get(FIRED, {});
      for (const k of Object.keys(fired)) if (now - fired[k] > 2 * 86400000) delete fired[k];
      const due = items.filter((x) => x.epoch * 1000 <= now + 1000).map((x) => ({ ...x, key: `${x.kind}:${x.id}@${x.fire_at}` })).filter((x) => !fired[x.key]);
      const sn = store.get(SNOOZE, []);
      due.push(...sn.filter((s) => s.at <= now && !fired[s.key]));
      store.set(SNOOZE, sn.filter((s) => s.at > now));
      if (!due.length) { store.set(FIRED, fired); return; }
      due.forEach((x) => { fired[x.key] = now; });
      store.set(FIRED, fired);
      setRing((r) => [...r, ...due.filter((x) => !r.some((y) => y.key === x.key))]);
      for (const x of due) {
        const body = notifBody(x);
        try {
          if ("Notification" in window && Notification.permission === "granted") {
            // 서비스 워커(웹 푸시)가 있으면 같은 곳에서 같은 tag 로 띄움 → 푸시 알림과 하나로 합쳐짐 (페이지 알림 + 푸시 알림 두 번 뜨던 문제)
            const title = notifTitle(x), opt = { body, tag: x.key, renotify: false, data: { url: "/" } };
            const reg = await navigator.serviceWorker?.getRegistration?.().catch(() => null);
            if (reg) reg.showNotification(title, opt); else new Notification(title, opt);
          }
        } catch { /* 안드로이드 크롬은 서비스 워커 없이 알림을 못 띄움 — 화면 안 창으로만 */ }
      }
    }
    tick();
    const id = setInterval(tick, 15000);
    return () => { dead = true; clearInterval(id); clearTimeout(soon); };
  }, [bump]);

  // 울리는 동안 1.2초마다 삐 소리 + 진동 (최대 2분)
  useEffect(() => {
    clearInterval(timer.current);
    if (!ring.length) return undefined;
    const t0 = Date.now();
    const go = () => { beep(); navigator.vibrate?.([300, 150, 300]); };
    go();
    timer.current = setInterval(() => { if (Date.now() - t0 > 120000) clearInterval(timer.current); else go(); }, 1200);
    return () => clearInterval(timer.current);
  }, [ring.length]);

  if (!ring.length) return null;
  const x = ring[0];
  const done = () => {
    setRing((r) => r.slice(1));
    if (x.kind === "alarm" && x.repeat === "none" && !x.snoozed) api("PATCH", `/api/alarms/${x.id}`, { enabled: false }).catch(() => {});
  };
  const finish = () => { api("PATCH", `/api/todos/${x.id}`, { done: true }).catch(() => {}); done(); };
  const snooze = () => {
    store.set(SNOOZE, [...store.get(SNOOZE, []), { ...x, key: `${x.key}~${Date.now()}`, at: Date.now() + 5 * 60000, snoozed: true }]);
    done();
  };
  return (
    <div className="modal-back ring-back">
      <div className="modal ring">
        <div className={"ring-ico" + (x.kind === "alarm" ? " ring-mascot" : "")}>{x.kind === "event" ? CalIcon : x.kind === "todo" ? TodoIcon : <Mascot state="alarm" size={96} />}</div>
        <div className="ring-time">{x.kind === "event" && x.start ? x.start.slice(11, 16) : (x.fire_at || "").slice(11, 16)}</div>
        <div className="ring-label">{x.label}</div>
        {x.kind === "event" && <div className="hint">{x.remind_min}분 뒤 시작하는 일정</div>}
        {x.kind === "todo" && <div className="hint">할 일 마감 시각이에요</div>}
        {ring.length > 1 && <div className="hint">울리는 알람 {ring.length}개</div>}
        <div className="ring-btns">
          <button className="btn ghost" onClick={snooze}>5분 뒤 다시</button>
          {x.kind === "todo" && <button className="btn ghost" onClick={finish}>완료</button>}
          <button className="btn" onClick={done}>끄기</button>
        </div>
      </div>
    </div>
  );
}

// ── 웹 푸시: 이 브라우저(데스크톱)로 알림 받기 — 탭을 닫아도 백엔드가 보냄 (web/backend/push.py, public/sw.js)
// 앱(Capacitor) 안에서는 폰 알람(NativeAlarms)이 있으므로 숨김
const pushOK = () => !capNative() && window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
function b64u(s) {
  const b = atob((s + "=".repeat((4 - (s.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(b, (c) => c.charCodeAt(0));
}
async function enableWebPush() {
  const p = await Notification.requestPermission();
  if (p !== "granted") throw new Error("브라우저 알림이 차단돼 있습니다 — 주소창 왼쪽 아이콘에서 알림을 허용하세요.");
  const reg = await navigator.serviceWorker.register("/sw.js");
  await navigator.serviceWorker.ready;
  const { key } = await api("GET", "/api/push/key");
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64u(key) });
  await api("POST", "/api/push/subscribe", sub.toJSON());
  window.dispatchEvent(new Event("alarm-perm-changed"));
}

// ── 알림이 꺼져 있으면 화면 위에 "켜기" 띠를 보여 줌 (웹: 브라우저 알림·푸시, 앱: 폰 알림·정확한 알람 권한)
export function AlarmNotice() {
  const [st, setSt] = useState(null); // null(숨김) | {msg, btn, act}
  const [err, setErr] = useState("");
  const [hidden, setHidden] = useState(() => sessionStorage.getItem("alarmNotice.hide") === "1");
  async function check() {
    try {
      if (capNative()) {
        const ln = LN(); if (!ln) return setSt(null);
        const p = await ln.checkPermissions();
        if (p.display !== "granted")
          return setSt({ msg: "폰 알림이 꺼져 있어서 알람이 울리지 않아요.", btn: "알림 켜기", act: async () => { await ln.requestPermissions(); } });
        if (ln.checkExactNotificationSetting) {
          const e = await ln.checkExactNotificationSetting();
          if (e?.exact_alarm && e.exact_alarm !== "granted")
            return setSt({ msg: "'알람 및 리마인더' 권한이 꺼져 있어서 알람이 늦거나 안 울릴 수 있어요.", btn: "켜기", act: async () => { await ln.changeExactNotificationSetting(); } });
        }
        return setSt(null);
      }
      if (!("Notification" in window)) return setSt(null);
      if (Notification.permission === "denied")
        return setSt({ msg: "이 브라우저에서 알림이 차단돼 있어요. 주소창 왼쪽 아이콘 → 알림 → 허용으로 바꿔 주세요.", btn: "다시 확인", act: async () => {} });
      const sub = pushOK() ? await (await navigator.serviceWorker.getRegistration("/"))?.pushManager.getSubscription() : null;
      if (Notification.permission === "granted" && (sub || !pushOK())) return setSt(null);
      setSt({ msg: Notification.permission === "granted" ? "탭을 닫으면 알람이 오지 않아요." : "알림이 꺼져 있어서 알람이 화면에만 떠요.",
              btn: "알림 켜기", act: async () => { if (pushOK()) await enableWebPush(); else await Notification.requestPermission(); } });
    } catch { setSt(null); }
  }
  useEffect(() => {
    check();
    const on = () => check();
    window.addEventListener("alarm-perm-changed", on);
    document.addEventListener("visibilitychange", on);
    return () => { window.removeEventListener("alarm-perm-changed", on); document.removeEventListener("visibilitychange", on); };
  }, []);
  if (!st || hidden) return null;
  return (
    <div className="alarm-notice" role="status">
      <i className="dot" aria-hidden="true" />
      <span>{err || st.msg}</span>
      <button className="btn sm" onClick={async () => { setErr(""); try { await st.act(); } catch (e) { setErr(String(e?.message || e)); } check(); }}>{st.btn}</button>
      <button className="icon-btn x" aria-label="닫기" onClick={() => { sessionStorage.setItem("alarmNotice.hide", "1"); setHidden(true); }}>×</button>
    </div>
  );
}

function PushToggle({ onErr }) {
  const [st, setSt] = useState(() => (pushOK() ? "checking" : "no")); // no | checking | off | on | busy
  useEffect(() => {
    if (!pushOK()) return;
    navigator.serviceWorker.getRegistration("/")
      .then((reg) => reg?.pushManager.getSubscription())
      .then((sub) => {
        setSt(sub ? "on" : "off");
        if (sub) api("POST", "/api/push/subscribe", sub.toJSON()).catch(() => {}); // 서버가 구독을 잃었어도 다시 등록
      })
      .catch(() => setSt("off"));
  }, []);
  async function turnOn() {
    setSt("busy"); onErr("");
    try {
      await enableWebPush();
      setSt("on");
    } catch (e) { onErr("알림 켜기 실패: " + (e?.message || e)); setSt("off"); }
  }
  async function turnOff() {
    setSt("busy");
    try {
      const sub = await (await navigator.serviceWorker.getRegistration("/"))?.pushManager.getSubscription();
      if (sub) { await api("POST", "/api/push/unsubscribe", { endpoint: sub.endpoint }).catch(() => {}); await sub.unsubscribe(); }
      setSt("off");
    } catch (e) { onErr("알림 끄기 실패: " + (e?.message || e)); setSt("on"); }
  }
  if (st === "no" || st === "checking") return null;
  if (st === "on") return <button className="btn ghost sm push-on" onClick={turnOff} title="탭을 닫아도 이 브라우저로 알람·일정 알림이 옵니다">브라우저 알림 켜짐 · 끄기</button>;
  return <button className="btn ghost sm" onClick={turnOn} disabled={st === "busy"} title="탭을 닫아도 이 브라우저로 알람·일정 알림을 받습니다 (노트북이 켜져 있을 때)">이 브라우저로 알림 받기</button>;
}

// ── 달력 (창·오른쪽 패널 공통). compact: 오른쪽 패널용 — 일정 추가 칸 없이 달력과 고른 날 일정만
function MonthView({ bump, compact, onErr }) {
  const today = ymd(new Date());
  const [month, setMonth] = useState(() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); });
  const [sel, setSel] = useState(today);
  const [events, setEvents] = useState([]);
  const [ev, setEv] = useState({ title: "", time: "", remind: "" });

  const gridStart = new Date(month.getFullYear(), month.getMonth(), 1 - month.getDay());
  const cells = Array.from({ length: 42 }, (_, i) => new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i));
  const gs = ymd(cells[0]), ge = ymd(cells[41]);
  const loadEvents = () => api("GET", `/api/events?start=${gs}&end=${ge}`).then((d) => setEvents(d.events)).catch((e) => onErr(e.message));
  useEffect(() => { loadEvents(); }, [gs, ge, bump]);
  const run = (p, after) => { onErr(""); p.then(after).catch((e) => onErr(e.message)); };

  const byDay = {};
  for (const e of events) { const k = e.start.slice(0, 10); (byDay[k] = byDay[k] || []).push(e); }
  const dayList = byDay[sel] || [];
  function addEvent() {
    if (!ev.title.trim()) return;
    const body = { title: ev.title.trim(), start: ev.time ? `${sel}T${ev.time}` : sel, all_day: !ev.time, remind_min: ev.remind === "" || !ev.time ? null : Number(ev.remind) };
    run(api("POST", "/api/events", body), () => { setEv({ title: "", time: "", remind: "" }); loadEvents(); });
  }
  return (
    <div className={compact ? "cal-compact" : ""}>
      <div className="cal-nav">
        <button className="icon-btn" aria-label="이전 달" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}>{Icon.sl}</button>
        <span>{month.getFullYear()}년 {month.getMonth() + 1}월</span>
        <button className="icon-btn" aria-label="다음 달" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}>{Icon.sr}</button>
        <button className="btn ghost sm" onClick={() => { const d = new Date(); setMonth(new Date(d.getFullYear(), d.getMonth(), 1)); setSel(today); }}>오늘</button>
      </div>
      <div className="cal-grid">
        {[...WD].map((w, i) => <div key={w} className={"cal-wd" + (i === 0 ? " sun" : i === 6 ? " sat" : "")}>{w}</div>)}
        {cells.map((d) => {
          const k = ymd(d), n = (byDay[k] || []).length;
          return (
            <button key={k} onClick={() => setSel(k)}
              className={"cal-cell" + (d.getMonth() !== month.getMonth() ? " out" : "") + (k === today ? " today" : "") + (k === sel ? " sel" : "") + (d.getDay() === 0 ? " sun" : d.getDay() === 6 ? " sat" : "")}>
              <span className="cal-num">{d.getDate()}</span>
              {n > 0 && <span className="cal-dots">{Array.from({ length: Math.min(n, 3) }, (_, j) => <i key={j} />)}</span>}
            </button>
          );
        })}
      </div>
      {compact ? <h4 className="rp-h">{sel === today ? "오늘 " : ""}{kDate(sel)}</h4> : <h3>{kDate(sel)}</h3>}
      <div className="mem-list">
        {dayList.map((e) => (
          <div key={e.id} className="mem cal-item">
            <b>{e.all_day ? "종일" : e.start.slice(11, 16)}</b>
            <span>{e.title}{e.remind_min != null && <small> · {e.remind_min}분 전 알림</small>}{e.note && !compact && <small> · {e.note}</small>}</span>
            <button className="icon-btn" title="지우기" aria-label="일정 지우기" onClick={() => run(api("DELETE", `/api/events/${e.id}`), loadEvents)}>{Icon.x}</button>
          </div>
        ))}
        {!dayList.length && <div className="hint">이 날 일정이 없습니다</div>}
      </div>
      {!compact && (
        <div className="cal-form">
          <input className="ins" placeholder="새 일정 제목" value={ev.title} onChange={(e) => setEv({ ...ev, title: e.target.value })}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) addEvent(); }} />
          <div className="cal-form-row">
            <input className="ins" type="time" value={ev.time} onChange={(e) => setEv({ ...ev, time: e.target.value })} title="비우면 하루 종일" />
            <select className="ins" value={ev.remind} onChange={(e) => setEv({ ...ev, remind: e.target.value })} disabled={!ev.time}>
              <option value="">알림 없음</option>
              <option value="0">정각</option>
              <option value="10">10분 전</option>
              <option value="30">30분 전</option>
              <option value="60">1시간 전</option>
              <option value="1440">하루 전</option>
            </select>
            <button className="btn" onClick={addEvent} disabled={!ev.title.trim()}>추가</button>
          </div>
        </div>
      )}
    </div>
  );
}

// ── 할 일 (창·오른쪽 패널 공통)
// 마감 글자: 오늘 18:00 · 내일 · 12월 3일(수). late: 지남 (시각 없는 마감은 그날이 지나야 지남)
function dueInfo(due) {
  if (!due) return null;
  const now = new Date(), today = ymd(now);
  const tm = new Date(now); tm.setDate(tm.getDate() + 1);
  const day = due.slice(0, 10), time = due.length > 10 ? due.slice(11, 16) : "";
  const label = (day === today ? "오늘" : day === ymd(tm) ? "내일" : kDate(day)) + (time ? " " + time : "");
  const late = time ? new Date(due) < now : day < today;
  return { label, late };
}

function TodoList({ bump, compact, onErr }) {
  const [todos, setTodos] = useState([]);
  const [f, setF] = useState({ title: "", date: "", time: "" });
  const [showDone, setShowDone] = useState(false);
  const load = () => api("GET", "/api/todos").then((d) => setTodos(d.todos)).catch((e) => onErr(e.message));
  useEffect(() => { load(); }, [bump]);
  const run = (p) => { onErr(""); p.then(load).catch((e) => onErr(e.message)); };

  const open = todos.filter((t) => !t.done), done = todos.filter((t) => t.done);
  function add() {
    const title = f.title.trim();
    if (!title) return;
    const date = f.date || (f.time ? ymd(new Date()) : "");
    const due = date ? (f.time ? `${date}T${f.time}` : date) : null;
    run(api("POST", "/api/todos", { title, due }).then(() => setF({ title: "", date: "", time: "" })));
  }
  const item = (t) => {
    const d = !t.done && dueInfo(t.due);
    return (
      <div key={t.id} className={"todo" + (t.done ? " done" : "")}>
        <label className="todo-check" title={t.done ? "다시 할 일로" : "완료"}>
          <input type="checkbox" checked={t.done} onChange={() => run(api("PATCH", `/api/todos/${t.id}`, { done: !t.done }))} />
          <i aria-hidden="true">{sv(<path d="M5.5 10.5l3 3 6-6.5" />, 12, 2.2)}</i>
        </label>
        <span className="todo-text">
          <span className="todo-title">{t.title}</span>
          {d && <small className={"todo-due" + (d.late ? " late" : "")}>{d.label}{d.late ? " · 지남" : ""}{t.due.length > 10 && t.remind ? " 🔔" : ""}</small>}
        </span>
        <button className="icon-btn todo-del" title="지우기" aria-label="할 일 지우기" onClick={() => run(api("DELETE", `/api/todos/${t.id}`))}>{Icon.x}</button>
      </div>
    );
  };
  return (
    <div className={"todos" + (compact ? " compact" : "")}>
      <div className="cal-form todo-form">
        <input className="ins" placeholder="할 일 추가" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} enterKeyHint="done"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) add(); }} />
        {(f.title || f.date || f.time || !compact) && (
          <div className="cal-form-row">
            <input className="ins" type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} title="마감 날짜 (선택)" aria-label="마감 날짜" />
            <input className="ins" type="time" value={f.time} onChange={(e) => setF({ ...f, time: e.target.value })} title="마감 시각 (선택 — 넣으면 그 시각에 알림)" aria-label="마감 시각" />
            <button className="btn" onClick={add} disabled={!f.title.trim()}>추가</button>
          </div>
        )}
      </div>
      <div className="todo-list">
        {open.map(item)}
        {!open.length && <div className="hint">{done.length ? "다 끝냈어요 👏" : "할 일이 없습니다"}</div>}
      </div>
      {done.length > 0 && (
        <>
          <button className="todo-done-toggle" onClick={() => setShowDone(!showDone)} aria-expanded={showDone}>
            <span className={"chev" + (showDone ? " open" : "")}>{Icon.sr}</span>완료 {done.length}개
          </button>
          {showDone && <div className="todo-list">{done.map(item)}</div>}
        </>
      )}
    </div>
  );
}

// ── 알람 목록 + 새 알람 (창 안)
function AlarmTab({ bump, onErr }) {
  const today = ymd(new Date());
  const [alarms, setAlarms] = useState([]);
  const [al, setAl] = useState({ time: "07:00", label: "", repeat: "none", days: [] });
  const loadAlarms = () => api("GET", "/api/alarms").then((d) => setAlarms(d.alarms)).catch((e) => onErr(e.message));
  useEffect(() => { loadAlarms(); }, [bump]);
  const run = (p, after) => { onErr(""); p.then(after).catch((e) => onErr(e.message)); };
  function addAlarm() {
    if (!al.time) return;
    const now = new Date();
    let day = today;
    if (al.repeat === "none" && al.time <= hm(now)) { const t = new Date(now); t.setDate(t.getDate() + 1); day = ymd(t); } // 지난 시각이면 내일
    if (al.repeat === "weekly" && !al.days.length) { onErr("요일을 하나 이상 고르세요"); return; }
    run(api("POST", "/api/alarms", { time: `${day}T${al.time}`, label: al.label.trim(), repeat: al.repeat, days: al.days, enabled: true }),
      () => { setAl({ ...al, label: "" }); loadAlarms(); });
  }
  return (
    <>
      <div className="mem-list" style={{ marginTop: 12 }}>
        {alarms.map((a) => (
          <div key={a.id} className={"mem cal-item alarm" + (a.enabled ? "" : " off")}>
            <b className="al-time">{a.time.slice(11, 16)}</b>
            <span>{a.label || "알람"}<small> · {a.repeat === "none" ? kDate(a.time) : repText(a)}</small></span>
            <label className="switch" title={a.enabled ? "끄기" : "켜기"}>
              <input type="checkbox" checked={a.enabled} onChange={() => run(api("PATCH", `/api/alarms/${a.id}`, { enabled: !a.enabled }), loadAlarms)} />
              <i />
            </label>
            <button className="icon-btn" title="지우기" onClick={() => run(api("DELETE", `/api/alarms/${a.id}`), loadAlarms)}>{Icon.x}</button>
          </div>
        ))}
        {!alarms.length && <div className="hint">맞춰 둔 알람이 없습니다</div>}
      </div>
      <h3>새 알람</h3>
      <div className="cal-form">
        <div className="cal-form-row">
          <input className="ins" type="time" value={al.time} onChange={(e) => setAl({ ...al, time: e.target.value })} />
          <input className="ins" placeholder="이름 (선택)" value={al.label} onChange={(e) => setAl({ ...al, label: e.target.value })} />
        </div>
        <div className="cal-form-row">
          <select className="ins" value={al.repeat} onChange={(e) => setAl({ ...al, repeat: e.target.value })}>
            <option value="none">한 번</option>
            <option value="daily">매일</option>
            <option value="weekdays">평일</option>
            <option value="weekly">요일 선택</option>
          </select>
          <button className="btn" onClick={addAlarm}>추가</button>
        </div>
        {al.repeat === "weekly" && (
          <div className="cal-days">
            {[...WD_MON].map((w, i) => (
              <button key={w} className={al.days.includes(i) ? "on" : ""}
                onClick={() => setAl({ ...al, days: al.days.includes(i) ? al.days.filter((x) => x !== i) : [...al.days, i].sort() })}>{w}</button>
            ))}
          </div>
        )}
      </div>
    </>
  );
}

// ── 가계부 (창 안): 달 넘기기, 합계, 분류별 막대, 날짜별 목록, 한 줄 입력 ("점심 9000" — 서버가 에이전트와 같은 코드로 읽음)
const won = (n) => `${Number(n || 0).toLocaleString("ko-KR")}원`;
const LICON = { 식비: "🍚", 카페: "☕", 교통: "🚌", 쇼핑: "🛍️", 생활: "🧺", "주거·통신": "🏠", 의료: "💊", "문화·여가": "🎬", 기타: "📦", 월급: "💰", 용돈: "💵", 기타수입: "💵" };
function LedgerTab({ bump, onErr }) {
  const [month, setMonth] = useState(() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); });
  const [sum, setSum] = useState(null);
  const [entries, setEntries] = useState([]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const mk = `${month.getFullYear()}-${pad(month.getMonth() + 1)}`;
  const load = () => Promise.all([api("GET", `/api/ledger/summary?month=${mk}`), api("GET", `/api/ledger?month=${mk}`)])
    .then(([s, l]) => { setSum(s); setEntries(l.entries); }).catch((e) => onErr(e.message));
  useEffect(() => { load(); }, [mk, bump]);
  const run = (p) => { onErr(""); return p.then(load).catch((e) => onErr(e.message)); };
  function add() {
    const text = q.trim();
    if (!text || busy) return;
    setBusy(true);
    // 보고 있는 달이 이번 달이 아니고 글에 날짜 말이 없으면 그 달 1일로
    const now = new Date(), cur = month.getFullYear() === now.getFullYear() && month.getMonth() === now.getMonth();
    const body = cur || /어제|그제|그저께|일\s*전|\d+\s*월|\d+\/\d+/.test(text) ? { text } : { text, date: `${mk}-01` };
    run(api("POST", "/api/ledger", body).then(() => setQ(""))).finally(() => setBusy(false));
  }
  const byDay = [];
  for (const e of entries) { const last = byDay[byDay.length - 1]; if (last && last.day === e.date) last.items.push(e); else byDay.push({ day: e.date, items: [e] }); }
  const max = Math.max(1, ...(sum?.by_category || []).map((c) => c.amount));
  const go = (n) => setMonth(new Date(month.getFullYear(), month.getMonth() + n, 1));
  return (
    <div className="ledger">
      <div className="cal-nav">
        <button className="icon-btn" aria-label="이전 달" onClick={() => go(-1)}>{Icon.sl}</button>
        <span>{month.getFullYear()}년 {month.getMonth() + 1}월</span>
        <button className="icon-btn" aria-label="다음 달" onClick={() => go(1)}>{Icon.sr}</button>
        <button className="btn ghost sm" onClick={() => { const d = new Date(); setMonth(new Date(d.getFullYear(), d.getMonth(), 1)); }}>이번 달</button>
      </div>
      <div className="lg-totals">
        <div><small>지출</small><b>{won(sum?.expense)}</b></div>
        <div><small>수입</small><b>{won(sum?.income)}</b></div>
        <div><small>남은 돈</small><b className={(sum?.balance || 0) < 0 ? "neg" : ""}>{(sum?.balance || 0) < 0 ? "−" : ""}{won(Math.abs(sum?.balance || 0))}</b></div>
      </div>
      <div className="cal-form lg-form">
        <div className="cal-form-row">
          <input className="ins" placeholder="예: 점심 9000 · 어제 택시 1.5만 · 월급 300만" value={q} onChange={(e) => setQ(e.target.value)} enterKeyHint="done"
            onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) add(); }} />
          <button className="btn" onClick={add} disabled={!q.trim() || busy}>기록</button>
        </div>
      </div>
      {sum?.by_category?.length > 0 && (
        <div className="lg-bars">
          {sum.by_category.map((c) => (
            <div key={c.category} className="lg-bar">
              <span className="lg-cat">{LICON[c.category] || "📦"} {c.category}</span>
              <span className="lg-track"><i style={{ width: `${(c.amount / max) * 100}%` }} /></span>
              <span className="lg-amt">{won(c.amount)}</span>
            </div>
          ))}
        </div>
      )}
      <div className="lg-list">
        {byDay.map((g) => (
          <div key={g.day} className="lg-day">
            <h4 className="lg-day-h"><span>{kDate(g.day)}</span><small>{won(g.items.filter((e) => e.type === "expense").reduce((a, e) => a + e.amount, 0))}</small></h4>
            {g.items.map((e) => (
              <div key={e.id} className="lg-row">
                <span className="lg-ico" aria-hidden="true">{LICON[e.category] || "📦"}</span>
                <span className="lg-text"><span>{e.memo || e.category}</span><small>{e.category}</small></span>
                <b className={"lg-money" + (e.type === "income" ? " inc" : "")}>{e.type === "income" ? "+" : "−"}{won(e.amount)}</b>
                <button className="icon-btn" title="지우기" aria-label="기록 지우기" onClick={() => run(api("DELETE", `/api/ledger/${e.id}`))}>{Icon.x}</button>
              </div>
            ))}
          </div>
        ))}
        {!entries.length && <div className="hint">이 달 기록이 없습니다. 채팅에서 "점심 9000원 썼어" 라고 해도 돼요.</div>}
      </div>
    </div>
  );
}

// ── 가계부 요약 (오른쪽 상시 패널): 이번 달 지출·남은 돈, 많이 쓴 분류 3개, 최근 기록 4개, 한 줄 입력
function LedgerMini({ bump, onErr, onOpen }) {
  const [sum, setSum] = useState(null);
  const [entries, setEntries] = useState([]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const d = new Date(), mk = `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
  const load = () => Promise.all([api("GET", `/api/ledger/summary?month=${mk}`), api("GET", `/api/ledger?month=${mk}`)])
    .then(([s, l]) => { setSum(s); setEntries(l.entries); }).catch((e) => onErr(e.message));
  useEffect(() => { load(); }, [mk, bump]);
  function add() {
    const text = q.trim();
    if (!text || busy) return;
    setBusy(true); onErr("");
    api("POST", "/api/ledger", { text }).then(() => { setQ(""); return load(); }).catch((e) => onErr(e.message)).finally(() => setBusy(false));
  }
  const cats = (sum?.by_category || []).slice(0, 3);
  const max = Math.max(1, ...cats.map((c) => c.amount));
  const recent = [...entries].sort((a, b) => (b.date + (b.created || "")).localeCompare(a.date + (a.created || ""))).slice(0, 4);
  return (
    <div className="ledger lg-mini">
      <button className="lg-mini-totals" onClick={() => onOpen("ledger")} title="가계부 크게 보기">
        <div><small>{d.getMonth() + 1}월 지출</small><b>{won(sum?.expense)}</b></div>
        <div><small>남은 돈</small><b className={(sum?.balance || 0) < 0 ? "neg" : ""}>{(sum?.balance || 0) < 0 ? "−" : ""}{won(Math.abs(sum?.balance || 0))}</b></div>
      </button>
      <div className="cal-form-row lg-mini-form">
        <input className="ins" placeholder="점심 9000" value={q} onChange={(e) => setQ(e.target.value)} enterKeyHint="done"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) add(); }} />
        <button className="btn sm" onClick={add} disabled={!q.trim() || busy}>기록</button>
      </div>
      {cats.length > 0 && (
        <div className="lg-bars">
          {cats.map((c) => (
            <div key={c.category} className="lg-bar">
              <span className="lg-cat">{LICON[c.category] || "📦"} {c.category}</span>
              <span className="lg-track"><i style={{ width: `${(c.amount / max) * 100}%` }} /></span>
              <span className="lg-amt">{won(c.amount)}</span>
            </div>
          ))}
        </div>
      )}
      <div className="lg-list">
        {recent.map((e) => (
          <div key={e.id} className="lg-row">
            <span className="lg-ico" aria-hidden="true">{LICON[e.category] || "📦"}</span>
            <span className="lg-text"><span>{e.memo || e.category}</span><small>{kDate(e.date)}</small></span>
            <b className={"lg-money" + (e.type === "income" ? " inc" : "")}>{e.type === "income" ? "+" : "−"}{won(e.amount)}</b>
          </div>
        ))}
        {!entries.length && <div className="hint">이번 달 기록이 없어요. 채팅에서 "점심 9000원 썼어" 라고 해도 돼요.</div>}
      </div>
    </div>
  );
}

// ── 캘린더·할 일·알람·가계부 창 (tab: cal | todo | alarm | ledger)
export function CalendarPanel({ onClose, bump, tab: tab0 = "cal" }) {
  const [tab, setTab] = useState(["cal", "todo", "alarm", "ledger"].includes(tab0) ? tab0 : "cal");
  const [err, setErr] = useState("");
  const [perm, setPerm] = useState(() => ("Notification" in window ? Notification.permission : "unsupported"));
  const askPerm = () => Notification.requestPermission().then(setPerm);
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal cal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div className="cal-tabs">
            <button className={tab === "cal" ? "on" : ""} onClick={() => setTab("cal")}>{CalIcon}캘린더</button>
            <button className={tab === "todo" ? "on" : ""} onClick={() => setTab("todo")}>{TodoIcon}할 일</button>
            <button className={tab === "alarm" ? "on" : ""} onClick={() => setTab("alarm")}>{BellIcon}알람</button>
            <button className={tab === "ledger" ? "on" : ""} onClick={() => setTab("ledger")}>{WonIcon}가계부</button>
          </div>
          <button className="icon-btn" onClick={onClose} title="닫기">{Icon.x}</button>
        </div>
        {tab === "cal" && <MonthView bump={bump} onErr={setErr} />}
        {tab === "todo" && <div style={{ marginTop: 12 }}><TodoList bump={bump} onErr={setErr} /></div>}
        {tab === "alarm" && <AlarmTab bump={bump} onErr={setErr} />}
        {tab === "ledger" && <LedgerTab bump={bump} onErr={setErr} />}
        {err && <div className="err" style={{ marginTop: 10 }}>{err}</div>}
        <div className="modal-row bottom">
          <p className="hint">{capNative() ? "앱이 폰 알람으로 예약합니다 (7일 앞까지, 앱을 열 때마다 갱신)." : `알람·일정 알림·할 일 마감은 이 화면(웹)이 열려 있을 때 울립니다.${pushOK() ? " 탭을 닫아도 받으려면 \"이 브라우저로 알림 받기\"." : perm === "granted" ? " 브라우저 알림 켜짐." : ""}`}</p>
          <span className="cal-foot-btns">
            <button className="btn ghost sm" onClick={beep} title="소리가 나는지 확인 (휴대폰은 한 번 눌러 둬야 소리가 납니다)">소리 시험</button>
            {perm === "default" && !capNative() && !pushOK() && <button className="btn ghost sm" onClick={askPerm}>알림 허용</button>}
            <PushToggle onErr={setErr} />
          </span>
        </div>
      </div>
    </div>
  );
}

// ── 오른쪽 상시 패널: 작은 달력(고른 날 일정) + 할 일. onOpen(tab): 큰 창 열기, onClose: 접기(중간 폭)·시트 닫기(휴대폰)
export function SidePanel({ bump, onOpen, onClose }) {
  const [err, setErr] = useState("");
  return (
    <aside className="rpanel" aria-label="캘린더, 할 일, 가계부">
      <div className="rp-head">
        <span className="rp-title">캘린더 · 할 일 · 가계부</span>
        <button className="icon-btn" onClick={() => onOpen("ledger")} title="가계부" aria-label="가계부 열기">{WonIcon}</button>
        <button className="icon-btn" onClick={() => onOpen("alarm")} title="알람" aria-label="알람 열기">{BellIcon}</button>
        <button className="icon-btn" onClick={() => onOpen("cal")} title="크게 보기 · 일정 추가" aria-label="크게 보기">{ExpandIcon}</button>
        <button className="icon-btn rp-close" onClick={onClose} title="닫기" aria-label="패널 닫기">{Icon.x}</button>
      </div>
      <div className="rp-body">
        <MonthView bump={bump} compact onErr={setErr} />
        <h4 className="rp-h rp-todo-h">{TodoIcon}할 일</h4>
        <TodoList bump={bump} compact onErr={setErr} />
        <h4 className="rp-h rp-todo-h">{WonIcon}가계부</h4>
        <LedgerMini bump={bump} onErr={setErr} onOpen={onOpen} />
        {err && <div className="err left">{err}</div>}
      </div>
    </aside>
  );
}
