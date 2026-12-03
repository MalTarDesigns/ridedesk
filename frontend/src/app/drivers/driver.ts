/** The driver shape the API returns (`DriverOut` in backend/ridedesk/api/v1/drivers.py). */
export interface Driver {
  id: string;
  name: string;
  phone: string;
  email: string | null;
  active: boolean;
}

/** What the owner writes when adding or editing a driver. */
export type DriverInput = Omit<Driver, 'id'>;

/** The API's order: active drivers first, then by name. */
export function sortDrivers(drivers: Driver[]): Driver[] {
  return [...drivers].sort(
    (a, b) => Number(b.active) - Number(a.active) || a.name.localeCompare(b.name),
  );
}
