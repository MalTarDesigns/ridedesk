import { ChangeDetectionStrategy, Component } from '@angular/core';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { SETTINGS_SECTIONS } from './settings-sections';

/** The Settings frame: a link per section, and the open section below. */
@Component({
  selector: 'app-settings-shell',
  imports: [RouterLink, RouterLinkActive, RouterOutlet],
  templateUrl: './settings-shell.html',
  styleUrl: './settings-shell.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SettingsShell {
  protected readonly sections = [
    ...SETTINGS_SECTIONS,
    { path: 'drivers', label: 'Drivers' },
    // An owner tool rather than a setting, kept here so the top bar stays at five tabs.
    { path: 'ai-log', label: 'AI log' },
  ];
}
