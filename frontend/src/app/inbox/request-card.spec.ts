import { Clipboard } from '@angular/cdk/clipboard';
import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FORM_FIELDS, anInboxItem } from '../testing/inbox-fixtures';
import { dashboardProviders } from '../testing/providers';
import { InboxItem } from './inbox-api';
import { RequestCard } from './request-card';

describe('RequestCard', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<RequestCard>;
  let copied: string[];

  async function render(request: InboxItem = anInboxItem()) {
    copied = [];
    TestBed.configureTestingModule({
      providers: [
        ...dashboardProviders(),
        { provide: Clipboard, useValue: { copy: (text: string) => copied.push(text) > 0 } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(RequestCard);
    fixture.componentRef.setInput('request', request);
    fixture.componentRef.setInput('formFields', FORM_FIELDS);
    fixture.componentRef.setInput('businessId', 'b-1');
    fixture.componentRef.setInput('timeZone', 'America/New_York');
    await fixture.whenStable();
  }

  function text(): string {
    return fixture.nativeElement.textContent;
  }

  function button(label: string): HTMLButtonElement {
    const found = [...fixture.nativeElement.querySelectorAll('button')].find(
      (b: HTMLButtonElement) => b.textContent?.trim() === label,
    );
    if (!found) throw new Error(`no button "${label}"`);
    return found;
  }

  async function click(label: string) {
    button(label).click();
    await fixture.whenStable();
  }

  afterEach(() => http.verify());

  it('shows the flags, the quote and the confirmation the customer would get', async () => {
    await render();

    expect(fixture.nativeElement.querySelector('h2').textContent).toContain('Ada Lovelace');
    expect(text()).toContain('$180.00');
    expect(text()).toContain('Sat, Dec 5, 10:00 AM');
    expect(text()).toContain('8 passengers (flagged at 7 or more)');
    expect(text()).toContain('Confirmation sent on approval');
    expect(text()).toContain('Estimated total: USD 180.00');
    expect(text()).not.toContain('AI draft reply');
  });

  it('shows an AI draft and flags as suggestions, and sends nothing by itself', async () => {
    await render(
      anInboxItem({
        ai_suggestion: {
          status: 'ready',
          reply: 'Happy to help. Will you bring golf bags?',
          reply_withheld: null,
          flags: [{ key: 'special_request', reason: 'Mentions golf bags' }],
        },
      }),
    );

    expect(text()).toContain('Suggestion');
    expect(text()).toContain('Not sent.');
    expect(text()).toContain('Will you bring golf bags?');
    expect(text()).toContain('Suggested flags (not applied)');
    expect(text()).toContain('Special request');
    // The real flags list still holds only the rule-based flag.
    const flags = fixture.nativeElement.querySelector('[aria-label="Needs a look"]');
    expect(flags.querySelectorAll('li').length).toBe(1);

    await click('Copy draft');
    expect(copied).toEqual(['Happy to help. Will you bring golf bags?']);
    expect(text()).toContain('Draft copied');
    // Showing and copying the draft made no request: http.verify() in afterEach.
  });

  it('says when the AI draft is not available', async () => {
    await render(
      anInboxItem({
        ai_suggestion: { status: 'unavailable', reply: null, reply_withheld: null, flags: [] },
      }),
    );

    expect(text()).toContain('No AI draft this time');
    expect(() => button('Copy draft')).toThrow();
  });

  it('carries the approve, edit and decline actions', async () => {
    await render();

    expect(button('Approve')).toBeTruthy();
    expect(button('Edit').disabled).toBe(false);
    expect(button('Decline')).toBeTruthy();
  });

  it('says when the draft was held back for naming a price', async () => {
    await render(
      anInboxItem({
        ai_suggestion: { status: 'ready', reply: null, reply_withheld: 'price', flags: [] },
      }),
    );

    expect(text()).toContain('The draft mentioned a price, so it was held back.');
    expect(() => button('Copy draft')).toThrow();
  });
});
