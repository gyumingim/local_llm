// 캘린더·알람 창 + 알람 울리기 (웹 화면이 열려 있는 동안)
// 자료는 백엔드 /api/events · /api/alarms (data/calendar.json, 에이전트와 같은 파일)
import { useEffect, useRef, useState } from "react";
import { Icon, store } from "./lib.jsx";

const sv = (d, w = 18, sw = 1.6) => (
  <svg viewBox="0 0 20 20" width={w} height={w} fill="none" stroke="currentColor" strokeWidth={sw} strokeLinecap="round" strokeLinejoin="round">{d}</svg>
);
export const CalIcon = sv(<><rect x="3.5" y="4.5" width="13" height="12" rx="2" /><path d="M3.5 8.5h13M7 3v3M13 3v3" /></>, 17);
const BellIcon = sv(<path d="M6 13.5V9a4 4 0 0 1 8 0v4.5l1.5 1.5h-11zM8.5 17h3" />, 16);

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
  return r.json();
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
    let dead = false;
    async function tick() {
      const now = Date.now();
      let items = [];
      try { items = (await api("GET", "/api/alarms/upcoming?hours=1&past_min=10")).items || []; } catch { /* 백엔드가 잠깐 꺼져 있으면 다음에 */ }
      if (dead) return;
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
        const body = x.kind === "event" ? `${x.start ? x.start.slice(11, 16) + " " : ""}${x.label} (${x.remind_min}분 전 알림)` : `${(x.fire_at || "").slice(11, 16)} ${x.label}`;
        try {
          if ("Notification" in window && Notification.permission === "granted") new Notification(x.kind === "event" ? "일정 알림" : "⏰ 알람", { body, tag: x.key });
        } catch { /* 안드로이드 크롬은 서비스 워커 없이 알림을 못 띄움 — 화면 안 창으로만 */ }
      }
    }
    tick();
    const id = setInterval(tick, 15000);
    return () => { dead = true; clearInterval(id); };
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
  const snooze = () => {
    store.set(SNOOZE, [...store.get(SNOOZE, []), { ...x, key: `${x.key}~${Date.now()}`, at: Date.now() + 5 * 60000, snoozed: true }]);
    done();
  };
  return (
    <div className="modal-back ring-back">
      <div className="modal ring">
        <div className="ring-ico">{x.kind === "event" ? CalIcon : BellIcon}</div>
        <div className="ring-time">{x.kind === "event" && x.start ? x.start.slice(11, 16) : (x.fire_at || "").slice(11, 16)}</div>
        <div className="ring-label">{x.label}</div>
        {x.kind === "event" && <div className="hint">{x.remind_min}분 뒤 시작하는 일정</div>}
        {ring.length > 1 && <div className="hint">울리는 알람 {ring.length}개</div>}
        <div className="ring-btns">
          <button className="btn ghost" onClick={snooze}>5분 뒤 다시</button>
          <button className="btn" onClick={done}>끄기</button>
        </div>
      </div>
    </div>
  );
}

