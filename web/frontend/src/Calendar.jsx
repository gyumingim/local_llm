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
const BS = () => window.Capacitor?.Plugins?.BisuSettings;  // 앱 1.2+ (알림·배터리 설정 화면 열기)
const CAPP = () => window.Capacitor?.Plugins?.App;
// 알림 id = kind+id+fire_at 의 31비트 해시 (같은 알람은 늘 같은 id → 다시 예약해도 겹치지 않음)
function nid(s) { let h = 0; for (let i = 0; i < s.length; i++) h = (Math.imul(h, 31) + s.charCodeAt(i)) | 0; return (h & 0x7fffffff) || 2; }
const TEST_ID = 1;         // "알림 시험" (동기화가 지우지 않음)
const NATIVE_HOURS = 168;  // 7일 앞까지 예약 (안드로이드 예약 한도 ~500 — 넉넉함)
const NATIVE_MAX = 300;

// ── 폰 알림 방식 (설정). 안드로이드 채널은 만든 뒤 소리·진동을 못 바꾸므로 방식마다 채널을 따로 만들고 골라 씀
export const ALERT_MODES = [["sv", "소리+진동"], ["vib", "진동만"], ["silent", "무음 (알림만)"]];
const MODE_KEY = "phone.alertMode";
export const alertMode = () => { const m = store.get(MODE_KEY, "sv"); return ALERT_MODES.some(([k]) => k === m) ? m : "sv"; };
const CH = { sv: "sound_vib", vib: "vib", silent: "silent" };
// 알람은 최대 중요도(화면 위에 팝업), 일정·할 일은 높음
const chId = (kind, mode = alertMode()) => `${kind === "alarm" ? "alarm" : "remind"}_${CH[mode] || CH.sv}`;
let chReady = null;
function ensureChannels(ln) {
  if (!chReady) chReady = (async () => {
    try { await ln.deleteChannel({ id: "alarms" }); } catch { /* 옛 채널 (1.1) */ }
    for (const [grp, imp, nm] of [["alarm", 5, "알람"], ["remind", 4, "일정·할 일"]])
      for (const [m, lab] of ALERT_MODES) {
        try {
          await ln.createChannel({
            id: `${grp}_${CH[m]}`, name: `${nm} — ${lab}`, description: `비서 ${nm} 알림 (${lab})`,
            importance: imp, visibility: 1, vibration: m !== "silent",
            ...(m === "sv" ? {} : { sound: "silence.wav" }),  // 소리 없음 = 앱에 든 무음 파일 (지정 안 하면 기본 소리가 남)
          });
        } catch { /* 이미 있음 */ }
      }
  })();
  return chReady;
}

// 폰 알림 상태 (설정 창에 보여 줌)
const nstat = { at: 0, count: 0, err: "" };
const setNstat = (o) => { Object.assign(nstat, o); window.dispatchEvent(new Event("native-alarm-status")); };
const permOK = (p) => p?.display === "granted";

// 설정 창의 "알림 시험": 5초 뒤 지금 고른 방식으로 알림 (앱 안이면 폰 알림, 웹이면 이 화면)
export async function testAlert() {
  const mode = alertMode();
  if (!capNative()) {
    if ("Notification" in window && Notification.permission === "default") await Notification.requestPermission().catch(() => {});
    setTimeout(() => {
      buzz(mode);
      try { if ("Notification" in window && Notification.permission === "granted") new Notification("⏰ 알림 시험", { body: "5초 전에 누른 시험 알림이에요", silent: mode !== "sv" }); } catch { /* 안드로이드 크롬 */ }
    }, 5000);
    return "5초 뒤 이 화면에서 울려요 (폰 앱에서는 폰 알림으로 옵니다)";
  }
  const ln = LN();
  if (!ln) throw new Error("알림 기능을 찾지 못했어요 — 앱을 새로 받아 설치해 주세요.");
  await ensureChannels(ln);
  let p = await ln.checkPermissions();
  if (!permOK(p)) p = await ln.requestPermissions();
  if (!permOK(p)) throw new Error("폰 알림 권한이 꺼져 있어요. 아래 '알림 권한 → 켜기' 를 눌러 허용해 주세요.");
  const r = await ln.schedule({ notifications: [{
    id: TEST_ID, title: "⏰ 알림 시험", body: `${ALERT_MODES.find(([k]) => k === mode)[1]} — 이 알림이 보이면 정상이에요`,
    schedule: { at: new Date(Date.now() + 5000), allowWhileIdle: true }, channelId: chId("alarm", mode), extra: { kind: "test" },
  }] });
  return r?.warning ? "5초 뒤 알림 (정확한 알람 권한이 꺼져 있어 조금 늦을 수 있어요)" : "5초 뒤 폰 알림이 와요 — 앱을 내려도 됩니다";
}

// ── 아침 알림 (매일 정해진 시각에 오늘 일정·할 일). 설정은 이 기기 localStorage (폰 알림 방식과 같음)
const BRIEF_KEY = "phone.briefing";            // {on, time:"HH:MM"}
const BRIEF_IDS = [11, 12, 13];                // 다음 3번 (오늘/내일/모레) — 동기화 때마다 내용을 새로 채움
const BRIEF_TEST_ID = 10;                      // "아침 알림 미리보기" (동기화가 지우지 않음)
const BRIEF_TITLE = "좋은 아침이에요 ☀️";
export const briefingCfg = () => {
  const c = store.get(BRIEF_KEY, {}) || {};
  return { on: c.on !== false, time: /^\d{2}:\d{2}$/.test(c.time || "") ? c.time : "07:30" };
};
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };

