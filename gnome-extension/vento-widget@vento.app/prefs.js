import Adw from 'gi://Adw';
import Gtk from 'gi://Gtk';
import {ExtensionPreferences} from 'resource:///org/gnome/shell/extensions/prefs.js';

const BASE_W = 450;
const BASE_H = 200;

export default class VentoWidgetPrefs extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings();
        const page = new Adw.PreferencesPage({
            title: 'HomeScreen Widget',
            icon_name: 'weather-clear-symbolic',
        });
        const group = new Adw.PreferencesGroup({
            title: 'Position, Size & Behavior',
            description: 'You can also drag the widget directly on your desktop or Ctrl+Scroll to resize uniformly (0.65x - 2.20x).',
        });

        let syncing = false;

        const addSpin = (key, title, lower, upper, step) => {
            const row = new Adw.SpinRow({
                title,
                adjustment: new Gtk.Adjustment({
                    lower,
                    upper,
                    step_increment: step,
                    value: settings.get_int(key),
                }),
            });
            row.connect('notify::value', () => settings.set_int(key, Math.round(row.value)));
            group.add(row);
            return row;
        };

        addSpin('pos-x', 'Desktop X Position (px)', 0, 8000, 8);
        addSpin('pos-y', 'Desktop Y Position (px)', 0, 5000, 8);

        const scaleRow = new Adw.SpinRow({
            title: 'Uniform Scale (0.65x – 2.20x)',
            digits: 2,
            adjustment: new Gtk.Adjustment({
                lower: 0.65,
                upper: 2.20,
                step_increment: 0.05,
                value: Math.max(0.65, Math.min(2.20, settings.get_double('scale'))),
            }),
        });

        const widthRow = new Adw.SpinRow({
            title: 'Widget Width (px)',
            adjustment: new Gtk.Adjustment({
                lower: 292,
                upper: 990,
                step_increment: 10,
                value: Math.max(292, Math.min(990, settings.get_int('width'))),
            }),
        });

        const heightRow = new Adw.SpinRow({
            title: 'Widget Height (px)',
            adjustment: new Gtk.Adjustment({
                lower: 130,
                upper: 440,
                step_increment: 5,
                value: Math.max(130, Math.min(440, settings.get_int('height'))),
            }),
        });

        scaleRow.connect('notify::value', () => {
            if (syncing)
                return;
            syncing = true;
            const s = Math.max(0.65, Math.min(2.20, Number(scaleRow.value)));
            const w = Math.max(292, Math.min(990, Math.round(BASE_W * s)));
            const h = Math.max(130, Math.min(440, Math.round(BASE_H * s)));
            settings.set_double('scale', s);
            settings.set_int('width', w);
            settings.set_int('height', h);
            widthRow.value = w;
            heightRow.value = h;
            syncing = false;
        });

        widthRow.connect('notify::value', () => {
            if (syncing)
                return;
            syncing = true;
            const w = Math.max(292, Math.min(990, Math.round(widthRow.value)));
            const s = Math.max(0.65, Math.min(2.20, Math.round((w / BASE_W) * 100) / 100));
            const h = Math.max(130, Math.min(440, Math.round(BASE_H * s)));
            settings.set_int('width', w);
            settings.set_double('scale', s);
            settings.set_int('height', h);
            scaleRow.value = s;
            heightRow.value = h;
            syncing = false;
        });

        heightRow.connect('notify::value', () => {
            if (syncing)
                return;
            syncing = true;
            const h = Math.max(130, Math.min(440, Math.round(heightRow.value)));
            const s = Math.max(0.65, Math.min(2.20, Math.round((h / BASE_H) * 100) / 100));
            const w = Math.max(292, Math.min(990, Math.round(BASE_W * s)));
            settings.set_int('height', h);
            settings.set_double('scale', s);
            settings.set_int('width', w);
            scaleRow.value = s;
            widthRow.value = w;
            syncing = false;
        });

        group.add(scaleRow);
        group.add(widthRow);
        group.add(heightRow);

        addSpin('refresh-minutes', 'Auto-Refresh Interval (minutes)', 5, 180, 5);

        const lockRow = new Adw.SwitchRow({
            title: 'Lock Desktop Position & Size',
            subtitle: 'Prevents accidental dragging while clicking the widget to launch Vento',
            active: settings.get_boolean('locked'),
        });
        lockRow.connect('notify::active', () => settings.set_boolean('locked', lockRow.active));
        group.add(lockRow);

        page.add(group);
        window.add(page);
    }
}
