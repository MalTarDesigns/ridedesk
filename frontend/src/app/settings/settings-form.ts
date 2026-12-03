import {
  AbstractControl,
  FormControl,
  NonNullableFormBuilder,
  ValidatorFn,
  Validators,
} from '@angular/forms';
import { readableKey } from '../bookings/booking';
import { FieldProblem, OwnerSettings, SettingsUpdate, Weekday } from './settings-api';
import { SECTION_OF, SETTINGS_SECTIONS, SettingsSection } from './settings-sections';

export const WEEKDAYS: { day: Weekday; label: string }[] = [
  { day: 'mon', label: 'Monday' },
  { day: 'tue', label: 'Tuesday' },
  { day: 'wed', label: 'Wednesday' },
  { day: 'thu', label: 'Thursday' },
  { day: 'fri', label: 'Friday' },
  { day: 'sat', label: 'Saturday' },
  { day: 'sun', label: 'Sunday' },
];

// The form only checks a value is there and looks like a number. The API owns
// every other rule and returns its problems by field, so there is one source.
const NUMBER = /^\d+(\.\d+)?$/;
const amount: ValidatorFn[] = [Validators.required, Validators.pattern(NUMBER)];

/** `08:00:00` from the API, `08:00` for a time input. */
const clock = (time: string) => time.slice(0, 5);

/** The Settings form, built from what the API returned. */
export function buildSettingsForm(fb: NonNullableFormBuilder, settings: OwnerSettings) {
  const { pricing } = settings;
  const prices = (values: Record<string, string>) =>
    fb.record(
      Object.fromEntries(
        settings.vehicle_classes.map(({ key }) => [key, fb.control(values[key] ?? '', amount)]),
      ),
    );
  const hours = new Map(settings.hours.map((h) => [h.day, h]));

  const form = fb.group({
    pricing: fb.group({
      base_fare: prices(pricing.base_fare),
      per_mile: [pricing.per_mile, amount],
      hourly: fb.group({
        rate: prices(pricing.hourly.rate),
        minimum_hours: [pricing.hourly.minimum_hours, Validators.required],
      }),
      airport_flat_rates: fb.array(
        pricing.airport_flat_rates.map((rate) =>
          fb.group({
            airport: [rate.airport],
            vehicle_class: [rate.vehicle_class],
            amount: [rate.amount, amount],
          }),
        ),
      ),
      // Disabled when the business has no after-hours surcharge; then sent as null.
      after_hours: fb.group({
        start: [clock(pricing.after_hours?.start ?? '23:00'), Validators.required],
        end: [clock(pricing.after_hours?.end ?? '05:00'), Validators.required],
        surcharge_percent: [pricing.after_hours?.surcharge_percent ?? '0', amount],
      }),
      gratuity_percent: [pricing.gratuity_percent, amount],
    }),
    // Every day of the week, so the owner can open a day that is closed now.
    hours: fb.array(
      WEEKDAYS.map(({ day }) => {
        const open = hours.get(day);
        return fb.group({
          day: [day],
          isOpen: [open !== undefined],
          open: [open ? clock(open.open) : '09:00', Validators.required],
          close: [open ? clock(open.close) : '17:00', Validators.required],
        });
      }),
    ),
    payment_methods: fb.array(
      settings.payment_methods.map((method) =>
        fb.group({ key: [method.key], handle: [method.handle ?? ''], enabled: [method.enabled] }),
      ),
    ),
    templates: fb.record(
      Object.fromEntries(
        Object.entries(settings.templates).map(([key, template]) => [
          key,
          fb.group({
            subject: [template.subject, Validators.required],
            body: [template.body, Validators.required],
          }),
        ]),
      ),
    ),
  });
  if (!pricing.after_hours) form.controls.pricing.controls.after_hours.disable();
  return form;
}

export type SettingsForm = ReturnType<typeof buildSettingsForm>;

