const HEX_RE = /^#[0-9a-fA-F]{6}$/;

export const DEFAULT_THEME_COLOR = "#114A9B";

export function validateThemeColor(color?: string): string {
  if (color && HEX_RE.test(color.trim())) {
    return color.trim();
  }
  return DEFAULT_THEME_COLOR;
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.slice(1);
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

function rgbToHex(r: number, g: number, b: number): string {
  const clamp = (n: number) => Math.max(0, Math.min(255, Math.round(n)));
  return (
    "#" +
    [clamp(r), clamp(g), clamp(b)]
      .map((n) => n.toString(16).padStart(2, "0"))
      .join("")
  );
}

function mix(hex: string, target: [number, number, number], weight: number): string {
  const [r, g, b] = hexToRgb(hex);
  return rgbToHex(
    r + (target[0] - r) * weight,
    g + (target[1] - g) * weight,
    b + (target[2] - b) * weight
  );
}

function relativeLuminance(hex: string): number {
  const [r, g, b] = hexToRgb(hex).map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function applyThemeVariables(rawColor?: string): void {
  const primary = validateThemeColor(rawColor);
  const root = document.documentElement;
  const hover = mix(primary, [0, 0, 0], 0.16);
  const active = mix(primary, [0, 0, 0], 0.28);
  const soft = mix(primary, [255, 255, 255], 0.91);
  const border = mix(primary, [255, 255, 255], 0.72);
  const onPrimary = relativeLuminance(primary) > 0.42 ? "#0F172A" : "#FFFFFF";

  root.style.setProperty("--cg-primary", primary);
  root.style.setProperty("--cg-primary-hover", hover);
  root.style.setProperty("--cg-primary-active", active);
  root.style.setProperty("--cg-primary-soft", soft);
  root.style.setProperty("--cg-primary-border", border);
  root.style.setProperty("--cg-on-primary", onPrimary);
}
