import { Routes } from '@angular/router';
import { authGuard } from './core/auth.guard';
import { SETTINGS_SECTIONS, confirmLeave } from './settings/settings-sections';

export const routes: Routes = [
  {
    path: 'login',
    title: 'Log in | RideDesk',
    loadComponent: () => import('./login/login-page').then((m) => m.LoginPage),
  },
  {
    path: 'unavailable',
    title: 'Cannot connect | RideDesk',
    loadComponent: () => import('./core/unavailable-page').then((m) => m.UnavailablePage),
  },
  {
    path: '',
    canActivate: [authGuard],
    loadComponent: () => import('./shell/shell').then((m) => m.Shell),
    children: [
      { path: '', pathMatch: 'full', redirectTo: 'bookings' },
      {
        path: 'bookings',
        title: 'Bookings | RideDesk',
        loadComponent: () => import('./bookings/bookings-list').then((m) => m.BookingsList),
      },
      {
        path: 'calendar',
        title: 'Calendar | RideDesk',
        loadComponent: () => import('./bookings/bookings-calendar').then((m) => m.BookingsCalendar),
      },
      {
        path: 'bookings/new',
        title: 'New booking | RideDesk',
        loadComponent: () =>
          import('./booking-form/booking-form-page').then((m) => m.BookingFormPage),
      },
      {
        path: 'inbox',
        title: 'Inbox | RideDesk',
        loadComponent: () => import('./inbox/inbox-page').then((m) => m.InboxPage),
      },
      {
        path: 'bookings/:id',
        title: 'Booking | RideDesk',
        loadComponent: () => import('./bookings/booking-detail').then((m) => m.BookingDetail),
      },
      {
        path: 'reports',
        title: 'Weekly report | RideDesk',
        loadComponent: () => import('./reports/weekly-report').then((m) => m.WeeklyReportPage),
      },
      {
        path: 'settings',
        loadComponent: () => import('./settings/settings-shell').then((m) => m.SettingsShell),
        children: [
          { path: '', pathMatch: 'full', redirectTo: 'prices' },
          ...SETTINGS_SECTIONS.map(({ path, label }) => ({
            path,
            title: `${label} | Settings | RideDesk`,
            data: { section: path },
            canDeactivate: [confirmLeave],
            loadComponent: () => import('./settings/settings-page').then((m) => m.SettingsPage),
          })),
          {
            path: 'drivers',
            title: 'Drivers | Settings | RideDesk',
            loadComponent: () =>
              import('./drivers/drivers-settings').then((m) => m.DriversSettings),
          },
          {
            path: 'ai-log',
            title: 'AI log | Settings | RideDesk',
            loadComponent: () => import('./ai-calls/ai-calls-list').then((m) => m.AiCallsList),
          },
          {
            path: 'ai-log/:id',
            title: 'AI call | Settings | RideDesk',
            loadComponent: () => import('./ai-calls/ai-call-detail').then((m) => m.AiCallDetail),
          },
        ],
      },
    ],
  },
  { path: '**', redirectTo: '' },
];
