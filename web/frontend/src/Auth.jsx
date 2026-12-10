// PIN 로그인 화면 (백엔드 web/backend/auth.py — 주인 한 명만 씀). 웹과 안드로이드 앱(WebView) 모두 같은 화면.
// 맞는 PIN 이면 서버가 세션 쿠키(HttpOnly, 90일)를 주고, 화면은 /api/auth/me 를 다시 확인해 앱을 보여 줌.
import { useEffect, useRef, useState } from "react";
import App from "./App.jsx";
import { Mascot } from "./Mascot.jsx";

// 어떤 /api 요청이든 401 이면 로그인 화면으로 (세션 만료)
if (typeof window !== "undefined" && !window.__authFetchWrapped) {
  window.__authFetchWrapped = true;
  const orig = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const r = await orig(...args);
    if (r.status === 401) {
      const url = typeof args[0] === "string" ? args[0] : args[0]?.url || "";
      if (url.includes("/api/") && !url.includes("/api/auth/")) window.dispatchEvent(new Event("auth-401"));
    }
    return r;
  };
}

function LoginScreen({ onDone }) {
  const [pin, setPin] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const ref = useRef(null);
  useEffect(() => { ref.current?.focus(); }, []);
  const submit = async (e) => {
    e?.preventDefault?.();
    if (busy || !pin) return;
    setBusy(true);
    setMsg("");
    try {
      const r = await fetch("/api/auth/pin", {
        method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin",
        cache: "no-store", body: JSON.stringify({ pin }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) { onDone(); return; }
      setMsg(d.error || `로그인하지 못했습니다 (${r.status})`);
    } catch {
      setMsg("서버에 닿지 못했습니다. 연결을 확인해 주세요.");
    }
    setPin("");
    setBusy(false);
    setTimeout(() => ref.current?.focus(), 0);
  };
  return (
    <div className="login-screen">
      <form className="login-card" onSubmit={submit}>
        <div className="brand"><span className="mark" aria-hidden="true"><Mascot still size={52} /></span>비서</div>
        <p className="hint">PIN 을 입력하세요.</p>
        <input
          ref={ref} className="pin-input" type="password" inputMode="numeric" pattern="[0-9]*" autoComplete="current-password"
          enterKeyHint="go" maxLength={12} aria-label="PIN" value={pin} disabled={busy}
          onChange={(e) => setPin(e.target.value.replace(/\D/g, ""))}
        />
        <button className="btn login-btn" type="submit" disabled={busy || !pin}>{busy ? "확인 중…" : "입장"}</button>
        {msg && <div className="err" role="alert">{msg}</div>}
      </form>
    </div>
  );
}

export default function AuthGate() {
  const [me, setMe] = useState(null); // {auth, user} | {auth:false} (백엔드가 안 될 때도 앱은 보여 줌)
  const check = () => fetch("/api/auth/me", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : { auth: false }))
    .catch(() => ({ auth: false }))
    .then(setMe);
  useEffect(() => {
    check();
    const on401 = () => check();
    window.addEventListener("auth-401", on401);
    return () => window.removeEventListener("auth-401", on401);
  }, []);
  if (!me) return null;
  if (me.auth && !me.user) return <LoginScreen onDone={check} />;
  return <App account={me} />;
}
