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
    expect(nav.querySelector('a')!.textContent!.trim()).toBe('Drivers');
    expect(nav.querySelector('a')!.getAttribute('href')).toBe('/drivers');
  });
});
