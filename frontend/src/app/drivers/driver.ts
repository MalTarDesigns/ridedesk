/** The driver shape the API returns (`DriverOut` in backend/ridedesk/api/v1/drivers.py). */
export interface Driver {
  id: string;
  name: string;
  phone: string;
  email: string | null;
  active: boolean;
}

/** A saved edit, with the upcoming live rides he is still on (`DriverSaved` in the API). */
export interface DriverSaved extends Driver {
  upcoming_rides: number;
}

/** The API's phone rule: digits and the usual separators, 7 to 25 characters. */
export const PHONE_PATTERN = /^\+?[0-9(][0-9 ().-]{6,24}$/;

/** The longest email address there can be, as the API checks it. */
export const MAX_EMAIL = 254;

/** What the owner writes when adding or editing a driver. */
export type DriverInput = Omit<Driver, 'id'>;

/** The API's order: active drivers first, then by name. */
export function sortDrivers(drivers: Driver[]): Driver[] {
  return [...drivers].sort(
    (a, b) => Number(b.active) - Number(a.active) || a.name.localeCompare(b.name),
  );
}
