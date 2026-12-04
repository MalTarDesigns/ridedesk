import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';
import { Driver, DriverInput, DriverSaved } from './driver';

/** Typed client for the owner-only driver endpoints. There is no delete: drivers are deactivated. */
@Injectable({ providedIn: 'root' })
export class DriversApi {
  private readonly http = inject(HttpClient);

  list(businessId: string): Observable<Driver[]> {
    return this.http.get<Driver[]>(this.url(businessId));
  }

  add(businessId: string, driver: DriverInput): Observable<Driver> {
    return this.http.post<Driver>(this.url(businessId), driver);
  }

  /** Saves the whole driver, which is also how he is deactivated or reactivated. */
  update(businessId: string, driverId: string, driver: DriverInput): Observable<DriverSaved> {
    return this.http.put<DriverSaved>(`${this.url(businessId)}/${driverId}`, driver);
  }

  private url(businessId: string): string {
    return `/v1/businesses/${businessId}/drivers`;
  }
}
