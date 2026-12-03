import { Clipboard } from '@angular/cdk/clipboard';
import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { aBooking } from '../testing/fixtures';
import { anInbox, anInboxItem } from '../testing/inbox-fixtures';
import { dashboardProviders } from '../testing/providers';
import { InboxPage } from './inbox-page';

describe('InboxPage', () => {
  let http: HttpTestingController;

  async function render() {
    TestBed.configureTestingModule({
      providers: [...dashboardProviders(), { provide: Clipboard, useValue: { copy: () => true } }],
    });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(InboxPage);
    await fixture.whenStable();
    return fixture;
  }

  afterEach(() => http.verify());

  it('lists the requests waiting for the owner', async () => {
    const fixture = await render();
    http
      .expectOne('/v1/businesses/b-1/inbox')
      .flush(
        anInbox([
          anInboxItem(),
          anInboxItem({ id: 'k-2', fields: { name: 'Grace Hopper', pickup: '1 Main St' } }),
        ]),
      );
    await fixture.whenStable();

    const list = fixture.nativeElement.querySelector('[aria-label="Requests waiting for you"]');
    const names = [...list.querySelectorAll('h2')].map((h: HTMLElement) => h.textContent);
    expect(names).toEqual(['Ada Lovelace', 'Grace Hopper']);
  });

  it('takes a handled request off the list and says so', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/inbox').flush(anInbox());
    await fixture.whenStable();

    const approve = [...fixture.nativeElement.querySelectorAll('button')].find(
      (b: HTMLButtonElement) => b.textContent?.trim() === 'Approve',
    ) as HTMLButtonElement;
    approve.click();
    http
      .expectOne('/v1/businesses/b-1/bookings/k-1/approve')
      .flush(aBooking({ status: 'confirmed' }));
    await fixture.whenStable();

    expect(fixture.nativeElement.textContent).toContain('No requests waiting');
    expect(fixture.nativeElement.querySelector('[aria-live]').textContent).toContain(
      'Ada Lovelace: request approved.',
    );
    expect(document.activeElement).toBe(fixture.nativeElement.querySelector('h1'));
  });

  it('offers a retry when the inbox cannot be loaded', async () => {
    const fixture = await render();
    http
      .expectOne('/v1/businesses/b-1/inbox')
      .flush(null, { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Could not load the inbox',
    );
    (fixture.nativeElement.querySelector('[role="alert"] button') as HTMLButtonElement).click();
    await fixture.whenStable();
    http.expectOne('/v1/businesses/b-1/inbox').flush(anInbox([]));
  });
});
