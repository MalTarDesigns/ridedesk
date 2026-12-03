// Kept apart from the page so the routes can list sections without loading it.

export type SettingsSection = 'prices' | 'payments' | 'hours' | 'messages';

/** One child route per section, for the Settings shell's links. */
export const SETTINGS_SECTIONS: { path: SettingsSection; label: string }[] = [
  { path: 'prices', label: 'Prices' },
  { path: 'payments', label: 'Payment methods' },
  { path: 'hours', label: 'Business hours' },
  { path: 'messages', label: 'Messages' },
];
