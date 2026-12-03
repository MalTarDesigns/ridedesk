import { ApiError, WidgetApi } from './widget-api';

function respond(status: number, body: unknown) {
  return vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }));
}

describe('WidgetApi', () => {
  const api = new WidgetApi();

  afterEach(() => vi.unstubAllGlobals());

  it('reads the public config without sending cookies', async () => {
    const fetch = respond(200, { name: 'Demo Rides' });
    vi.stubGlobal('fetch', fetch);

    const config = await api.config('https://api.example', 'b 1');

    expect(config.name).toBe('Demo Rides');
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe('https://api.example/v1/businesses/b%201/public-config');
    expect(init).toMatchObject({ method: 'GET', credentials: 'omit' });
  });

  it('posts a booking as JSON fields', async () => {
    const fetch = respond(201, { id: 'bk-1', status: 'requested' });
    vi.stubGlobal('fetch', fetch);

    await api.book('https://api.example', 'b1', { name: 'Ada', passengers: 2 });

    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe('https://api.example/v1/businesses/b1/bookings');
    expect(init.method).toBe('POST');
    expect(init.headers).toEqual({ 'Content-Type': 'application/json' });
    expect(JSON.parse(init.body)).toEqual({ fields: { name: 'Ada', passengers: 2 } });
  });

  it('sends the honeypot only when something filled it in', async () => {
    const fetch = respond(201, { booking_number: 'AB12CD34' });
    vi.stubGlobal('fetch', fetch);

    await api.book('https://api.example', 'b1', { name: 'Ada' }, 'https://spam.example');

    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
      fields: { name: 'Ada' },
      website: 'https://spam.example',
    });
  });

  it('keys 422 problems by form field', async () => {
    vi.stubGlobal(
      'fetch',
      respond(422, {
        detail: [
          { loc: ['body', 'fields', 'pickup_at'], msg: 'choose a time in the future' },
          { loc: ['body', 'dropoff'], msg: 'needs a drop-off' },
        ],
      }),
    );

    const error = await api.quote('https://api.example', 'b1', {}).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(422);
    expect((error as ApiError).problems).toEqual({
      pickup_at: 'choose a time in the future',
      dropoff: 'needs a drop-off',
    });
  });

  it('reports other failures by status alone', async () => {
    vi.stubGlobal('fetch', respond(409, { detail: 'That time is not available' }));

    const error = await api.book('https://api.example', 'b1', {}).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(409);
    expect((error as ApiError).problems).toEqual({});
    expect((error as ApiError).detail).toBe('That time is not available');
  });
});
