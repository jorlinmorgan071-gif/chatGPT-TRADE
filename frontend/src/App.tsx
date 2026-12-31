import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "@/views/AppShell";
import { ConversationView } from "@/views/ConversationView";
import { LoginView } from "@/views/LoginView";
import { MarketView } from "@/views/MarketView";
import { MemoryView } from "@/views/MemoryView";
import { MissionsView } from "@/views/MissionsView";
import { NotificationsView } from "@/views/NotificationsView";
import { PaperView } from "@/views/PaperView";
import { ResearchView } from "@/views/ResearchView";
import { SettingsView } from "@/views/SettingsView";
import { SystemView } from "@/views/SystemView";
import { SessionProvider, useSession } from "@/state/session";
import { ShellBanners } from "@/components/ShellBanners";
import { registerServiceWorker } from "@/pwa";

registerServiceWorker();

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
        <Route path="/market" element={<MarketView />} />
        <Route path="/research" element={<ResearchView />} />
        <Route path="/paper" element={<PaperView />} />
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
      {/* Shell banners live OUTSIDE the auth gate: offline/update states
          apply on the login screen too. */}
      <ShellBanners />
      <SessionProvider>
        <AuthenticatedApp />
      </SessionProvider>
    </BrowserRouter>
  );
}
