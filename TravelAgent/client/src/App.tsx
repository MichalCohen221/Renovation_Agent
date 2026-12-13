// Top-level shell: owns auth/session state (token, email, API key) in localStorage and
// switches between the Login, ApiKeyModal, AgentSelect, Chat, and Workbench screens.
import { useEffect, useState } from "react";
import { fetchAgents } from "./api";
import { ApiKeyModal } from "./components/ApiKeyModal";
import { Login } from "./screens/Login";
import { AgentSelect } from "./screens/AgentSelect";
import { Chat } from "./screens/Chat";
import { Workbench } from "./screens/Workbench";
import "./App.css";

const TOKEN_KEY = "auth_token";
const EMAIL_KEY = "auth_email";

// מצב פיתוח: VITE_SKIP_LOGIN=true מדלג על מסך הלוגאין (השרת צריך לרוץ עם AUTH_DISABLED=1).
const SKIP_LOGIN = String(import.meta.env.VITE_SKIP_LOGIN ?? "").toLowerCase() === "true";

export default function App() {
  const [token, setToken] = useState<string | null>(() =>
    SKIP_LOGIN ? "dev-token" : localStorage.getItem(TOKEN_KEY));
  const [userEmail, setUserEmail] = useState<string | null>(() =>
    SKIP_LOGIN ? "dev@local" : localStorage.getItem(EMAIL_KEY));
  const [showKeyModal, setShowKeyModal] = useState(false);
  const [keyMasked, setKeyMasked] = useState<string | null>(null);
  const [agents, setAgents] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [selectedAgent, setSelectedAgent] = useState<string | null>(null);

  function handleAuth(newToken: string, email: string) {
    localStorage.setItem(TOKEN_KEY, newToken);
    localStorage.setItem(EMAIL_KEY, email);
    setToken(newToken);
    setUserEmail(email);
    setShowKeyModal(true);
  }

  function handleKeyDone(masked: string | null) {
    setKeyMasked(masked);
    setShowKeyModal(false);
  }

  function handleLogout() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(EMAIL_KEY);
    setToken(null);
    setUserEmail(null);
    setKeyMasked(null);
    setAgents([]);
    setSelectedAgent(null);
  }

  useEffect(() => {
    if (!token) return;
    fetchAgents(token)
      .then(setAgents)
      .catch(() => {
        setError("לא ניתן להתחבר לשרת. האם הוא רץ? (uvicorn core.server.app:app)");
      });
  }, [token]);

  if (!token) {
    return (
      <div className="app" dir="rtl">
        <Login onAuth={handleAuth} />
      </div>
    );
  }

  return (
    <div className="app" dir="rtl">
      {showKeyModal && token && (
        <ApiKeyModal token={token} onDone={handleKeyDone} />
      )}
      {error && <div className="error-banner">{error}</div>}
      {selectedAgent === null ? (
        <AgentSelect
          agents={agents}
          userEmail={userEmail ?? ""}
          keyMasked={keyMasked}
          onSelect={setSelectedAgent}
          onLogout={handleLogout}
        />
      ) : selectedAgent === "workbench" ? (
        <Workbench token={token} onBack={() => setSelectedAgent(null)} />
      ) : (
        <Chat agent={selectedAgent} token={token} onBack={() => setSelectedAgent(null)} />
      )}
    </div>
  );
}