// 그날(day="YYYY-MM-DD") 아침 알림 글: 짧은 한 줄(body) + 펼친 글(largeBody)
function briefText(day, events, todos) {
  const evs = (events || []).filter((e) => (e.start || "").slice(0, 10) === day)
    .sort((a, b) => (a.all_day ? 0 : 1) - (b.all_day ? 0 : 1) || String(a.start).localeCompare(String(b.start)));
  const dated = (todos || []).filter((t) => !t.done && t.due && t.due.slice(0, 10) <= day)
    .sort((a, b) => String(a.due).localeCompare(String(b.due)));
  const undated = (todos || []).filter((t) => !t.done && !t.due);
  const tds = [...dated, ...undated];
  if (!evs.length && !tds.length) {
    const s = "오늘은 일정도 할 일도 없어요. 좋은 하루 보내세요!";
    return { body: s, largeBody: s };
  }
  const lines = [];
  if (evs.length) {
    lines.push(`📅 일정 ${evs.length}개`);
    evs.slice(0, 4).forEach((e) => lines.push(`· ${e.all_day ? "종일" : (e.start || "").slice(11, 16)} ${e.title}`));
    if (evs.length > 4) lines.push(`  외 ${evs.length - 4}개`);
  }
  if (tds.length) {
    lines.push(`✅ 할 일 ${tds.length}개`);
    tds.slice(0, 5).forEach((t) => {
      const d = t.due ? t.due.slice(0, 10) : "";
      const tag = !d ? "" : d < day ? " (지남)" : t.due.length > 10 ? ` (${t.due.slice(11, 16)}까지)` : " (오늘)";
      lines.push(`· ${t.title}${tag}`);
    });
    if (tds.length > 5) lines.push(`  외 ${tds.length - 5}개`);
  }
  const parts = [];
  if (evs.length) parts.push(`일정 ${evs.length}개`);
  if (tds.length) parts.push(`할 일 ${tds.length}개`);
  const first = evs[0] ? `${evs[0].all_day ? "" : (evs[0].start || "").slice(11, 16) + " "}${evs[0].title}` : tds[0].title;
  return { body: `${parts.join(" · ")} — ${first}`, largeBody: lines.join("\n") };
}

// 날짜들의 글을 한 번에 (일정은 기간으로, 할 일은 안 끝난 것만)
async function briefTexts(days) {
  const [er, tr] = await Promise.all([
    fetch(`/api/events?start=${days[0]}&end=${days[days.length - 1]}`),
    fetch("/api/todos?status=open"),
  ]);
  if (!er.ok || !tr.ok) throw new Error(`서버 응답 ${er.ok ? tr.status : er.status}`);
  const events = (await er.json()).events || [], todos = (await tr.json()).todos || [];
  return days.map((d) => briefText(d, events, todos));
}

// 다음 아침 알림 시각들 (오늘 시각이 지났으면 내일부터)
function briefTimes(n = BRIEF_IDS.length) {
  const [h, m] = briefingCfg().time.split(":").map(Number);
  const t = new Date(); t.setHours(h, m, 0, 0);
  const first = t.getTime() > Date.now() + 2000 ? t : addDays(t, 1);
  return Array.from({ length: n }, (_, i) => addDays(first, i));
}

// 설정 창의 "아침 알림 미리보기": 5초 뒤 오늘 내용으로
export async function briefingPreview() {
  const mode = alertMode();
  const [txt] = await briefTexts([ymd(new Date())]);
  if (!capNative()) {
    if ("Notification" in window && Notification.permission === "default") await Notification.requestPermission().catch(() => {});
    setTimeout(() => {
      buzz(mode);
      try { if ("Notification" in window && Notification.permission === "granted") new Notification(BRIEF_TITLE, { body: txt.largeBody, silent: mode !== "sv" }); } catch { /* 안드로이드 크롬 */ }
    }, 5000);
    return "5초 뒤 이 화면에 아침 알림이 떠요";
  }
  const ln = LN();
  if (!ln) throw new Error("알림 기능을 찾지 못했어요 — 앱을 새로 받아 설치해 주세요.");
  await ensureChannels(ln);
  let p = await ln.checkPermissions();
  if (!permOK(p)) p = await ln.requestPermissions();
  if (!permOK(p)) throw new Error("폰 알림 권한이 꺼져 있어요. 아래 '알림 권한 → 켜기' 를 눌러 허용해 주세요.");
  await ln.schedule({ notifications: [{
    id: BRIEF_TEST_ID, title: BRIEF_TITLE, body: txt.body, largeBody: txt.largeBody,
    schedule: { at: new Date(Date.now() + 5000), allowWhileIdle: true }, channelId: chId("event", mode), extra: { kind: "test" },
  }] });
  return "5초 뒤 아침 알림이 와요 — 알림을 아래로 당기면 전체가 보여요";
}

// 웹(PC) 화면이 열려 있으면 하루 한 번 그 시각에 브라우저 알림 (앱 안에서는 NativeAlarms 가 예약)
function useWebBriefing() {
  useEffect(() => {
    if (capNative()) return undefined;
    const check = async () => {
      const c = briefingCfg();
      if (!c.on || !("Notification" in window) || Notification.permission !== "granted") return;
      const now = new Date(), day = ymd(now);
      const [h, m] = c.time.split(":").map(Number);
      const at = new Date(now); at.setHours(h, m, 0, 0);
      const late = now - at;
      if (late < 0 || late > 3 * 3600000 || store.get("brief.webDay", "") === day) return;  // 3시간 넘게 지났으면 건너뜀
      store.set("brief.webDay", day);
      try {
        const [txt] = await briefTexts([day]);
        buzz();
        new Notification(BRIEF_TITLE, { body: txt.largeBody, tag: `brief-${day}` });
      } catch { /* 서버가 꺼져 있으면 오늘은 건너뜀 */ }
    };
    check();
    const id = setInterval(check, 30000);
    return () => clearInterval(id);
  }, []);
}

