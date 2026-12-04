import { anAiCall } from '../testing/fixtures';
import {
  PURPOSE_LABELS,
  formatCost,
  formatLatency,
  formatTokens,
  purposeLabel,
  statusLabel,
} from './ai-call';

describe('AI call formatting', () => {
  it('shows a cost to four decimal places, or unknown when there is none', () => {
    expect(formatCost('0.003200')).toBe('$0.0032');
    expect(formatCost('1.5')).toBe('$1.5000');
    expect(formatCost(null)).toBe('unknown');
  });

  it('shows tokens in and out, or unknown when no reply came back', () => {
    expect(formatTokens(anAiCall({ input_tokens: 12000, output_tokens: 80 }))).toBe(
      '12,000 in, 80 out',
    );
    expect(formatTokens(anAiCall({ input_tokens: null, output_tokens: null }))).toBe('unknown');
  });

  it('shows latency in ms below a second and in seconds above', () => {
    expect(formatLatency(940)).toBe('940 ms');
    expect(formatLatency(1450)).toBe('1.5 s');
  });

  it('offers every purpose the backend logs as a filter', () => {
    // PURPOSE in intake.py, suggestions.py and report_summary.py.
    expect(Object.keys(PURPOSE_LABELS)).toEqual([
      'intake_parse',
      'inbox_suggestion',
      'weekly_summary',
    ]);
  });

  it('labels known purposes and statuses and shows unknown ones by key', () => {
    expect(purposeLabel('intake_parse')).toBe('Read a request');
    expect(purposeLabel('something_new')).toBe('something_new');
    expect(statusLabel('invalid_output')).toBe('Bad reply');
    expect(statusLabel('odd')).toBe('odd');
  });
});
