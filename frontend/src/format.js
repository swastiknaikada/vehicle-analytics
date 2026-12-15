export const COLOR_HEX = {
  black: "#3f4756",
  white: "#eef2f8",
  silver: "#b9c2cf",
  gray: "#8d97a6",
  grey: "#8d97a6",
  red: "#f05252",
  orange: "#f59e0b",
  yellow: "#eab308",
  green: "#22c55e",
  blue: "#3b82f6",
  purple: "#a855f7",
  brown: "#a16207",
  unknown: "#5b6678",
};

export const colorOf = (name) => COLOR_HEX[String(name).toLowerCase()] || COLOR_HEX.unknown;

export const titleCase = (value = "") =>
  String(value).replace(/\b\w/g, (c) => c.toUpperCase());

export function formatClock(date = new Date()) {
  return date.toLocaleTimeString([], { hour12: false });
}

export function formatTime(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleTimeString([], { hour12: false });
  } catch {
    return "—";
  }
}

export function formatMinute(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  } catch {
    return "";
  }
}
