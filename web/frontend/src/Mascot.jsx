// 비서 마스코트 (크림 털뭉치 + 금 단안경) — Blender 렌더 애니 WebP, 원본 스크립트: design/mascot/build3d.py
// 상태: idle · think · happy · alarm · sleep. 움직임 줄이기 설정이면 정지 PNG.
import { useEffect, useRef, useState } from "react";

const reduceMotion = () => typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// 답 아바타가 think → happy → idle 로 바뀔 때 빈칸이 안 보이게 미리 받아 둠
if (typeof window !== "undefined" && !reduceMotion()) ["think", "happy", "idle"].forEach((s) => { new Image().src = `/mascot/${s}_128.webp`; });

export function Mascot({ state = "idle", size = 32, still = false, className = "" }) {
  const px = size > 64 ? 256 : 128;
  const src = still || state === "still" || reduceMotion() ? `/mascot/still_${px}.png` : `/mascot/${state}_${px}.webp`;
  return <img className={"mascot " + className} src={src} width={size} height={size} alt="" aria-hidden="true" draggable={false} />;
}

// 답변 옆 아바타: 마지막 답이 진행 중이면 think → 끝나면 happy 1.5초 → idle. 지난 답은 정지 그림
export function AnswerMascot({ running, latest, error }) {
  const [phase, setPhase] = useState(running ? "think" : "still");
  const was = useRef(running);
  useEffect(() => {
    if (running) { was.current = true; setPhase("think"); return undefined; }
    if (!was.current) return undefined;
    was.current = false;
    if (error) { setPhase("idle"); return undefined; }
    setPhase("happy");
    const t = setTimeout(() => setPhase("idle"), 1500);
    return () => clearTimeout(t);
  }, [running, error]);
  return <Mascot state={latest ? phase : "still"} size={30} className="ans-av" />;
}
