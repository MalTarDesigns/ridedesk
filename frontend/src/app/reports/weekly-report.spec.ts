import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { aWeeklyReport } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { WeeklyReport, formatDuration } from './report';
import { WeeklyReportPage } from './weekly-report';

const URL = '/v1/businesses/b-1/reports/weekly';

describe('WeeklyReportPage', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<WeeklyReportPage>;

  async function render(report: WeeklyReport = aWeeklyReport(), week?: string) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(WeeklyReportPage);
    if (week) fixture.componentRef.setInput('week', week);
    await fixture.whenStable();
    const request = http.expectOne((req) => req.url === URL);
    expect(request.request.params.get('week')).toBe(week ?? null);
    request.flush(report);
    await fixture.whenStable();
  }

  const el = () => fixture.nativeElement as HTMLElement;
  const section = (title: string) =>
    [...el().querySelectorAll('section')].find(
      (s) => s.querySelector('h2')?.textContent?.trim() === title,
    );
  const rows = (title: string) =>
    [...(section(title)?.querySelectorAll('dl div') ?? [])].map((row) =>
      [row.querySelector('dt'), row.querySelector('dd')].map((cell) => cell!.textContent!.trim()),
    );
  const button = (label: string) =>
    [...el().querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.includes(label),
    );

  afterEach(() => http.verify());

  it('asks for this week when no week is given, and shows every section', async () => {
    await render();

    expect(el().querySelector('.range')!.textContent).toContain('Nov 30 to Dec 6, 2026');
    expect(section('Bookings')!.querySelector('.figure')!.textContent).toBe('5');
    expect(rows('Bookings')).toEqual([
      ['Online', '3'],
      ['Phone', '2'],
    ]);
    expect(section('Estimated revenue')!.textContent).toContain('$595.50');
    expect(section('Estimated revenue')!.textContent).toContain('1 booking has no price yet.');
    expect(section('Collected')!.querySelector('.figure')!.textContent).toBe('$465.50');
    expect(rows('Collected')).toEqual([
      ['Cash', '$295.50'],
      ['Zelle', '$220.00'],
      ['Venmo', '-$50.00'],
    ]);
    expect(rows('By trip type')).toEqual([
      ['Airport transfer', '2'],
      ['Not set', '3'],
    ]);
    expect(section('Average response time')!.textContent).toContain('1 h 5 min');
    expect(rows('Rides per driver')).toEqual([
      ['Ali Khan', '2'],
      ['Unassigned', '3'],
    ]);
  });

  it('lists all seven days and marks the busiest', async () => {
    await render();

    const days = [...section('Busiest days')!.querySelectorAll('li')];
    expect(days.map((day) => day.querySelector('.day')!.textContent)).toEqual([
      'Mon, Nov 30',
      'Tue, Dec 1',
      'Wed, Dec 2',
      'Thu, Dec 3',
      'Fri, Dec 4',
      'Sat, Dec 5',
      'Sun, Dec 6',
    ]);
    const busiest = days.filter((day) => day.classList.contains('busiest'));
    expect(busiest.map((day) => day.querySelector('.day')!.textContent)).toEqual(['Tue, Dec 1']);
    expect(busiest[0].textContent).toContain('Busiest');
  });

  it('links to the weeks before and after, and back to this week', async () => {
    await render(aWeeklyReport(), '2026-W49');

    const link = (label: string) =>
      el().querySelector<HTMLAnchorElement>(`a[aria-label="${label}"]`)!;
    expect(link('Previous week').getAttribute('href')).toBe('/reports?week=2026-W48');
    expect(link('Next week').getAttribute('href')).toBe('/reports?week=2026-W50');
    expect(el().querySelector('.this-week')!.getAttribute('href')).toBe('/reports');
  });

  it('keeps the week links, and the focus on them, while the next week loads', async () => {
    await render(aWeeklyReport(), '2026-W49');
    const next = el().querySelector<HTMLAnchorElement>('a[aria-label="Next week"]')!;
    next.focus();

    fixture.componentRef.setInput('week', '2026-W50');
    await fixture.whenStable();
    const request = http.expectOne((req) => req.url === URL);
    expect(el().querySelector('mat-spinner')).not.toBeNull();
    expect(next.isConnected).toBe(true);
    expect(document.activeElement).toBe(next);

    request.flush(
      aWeeklyReport({
        week: '2026-W50',
        previous_week: '2026-W49',
        next_week: '2026-W51',
        starts_on: '2026-12-07',
        ends_on: '2026-12-13',
      }),
    );
    await fixture.whenStable();
    expect(next.isConnected).toBe(true);
    expect(document.activeElement).toBe(next);
    expect(next.getAttribute('href')).toBe('/reports?week=2026-W51');
    expect(el().querySelector('.range')!.textContent).toContain('Dec 7 to Dec 13, 2026');
  });

  it('offers the shown week as a PDF download, just below the week bar', async () => {
    await render(aWeeklyReport(), '2026-W49');

    const download = [...el().querySelectorAll<HTMLAnchorElement>('a')].find(
      (a) => a.textContent?.trim() === 'Download PDF',
    )!;
    expect(download.getAttribute('href')).toBe(`${URL}/pdf?week=2026-W49`);
    expect(download.hasAttribute('download')).toBe(true);
    expect(download.closest('nav')).toBeNull();
    expect(el().querySelector('nav.week')!.nextElementSibling).toBe(download);
  });

  it('shows only the sections the business config lists', async () => {
    await render(aWeeklyReport({ metrics: ['bookings', 'revenue'] }));

    expect(section('Bookings')).toBeDefined();
    expect(section('Estimated revenue')).toBeDefined();
    expect(section('Collected')).toBeUndefined();
    expect(section('Busiest days')).toBeUndefined();
    expect(section('Rides per driver')).toBeUndefined();
  });

  it('shows the summary when the AI writes one, and keeps the focus on the button', async () => {
    await render();
    const write = button('Write a summary')!;
    write.focus();

    write.click();
    await fixture.whenStable();
    expect(write.textContent).toContain('Writing the summary');
    expect(write.getAttribute('aria-disabled')).toBe('true');
    const request = http.expectOne(`${URL}/summary?week=2026-W49`);
    expect(request.request.method).toBe('POST');
    request.flush({ week: '2026-W49', summary: 'A busy Tuesday.', fallback: false });
    await fixture.whenStable();

    expect(section('Summary')!.textContent).toContain('A busy Tuesday.');
    expect(write.isConnected).toBe(true);
    expect(write.textContent).toContain('Write again');
    expect(document.activeElement).toBe(write);
  });

  it('keeps every number on screen when the summary is unavailable', async () => {
    await render();

    button('Write a summary')!.click();
    await fixture.whenStable();
    http
      .expectOne(`${URL}/summary?week=2026-W49`)
      .flush({ week: '2026-W49', summary: null, fallback: true });
    await fixture.whenStable();

    expect(section('Summary')!.textContent).toContain('A summary is not available right now.');
    expect(section('Bookings')!.querySelector('.figure')!.textContent).toBe('5');
    // The owner can try again.
    expect(button('Write a summary')).toBeDefined();
  });

  it('says the summary is unavailable when the request itself fails', async () => {
    await render();

    button('Write a summary')!.click();
    await fixture.whenStable();
    http
      .expectOne(`${URL}/summary?week=2026-W49`)
      .flush('down', { status: 502, statusText: 'Bad Gateway' });
    await fixture.whenStable();

    expect(section('Summary')!.textContent).toContain('A summary is not available right now.');
  });

  it('shows an error when the report cannot be loaded', async () => {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(WeeklyReportPage);
    await fixture.whenStable();
    http.expectOne(URL).flush('down', { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();

    expect(el().querySelector('[role="alert"]')!.textContent).toContain('could not be loaded');
  });

  it('says how long the owner took to reply in hours and minutes', () => {
    expect(formatDuration(30)).toBe('Under a minute');
    expect(formatDuration(1200)).toBe('20 min');
    expect(formatDuration(3600)).toBe('1 h');
    expect(formatDuration(3900)).toBe('1 h 5 min');
  });
});
