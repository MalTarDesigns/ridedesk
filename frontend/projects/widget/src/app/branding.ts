import { Branding } from './widget-api';

const BLACK = '#000000';
const WHITE = '#ffffff';

/**
 * The business's branding written onto the shared design tokens, so the same
 * styles serve every business. Text on the primary color is black or white,
 * whichever reads better against it.
 */
export function brandingTokens(branding: Branding): Record<string, string> {
  return {
    '--rd-color-primary': branding.primary_color,
    '--rd-color-on-primary': readableOn(branding.primary_color),
    '--rd-color-accent': branding.accent_color,
    '--rd-font-family': branding.font_family,
  };
}

/** Black or white, whichever has the higher WCAG contrast with `hex`. */
export function readableOn(hex: string): string {
  const background = luminance(hex);
  const withWhite = 1.05 / (background + 0.05);
  const withBlack = (background + 0.05) / 0.05;
  return withWhite >= withBlack ? WHITE : BLACK;
}

/** WCAG relative luminance of a `#rrggbb` color. */
export function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((start) => {
    const channel = parseInt(hex.slice(start, start + 2), 16) / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio between two `#rrggbb` colors. */
export function contrast(a: string, b: string): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}
