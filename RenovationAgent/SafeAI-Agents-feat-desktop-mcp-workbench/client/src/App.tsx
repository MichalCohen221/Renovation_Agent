import { useEffect, useState } from "react";
import { fetchAgents, fetchKeyStatus, SessionExpiredError } from "./api";
import { ApiKeyModal } from "./components/ApiKeyModal";
import { Login } from "./screens/Login";
import { AgentSelect } from "./screens/AgentSelect";
import { Chat } from "./screens/Chat";
import { Renovation } from "./screens/Renovation";
import { Workbench } from "./screens/Workbench";
import "./App.css";

const TOKEN_KEY = "auth_token";
const EMAIL_KEY = "auth_email";
const HOME_AGENT = "renovation"; // opens right after login; the others are one click away

export default function App() {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_KEY));
  const [userEmail, setUserEmail] = useState<string | null>(() => localStorage.getItem(EMAIL_KEY));
  const [showKeyModal, setShowKeyModal] = useState(false);
  const [keyMasked, setKeyMasked] = useState<string | null>(null);
  const [agents, setAgents] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [selectedAgent, setSelectedAgent] = useState<string | null>(HOME_AGENT);

  function handleAuth(newToken: string, email: string) {
    localStorage.setItem(TOKEN_KEY, newToken);
    localStorage.setItem(EMAIL_KEY, email);
    setToken(newToken);
    setUserEmail(email);
    setError(null);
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
    setSelectedAgent(HOME_AGENT);
  }

  useEffect(() => {
    if (!token) return;
    fetchAgents(token)
      .then(async (names) => {
        setAgents(names);
        setError(null);
        // ask for a key only when the server has none (keychain or .env)
        const key = await fetchKeyStatus(token);
        setKeyMasked(key.set ? key.masked : null);
        setShowKeyModal(!key.set);
      })
      .catch((err: unknown) => {
        if (err instanceof SessionExpiredError) {
          handleLogout();
          return;
        }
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
    <div className={selectedAgent === "renovation" ? "app app--wide" : "app"} dir="rtl">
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
      ) : selectedAgent === "renovation" ? (
        <Renovation
          key={keyMasked ?? "demo"}
          token={token}
          onBack={() => setSelectedAgent(null)}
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
