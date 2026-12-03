import { createApplication } from '@angular/platform-browser';
import { createCustomElement } from '@angular/elements';
import { BookingWidget, SCRIPT_ORIGIN } from './app/booking-widget';

/** The tag a website uses: `<ridedesk-booking-widget business-id="...">`. */
const TAG = 'ridedesk-booking-widget';

// A page that loads the script twice must not define the element twice.
if (!customElements.get(TAG)) {
  createApplication({
    providers: [{ provide: SCRIPT_ORIGIN, useValue: new URL(import.meta.url).origin }],
  })
    .then((app) => customElements.define(TAG, createCustomElement(BookingWidget, app)))
    .catch((error: unknown) => console.error('RideDesk widget failed to start', error));
}
