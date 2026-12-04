import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { UnavailablePage } from './unavailable-page';

describe('UnavailablePage', () => {
  async function render(next?: string) {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    const fixture = TestBed.createComponent(UnavailablePage);
    if (next) fixture.componentRef.setInput('next', next);
    await fixture.whenStable();
    return { fixture, navigate };
  }

  it('explains the problem and retries the page the owner wanted', async () => {
    const { fixture, navigate } = await render('/calendar');

    expect(fixture.nativeElement.textContent).toContain('Could not reach RideDesk');
    fixture.nativeElement.querySelector('button').click();

    expect(navigate).toHaveBeenCalledWith('/calendar');
  });

  it('retries the bookings when the next link leaves the app', async () => {
    const { fixture, navigate } = await render('https://evil.example.com');
    fixture.nativeElement.querySelector('button').click();

    expect(navigate).toHaveBeenCalledWith('/bookings');
  });
});
