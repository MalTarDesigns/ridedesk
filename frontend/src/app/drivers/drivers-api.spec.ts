import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import { aDriver } from '../testing/fixtures';
import { DriversApi } from './drivers-api';
import { sortDrivers } from './driver';

describe('DriversApi', () => {
  let api: DriversApi;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    api = TestBed.inject(DriversApi);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('lists, adds and saves drivers', async () => {
    const { id, ...input } = aDriver();

    const listed = firstValueFrom(api.list('b-1'));
    http.expectOne({ method: 'GET', url: '/v1/businesses/b-1/drivers' }).flush([aDriver()]);
    expect(await listed).toEqual([aDriver()]);

    api.add('b-1', input).subscribe();
    expect(
      http.expectOne({ method: 'POST', url: '/v1/businesses/b-1/drivers' }).request.body,
    ).toEqual(input);

    api.update('b-1', id, { ...input, active: false }).subscribe();
    const saved = http.expectOne({ method: 'PUT', url: `/v1/businesses/b-1/drivers/${id}` });
    expect(saved.request.body.active).toBe(false);
  });
});

describe('sortDrivers', () => {
  it('puts active drivers first, then sorts by name', () => {
    const sorted = sortDrivers([
      aDriver({ id: '1', name: 'Zed', active: true }),
      aDriver({ id: '2', name: 'Amy', active: false }),
      aDriver({ id: '3', name: 'Bea', active: true }),
    ]);

    expect(sorted.map((d) => d.name)).toEqual(['Bea', 'Zed', 'Amy']);
  });
});
