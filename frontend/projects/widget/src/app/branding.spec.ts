import { brandingTokens, contrast, readableOn } from './branding';

describe('brandingTokens', () => {
  it('writes the business branding onto the shared tokens', () => {
    expect(
      brandingTokens({
        logo_url: null,
        primary_color: '#0a2342',
        accent_color: '#c9a227',
        font_family: 'Georgia, serif',
      }),
    ).toEqual({
      '--rd-color-primary': '#0a2342',
      '--rd-color-on-primary': '#ffffff',
      '--rd-color-accent': '#c9a227',
      '--rd-font-family': 'Georgia, serif',
    });
  });
});

describe('readableOn', () => {
  it.each([
    ['#111111', '#ffffff'],
    ['#1f3a5f', '#ffffff'],
    ['#ffffff', '#000000'],
    ['#f5d000', '#000000'],
    ['#c9a227', '#000000'],
  ])('on %s, writes text in %s', (background, text) => {
    expect(readableOn(background)).toBe(text);
  });

  it('always reaches WCAG AA (4.5:1), whatever the brand color', () => {
    for (let gray = 0; gray <= 255; gray += 5) {
      const hex = `#${gray.toString(16).padStart(2, '0').repeat(3)}`;
      expect(contrast(hex, readableOn(hex))).toBeGreaterThanOrEqual(4.5);
    }
  });
});
