// 구글 로그인 화면 (백엔드 web/backend/auth.py). 로그인이 꺼져 있으면(GOOGLE_CLIENT_ID 없음) 그냥 앱을 보여 줌
// 안드로이드 앱(Capacitor WebView)은 구글이 WebView 로그인을 막으므로 시스템 브라우저(@capacitor/browser)로 로그인 →
//   com.personal.assistant://auth?code=… 로 앱이 다시 열리면(appUrlOpen) /api/auth/exchange?code= 로 쿠키를 받음
import { useEffect, useState } from "react";
import App from "./App.jsx";
import { store } from "./lib.jsx";

const capNative = () => { try { return !!window.Capacitor?.isNativePlatform?.(); } catch { return false; } };
const capPlugin = (n) => window.Capacitor?.Plugins?.[n];

// 앱으로 돌아온 주소에서 1회용 코드를 꺼내 쿠키로 바꿈 (같은 코드는 한 번만 — 앱 시작 주소가 계속 남아 있어서)
function handleAppUrl(url) {
  try {
    const u = new URL(url);
    if (u.protocol !== "com.personal.assistant:" || u.host !== "auth") return;
    const code = u.searchParams.get("code");
    const used = store.get("auth.usedCodes", []);
    if (!code || used.includes(code)) return;
    store.set("auth.usedCodes", [...used, code].slice(-10));
    capPlugin("Browser")?.close?.()?.catch?.(() => {});
    window.location.href = "/api/auth/exchange?code=" + encodeURIComponent(code);
  } catch { /* 다른 주소 */ }
}
if (typeof window !== "undefined" && capNative()) {
  const A = capPlugin("App");
  try { A?.addListener?.("appUrlOpen", (e) => handleAppUrl(e?.url || "")); } catch { /* 옛 앱 */ }
  try { A?.getLaunchUrl?.()?.then((r) => r?.url && handleAppUrl(r.url))?.catch?.(() => {}); } catch { /* 옛 앱 */ }
}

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

function LoginScreen() {
  const [msg, setMsg] = useState("");
  const go = async () => {
    if (!capNative()) { window.location.href = "/api/auth/login"; return; }
    const B = capPlugin("Browser");
    if (!B?.open) { setMsg("앱이 오래된 버전입니다. 새 APK 를 설치해 주세요."); return; }
    try { await B.open({ url: window.location.origin + "/api/auth/login?app=1" }); } catch (e) { setMsg("브라우저를 열지 못했습니다: " + (e?.message || e)); }
  };
  return (
    <div className="login-screen">
      <div className="login-card">
        <div className="brand"><span className="mark" aria-hidden="true"><svg viewBox="0 0 64 64"><rect className="m-bg" width="64" height="64" rx="14" /><path className="m-fg" d="M14 18a6 6 0 0 1 6-6h24a6 6 0 0 1 6 6v18a6 6 0 0 1-6 6H28l-9 8v-8h1a6 6 0 0 1-6-6z" /><path className="m-sp" d="M32 17.5l2.6 6.4 6.4 2.6-6.4 2.6L32 35.5l-2.6-6.4-6.4-2.6 6.4-2.6z" /></svg></span>비서</div>
        <p className="hint">이 비서는 허용된 구글 계정으로만 쓸 수 있습니다.</p>
        <button className="btn login-btn" onClick={go}>Google로 로그인</button>
        {capNative() && <p className="hint">시스템 브라우저에서 로그인한 뒤 앱으로 돌아옵니다.</p>}
        {msg && <div className="err">{msg}</div>}
      </div>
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
  if (me.auth && !me.user) return <LoginScreen />;
  return <App account={me} />;
}
