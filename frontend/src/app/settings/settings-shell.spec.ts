import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { SettingsShell } from './settings-shell';

describe('SettingsShell', () => {
  it('links to each settings section', async () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(SettingsShell);
    await fixture.whenStable();

    const nav: HTMLElement = fixture.nativeElement.querySelector('nav');
    expect(nav.getAttribute('aria-label')).toBe('Settings sections');
    const links = Array.from(nav.querySelectorAll('a'));
    expect(links.map((link) => link.textContent!.trim())).toEqual([
      'Prices',
      'Payment methods',
      'Business hours',
      'Messages',
      'Drivers',
      'AI log',
    ]);
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/prices',
      '/payments',
      '/hours',
      '/messages',
      '/drivers',
      '/ai-log',
    ]);
  });
});
