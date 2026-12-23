export const ms = (v: number) => (v >= 1000 ? `${(v / 1000).toFixed(v >= 10000 ? 0 : 1)} s` : `${Math.round(v)} ms`);

export const usd = (v: number) => {
  if (v === 0) return "$0";
  if (v < 0.01) return `$${v.toFixed(5)}`;
  if (v < 1) return `$${v.toFixed(4)}`;
  return `$${v.toFixed(2)}`;
};

export const pct = (v: number, digits = 1) => `${(v * 100).toFixed(digits)}%`;

export const num = (v: number) => v.toLocaleString("en-US");

export const when = (iso: string) => {
  const d = new Date(iso);
  return d.toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
};

export const ago = (iso: string) => {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return `${Math.round(s)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
};

export const short = (text: string, n = 90) => (text.length > n ? text.slice(0, n - 1) + "…" : text);

/** Show JSON pretty when the text is JSON, otherwise the text itself. */
export const pretty = (text: string) => {
  const t = text.trim();
  if (!t || !"[{".includes(t[0])) return text;
  try {
    return JSON.stringify(JSON.parse(t), null, 2);
  } catch {
    return text;
  }
};
