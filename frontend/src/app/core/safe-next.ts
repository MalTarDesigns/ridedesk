/**
 * Where to go after login or a retry, from a ?next= link. Only paths inside
 * this app, so a crafted link cannot send the owner to another site.
 */
export function safeNext(next: string | undefined): string {
  if (
    next?.startsWith('/') &&
    !next.startsWith('//') &&
    !['/login', '/unavailable'].includes(next)
  ) {
    return next;
  }
  return '/bookings';
}
