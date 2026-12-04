import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { AbstractControl, NonNullableFormBuilder, ReactiveFormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { RouterLink } from '@angular/router';
import { NgTemplateOutlet } from '@angular/common';
import { readableKey } from '../bookings/booking';
import { AuthService } from '../core/auth.service';
import { OwnerSettings, SettingsApi, fieldProblems } from './settings-api';
import { SECTION_OF, SETTINGS_SECTIONS, SettingsSection } from './settings-sections';
export { confirmLeave } from './settings-sections';
import {
  SettingsForm,
  WEEKDAYS,
  buildSettingsForm,
  controlFor,
  describeProblem,
  sectionControls,
  toUpdate,
} from './settings-form';

/** A problem the form could not put under a field, and the page it belongs to. */
interface Problem {
  text: string;
  /** Set when the problem is on another section's page, to link there. */
  section: { path: SettingsSection; label: string } | null;
}

interface Notice {
  tone: 'success' | 'error';
  text: string;
  reload?: boolean;
}

/**
 * One section of the owner's settings: prices, payment handles, business hours
 * or message wording. The API saves all four together under one version, so
 * the form holds them all and shows the section the route names. The API
 * validates every save against the whole config; a rejected value is shown
 * under its field and nothing is saved.
 */
@Component({
  selector: 'app-settings-page',
  imports: [
    NgTemplateOutlet,
    ReactiveFormsModule,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatProgressSpinnerModule,
    MatSlideToggleModule,
    RouterLink,
  ],
  templateUrl: './settings-page.html',
  styleUrl: './settings-page.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SettingsPage {
  private readonly api = inject(SettingsApi);
  private readonly fb = inject(NonNullableFormBuilder);
  private readonly owner = inject(AuthService).owner;
  private readonly host: ElementRef<HTMLElement> = inject(ElementRef);
  private readonly injector = inject(Injector);
  private readonly destroyRef = inject(DestroyRef);

  /** Which section to show, from the route's data. */
  readonly section = input.required<SettingsSection>();

  protected readonly weekdays = WEEKDAYS;
  protected readonly readableKey = readableKey;

  protected readonly status = signal<'loading' | 'error' | 'ready'>('loading');
  protected readonly loaded = signal<OwnerSettings | null>(null);
  protected readonly form = signal<SettingsForm | null>(null);
  protected readonly saving = signal(false);
  protected readonly notice = signal<Notice | null>(null);
  /** Problems the API raised that do not belong to a single field. */
  protected readonly generalProblems = signal<Problem[]>([]);

  protected readonly classLabels = computed(
    () => new Map(this.loaded()?.vehicle_classes.map((v) => [v.key, v.label])),
  );
  /** Message types in the order the business config lists them. */
  protected readonly templateKeys = computed(() => Object.keys(this.loaded()?.templates ?? {}));
  protected readonly currencySymbol = computed(() => {
    const currency = this.loaded()?.pricing.currency ?? 'USD';
    return (
      new Intl.NumberFormat('en-US', { style: 'currency', currency })
        .formatToParts(0)
        .find((part) => part.type === 'currency')?.value ?? currency
    );
  });

  constructor() {
    this.load();
  }

  protected load(): void {
    this.status.set('loading');
    this.notice.set(null);
    this.generalProblems.set([]);
    this.api
      .get(this.owner()!.business_id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (settings) => this.show(settings),
        error: () => this.status.set('error'),
      });
  }

  protected save(): void {
    const form = this.form();
    const loaded = this.loaded();
    if (!form || !loaded || this.saving()) return;
    this.notice.set(null);
    this.generalProblems.set([]);
    // Only this page's section can hold edits; the others are as loaded, and
    // the API judges the whole config anyway.
    const shown = sectionControls(form, this.section());
    if (shown.invalid) {
      shown.markAllAsTouched();
      this.notice.set({ tone: 'error', text: 'Some values need fixing before they can be saved.' });
      this.focusFirstError();
      return;
    }

    const { update, hourRows } = toUpdate(form, loaded);
    this.saving.set(true);
    this.api.save(this.owner()!.business_id, update).subscribe({
      next: (saved) => {
        this.saving.set(false);
        this.show(saved);
        this.notice.set({ tone: 'success', text: 'Settings saved.' });
      },
      error: (error: unknown) => {
        this.saving.set(false);
        if (!(error instanceof HttpErrorResponse)) throw error;
        if (error.status === HttpStatusCode.UnprocessableEntity) {
          this.showProblems(form, error, hourRows);
        } else if (error.status === HttpStatusCode.Conflict) {
          this.notice.set({
            tone: 'error',
            text: 'These settings were changed in another tab or on another device. Reload to see the latest, then make your change again.',
            reload: true,
          });
        } else {
          this.notice.set({
            tone: 'error',
            text: 'Could not save. Check your connection and try again.',
          });
        }
      },
    });
  }

  /** True when this section has edits that are not saved, for the leave guard. */
  hasUnsavedChanges(): boolean {
    return this.form()?.dirty ?? false;
  }

  /** The message under a field: the API's own words first, then the form's checks. */
  protected errorText(control: AbstractControl): string {
    if (control.hasError('server')) return control.getError('server');
    if (control.hasError('required')) return 'Enter a value.';
    if (control.hasError('pattern')) return 'Enter a number, like 65.00.';
    return '';
  }

  private show(settings: OwnerSettings): void {
    this.loaded.set(settings);
    this.form.set(buildSettingsForm(this.fb, settings));
    this.status.set('ready');
  }

  private showProblems(form: SettingsForm, error: HttpErrorResponse, hourRows: number[]): void {
    const general: Problem[] = [];
    const loaded = this.loaded()!;
    for (const problem of fieldProblems(error)) {
      // A field in another section cannot be seen here, so it goes in the summary.
      const shown = SECTION_OF[String(problem.path[0])] === this.section();
      const control = shown ? controlFor(form, problem, hourRows) : null;
      if (control) {
        control.setErrors({ server: problem.message });
        control.markAsTouched();
      } else {
        const { section, text } = describeProblem(problem, loaded, hourRows);
        const elsewhere = section && section !== this.section();
        general.push({
          text,
          section: elsewhere ? SETTINGS_SECTIONS.find((s) => s.path === section)! : null,
        });
      }
    }
    this.generalProblems.set(general);
    this.notice.set({
      tone: 'error',
      text: 'Nothing was saved. Fix the highlighted values and save again.',
    });
    this.focusFirstError();
  }

  private focusFirstError(): void {
    afterNextRender(
      () => {
        const field = this.host.nativeElement.querySelector<HTMLElement>(
          'input.ng-invalid, textarea.ng-invalid',
        );
        field?.focus();
      },
      { injector: this.injector },
    );
  }
}