// 앱 안에서만: 다가오는 알람·일정·할 일 마감을 폰의 로컬 알림(정확한 알람)으로 예약 → 앱을 닫아도·노트북이 꺼져도 울림
// 앱을 열 때·다시 볼 때·바뀔 때·5분마다 다시 맞춤 (앱을 한 번도 안 연 사이 PC 에서 만든 것은 다음에 열 때 예약됨)
export function NativeAlarms({ bump, onOpen }) {
  const [hint, setHint] = useState(false);  // 정확한 알람 권한 안내 (한 번만)
  const openRef = useRef(onOpen);
  openRef.current = onOpen;

  useEffect(() => {
    if (!capNative() || !LN()) return undefined;
    const ln = LN();
    let dead = false, busy = false, again = false;
    const handles = [];
    const listen = (pl, ev, fn) => { try { Promise.resolve(pl?.addListener?.(ev, fn)).then((h) => (dead ? h?.remove?.() : handles.push(h))).catch(() => {}); } catch { /* 무시 */ } };
    (async () => {
      await ensureChannels(ln);
      try {
        const p = await ln.checkPermissions();
        // 안드로이드 13+: 알림 권한을 물어봄 (거부해도 앱을 열 때마다 다시 — 영구 거부면 창이 안 뜨고 위 띠에서 설정을 엶)
        // display 가 "denied" 여도 물어봄: Capacitor 는 한 번 물은 뒤 권한이 초기화되면(쓰지 않는 앱 권한 자동 회수 등) 창이 뜰 수 있는데도 denied 라고 함.
        // 정말 영구 거부면 안드로이드가 창 없이 바로 거부로 돌려주므로 해가 없음 (에뮬레이터에서 확인)
        if (!permOK(p)) await ln.requestPermissions();
        window.dispatchEvent(new Event("alarm-perm-changed"));
      } catch { /* 무시 */ }
      try {
        if (ln.checkExactNotificationSetting) {
          const e = await ln.checkExactNotificationSetting();
          if (e?.exact_alarm && e.exact_alarm !== "granted" && !store.get("native.exactHint", false)) setHint(true);
        }
      } catch { /* 옛 안드로이드는 필요 없음 */ }
      listen(ln, "localNotificationActionPerformed", (a) => { if (a?.notification?.extra?.kind !== "test") openRef.current?.(); });
      // 배터리·권한 창은 앱 위에 반투명하게 떠서 visibilitychange 가 안 옴 → resume 때 설정 창·위 띠도 다시 확인
      listen(CAPP(), "resume", () => { sync(); window.dispatchEvent(new Event("alarm-perm-changed")); });
      listen(CAPP(), "appStateChange", (s) => { if (s?.isActive) sync(); });
      if (dead) return;
      window.__nativeAlarmSync = sync;  // 채널을 만든 뒤부터 bump·설정 변경으로 다시 예약
      sync();
    })();

    async function sync() {
      if (dead) return;
      if (busy) { again = true; return; }
      busy = true;
      try {
        await ensureChannels(ln);
        if (!permOK(await ln.checkPermissions())) throw new Error("폰 알림 권한이 꺼져 있어요");
        const r = await fetch(`/api/alarms/upcoming?hours=${NATIVE_HOURS}`);
        if (!r.ok) throw new Error(`서버 응답 ${r.status}`);
        const now = Date.now(), mode = alertMode();
        const items = ((await r.json()).items || []).filter((x) => x.epoch * 1000 > now + 2000).slice(0, NATIVE_MAX);
        const list = items.map((x) => ({
          id: nid(`${x.kind}:${x.id}@${x.fire_at}`),
          title: notifTitle(x),
          body: notifBody(x),
          schedule: { at: new Date(x.epoch * 1000), allowWhileIdle: true },
          channelId: chId(x.kind, mode),
          extra: { kind: x.kind, id: x.id },
        }));
        // 아침 알림: 다음 3번을 그날 내용으로 (못 가져오면 이미 예약된 것을 그대로 둠)
        let keepBrief = false;
        if (briefingCfg().on) {
          try {
            const times = briefTimes();
            const txts = await briefTexts(times.map(ymd));
            times.forEach((at, i) => list.push({
              id: BRIEF_IDS[i], title: BRIEF_TITLE, body: txts[i].body, largeBody: txts[i].largeBody,
              schedule: { at, allowWhileIdle: true }, channelId: chId("event", mode), extra: { kind: "briefing" },
            }));
          } catch { keepBrief = true; }
        }
        const want = new Set(list.map((n) => n.id));
        const keep = (id) => id === TEST_ID || id === BRIEF_TEST_ID || (keepBrief && BRIEF_IDS.includes(id));
        const pend = (await ln.getPending())?.notifications || [];
        const stale = pend.filter((n) => !keep(Number(n.id)) && !want.has(Number(n.id))).map((n) => ({ id: Number(n.id) }));
        if (stale.length) await ln.cancel({ notifications: stale });
        if (list.length) await ln.schedule({ notifications: list });  // 같은 id 는 덮어씀 (방식을 바꾸면 채널도 바뀜)
        setNstat({ at: Date.now(), count: list.length, err: "" });
      } catch (e) {
        // 노트북이 꺼져 있으면 이미 예약된 것을 그대로 둠
        setNstat({ err: String(e?.message || e) });
      }
      busy = false;
      if (again) { again = false; sync(); }
    }

    const onVis = () => { if (document.visibilityState === "visible") sync(); };
    document.addEventListener("visibilitychange", onVis);
    window.addEventListener("cal-changed", sync);
    const id = setInterval(sync, 5 * 60000);
    return () => {
      dead = true; if (window.__nativeAlarmSync === sync) delete window.__nativeAlarmSync;
      clearInterval(id); document.removeEventListener("visibilitychange", onVis); window.removeEventListener("cal-changed", sync);
      handles.forEach((h) => { try { h?.remove?.(); } catch { /* 무시 */ } });
    };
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

// ── 설정 창: 폰 알림 방식 + 알림 시험 + (앱 안) 권한·배터리 상태
export function PhoneAlertSettings() {
  const native = capNative();
  const [mode, setMode] = useState(alertMode);
  const [msg, setMsg] = useState("");
  const [st, setSt] = useState(null);  // {perm, exact, battery, ver}
  const [, tick] = useState(0);
  async function refresh() {
    if (!native) return;
    const ln = LN(), o = {};
    try { o.perm = permOK(await ln?.checkPermissions()); } catch { /* 무시 */ }
    try { if (ln?.checkExactNotificationSetting) o.exact = (await ln.checkExactNotificationSetting())?.exact_alarm !== "denied"; } catch { /* 무시 */ }
    try { if (BS()) o.battery = !!(await BS().batteryStatus())?.ignoring; } catch { /* 무시 */ }
    try { o.ver = (await CAPP()?.getInfo?.())?.version; } catch { /* 무시 */ }
    setSt(o);
  }
  useEffect(() => {
    refresh();
    const on = () => tick((n) => n + 1);
    const vis = () => { if (document.visibilityState === "visible") refresh(); };
    window.addEventListener("native-alarm-status", on);
    window.addEventListener("alarm-perm-changed", refresh);  // 앱 resume (배터리 허용 창을 닫은 뒤 등)
    document.addEventListener("visibilitychange", vis);
    return () => { window.removeEventListener("native-alarm-status", on); window.removeEventListener("alarm-perm-changed", refresh); document.removeEventListener("visibilitychange", vis); };
  }, []);
  const pick = (m) => { store.set(MODE_KEY, m); setMode(m); setMsg(""); window.__nativeAlarmSync?.(); };
  const test = async () => { setMsg("…"); try { setMsg(await testAlert()); } catch (e) { setMsg(String(e?.message || e)); } refresh(); };
  const [brief, setBrief] = useState(briefingCfg);
  const setB = (o) => { const c = { ...brief, ...o }; store.set(BRIEF_KEY, c); setBrief(c); window.__nativeAlarmSync?.(); };
  const preview = async () => { setMsg("…"); try { setMsg(await briefingPreview()); } catch (e) { setMsg(String(e?.message || e)); } };
  const act = (f) => async () => { try { await f(); } catch (e) { setMsg(String(e?.message || e)); } setTimeout(refresh, 800); };
  const row = (label, ok, btn, f) => (
    <div className="modal-row"><span className="hint">{label}: <b>{ok ? "켜짐" : "꺼짐"}</b></span>{!ok && btn && <button className="btn ghost sm" onClick={act(f)}>{btn}</button>}</div>
  );
  return (
    <>
      <h3>폰 알림 방식</h3>
      <p className="hint">{native ? "알람·일정·할 일 마감이 이 폰에서 울리는 방식입니다. 앱을 열 때마다 7일 앞까지 폰에 예약해 두므로 앱을 닫아도 울려요."
        : "폰 앱(비서)에서 적용됩니다. 이 화면이 열려 있을 때는 이 브라우저의 알람 소리·진동에도 적용돼요."}</p>
      <div className="modal-row">
        <div className="seg" role="radiogroup" aria-label="폰 알림 방식">
          {ALERT_MODES.map(([k, lab]) => <button key={k} role="radio" aria-checked={mode === k} className={mode === k ? "on" : ""} onClick={() => pick(k)}>{lab}</button>)}
        </div>
      </div>
      <div className="modal-row">
        <span className="hint">{msg}</span>
        <span className="row-btns">
          <button className="btn ghost sm" onClick={test}>알림 시험 (5초 뒤)</button>
          <button className="btn ghost sm" onClick={preview}>아침 알림 미리보기</button>
        </span>
      </div>
      <h3>아침 알림</h3>
      <p className="hint">매일 정한 시각에 "좋은 아침이에요 ☀️" 와 함께 오늘 일정·할 일을 알려 드려요. 소리·진동은 위 방식을 따릅니다.</p>
      <div className="modal-row">
        <label className="hint" style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span className="switch"><input type="checkbox" checked={brief.on} onChange={(e) => setB({ on: e.target.checked })} /><i /></span> 켜기
        </label>
        <input type="time" className="brief-time" value={brief.time} disabled={!brief.on}
          onChange={(e) => { if (/^\d{2}:\d{2}$/.test(e.target.value)) setB({ time: e.target.value }); }} />
      </div>
      {native && st && (
        <>
          {row("알림 권한", st.perm, "켜기", async () => { const p = await LN().requestPermissions(); if (!permOK(p)) { if (BS()) await BS().openNotificationSettings(); else throw new Error("설정 → 앱 → 비서 → 알림에서 켜 주세요"); } window.dispatchEvent(new Event("alarm-perm-changed")); })}
          {st.exact !== undefined && row("정확한 알람 (알람 및 리마인더)", st.exact, "켜기", () => LN().changeExactNotificationSetting())}
          {st.battery !== undefined && row("배터리 최적화 제외 (화면 꺼져도 제때)", st.battery, "제외하기", () => BS().openBatterySettings())}
          <p className="hint">
            {nstat.at ? `폰에 예약된 알림 ${nstat.count}개 · ${hm(new Date(nstat.at))} 동기화` : "아직 동기화 전"}
            {nstat.err ? ` · 문제: ${nstat.err}` : ""}
            {st.ver && !BS() ? ` · 앱 ${st.ver} — '앱 받기'로 새 앱(1.2)을 설치하면 진동만·무음과 배터리 설정이 제대로 동작해요` : ""}
          </p>
        </>
      )}
    </>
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
// 고른 방식대로 한 번 울림 (sv: 소리+진동, vib: 진동만, silent: 없음)
function buzz(mode = alertMode()) {
  if (mode === "sv") beep();
  if (mode !== "silent") { try { navigator.vibrate?.([300, 150, 300]); } catch { /* 무시 */ } }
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
  useWebBriefing();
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
    const go = () => buzz();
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
          return setSt({ msg: "폰 알림이 꺼져 있어서 알람이 울리지 않아요.", btn: "알림 켜기", act: async () => { const q = await ln.requestPermissions(); if (!permOK(q) && BS()) await BS().openNotificationSettings(); } });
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

// 지우기 버튼 — 손가락(폰)은 두 번 눌러야 지움: 처음 누르면 "지우기" 로 바뀌고 3초 뒤 원래대로. 마우스(PC)는 한 번
const coarse = () => window.matchMedia?.("(pointer: coarse)").matches;
function DelBtn({ label, onDel }) {
  const [arm, setArm] = useState(false);
  useEffect(() => { if (!arm) return; const t = setTimeout(() => setArm(false), 3000); return () => clearTimeout(t); }, [arm]);
  const click = () => { if (arm || !coarse()) { setArm(false); onDel(); } else setArm(true); };
  return (
    <button className={"icon-btn row-del" + (arm ? " arm" : "")} title={arm ? "한 번 더 누르면 지워요" : "지우기"}
      aria-label={arm ? `${label} — 한 번 더 누르면 지워요` : label} onClick={click}>{arm ? <span>지우기</span> : Icon.x}</button>
  );
}

// ── 달력 (창·오른쪽 패널 공통). compact: 오른쪽 패널용 — 달력과 고른 날 일정만
const kLong = (s) => { const d = new Date(s.slice(0, 10) + "T00:00"); return `${d.getMonth() + 1}월 ${d.getDate()}일 ${WD[d.getDay()]}요일`; };
const BellMini = sv(<path d="M6 13.5V9a4 4 0 0 1 8 0v4.5l1.5 1.5h-11zM8.5 17h3" />, 11, 1.8);

function MonthView({ bump, compact, onErr }) {
  const today = ymd(new Date());
  const [month, setMonth] = useState(() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); });
  const [sel, setSel] = useState(today);
  const [events, setEvents] = useState(null); // null: 아직 못 불러옴 (빈 목록과 구분)

  const gridStart = new Date(month.getFullYear(), month.getMonth(), 1 - month.getDay());
  const cells = Array.from({ length: 42 }, (_, i) => new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i));
  const gs = ymd(cells[0]), ge = ymd(cells[41]);
  const loadEvents = () => api("GET", `/api/events?start=${gs}&end=${ge}`).then((d) => setEvents(d.events)).catch((e) => onErr(e.message));
  useEffect(() => { loadEvents(); }, [gs, ge, bump]);
  const run = (p, after) => { onErr(""); p.then(after).catch((e) => onErr(e.message)); };

  const byDay = {};
  for (const e of events || []) { const k = e.start.slice(0, 10); (byDay[k] = byDay[k] || []).push(e); }
  const dayList = byDay[sel] || [];
  const isThisMonth = month.getFullYear() === new Date().getFullYear() && month.getMonth() === new Date().getMonth();
  const go = (n) => setMonth(new Date(month.getFullYear(), month.getMonth() + n, 1));
  return (
    <div className={"cal" + (compact ? " cal-compact" : "")}>
      <div className="cal-nav">
        <span className="cal-month">{month.getFullYear()}년 {month.getMonth() + 1}월</span>
        <button className={"cal-today" + (isThisMonth && sel === today ? " here" : "")} onClick={() => { const d = new Date(); setMonth(new Date(d.getFullYear(), d.getMonth(), 1)); setSel(today); }}>오늘</button>
        <button className="icon-btn cal-arrow" aria-label="이전 달" onClick={() => go(-1)}>{Icon.sl}</button>
        <button className="icon-btn cal-arrow" aria-label="다음 달" onClick={() => go(1)}>{Icon.sr}</button>
      </div>
      <div className="cal-grid" role="grid">
        {[...WD].map((w, i) => <div key={w} className={"cal-wd" + (i === 0 ? " sun" : i === 6 ? " sat" : "")}>{w}</div>)}
        {cells.map((d) => {
          const k = ymd(d), n = (byDay[k] || []).length;
          return (
            <button key={k} onClick={() => setSel(k)} aria-pressed={k === sel} aria-label={`${kDate(k)}${n ? `, 일정 ${n}개` : ""}`}
              className={"cal-cell" + (d.getMonth() !== month.getMonth() ? " out" : "") + (k === today ? " today" : "") + (k === sel ? " sel" : "") + (d.getDay() === 0 ? " sun" : d.getDay() === 6 ? " sat" : "")}>
              <span className="cal-num">{d.getDate()}</span>
              <span className="cal-dots" aria-hidden="true">{Array.from({ length: Math.min(n, 3) }, (_, j) => <i key={j} />)}</span>
            </button>
          );
        })}
      </div>
      <div className="sec-h day-h">
        <span>{sel === today ? "오늘" : kLong(sel)}{sel === today && <em>{kLong(sel)}</em>}</span>
        {dayList.length > 0 && <small>{dayList.length}</small>}
      </div>
      <div className="ev-list">
        {dayList.map((e) => (
          <div key={e.id} className="ev">
            <span className="ev-time">{e.all_day ? "종일" : e.start.slice(11, 16)}</span>
            <span className="ev-title">
              <span>{e.title}</span>
              {e.remind_min != null && <small className="ev-meta">{BellMini}{e.remind_min}분 전</small>}
              {e.note && !compact && <small className="ev-meta">{e.note}</small>}
            </span>
            <DelBtn label="일정 지우기" onDel={() => run(api("DELETE", `/api/events/${e.id}`), loadEvents)} />
          </div>
        ))}
        {events && !dayList.length && <div className="empty-line">일정 없음</div>}
      </div>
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
  return { label, late, today: day === today };
}
const reduceMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

function TodoList({ bump, compact, onErr }) {
  const [todos, setTodos] = useState(null);
  const [showDone, setShowDone] = useState(false);
  const [going, setGoing] = useState({}); // 체크 애니메이션이 끝날 때까지 잠깐 그 자리에 둠
  const load = () => api("GET", "/api/todos").then((d) => { setTodos(d.todos); setGoing({}); }).catch((e) => onErr(e.message));
  useEffect(() => { load(); }, [bump]);
  const run = (p) => { onErr(""); p.then(load).catch((e) => { setGoing({}); onErr(e.message); load(); }); };
  const toggle = (t) => {
    if (t.done) { setTodos((ts) => ts.map((x) => (x.id === t.id ? { ...x, done: false } : x))); return run(api("PATCH", `/api/todos/${t.id}`, { done: false })); }
    setGoing((g) => ({ ...g, [t.id]: true }));
    setTimeout(() => run(api("PATCH", `/api/todos/${t.id}`, { done: true })), reduceMotion() ? 0 : 560);
  };

  const open = (todos || []).filter((t) => !t.done), done = (todos || []).filter((t) => t.done);
  const item = (t) => {
    const g = !!going[t.id], checked = t.done || g;
    const d = !t.done && dueInfo(t.due);
    return (
      <div key={t.id} className={"todo" + (t.done ? " done" : "") + (g ? " going" : "")}>
        <label className="todo-check" title={t.done ? "다시 할 일로" : "완료"}>
          <input type="checkbox" checked={checked} disabled={g} onChange={() => toggle(t)} aria-label={`${t.title} ${t.done ? "다시 할 일로" : "완료"}`} />
          <i aria-hidden="true">{sv(<path d="M5.5 10.5l3 3 6-6.5" pathLength="1" />, 12, 2.2)}</i>
        </label>
        <span className="todo-title">{t.title}</span>
        {d && (
          <small className={"due" + (d.late ? " late" : d.today ? " today" : "")}>
            {t.due.length > 10 && t.remind && BellMini}{d.late ? "지남 · " : ""}{d.label}
          </small>
        )}
        <DelBtn label="할 일 지우기" onDel={() => run(api("DELETE", `/api/todos/${t.id}`))} />
      </div>
    );
  };
  return (
    <div className={"todos" + (compact ? " compact" : "")}>
      {open.length > 0 && <div className="todo-list">{open.map(item)}</div>}
      {todos && !open.length && (
        <div className="todo-empty">
          <Mascot still size={compact ? 34 : 44} />
          <div>
            <b>{done.length ? "오늘 할 일 끝" : "할 일이 없어요"}</b>
            <span>{done.length ? "다 끝냈어요. 수고했어요." : "채팅으로 말하면 여기 추가돼요."}</span>
          </div>
        </div>
      )}
      {done.length > 0 && (
        <>
          <button className="todo-done-toggle" onClick={() => setShowDone(!showDone)} aria-expanded={showDone}>
            <span className={"chev" + (showDone ? " open" : "")}>{Icon.sr}</span>완료 {done.length}
          </button>
          {showDone && <div className="todo-list">{done.map(item)}</div>}
        </>
      )}
    </div>
  );
}

// ── 알람 목록 (창 안). 알람은 채팅으로만 맞춤 — 켜고 끄기·지우기만
function AlarmTab({ bump, onErr }) {
  const [alarms, setAlarms] = useState(null);
  const loadAlarms = () => api("GET", "/api/alarms").then((d) => setAlarms(d.alarms)).catch((e) => onErr(e.message));
  useEffect(() => { loadAlarms(); }, [bump]);
  const run = (p, after) => { onErr(""); p.then(after).catch((e) => { onErr(e.message); loadAlarms(); }); };
  // 켜고 끄기는 바로 움직이고 (서버는 뒤에서), 실패하면 다시 불러와 되돌림
  const flip = (a) => { setAlarms((as) => as.map((x) => (x.id === a.id ? { ...x, enabled: !a.enabled } : x))); run(api("PATCH", `/api/alarms/${a.id}`, { enabled: !a.enabled }), loadAlarms); };
  return (
    <div className="al-list">
      {(alarms || []).map((a) => (
        <div key={a.id} className={"al" + (a.enabled ? "" : " off")}>
          <span className="al-time">{a.time.slice(11, 16)}</span>
          <span className="al-text"><span>{a.label || "알람"}</span><small>{a.repeat === "none" ? kDate(a.time) : repText(a)}</small></span>
          <DelBtn label="알람 지우기" onDel={() => run(api("DELETE", `/api/alarms/${a.id}`), loadAlarms)} />
          <label className="switch" title={a.enabled ? "끄기" : "켜기"}>
            <input type="checkbox" checked={a.enabled} aria-label={`${a.label || "알람"} ${a.enabled ? "끄기" : "켜기"}`} onChange={() => flip(a)} />
            <i />
          </label>
        </div>
      ))}
      {alarms && !alarms.length && <div className="empty-block">맞춰 둔 알람이 없어요. 채팅에서 "내일 7시에 깨워 줘" 라고 하면 돼요.</div>}
    </div>
  );
}

// ── 가계부: 금액은 ₩ + 고정폭 숫자, 분류는 글자 칩(흑백)
const won = (n) => `₩${Math.abs(Number(n || 0)).toLocaleString("ko-KR")}`;
const signed = (n) => (Number(n || 0) < 0 ? "−" : "") + won(n);
const catChar = (c) => (c || "기").replace(/^기타수입$/, "수").slice(0, 1);
const CatChip = ({ c, inc }) => <span className={"cat-chip" + (inc ? " inc" : "")} aria-hidden="true">{catChar(c)}</span>;

function CatBars({ cats, total }) {
  const max = Math.max(1, ...cats.map((c) => c.amount));
  return (
    <div className="lg-bars">
      {cats.map((c) => (
        <div key={c.category} className="lg-bar">
          <CatChip c={c.category} />
          <span className="lg-cat">{c.category}</span>
          {total > 0 && <span className="lg-pct">{Math.round((c.amount / total) * 100)}%</span>}
          <span className="lg-amt">{won(c.amount)}</span>
          <span className="lg-track"><i style={{ width: `${(c.amount / max) * 100}%` }} /></span>
        </div>
      ))}
    </div>
  );
}

function LedgerTab({ bump, onErr }) {
  const [month, setMonth] = useState(() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); });
  const [sum, setSum] = useState(null);
  const [entries, setEntries] = useState(null);
  const mk = `${month.getFullYear()}-${pad(month.getMonth() + 1)}`;
  const load = () => Promise.all([api("GET", `/api/ledger/summary?month=${mk}`), api("GET", `/api/ledger?month=${mk}`)])
    .then(([s, l]) => { setSum(s); setEntries(l.entries); }).catch((e) => onErr(e.message));
  useEffect(() => { load(); }, [mk, bump]);
  const run = (p) => { onErr(""); return p.then(load).catch((e) => onErr(e.message)); };
  const byDay = [];
  for (const e of entries || []) { const last = byDay[byDay.length - 1]; if (last && last.day === e.date) last.items.push(e); else byDay.push({ day: e.date, items: [e] }); }
  const go = (n) => setMonth(new Date(month.getFullYear(), month.getMonth() + n, 1));
  const bal = sum?.balance || 0;
  const now = new Date(), isThis = month.getFullYear() === now.getFullYear() && month.getMonth() === now.getMonth();
  return (
    <div className="ledger">
      <div className="cal-nav">
        <span className="cal-month">{month.getFullYear()}년 {month.getMonth() + 1}월</span>
        <button className={"cal-today" + (isThis ? " here" : "")} onClick={() => setMonth(new Date(now.getFullYear(), now.getMonth(), 1))}>이번 달</button>
        <button className="icon-btn cal-arrow" aria-label="이전 달" onClick={() => go(-1)}>{Icon.sl}</button>
        <button className="icon-btn cal-arrow" aria-label="다음 달" onClick={() => go(1)}>{Icon.sr}</button>
      </div>
      <div className="lg-totals">
        <div><small>지출</small><b>{won(sum?.expense)}</b></div>
        <div><small>수입</small><b>{won(sum?.income)}</b></div>
        <div><small>남은 돈</small><b className={bal < 0 ? "neg" : ""}>{signed(bal)}</b></div>
      </div>
      {sum?.by_category?.length > 0 && (
        <>
          <div className="sec-h"><span>분류별 지출</span></div>
          <CatBars cats={sum.by_category} total={sum.expense} />
        </>
      )}
      {entries?.length > 0 && <div className="sec-h"><span>내역</span><small>{entries.length}건</small></div>}
      <div className="lg-list">
        {byDay.map((g) => {
          const spent = g.items.filter((e) => e.type === "expense").reduce((a, e) => a + e.amount, 0);
          return (
            <div key={g.day} className="lg-day">
              <div className="lg-day-h"><span>{kDate(g.day)}</span>{spent > 0 && <small>−{won(spent)}</small>}</div>
              {g.items.map((e) => (
                <div key={e.id} className="lg-row">
                  <CatChip c={e.category} inc={e.type === "income"} />
                  <span className="lg-text"><span>{e.memo || e.category}</span>{e.memo && <small>{e.category}</small>}</span>
                  <b className={"lg-money" + (e.type === "income" ? " inc" : "")}>{e.type === "income" ? "+" : "−"}{won(e.amount)}</b>
                  <DelBtn label="기록 지우기" onDel={() => run(api("DELETE", `/api/ledger/${e.id}`))} />
                </div>
              ))}
            </div>
          );
        })}
        {entries && !entries.length && <div className="empty-block">이 달 기록이 없어요. 채팅에서 "점심 9000원 썼어" 라고 하면 돼요.</div>}
      </div>
    </div>
  );
}

// ── 가계부 요약 (오른쪽 상시 패널): 이번 달 지출·남은 돈, 많이 쓴 분류 3개, 최근 기록 3개
function LedgerMini({ bump, onErr, onOpen }) {
  const [sum, setSum] = useState(null);
  const [entries, setEntries] = useState(null);
  const d = new Date(), mk = `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
  const load = () => Promise.all([api("GET", `/api/ledger/summary?month=${mk}`), api("GET", `/api/ledger?month=${mk}`)])
    .then(([s, l]) => { setSum(s); setEntries(l.entries); }).catch((e) => onErr(e.message));
  useEffect(() => { load(); }, [mk, bump]);
  const cats = (sum?.by_category || []).slice(0, 3);
  const recent = [...(entries || [])].sort((a, b) => (b.date + (b.created || "")).localeCompare(a.date + (a.created || ""))).slice(0, 3);
  const bal = sum?.balance || 0;
  return (
    <div className="ledger lg-mini">
      <button className="lg-mini-totals" onClick={() => onOpen("ledger")} title="가계부 크게 보기">
        <span className="lg-mini-main"><small>{d.getMonth() + 1}월 지출</small><b>{won(sum?.expense)}</b></span>
        <span className="lg-mini-side"><small>남은 돈</small><b className={bal < 0 ? "neg" : ""}>{signed(bal)}</b></span>
      </button>
      {cats.length > 0 && <CatBars cats={cats} total={sum?.expense || 0} />}
      {recent.length > 0 && (
        <div className="lg-list">
          {recent.map((e) => (
            <div key={e.id} className="lg-row">
              <CatChip c={e.category} inc={e.type === "income"} />
              <span className="lg-text"><span>{e.memo || e.category}</span></span>
              <small className="lg-date">{Number(e.date.slice(5, 7))}.{Number(e.date.slice(8, 10))}</small>
              <b className={"lg-money" + (e.type === "income" ? " inc" : "")}>{e.type === "income" ? "+" : "−"}{won(e.amount)}</b>
            </div>
          ))}
        </div>
      )}
      {entries && !entries.length && <div className="empty-line">이번 달 기록이 없어요. "점심 9000원 썼어" 라고 말해 보세요.</div>}
    </div>
  );
}

// ── 캘린더·할 일·알람·가계부 창 (tab: cal | todo | alarm | ledger)
const TABS = [["cal", "캘린더", CalIcon], ["todo", "할 일", TodoIcon], ["alarm", "알람", BellIcon], ["ledger", "가계부", WonIcon]];
export function CalendarPanel({ onClose, bump, tab: tab0 = "cal" }) {
  const [tab, setTab] = useState(["cal", "todo", "alarm", "ledger"].includes(tab0) ? tab0 : "cal");
  const [err, setErr] = useState("");
  const [retry, setRetry] = useState(0);
  const b = `${bump}.${retry}`;
  const [perm, setPerm] = useState(() => ("Notification" in window ? Notification.permission : "unsupported"));
  const askPerm = () => Notification.requestPermission().then(setPerm);
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal cal-panel" data-tab={tab} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head cal-head">
          <div className="seg" role="tablist">
            {TABS.map(([k, n, ic]) => (
              <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{ic}<span>{n}</span></button>
            ))}
          </div>
          <button className="icon-btn" onClick={onClose} title="닫기" aria-label="닫기">{Icon.x}</button>
        </div>
        <div className="cal-body">
          {err && <LoadErr err={err} onRetry={() => { setErr(""); setRetry((n) => n + 1); }} />}
          {tab === "cal" && <MonthView bump={b} onErr={setErr} />}
          {tab === "todo" && <TodoList bump={b} onErr={setErr} />}
          {tab === "alarm" && <AlarmTab bump={b} onErr={setErr} />}
          {tab === "ledger" && <LedgerTab bump={b} onErr={setErr} />}
        </div>
        <div className="modal-row bottom cal-foot">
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

// ── 오른쪽 상시 패널: 작은 달력(고른 날 일정) + 할 일 + 가계부 요약. onOpen(tab): 큰 창 열기, onClose: 접기(중간 폭)·시트 닫기(휴대폰)
// 불러오기 실패 — 목록 맨 위에 (빈 목록으로 오해하지 않게) + 다시 시도
function LoadErr({ err, onRetry }) {
  return (
    <div className="load-err" role="alert">
      <span>{/fetch|network|Failed|연결/i.test(err) ? "불러오지 못했어요. 노트북 연결을 확인해 주세요." : err.slice(0, 140)}</span>
      <button className="btn ghost sm" onClick={onRetry}>다시 시도</button>
    </div>
  );
}

export function SidePanel({ bump, onOpen, onClose }) {
  const [err, setErr] = useState("");
  const [retry, setRetry] = useState(0);
  const b = `${bump}.${retry}`;
  return (
    <aside className="rpanel" aria-label="캘린더, 할 일, 가계부">
      <div className="rp-head">
        <span className="rp-title">캘린더 · 할 일 · 가계부</span>
        <button className="icon-btn" onClick={() => onOpen("alarm")} title="알람" aria-label="알람 열기">{BellIcon}</button>
        <button className="icon-btn" onClick={() => onOpen("cal")} title="크게 보기" aria-label="크게 보기">{ExpandIcon}</button>
        <button className="icon-btn rp-close" onClick={onClose} title="닫기" aria-label="패널 닫기">{Icon.x}</button>
      </div>
      <div className="rp-body">
        {err && <LoadErr err={err} onRetry={() => { setErr(""); setRetry((n) => n + 1); }} />}
        <section className="rp-sec">
          <MonthView bump={b} compact onErr={setErr} />
        </section>
        <section className="rp-sec">
          <button className="sec-h sec-link" onClick={() => onOpen("todo")}><span>할 일</span><i>{Icon.sr}</i></button>
          <TodoList bump={b} compact onErr={setErr} />
        </section>
        <section className="rp-sec">
          <button className="sec-h sec-link" onClick={() => onOpen("ledger")}><span>가계부</span><i>{Icon.sr}</i></button>
          <LedgerMini bump={b} onErr={setErr} onOpen={onOpen} />
        </section>
      </div>
    </aside>
  );
}
