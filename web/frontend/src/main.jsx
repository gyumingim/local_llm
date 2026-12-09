import { createRoot } from "react-dom/client";
import AuthGate from "./Auth.jsx";  // 로그인이 켜져 있으면 로그인 화면, 아니면 App
import "./App.css";

createRoot(document.getElementById("root")).render(<AuthGate />);
