import type { Tone } from "../api/types";

export function formatMoney(value: number | null | undefined, currency = "AED"): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const sign = value < 0 ? "-" : "";
  const [whole, fraction] = Math.abs(value).toFixed(2).split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${sign}${currency} ${grouped}.${fraction}`;
}

export function formatPercent(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const percent = Math.abs(value) <= 1.5 ? value * 100 : value;
  return `${percent.toFixed(1)}%`;
}

export function formatTimestamp(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function humanize(value: string | null | undefined): string {
  if (!value) return "—";
  const text = value.toLowerCase().replace(/_/g, " ").trim();
  return text.replace(/^\w/, (first) => first.toUpperCase());
}

export function riskTone(riskType: string): Tone {
  switch (riskType.toUpperCase()) {
    case "VACCINATION_EXPIRED":
      return "critical";
    case "FEE_OVERDUE":
      return "serious";
    case "CHRONIC_ATTENDANCE":
      return "warning";
    default:
      return "good";
  }
}

export function isEmbed(search: string): boolean {
  const value = new URLSearchParams(search).get("embed");
  return value === "1" || value === "true" || value === "yes";
}

export function truncate(value: string, max: number): string {
  if (value.length <= max) return value;
  return `${value.slice(0, Math.max(0, max - 1)).trimEnd()}…`;
}
