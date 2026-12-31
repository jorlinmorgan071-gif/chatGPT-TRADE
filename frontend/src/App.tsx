import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "@/views/AppShell";
import { ConversationView } from "@/views/ConversationView";
import { LoginView } from "@/views/LoginView";
import { MemoryView } from "@/views/MemoryView";
import { MissionsView } from "@/views/MissionsView";
import { NotificationsView } from "@/views/NotificationsView";
import { SettingsView } from "@/views/SettingsView";
import { SystemView } from "@/views/SystemView";
import { WorkspaceView } from "@/views/WorkspaceView";
import { SessionProvider, useSession } from "@/state/session";

function AuthenticatedApp() {
  const { stage } = useSession();

  if (stage === "booting" || stage === "signing-out") {
    return (
      <div className="login-wrap">
        <div className="panel panel-pad" style={{ textAlign: "center" }}>
          <p>
            <span className="spinner" aria-hidden="true" />{" "}
            {stage === "signing-out" ? "Signing out…" : "Restoring session…"}
          </p>
        </div>
      </div>
    );
  }

  if (stage === "anonymous") {
    return <LoginView />;
  }

  return (
    <AppShell>
      <Routes>
        <Route path="/" element={<ConversationView />} />
        <Route path="/workspace" element={<WorkspaceView />} />
        <Route path="/missions" element={<MissionsView />} />
        <Route path="/memory" element={<MemoryView />} />
        <Route path="/notifications" element={<NotificationsView />} />
        <Route path="/system" element={<SystemView />} />
        <Route path="/settings" element={<SettingsView />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AppShell>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <SessionProvider>
        <AuthenticatedApp />
      </SessionProvider>
    </BrowserRouter>
  );
}
