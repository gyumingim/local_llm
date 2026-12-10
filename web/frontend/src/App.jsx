import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  ACCEPT, CopyButton, IMG_RE, Icon, VersionNav, artKind, baseName, cleanName, dlUrl, domainOf, extOf, fileUrl, fmtSec, fmtSize,
  newId, newVersion, readAsDataUrl, saveText, store, streamPost, switchVersion, toMarkdown,
} from "./lib.jsx";
import { Markdown } from "./render.jsx";
import ArtifactPanel from "./Artifact.jsx";
import { Lightbox, ProjectModal, Settings } from "./Modals.jsx";
import { AlarmNotice, AlarmRinger, CalIcon, CalendarPanel, NativeAlarms, SidePanel } from "./Calendar.jsx";
import { AnswerMascot, Mascot } from "./Mascot.jsx";

const STYLES = {
  "": { label: "기본 스타일", text: "" },
  concise: { label: "간결하게", text: "답은 핵심만 짧고 간결하게 써라." },
  explain: { label: "자세히 설명", text: "초보자도 이해하도록 단계별로 자세히, 예시를 들어 설명하라." },
  formal: { label: "격식체", text: "보고서처럼 격식 있는 문체(-습니다)로, 제목과 목록을 써서 정리하라." },
};
const LONG_PASTE = 2000; // 이보다 긴 붙여넣기는 첨부 파일로
const TOUCH = typeof window !== "undefined" && window.matchMedia?.("(pointer: coarse)").matches; // 폰: 엔터=줄바꿈, 전송은 버튼
const Speech = typeof window !== "undefined" && (window.SpeechRecognition || window.webkitSpeechRecognition);

function Elapsed({ start, end }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (end) return undefined;
    const id = setInterval(() => setNow(Date.now()), 100);
    return () => clearInterval(id);
  }, [end]);
  return <span className="elapsed">{fmtSec((end || now) - start)}</span>;
}

// 작업 과정 (접고 펼치기)
function WorkLog({ m, running }) {
  const [open, setOpen] = useState(false);
  if (!m.log) return null;
  const live = running && m.live;
  return (
    <div className={"worklog" + (open ? " open" : "")}>
      <button className="worklog-head" onClick={() => setOpen(!open)}>
        {running && !live ? <span className="spinner" /> : <span className="dot" />}
        <span className="worklog-title">
          {running && !live ? (m.action ? m.action.replace(/^\S+\s/, "") + " 중…" : "생각하는 중…") : "작업 과정"}
        </span>
        <span className="worklog-meta">{m.step ? `${m.step}단계` : ""}</span>
        <span className="chev">{Icon.chev}</span>
      </button>
      {open && <pre className="worklog-body">{m.log.trim()}</pre>}
    </div>
  );
}

// 모델이 지금 쓰는 글 (생각 토큰 + 중간 단계의 Thought·코드) — 작고 흐리게, 눌러서 펼치기. 실행 중에만 보임
function LiveThink({ m }) {
  const [open, setOpen] = useState(true);  // 기본으로 생각 전체를 펼쳐 보여 줌 (사용자 요청)
  const ref = useRef(null);
  const text = (m.think || "") + (m.think && m.draft ? "\n\n" : "") + (m.draft || "");
  useEffect(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight; }, [text, open]);
  if (!text.trim()) return null;
  const label = m.draft ? (m.action ? m.action.replace(/^\S+\s/, "") + " 준비 중…" : "작성 중…") : "생각 중…";
  return (
    <div className={"livethink" + (open ? " open" : "")}>
      <button className="livethink-head" onClick={() => setOpen(!open)}>
        <span>{label}</span><span className="chev">{Icon.chev}</span>
      </button>
      <pre ref={ref} className="livethink-body">{text.trim()}</pre>
    </div>
  );
}

