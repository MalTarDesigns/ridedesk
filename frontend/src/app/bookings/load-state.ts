import { Observable, catchError, map, of, startWith } from 'rxjs';
import { ViewState } from './booking';

/** Wraps a request as loading, then done or error, for a screen to show. */
export function toViewState<T>(
  request: Observable<T>,
  message = 'Could not load bookings. Try again.',
): Observable<ViewState<T>> {
  return request.pipe(
    map((value): ViewState<T> => ({ status: 'done', value })),
    startWith<ViewState<T>>({ status: 'loading' }),
    catchError(() => of<ViewState<T>>({ status: 'error', message })),
  );
}
