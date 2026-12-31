/**
 * Honest user-facing provider labels, derived ONLY from the provider name
 * the platform itself reports (market.health / stream events). The labels
 * qualify what the feed IS — they never imply a capability the connected
 * provider does not have (e.g. no forex label when the provider is
 * Binance crypto; OANDA is labelled practice/unverified because the
 * platform's adapter targets the REST-v20 PRACTICE environment,
 * read-only; Frankfurter serves daily reference rates, never intraday).
 *
 * The raw platform name is always rendered alongside (mono) — the label
 * is a friendly qualifier, never a replacement for the wire truth.
 */
export function providerLabel(name: string | null | undefined): string | null {
  if (!name) return null;
  switch (name.trim().toLowerCase()) {
    case "binance":
      return "Binance · public crypto spot";
    case "oanda":
      return "OANDA · practice environment (unverified, read-only)";
    case "frankfurter":
      return "Frankfurter · daily reference rates";
    default:
      // Unknown provider: no invented qualifier — the raw name stands.
      return null;
  }
}
