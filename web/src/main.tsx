import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";

class Boundary extends React.Component<{ children: React.ReactNode }, { err: string }> {
  state = { err: "" };
  static getDerivedStateFromError(e: any) { return { err: String(e?.message || e) }; }
  render() {
    if (!this.state.err) return this.props.children;
    return (
      <div style={{ padding: 24, color: "#e8eedb", fontFamily: "system-ui", textAlign: "center" }}>
        <h2 style={{ fontSize: 18, marginBottom: 8 }}>Что-то пошло не так</h2>
        <p style={{ opacity: 0.7, fontSize: 14, wordBreak: "break-word" }}>{this.state.err}</p>
        <button onClick={() => location.reload()} style={{ marginTop: 16, padding: "10px 18px", borderRadius: 12, background: "#b4db6b", color: "#0f1408", border: 0, fontSize: 15 }}>Обновить</button>
      </div>
    );
  }
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Boundary><App /></Boundary>
  </React.StrictMode>
);
