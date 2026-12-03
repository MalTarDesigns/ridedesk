import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { anAiCall } from '../testing/fixtures';
import { dashboardProviders } from '../testing/providers';
import { AiCallDetail } from './ai-call-detail';

describe('AiCallDetail', () => {
  let http: HttpTestingController;

  async function render(id = 'c-1') {
    TestBed.configureTestingModule({ providers: dashboardProviders() });
    http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(AiCallDetail);
    fixture.componentRef.setInput('id', id);
    await fixture.whenStable();
    return fixture;
  }

  afterEach(() => http.verify());

  it('shows the usage, both prompts and the reply', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/ai-calls/c-1').flush(anAiCall());
    await fixture.whenStable();

    const page: HTMLElement = fixture.nativeElement;
    expect(page.querySelector('h2')!.textContent).toContain('Read a request');
    expect(page.textContent).toContain('1,200 in, 80 out');
    expect(page.textContent).toContain('$0.0032');
    // Each block is a labelled region, so a screen reader can jump to it.
    expect(page.querySelectorAll('pre[role="region"][aria-label]')).toHaveLength(3);
    expect(page.querySelector('pre[aria-label="User prompt"]')!.textContent).toBe(
      '<request>Ada, JFK Fri 9pm</request>',
    );
    expect(page.querySelector('pre[aria-label="System prompt"]')!.textContent).toBe(
      'Read the request.',
    );
    expect(page.querySelector('pre[aria-label="Reply"]')!.textContent).toBe('{"fields": []}');
    expect(page.querySelector('.error')).toBeNull();
  });

  it('shows the error, unknown cost and no reply for a failed call', async () => {
    const fixture = await render();
    http.expectOne('/v1/businesses/b-1/ai-calls/c-1').flush(
      anAiCall({
        status: 'timeout',
        output: null,
        error: 'the model call failed: APITimeoutError',
        input_tokens: null,
        output_tokens: null,
        cost_usd: null,
      }),
    );
    await fixture.whenStable();

    const page: HTMLElement = fixture.nativeElement;
    expect(page.textContent).toContain('Timed out');
    expect(page.querySelector('.error')!.textContent).toContain('APITimeoutError');
    expect(page.textContent).toContain('No reply came back.');
    const costs = Array.from(page.querySelectorAll('dd')).map((dd) => dd.textContent!.trim());
    expect(costs).toEqual(['claude-sonnet-5-5', 'unknown', '1.5 s', 'unknown']);
  });

  it('says when the call cannot be loaded', async () => {
    const fixture = await render('missing');
    http
      .expectOne('/v1/businesses/b-1/ai-calls/missing')
      .flush(null, { status: 404, statusText: 'Not Found' });
    await fixture.whenStable();

    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'could not be loaded',
    );
  });
});