// ── 캘린더·알람 창
export function CalendarPanel({ onClose, bump }) {
  const today = ymd(new Date());
  const [tab, setTab] = useState("cal");
  const [month, setMonth] = useState(() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); });
  const [sel, setSel] = useState(today);
  const [events, setEvents] = useState([]);
  const [alarms, setAlarms] = useState([]);
  const [err, setErr] = useState("");
  const [ev, setEv] = useState({ title: "", time: "", remind: "" });
  const [al, setAl] = useState({ time: "07:00", label: "", repeat: "none", days: [] });
  const [perm, setPerm] = useState(() => ("Notification" in window ? Notification.permission : "unsupported"));

  const gridStart = new Date(month.getFullYear(), month.getMonth(), 1 - month.getDay());
  const cells = Array.from({ length: 42 }, (_, i) => new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i));
  const gs = ymd(cells[0]), ge = ymd(cells[41]);

  const loadEvents = () => api("GET", `/api/events?start=${gs}&end=${ge}`).then((d) => setEvents(d.events)).catch((e) => setErr(e.message));
  const loadAlarms = () => api("GET", "/api/alarms").then((d) => setAlarms(d.alarms)).catch((e) => setErr(e.message));
  useEffect(() => { loadEvents(); }, [gs, ge, bump]);
  useEffect(() => { loadAlarms(); }, [bump]);

  const run = (p, after) => { setErr(""); p.then(after).catch((e) => setErr(e.message)); };
  const byDay = {};
  for (const e of events) { const k = e.start.slice(0, 10); (byDay[k] = byDay[k] || []).push(e); }
  const dayList = byDay[sel] || [];

  function addEvent() {
    if (!ev.title.trim()) return;
    const body = { title: ev.title.trim(), start: ev.time ? `${sel}T${ev.time}` : sel, all_day: !ev.time, remind_min: ev.remind === "" || !ev.time ? null : Number(ev.remind) };
    run(api("POST", "/api/events", body), () => { setEv({ title: "", time: "", remind: "" }); loadEvents(); });
  }
  function addAlarm() {
    if (!al.time) return;
    const now = new Date();
    let day = today;
    if (al.repeat === "none" && al.time <= hm(now)) { const t = new Date(now); t.setDate(t.getDate() + 1); day = ymd(t); } // 지난 시각이면 내일
    if (al.repeat === "weekly" && !al.days.length) { setErr("요일을 하나 이상 고르세요"); return; }
    run(api("POST", "/api/alarms", { time: `${day}T${al.time}`, label: al.label.trim(), repeat: al.repeat, days: al.days, enabled: true }),
      () => { setAl({ ...al, label: "" }); loadAlarms(); });
  }
  const askPerm = () => Notification.requestPermission().then(setPerm);

  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal cal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div className="cal-tabs">
            <button className={tab === "cal" ? "on" : ""} onClick={() => setTab("cal")}>{CalIcon}캘린더</button>
            <button className={tab === "alarm" ? "on" : ""} onClick={() => setTab("alarm")}>{BellIcon}알람</button>
          </div>
          <button className="icon-btn" onClick={onClose} title="닫기">{Icon.x}</button>
        </div>

        {tab === "cal" ? (
          <>
            <div className="cal-nav">
              <button className="icon-btn" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}>{Icon.sl}</button>
              <span>{month.getFullYear()}년 {month.getMonth() + 1}월</span>
              <button className="icon-btn" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}>{Icon.sr}</button>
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
            <h3>{kDate(sel)}</h3>
            <div className="mem-list">
              {dayList.map((e) => (
                <div key={e.id} className="mem cal-item">
                  <b>{e.all_day ? "하루 종일" : e.start.slice(11, 16)}</b>
                  <span>{e.title}{e.remind_min != null && <small> · {e.remind_min}분 전 알림</small>}{e.note && <small> · {e.note}</small>}</span>
                  <button className="icon-btn" title="지우기" onClick={() => run(api("DELETE", `/api/events/${e.id}`), loadEvents)}>{Icon.x}</button>
                </div>
              ))}
              {!dayList.length && <div className="hint">이 날 일정이 없습니다</div>}
            </div>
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
          </>
        ) : (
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
        )}

        {err && <div className="err" style={{ marginTop: 10 }}>{err}</div>}
        <div className="modal-row bottom">
          <p className="hint">알람·일정 알림은 이 화면(웹)이 열려 있을 때 울립니다.{perm === "granted" ? " 브라우저 알림 켜짐." : ""}</p>
          <span className="cal-foot-btns">
            <button className="btn ghost sm" onClick={beep} title="소리가 나는지 확인 (휴대폰은 한 번 눌러 둬야 소리가 납니다)">소리 시험</button>
            {perm === "default" && <button className="btn ghost sm" onClick={askPerm}>알림 허용</button>}
          </span>
        </div>
      </div>
    </div>
  );
}