/** The update to send, and which form row each sent opening-hours entry came from. */
export function toUpdate(
  form: SettingsForm,
  loaded: OwnerSettings,
): { update: SettingsUpdate; hourRows: number[] } {
  const value = form.getRawValue();
  const hourRows: number[] = [];
  const hours = value.hours.flatMap((row, index) => {
    if (!row.isOpen) return [];
    hourRows.push(index);
    return [{ day: row.day, open: row.open, close: row.close }];
  });

  return {
    hourRows,
    update: {
      version: loaded.version,
      pricing: {
        ...value.pricing,
        currency: loaded.pricing.currency,
        after_hours: loaded.pricing.after_hours ? value.pricing.after_hours : null,
      },
      hours,
      payment_methods: value.payment_methods.map((method) => ({
        ...method,
        handle: method.handle.trim() || null,
      })),
      templates: value.templates,
    },
  };
}

/**
 * The form control an API problem belongs to, or null when it is not one field
 * (for example "missing a price for vehicle class" on the whole price list).
 */
export function controlFor(
  form: SettingsForm,
  problem: FieldProblem,
  hourRows: number[],
): FormControl | null {
  let path = problem.path;
  // The API counts only the open days it was sent; the form lists all seven.
  if (path[0] === 'hours' && typeof path[1] === 'number') {
    const row = hourRows[path[1]];
    if (row === undefined) return null;
    path = ['hours', row, ...path.slice(2)];
  }
  if (path.length === 0) return null;
  const control: AbstractControl | null = form.get(path);
  return control instanceof FormControl ? control : null;
}

/** The controls one section page shows and edits. */
export function sectionControls(form: SettingsForm, section: SettingsSection): AbstractControl {
  const controls = form.controls;
  return {
    prices: controls.pricing,
    payments: controls.payment_methods,
    hours: controls.hours,
    messages: controls.templates,
  }[section];
}

const PRICE_LABELS: Record<string, string> = {
  base_fare: 'Base fare',
  per_mile: 'Per mile',
  hourly: 'Hourly charters',
  airport_flat_rates: 'Airport flat rates',
  after_hours: 'After-hours surcharge',
  gratuity_percent: 'Gratuity',
  currency: 'Currency',
};

/**
 * An API problem in the owner's words: the section, then the field as the form
 * labels it, for example "Business hours, Friday closes".
 */
export function describeProblem(
  problem: FieldProblem,
  loaded: OwnerSettings,
  hourRows: number[],
): { section: SettingsSection | null; text: string } {
  const [root, ...rest] = problem.path;
  const section = SECTION_OF[String(root)] ?? null;
  if (!section) return { section, text: problem.message };
  const vehicle = (key: unknown) =>
    loaded.vehicle_classes.find((v) => v.key === key)?.label ?? String(key);

  let field: string | null = null;
  if (section === 'prices') {
    const [name, next, key] = rest;
    if (name === 'base_fare' && next !== undefined) field = `Base fare, ${vehicle(next)}`;
    else if (name === 'hourly' && next === 'rate' && key !== undefined)
      field = `${vehicle(key)} per hour`;
    else if (name === 'hourly' && next === 'minimum_hours') field = 'Minimum hours';
    else if (name === 'airport_flat_rates' && typeof next === 'number') {
      const rate = loaded.pricing.airport_flat_rates[next];
      field = rate ? `${rate.airport}, ${vehicle(rate.vehicle_class)}` : PRICE_LABELS[name];
    } else field = PRICE_LABELS[String(name)] ?? null;
  } else if (section === 'hours' && typeof rest[0] === 'number') {
    const day = WEEKDAYS[hourRows[rest[0]]]?.label;
    const part = rest[1] === 'open' ? ' opens' : rest[1] === 'close' ? ' closes' : '';
    field = day ? day + part : null;
  } else if (section === 'payments' && typeof rest[0] === 'number') {
    field = loaded.payment_methods[rest[0]]?.display_name ?? null;
  } else if (section === 'messages' && rest[0] !== undefined) {
    const part = rest[1] === 'subject' ? ' subject' : rest[1] === 'body' ? ' message' : '';
    field = readableKey(String(rest[0])) + part;
  }

  const label = SETTINGS_SECTIONS.find((s) => s.path === section)!.label;
  return { section, text: `${field ? `${label}, ${field}` : label}: ${problem.message}` };
}
