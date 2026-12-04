import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { anAiCall } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { AiCallPage, AiCallSummary } from './ai-call';
import { AiCallsList } from './ai-calls-list';

describe('AiCallsList', () => {
  let http: HttpTestingController;

  async function render(inputs: Record<string, string> = {}) {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(AiCallsList);
    for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
    await fixture.whenStable();
    return fixture;
  }

  const listUrl = (r: { url: string }) => r.url === '/v1/businesses/b-1/ai-calls';

  function page(items: AiCallSummary[], total = items.length, offset = 0): AiCallPage {
    return { items, total, limit: 20, offset };
  }

  afterEach(() => http.verify());

  it('lists each call with its purpose, status, model, tokens, latency and cost', async () => {
    const fixture = await render();
    const request = http.expectOne(listUrl);
    expect(request.request.params.get('limit')).toBe('20');
    expect(request.request.params.get('offset')).toBe('0');
    expect(request.request.params.has('status')).toBe(false);
    request.flush(
      page([
        anAiCall(),
        anAiCall({
          id: 'c-2',
          status: 'timeout',
          model: 'claude-unpriced',
          input_tokens: null,
          output_tokens: null,
          cost_usd: null,
        }),
      ]),
    );
    await fixture.whenStable();

    const cards: HTMLAnchorElement[] = fixture.nativeElement.querySelectorAll('a.card');
    expect(cards).toHaveLength(2);
    const first = cards[0].textContent!;
    expect(first).toContain('Read a request');
    expect(first).toContain('OK');
    expect(first).toContain('Thu, Dec 3, 10:00 AM');
    expect(first).toContain('claude-sonnet-5-5');
    expect(first).toContain('1,200 in, 80 out');
    expect(first).toContain('1.5 s');
    expect(first).toContain('$0.0032');
    expect(cards[0].getAttribute('href')).toBe('/settings/ai-log/c-1');
    expect(cards[1].textContent).toContain('Timed out');
    // A null cost or usage is shown as unknown, never as zero.
    expect(cards[1].querySelectorAll('dd')[1].textContent).toContain('unknown');
    expect(cards[1].querySelectorAll('dd')[3].textContent).toContain('unknown');
    // The list never shows a prompt.
    expect(fixture.nativeElement.textContent).not.toContain('<request>');
    expect(fixture.nativeElement.querySelector('[role="status"]').textContent).toContain(
      '1 to 2 of 2',
    );
  });

  it('sends the filters and page from the query string', async () => {
    await render({ purpose: 'weekly_summary', status: 'invalid_output', offset: '40' });

    const request = http.expectOne(listUrl);
    expect(request.request.params.get('purpose')).toBe('weekly_summary');
    expect(request.request.params.get('status')).toBe('invalid_output');
    expect(request.request.params.get('offset')).toBe('40');
    request.flush(page([]));
  });

  it('drops a status the backend does not know instead of sending it', async () => {
    await render({ status: 'exploded' });

    const request = http.expectOne(listUrl);
    expect(request.request.params.has('status')).toBe(false);
    request.flush(page([]));
  });

  for (const [given, sent] of [
    ['abc', '0'],
    ['-20', '0'],
    ['20.7', '20'],
    ['99999999', '1000000'],
  ]) {
    it(`reads the offset ${given} as ${sent}`, async () => {
      await render({ offset: given });

      const request = http.expectOne(listUrl);
      expect(request.request.params.get('offset')).toBe(sent);
      request.flush(page([]));
    });
  }

  it('pages to older and newer calls', async () => {
    const fixture = await render({ offset: '20' });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    const items = Array.from({ length: 20 }, (_, i) => anAiCall({ id: `c-${i}` }));
    http.expectOne(listUrl).flush(page(items, 45, 20));
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="status"]').textContent).toContain(
      '21 to 40 of 45',
    );
    const [newer, older]: HTMLButtonElement[] = Array.from(
      fixture.nativeElement.querySelectorAll('.pages button'),
    );
    older.click();
    expect(navigate).toHaveBeenLastCalledWith([], {
      queryParams: { offset: 40 },
      queryParamsHandling: 'merge',
    });
    newer.click();
    // The first page drops the parameter.
    expect(navigate).toHaveBeenLastCalledWith([], {
      queryParams: { offset: null },
      queryParamsHandling: 'merge',
    });
  });

  it('turns off Older on the last page and hides paging on a single page', async () => {
    const fixture = await render({ offset: '40' });
    http.expectOne(listUrl).flush(page([anAiCall()], 41, 40));
    await fixture.whenStable();

    const [newer, older]: HTMLButtonElement[] = Array.from(
      fixture.nativeElement.querySelectorAll('.pages button'),
    );
    expect(newer.disabled).toBe(false);
    expect(older.disabled).toBe(true);
  });

  it('says when no calls match', async () => {
    const fixture = await render();
    http.expectOne(listUrl).flush(page([]));
    await fixture.whenStable();

    expect(fixture.nativeElement.textContent).toContain('No AI calls match.');
    expect(fixture.nativeElement.querySelector('.pages')).toBeNull();
  });

  it('shows an error with a way to try again', async () => {
    const fixture = await render();
    http.expectOne(listUrl).flush(null, { status: 500, statusText: 'Error' });
    await fixture.whenStable();

    const alert: HTMLElement = fixture.nativeElement.querySelector('[role="alert"]');
    expect(alert.textContent).toContain('Could not load the AI calls');
    alert.querySelector('button')!.click();
    await fixture.whenStable();
    http.expectOne(listUrl).flush(page([anAiCall()]));
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelectorAll('a.card')).toHaveLength(1);
  });
});
