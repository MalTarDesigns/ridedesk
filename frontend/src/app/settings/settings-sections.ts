// Kept apart from the page so the routes can list sections without loading it.

export type SettingsSection = 'prices' | 'payments' | 'hours' | 'messages';

/** One child route per section, for the Settings shell's links. */
export const SETTINGS_SECTIONS: { path: SettingsSection; label: string }[] = [
  { path: 'prices', label: 'Prices' },
  { path: 'payments', label: 'Payment methods' },
  { path: 'hours', label: 'Business hours' },
  { path: 'messages', label: 'Messages' },
];

/** The section each part of the API's settings belongs to. */
export const SECTION_OF: Record<string, SettingsSection> = {
  pricing: 'prices',
  payment_methods: 'payments',
  hours: 'hours',
  templates: 'messages',
};

/**
 * Leaving a section page drops its edits, so ask first when there are any.
 * The native dialog is keyboard and screen reader friendly with no extra code.
 */
export function confirmLeave(page: { hasUnsavedChanges(): boolean }): boolean {
  return (
    !page.hasUnsavedChanges() ||
    window.confirm('Your changes on this page are not saved. Leave without saving them?')
  );
}
