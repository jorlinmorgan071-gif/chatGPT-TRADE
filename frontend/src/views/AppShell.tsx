/**
 * Application shell: brand bar, navigation rail, content area.
 * Responsive: on narrow screens the rail becomes a bottom tab bar.
 */
import { NavLink } from "react-router-dom";
import type { ReactNode } from "react";
import { useSession } from "@/state/session";
import { useUnreadNotifications } from "@/state/notifications";

const NAV = [
  { to: "/", label: "Conversation", icon: "◇", end: true },
  { to: "/market", label: "Market", icon: "▤", end: false },
  { to: "/research", label: "Research", icon: "◈", end: false },
  { to: "/paper", label: "Paper", icon: "◍", end: false },
  { to: "/missions", label: "Missions", icon: "◎", end: false },
  { to: "/memory", label: "Memory", icon: "❑", end: false },
  { to: "/notifications", label: "Notifications", icon: "◔", end: false },
  { to: "/system", label: "System", icon: "⚙", end: false },
  { to: "/settings", label: "Settings", icon: "☰", end: false },
];

export function AppShell({ children }: { children: ReactNode }) {
  const { whoami, signOut } = useSession();
  const unread = useUnreadNotifications();

  return (
    <div className="shell">
      <div className="brand">
        <div className="brand-mark" aria-hidden="true">M</div>
        <div>
          <span className="brand-name">Moneypulator</span>
          <span className="brand-sub">Trading intelligence</span>
        </div>
      </div>

      <header className="topbar">
        <div className="topbar-right" style={{ justifyContent: "flex-start" }} />
        <div className="topbar-right">
          <span
            className="freshness freshness-live"
            title="Status polls the server every 30 seconds (not streaming)."
          >
            live · 30s poll
          </span>
          <div className="who">
            <div className="who-name">{whoami?.username ?? "—"}</div>
            <div className="who-role">{whoami?.role ?? ""}</div>
          </div>
          <button className="btn btn-sm" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      </header>

      <nav className="rail" aria-label="Main navigation">
        {NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) => (isActive ? "active" : "")}
          >
            <span className="rail-icon" aria-hidden="true">{item.icon}</span>
            {item.label}
            {item.to === "/notifications" && unread > 0 ? (
              <span className="rail-badge" aria-label={`${unread} unread notifications`}>
                {unread > 99 ? "99+" : unread}
              </span>
            ) : null}
          </NavLink>
        ))}
        <div className="rail-spacer" />
        <div className="rail-foot">
          Moneypulator workstation
          <br />
          MORGÆN · Mission 02
        </div>
      </nav>

      <main className="content">{children}</main>
    </div>
  );
}