// 실행될 코드가 있나 — 에이전트 extract_code·is_print_only 와 같게: 주석·빈 줄뿐인 블록, 고정 문장 print 뿐인 블록은 코드 아님
// (qwen3.5:9b 는 FINAL 앞에 "# 코드 없음" 같은 빈 블록을 자주 붙임 → 에이전트는 그 FINAL 을 답으로 받음)
const realCode = (t) => [...t.matchAll(/```(?:python)?\s*\n([\s\S]*?)```/g)].some((m) => m[1].split("\n").some((l) => {
  const x = l.trim();
  return x && !x.startsWith("#") && !/^print\(\s*(["'])[^"']*\1\s*\)$/.test(x);
}));

// 이번 단계 글(buf)에서 지금 답으로 보여 줄 부분 — 에이전트 규칙과 같게. null = 아직 모름(그대로 둠), "" = 답 아님
function liveAnswer(buf, direct) {
  if (direct) return buf.replace(/^\s*(FINAL:)?\s*/, "");
  const k = buf.indexOf("FINAL:");
  // 실행할 코드와 FINAL 을 같이 쓰면 에이전트가 그 FINAL 을 버리므로 보여 주지 않음
  if (k >= 0) return realCode(buf.slice(0, k)) ? "" : buf.slice(k + 6).replace(/^\s+/, "");
  // 'Thought:' 로 시작하지 않고 코드 블록도 없는 맨글 = 에이전트가 그대로 답으로 받음
  const s = buf.replace(/^\s+/, "");
  if (!s || (s.length < 8 && "thought:".startsWith(s.toLowerCase()))) return null;
  return /^thought:/i.test(s) || s.includes("```") ? "" : s;
}

// 출처 카드
function Sources({ items }) {
  const [all, setAll] = useState(false);
  if (!items?.length) return null;
  const shown = all ? items : items.slice(0, 4);
  return (
    <div className="sources">
      <div className="sources-label">출처 {items.length}</div>
      <div className="sources-grid">
        {shown.map((s, i) => (
          <a key={s.url} className="source" href={s.url} target="_blank" rel="noreferrer" title={s.url}>
            <span className="source-top"><span className="fav">{domainOf(s.url).slice(0, 1).toUpperCase()}</span>{domainOf(s.url)}<sup>{i + 1}</sup></span>
            <span className="source-title">{s.title || s.url}</span>
          </a>
        ))}
        {!all && items.length > 4 && <button className="source more" onClick={() => setAll(true)}>+{items.length - 4}개 더 보기</button>}
      </div>
    </div>
  );
}

// 👎 때 같이 보낼 작업 기록 — 도구 호출 줄(이름·인자)만 뽑고, 전체 기록은 앞·뒤를 잘라 4KB 안으로
const clientNow = () => { const d = new Date(); return `${d.toISOString()} (${d.toLocaleString("ko-KR")})`; };
function traceOf(log = "") {
  const calls = [];
  for (const line of log.split("\n")) {
    const t = line.trim();
    if (/^(?:[\w.]+\s*=\s*)?[a-z_][\w.]*\(.*\)?$/i.test(t) && !/^(print|if|for|while|return|len|str|int)\(/.test(t)) calls.push(t.slice(0, 150));
    if (calls.length >= 20) break;
  }
  const clean = log.replace(/\n{3,}/g, "\n\n").trim();
  const trace = clean.length > 4000 ? clean.slice(0, 1200) + "\n…(중략)…\n" + clean.slice(-2700) : clean;
  return { calls, trace };
}

const reduceMo = () => !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// 👎 다음 한 줄 의견 칸 (선택) — 채팅을 막지 않는 작은 칸
function FeedbackNote({ onDone }) {
  const [v, setV] = useState("");
  const ref = useRef(null);
  // 마지막 답 아래에 생기면 화면 밖일 수 있음 → 보이게 살짝 내림 (입력칸에 초점은 안 줌: 키보드가 갑자기 안 올라오게)
  useEffect(() => { ref.current?.scrollIntoView({ block: "nearest", behavior: reduceMo() ? "auto" : "smooth" }); }, []);
  return (
    <form ref={ref} className="fb-note" onSubmit={(e) => { e.preventDefault(); onDone(v); }}>
      <input value={v} onChange={(e) => setV(e.target.value)} placeholder="뭐가 틀렸어요? (선택)" maxLength={1000}
        enterKeyHint="send" aria-label="뭐가 틀렸어요? (선택)" />
      <div className="fb-btns">
        <button type="button" className="btn ghost" onClick={() => onDone("")}>건너뛰기</button>
        <button type="submit" className="btn" disabled={!v.trim()}>보내기</button>
      </div>
    </form>
  );
}

// 짧은 보여주기 명령: <대상> (좀)? (보여줘|열어줘|띄워줘|켜줘|보여|열어) + 끝 문장부호. 대상은 목적어 전체여야 함 ("내일 일정 보여줘" 는 AI 로)
const SHOW_TARGET = { 캘린더: "cal", 달력: "cal", 일정: "cal", 할일: "todo", 투두: "todo", 알람: "alarm", 가계부: "ledger", 지출: "ledger", 소비: "ledger", 기억: "memory" };
const SHOW_CMD = /^(캘린더|달력|일정|할\s?일|투두|알람|가계부|지출|소비|기억)\s*(?:좀\s*)?(?:보여줘|열어줘|띄워줘|켜줘|보여|열어)\s*[.!?~…]*$/;

export default function App({ account }) {
  // 앱을 처음 열 때만 한 번 들어오는 움직임 (App.css .intro) — 끝나면 클래스를 떼서 채팅 전환 때는 다시 안 함
  const [intro, setIntro] = useState(true);
  useEffect(() => { const t = setTimeout(() => setIntro(false), 1100); return () => clearTimeout(t); }, []);
  const [models, setModels] = useState([]);
  const [model, setModel] = useState(store.get("model", ""));
  const [convs, setConvs] = useState(() => store.get("convs", [])); // [{id, title, customTitle, pinned, projectId, msgs, updated}]
  const [cur, setCur] = useState(() => store.get("cur", null));
  const [msgs, setMsgs] = useState(() => store.get("convs", []).find((c) => c.id === store.get("cur", null))?.msgs || []);
  const [projects, setProjects] = useState(() => store.get("projects", [])); // [{id, name, instructions, files}]
  const [activeProject, setActiveProject] = useState(() => store.get("activeProject", ""));
  const [input, setInput] = useState("");
  const [pending, setPending] = useState([]); // 보내기 전 첨부 [{name, dataUrl, image, size, pasted}]
  const [drag, setDrag] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [box, setBox] = useState(null); // 사진 크게 보기 {list, i}
  const [art, setArt] = useState(null); // 오른쪽 결과물 창
  const [side, setSide] = useState(() => window.innerWidth > 900 && store.get("side", true)); // 폰: 늘 닫힌 채로 시작 (서랍이 화면을 덮지 않게)
  const [modal, setModal] = useState(null); // "settings" | {project}
  const [instructions, setInstructionsState] = useState(() => store.get("instructions", ""));
  const [style, setStyle] = useState(() => store.get("style", ""));
  const [edit, setEdit] = useState(null); // {i, text} 내 메시지 고치는 중
  const [q, setQ] = useState(""); // 대화 검색
  const [rename, setRename] = useState(null); // {id, text}
  const [delArm, setDelArm] = useState(null); // 폰: 대화 지우기 버튼을 한 번 누른 대화 id (한 번 더 누르면 지움)
  const delArmT = useRef(null);
  const [listening, setListening] = useState(false);
  const [cal, setCal] = useState(false); // 캘린더·할 일·알람 창: false | "cal" | "todo" | "alarm"
  // 오른쪽 상시 패널 (달력 + 할 일): 1100px 이상은 늘 보임, 768~1100 은 접기(rp, 기억), 768 미만은 전체 화면 시트(sheet)
  const [rp, setRpState] = useState(() => store.get("rightPanel.open", true));
  const setRp = (v) => { setRpState(v); store.set("rightPanel.open", v); };
  const [sheet, setSheet] = useState(false);
  const calButton = () => {
    const w = window.innerWidth;
    if (w < 768 || window.innerHeight < 500) setSheet(true); // 폰 (가로로 눕혀도) → 전체 화면 시트
    else if (w < 1100) setRp(!rp);
    else setCal("cal");
  };
  const [farUp, setFarUp] = useState(false); // 대화를 위로 많이 올려 읽는 중 → "맨 아래로" 버튼
  const [calBump, setCalBump] = useState(0); // 에이전트가 일정·알람을 바꾸면 +1 → 창·알람 목록 다시 읽음
  const abortRef = useRef(null);
  const runIdRef = useRef(null);
  const bottomRef = useRef(null);
  const fileRef = useRef(null);
  const taRef = useRef(null);
  const recRef = useRef(null);

  const setInstructions = (v) => { setInstructionsState(v); store.set("instructions", v); };
  const curConv = convs.find((c) => c.id === cur);
  const projectId = curConv ? curConv.projectId || "" : activeProject; // 지금 대화가 속한 프로젝트
  const project = projects.find((p) => p.id === projectId);

  useEffect(() => {
    fetch("/api/models")
      .then((r) => (r.ok ? r.json() : r.text().then((t) => Promise.reject(new Error(t)))))
      .then((d) => {
        setModels(d.models);
        if (!d.models.includes(model)) setModel(d.models[0] || "");
        if (!d.models.length) setErr("쓸 수 있는 모델이 없습니다 — setup.html 3단계(ollama create)를 확인하세요.");
      })
      .catch((e) => setErr("모델 목록을 못 불러옴: " + e.message));
  }, []);

  // effect 는 아무것도 return 하면 안 됨 → 중괄호 필수
  useEffect(() => { store.set("model", model); }, [model]);
  useEffect(() => { store.set("side", side); }, [side]);
  useEffect(() => { store.set("style", style); }, [style]);
  useEffect(() => { store.set("projects", projects); }, [projects]);
  useEffect(() => { store.set("activeProject", activeProject); }, [activeProject]);
  // 뒤로 가기 (Esc · 안드로이드 뒤로 버튼): 맨 위에 열린 것부터 하나씩 닫음. 닫을 것이 없으면 false
  // 큰 캘린더 창을 닫으면 아래 시트·패널도 새로 불러옴 (창에서 지우거나 바꾼 것 반영)
  const closeCal = () => { setCal(false); setCalBump((n) => n + 1); };
  const closeTopRef = useRef(() => false);
  closeTopRef.current = () => {
    if (box || modal) return false; // 사진 보기·설정 창은 자기 Esc 처리가 있음 (앱 뒤로 버튼은 아래에서 직접 닫음)
    if (cal) { closeCal(); return true; }
    if (art) { setArt(null); return true; }
    if (sheet) { setSheet(false); return true; }
    if (side && window.innerWidth <= 900) { setSide(false); return true; }
    return false;
  };
  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape" && !e.defaultPrevented) closeTopRef.current(); };
    window.addEventListener("keydown", onKey);
    // 안드로이드 앱: 뒤로 버튼 → 열린 창·시트·사이드바를 먼저 닫고, 없으면 기본 동작(뒤로/앱 내리기)
    let sub = null;
    const A = window.Capacitor?.isNativePlatform?.() && window.Capacitor?.Plugins?.App;
    if (A?.addListener) {
      try {
        sub = A.addListener("backButton", ({ canGoBack }) => {
          if (boxRef.current) { setBox(null); return; }
          if (modalRef.current) { setModal(null); return; }
          if (closeTopRef.current()) return;
          if (canGoBack) window.history.back(); else (A.minimizeApp || A.exitApp)?.call(A);
        });
      } catch { /* 옛 앱 */ }
    }
    return () => { window.removeEventListener("keydown", onKey); Promise.resolve(sub).then((h) => h?.remove?.()).catch(() => {}); };
  }, []);
  const boxRef = useRef(null); boxRef.current = box;
  const modalRef = useRef(null); modalRef.current = modal;
  const last = msgs[msgs.length - 1];
  // 글이 흘러나오는 동안: 사용자가 맨 아래를 보고 있었으면 따라 내려감 (위로 올려 읽는 중이면 그대로 둠)
  const stickRef = useRef(true);
  // 대화를 바꾸면 맨 아래로 바로 (긴 대화를 부드럽게 훑지 않음). 새 메시지·답이 끝날 때는 맨 아래를 보고 있었을 때만 내려감
  const prevCurRef = useRef({});
  useLayoutEffect(() => {
    const el = bottomRef.current?.parentElement;
    if (!el) return;
    if (prevCurRef.current !== cur) { prevCurRef.current = cur; el.scrollTop = el.scrollHeight; stickRef.current = true; return; }
    // 멀리 떨어져 있으면 바로 이동 (부드러운 스크롤 도중 onScroll 이 따라가기를 풀어 버리지 않게)
    const far = el.scrollHeight - el.scrollTop - el.clientHeight > 400;
    if (stickRef.current) bottomRef.current.scrollIntoView({ behavior: reduceMo() || far ? "auto" : "smooth", block: "end" });
  }, [msgs.length, last?.text, cur]);
  useLayoutEffect(() => {
    const el = bottomRef.current?.parentElement;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  }, [last?.live, last?.think, last?.draft]);
  useEffect(() => {
    const t = taRef.current;
    if (t) { t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 240) + "px"; }
  }, [input]);

  // 대화 저장 (실행 중엔 끝난 뒤 한 번만). 이름 바꾼 것·고정·프로젝트는 유지
  useEffect(() => {
    if (busy || !cur || !msgs.length) return;
    setConvs((cs) => {
      const old = cs.find((c) => c.id === cur);
      const auto = msgs.find((m) => m.role === "user")?.text.slice(0, 40) || "새 대화";
      const slim = msgs.map((m) => ({ ...m, live: undefined, think: undefined, draft: undefined, logMark: undefined, log: m.log?.slice(-20000) }));
      const conv = { ...old, id: cur, title: old?.customTitle ? old.title : auto, msgs: slim, updated: Date.now(), projectId: old ? old.projectId || "" : activeProject };
      const next = [conv, ...cs.filter((c) => c.id !== cur)].slice(0, 80);
      store.set("convs", next);
      return next;
    });
    store.set("cur", cur);
  }, [busy, msgs, cur]);

  const saveConvs = (fn) => setConvs((cs) => { const next = fn(cs); store.set("convs", next); return next; });
  const patchLast = (fn) => setMsgs((m) => { const c = m.slice(); c[c.length - 1] = fn({ ...c[c.length - 1] }); return c; });

  function newChat() {
    if (busy) return;
    setCur(null); setMsgs([]); setErr(""); setArt(null); store.set("cur", null);
    if (window.innerWidth <= 900) setSide(false);
    if (!window.matchMedia?.("(pointer: coarse)").matches) setTimeout(() => taRef.current?.focus(), 0); // 폰: 키보드가 갑자기 뜨지 않게
  }
  function openChat(c) {
    if (busy) return;
    setCur(c.id); setMsgs(c.msgs); setErr(""); setArt(null); store.set("cur", c.id);
    if (window.innerWidth <= 900) setSide(false);
  }
  function deleteChat(id) {
    saveConvs((cs) => cs.filter((c) => c.id !== id));
    if (id === cur) newChat();
  }
  function exportChat() {
    const title = curConv?.title || msgs.find((m) => m.role === "user")?.text.slice(0, 40) || "대화";
    saveText(toMarkdown(title, msgs), `${title.replace(/[\\/:*?"<>|]/g, "_").slice(0, 40)}.md`, "text/markdown;charset=utf-8");
  }

  async function addFiles(fileList) {
    const list = [...fileList];
    const ok = list.filter((f) => f.type.startsWith("image/") || ACCEPT.includes("." + extOf(f.name)));
    if (ok.length < list.length) setErr("올릴 수 없는 형식은 뺐습니다 (가능: 이미지, PDF, 한글, Word, 엑셀, 파워포인트, 텍스트, 코드)");
    if (!ok.length) return;
    const added = await Promise.all(ok.map(async (f) => ({
      name: f.name || "pasted.png", dataUrl: await readAsDataUrl(f), image: f.type.startsWith("image/"), size: f.size,
    })));
    setPending((p) => [...p, ...added]);
  }
  async function addPastedText(text) {
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const n = pending.filter((p) => p.pasted).length + 1;
    setPending((p) => [...p, { name: `붙여넣은_글${n > 1 ? "_" + n : ""}.txt`, dataUrl: "", image: false, size: blob.size, pasted: true, text }]);
    const dataUrl = await readAsDataUrl(blob);
    setPending((p) => p.map((x) => (x.text === text ? { ...x, dataUrl } : x)));
  }

  // 요청 하나 실행 — prefix 의 마지막은 이번에 답할 내 메시지. extra 는 새 답 메시지에 붙일 것(버전 정보)
  async function run(prefix, extra = {}) {
    const user = prefix[prefix.length - 1];
    stickRef.current = true; // 보내면 늘 맨 아래를 따라감
    setErr("");
    setBusy(true);
    if (!cur) setCur(newId());
    setMsgs([...prefix, { role: "assistant", text: "", log: "", start: Date.now(), ...extra }]);
    const ac = new AbortController();
    abortRef.current = ac;
    const ins = [instructions, project?.instructions, STYLES[style]?.text].filter((s) => s?.trim()).join("\n");
    try {
      let inObs = false;
      let stepBuf = "";   // 이번 단계에 모델이 쓴 글 — FINAL: 이 나오면 그 뒤를 답으로 실시간 표시
      let direct = false; // finalize 단계: 토큰이 곧바로 답
      const hist = prefix.slice(0, -1).slice(-6).map((m) => `${m.role === "user" ? "나" : "AI"}: ${(m.text || "").slice(0, 500)}`).join("\n");
      await streamPost("/api/agent", {
        model, task: user.text, history: hist, images: user.images || [], files: user.files || [], instructions: ins, knowledge: project?.files || [],
      }, (ev) => {
        if (ev.t === "run") { runIdRef.current = ev.id; patchLast((m) => ({ ...m, runId: ev.id })); }
        else if (ev.t === "step") {
          stepBuf = ""; direct = false;
          patchLast((m) => { const log = m.log + `\n\n── Step ${ev.n} ──\n`; return { ...m, step: ev.n, live: "", think: "", draft: "", action: "", log, logMark: log.length }; });
        }
        else if (ev.t === "finalizing") { stepBuf = ""; direct = true; patchLast((m) => ({ ...m, live: "", think: "", draft: "", logMark: m.log.length })); }
        else if (ev.t === "action") patchLast((m) => ({ ...m, action: ev.d }));
        // 코드가 final_answer(text) 로 답을 끝냄 → 다음 단계 없이 그 글이 답 (끝 이벤트의 RESULT 와 같은 글)
        else if (ev.t === "final") patchLast((m) => ({ ...m, live: ev.d, draft: "", think: "", ...(m.tta ? {} : { tta: Date.now() - m.start }) }));
        else if (ev.t === "think") patchLast((m) => ({ ...m, think: (m.think || "") + ev.d, ttft: m.ttft || Date.now() - m.start }));
        else if (ev.t === "tok") {
          stepBuf += ev.d;
          const live = liveAnswer(stepBuf, direct);
          patchLast((m) => ({
            ...m, log: m.log + ev.d, ttft: m.ttft || Date.now() - m.start,
            ...(live !== null ? { live, draft: live ? "" : stepBuf } : { draft: stepBuf }),
            ...(live && !m.tta ? { tta: Date.now() - m.start } : {}),
          }));
        }
        else if (ev.t === "gen_reset") {
          // 모델 호출이 도중에 끊김 → 에이전트가 다시 부름. 이번 시도에서 받은 글은 지움
          stepBuf = "";
          patchLast((m) => ({ ...m, live: "", think: "", draft: "", log: (m.log || "").slice(0, m.logMark ?? m.log.length) + "(모델 호출이 끊겨 다시 시도…)\n" }));
        }
        else if (ev.t === "line") {
          // [Observation] 은 여러 줄로 올 수 있음 → 다음 "--- Step" 줄 전까지 이어지는 줄도 로그에 붙임
          if (ev.d.startsWith("[Observation]")) inObs = true;
          else if (ev.d.startsWith("--- Step") || ev.d.startsWith("FINAL:") || ev.d.startsWith("=== RESULT")) inObs = false;
          if (inObs) patchLast((m) => ({ ...m, log: m.log + "\n" + ev.d }));
        }
        else if (ev.t === "sources")
          patchLast((m) => {
            const have = new Set((m.sources || []).map((s) => s.url));
            return { ...m, sources: [...(m.sources || []), ...ev.items.filter((s) => s.url && !have.has(s.url) && have.add(s.url))] };
          });
        else if (ev.t === "caption") patchLast((m) => ({ ...m, captions: { ...(m.captions || {}), [ev.path]: { text: ev.text, source: ev.source } } }));
        else if (ev.t === "calendar") setCalBump((n) => n + 1);
        else if (ev.t === "memory") patchLast((m) => ({ ...m, memory: [...(m.memory || []), ev.text] }));
        else if (ev.t === "files") {
          const files = ev.files.filter((f) => !f.path.startsWith("uploads/")); // 올린 첨부는 다시 안 보여 줌
          patchLast((m) => ({ ...m, files }));
          // 보이는 결과물(HTML·SVG·도표·React·문서)은 바로 오른쪽 창에
          const vis = files.find((f) => ["html", "svg", "mermaid", "react", "doc"].includes(artKind(f.path)));
          if (vis) setArt({ kind: artKind(vis.path), title: baseName(vis.path), path: vis.path, code: artKind(vis.path) === "doc" ? null : vis.content });
        }
        else if (ev.t === "end")
          patchLast((m) => ({ ...m, live: "", think: "", draft: "", stopped: !(ev.final || m.live), text: ev.final || m.live || "작업이 도중에 멈췄습니다. 작업 과정을 확인하고 \"이어서 해줘\"라고 해 보세요." }));
      }, ac.signal);
    } catch (e) {
      if (e.name !== "AbortError") setErr(e.message);
      else patchLast((m) => ({ ...m, text: m.text || m.live || "(중단됨)", stopped: true, live: "", think: "", draft: "" }));
    } finally {
      patchLast((m) => (m.role === "assistant" && !m.end ? { ...m, end: Date.now() } : m));
      setBusy(false);
      abortRef.current = null;
      runIdRef.current = null;
    }
  }

  // 짧은 "보여줘" 명령 (예: "달력 보여줘", "할 일 좀 열어줘") → AI 를 부르지 않고 해당 창을 바로 엶. 첨부가 있으면 그냥 AI 로
  function showCommand(text) {
    const m = SHOW_CMD.exec(text);
    if (!m) return false;
    const w = m[1].replace(/\s+/g, "");
    if (w === "기억") setModal("settings"); // 기억 목록은 설정 창 안에 있음
    else setCal(SHOW_TARGET[w]); // 큰 창 (폰 폭에서는 전체 화면)
    setSheet(false);
    if (window.innerWidth <= 900) setSide(false);
    return true;
  }
  async function send() {
    if (!pending.length && !busy && showCommand(input.trim())) { setInput(""); return; }
    const allImg = pending.length && pending.every((p) => p.image);
    const text = input.trim() || (pending.length ? (allImg ? "첨부한 이미지를 보고 설명해줘" : "첨부한 파일을 읽고 내용을 요약해줘") : "");
    if (!text || busy || !model) return;
    const images = [], files = [];
    try {
      for (const p of pending) { // 첨부를 먼저 workspace/uploads 에 올림
        const r = await fetch("/api/upload", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: p.name, data: p.dataUrl }) });
        if (!r.ok) throw new Error("첨부 올리기 실패: " + (await r.text()));
        const d = await r.json();
        (d.image ? images : files).push(d.path);
      }
    } catch (e) { setErr(e.message); return; }
    setInput("");
    setPending([]);
    run([...msgs, { role: "user", text, images, files }]);
  }
  // 다시 생성 — 지금 답은 이전 버전으로 남김 (< 1/2 >)
  function regenerate(i) {
    if (busy || msgs[i - 1]?.role !== "user") return;
    run(msgs.slice(0, i), newVersion(msgs, i));
  }
  // 고쳐 보내기 — 원래 질문과 그 뒤 대화는 이전 버전으로 남김
  function saveEdit() {
    const { i, text } = edit;
    setEdit(null);
    if (!text.trim() || busy || text.trim() === msgs[i].text) return;
    const u = msgs[i];
    run([...msgs.slice(0, i), { role: "user", text: text.trim(), images: u.images || [], files: u.files || [], ...newVersion(msgs, i) }]);
  }
  const switchTo = (i, k) => { if (!busy) { setMsgs((list) => switchVersion(list, i, k)); setArt(null); } };

  // 답 평가 — 👎 는 나중에 고칠 수 있게 질문·답·작업 기록(도구 호출)·실행 id·시각을 같이 보냄
  const postFeedback = (body) => fetch("/api/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).catch(() => {});
  function rate(i, v) {
    const m = msgs[i];
    const rating = m.rating === v ? 0 : v;
    const fid = rating === -1 ? newId() : null;
    setMsgs((list) => list.map((x, j) => (j === i ? { ...x, rating, fbAsk: rating === -1, fbId: fid } : x)));
    if (!rating) return;
    postFeedback({
      rating, task: msgs[i - 1]?.text || "", answer: m.text || "", model,
      ...(rating === -1 ? { fid, run_id: m.runId || "", steps: m.step || 0, ...traceOf(m.log), client_at: clientNow() } : {}),
    });
  }
  function sendFbNote(i, note) {
    const m = msgs[i];
    setMsgs((list) => list.map((x, j) => (j === i ? { ...x, fbAsk: false, fbNote: note || "" } : x)));
    if (note?.trim()) postFeedback({ rating: -1, fid: m.fbId || "", comment: note.trim().slice(0, 1000), task: msgs[i - 1]?.text || "", model, client_at: clientNow() });
  }

  function stop() {
    if (runIdRef.current) fetch(`/api/stop/${runIdRef.current}`, { method: "POST" });
    abortRef.current?.abort();
  }

  // 음성 입력 (브라우저 음성 인식 — 음성이 브라우저 회사 서버로 전송됨)
  function toggleVoice() {
    if (listening) { recRef.current?.stop(); return; }
    const rec = new Speech();
    rec.lang = "ko-KR";
    rec.interimResults = true;
    rec.continuous = true;
    const base = input ? input.replace(/\s*$/, " ") : "";
    rec.onresult = (e) => setInput(base + [...e.results].map((r) => r[0].transcript).join(""));
    rec.onend = () => setListening(false);
    rec.onerror = (e) => { setListening(false); if (e.error !== "aborted") setErr("음성 인식 오류: " + e.error); };
    recRef.current = rec;
    rec.start();
    setListening(true);
  }

  // 프로젝트
  function saveProject(p) {
    const isNew = !projects.some((x) => x.id === p.id);
    setProjects((ps) => (isNew ? [...ps, p] : ps.map((x) => (x.id === p.id ? p : x))));
    setActiveProject(p.id);
    setModal(null);
    if (isNew) newChatInProject();
  }
  function newChatInProject() { setCur(null); setMsgs([]); setArt(null); store.set("cur", null); }
  function deleteProject(id) {
    setProjects((ps) => ps.filter((x) => x.id !== id));
    saveConvs((cs) => cs.map((c) => (c.projectId === id ? { ...c, projectId: "" } : c))); // 대화는 남기고 프로젝트만 해제
    setActiveProject("");
    setModal(null);
  }

  // 사이드바 목록 — 프로젝트·검색으로 거르고, 고정한 것 먼저
  const shownConvs = useMemo(() => {
    const k = q.trim().toLowerCase();
    return convs
      .filter((c) => !activeProject || c.projectId === activeProject)
      .filter((c) => !k || c.title.toLowerCase().includes(k) || c.msgs.some((m) => (m.text || "").toLowerCase().includes(k)));
  }, [convs, activeProject, q]);
  const pinned = shownConvs.filter((c) => c.pinned);
  const recent = shownConvs.filter((c) => !c.pinned);

  // 같은 파일의 버전들 (대화 안에서 에이전트가 여러 번 고친 경우)
  const artVersions = useMemo(() => {
    if (!art?.path) return [];
    return msgs.flatMap((m) => (m.files || []).filter((f) => f.path === art.path && typeof f.content === "string").map((f) => ({ code: f.content })));
  }, [art, msgs]);
  const openFile = (f) => {
    const kind = artKind(f.path);
    setArt({ kind, title: cleanName(f.path), path: f.path, code: kind === "doc" ? null : f.content });
  };

  const empty = msgs.length === 0;
  const hour = new Date().getHours();
  const greet = hour < 6 ? "늦은 밤이네요" : hour < 12 ? "좋은 아침이에요" : hour < 18 ? "좋은 오후예요" : "좋은 저녁이에요";
  const lastIdx = msgs.length - 1;

  const convItem = (c) => (
    <div key={c.id} className={"conv" + (c.id === cur ? " on" : "")} onClick={() => rename?.id !== c.id && openChat(c)} title={c.title}>
      {rename?.id === c.id ? (
        <input className="rename" value={rename.text} autoFocus onClick={(e) => e.stopPropagation()}
          onChange={(e) => setRename({ id: c.id, text: e.target.value })}
          onKeyDown={(e) => {
            if (e.key === "Enter") { saveConvs((cs) => cs.map((x) => (x.id === c.id ? { ...x, title: rename.text.trim() || x.title, customTitle: true } : x))); setRename(null); }
            if (e.key === "Escape") setRename(null);
          }}
          onBlur={() => setRename(null)} />
      ) : (
        <>
          {c.pinned && <span className="pin-mark">{Icon.pin}</span>}
          <span className="conv-title">{c.title}</span>
          <span className="conv-btns">
            <button className="icon-btn" title={c.pinned ? "고정 해제" : "고정"} onClick={(e) => { e.stopPropagation(); saveConvs((cs) => cs.map((x) => (x.id === c.id ? { ...x, pinned: !x.pinned } : x))); }}>{Icon.pin}</button>
            <button className="icon-btn" title="이름 바꾸기" onClick={(e) => { e.stopPropagation(); setRename({ id: c.id, text: c.title }); }}>{Icon.edit}</button>
            <button className={"icon-btn" + (delArm === c.id ? " arm" : "")} title={delArm === c.id ? "한 번 더 누르면 지워요" : "삭제"}
              onClick={(e) => {
                e.stopPropagation();
                if (delArm === c.id || !window.matchMedia?.("(pointer: coarse)").matches) { setDelArm(null); deleteChat(c.id); return; }
                setDelArm(c.id); clearTimeout(delArmT.current); delArmT.current = setTimeout(() => setDelArm(null), 3000);
              }}>{delArm === c.id ? <span>지우기</span> : Icon.x}</button>
          </span>
        </>
      )}
    </div>
  );

  const composer = (
    <div className="composer-wrap">
      <div className="composer">
        {pending.length > 0 && (
          <div className="pending">
            {pending.map((p, k) => (
              <div key={k} className={"pend" + (p.image ? "" : " doc")}>
                {p.image ? <img src={p.dataUrl} alt={p.name} />
                  : <><span className={"file-ico sm" + (p.pasted ? " pasted" : "")}>{p.pasted ? "글" : extOf(p.name).toUpperCase().slice(0, 4)}</span>
                    <span className="pend-name">{p.name}<small>{p.pasted ? `${p.text.length.toLocaleString()}자 붙여넣음` : fmtSize(p.size)}</small></span></>}
                <button title="빼기" onClick={() => setPending((ps) => ps.filter((_, j) => j !== k))}>{Icon.x}</button>
              </div>
            ))}
          </div>
        )}
        <textarea
          ref={taRef}
          value={input}
          rows={1}
          placeholder={empty ? (project ? `${project.name} — 무엇이든 시켜 보세요` : "무엇이든 시켜 보세요") : "답장하기…"}
          onChange={(e) => setInput(e.target.value)}
          onPaste={(e) => {
            const files = [...e.clipboardData.files];
            if (files.length) { e.preventDefault(); addFiles(files); return; }
            const text = e.clipboardData.getData("text");
            if (text.length > LONG_PASTE) { e.preventDefault(); addPastedText(text); } // 긴 글은 첨부로
          }}
          onKeyDown={(e) => { if (e.key === "Enter" && !TOUCH && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }}
        />
        <div className="composer-row">
          <button className="icon-btn round" title="파일·이미지 첨부 (PDF, 한글, Word, 엑셀, 파워포인트, 텍스트 …)" onClick={() => fileRef.current?.click()} disabled={busy}>{Icon.clip}</button>
          <input ref={fileRef} type="file" accept={ACCEPT} multiple hidden onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
          {Speech && (
            <button className={"icon-btn round" + (listening ? " rec" : "")} onClick={toggleVoice} disabled={busy}
              title={listening ? "듣는 중 — 누르면 멈춤" : "음성 입력 (브라우저 음성 인식: 음성이 브라우저 회사 서버로 전송됩니다)"}>{Icon.mic}</button>
          )}
          <select className="style-sel" value={style} onChange={(e) => setStyle(e.target.value)} title="응답 스타일">
            {Object.entries(STYLES).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
          </select>
          {(instructions || project?.instructions) && <span className="ins-badge" title={[instructions, project?.instructions].filter(Boolean).join("\n")} onClick={() => setModal(project ? { project } : "settings")}>지침 적용 중</span>}
          <div className="spacer" />
          <select className={"model" + (models.length <= 1 ? " single" : "")} value={model} onChange={(e) => setModel(e.target.value)} disabled={busy}>
            {models.map((m) => <option key={m}>{m}</option>)}
          </select>
          {busy
            ? <button className="send stop" onClick={stop} title="중단">{Icon.stop}</button>
            : <button className="send" onClick={send} disabled={(!input.trim() && !pending.length) || !model || pending.some((p) => !p.dataUrl)} title="보내기">{Icon.up}</button>}
        </div>
      </div>
      {!empty && <div className="disclaimer">에이전트는 이 PC 에서 코드를 실행합니다. 결과를 확인하세요.</div>}
    </div>
  );

  return (
    <div
      className={"shell" + (side ? " side-open" : "") + (art ? " art-open" : "") + (rp ? " rp-open" : "") + (sheet ? " rp-sheet" : "") + (intro ? " intro" : "")}
      onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setDrag(false); }}
      onDrop={(e) => { e.preventDefault(); setDrag(false); addFiles(e.dataTransfer.files); }}
    >
      <aside className="sidebar">
        <div className="side-top">
          <button className="icon-btn" onClick={() => setSide(false)} title="사이드바 닫기">{Icon.side}</button>
          <span className="brand"><span className="mark" aria-hidden="true"><Mascot still size={26} /></span>비서</span>
        </div>
        <button className="new-chat" onClick={newChat} disabled={busy}><span className="plus">{Icon.plus}</span>새 대화</button>
        <div className="proj-row">
          <span className="proj-ico">{Icon.folder}</span>
          <select value={activeProject} onChange={(e) => {
            if (e.target.value === "__new") { setModal({ project: { id: newId(), name: "", instructions: "", files: [] } }); return; }
            setActiveProject(e.target.value); newChatInProject();
          }} disabled={busy}>
            <option value="">모든 대화</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            <option value="__new">+ 새 프로젝트…</option>
          </select>
          {activeProject && <button className="icon-btn" title="프로젝트 설정" onClick={() => setModal({ project: projects.find((p) => p.id === activeProject) })}>{Icon.gear}</button>}
        </div>
        <div className="search"><span>{Icon.search}</span><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="대화 검색" />{q && <button className="icon-btn" onClick={() => setQ("")}>{Icon.x}</button>}</div>
        <nav className="conv-list">
          {pinned.length > 0 && <div className="side-label">고정됨</div>}
          {pinned.map(convItem)}
          {recent.length > 0 && <div className="side-label">최근</div>}
          {recent.map(convItem)}
          {shownConvs.length === 0 && <div className="side-empty">{q ? "검색 결과가 없습니다" : "아직 대화가 없습니다"}</div>}
        </nav>
        <button className="side-foot cal-open" onClick={() => { setCal("cal"); if (window.innerWidth <= 900) setSide(false); }} title="캘린더 · 알람 · 할 일">{CalIcon}<span>캘린더 · 알람 · 할 일</span></button>
        <button className="side-foot" onClick={() => { setModal("settings"); if (window.innerWidth <= 900) setSide(false); }} title="공통 지침·기억 설정">{Icon.gear}<span>설정 · 지침 · 기억</span></button>
        {/* 안드로이드 앱 받기 — 앱 안에서는 숨김. APK는 public/app/ 에 배포만 하고 git 에는 안 넣음 */}
        {!window.Capacitor?.isNativePlatform?.() && (
          <a className="side-foot" href="/api/app/download" title="안드로이드 앱 (APK) 받기 — 폰에서 눌러 설치">
            <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M10 3v9.5M6 8.5l4 4 4-4M4 15.5h12" /></svg>
            <span>앱 받기 (안드로이드)</span>
          </a>
        )}
        {account?.auth && account.user && (
          <div className="side-foot side-account" title={account.user.email}>
            <span className="acct-name">{account.user.name || account.user.email}</span>
            <button className="btn ghost sm" onClick={async () => { try { await fetch("/api/auth/logout", { method: "POST" }); } catch { /* 무시 */ } window.location.reload(); }}>로그아웃</button>
          </div>
        )}
      </aside>
      <div className="scrim" onClick={() => setSide(false)} aria-hidden="true" />

      <div className="main">
        <header className="topbar">
          {!side && <button className="icon-btn" onClick={() => setSide(true)} title="사이드바 열기">{Icon.side}</button>}
          {!side && <button className="icon-btn" onClick={newChat} title="새 대화" disabled={busy}>{Icon.plus}</button>}
          <div className="title">
            {project && <span className="proj-chip">{Icon.folder}{project.name}</span>}
            <span className="title-text">{empty ? "" : curConv?.title || msgs.find((m) => m.role === "user")?.text.slice(0, 40)}</span>
          </div>
          <button className={"icon-btn cal-btn" + (rp ? " on" : "")} onClick={calButton} title="캘린더 · 할 일" aria-label="캘린더 · 할 일">{CalIcon}</button>
          {!empty && <button className="icon-btn" onClick={exportChat} title="마크다운으로 내보내기" disabled={busy}>{Icon.export}</button>}
        </header>

        {empty ? (
          <div className="welcome">
            <Mascot state="idle" size={120} className="welcome-mascot" />
            <h1>{project ? project.name : greet}</h1>
            {composer}
            <div className="chips">
              {["오늘 서울 날씨 어때", "벽돌깨기 게임 HTML 로 만들어줘", "회의록 한글(hwpx) 문서로 만들어줘", "최신 파이썬 버전 웹에서 찾아줘", "내일 3시 치과 일정 넣어줘"].map((s) => (
                <button key={s} className="chip" onClick={() => { setInput(s); taRef.current?.focus(); }}>{s}</button>
              ))}
            </div>
            {err && <div className="err">{err}</div>}
          </div>
        ) : (
          <>
            <main className="thread" onScroll={(e) => {
              const el = e.currentTarget; stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
              const far = el.scrollHeight - el.scrollTop - el.clientHeight > 240; if (far !== farUp) setFarUp(far);
            }}>
              {msgs.map((m, i) => {
                const running = busy && i === lastIdx;
                if (m.role === "user")
                  return (
                    <div key={i} className="turn user">
                      {m.images?.length > 0 && (
                        <div className="thumbs">
                          {m.images.map((p, k) => (
                            <img key={p} src={fileUrl(p)} alt={p} onClick={() => setBox({ list: m.images.map((x) => ({ src: fileUrl(x), dl: dlUrl(x) })), i: k })} />
                          ))}
                        </div>
                      )}
                      {m.files?.length > 0 && (
                        <div className="user-files">
                          {m.files.map((p) => (
                            <button key={p} className="user-file" onClick={() => openFile({ path: p })} title="오른쪽 창에서 보기">
                              <span className="file-ico sm">{extOf(p).toUpperCase().slice(0, 4)}</span><span>{cleanName(p)}</span>
                            </button>
                          ))}
                        </div>
                      )}
                      {edit?.i === i ? (
                        <div className="edit-box">
                          <textarea value={edit.text} autoFocus rows={3} onChange={(e) => setEdit({ i, text: e.target.value })}
                            onKeyDown={(e) => { if (e.key === "Enter" && !TOUCH && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); saveEdit(); } if (e.key === "Escape") setEdit(null); }} />
                          <div className="edit-row">
                            <button className="btn ghost" onClick={() => setEdit(null)}>취소</button>
                            <button className="btn" onClick={saveEdit}>보내기</button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <div className="bubble">{m.text}</div>
                          <div className={"user-actions" + (m.vers?.length > 1 ? " show" : "")}>
                            <VersionNav m={m} disabled={busy} onSwitch={(k) => switchTo(i, k)} />
                            {!busy && <button className="icon-btn" title="고쳐서 다시 보내기" onClick={() => setEdit({ i, text: m.text })}>{Icon.edit}</button>}
                            <CopyButton text={m.text} />
                          </div>
                        </>
                      )}
                    </div>
                  );
                const imgs = (m.files || []).filter((f) => f.image || IMG_RE.test(f.path));
                const docs = (m.files || []).filter((f) => !(f.image || IMG_RE.test(f.path)));
                const gallery = imgs.map((f) => ({
                  src: `${fileUrl(f.path)}&v=${i}`, dl: dlUrl(f.path), path: f.path,
                  caption: m.captions?.[f.path]?.text || "", source: m.captions?.[f.path]?.source,
                }));
                const shownText = m.text || m.live;
                return (
                  <div key={i} className="turn assistant has-av">
                    <AnswerMascot running={running} latest={i === lastIdx} error={i === lastIdx && (!!err || !!m.stopped)} />
                    <WorkLog m={m} running={running} />
                    {running && !m.live && <LiveThink m={m} />}
                    {shownText ? (
                      <div className={"prose" + (running && m.live ? " streaming" : "")}>
                        <Markdown text={shownText} sources={m.sources} onOpen={setArt} />
                      </div>
                    ) : running && !m.log && <div className="thinking"><span className="spinner" />생각하는 중…</div>}
                    {gallery.length > 0 && (
                      <div className="gallery">
                        {gallery.map((g, k) => (
                          <figure key={g.path} onClick={() => setBox({ list: gallery, i: k })} title={g.caption || g.path}>
                            <img src={g.src} alt={g.caption || g.path} loading="lazy" />
                            <figcaption><span>{g.caption || baseName(g.path)}</span><a href={g.dl} download onClick={(e) => e.stopPropagation()} title="다운로드">{Icon.down}</a></figcaption>
                          </figure>
                        ))}
                      </div>
                    )}
                    {docs.map((f) => {
                      const kind = artKind(f.path);
                      const hint = { html: "누르면 오른쪽에서 실행", svg: "누르면 그림으로 보기", mermaid: "누르면 도표로 보기", react: "누르면 오른쪽에서 실행", doc: "누르면 미리보기" }[kind] || "누르면 오른쪽에서 열기";
                      return (
                        <div key={f.path} className="file-card" role="button" tabIndex={0} onClick={() => openFile(f)}>
                          <span className="file-ico">{extOf(f.path).toUpperCase().slice(0, 4)}</span>
                          <span className="file-name">{baseName(f.path)}<small>{hint}</small></span>
                          <a className="icon-btn" href={dlUrl(f.path)} download onClick={(e) => e.stopPropagation()} title="다운로드">{Icon.down}<span>다운로드</span></a>
                        </div>
                      );
                    })}
                    {m.memory?.map((t) => <div key={t} className="mem-note">🧠 기억함 — {t}</div>)}
                    {!running && <Sources items={m.sources} />}
                    {m.start && (
                      <div className="actions">
                        {!running && m.text && <CopyButton text={m.text} />}
                        {!running && !busy && <button className="icon-btn" title="다시 생성" onClick={() => regenerate(i)}>{Icon.retry}</button>}
                        {!running && m.text && (
                          <>
                            <button className={"icon-btn" + (m.rating === 1 ? " on" : "")} title="좋은 답" onClick={() => rate(i, 1)}>{Icon.up1}</button>
                            <button className={"icon-btn" + (m.rating === -1 ? " on" : "")} title="아쉬운 답" aria-label="아쉬운 답" onClick={() => rate(i, -1)}>{Icon.down1}</button>
                          </>
                        )}
                        <VersionNav m={m} disabled={busy} onSwitch={(k) => switchTo(i, k)} />
                        <span className="meta">{m.ttft ? `첫 글자 ${fmtSec(m.ttft)} · ` : ""}{m.step ? `${m.step}단계 · ` : ""}<Elapsed start={m.start} end={m.end} /></span>
                      </div>
                    )}
                    {m.fbAsk && <FeedbackNote onDone={(note) => sendFbNote(i, note)} />}
                    {!m.fbAsk && m.rating === -1 && m.fbNote !== undefined && <div className="fb-thanks">고마워요 — 고칠 때 참고할게요.</div>}
                  </div>
                );
              })}
              {err && <div className="err">{err}</div>}
              <div ref={bottomRef} className="bottom-pad" />
            </main>
            <div className="dock">
              {farUp && (
                <button className="to-bottom" aria-label="맨 아래로" title="맨 아래로"
                  onClick={() => { const el = bottomRef.current?.parentElement; if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" }); }}>
                  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M10 4v12M5 11l5 5 5-5" /></svg>
                </button>
              )}
              {composer}
            </div>
          </>
        )}
      </div>

      <SidePanel bump={calBump} onOpen={(t) => setCal(t)}
        onClose={() => { if (sheet) setSheet(false); else setRp(false); }} />

      {/* key: 다른 결과물을 열면 창을 새로 그림 (이전 결과물 코드가 한 번 섞여 실행되던 문제 방지) */}
      {art && <ArtifactPanel key={`${art.kind}:${art.path || ""}:${art.title}:${(art.code || "").length}`} art={art} versions={artVersions} onClose={() => setArt(null)} />}
      {box && <Lightbox box={box} setBox={setBox} />}
      {modal === "settings" && <Settings instructions={instructions} setInstructions={setInstructions} onClose={() => setModal(null)} />}
      {modal?.project && (
        <ProjectModal project={modal.project} onSave={saveProject} onDelete={deleteProject} onClose={() => setModal(null)} />
      )}
      {cal && <CalendarPanel key={cal} bump={calBump} tab={cal} onClose={closeCal} />}
      <AlarmNotice />
      <AlarmRinger bump={calBump} />
      <NativeAlarms bump={calBump} onOpen={() => setCal("cal")} />
      {drag && <div className="dropzone">여기에 파일을 놓으세요</div>}
    </div>
  );
}
